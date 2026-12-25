"""Send steady traffic through one router while one of four fake servers misbehaves, and report what clients saw.

python run.py --router smg --bin /path/to/smg --policy round_robin --fault hang
The binary can also come from SMG_BIN or VLLM_ROUTER_BIN. Anything after -- goes to the router.
--router direct skips the router and spreads requests evenly, to test the harness itself.
--engine real uses the vLLM servers that "python real.py start" left running.
--gate 3 puts gate.py (1 and 2: its earlier versions) between the router and the servers, --gate off does the same but it never acts.
Each fault copies something operators have reported:
  hang     https://github.com/vllm-project/vllm/issues/70054, https://github.com/vllm-project/vllm/issues/41530, https://github.com/sgl-project/sglang/issues/52854
  frozen   https://github.com/vllm-project/vllm/issues/63667
  slow     https://github.com/sgl-project/sglang/issues/56642
  cut      https://github.com/sgl-project/sglang/issues/3198
  error    https://github.com/vllm-project/vllm/issues/31859
  restart  https://github.com/vllm-project/vllm/issues/40926
"""
import argparse, asyncio, json, os, pathlib, random, re, signal, socket, subprocess, sys, time
import aiohttp
import counting, real

HERE = pathlib.Path(__file__).resolve().parent
FAULTS = ("none", "hang", "slow", "cut", "cut-half", "error", "restart", "frozen")
BY_REQUEST = ("hang", "slow", "cut", "cut-half", "error")   # the others are done with signals
p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
p.add_argument("--router", choices=("smg", "vllm", "direct"), required=True)
p.add_argument("--bin", help="router program; default is $SMG_BIN or $VLLM_ROUTER_BIN, then the name on PATH")
p.add_argument("--version", default="", help="label stored with the result")
p.add_argument("--policy", default="round_robin")
p.add_argument("--fault", choices=FAULTS, default="none")
p.add_argument("--engine", choices=("vllm", "vllm-scaleout", "sglang", "real"), default="vllm", help="which server the fake one copies")
p.add_argument("--port", type=int, default=9000, help="router port; the next 4 and port+50 are used too")
p.add_argument("--rate", type=float, default=20, help="requests per second")
p.add_argument("--warm", type=float, default=5); p.add_argument("--secs", type=float, default=30, help="fault length")
p.add_argument("--after", type=float, default=10); p.add_argument("--boot", type=float, default=0, help="seconds a restarted fake server needs before it listens")
p.add_argument("--timeout", type=float, default=8, help="client gives up after this many seconds")
p.add_argument("--sessions", type=int, default=40, help="number of conversations the prompts belong to")
p.add_argument("--gate", choices=("1", "2", "3", "off"), default=""); p.add_argument("--long", type=float, default=0, help="share of requests with a long prompt")
p.add_argument("--words", type=int, default=0, help="random numbers added to every prompt, so the server has something new to read")
p.add_argument("--long-words", type=int, default=6000); p.add_argument("--english", action="store_true", help="long prompts are common English words, about 4.5 bytes a token, not random numbers, about 1 byte a token"); p.add_argument("--per-word", type=float, default=0, help="fake server: seconds to read one prompt word"); p.add_argument("--block", action="store_true", help="fake server: reading a prompt stops its other answers")
p.add_argument("--max-first", type=float, default=0, help="give up before the fault if the median first token already takes longer than this: the computer is too busy")
p.add_argument("--tag", default=""); p.add_argument("--rep", type=int, default=0)
p.add_argument("--out", default="", help="append the result to this file"); p.add_argument("--logs", default="logs")
argv = sys.argv[1:]; cut = argv.index("--") if "--" in argv else len(argv)
a = p.parse_args(argv[:cut]); extra = argv[cut + 1:]
REAL = a.engine == "real"; ports = real.PORTS if REAL else [a.port + i for i in range(1, 5)]
urls = [f"http://127.0.0.1:{x}" for x in ports]; seen_by_router = list(urls)
proxy = real.Proxy(a.port + 5, ports[0]) if REAL and a.fault == "cut" else None      # a real server is cut from outside
if proxy: seen_by_router[0] = f"http://127.0.0.1:{a.port + 5}"
behind = list(seen_by_router); gates = [a.port + 11 + i for i in range(4)] if a.gate else []
if a.gate: seen_by_router = [f"http://127.0.0.1:{x}" for x in gates]
model = "m" if REAL else "fake"; rng = random.Random(a.rep)
ENGLISH = """time year people way day man thing woman life child world school state family student group country problem hand part place case week company system program question work government number night point home water room mother area money story fact month lot right study book eye job word business issue side kind head house service friend father power hour game line end member law car city community name president team minute idea body information back parent face others level office door health person art war history party result change morning reason research girl guy moment air teacher force education""".split()
def fresh(): return f"{random.SystemRandom().randrange(10 ** 9):09d} " if REAL else ""      # every arm sends the same prompts, so without this a real server has them in its cache from the run before

