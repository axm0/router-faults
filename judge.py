"""Does the gate (gate.py) pass? The rule was written and committed before the runs it judges. Prints every number and PASS or FAIL.

python judge.py 1|2|cards

Judged is one version of the gate ("on5" in the results is version 1, "v2" is version 2), with the router's own circuit breaker set to try again after 5 seconds. Both routers, main builds,
round_robin, 600 requests at 20 a second, 3 runs of everything, on fake servers and on real vLLM.
 1. hang and frozen: at most 6 of 600 requests fail in every run, and the worst run is better than the best run of the best existing setting
    (health checks on /health_generate every 5 seconds, and for SMG also --request-timeout-secs 3).
 2. After hang and frozen the server gets traffic again within 15 seconds, in every run.
 3. No fault: no server is taken out and nothing fails. On fake servers the median first token is at most 10 ms later than without the gate.
 4. slow: no server is taken out, and no more requests fail than without the gate.
 5. Long prompts that take an honest 3 seconds to the first token, also when they hold up the server's other answers: same as 4.
Not judged, only reported: "on" (version 1 with the router's breaker left at 60 seconds, a pilot run needed 33 seconds to bring the server back), prompts that take
9 seconds and hold up the server (longer than the gate allows for, so it is expected to do harm), 2 requests a second, and cache_aware.
Runs on real servers are given up and repeated if the median first token takes over 0.3 seconds before the fault begins (about 0.1 is normal).
This was added after the fake runs, when other jobs on the same computer slowed the servers down 10 times. It cannot see which arm wins.
Version 1 failed on fake servers: rule 3 on both routers, and rule 5 once on SMG. That stands. Version 2 changes one thing: prompts whose client gave up
still count as work for the server. It is judged by the same rule on fresh runs, with fresh runs of the default and the existing settings next to it.
Its rule was committed before its runs. For version 2 the computer had six threads reserved for this, for version 1 on fake servers it did not.
Added after the runs: prompts that hold up the server were run on fake servers only, so a PASS on real vLLM does not cover them.
A pilot of one run each was done first and is not in the results. It led to one change before any counted run: the gate's patience counted only the
longest waiting prompt. Two long ones in a row then looked like a hang, two healthy servers were taken out, and 229 of 600 requests failed.

"cards" judges version 3 on real vLLM with a 7 billion parameter model and a graphics card per server (pod.sh, results-cards.jsonl). Written before its runs.
Version 2 was planned for this. While trying the scripts out on fake servers it never acted on a hung server at 28 requests a second (210 of 840 failed, the same as without it): every new
request made it more patient, so it cannot work above about 8,000 bytes of prompts a second for each server. Version 3 counts only what was there
before a request or before the silence began, see gate.py. Everything else is the same. A first attempt at version 3 counted only what came before the request. On fake servers it took
healthy ones out that were reading long prompts, so it was changed.
Version 2 still runs with hang at 70% load, 3 runs, reported and not judged. Version 3 has not been judged on fake servers, only tried.
The gate runs with its default allowance, about 8,000 bytes of prompt a second. Slower servers are taken out although they work: seen while trying it on real vLLM on a processor. The long prompts are
random numbers, about one token for each byte, so a card that reads fewer than about 8,000 tokens a second can fail rule 5 for this reason. That would be a true result and is not changed afterwards.
Rules 1, 2, 4 and 5 are unchanged. What is different:
 3. The 10 ms limit on added delay now counts on real servers too, because nothing else runs on that computer.
 5. Prompts that hold up the server now run on real vLLM, as many words as it reads in 3 seconds. They get 6 runs with and without the gate, not 3. The rule compares the
    worst run with the worst run, so chance alone can fail it. That was known before the runs and the rule stays as it was. The totals over all runs are printed next to it.
 6. New, higher load. The capacity is measured first: the highest rate, going up by a quarter each time, at which nothing fails and the median first token is under 0.5 seconds,
    without router or gate, for 35 seconds. At 50 and 70% of it: with hang at most 1% of the requests fail in every run and less than in the best run of the health check setting, traffic again
    within 15 seconds; with no fault the same as rule 3. At 90% only the runs without a fault are judged, because three servers cannot carry 90% of what four can.
    With no fault "no failure" means no more than without the gate.
Missing runs count as not passed. If time or money runs short, series are dropped in this order: slow, 90% load, 50% load. Then those points are missing and the whole is not passed.
Only runs on real servers with the full 30 seconds count, no fake servers and no trial runs. Runs with an error (router not ready, too slow before the fault) are repeated, up to 6 tries.
Every prompt with added words starts with a random number of its own, so that no arm finds the prompts of the arm before it in the server's cache. The runs before this one did not have that.
The full list of runs, 210, is POD in matrix.py. CAPACITY and WORDS come from pod.sh measure, once, before the first counted run.
"""
import collections, json, pathlib, statistics, sys
HERE = pathlib.Path(__file__).resolve().parent

