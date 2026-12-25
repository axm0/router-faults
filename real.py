"""Real vLLM servers, for run.py --engine real and affinity.py. They run on the CPU, with GPU=1 all four share one
graphics card, with CARDS=0,1,2,3 each has the card of that number.

python real.py start [scaleout]   four servers on ports 9601 to 9604, returns when each has answered a request
python real.py stop
python real.py probe              what one server answers when healthy, with its engine or worker stopped, or its engine killed
python real.py table [file]       results-affinity.jsonl as a table, lowest to highest run
Needs VLLM=/path/to/vllm (0.32 or later) and MODEL=/path/to/a small chat model. CPUS=0-5 limits which cores are used, CPUS= does not.
MAX_LEN, TEMPLATE (a chat template, or "own" for the model's) and EAGER= (vLLM's default, compiled graphs) are for larger models.
"""
import asyncio, json, os, pathlib, re, signal, subprocess, sys, time, urllib.error, urllib.request

HERE = pathlib.Path(__file__).resolve().parent; DIR = pathlib.Path(os.environ.get("REAL_DIR", HERE / "logs" / "real"))
PORTS = [9601, 9602, 9603, 9604]; CPUS = os.environ.get("CPUS", "0-5"); CARDS = [x for x in os.environ.get("CARDS", "").split(",") if x]; GPU = bool(CARDS or os.environ.get("GPU"))
ENV = dict(os.environ, CUDA_VISIBLE_DEVICES="", OMP_NUM_THREADS="1", MKL_NUM_THREADS="1", RAYON_NUM_THREADS="1", TOKENIZERS_PARALLELISM="false",
           HF_HUB_OFFLINE="1", VLLM_NO_USAGE_STATS="1", VLLM_CPU_KVCACHE_SPACE="2", VLLM_CPU_OMP_THREADS_BIND="nobind")
if GPU: ENV.pop("CUDA_VISIBLE_DEVICES")

