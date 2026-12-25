"""The counting, checked by hand on small made-up runs."""
import counting

GOOD = "".join('data: {"choices":[{"delta":{"content":"x"}}]}\n\n' for _ in range(20)) + "data: [DONE]\n\n"

def test_verdict():
    assert counting.verdict(200, GOOD) == ""
    assert counting.verdict(503, GOOD) == "http 503"
    assert counting.verdict(200, GOOD.replace("data: [DONE]\n\n", "")) == "cut, no error"
    assert counting.verdict(200, GOOD.replace('"delta"', '"other"', 1)) == "cut, no error"      # 19 tokens of 20
    assert counting.verdict(200, GOOD.replace('"delta"', '"other"', 1), real=True) == ""        # a real server may end early
    assert counting.verdict(200, 'data: {"error": {"message": "x"}}\n\n' + GOOD) == "error in stream"
    assert counting.verdict(200, "") == "cut, no error"

def req(phase, at, why="", first=0.05, took=0.25, **k): return dict(phase=phase, at=at, why=why, first=None if why else first, took=took, **k)

def test_summary_counts_only_the_fault():
    rows = [req("before", 95), req("before", 96, "timeout"), req("before", 99.5, "timeout"),              # the fault begins at 100
            req("fault", 100), req("fault", 101, "timeout", took=8), req("fault", 102, took=1.5), req("fault", 103, "http 500"), req("fault", 129, "timeout"),
            req("after", 131), req("after", 132, "timeout")]
    r = counting.summary(rows, 100, 30)
    assert (r["sent"], r["failed"], r["why"]) == (5, 3, {"timeout": 2, "http 500": 1})
    assert (r["before_failed"], r["caught"], r["after_failed"]) == (1, 1, 1)
    assert (r["last_failed_at"], r["failed_last_10s"]) == (29, 1)
    assert r["over_1s"] == 1                       # the slow good one, not the ones that failed
    assert r["lost_at"] == [-4, -0.5, 1, 3, 29, 32]
    assert "long_sent" not in r

def test_nothing_failed_and_nothing_worked():
    r = counting.summary([req("fault", 100 + i) for i in range(4)], 100, 30)
    assert (r["sent"], r["failed"], r["why"], r["last_failed_at"], r["p50"]) == (4, 0, {}, None, 0.25)
    r = counting.summary([req("fault", 100 + i, "timeout") for i in range(4)], 100, 30)
    assert (r["sent"], r["failed"], r["p50"], r["p99"], r["first_fault"]) == (4, 4, None, None, None)

def test_long_prompts_are_counted_apart():
    r = counting.summary([req("fault", 100), req("fault", 101, long=True, first=3), req("fault", 102, "timeout", long=True), req("before", 90, long=True)], 100, 30)
    assert (r["long_sent"], r["long_failed"], r["long_first"], r["sent"], r["failed"]) == (2, 1, 3, 3, 1)

def test_servers_taken_out_are_read_from_the_router_log():
    log = """2026-12-25 20:54:05  \x1b[33mWARN\x1b[0m vllm_router_rs::core::worker: src/core/worker.rs:807: Worker http://127.0.0.1:9601 marked unhealthy: error sending request
2026-12-25 20:54:16  INFO smg_worker::health::manager: Worker status transition \x1b[3mworker_url\x1b[0m\x1b[2m=\x1b[0mhttp://127.0.0.1:9603 \x1b[3mold\x1b[0m\x1b[2m=\x1b[0mReady \x1b[3mnew\x1b[0m\x1b[2m=\x1b[0mNotReady
2026-12-25 20:54:31  INFO smg_worker::health::manager: Worker status transition worker_url=http://127.0.0.1:9603 old=NotReady new=Ready
Worker http://127.0.0.1:9601 is healthy"""
    assert counting.taken_out(log, [9601, 9602, 9603, 9604], 1798232044.7) == [[0, 0], [11, 2]]
