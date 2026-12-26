"""What the routers' own logs say about two findings in the README. The logs are too large to keep here, router-events.jsonl has the part that matters.

python events.py                       recompute both findings
python events.py extract LOG_FOLDER    make router-events.jsonl again from the full logs

One line per run of results-cards.jsonl and results-cards-extra.jsonl:
opened   how often the router logged that a circuit breaker opened
marks    only for SMG at 90% load with a hang: [seconds after the fault began, server 1 to 4, what, requests waiting there]
         what is busy or free (SMG's mark for a server with 8 waiting requests), down or up (its health check). Server 1 is the one that hangs. Whole seconds, as in the log.
"""
import datetime, json, pathlib, re, sys
HERE = pathlib.Path(__file__).resolve().parent; FILE = HERE / "router-events.jsonl"; KEY = ("version", "tag", "fault", "rep")

def load(name): return [json.loads(l) for l in open(HERE / name)]
def results(): return load("results-cards.jsonl") + load("results-cards-extra.jsonl")
def key(r): return tuple(r[k] for k in KEY)

def opened(log): return len(re.findall(r"Circuit breaker state transition: \w+ -> open\b", re.sub(r"\x1b\[[0-9;]*m", "", log)))

def marks(log):
    """The marks and health changes in a log of SMG. The runs send 5 seconds of traffic before the fault, after a pause of at least 2 seconds that follows the first test requests."""
    lines = [l for l in re.sub(r"\x1b\[[0-9;]*m", "", log).splitlines() if re.match(r"\d{4}-\d\d-\d\d ", l)]; when = lambda l: datetime.datetime.fromisoformat(l[:19]).timestamp()
    sent = [when(l) for l in lines if "POST path=/v1/chat/completions" in l]; t0 = next(b for a, b in zip(sent, sent[1:]) if b - a >= 2) + 5; out = []
    for l in lines:
        m = re.search(r"overload veto (set|cleared) worker_url=\S+:\d+(\d) .*?waiting_requests=(\d+)", l); h = re.search(r"status transition worker_url=\S+:\d+(\d) old=(\w+) new=(\w+)", l)
        if m: out.append([round(when(l) - t0), int(m[2]), "busy" if m[1] == "set" else "free", int(m[3])])
        if h and (h[2] == "Ready") != (h[3] == "Ready"): out.append([round(when(l) - t0), int(h[1]), "up" if h[3] == "Ready" else "down", None])
    return out

def alone(marks):
    """The times in which only one server in use was not marked as busy: [[from, to, server], ...]"""
    busy, down, since, out = set(), set(), None, []
    for at, server, what, _ in marks + [[None, 0, "", None]]:
        left = {1, 2, 3, 4} - busy - down
        if len(left) == 1 and since is not None and at is not None and at > since: out.append([since, at, *left])
        {"busy": busy.add, "free": busy.discard, "down": down.add, "up": down.discard}.get(what, lambda s: None)(server); since = at
    return out

def extract(folder):
    logs = {p.name: p for p in pathlib.Path(folder).rglob("*.txt")}
    with open(FILE, "w") as f:
        for r in results():
            log = logs[f"{r['router']}-{r['version']}-{r['engine']}-{r['policy']}-{r['fault']}-{r['tag']}-{r['rep']}.txt"].read_text(errors="replace"); row = {k: r[k] for k in KEY} | {"opened": opened(log)}
            if r["router"] == "smg" and r["fault"] == "hang" and r["tag"].endswith("load90"): row["marks"] = marks(log)
            f.write(json.dumps(row) + "\n")

def findings():
    """The numbers behind both sentences in the README."""
    rows = {key(r): r for r in load(FILE.name)}; runs = {key(r): r for r in results()}; assert rows.keys() == runs.keys() and len(runs) == len(results())
    check = [k for k, r in runs.items() if "--health-check-endpoint" in r["extra"]]; high = {k: r["marks"] for k, r in rows.items() if "marks" in r}; one = {k: alone(high[k]) for k in high if k in check}
    default = [m for k, m in high.items() if "-default-" in k[1]]; assert len(one) == 9 and len(default) == 3
    return dict(check=len(check), opened=sum(rows[k]["opened"] for k in check), others=sum(r["opened"] > 0 for r in rows.values()), alone=one, marks={k: high[k] for k in one}, failed={k: runs[k]["failed"] for k in one}, marked_by_default=sum(x[2] == "busy" for m in default for x in m))

if __name__ == "__main__":
    if sys.argv[1:2] == ["extract"]: extract(sys.argv[2])
    f = findings()
    print(f"Runs with a health check: {f['check']}. Breakers opened in them: {f['opened']}. Runs of other kinds in which one opened: {f['others']}.")
    print("SMG at 90% load with a hang, when only one server in use was not marked as busy (seconds after the fault began, its last request is sent at 30):")
    for k, spans in f["alone"].items(): print(f"  {k[1]}, run {k[3]}: " + ", ".join(f"{a} to {b} s, server {s}" for a, b, s in spans) + f". {f['failed'][k]} requests failed during the fault")
    print(f"Servers marked as busy with default settings: {f['marked_by_default']}")
