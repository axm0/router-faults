"""Checks the measured numbers in REPORT.md against the raw results. Fails if one is wrong, or if one is neither measured nor listed under SETTINGS.

python check_readme.py
"""
import json, pathlib, re, sys

HERE = pathlib.Path(__file__).resolve().parent
def load(name): return [json.loads(l) for l in open(HERE / name)]
def fmt(x): return f"{x:g}"
def span(v): v = list(v); assert v, "no runs"; return fmt(min(v)) if min(v) == max(v) else f"{fmt(min(v))} to {fmt(max(v))}"

def pick(rows, n=None, **want):
    """The runs that match. n is how many there must be for each router version, policy and conversation type."""
    got = [r for r in rows if "error" not in r and all(r.get(k) in v if isinstance(v, (tuple, set)) else r.get(k) == v for k, v in want.items())]
    groups = {}
    for r in got: k = tuple(r.get(x) for x in ("version", "policy", "fault", "tag", "engine", "server", "render", "route")); groups[k] = groups.get(k, 0) + 1
    if not got or n and set(groups.values()) != {n}: raise SystemExit(f"expected {n} runs each for {want}, found {groups}")
    return got

def gate_facts():
    """The table and the sentences about gate.py."""
    old, new, real = load("results-mitigation.jsonl"), load("results-mitigation-v2.jsonl"), load("results-mitigation-real.jsonl"); out = []; RR = "round_robin"
    f = lambda rows, k="failed": span(r[k] for r in rows)
    for fault in ("hang", "frozen"):
        for v, name in (("vllm-main", "vLLM router"), ("smg-main", "SMG")):
            for where, kind, one, two in (("fake", "mit", old, new), ("real", "mitreal", real, real)):
                get = lambda rows, arm: pick(rows, 3, tag=f"{kind}-{arm}", version=v, fault=fault, policy=RR)
                out.append(f"| `{fault}` | {name} | {where} | {f(get(two, 'default'))} | {f(get(two, 'health'))} | {f(get(one, 'on5'))} | {f(get(two, 'v2'))} | {f(get(two, 'v2'), 'back_after')} s |")
    stuck = dict(fault=("hang", "frozen"), policy=RR); lost = [r["caught"] for rows, tag in ((new, "mit-v2"), (real, "mitreal-v2")) for r in pick(rows, 3, tag=tag, **stuck)]
    out.append(f"{span(lost)} in each run of version 2"); out.append(f"The {span(lost)} per run are few only")
    a, b = (pick(rows, 3, tag=tag, **stuck) for rows, tag in ((new, "mit-req3"), (real, "mitreal-req3"))); assert {r["back_after"] for r in a + b} == {None}
    out.append(f"`--request-timeout-secs 3` alone lost {f(a)} ({f(b)} on real vLLM)")
    delay = load("results-delay.jsonl"); m = lambda tag: {round(1000 * r["first_fault"]) for r in pick(delay, 3, tag=tag)}; assert len(m("delay-on")) == len(m("delay-none")) == 1
    # what the rule in judge.py says about each version
    said = {n: [l for l in lines if l.startswith("FAIL") and l != "FAIL"] for n, lines in ((n, verdicts(n)) for n in "12")}
    ms = lambda l: int(re.search(r"([+-]\d+) ms", l)[1]); late = [ms(l) for l in said["1"] if "  3. " in l and "fake" in l]
    assert len(late) == 2 and [l for l in said["1"] if "longblock" in l and "smg-main" in l and "taken out 1 times" in l] and len(said["1"]) == 3, said["1"]
    out.append(f"it added {span(late)} ms to the first token on a very busy computer, where the limit was 10 ({m('delay-on').pop() - m('delay-none').pop()} ms on a quiet Mac), and once took out a healthy server")
    get = lambda rows, tag, v=("vllm-main", "smg-main"), **k: pick(rows, 3, tag=tag, version=v, **k)
    a, b = (max(r["failed"] for r in get(new, t, "smg-main")) for t in ("mit-v2-longblock", "mit-default-longblock"))
    assert [l for l in said["2"] if "longblock" in l and "smg-main" in l and "taken out 0 times" in l] and len(said["2"]) == 1, said["2"]
    out.append(f"{a} of 600 requests failed with it and {b} without")
    quiet = [ms(l) for l in verdicts("2") if "fake" in l and re.search(r"  [345]\. ", l)]
    out.append(f"added {span(quiet)} ms")
    slow = [get(new, t, "smg-main") for t in ("mit-v2-longslow", "mit-default-longslow")]
    out.append(f"SMG lost {f(slow[0])} of 1200 requests with it and {f(slow[1])} without")
    ca = pick(old, 3, tag="mit-on5", version="vllm-main", policy="cache_aware"); few = pick(new, 3, tag="mit-v2", version="vllm-main", policy="cache_aware")
    assert not any(r["gate_events"] for r in few); out.append(f"only {f([r for r in few if r['fault'] == 'hang'], 'to_bad')} requests reach the stuck server")
    out.append(f"With the default of 60 seconds the server came back after {f(pick(old, 3, tag='mit-on'), 'back_after')} seconds.")
    assert not any("real vLLM" in l for n in said for l in said[n])
    big = dict(server="real-gpu", route="chat", policy="cache_aware", opening=4000); conv = load("results-affinity.jsonl"); at = lambda rows: span(round(r["ttft_later_turns"], 2) for r in rows)
    cached = lambda rows: span(round(100 * r["found_in_cache"]) for r in rows); a, b = (pick(conv, 3, render=m, **big) for m in ("stock", "scaleout"))
    tokens = {round(r["prompt_tokens"] / r["requests"], -2) for r in a + b}; assert tokens == {4400}
    out.append(f"about 4,400 tokens a stock server found {cached(a)}% in its cache and took {at(a)} s, `--enable-scale-out` found {cached(b)}% and took {at(b)} s")
    return out

