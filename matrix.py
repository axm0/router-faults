"""Run every router, policy and fault several times, then print tables with the lowest and highest count.

python matrix.py run NAME=smg:/path/to/smg NAME=vllm:/path/to/vllm-router ...   (results.jsonl, finished runs are skipped)
python matrix.py checks NAME=... the extra runs that test the conclusions (TAGS="long health" picks some of them)
python matrix.py table | short
"""
import collections, json, os, pathlib, queue, subprocess, sys, threading, time

HERE = pathlib.Path(__file__).resolve().parent
OUT = os.environ.get("OUT", str(HERE / "results.jsonl")); JOBS = int(os.environ.get("JOBS", 3)); REPS = int(os.environ.get("REPS", 3)); PORT = int(os.environ.get("PORT", 9000)); TAGS = os.environ.get("TAGS", "").split(); DRY = os.environ.get("DRY", "").split()      # DRY: more options for run.py, only for trying the scripts out
STOP = time.monotonic() + 60 * float(os.environ.get("MINUTES", 1e6))      # start no new run after this
TWO = ("round_robin", "cache_aware"); BOOT = os.environ.get("BOOT", "20"); POLICIES = ("round_robin", "power_of_two", "cache_aware"); FAULTS = ("none", "hang", "frozen", "slow", "cut", "error", "restart")
HEALTH = "--health-check-endpoint /health_generate --health-check-interval-secs 5 --health-check-timeout-secs 3 --health-failure-threshold 2"
CB5 = "--cb-timeout-duration-secs 5"      # let the router's own breaker try again after 5 seconds, not 60
# The mitigation runs: arm, routers, options for run.py, options for the router. judge.py says what they have to show.
ARMS = [("default", "both", "--after 10", ""), ("health", "both", "--after 15", HEALTH), ("req3", "smg", "--after 10", "--request-timeout-secs 3"),
        ("on", "both", "--gate 1 --after 75", ""), ("on5", "both", "--gate 1 --after 25", CB5), ("v2", "both", "--gate 2 --after 25", CB5)]
LONG = [("long", "--long .1 --per-word .0005"), ("longblock", "--long .02 --per-word .0005 --block"),       # 3 seconds to the first token
        ("longslow", "--long .005 --per-word .0015 --block --secs 60 --timeout 30")]                      # 9 seconds, slower than the gate allows for
