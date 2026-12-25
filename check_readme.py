"""Checks every number in README.md against the raw results. Fails if one is wrong, or if one is neither measured nor listed under SETTINGS.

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
    out.append(f"{span(lost)} in each run of version 2")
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

def verdicts(version):
    import judge
    lines = []; judge.judge(judge.load(version), judge.FILES[version][0], lines.append); return lines

def facts():
    """Text that must be in the README, built from the raw results."""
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
    out += gate_facts()
    # what one stuck real server says
    assert {r["server"]: r["/v1/chat/completions/render"] for r in probe if "server" in r} == dict(stock=403, scaleout=200)
    return out

# numbers that are choices, versions or names, not measurements
SETTINGS = ["vLLM 0.35.0", "SMG 1.18.0 and main `7d1f72bc`, vLLM router 0.1.18.1 and main `44aecf3`", "| smg-1.18.0 | smg-main | vllm-0.1.18.1 | vllm-main |", "600 requests at 20 a second", "for 30 seconds", "after 8 seconds",
    "over 1 second", "3 runs each", "broken server 150 requests, so 150 means", "SmolLM2-135M", "RTX 4060 Ti and 6 CPU cores", "(0.1.18.1 gave the same picture)", "Conversations of 10 turns", "404, 405 or 501",
    "Since v0.32 vLLM answers 403", "Adding 403", "answered 404", "(1000)", "`/health` said 200", "every 5 seconds", "Every 5 seconds", "`/health_generate` every 5 s |", "Gate 1 | Gate 2 | Back after, gate 2", "Version 1:", "Version 2 also", "(2 seconds, more", "get a 503", "600 requests, round_robin", "says 200, so", "more than 10 ms between runs", "Version 1 also met", "Prompts that take 9 seconds to read, 3 times slower", "`--cb-timeout-duration-secs 5`", "10 seconds after", "For version 2 of", "the 6 threads", "missing in 3 series", "every 10 seconds", "260 second fault", "round_robin, 3 runs", "20 requests a second", "250 in 12 hours", "HTTP 500", "answers 20 times slower",
    "Ubuntu 24.04 under WSL2, 6 of 24 threads", "1 run each"]

def main(path=HERE / "README.md"):
    text = pathlib.Path(path).read_text(); left = re.sub(r"```.*?```", " ", text, flags=re.S); bad = []
    for x in sorted(facts(), key=len, reverse=True):
        if x not in text: bad.append("not in the README, or different: " + x)
        left = left.replace(x, " ")
    measured = len(facts())
    for x in SETTINGS:
        if x not in text: bad.append("listed under SETTINGS but gone from the README: " + x)
        left = left.replace(x, " ")
    left = re.sub(r"\[[^\]]*\]\([^)]*\)|`[\w./-]+:\d+`|^\d+\. ", " ", left, flags=re.M)      # links, code lines, list numbers
    for l in left.splitlines():
        if re.search(r"(?<![A-Za-z_])\d", l): bad.append("number without a source: " + l.strip()[:600])
    print("\n".join(bad) or f"all numbers agree with the raw results ({measured} statements)"); return bool(bad)
if __name__ == "__main__": sys.exit(main(*sys.argv[1:]))
