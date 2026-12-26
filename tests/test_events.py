"""The findings from the routers' own logs, and how they are read."""
import events

LOG = """2026-01-01 00:00:00  INFO http_request{method=POST path=/v1/chat/completions}: ready
2026-01-01 00:00:03  INFO http_request{method=POST path=/v1/chat/completions}: first of the run
2026-01-01 00:00:10  INFO \x1b[2mx\x1b[0m: Worker status transition worker_url=http://127.0.0.1:9601 old=Ready new=NotReady
2026-01-01 00:00:13  INFO x: Worker status transition worker_url=http://127.0.0.1:9601 old=NotReady new=Failed
2026-01-01 00:00:20  INFO x: Worker overload veto set worker_url=http://127.0.0.1:9602 overloaded=true waiting_requests=9 kv_pressure=0.4
2026-01-01 00:00:20  INFO x: Worker overload veto set worker_url=http://127.0.0.1:9603 overloaded=true waiting_requests=8 kv_pressure=0.4
2026-01-01 00:00:30  INFO x: Worker overload veto cleared worker_url=http://127.0.0.1:9602 overloaded=false waiting_requests=0 kv_pressure=0.4
2026-01-01 00:00:31  INFO x: Worker status transition worker_url=http://127.0.0.1:9601 old=Failed new=Ready
"""

def test_a_log_is_read():
    m = events.marks(LOG); assert m == [[2, 1, "down", None], [12, 2, "busy", 9], [12, 3, "busy", 8], [22, 2, "free", 0], [23, 1, "up", None]]
    assert events.alone(m) == [[12, 22, 4]] and events.alone([]) == []

def test_breakers_are_counted():
    line = "INFO x: Circuit breaker state transition: {} worker_url=http://127.0.0.1:9601\n"
    assert events.opened("".join(line.format(x) for x in ("closed -> \x1b[1mopen", "open -> half_open", "half_open -> open", "half_open -> closed"))) == 2 and events.opened(LOG) == 0

def test_the_two_findings():
    f = events.findings(); assert f["check"] == 258 and f["opened"] == 0 and f["others"] > 0 and f["marked_by_default"] == 0
    assert {k[1:]: v for k, v in f["alone"].items() if f["failed"][k] > 600} == {("extra8-fast1-load90", "hang", 3): [[22, 32, 4]], ("extra8-fast2-load90", "hang", 2): [[22, 32, 4]]}
    assert all(v and v[0][0] > 30 for k, v in f["alone"].items() if f["failed"][k] < 600)

def test_the_times_agree_with_the_results():
    """run.py noted on its own clock when a check took a server out. Both are whole seconds, so they may differ by one."""
    runs = {events.key(r): r for r in events.results()}; n = 0
    for r in events.load(events.FILE.name):
        if "marks" in r and "taken_out" in runs[events.key(r)]:
            a, b = [(m[0], m[1] - 1) for m in r["marks"] if m[2] == "down"], runs[events.key(r)]["taken_out"]; n += 1; assert len(a) == len(b) and all(abs(x[0] - y[0]) <= 1 and x[1] == y[1] for x, y in zip(a, b)), r
    assert n == 6
