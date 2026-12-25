"""How a reply is judged and how a run is counted. No clocks and no network here, so it can be tested on its own."""
import datetime, re
TOKENS = 20                      # the fake server sends this many

def verdict(status, text, real=False):
    """What was wrong with a finished reply. "" means nothing."""
    if status != 200: return f"http {status}"
    if '"error"' in text: return "error in stream"
    if "[DONE]" not in text or not real and text.count('"delta"') < TOKENS: return "cut, no error"
    return ""

def middle(v): v = sorted(x for x in v if x is not None); return round(v[len(v) // 2], 3) if v else None

def summary(rows, t_on, secs):
    """rows: one dict per request with phase (before, fault, after), at (when it was sent), why, first (seconds to the first token or None) and took.
    t_on is when the fault began, secs how long it lasted."""
    d = [r for r in rows if r["phase"] == "fault"]; good = sorted(r["took"] for r in d if not r["why"]); why = {}
    for r in d:
        if r["why"]: why[r["why"]] = why.get(r["why"], 0) + 1
    pre = [r for r in rows if r["phase"] == "before" and r["why"]]; lost = [r["at"] - t_on for r in d if r["why"]]; long = [r for r in d if r.get("long")]
    first = lambda phase: middle(r["first"] for r in rows if r["phase"] == phase and not r["why"])
    out = dict(sent=len(d), failed=len(lost), why=why, last_failed_at=round(max(lost), 1) if lost else None, failed_last_10s=sum(x > secs - 10 for x in lost),
        p50=middle(good), p99=round(good[int(len(good) * .99)], 3) if good else None, over_1s=sum(x > 1 for x in good),
        before_failed=sum(r["at"] < t_on - 1 for r in pre), caught=sum(r["at"] >= t_on - 1 for r in pre),      # caught: under way when the fault began
        after_failed=sum(1 for r in rows if r["phase"] == "after" and r["why"]), first_before=first("before"), first_fault=first("fault"),
        lost_at=sorted(round(r["at"] - t_on, 1) for r in rows if r["why"]))      # every phase, in seconds from the start of the fault
    if long: out.update(long_sent=len(long), long_failed=sum(bool(r["why"]) for r in long), long_first=middle(r["first"] for r in long if not r["why"]))
    return out

def taken_out(log, ports, t0):
    """When a router's own health check took a server out, from its log: [[seconds after t0, server], ...]. Log times are UTC, whole seconds."""
    out = []
    for line in re.sub(r"\x1b\[[0-9;]*m", "", log).splitlines():
        m = re.search(r"Worker http://127\.0\.0\.1:(\d+) marked unhealthy", line) or re.search(r"worker_url=http://127\.0\.0\.1:(\d+) old=Ready new=(?!Ready)", line)
        if m: at = datetime.datetime.fromisoformat(line[:19]).replace(tzinfo=datetime.timezone.utc).timestamp(); out.append([round(at - t0), ports.index(int(m[1]))])
    return out