MIT = [(f"mit-{n}", who, "vllm", ("round_robin",), f, o, x) for n, who, o, x in ARMS for f in ("hang", "frozen")]
MIT += [(f"mit-{n}", "both", "vllm", ("round_robin",), f, o, x) for n, o, x in (("default", "", ""), ("off", "--gate off", ""), ("on5", "--gate 1", CB5), ("v2", "--gate 2", CB5)) for f in ("none", "slow") if (n, f) != ("off", "slow")]
MIT += [(f"mit-{n}-{l}", "both", "vllm", ("round_robin",), "none", f"{o} {lo}", x) for l, lo in LONG for n, o, x in (("default", "", ""), ("on5", "--gate 1", CB5), ("v2", "--gate 2", CB5))]
MIT += [(f"mit-{n}", "both", "vllm", ("cache_aware",), f, o, x) for n, o, x in (("default", "", ""), ("on5", "--gate 1", CB5), ("v2", "--gate 2", CB5)) for f in ("hang", "frozen")]
MIT += [(f"mit-{n}-rate2", "both", "vllm", ("round_robin",), "hang", o + " --rate 2", x) for n, o, x in (("default", "", ""), ("on5", "--gate 1", CB5), ("v2", "--gate 2", CB5))]
# On real servers a run is given up and repeated if the first token takes over 0.3 seconds before the fault: then the computer is too busy.
QUIET = " --max-first .3"
MIT += [(f"mitreal-{n}", who, "real", ("round_robin",), f, o + QUIET, x) for n, who, o, x in ARMS if n != "on" for f in ("hang", "frozen")]
MIT += [(f"mitreal-{n}", "both", "real", ("round_robin",), f, o + QUIET, x) for n, o, x in (("default", "", ""), ("on5", "--gate 1", CB5), ("v2", "--gate 2", CB5)) for f in ("none", "slow")]
MIT += [(f"mitreal-{n}-long", "both", "real", ("round_robin",), "none", o + " --long .1 --long-words 1800" + QUIET, x) for n, o, x in (("default", "", ""), ("on5", "--gate 1", CB5), ("v2", "--gate 2", CB5))]
# A larger model with a graphics card per server, see pod.sh. CAPACITY and WORDS are measured there before the first counted run.
CAP, WORDS = float(os.environ.get("CAPACITY", 100)), os.environ.get("WORDS", "6000"); SERIES = os.environ.get("ENGINE", "real")
A3 = (("default", "", ""), ("health", "", HEALTH), ("v3", "--gate 3", CB5)); A2 = (A3[0], A3[2])
POD = [(f"pod1-{n}", who, SERIES, ("round_robin",), f, o + QUIET, x) for n, who, o, x in [a for a in ARMS if a[0] in ("default", "health", "req3")] + [("v3", "both", "--gate 3 --after 25", CB5)] for f in ("hang", "frozen")]
POD += [(f"pod2-{n}-longblock", "both", SERIES, ("round_robin",), "none", f"{o} --long .02 --long-words {WORDS}", x) for n, o, x in A3]
POD += [(f"pod2-{n}-long", "both", SERIES, ("round_robin",), "none", f"{o} --long .1 --long-words 1800", x) for n, o, x in A2]
POD += [(f"pod3-{n}-load{s}", "both", SERIES, ("round_robin",), f, f"{o} --words 100 --rate {round(CAP * s / 100)}" + (" --after 25" if f == "hang" and n != "default" else ""), x) for s in (70, 50, 90) for f in ("hang", "none") for n, o, x in A3 if (n, f) != ("health", "none")]
POD += [("pod3-v2-load70", "both", SERIES, ("round_robin",), "hang", f"--gate 2 --words 100 --rate {round(CAP * .7)} --after 25", CB5)]      # version 2 again, only reported
POD += [(f"pod4-{n}", "both", SERIES, ("round_robin",), "none", o + QUIET, x) for n, o, x in (("default", "", ""), ("off", "--gate off", ""), ("v3", "--gate 3", CB5))]
POD += [(f"pod5-{n}", "both", SERIES, ("round_robin",), "slow", o + QUIET, x) for n, o, x in A2]
MORE = {"pod2-default-longblock": 6, "pod2-v3-longblock": 6}      # not REPS runs
# Extra runs on the same computer, decided after the plan and after the first four judged series were seen. Reported, never judged. They are written to results-cards-extra.jsonl.
# The strongest settings the routers have themselves: a health check on /health_generate every second that takes a server out after one (fast1) or two (fast2) failures, with the short breaker time that the gate gets,
# under every load and fault of the judged runs. "slow5" and "v3" repeat the 5 second check and the gate next to it, at 20 requests a second. /health_generate is no real request: the engine loop answers it between two steps, and only an idle engine runs the model for it (vllm/v1/engine/core.py). "canary" is the vLLM router's --worker-canary-interval-secs, which only asks servers that have no requests.
FAST = "--health-check-endpoint /health_generate --health-check-interval-secs 1 --health-check-timeout-secs 1 --health-failure-threshold "
F2 = (("fast1", "", FAST + "1 " + CB5), ("fast2", "", FAST + "2 " + CB5)); F4 = F2 + (("slow5", "", HEALTH), ("v3", "--gate 3", CB5)); extra = lambda n, tag, f, o, x, who="both": (f"extra{n}-{tag}", who, SERIES, ("round_robin",), f, o, x)
EXTRA = [extra(1, n, f, o + (" --after 25" if n == "v3" else " --after 15") + QUIET, x) for f in ("hang", "frozen") for n, o, x in F4] + [extra(1, n, "none", o + QUIET, x) for n, o, x in F2]
EXTRA += [extra(1, "canary", "hang", "--after 15" + QUIET, "--worker-canary-interval-secs 1 --health-check-timeout-secs 1 --health-failure-threshold 1 " + CB5, "vllm")]
EXTRA += [extra(2, f"{n}-longblock", "none", f"--long .02 --long-words {WORDS}", x) for n, _, x in F2] + [extra(2, f"{n}-long", "none", "--long .1 --long-words 1800", x) for n, _, x in F2]
def at_load(n, s, arms): return [extra(n, f"{a}-load{s}", f, f"{o} --words 100 --rate {round(CAP * s / 100)}" + (" --after 15" if f == "hang" else ""), x) for f in ("hang", "none") for a, o, x in arms]
EXTRA += at_load(3, 70, F2)
# 4: hang while every prompt has about 16,000 bytes of English, client gives up after 8 or 60 seconds, with the gate, without it and with the fast check.
EXTRA += [extra(4, f"{n}-client{t}", "hang", f"{o} --long 1 --long-words 2700 --english --rate 3 --timeout {t} --after 25", x) for t in (8, 60) for n, o, x in A2 + F2]
# 5: request timeout with the short breaker time. 6: hangs of random length (random.Random(20261225).uniform(20, 40)), one run each, so that recovery does not always fall on the same moment of the gate's 5 seconds.
EXTRA += [extra(5, "req3cb5", "hang", "--after 25" + QUIET, "--request-timeout-secs 3 " + CB5)]
SECS = [37.8, 38.6, 39.9, 35.0, 25.2, 23.4]; EXTRA += [extra(6, f"v3-{s}s", "hang", f"--gate 3 --after 25 --secs {s}" + QUIET, CB5) for s in SECS]
EXTRA += at_load(7, 50, F2) + at_load(8, 90, F2) + [extra(9, n, "slow", QUIET, x) for n, _, x in F2]
# 10: added when the first 14 extra runs were seen. The fast check with the hang at six moments spread over its second (--warm) and of the lengths of 6, because the others always hit the same moment.
WARM = [5, 5.17, 5.33, 5.5, 5.67, 5.83]; EXTRA += [extra(10, f"{n}-{s}s", "hang", f"--after 15 --secs {s} --warm {w}" + QUIET, x) for s, w in zip(SECS, WARM) for n, _, x in F2]
# 11: does the fast check take out servers that are only busy? 90% load and the longest prompts, no fault. Only the most sensitive setting.
EXTRA += [extra(11, "fast1-busy", "none", f"--words 100 --rate {round(CAP * .9)} --long .02 --long-words {WORDS}", F2[0][2])]
MORE.update({f"extra10-{n}-{s}s": 1 for s in SECS for n in ("fast1", "fast2")})
MORE.update({f"extra6-v3-{s}s": 1 for s in SECS} | {f"extra2-{n}-longblock": 6 for n in ("fast1", "fast2")})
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
    *MIT, *POD, *EXTRA,
    ("cb3", "both", "vllm", ("round_robin",), "cut", "", "--cb-failure-threshold 3"),
]
def key(r): return tuple(r[k] for k in ("version", "engine", "policy", "fault", "tag", "rep"))
def load(): return [json.loads(l) for l in open(OUT)] if os.path.exists(OUT) else []