def judge(rows, arm="on5", out=print):
    g = collections.defaultdict(list); ok, ours = True, arm
    for r in rows:
        if "error" not in r: g[r["tag"], r["version"], r["fault"], r["policy"]].append(r)
    def span(v): v = ["never" if x is None else x for x in v]; n = [x for x in v if x != "never"]; return (f"{min(n)} to {max(n)}" if len(set(n)) > 1 else str(n[0]) if n else "") + (" or never" if n and len(n) < len(v) else "" if n else "never")
    def say(good, text):
        nonlocal ok
        if good is not None: ok &= bool(good)
        out(f"{'PASS' if good else 'none' if good is None else 'FAIL'}  {text}")
    outs = lambda x: sum(e[2] == "out" for r in x for e in r.get("gate_events", []))
    for kind in ("mit", "mitreal"):
        for v in ("vllm-main", "smg-main"):
            get = lambda arm, fault, pol="round_robin": g.get((f"{kind}-{arm}", v, fault, pol), [])
            where = f"{'fake servers' if kind == 'mit' else 'real vLLM'}, {v}"
            for fault in ("hang", "frozen"):
                on, base = get(ours, fault), get("default", fault); best = [x for x in (get("health", fault), get("req3", fault)) if x]
                if len(on) < 3 or len(base) < 3 or not best or any(len(x) < 3 for x in best): say(False, f"{where}, {fault}: runs are missing"); continue
                f = lambda x: [r["failed"] for r in x]
                say(max(f(on)) <= 6 and max(f(on)) < min(min(f(x)) for x in best), f"1. {where}, {fault}: failed {span(f(on))}, default {span(f(base))}, existing settings " + " and ".join(span(f(x)) for x in best))
                say(all(r["back_after"] is not None and r["back_after"] <= 15 for r in on), f"2. {where}, {fault}: traffic again after {span([r['back_after'] for r in on])} s, existing settings " + " and ".join(span([r["back_after"] for r in x]) for x in best))
                if get("on", fault): say(None, f"   {where}, {fault}, breaker at 60 s: failed {span(f(get('on', fault)))}, traffic again after {span([r['back_after'] for r in get('on', fault)])} s")
            for arm, fault, n in (("", "none", 3), ("", "slow", 4), ("-long", "none", 5), ("-longblock", "none", 5), ("-longslow", "none", 0)):
                on, base = get(ours + arm, fault), get("default" + arm, fault); name = f"{where}, {arm[1:] or fault}"
                if kind == "mitreal" and arm in ("-longblock", "-longslow"): continue
                if len(on) < 3 or len(base) < 3: say(None if not n else False, f"{name}: runs are missing"); continue
                bad, was = [r["failed"] for r in on], [r["failed"] for r in base]; add = statistics.median(r["first_fault"] for r in on) - statistics.median(r["first_fault"] for r in base)
                good = not outs(on) and max(bad) <= max(was) and (n != 3 or max(bad) == 0 and (kind == "mitreal" or add <= .010))
                say(good if n else None, f"{f'{n}.' if n else '  '} {name}: taken out {outs(on)} times, failed {span(bad)}, without the gate {span(was)}, median first token {1000 * add:+.0f} ms")
            for arm, fault, pol in (("-rate2", "hang", "round_robin"), ("", "hang", "cache_aware"), ("", "frozen", "cache_aware")):
                on, base = get(ours + arm, fault, pol), get("default" + arm, fault, pol)
                if on and base: say(None, f"   {where}, {arm[1:] or pol}, {fault}: failed {span([r['failed'] for r in on])}, without {span([r['failed'] for r in base])}, over 1 s {span([r['over_1s'] for r in on])}, without {span([r['over_1s'] for r in base])}")
    out("PASS" if ok else "FAIL"); return ok

