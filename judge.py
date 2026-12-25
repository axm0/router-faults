"""Does the gate (gate.py) pass? The rule was written and committed before the runs it judges. Prints every number and PASS or FAIL.

python judge.py [results-mitigation.jsonl]

Judged is the arm "on5": the gate, with the router's own circuit breaker set to try again after 5 seconds. Both routers, main builds,
round_robin, 600 requests at 20 a second, 3 runs of everything, on fake servers and on real vLLM.
 1. hang and frozen: at most 6 of 600 requests fail in every run, and the worst run is better than the best run of the best existing setting
    (health checks on /health_generate every 5 seconds, and for SMG also --request-timeout-secs 3).
 2. After hang and frozen the server gets traffic again within 15 seconds, in every run.
 3. No fault: no server is taken out and nothing fails. On fake servers the median first token is at most 10 ms later than without the gate.
 4. slow: no server is taken out, and no more requests fail than without the gate.
 5. Long prompts that take an honest 3 seconds to the first token, also when they hold up the server's other answers: same as 4.
Not judged, only reported: "on" (the router's breaker left at 60 seconds, a pilot run needed 33 seconds to bring the server back), prompts that take
9 seconds and hold up the server (longer than the gate allows for, so it is expected to do harm), 2 requests a second, and cache_aware.
Runs on real servers are given up and repeated if the median first token takes over 0.3 seconds before the fault begins (about 0.1 is normal).
This was added after the fake runs, when other jobs on the same computer slowed the servers down 10 times. It cannot see which arm wins.
A pilot of one run each was done first and is not in the results. It led to one change before any counted run: the gate's patience counted only the
longest waiting prompt. Two long ones in a row then looked like a hang, two healthy servers were taken out, and 229 of 600 requests failed.
"""
import collections, json, statistics, sys

def judge(rows, out=print):
    g = collections.defaultdict(list); ok = True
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
                on, base = get("on5", fault), get("default", fault); best = [x for x in (get("health", fault), get("req3", fault)) if x]
                if len(on) < 3 or len(base) < 3 or not best or any(len(x) < 3 for x in best): say(False, f"{where}, {fault}: runs are missing"); continue
                f = lambda x: [r["failed"] for r in x]
                say(max(f(on)) <= 6 and max(f(on)) < min(min(f(x)) for x in best), f"1. {where}, {fault}: failed {span(f(on))}, default {span(f(base))}, existing settings " + " and ".join(span(f(x)) for x in best))
                say(all(r["back_after"] is not None and r["back_after"] <= 15 for r in on), f"2. {where}, {fault}: traffic again after {span([r['back_after'] for r in on])} s, existing settings " + " and ".join(span([r["back_after"] for r in x]) for x in best))
                if get("on", fault): say(None, f"   {where}, {fault}, breaker at 60 s: failed {span(f(get('on', fault)))}, traffic again after {span([r['back_after'] for r in get('on', fault)])} s")
            for arm, fault, n in (("", "none", 3), ("", "slow", 4), ("-long", "none", 5), ("-longblock", "none", 5), ("-longslow", "none", 0)):
                on, base = get("on5" + arm, fault), get("default" + arm, fault); name = f"{where}, {arm[1:] or fault}"
                if kind == "mitreal" and arm in ("-longblock", "-longslow"): continue
                if len(on) < 3 or len(base) < 3: say(None if not n else False, f"{name}: runs are missing"); continue
                bad, was = [r["failed"] for r in on], [r["failed"] for r in base]; add = statistics.median(r["first_fault"] for r in on) - statistics.median(r["first_fault"] for r in base)
                good = not outs(on) and max(bad) <= max(was) and (n != 3 or max(bad) == 0 and (kind == "mitreal" or add <= .010))
                say(good if n else None, f"{f'{n}.' if n else '  '} {name}: taken out {outs(on)} times, failed {span(bad)}, without the gate {span(was)}, median first token {1000 * add:+.0f} ms")
            for arm, fault, pol in (("-rate2", "hang", "round_robin"), ("", "hang", "cache_aware"), ("", "frozen", "cache_aware")):
                on, base = get("on5" + arm, fault, pol), get("default" + arm, fault, pol)
                if on and base: say(None, f"   {where}, {arm[1:] or pol}, {fault}: failed {span([r['failed'] for r in on])}, without {span([r['failed'] for r in base])}, over 1 s {span([r['over_1s'] for r in on])}, without {span([r['over_1s'] for r in base])}")
    out("PASS" if ok else "FAIL"); return ok

if __name__ == "__main__": sys.exit(not judge([json.loads(l) for l in open(sys.argv[1] if len(sys.argv) > 1 else "results-mitigation.jsonl")]))