def call(port, path, body=None, timeout=60):
    """Status and text. A closed port or no answer in time gives "refused" or "timeout"."""
    r = urllib.request.Request(f"http://127.0.0.1:{port}{path}", json.dumps(body).encode() if body is not None else None, {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=timeout) as x: return x.status, x.read().decode()
    except urllib.error.HTTPError as e: return e.code, e.read().decode()
    except (TimeoutError, OSError) as e: return ("timeout" if "timed out" in str(e) else "refused"), ""

class Server:
    """One vLLM server: a web process, an engine process and a worker process, in a process group of their own."""
    def __init__(self, port): self.port, self.log, self.pidfile = port, DIR / f"{port}.log", DIR / f"{port}.pid"; self.read, self.served, self.asked = 0, 0, {}
    @property
    def pid(self): return int(self.pidfile.read_text().split()[0])
    @property
    def scaleout(self): return "scaleout" in self.pidfile.read_text()
    def start(self, scaleout=None):
        if scaleout is None: scaleout = self.scaleout
        template = os.environ.get("TEMPLATE", str(HERE / "tools.jinja")); share = os.environ.get("GPU_SHARE", "0.9" if CARDS else "0.2")
        c = [*(["taskset", "-c", CPUS] if CPUS else []), os.environ["VLLM"], "serve", os.environ["MODEL"], "--served-model-name", "m", "--host", "127.0.0.1", "--port", str(self.port),
             "--dtype", "bfloat16", "--max-model-len", os.environ.get("MAX_LEN", "8192"), *(["--enforce-eager"] if os.environ.get("EAGER", "1") else []), "--enable-log-requests", "--enable-auto-tool-choice", "--tool-call-parser", "hermes",
             *(["--chat-template", template] if template != "own" else []), *(["--enable-scale-out"] if scaleout else []), *(["--gpu-memory-utilization", share] if GPU else [])]
        DIR.mkdir(parents=True, exist_ok=True)
        p = subprocess.Popen(c, stdout=open(self.log, "a"), stderr=subprocess.STDOUT, env=dict(ENV, CUDA_VISIBLE_DEVICES=CARDS[PORTS.index(self.port)]) if CARDS else ENV, start_new_session=True)
        self.pidfile.write_text(f"{p.pid} {'scaleout' if scaleout else 'stock'}")
    def ready(self, secs=600 if CARDS else 240):
        end = time.monotonic() + secs
        while time.monotonic() < end:
            if call(self.port, "/health", timeout=2)[0] == 200 and call(self.port, "/v1/completions", dict(model="m", prompt="hello " * 300, max_tokens=4), 90)[0] == 200: return
            time.sleep(1)
        sys.exit(f"server {self.port} did not become ready, see {self.log}")
    def child(self, name):
        for d in pathlib.Path("/proc").glob("[0-9]*"):
            try:
                if os.getpgid(int(d.name)) == self.pid and name in (d / "cmdline").read_text(): return int(d.name)
            except (OSError, ValueError): pass
        raise RuntimeError(f"no {name} process")
    def signal(self, sig, who="all"):       # who: all, engine or worker
        if who == "all":      # the number was saved earlier, so check that it is still this server
            mine = [c for g, c in (l.split(None, 1) for l in subprocess.check_output(["ps", "-Ao", "pgid=,command="], text=True).splitlines() if len(l.split(None, 1)) == 2) if int(g) == self.pid]
            if not any(f"--port {self.port} " in c + " " or c.startswith("VLLM::") for c in mine): raise ProcessLookupError(f"no server on {self.port}")
            os.killpg(self.pid, sig)
        else: os.kill(self.child(dict(engine="VLLM::EngineCore", worker="VLLM::Worker")[who]), sig)
    async def slow(self, run=0.02, stop=0.38):
        """Lets the engine run only 1/20 of the time, so it answers about 20 times slower. The web process is untouched."""
        pid = self.child("VLLM::EngineCore")
        while True: os.kill(pid, signal.SIGSTOP); await asyncio.sleep(stop); os.kill(pid, signal.SIGCONT); await asyncio.sleep(run)
    def stats(self):
        """Same shape as the fake server's /stats, read from the server's own log. Each call reads only what is new, up to the last whole line."""
        with open(self.log, "rb") as f: f.seek(self.read); new = f.read()
        new = new[:new.rfind(b"\n") + 1]; self.read += len(new); t = new.decode(errors="replace")
        for k in re.findall(r'"((?:GET|POST) \S+) HTTP/', t): self.asked[k] = self.asked.get(k, 0) + 1
        self.served += len(re.findall(r"Received request (?:chat)?cmpl-", t)); return dict(served=self.served, asked=dict(self.asked))

class Proxy:
    """Plain TCP in front of one server. With cut set, a chat stream is dropped after 10 chunks."""
    def __init__(self, port, target): self.port, self.target, self.cut = port, target, False
    async def start(self): self.server = await asyncio.start_server(self.serve, "127.0.0.1", self.port)
    async def serve(self, cr, cw):
        chat = False; seen = 0
        try: ur, uw = await asyncio.open_connection("127.0.0.1", self.target)
        except OSError: cw.transport.abort(); return
        async def up():
            nonlocal chat, seen
            while b := await cr.read(65536):
                if b.startswith((b"POST ", b"GET ")): chat, seen = b.startswith(b"POST /v1/chat/completions HTTP"), 0
                uw.write(b); await uw.drain()
        async def down():
            nonlocal seen
            while b := await ur.read(65536):
                seen += b.count(b"data: {")
                if self.cut and chat and seen > 10: return
                cw.write(b); await cw.drain()
        tasks = [asyncio.ensure_future(up()), asyncio.ensure_future(down())]
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for t in tasks: t.cancel()
        for r in await asyncio.gather(*tasks, return_exceptions=True): pass
        cw.transport.abort(); uw.transport.abort()

def gauges(port, timeout=2):
    st, t = call(port, "/metrics", timeout=timeout)
    if st != 200: return st
    return [int(float(re.search(rf"^vllm:num_requests_{n}{{[^}}]*}} (\S+)", t, re.M)[1])) for n in ("running", "waiting")]

def probe():
    chat = dict(model="m", messages=[dict(role="user", content="hello there")], max_tokens=8); row = {}
    s = Server(PORTS[0])
    for mode in ("stock", "scaleout"):
        s.start(mode == "scaleout"); s.ready(); row = dict(server=mode, version=json.loads(call(s.port, "/version")[1])["version"])
        for p, b in (("/v1/chat/completions/render", chat), ("/v1/completions/render", dict(model="m", prompt="hello there")), ("/tokenize", chat), ("/v1/chat/completions", chat)):
            row[p] = call(s.port, p, b)[0]
        print(json.dumps(row), flush=True); s.signal(signal.SIGKILL); time.sleep(3)
    s.start(False); s.ready()
    for who in ("engine", "worker"):      # stop it while requests are running, then watch
        work = [subprocess.Popen(["curl", "-s", "-m", "400", "-o", "/dev/null", f"http://127.0.0.1:{s.port}/v1/completions", "-H", "Content-Type: application/json",
                                  "-d", json.dumps(dict(model="m", prompt=f"{i} hello", max_tokens=300, ignore_eos=True))]) for i in range(3)]
        time.sleep(3); s.signal(signal.SIGSTOP, who); t = time.monotonic(); last = None
        while (now := time.monotonic() - t) < float(os.environ.get("HANG", 330)):
            row = dict(stopped=who, health=call(s.port, "/health", timeout=3)[0], generate=call(s.port, "/health_generate?timeout_s=2", timeout=5)[0], gauges=gauges(s.port))
            if row != last: print(json.dumps(dict(at=round(now), **row)), flush=True); last = row
            if row["health"] == "refused": break
            time.sleep(2)
        for w in work: w.kill()
        try: s.signal(signal.SIGKILL)
        except ProcessLookupError: pass
        time.sleep(3); s.start(False); s.ready()
    s.signal(signal.SIGKILL, "engine"); t = time.monotonic(); last = None
    while time.monotonic() - t < 20:
        h = call(s.port, "/health", timeout=3)[0]
        if h != last: print(json.dumps(dict(killed="engine", at=round(time.monotonic() - t, 1), health=h)), flush=True); last = h
        time.sleep(.2)
    try: s.signal(signal.SIGKILL)
    except ProcessLookupError: pass

def table(path):
    g = {}; span = lambda v: str(v[0]) if min(v) == max(v) else f"{min(v)} to {max(v)}"
    for r in map(json.loads, open(path)): g.setdefault((r["server"], r["render"], r["route"], r["version"], r["policy"], str(r["together"]), str(r["opening"])), []).append(r)
    cols = ("touched_mean", "found_in_cache", "ttft_first_turn", "ttft_later_turns", "ttft_later_p90")
    print("| server | render | requests | router | policy | at once | first message | runs | " + " | ".join(cols) + " | asked |\n" + "|---" * (9 + len(cols)) + "|")
    for k, v in sorted(g.items()):
        print("| " + " | ".join([*k, str(len(v)), *[span([r.get(c, "-") for r in v]) for c in cols], ", ".join(sorted({x.split("/", 1)[1] for r in v for x in r["asked"]}))]) + " |")

if __name__ == "__main__":
    if sys.argv[1] == "start":
        for p in PORTS:
            Server(p).log.unlink(missing_ok=True); Server(p).start(any("scaleout" in x for x in sys.argv))
            if GPU and not CARDS: Server(p).ready()       # one at a time, each measures the free memory of the card
        for p in PORTS: Server(p).ready()
    elif sys.argv[1] == "stop":
        for p in PORTS:
            try: Server(p).signal(signal.SIGCONT); Server(p).signal(signal.SIGKILL)
            except (ProcessLookupError, FileNotFoundError): pass
            Server(p).pidfile.unlink(missing_ok=True)
        time.sleep(5 if GPU else 1)     # the card's memory is given back a little later
    elif sys.argv[1] == "table": table(sys.argv[2] if len(sys.argv) > 2 else HERE / "results-affinity.jsonl")
    else: probe()