def judge_cards(rows, out=print):
    g = collections.defaultdict(list); ok = True; f = lambda x, k="failed": [r[k] for r in x]
    for r in rows:
        if "error" not in r and r.get("engine", "real") == "real" and r.get("secs", 30) == 30: g[r["tag"], r["version"], r["fault"]].append(r)      # no fake servers, no dry runs
    def span(v): n = [x for x in v if x is not None]; return ("never" if not n else str(n[0]) if len(set(n)) == 1 else f"{min(n)} to {max(n)}") + (" or never" if n and len(n) < len(v) else "")
    def say(good, text):
        nonlocal ok
        if good is not None: ok &= bool(good)
        out(f"{'PASS' if good else 'none' if good is None else 'FAIL'}  {text}")
    outs = lambda x: sum(e[2] == "out" for r in x for e in r.get("gate_events", [])); mid = lambda x: statistics.median(f(x, "first_fault")); ms = lambda x: span([round(1000 * y) for y in f(x, "first_fault")])
    for v in ("vllm-main", "smg-main"):
        get = lambda tag, fault: g[tag, v, fault]
        def stuck(n, name, tags, fault, most, judged=True):
            on, base, *best = [get(t, fault) for t in tags]
            if any(len(x) < 3 for x in (on, base, *best)): return say(False if judged else None, f"{n}. {v}, {name}: runs are missing")
            good = all(r["failed"] <= most * r["sent"] for r in on) and max(f(on)) < min(min(f(x)) for x in best)
            say(good if judged else None, f"{n}. {v}, {name}: failed {span(f(on))} of {span(f(on, 'sent'))}, default {span(f(base))}, existing settings " + " and ".join(span(f(x)) for x in best))
            back = f(on, "back_after"); say(all(x is not None and x <= 15 for x in back) if judged else None, f"{n if n == 6 else 2}. {v}, {name}: traffic again after {span(back)} s, existing settings " + " and ".join(span(f(x, "back_after")) for x in best))
        def calm(n, name, a, b, fault, runs=3, none_fails=False, limit=None):
            on, base = get(a, fault), get(b, fault)
            if len(on) < runs or len(base) < runs: return say(False, f"{n}. {v}, {name}: runs are missing")
            add = 1000 * (mid(on) - mid(base)); good = not outs(on) and max(f(on)) <= (0 if none_fails else max(f(base))) and (limit is None or add <= limit)
            say(good, f"{n}. {v}, {name}: taken out {outs(on)} times, failed {span(f(on))}, without the gate {span(f(base))} (all runs {sum(f(on))} and {sum(f(base))}), median first token {add:+.0f} ms, {ms(on)} with and {ms(base)} without")
        for fault in ("hang", "frozen"): stuck(1, fault, ["pod1-v3", "pod1-default", "pod1-health"] + (["pod1-req3"] if v.startswith("smg") else []), fault, .01)
        calm(5, "prompts that hold up the server", "pod2-v3-longblock", "pod2-default-longblock", "none", 6); calm(5, "long prompts", "pod2-v3-long", "pod2-default-long", "none")
        h = get("pod2-health-longblock", "none"); say(None, f"   {v}, prompts that hold up the server, existing health check: failed {span(f(h))} in {len(h)} runs")
        old = get("pod3-v2-load70", "hang"); say(None, f"   {v}, 70% load, hang, version 2 of the gate: taken out {outs(old)} times, failed {span(f(old))} in {len(old)} runs")
        for load in (50, 70, 90):
            stuck(6, f"{load}% load, hang", [f"pod3-{a}-load{load}" for a in ("v3", "default", "health")], "hang", .01, load < 90)
            calm(6, f"{load}% load, no fault", f"pod3-v3-load{load}", f"pod3-default-load{load}", "none", limit=10)
        calm(3, "no fault", "pod4-v3", "pod4-default", "none", none_fails=True, limit=10); calm(4, "slow", "pod5-v3", "pod5-default", "slow")
        off, base = get("pod4-off", "none"), get("pod4-default", "none")
        if off and base: say(None, f"   {v}, no fault, gate that only passes on: median first token {1000 * (mid(off) - mid(base)):+.0f} ms")
    out("PASS" if ok else "FAIL"); return ok

FILES = {"1": ("on5", ("results-mitigation.jsonl", "results-mitigation-real.jsonl")), "2": ("v2", ("results-mitigation-v2.jsonl", "results-mitigation-real.jsonl"))}
def load(version): return [json.loads(l) for f in FILES[version][1] if (HERE / f).exists() for l in open(HERE / f)]
if __name__ == "__main__":
    if sys.argv[1] == "cards": sys.exit(not judge_cards([json.loads(l) for l in open(HERE / "results-cards.jsonl")]))
    sys.exit(not judge(load(sys.argv[1]), FILES[sys.argv[1]][0]))
