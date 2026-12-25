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
    # what one stuck real server says
    assert {r["server"]: r["/v1/chat/completions/render"] for r in probe if "server" in r} == dict(stock=403, scaleout=200)
    return out

# numbers that are choices, versions or names, not measurements
SETTINGS = ["vLLM 0.35.0", "SMG 1.18.0 and main `7d1f72bc`, vLLM router 0.1.18.1 and main `44aecf3`", "| smg-1.18.0 | smg-main | vllm-0.1.18.1 | vllm-main |", "600 requests at 20 a second", "for 30 seconds", "after 8 seconds",
    "over 1 second", "3 runs each", "broken server 150 requests, so 150 means", "SmolLM2-135M", "RTX 4060 Ti and 6 CPU cores", "(0.1.18.1 gave the same picture)", "Conversations of 10 turns", "404, 405 or 501",
    "Since v0.32 vLLM answers 403", "Adding 403", "answered 404", "(1000)", "says 200 during a hang", "`/health` said 200", "every 5 seconds", "every 10 seconds", "260 second fault", "round_robin, 3 runs", "20 requests a second", "250 in 12 hours", "HTTP 500", "Answers 20 times slower",
    "Ubuntu 24.04 under WSL2, 6 of 24 threads", "1 run each", "issue #788"]

def main(path=HERE / "README.md"):
    text = pathlib.Path(path).read_text(); left = re.sub(r"```.*?```", " ", text, flags=re.S); bad = []
    for x in facts():
        if x not in text: bad.append("not in the README, or different: " + x)
        left = left.replace(x, " ")
    measured = len(facts())
    for x in SETTINGS:
        if x not in text: bad.append("listed under SETTINGS but gone from the README: " + x)
        left = left.replace(x, " ")
    left = re.sub(r"\[[^\]]*\]\([^)]*\)|`[\w./-]+:\d+`|^\d+\. ", " ", left, flags=re.M)      # links, code lines, list numbers
    for l in left.splitlines():
        if re.search(r"(?<![A-Za-z_])\d", l): bad.append("number without a source: " + l.strip()[:200])
    print("\n".join(bad) or f"all numbers agree with the raw results ({measured} statements)"); return bool(bad)
if __name__ == "__main__": sys.exit(main(*sys.argv[1:]))
