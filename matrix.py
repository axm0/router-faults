"""Run every router, policy and fault several times, then print tables with the lowest and highest count.

python matrix.py run NAME=smg:/path/to/smg NAME=vllm:/path/to/vllm-router ...   (results.jsonl, finished runs are skipped)
python matrix.py checks NAME=... the extra runs that test the conclusions (TAGS="long health" picks some of them)
python matrix.py table | short
"""
import collections, json, os, pathlib, queue, subprocess, sys, threading, time

HERE = pathlib.Path(__file__).resolve().parent
OUT = os.environ.get("OUT", str(HERE / "results.jsonl")); JOBS = int(os.environ.get("JOBS", 3)); REPS = int(os.environ.get("REPS", 3)); PORT = int(os.environ.get("PORT", 9000)); TAGS = os.environ.get("TAGS", "").split()
STOP = time.monotonic() + 60 * float(os.environ.get("MINUTES", 1e6))      # start no new run after this
TWO = ("round_robin", "cache_aware"); BOOT = os.environ.get("BOOT", "20"); POLICIES = ("round_robin", "power_of_two", "cache_aware"); FAULTS = ("none", "hang", "frozen", "slow", "cut", "error", "restart")
HEALTH = "--health-check-endpoint /health_generate --health-check-interval-secs 5 --health-check-timeout-secs 3 --health-failure-threshold 2"
# tag, routers, engine, policies, fault, options for run.py, options for the router
CHECKS = [
    ("sglang", "both", "sglang", POLICIES, "hang", "", ""),
    ("client60", "both", "vllm", POLICIES, "hang", "--timeout 60", ""),
    ("long", "both", "vllm", ("round_robin",), "hang", "--secs 260 --rate 10", ""),
    ("long", "both", "sglang", ("round_robin",), "hang", "--secs 260 --rate 10", ""),
    ("long", "both", "vllm", ("round_robin",), "frozen", "--secs 260 --rate 10", ""),
    ("long", "both", "vllm", ("round_robin",), "cut", "--secs 260 --rate 10", ""),
    ("long", "vllm", "vllm", ("cache_aware",), "frozen", "--secs 260 --rate 10", ""),
    ("scaleout", "vllm", "vllm-scaleout", ("cache_aware",), "none", "", ""),
    ("scaleout", "vllm", "vllm-scaleout", ("cache_aware",), "hang", "", ""),
    ("scaleout", "vllm", "vllm-scaleout", ("cache_aware",), "frozen", "", ""),
    ("prep50", "vllm", "vllm", ("cache_aware",), "frozen", "", "--prefix-preparation-timeout-ms 50"),
    ("health", "both", "vllm", ("round_robin",), "hang", "", HEALTH),
    ("reqtimeout", "both", "vllm", ("round_robin",), "hang", "", "--request-timeout-secs 3"),
    ("reqtimeout", "both", "sglang", ("round_robin",), "hang", "", "--request-timeout-secs 3"),
    ("wedge1", "smg", "vllm", ("round_robin",), "hang", "", "--worker-wedge-secs 1"),
    ("p2creq", "smg", "vllm", ("power_of_two",), "hang", "", "--power-of-two-load-metric requests"),
    ("poll1", "smg", "vllm", ("power_of_two",), "hang", "", "--load-monitor-interval 1"),
    ("retry", "both", "vllm", ("power_of_two",), "error", "--warm 2 --secs 5 --after 1", ""),
    ("half", "both", "vllm", ("round_robin",), "cut-half", "", ""),
    # real servers and the fake ones with the same speed and traffic; only run when named in TAGS, with JOBS=1 for the real ones
    # The same traffic as the main table on a graphics card, 4 requests a second on the CPU. FIRST and GAP give the fake ones the same speed.
    *[(kind + where, "vllm", eng, TWO, f, rate + (f" --after 60 --boot {BOOT}" if f == "restart" else ""), "") for where, rate in (("", "--rate 4"), ("-gpu", "")) for kind, eng in (("real", "real"), ("twin", "vllm")) for f in ("none", "hang", "frozen", "slow", "restart")],
    *[(kind + where, "both", eng, TWO, "cut", rate, "") for where, rate in (("", "--rate 4"), ("-gpu", "")) for kind, eng in (("real", "real"), ("twin", "vllm"))],
    *[(tag, "vllm", eng, ("cache_aware",), f, "", "") for tag, eng in (("real-gpu-scaleout", "real"), ("twin-gpu-scaleout", "vllm-scaleout")) for f in ("none", "hang", "frozen")],
    ("cb3", "both", "vllm", ("round_robin",), "cut", "", "--cb-failure-threshold 3"),
]
def key(r): return tuple(r[k] for k in ("version", "engine", "policy", "fault", "tag", "rep"))
def load(): return [json.loads(l) for l in open(OUT)] if os.path.exists(OUT) else []

