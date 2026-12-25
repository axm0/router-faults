"""run.py from start to end with no router: it spreads requests evenly, so what is lost is known in advance."""
import json, pathlib, subprocess, sys
import pytest
ROOT = pathlib.Path(__file__).resolve().parent.parent

def go(port, *options):
    z = subprocess.run([sys.executable, str(ROOT / "run.py"), "--router", "direct", "--port", str(port), "--warm", "2", "--secs", "5", "--after", "3", "--timeout", "2", "--logs", str(ROOT / "logs"), *options], capture_output=True, text=True, timeout=90)
    assert z.returncode == 0, z.stderr
    return json.loads(z.stdout)

# 100 requests during the fault, 25 of them to the broken server. "slow" needs 5 seconds an answer and the client waits 2.
@pytest.mark.parametrize("n, fault, lost, why", [(0, "none", 0, None), (1, "hang", 25, "timeout"), (2, "frozen", 25, "timeout"), (3, "slow", 25, "timeout"), (4, "error", 25, "http 500"), (5, "restart", 25, "cut, "), (6, "cut", 25, "cut, "), (7, "cut-half", (12, 13), "cut, ")])
def test_each_fault(n, fault, lost, why):
    r = go(12000 + 100 * n, "--fault", fault)
    assert r["sent"] == 100 and (r["failed"] in lost if isinstance(lost, tuple) else r["failed"] == lost), r
    assert all(k.startswith(why) for k in r["why"]) if why else not r["why"]
    assert sum(r["why"].values()) == r["failed"] and r["after_failed"] <= 1 and r["before_failed"] == 0      # a restarted server may still be starting
    assert r["to_bad"] is None if fault == "restart" else r["to_bad"] == 25 or fault == "frozen"
    if fault == "hang": assert set(r["health"]) == {"200"} and len(r["gauges"]) == 1
    if fault == "frozen": assert set(r["health"]) == {"timeout"}
    if fault == "restart": assert set(r["health"]) == {"refused"}

def test_a_computer_that_is_too_busy_is_noticed():
    assert "too slow before the fault" in go(12800, "--fault", "hang", "--max-first", "0.001")["error"]
    assert go(12800, "--fault", "hang", "--max-first", "1")["failed"] == 25

def test_a_used_port_is_refused():
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 12901)); s.listen()
        z = subprocess.run([sys.executable, str(ROOT / "run.py"), "--router", "direct", "--port", "12900"], capture_output=True, text=True)
        assert z.returncode and "12901 is already in use" in z.stderr