def card_facts():
    """The section about the 7 billion parameter model with a card per server. All counts are requests of a run's 30 seconds with the fault, lowest to highest run."""
    import judge
    rows = load("results-cards.jsonl"); out = []; two = (("vllm-main", "vLLM router"), ("smg-main", "SMG")); f = lambda x, k="failed": span(r[k] for r in x); pc = lambda x: span(round(100 * r["failed"] / r["sent"], 1) for r in x)
    get = lambda tag, v, fault="none", n=3: pick(rows, n, tag=tag, version=v, fault=fault, engine="real"); mid = lambda x: sorted(r["first_fault"] for r in x)[len(x) // 2]
    outs = lambda x: sum(e[2] == "out" for r in x for e in r["gate_events"]); add = lambda a, b: round(1000 * (mid(a) - mid(b)))
    step = [r for r in load("results-cards-measured.jsonl")]; cap = step[-1]["capacity"]; words = [r for r in step if r.get("words") == step[-1]["words"] and "tokens" in r][-1]
    out.append(f"its load went up to {max(r['load'] for r in rows)} at times"); out.append(f"The sender was never more than {max(r['lag_max'] for r in rows):.2f} seconds late. round_robin")
    out.append(f"{len(rows)} runs"); out.append(f"{words['words']:,} words ({words['tokens']:,} tokens), which one server reads in {span(words['first_token'])} seconds"); out.append(f"{cap} requests a second for the four servers")
    a, b, c = (pick(rows, 3, tag=f"pod1-{arm}", version=tuple(v for v, _ in two), fault=("hang", "frozen"), engine="real") for arm in ("default", "health", "v3"))
    out.append(f"with default settings {f(a)} of 600 failed, with the 5 second check {f(b)}, with the gate {f(c)}. The server got traffic again after {f(c, 'back_after')} s with the gate")
    for l in (50, 70, 90):
        for v, name in two:
            a, b, c = (get(f"pod3-{arm}-load{l}", v, "hang") for arm in ("default", "health", "v3")); d, e = (get(f"pod3-{arm}-load{l}", v) for arm in ("v3", "default")); assert {r["rate"] for r in a + b + c + d + e} == {round(cap * l / 100)}
            out.append(f"| {l}%, {round(cap * l / 100)} a second | {name} | {pc(a)}% | {pc(b)}% | {pc(c)}% | {f(c, 'back_after')} s | {add(d, e):+} ms |"); assert not outs(d)
    old = [r for v, _ in two for r in get("pod3-v2-load70", v, "hang")]; out.append(f"Version 2 at 70% load: taken out {outs(old)} times in {len(old)} runs, {pc(old)}% failed")
    for tag, name, n in (("-longblock", "3 second prompts, 2% of requests", 6), ("-long", "1,800 word prompts, 10% of requests", 3)):
        for v, router in two: a, b = (get(f"pod2-{arm}{tag}", v, n=n) for arm in ("v3", "default")); out.append(f"| {name} | {router} | {n} | {f(b)} | {f(a)} | {sum(r['failed'] for r in b)} | {sum(r['failed'] for r in a)} |"); assert not outs(a)
    d = [add(get("pod4-v3", v), get("pod4-default", v)) for v, _ in two]; out.append(f"no fault: it added {span(d)} ms")
    slow = [r for v, _ in two for r in get("pod5-v3", v, "slow")]; assert not outs(slow)
    lines = []; assert not judge.judge_cards(rows, lines.append); failed = [l for l in lines if l.startswith("FAIL") and l != "FAIL"]; passed = [l for l in lines if l.startswith("PASS")]
    out.append(f"It passed {len(passed)} of {len(passed) + len(failed)} points"); out.append(f"({len(passed)} of {len(passed) + len(failed)} points)"); assert len(failed) == 2 and all("vllm-main" in l and "taken out 0 times" in l for l in failed)
    a, b = (max(r["failed"] for r in get(f"pod2-{arm}-longblock", "vllm-main", n=6)) for arm in ("v3", "default")); out.append(f"{a} of 600 failed in the worst run with the gate, {b} without")
    a, b, c, d = (sorted(r["failed"] for r in get(f"pod5-{arm}", v, "slow")) for v in ("vllm-main", "smg-main") for arm in ("v3", "default")); assert a[:2] == [0, 0] and b == [0, 0, 0] == c and d[:2] == [0, 0]; out.append(f"in one of 3 runs {a[2]} requests failed with the gate, none without. On SMG it was the other way round, {d[2]} in one run without it")
    verdict = {}      # (point, router) -> pass or fail, in the order the judge prints them
    for l in passed + failed: _, n, v, what = re.match(r"(\w+)\s+(\d)\. ([\w-]+), (.*?): ", l).groups(); verdict.setdefault((n, what + (", back" if "traffic again" in l else "")), {})[v] = l[:4].lower()
    assert all(len(x) == 2 for x in verdict.values()), verdict
    assert {(what, v) for (_, what), x in verdict.items() for v in x if x[v] == "fail"} == {("prompts that hold up the server", "vllm-main"), ("slow", "vllm-main")}, verdict
    step_secs = 2048 * sorted(words["first_token"])[len(words["first_token"]) // 2] / words["tokens"]; out.append(f"2,048 prompt tokens per step on a card of this size, about {step_secs:.1f} seconds here")
    p99 = lambda arm: span(r["p99"] for v, _ in two for fault in ("hang", "frozen") for r in get(f"pod1-{arm}", v, fault)); over = lambda arm: span(r["over_1s"] for v, _ in two for fault in ("hang", "frozen") for r in get(f"pod1-{arm}", v, fault))
    out.append(f"{over('v3')} of 600 took over a second, and the slowest 1% took {p99('v3')} seconds or more. With the health check it was {over('health')} and {p99('health')}")
    caught = [r["caught"] for v, _ in two for fault in ("hang", "frozen") for r in get("pod1-v3", v, fault)] ; out.append(f"{span(caught)} answers per run that were already streaming")
    s = [r["failed"] for v, _ in two for r in get("pod5-default", v, "slow")]; out.append(f"a server 20 times slower: {span(r['failed'] for r in slow)} of 600 failed with it and {span(s)} without")
    return out

def extra_facts():
    """The runs added after the plan: the routers' own strongest settings and what a review asked for. Never judged."""
    rows = load("results-cards-extra.jsonl"); main = load("results-cards.jsonl"); cap = load("results-cards-measured.jsonl")[-1]["capacity"]; two = (("vllm-main", "vLLM router"), ("smg-main", "SMG")); out = [f"{len(rows)} extra runs"]; f = lambda x, k="failed": span(r[k] for r in x)
    get = lambda tag, v, fault="hang", n=3, rows=rows: pick(rows, n, tag=tag, version=v, fault=fault, engine="real")
    def back(x): v = [r["back_after"] for r in x if r["back_after"] is not None]; return "no traffic" if not v else span(v) + " s" + (f", {len(x) - len(v)} without" if len(v) < len(x) else "")
    healthy = lambda x: sum(s != (0 if r["fault"] in ("hang", "frozen") else None) for r in x for _, s in r["taken_out"])
    # the summary at the top: hang and frozen, both routers together
    vs = tuple(v for v, _ in two); both = lambda arm: get(f"extra1-{arm}", vs, ("hang", "frozen")); base = pick(main, 3, tag="pod1-default", version=vs, fault=("hang", "frozen")); arms = [base, *(both(a) for a in ("slow5", "fast2", "fast1", "v3"))]
    row = lambda name, cells: out.append(f"| {name} | " + " | ".join(cells) + " |")
    row("Failed, of 600", [f(x) for x in arms]); row("Server gets traffic again after", ["-"] + [f(x, "back_after") + " s" for x in arms[1:]]); row("Answers that took over a second", [f(x, "over_1s") for x in arms])
    for n, l in ((7, 50), (3, 70), (8, 90)):
        x = [get(t, vs, rows=q) for t, q in ((f"pod3-default-load{l}", main), (f"pod3-health-load{l}", main), (f"extra{n}-fast2-load{l}", rows), (f"extra{n}-fast1-load{l}", rows), (f"pod3-v3-load{l}", main))]; assert len({r["sent"] for y in x for r in y}) == 1
        row(f"Failed at {l}% load, of {x[0][0]['sent']:,}", [f(y) for y in x])
        if l < 90: row(f"Slowest 1% of the answers at {l}% load", [span(round(r["p99"], 1) for r in y) + " s" for y in x])
        else:
            at = {(name, v): [r for r in y if r["version"] == v] for name, y in zip(("base", "slow5", "fast2", "fast1", "v3"), x) for v in vs}; q = lambda name, v, k="failed": f(at[name, v], k)
            out.append(f"On the vLLM router the 5 second check did best, {q('slow5', 'vllm-main')} of 1,350 failed, then the 1 second one with {f(at['fast2', 'vllm-main'] + at['fast1', 'vllm-main'])} (probably because the other three are overloaded sooner), then default settings with {q('base', 'vllm-main')}, and the gate was worst with {q('v3', 'vllm-main')}")
            out.append(f"On SMG the 1 second check lost {f(at['fast2', 'smg-main'] + at['fast1', 'smg-main'])}, the 5 second one {q('slow5', 'smg-main')}, the gate {q('v3', 'smg-main')}")
            whole = [r["failed"] + r["after_failed"] for n_ in ("slow5", "fast2", "fast1") for r in at[n_, "smg-main"]]; assert min(whole) > max(r["failed"] + r["after_failed"] for r in at["base", "smg-main"]); out.append(f"every one of the {len(whole)} lost more than default settings, {span(whole)}"); out.append(f"in all {len(whole)} runs, if the failures just after")
            tail = [r["after_failed"] for n_ in ("slow5", "fast2", "fast1") for r in at[n_, "smg-main"]]; out.append(f"in {sum(t > 0 for t in tail)} of {len(tail)} runs with a check another {span(t for t in tail if t)} failed after the server was back"); assert not any(r["after_failed"] for r in at["v3", "smg-main"])
    # every arm next to each other. The gate, the default and the 5 second check at higher load and with long prompts come from the judged runs.
    for fault in ("hang", "frozen"):
        for v, name in two: out.append(f"| `{fault}`, 20 a second | {name} | " + " | ".join(f(get(f"extra1-{a}", v, fault)) for a in ("slow5", "fast2", "fast1", "v3")) + f" | {back(get('extra1-fast1', v, fault))} | {back(get('extra1-v3', v, fault))} |")
    for n, l in ((7, 50), (3, 70), (8, 90)):
        for v, name in two: out.append(f"| `hang`, {l}% load | {name} | " + " | ".join(f(x) for x in (get(f"pod3-health-load{l}", v, rows=main), get(f"extra{n}-fast2-load{l}", v), get(f"extra{n}-fast1-load{l}", v), get(f"pod3-v3-load{l}", v, rows=main))) + f" | {back(get(f'extra{n}-fast1-load{l}', v))} | {back(get(f'pod3-v3-load{l}', v, rows=main))} |")
    # without a hang: what a check costs that is too eager. Failed requests over all runs, and how often a healthy server was taken out
    for tag, name, n in (("-longblock", "3 second prompts", 6), ("-long", "1,800 word prompts", 3)):
        for v, router in two:
            base, gate = (get(f"pod2-{a}{tag}", v, "none", n, main) for a in ("default", "v3")); x2, x1 = (get(f"extra2-{a}{tag}", v, "none", n) for a in ("fast2", "fast1"))
            out.append(f"| {name}, no fault | {router} | {n} | " + " | ".join(str(sum(r["failed"] for r in x)) for x in (base, x2, x1, gate)) + f" | {healthy(x2)} | {healthy(x1)} | {sum(e[2] == 'out' for r in gate for e in r['gate_events'])} |")
    calm = [r for r in rows if r["fault"] == "none" and "error" not in r and "-long" not in r["tag"] and not r["tag"].startswith("extra11-")]; out.append(f"short prompts and no fault, {len(calm)} runs: {sum(r['failed'] for r in calm)} failed, healthy servers taken out {healthy(calm)} times")
    busy = [r for v, _ in two for r in get("extra11-fast1-busy", v, "none")]; out.append(f"90% load with the 3 second prompts, {len(busy)} runs: healthy servers taken out {healthy(busy)} times")
    hit = {a: [r for v in vs for r in rows if r["tag"].startswith(f"extra10-{a}-") and r["version"] == v and "error" not in r] for a in ("fast1", "fast2")}; assert {len(x) for x in hit.values()} == {12}
    out.append(f"{f(hit['fast1'])} failed with one failure and {f(hit['fast2'])} with two, traffic again after {f(hit['fast1'] + hit['fast2'], 'back_after')} s")
    slow = [r for a in ("fast1", "fast2") for v, _ in two for r in get(f"extra9-{a}", v, "slow")]; out.append(f"Slow server: {f(slow)} of 600 failed with the fast check")
    c = get("extra1-canary", "vllm-main"); out.append(f"`--worker-canary-interval-secs 1` lost {f(c)} of 600")
    for t in (8, 60):
        for v, name in two: x = [get(f"extra4-{a}-client{t}", v) for a in ("default", "fast2", "fast1", "v3")]; out.append(f"| {t} s | {name} | " + " | ".join(f(y) for y in x) + f" | {sum(any(e[2] == 'out' and e[1] == 0 for e in r['gate_events']) for r in x[3])} of 3 |")
    for v, name in two: x = get("extra5-req3cb5", v); out.append(f"{name} {f(x)}, {back(x)}")
    many = {v: [r for r in rows if r["tag"].startswith("extra6-") and r["version"] == v and "error" not in r] for v, _ in two}; assert {len(x) for x in many.values()} == {6} and not any(r["failed"] for x in many.values() for r in x)
    for v, name in two: out.append(f"{name} {back(many[v])}")
    out.append(f"Over other moments it was {f(hit['fast1'])} failed with one failure and {f(hit['fast2'])} with two")
    out.append(f"{len(hit['fast1'] + hit['fast2'])} more runs moved it")
    out.append(f"Its load was at most {max(r['load'] for r in rows)} then, and up to {max(r['load'] for r in main)} before")
    out.append(f"{fmt(min(r['secs'] for r in many['smg-main']))} to {fmt(max(r['secs'] for r in many['smg-main']))} seconds")
    return out

def event_facts():
    """The two findings from the routers' own logs."""
    import events
    f = events.findings(); assert f["opened"] == 0 == f["marked_by_default"] and f["others"] > 0; out = [f"no breaker opened in any of the {f['check']} runs with a check"]
    worst = sorted(f["alone"], key=lambda k: -f["failed"][k])[:2]; rest = [k for k in f["alone"] if k not in worst]
    first = lambda k: min(at for at, _, what, _ in f["marks"][k] if what == "busy"); spans = {tuple(x) for k in worst for x in f["alone"][k]}; assert len(spans) == 1 and len({first(k) for k in worst}) == 1; a, b, _ = spans.pop()
    assert all(sum(m[2] == "busy" and m[0] == first(k) for m in f["marks"][k]) == 1 for k in worst)
    out.append(f"In the two worst runs, {' and '.join(str(n) for n in sorted(f['failed'][k] for k in worst))} failed, one server was marked at second {first(worst[0])} of the fault"); out.append(f"At second {a} the marks changed places, and until second {b} only one server was left")
    assert all(x[0] > 30 for k in rest for x in f["alone"][k]); out.append(f"In the other {len(rest)} runs with a check no server was marked before second {min(first(k) for k in rest)}, and one server alone was left only after second 30")
    return out

def old_facts():
    """What else the older runs show: waiting, slow servers, a more patient client."""
    f, new, real, first = load("results.jsonl"), load("results-mitigation-v2.jsonl"), load("results-mitigation-real.jsonl"), load("results-real.jsonl"); out = []; stuck = dict(fault=("hang", "frozen"), policy="round_robin"); g = lambda rows, k: span(r[k] for r in rows)
    for pol in ("round_robin", "power_of_two", "cache_aware"): out.append(f"| {pol} | " + " | ".join(g(pick(f, 3, tag=t, fault="hang", policy=pol, version=v, engine="vllm"), "failed") for v in ("smg-main", "vllm-main") for t in ("", "client60")) + " |")
    out.append(f"{g(pick(f, 3, tag='', fault='restart'), 'caught')} per `restart` run here and {g(pick(first, 3, tag='real-gpu', fault='restart'), 'caught')} on real vLLM")
    gate, health = pick(new, 3, tag="mit-v2", **stuck), pick(new, 3, tag="mit-health", **stuck); r1 = lambda rows: span(round(r["p99"], 1) for r in rows)
    assert {round(r["p99"], 2) for r in health} == {.27} or span(round(r["p99"], 2) for r in health) == "0.27", health
    out.append(f"{g(gate, 'over_1s')} of 600 took over a second on fake servers, and the slowest 1% took {r1(gate)} seconds or more. With the health check it was 0.27, but there {g(health, 'failed')} failed. On real vLLM the slowest 1% took {r1(pick(real, 3, tag='mitreal-v2', **stuck))} seconds or more")
    assert {r["failed"] for r in real if r.get("fault") == "slow" and "error" not in r} == {150}; out.append("On real vLLM 150 of 600 requests to a server 20 times slower failed with it and without it")
    sg = pick(f, 3, tag="reqtimeout", version="vllm-main", engine="sglang"); out.append(f"lost {g(sg, 'failed')} of 600 to a hung SGLang server ({g(sg, 'over_1s')} took over a second)")
    x = [r for rows in (new, real) for r in pick(rows, 3, tag=("mit-v2", "mitreal-v2", "mitreal-on5"), **stuck)]; probes = [[e[0] for e in r["gate_events"] if e[2] == "probe"] for r in x]
    out.append(f"{span(round(p[1] - p[0], 1) for p in probes)} seconds apart"); return out

def verdicts(version):
    import judge
    lines = []; judge.judge(judge.load(version), judge.FILES[version][0], lines.append); return lines

def facts():
    """Text that must be in the report, built from the raw results."""
    f = load("results.jsonl"); real = load("results-real.jsonl"); conv = load("results-affinity.jsonl"); probe = load("results-probe.jsonl"); out = []
    vs = ("smg-1.18.0", "smg-main", "vllm-0.1.18.1", "vllm-main"); RR, P2, CA = "round_robin", "power_of_two", "cache_aware"
    # the first table
    for fault in ("hang", "frozen", "slow", "cut"):
        for pol in (RR, P2, CA):
            cells = [span(r["over_1s" if fault == "slow" else "failed"] for r in pick(f, 3, tag="", fault=fault, policy=pol, version=v)) for v in vs]
            out.append(f"| `{fault}` | {pol} | " + " | ".join(cells) + " |")
    assert not any(r["failed"] for r in pick(f, tag="", fault="slow"))
    assert {r["failed"] for r in pick(f, tag="", fault="none")} == {0}
    lost = [(r["version"], r["policy"], r["fault"], r["failed"]) for r in pick(f, tag="", fault=("error", "restart")) if r["failed"]]
    assert lost == [("vllm-main", P2, x, 1) for x in ("error", "restart")], lost
    out.append("had none either, except 1 in one run each on vllm-main with power_of_two")
    out.append(f"never more than {max(r['lag_max'] for r in pick(f, tag='')):.2f} seconds late")
    # real servers and fake ones at the same speed
    def pair(fault, pol, v="vllm-main"): return [span(r["failed"] for r in pick(real, 3, tag=t, fault=fault, policy=pol, version=v)) for t in ("real-gpu", "twin-gpu")]
    assert {r["failed"] for r in pick(real, tag=("real-gpu", "twin-gpu"), fault=("none", "restart"))} == {0}
    out.append("| `none`, `restart` | both | 0 | 0 |")
    for fault in ("hang", "frozen", "slow", "cut"):
        for pol in (RR, CA): out.append(f"| `{fault}` | {pol} | " + " | ".join(pair(fault, pol)) + " |")
    for pol in (RR, CA): out.append(f"| `cut`, SMG main | {pol} | " + " | ".join(pair("cut", pol, "smg-main")) + " |")
    p50 = lambda rows: span(round(r["p50"], 2) for r in rows)
    out.append(f"take {p50(pick(real, tag='real-gpu', fault='none'))} seconds per answer, the first fake ones {p50(pick(f, tag='', fault='none'))}.")
    a, b = pair("slow", CA, "vllm-0.1.18.1"); out.append(f"`slow` with cache_aware on 0.1.18.1, {a} real and {b} fake")
    fr = pick(real, 3, tag="real-gpu", fault="frozen", policy=CA)
    out.append(f"from {span(round(r['first_before'], 2) for r in fr)} seconds to {span(round(r['first_fault'], 2) for r in fr)}, and {span(r['over_1s'] for r in fr)} of 600 requests took over a second")
    for r in pick(real, tag=("real-gpu", "real-gpu-scaleout"), fault="hang"): assert set(r["health"]) == {"200"} and len(r["gauges"]) == 1, r
    for r in pick(real, tag=("real-gpu", "real-gpu-scaleout"), fault="frozen"): assert set(r["health"]) == {"timeout"}, r
    rs = pick(real, 3, tag="real-gpu", fault="restart"); out.append(f"In {sum(r['after_to_bad'] == 0 for r in rs)} of {len(rs)} `restart` runs")
    # conversations
    def row(rows): return (f"{span(r['touched_mean'] for r in rows)}", span(round(100 * r["found_in_cache"]) for r in rows) + "%", span(round(r["ttft_later_turns"], 2) for r in rows) + " s")
    two = ("vllm-0.1.18.1", "vllm-main"); std = dict(policy=CA, together=4, opening=900, extra="")
    for mode, name in (("stock", "stock"), ("scaleout", "`--enable-scale-out`")): out.append(f"| {name} | " + " | ".join(row(pick(conv, 3, server="real", render=mode, version=two, **std))) + " |")
    fake = dict(std, opening=60)
    out.append(f"The fake server gave {span(r['touched_mean'] for r in pick(conv, 3, server='fake', render='403', version=two, **fake))} and {span(r['touched_mean'] for r in pick(conv, 3, server='fake', render='scaleout', version=two, **fake))}.")
    out.append(f"the first token took {span(round(r['ttft_later_turns'], 2) for r in pick(conv, 3, server='real-gpu', **std))} s either way")
    assert {r["touched_mean"] for r in pick(conv, 3, server="fake", render="404", route=("chat", "completions"), version=two, **fake)} == {1}
    assert min(r["touched_mean"] for r in pick(conv, 3, server="fake", render="404", route="tools", version=two, **fake)) > 3
    fix = lambda v, route: {round(r["touched_mean"], 2) for r in pick(conv, 3, server="real", render="stock", version=v, route=route, **std)}
    assert fix("vllm-538", ("chat", "tools", "completions")) == {1} == fix("vllm-fix", ("chat", "completions")) and min(fix("vllm-fix", "tools")) > 3
    # the checks behind the conclusions
    def c(k, tag, v, pol=RR, fault="hang", eng="vllm", n=3): return span(r[k] for r in pick(f, n, tag=tag, version=v, policy=pol, fault=fault, engine=eng))
    out.append(f"With that set to 3, a hung vLLM server still cost {c('failed', 'reqtimeout', 'vllm-main')} requests, and {c('failed', 'reqtimeout', 'smg-main')} on SMG.")
    assert c("over_1s", "prep50", "vllm-main", CA, "frozen") == "0"; out.append("With 50 no request took over a second.")
    out.append(f"drop the server, after {span(round(r['last_failed_at']) for r in pick(f, 3, tag='long', version='vllm-main', policy=CA))} seconds by default")
    rt = lambda v: pick(f, 12, tag="retry", version=v); assert sum(r["failed"] for r in rt("smg-main")) == 0
    out.append(f"1 failed request in {sum(r['failed'] == 1 for r in rt('vllm-main'))} of {len(rt('vllm-main'))} short runs. SMG skips servers it already tried and had none in {len(rt('smg-main'))}.")
    so = lambda rows: span(r["failed"] for r in rows)
    out.append(f"a hang costs {so(pick(f, 3, tag='scaleout', fault='hang'))} requests ({so(pick(real, 3, tag='real-gpu-scaleout', fault='hang'))} with real vLLM)")
    h = pick(f, 3, tag="health"); out.append(f"ended it after {span(r['last_failed_at'] for r in h)} seconds ({so(h)} failures, not {so(pick(f, tag='', fault='hang', policy=RR))})")
    out.append(f"`--power-of-two-load-metric requests` brings {c('failed', '', 'smg-main', P2)} failures down to {c('failed', 'p2creq', 'smg-main', P2)}, `--load-monitor-interval 1` to {c('failed', 'poll1', 'smg-main', P2)}.")
    assert c("failed", "wedge1", "smg-main") == "150"
    out.append(f"neither breaker opens ({so(pick(f, 3, tag='half'))} failures each)")
    out.append(f"did not stop, {so(pick(f, 3, tag='long', fault='hang', engine='vllm') + pick(f, 3, tag='long', fault='cut', version='vllm-main'))} of 2600 failed.")
    out.append(f"stopped after {span(round(r['last_failed_at']) for r in pick(f, 3, tag='long', fault='frozen', policy=RR) + pick(f, 3, tag='long', engine='sglang'))} seconds")
    out.append(f"SMG lost {c('failed', 'long', 'smg-main', fault='cut')} to `cut`.")
    out += gate_facts() + card_facts() + extra_facts() + event_facts() + old_facts()
    # what one stuck real server says
    assert {r["server"]: r["/v1/chat/completions/render"] for r in probe if "server" in r} == dict(stock=403, scaleout=200)
    return out

# numbers that are choices, versions or names, not measurements
SETTINGS = ["vLLM 0.35.0", "SMG 1.18.0 and main `7d1f72bc`, vLLM router 0.1.18.1 and main `44aecf3`", "| smg-1.18.0 | smg-main | vllm-0.1.18.1 | vllm-main |", "600 requests at 20 a second", "for 30 seconds", "after 8 seconds",
    "over 1 second", "3 runs each", "broken server 150 requests, so 150 means", "SmolLM2-135M", "RTX 4060 Ti and 6 CPU cores", "(0.1.18.1 gave the same picture)", "Conversations of 10 turns", "404, 405 or 501",
    "Since v0.32 vLLM answers 403", "Adding 403", "answered 404", "(1000)", "`/health` said 200", "every 5 seconds", "`/health_generate` every 5 s |", "Gate 1 | Gate 2 | Back after, gate 2", "Version 1:", "Version 2 also", "(2 seconds, more", "it waits 5 seconds and tries", "get a 503", "600 requests, round_robin", "says 200, so", "more than 10 ms between runs", "Version 1 also met", "Prompts that take 9 seconds to read, 3 times slower", "`--cb-timeout-duration-secs 5`", "10 seconds after", "For version 2 of", "the 6 threads", "missing in 3 series", "every 10 seconds", "260 second fault", "round_robin, 3 runs", "20 requests a second", "250 in 12 hours", "HTTP 500", "answers 20 times slower",
    "Ubuntu 24.04 under WSL2, 6 of 24 threads", "1 run each",
    # the runs with a card per server: how they were set up
    "vLLM 0.35.0, and the ones", "7 billion parameter model.", "7 billion parameter model, a graphics card", "hung or frozen for 30 seconds", "both routers, 3 runs of each", "Check every 5 s | Every 1 s, out after 2 failures | Every 1 s, out after 1 | Gate 3 |", "The 1 second checks are not", "the 5 second check and the gate were run again", "against the default and the 5 second check",
    "start with the 1 second check", "--health-check-interval-secs 1 --health-check-timeout-secs 1 --health-failure-threshold 2`", "as with the 5 second check", "the 1 second checks ran 4 to 5 hours after", "70 GB or more it is 8,192 or 16,384", "its slowest 1% of answers", "before you use 1 second", "gets a 503", "at 50 and 70% load `hang`", "At 90% only no fault", "Out after 1 failure loses fewer", "at up to 70% load and with short prompts", "prompts of about 16,000 bytes and clients that give up after 8 seconds",
    "- At 90% load three servers cannot", "The slowest 1% is of the answers", "Versions 1 and 2 ran at", "version 2 at 70% load above", "- The 1 second check was added", "judged runs from 4 to 5 hours earlier", "**Version 3", "### Version 3, with a 7 billion parameter model", "Qwen2.5-7B-Instruct, each with its own RTX PRO 4000 Blackwell (24 GB)", "Default | Gate 3 | Default, all runs | Gate 3, all runs |", "**At 90% load the gate loses more",
    "missed the 8 seconds", "give up after 1 second and have the breaker time of 5 seconds", "the 5 second check and the gate are from the judged runs", "| Every 5 s | Every 1 s, 2 failures | Every 1 s, 1 failure | Gate 3 | Back after, 1 failure | Back after, gate 3 |", "- **At 90% load:** three", "looks every 10 seconds", "6 runs each: traffic", "where in its 5 seconds",
    "| Default | 1 s, 2 failures | 1 s, 1 failure | Gate 3 | Taken out, 2 failures | Taken out, 1 failure | Taken out, gate 3 |", "That includes 90% load", "with 1 failure allowed", "every prompt has about 16,000 bytes, 3 requests a second, 90 requests per run", "clients that give up after 8 seconds are gone", "| Default | 1 s, 2 failures | 1 s, 1 failure | Gate 3 | Runs in which",
    "`--request-timeout-secs 3` with the breaker at 5 seconds, not 60", "loses more than with 60", "### Versions 1 and 2", "**Do not use version 2.**", "Above about 8,000 bytes of prompts a second", "Every fault lasted 30 seconds", "Two finished runs of version 1", "Other version 1 runs", "are 20 tokens long", "default of 60 seconds, which", "7 billion parameters is still small", "answers of 20 tokens", "- Version 3 was only tried", "that version 2 stops working at higher load",
    "The runs with Qwen2.5-7B: a rented computer with four RTX PRO 4000 Blackwell and 32 processor cores", "gives up after 60 seconds, as many do", "| Policy | smg-main, 8 s | smg-main, 60 s | vllm-main, 8 s | vllm-main, 60 s |", "0.27, but there", "/health_generate --health-check-interval-secs 1", "The 5 second check keeps the default of 60",
    "**Why SMG swings at 90% load:** it marks a server as busy when 8 requests wait there", "Default and gate 3 are from the judged runs", "On SMG at 90% load more failed after that", "about 16,000 bytes and clients", "LiteLLM has a limit", "vLLM answers 200 before the first token", "the vLLM router's own `--request-timeout-secs 3` was enough", "Gate 3 | Back after, gate 3 | Added delay |", "Gate 3 | Back after, gate 3 |", "version 3 exists", "version 3 needed anything"]

def main(path=HERE / "REPORT.md", summary=HERE / "README.md"):
    text = pathlib.Path(path).read_text(); left = re.sub(r"```.*?```", " ", text, flags=re.S); bad = []
    for x in sorted(facts(), key=len, reverse=True):
        if x not in text: bad.append("not in the report, or different: " + x)
        left = left.replace(x, " ")
    measured = len(facts())
    for x in SETTINGS:
        if x not in text: bad.append("listed under SETTINGS but gone from the report: " + x)
        left = left.replace(x, " ")
    left = re.sub(r"\[[^\]]*\]\([^)]*\)|`[\w./-]+:\d+`|^\d+\. ", " ", left, flags=re.M)      # links, code lines, list numbers
    for l in left.splitlines():
        if re.search(r"(?<![A-Za-z_])\d", l): bad.append("number without a source: " + l.strip()[:600])
    # The overview quotes a subset of the verified benchmark table.
    overview = pathlib.Path(summary).read_text()
    for line in overview.splitlines():
        if line.startswith("|") and line not in text.splitlines():
            bad.append("README row differs from report: " + line)
    print("\n".join(bad) or f"all numbers agree with the raw results ({measured} statements)"); return bool(bad)
if __name__ == "__main__": sys.exit(main(*sys.argv[1:]))
