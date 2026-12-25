"""How many servers does each conversation touch under cache_aware, and what does that cost? Four servers, no fault.

python affinity.py /path/to/vllm-router PORT 403|404|scaleout|real [chat|tools|completions] [router options]
403 is what a stock vLLM answers on /render since v0.32, 404 is what it answered before, scaleout has it turned on.
real uses the vLLM servers that "python real.py start [scaleout]" left running, and prompts of about 1,000 to 1,700 tokens.
OUT=file appends the result, NAME labels the router, REP picks other text, TOGETHER is how many conversations talk at once (4),
OPENING how many words the first message has.
SMG=1 starts the program as SMG. POLICY picks another policy.
"""
import asyncio, collections, json, os, pathlib, random, re, subprocess, sys, time, aiohttp, real
router, base, st = sys.argv[1], int(sys.argv[2]), sys.argv[3]; route = sys.argv[4] if len(sys.argv) > 4 else "chat"; extra = sys.argv[5:]
REAL = st == "real"; env = os.environ.get; together = int(env("TOGETHER", 4)); policy = env("POLICY", "cache_aware"); rep = env("REP", "0")
HERE = pathlib.Path(__file__).resolve().parent; ports = real.PORTS if REAL else [base + i for i in range(1, 5)]
ps = [] if REAL else [subprocess.Popen([sys.executable, str(HERE / "worker.py"), str(p), "vllm-scaleout" if st == "scaleout" else "vllm"], env=dict(os.environ, RENDER_STATUS=st)) for p in ports]
rng = random.Random(f"{rep}{time.time()}")      # new text every time, so nothing is left in a cache from the last run
def text(n): return " ".join(rng.choice(WORDS) for _ in range(n))
WORDS = "time year people way day man thing woman life child world school state family student group country problem hand part place case week company system program question work night point home water room mother area money story fact month lot right study book eye job word business issue side kind head house service friend father power hour game line end member law car city".split()
TOOLS = [dict(type="function", function=dict(name=n, description=f"{n} in the repository", parameters=dict(type="object", properties=dict(path=dict(type="string"), query=dict(type="string"))))) for n in ("read_file", "search", "run_tests")]
def cache():
    """Prompt tokens the servers looked up in their prefix cache, and how many they found, from their own metrics."""
    t = [real.call(p, "/metrics")[1] for p in ports]
    return [sum(float(re.search(rf"^vllm:prefix_cache_{n}_total\S* (\S+)", x, re.M)[1]) for x in t) for n in ("queries", "hits")]

def asked():
    """How often the router asked the servers to turn a prompt into tokens."""
    n = collections.Counter()
    for x in [real.Server(p).stats()["asked"] for p in ports] if REAL else [json.loads(real.call(p, "/stats")[1])["asked"] for p in ports]:
        n.update({k: v for k, v in x.items() if "render" in k or "tokenize" in k})
    return n

async def main():
    seen = collections.defaultdict(list); first = collections.defaultdict(list); ids = {}; history = {c: [] for c in range(20)}; opening = int(env("OPENING", 900 if REAL else 60))
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=120)) as s:
        async def one(c, t):
            h = history.setdefault(c, []); h.append(dict(role="user", content=f"conversation {c} " + text(opening if t <= 0 else 60)))
            body = dict(model="m" if REAL else "fake", stream=True, max_tokens=16, ignore_eos=True)
            if route == "completions": body["prompt"] = "\n".join(m["content"] for m in h)
            else: body["messages"] = h
            if route == "tools": body["tools"] = TOOLS
            t0 = time.monotonic(); buf = ""; ttft = None
            async with s.post(f"http://127.0.0.1:{base}/v1/{'completions' if route == 'completions' else 'chat/completions'}", json=body) as r:
                async for b in r.content.iter_any(): ttft = ttft or time.monotonic() - t0; buf += b.decode()
                if r.status != 200 or "[DONE]" not in buf: h.pop(); raise RuntimeError(f"{r.status} {buf[:300]}")
            rows = [json.loads(x[6:]) for x in buf.split("\n") if x.startswith("data: {")]
            said = "".join((x["choices"][0].get("text") or x["choices"][0].get("delta", {}).get("content") or "") for x in rows if x["choices"])
            h.append(dict(role="assistant", content=said))
            if t >= 0: ids[rows[0]["id"]] = c; first[t].append(ttft)
        for n in range(120):
            try: await asyncio.gather(*[one(900 + 4 * n + k, -1) for k in range(4)]); break
            except (aiohttp.ClientError, RuntimeError) as e: err = e; await asyncio.sleep(.5)
        else: sys.exit(f"router not ready: {err}")
        before = cache() if REAL else [0, 0]; asked0 = asked()
        for t in range(10):
            for c in range(0, 20, together): await asyncio.gather(*[one(c + k, t) for k in range(together)])
        after = cache() if REAL else [0, 0]
    if REAL:        # which server answered: the id of each answer is in that server's log
        where = {i: p for p in ports for i in re.findall(r"Received request ((?:chat)?cmpl-\w+)", (real.DIR / f"{p}.log").read_text(errors="replace"))}
        for i, c in ids.items(): seen[c].append(where[i])
    else:
        for i, c in ids.items(): seen[c].append(i.split("-")[1])
    n = [len(set(v)) for v in seen.values()]
    later = sorted(x for t in range(1, 10) for x in first[t]); start = sorted(first[0]); mid = lambda v: round(v[len(v) // 2], 3)
    row = dict(version=env("NAME", ""), server=("real-gpu" if real.GPU else "real") if REAL else "fake", render=("scaleout" if real.Server(ports[0]).scaleout else "stock") if REAL else st, route=route, policy=policy,
               together=together, opening=opening, extra=" ".join(extra), rep=rep, requests=len(ids), touched_mean=round(sum(n) / len(n), 2), touched_max=max(n),
               stayed=round(sum(a == b for v in seen.values() for a, b in zip(v, v[1:])) / (9 * len(n)), 2), per_server=sorted(collections.Counter(x for v in seen.values() for x in v).values()), asked=dict(asked() - asked0))
    if REAL: row.update(prompt_tokens=round(after[0] - before[0]), found_in_cache=round((after[1] - before[1]) / (after[0] - before[0]), 3), ttft_first_turn=mid(start), ttft_later_turns=mid(later), ttft_later_p90=round(later[int(len(later) * .9)], 3))
    print(json.dumps(row))
    if env("OUT"): open(env("OUT"), "a").write(json.dumps(row) + "\n")
try:
    if not REAL: time.sleep(4)          # the router checks its servers once at the start, then rarely
    ps.append(subprocess.Popen([router, *(["launch"] if env("SMG") else []), "--host", "127.0.0.1", "--port", str(base), "--policy", policy, "--prometheus-port", str(base + 50),
                                "--worker-urls", *[f"http://127.0.0.1:{p}" for p in ports], *extra], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
    asyncio.run(main())
finally: [p.kill() for p in ps]
