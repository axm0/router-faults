"""Draws the graphs in graphs/ from the raw results.

python graphs.py
"""
import collections, json, pathlib, re, statistics
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt

HERE = pathlib.Path(__file__).resolve().parent; INK, SOFT, GRID = "#191919", "#666666", "#e6e6e6"; BLUE, ORANGE, AQUA, PURPLE = "#257de0", "#f47230", "#00b894", "#7a4fbf"
plt.rcParams.update({"font.size": 10, "text.color": INK, "axes.labelcolor": SOFT, "xtick.color": SOFT, "ytick.color": SOFT, "axes.edgecolor": GRID, "font.family": "DejaVu Sans", "svg.hashsalt": "x"})
def load(name): return [r for r in map(json.loads, open(HERE / name)) if "error" not in r]
def bare(ax, axis):
    ax.spines[["top", "right"]].set_visible(False); ax.grid(axis=axis, color=GRID, linewidth=1); ax.set_axisbelow(True); ax.tick_params(length=0)

def over_time(rows, v="vllm-main", places=(("mit", "fake servers"), ("mitreal", "real vLLM")), gate=("v2", "version 2")):
    """Failed requests by the second they were sent in, default, best existing setting and gate. The line is the middle run, the band all of them."""
    arms = (("default", "default settings", BLUE), ("health", "/health_generate check every 5 s", ORANGE), (gate[0], f"gate, {gate[1]}", AQUA)); span = range(-5, 41)
    fig, axs = plt.subplots(len(places), 2, figsize=(10, 1.4 + 2.3 * len(places)), sharex=True, sharey=True, squeeze=False)
    for i, (kind, where) in enumerate(places):
        for j, fault in enumerate(("hang", "frozen")):
            ax = axs[i][j]; bare(ax, "y"); ax.axvspan(0, 30, color="#f3f3f3", zorder=0, linewidth=0); ax.set_title(f"{fault}, {where}", loc="left", fontsize=10.5)
            for n, (arm, label, color) in enumerate(arms):
                runs = [r for r in rows if (r["tag"], r["version"], r["fault"], r["policy"]) == (f"{kind}-{arm}", v, fault, "round_robin")]
                if len(runs) != 3: raise SystemExit(f"expected 3 runs of {kind}-{arm} {fault} {v}, found {len(runs)}")
                per = [collections.Counter(int(t // 1) for t in r["lost_at"]) for r in runs]; ys = [[p[s] for p in per] for s in span]
                ax.fill_between(span, [min(y) for y in ys], [max(y) for y in ys], step="post", color=color, alpha=.12, linewidth=0)
                ax.step(span, [statistics.median(y) for y in ys], where="post", color=color, linewidth=2, label=f"{label}", zorder=3 + n)
    axs[0][0].set_ylim(0, 6.5); axs[0][0].set_xlim(-5, 40); axs[0][0].text(15, 6.0, "one of four servers broken", ha="center", color=SOFT, fontsize=9)
    for ax in axs[-1]: ax.set_xlabel("seconds since the fault began")
    for ax in axs[:, 0]: ax.set_ylabel("failed requests per second")
    fig.legend(*axs[0][0].get_legend_handles_labels(), loc="upper left", bbox_to_anchor=(.06, .945), ncol=3, frameon=False)
    fig.suptitle("The gate stops the failures from a stuck server", x=.067, y=.985, ha="left", fontsize=13, fontweight="bold")
    fig.text(.067, .012, f"vLLM router main, round_robin, 20 requests a second. Line: middle of 3 runs, band: lowest to highest run.\nRequests are placed at the time they were sent. Those before 0 were being answered when the server got stuck.", color=SOFT, fontsize=8.5)
    fig.tight_layout(rect=(0, .045, 1, .92)); return fig

def by_load(rows, cap):
    """One hung server of four, 7B model with a card each: share of requests that fail, by load. Dot: middle run, line: lowest to highest run."""
    arms = (("default", "default settings", BLUE, -1.1), ("health", "check every 5 s", ORANGE, -.4), ("fast2", "check every 1 s (added later)", PURPLE, .4), ("v3", "gate, version 3", AQUA, 1.1)); loads = (50, 70, 90)
    fig, axs = plt.subplots(1, 2, figsize=(10, 3.9), sharey=True)
    for ax, (v, name) in zip(axs, (("vllm-main", "vLLM router"), ("smg-main", "SMG"))):
        bare(ax, "y"); ax.set_title(name, loc="left", fontsize=10.5); ax.set_xticks(loads, [f"{x}%\n{round(cap * x / 100)} a second" for x in loads]); ax.set_xlim(40, 100); ax.set_xlabel("load, as a share of what four servers can take")
        for arm, label, color, dx in arms:
            mids = []
            for x in loads:
                y = [100 * r["failed"] / r["sent"] for r in rows if "error" not in r and re.fullmatch(rf"(pod3|extra\d)-{arm}-load{x}", r["tag"]) and (r["version"], r["fault"]) == (v, "hang")]
                if len(y) != 3: raise SystemExit(f"expected 3 runs of {arm} at {x}% on {v}, found {len(y)}")
                ax.plot((x + dx,) * 2, (min(y), max(y)), color=color, linewidth=3, solid_capstyle="round", zorder=2); mids.append(statistics.median(y))
            ax.plot([x + dx for x in loads], mids, "o-", color=color, linewidth=1.5, markersize=8, markeredgecolor="white", markeredgewidth=1.5, zorder=3, label=label)
    axs[0].set_ylabel("requests that failed, %"); axs[0].set_ylim(bottom=-1)
    fig.legend(*axs[0].get_legend_handles_labels(), loc="upper left", bbox_to_anchor=(.02, .925), ncol=4, frameon=False)
    fig.suptitle("One hung server of four, by load", x=.025, y=.975, ha="left", fontsize=13, fontweight="bold")
    fig.text(.025, .015, "Real vLLM with Qwen2.5-7B, one RTX PRO 4000 Blackwell per server, round_robin. Dot: middle of 3 runs, line: lowest to highest run.\nThe 1 s check takes a server out after 2 failures.", color=SOFT, fontsize=8.5)
    fig.tight_layout(rect=(0, .08, 1, .9)); return fig

def by_fault(rows):
    """Failed requests for each fault and policy, both routers: a dot for the middle run, a line from the lowest to the highest."""
    builds = (("smg-main", "SMG", BLUE, .17), ("vllm-main", "vLLM router", ORANGE, -.17)); pols = ("round_robin", "power_of_two", "cache_aware")
    fig, axs = plt.subplots(1, 3, figsize=(10, 3.7), sharey=True)
    for ax, fault in zip(axs, ("hang", "frozen", "cut")):
        bare(ax, "x"); ax.set_title(fault, loc="left", fontsize=10.5); ax.set_xlim(-6, 218); ax.set_xticks((0, 50, 100, 150, 200)); ax.set_xlabel("failed of 600 requests")
        for v, label, color, dy in builds:
            for y, pol in enumerate(pols):
                x = [r["failed"] for r in rows if (r["tag"], r["version"], r["fault"], r["policy"]) == ("", v, fault, pol)]
                if len(x) != 3: raise SystemExit(f"expected 3 runs of {v} {fault} {pol}, found {len(x)}")
                ax.plot((min(x), max(x)), (2 - y + dy,) * 2, color=color, linewidth=3, solid_capstyle="round", zorder=2)
                ax.plot(statistics.median(x), 2 - y + dy, "o", color=color, markersize=9, markeredgecolor="white", markeredgewidth=1.5, zorder=3, label=label if not y else None)
                right = max(x) < 190; ax.annotate(str(statistics.median(x)), (max(x) if right else min(x), 2 - y + dy), xytext=(8 if right else -8, 0), textcoords="offset points", va="center", ha="left" if right else "right", fontsize=9, color=INK)
    axs[0].set_yticks((2, 1, 0), pols); axs[0].set_ylim(-.6, 2.6)
    fig.legend(*axs[0].get_legend_handles_labels(), loc="upper left", bbox_to_anchor=(.02, .925), ncol=2, frameon=False)
    fig.suptitle("What one broken server of four costs, by fault and policy", x=.025, y=.975, ha="left", fontsize=13, fontweight="bold")
    fig.text(.025, .015, "Fake servers, main builds. Dot: middle of 3 runs, line: lowest to highest run. 150 is the broken server's even share.", color=SOFT, fontsize=8.5)
    fig.tight_layout(rect=(0, .04, 1, .87)); return fig

if __name__ == "__main__":
    out = HERE / "graphs"; out.mkdir(exist_ok=True); cards = load("results-cards.jsonl"); cap = [json.loads(l)["capacity"] for l in open(HERE / "results-cards-measured.jsonl") if "capacity" in l][-1]
    by_fault(load("results.jsonl")).savefig(out / "by-fault.png", dpi=150); over_time(load("results-mitigation-v2.jsonl") + load("results-mitigation-real.jsonl")).savefig(out / "over-time.png", dpi=150)
    by_load(cards + load("results-cards-extra.jsonl"), cap).savefig(out / "by-load.png", dpi=150)