def run(kind, builds):
    todo = []
    for rep in range(1, REPS + 1):
        if kind == "run":
            todo.append(("direct", "", "", "vllm", "round_robin", "none", "", rep, "", ""))
            todo += [(r, v, b, "vllm", pol, f, "", rep, "", "") for f in FAULTS for pol in POLICIES for v, r, b in builds]
        else:
            todo += [(r, v, b, e, pol, f, tag, rep, o, x) for tag, who, e, pols, f, o, x in CHECKS if (tag in TAGS if TAGS else not tag.startswith(("real", "twin"))) for pol in pols for v, r, b in builds if who in ("both", r)]
    done = {key(r) for r in load() if "error" not in r}
    todo = [t for t in todo if (t[1], t[3], t[4], t[5], t[6], t[7]) not in done]; q = queue.Queue(); [q.put(t) for t in todo]
    print(len(todo), "runs to do", flush=True)
    def lane(n):
        while True:
            if time.monotonic() > STOP: return
            try: r, v, b, e, pol, f, tag, rep, o, x = q.get_nowait()
            except queue.Empty: return
            c = [sys.executable, str(HERE / "run.py"), "--router", r, "--version", v, "--engine", e, "--policy", pol, "--fault", f, "--tag", tag,
                 "--rep", str(rep), "--port", str(PORT + 100 * n), "--out", OUT, *(["--bin", b] if b else []), *o.split(), *(["--", *x.split()] if x else [])]
            z = subprocess.run(c, capture_output=True, text=True)
            if z.returncode: print("FAILED", c, z.stderr[-300:], flush=True)
    lanes = [threading.Thread(target=lane, args=(n,)) for n in range(1, JOBS + 1)]; [t.start() for t in lanes]; [t.join() for t in lanes]

def span(v):
    v = [x for x in v if x is not None]
    return "-" if not v else str(min(v)) if min(v) == max(v) else f"{min(v)} to {max(v)}"
def short():
    """Failed requests per fault and policy, one column per router build."""
    g = {}; vs = []
    for r in load():
        if r["tag"] or "error" in r or not r["version"]: continue
        g.setdefault((r["fault"], r["policy"]), {}).setdefault(r["version"], []).append(r)
        if r["version"] not in vs: vs.append(r["version"])
    vs.sort(); print("| Fault | Policy | " + " | ".join(vs) + " |\n|---|---|" + "---:|" * len(vs))
    for f in FAULTS:
        for pol in POLICIES: print(f"| `{f}` | {pol} | " + " | ".join(span([r["over_1s"] if f == "slow" else r["failed"] for r in g.get((f, pol), {}).get(v, [])]) for v in vs) + " |")
def table():
    rows = load(); print("runs", len(rows), "with errors", sum("error" in r for r in rows)); g = collections.OrderedDict()
    for r in rows:
        if "error" not in r: g.setdefault((r["tag"], r["engine"], r["fault"], r["policy"], r["version"] or "direct"), []).append(r)
    print("| check | server | fault | policy | router | runs | sent | failed | in last 10 s | last failure at | to bad server | over 1 s | p99 | before | caught | after | sender lag |\n" + "|---" * 17 + "|")
    for k, v in sorted(g.items()):
        c = lambda f: span([r[f] for r in v])
        print("| " + " | ".join([*k, str(len(v)), *[c(f) for f in ("sent", "failed", "failed_last_10s", "last_failed_at", "to_bad", "over_1s", "p99", "before_failed", "caught", "after_failed", "lag_max")]]) + " |")

if __name__ == "__main__":
    if sys.argv[1] == "table": table()
    elif sys.argv[1] == "short": short()
    else: run(sys.argv[1], [(n, *x.split(":", 1)) for n, x in (s.split("=", 1) for s in sys.argv[2:])])