def run(kind, builds):
    todo = []
    for rep in range(1, max(REPS, *MORE.values()) + 1 if REPS > 1 else 2):
        if kind == "run":
            if rep > REPS: break
            todo.append(("direct", "", "", "vllm", "round_robin", "none", "", rep, "", ""))
            todo += [(r, v, b, "vllm", pol, f, "", rep, "", "") for f in FAULTS for pol in POLICIES for v, r, b in builds]
        else:
            todo += [(r, v, b, e, pol, f, tag, rep, o, x) for tag, who, e, pols, f, o, x in CHECKS if (tag in TAGS or tag.split("-")[0] + "*" in TAGS if TAGS else not tag.startswith(("real", "twin", "mit", "pod", "extra"))) and rep <= MORE.get(tag, REPS) for pol in pols for v, r, b in builds if who in ("both", r)]
    done = {key(r) for r in load() if "error" not in r}
    todo = [t for t in todo if (t[1], t[3], t[4], t[5], t[6], t[7]) not in done]; q = queue.Queue(); [q.put(t) for t in todo]
    print(len(todo), "runs to do", flush=True)
    def lane(n):
        while True:
            if time.monotonic() > STOP: return
            try: r, v, b, e, pol, f, tag, rep, o, x = q.get_nowait()
            except queue.Empty: return
            c = [sys.executable, str(HERE / "run.py"), "--router", r, "--version", v, "--engine", e, "--policy", pol, "--fault", f, "--tag", tag,
                 "--rep", str(rep), "--port", str(PORT + 100 * n), "--out", OUT, *(["--bin", b] if b else []), *o.split(), *DRY, *(["--", *x.split()] if x else [])]
            z = subprocess.run(c, capture_output=True, text=True)
            if z.returncode: print("FAILED", c, z.stderr[-300:], flush=True)
            if z.returncode and e == "real": print("stopped, a server may be gone", flush=True); return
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