if REAL and a.fault not in ("none", "hang", "slow", "cut", "restart", "frozen"): sys.exit("this fault only exists on the fake servers")
for x in (a.port, *([] if REAL else ports), *gates, a.port + 50):      # never talk to somebody else's server
    with socket.socket() as probe:
        if probe.connect_ex(("127.0.0.1", x)) == 0: sys.exit(f"port {x} is already in use, pick another --port")

def router_cmd():
    exe = a.bin or os.environ.get("SMG_BIN" if a.router == "smg" else "VLLM_ROUTER_BIN") or ("smg" if a.router == "smg" else "vllm-router")
    return [exe, *(["launch"] if a.router == "smg" else []), "--host", "127.0.0.1", "--port", str(a.port), "--worker-urls", *seen_by_router,
            "--policy", a.policy, "--prometheus-port", str(a.port + 50), *extra]
def start_worker(i, boot=0):
    if REAL: return real.Server(ports[i])
    env = dict(os.environ, PER_WORD=str(a.per_word), BLOCK="1" if a.block else "")
    return subprocess.Popen([sys.executable, str(HERE / "worker.py"), str(ports[i]), a.engine, str(boot)], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

async def one(s, rows, phase, i):
    t = time.monotonic(); r = dict(phase=phase, at=t, why="", first=None); sess = rng.randrange(a.sessions)
    base = f"http://127.0.0.1:{a.port}" if a.router != "direct" else seen_by_router[i % 4]
    prompt = f"conversation {sess:04d} " * 20 + f"turn {i}"
    if a.words: prompt += " " + fresh() + " ".join(str(rng.randrange(1000)) for _ in range(a.words))
    if a.long and phase != "probe" and rng.random() < a.long: r["long"] = True; prompt = fresh() + " ".join(rng.choice(ENGLISH) if a.english else str(rng.randrange(1000)) for _ in range(a.long_words))
    try:
        async with s.post(base + "/v1/chat/completions", json=dict(model=model, stream=True, max_tokens=20, ignore_eos=True, messages=[dict(role="user", content=prompt)]), timeout=aiohttp.ClientTimeout(total=a.timeout)) as resp:
            text = ""
            async for chunk in resp.content.iter_any():
                if r["first"] is None: r["first"] = time.monotonic() - t
                text += chunk.decode()
            r["why"] = counting.verdict(resp.status, text, REAL)
    except asyncio.TimeoutError: r["why"] = "timeout"
    except aiohttp.ClientError as e: r["why"] = "cut, " + type(e).__name__
    r["took"] = time.monotonic() - t; rows.append(r)

async def main():
    pathlib.Path(a.logs).mkdir(exist_ok=True)
    name = "-".join(str(x) for x in (a.router, a.version, a.engine, a.policy, a.fault, a.tag, a.rep) if x != "")
    procs = [start_worker(i) for i in range(4)]; log = open(f"{a.logs}/{name}.txt", "w"); rp = gp = None
    res = dict(router=a.router, version=a.version, engine=a.engine, policy=a.policy, fault=a.fault, tag=a.tag, rep=a.rep, timeout=a.timeout, rate=a.rate, secs=a.secs, extra=" ".join(extra),
        load=round(os.getloadavg()[0], 1), threads=len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count(), nice=os.nice(0))
    if a.gate: res["gate"] = a.gate
    if a.words: res["words"] = a.words
    if REAL and os.environ.get("HARDWARE"): res.update(hardware=os.environ["HARDWARE"], model=os.environ.get("MODEL_NAME", ""))
    if a.english: res["english"] = True
    if a.long: res.update(long=a.long, long_words=a.long_words, per_word=a.per_word, block=a.block)
    try:
        async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=0)) as s:
            async def stats(down=()): return [x.stats() for x in procs] if REAL else [dict(served=0) if u in down else await (await s.get(u + "/stats")).json() for u in urls]
            async def watch(url, t_on, health, gauges):      # what the broken server says about itself, once a second
                while True:
                    await asyncio.sleep(1)
                    for path in ("/health", "/metrics"):
                        try:
                            async with s.get(url + path, timeout=aiohttp.ClientTimeout(total=2)) as x: st, t = x.status, await x.text()
                        except asyncio.TimeoutError: st, t = "timeout", ""
                        except aiohttp.ClientError: st, t = "refused", ""
                        if path == "/health": health[str(st)] = health.get(str(st), 0) + 1
                        elif time.monotonic() - t_on > 3:
                            g = [re.search(rf"^vllm:num_requests_{n}{{[^}}]*}} ([0-9.]+)", t, re.M) for n in ("running", "waiting")]
                            g = "/".join(str(int(float(m[1]))) for m in g) if all(g) else str(st)
                            if g not in gauges: gauges.append(g)
            for _ in range(100):
                try: await stats(); break
                except aiohttp.ClientError: await asyncio.sleep(.1)
            if proxy: await proxy.start()
            if a.gate: gp = subprocess.Popen([sys.executable, str(HERE / "gate.py"), str(gates[0]), *behind], env=dict(os.environ, MODE="off" if a.gate == "off" else "on", VERSION=a.gate if a.gate != "off" else "3"), stdout=log, stderr=log); await asyncio.sleep(1.5)
            start = [x["served"] for x in await stats()]
            if a.router != "direct": rp = subprocess.Popen(router_cmd(), stdout=log, stderr=log)
            end = time.monotonic() + 90; i = 0      # ready once every server has been given a request
            while True:
                rows = []; await asyncio.gather(*[one(s, rows, "probe", i + k) for k in range(8)]); i += 8
                if all(x["served"] > n for x, n in zip(await stats(), start)) and not any(r["why"] for r in rows): break
                if time.monotonic() > end or (rp and rp.poll() is not None):
                    res["error"] = "router not ready: " + rows[0]["why"]; return res
                await asyncio.sleep(.5)
            await asyncio.sleep(2)
            rows, lag = [], []; rng.seed(a.rep)      # the same traffic for every arm, however long the start took
            async def send(phase, secs):
                nonlocal i
                t0, n, tasks = time.monotonic(), 0, []
                while n < round(secs * a.rate):
                    await asyncio.sleep(max(0, t0 + n / a.rate - time.monotonic())); lag.append(time.monotonic() - t0 - n / a.rate)
                    tasks.append(asyncio.create_task(one(s, rows, phase, i))); i += 1; n += 1
                return tasks
            early = await send("before", a.warm); before = await stats(); t_on = time.monotonic(); wall = time.time()
            usual = counting.middle(r["first"] for r in rows)
            if a.max_first and (usual is None or usual > a.max_first): await asyncio.gather(*early); res["error"] = f"too slow before the fault: {usual}"; return res
            if proxy: proxy.cut = True
            elif REAL and a.fault == "hang": procs[0].signal(signal.SIGSTOP, "engine")
            elif REAL and a.fault == "slow": slowing = asyncio.create_task(procs[0].slow())
            elif a.fault in BY_REQUEST: await s.post(urls[0] + "/fault", json=dict(mode=a.fault))
            if a.fault == "frozen": (procs[0].signal if REAL else procs[0].send_signal)(signal.SIGSTOP)
            if a.fault == "restart" and REAL: procs[0].signal(signal.SIGKILL)
            elif a.fault == "restart": procs[0].kill(); procs[0].wait()
            health, gauges = {}, []; watcher = asyncio.create_task(watch(urls[0], t_on, health, gauges)) if a.engine != "sglang" else None
            during = await send("fault", a.secs); await asyncio.gather(*early, *during)   # the fault stays on until all of them end
            if watcher: watcher.cancel()
            if a.fault == "frozen": (procs[0].signal if REAL else procs[0].send_signal)(signal.SIGCONT); await asyncio.sleep(.5)
            if a.fault == "restart" and REAL: procs[0].start()       # takes about 20 seconds, the traffic goes on meanwhile
            elif a.fault == "restart": procs[0] = start_worker(0, a.boot); await asyncio.sleep(0 if a.boot else 1)
            now = await stats(urls[:1] if a.fault == "restart" else ())
            if proxy: proxy.cut = False
            elif REAL and a.fault == "hang": procs[0].signal(signal.SIGCONT, "engine")
            elif REAL and a.fault == "slow": slowing.cancel(); procs[0].signal(signal.SIGCONT, "engine")
            elif a.fault in BY_REQUEST: await s.post(urls[0] + "/fault", json=dict(mode="ok"))
            async def back(t0=time.monotonic(), base=now[0]["served"] if not (a.fault == "restart" and not REAL) else 0):      # seconds until the broken server gets traffic again
                while True:
                    try:
                        if (await stats())[0]["served"] >= base + 3: return round(time.monotonic() - t0, 1)
                    except aiohttp.ClientError: pass
                    await asyncio.sleep(.25)
            returning = asyncio.create_task(back())
            await asyncio.gather(*await send("after", a.after)); end_stats = await stats(); returning.cancel()
            res.update(counting.summary(rows, t_on, a.secs))
            res.update(to_bad=None if a.fault == "restart" else now[0]["served"] - before[0]["served"], after_to_bad=end_stats[0]["served"] - (0 if a.fault == "restart" and not REAL else now[0]["served"]),
                back_after=returning.result() if returning.done() and not returning.cancelled() else None, lag_max=round(max(lag), 3), health=health, gauges=gauges, asked=now[1]["asked"])
            if gp:
                async with s.get(seen_by_router[1] + "/gate") as x: res["gate_events"] = [[round(e["at"] - t_on, 1), e["server"], e["what"]] for e in await x.json()]
            if "--health-check-endpoint" in extra: log.flush(); res["taken_out"] = counting.taken_out(pathlib.Path(log.name).read_text(errors="replace"), ports, wall)
            return res
    finally:
        for x in (rp, gp):
            if x: x.terminate()
        if REAL:
            for x in procs:
                x.signal(signal.SIGCONT); x.ready()     # leave them working for the next run
            procs = []
        for x in procs: x.kill()
        for x in [*procs, *(x for x in (rp, gp) if x)]:
            try: x.wait(10)
            except subprocess.TimeoutExpired: x.kill()
line = json.dumps(asyncio.run(main())); print(line)
if a.out:
    with open(a.out, "a") as f: f.write(line + "\n")
