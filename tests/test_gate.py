"""The gate: its rules with a clock we move by hand, then the real program in front of fake servers."""
import asyncio, json, os, pathlib, signal, subprocess, sys
import aiohttp, pytest
import counting, gate as g
from test_worker import CHAT, get, post
ROOT = pathlib.Path(__file__).resolve().parent.parent

@pytest.fixture(params=(2, 3), autouse=True)
def version(request): World.version = request.param; return request.param

class World:
    """Four servers. Everybody but the first keeps sending tokens."""
    def __init__(self, n=4, **k): self.now = 100.0; self.g = g.Gate(["x"] * n, clock=lambda: self.now, **dict(dict(version=self.version), **k)); self.s = self.g.servers; self.n = 0
    def ask(self, s, size=100): self.n += 1; return self.n, self.g.admit(s, self.n, size)
    def run(self, secs, alive=(1, 2, 3)):
        for _ in range(round(secs * 10)):
            self.now += .1
            for i in alive: self.s[i].last_token = self.now
            self.g.check()
    def what(self): return [(e["server"], e["what"]) for e in self.g.events]

def test_three_late_requests_take_a_server_out_and_are_let_go():
    w = World(); ends = [w.ask(w.s[0])[1] for _ in range(3)]; w.run(1.9); assert not w.what()
    w.run(.3); assert w.what() == [(0, "out")] and all(e.is_set() for e in ends) and w.ask(w.s[0])[1] is None

def test_two_late_requests_are_not_enough():
    w = World(); [w.ask(w.s[0]) for _ in range(2)]; w.run(30); assert not w.what()

def test_any_token_from_the_server_keeps_it_in():
    w = World(); [w.ask(w.s[0]) for _ in range(5)]; w.run(30, alive=(0, 1, 2, 3)); assert not w.what()      # busy or slow, but alive

def test_nobody_goes_out_when_no_server_sends_anything():
    w = World(); [w.ask(s) for s in w.s for _ in range(5)]; w.run(30, alive=()); assert not w.what()

def test_at_most_half_go_out():
    w = World(); [w.ask(s) for s in w.s[:3] for _ in range(5)]; w.run(10, alive=(3,)); assert w.what() == [(0, "out"), (1, "out")]
    w = World(n=1); [w.ask(w.s[0]) for _ in range(5)]; w.run(10, alive=()); assert not w.what()

def test_a_long_prompt_gets_more_time():
    w = World(); w.ask(w.s[0], 24000); [w.ask(w.s[0], 0) for _ in range(4)]; w.run(4.9); assert not w.what()      # 2 + 24 * 0.125 = 5 seconds
    w.run(.3); assert w.what() == [(0, "out")]

def test_two_long_prompts_get_the_time_of_both():
    w = World(); [w.ask(w.s[0], 24000) for _ in range(2)]; [w.ask(w.s[0], 0) for _ in range(4)]; w.run(7.9); assert not w.what()
    w.run(.4); assert w.what() == [(0, "out")]

def test_a_prompt_whose_client_left_may_still_be_read():
    for version, out in ((3, []), (2, []), (1, [(0, "out")])):
        w = World(version=version); k, _ = w.ask(w.s[0], 24000); [w.ask(w.s[0], 0) for _ in range(4)]; w.run(1); w.g.gone(w.s[0], k); w.run(3.9); assert w.what() == out
    w = World(); k, _ = w.ask(w.s[0], 24000); w.g.gone(w.s[0], k); k, _ = w.ask(w.s[0], 0); w.g.token(w.s[0], k)      # a first token: that prompt is done
    w.now += 10; [w.ask(w.s[0], 0) for _ in range(3)]; w.run(2.2); assert w.what() == [(0, "out")]

def test_busy_traffic_does_not_hide_a_stuck_server():
    for version, out in ((3, [(0, "out")]), (2, [])):      # 20 requests of 1,000 bytes a second for one server
        w = World(version=version)
        for _ in range(60): w.ask(w.s[0], 1000); w.run(.1) if _ % 2 else None
        assert w.what() == out, version

def test_a_prompt_behind_two_long_ones_waits_for_both_and_one_before_them_does_not():
    w = World(version=3); [w.ask(w.s[0], 0) for _ in range(3)]; w.now += .1; [w.ask(w.s[0], 24000) for _ in range(2)]; w.run(2.3); assert w.what() == [(0, "out")]
    w = World(version=3); keys = [w.ask(w.s[0], 24000)[0]]; w.now += .1; keys.append(w.ask(w.s[0], 24000)[0]); w.now += .1; [w.ask(w.s[0], 0) for _ in range(3)]
    w.run(1); w.g.gone(w.s[0], keys[1]); w.run(1); w.g.token(w.s[0], keys[0]); w.run(4.7); assert not w.what()      # the second was given up but came after the first, so it is still ahead of the others
    w.run(.6); assert w.what() == [(0, "out")]

def test_a_long_prompt_that_was_there_when_the_silence_began_may_be_read_first():
    for before, secs in ((True, 4.9), (False, 1.9)):      # the long one came after three short ones, before or after the last token
        w = World(version=3); [w.ask(w.s[0], 0) for _ in range(3)]; w.run(1, alive=(0, 1, 2, 3))
        if before: w.ask(w.s[0], 24000); w.run(.1, alive=(0, 1, 2, 3))
        else: w.run(.1); w.ask(w.s[0], 24000)
        w.run(secs - (0 if before else .1)); assert not w.what()
        w.run(.3); assert w.what() == [(0, "out")], before

def test_one_probe_brings_it_back():
    w = World(); [w.ask(w.s[0]) for _ in range(3)]; w.run(2.2); [w.g.gone(w.s[0], k) for k in (1, 2, 3)]
    w.run(4.8); assert w.ask(w.s[0])[1] is None
    w.run(.3); key, end = w.ask(w.s[0]); assert end is not None and w.ask(w.s[0])[1] is None      # only one
    w.g.token(w.s[0], key); assert not w.s[0].out and w.ask(w.s[0])[1] is not None and w.what() == [(0, "out"), (0, "probe"), (0, "in")]

def test_a_failed_probe_waits_again():
    w = World(); [w.ask(w.s[0]) for _ in range(3)]; w.run(2.2); [w.g.gone(w.s[0], k) for k in (1, 2, 3)]; w.run(5.1)
    key, end = w.ask(w.s[0]); w.run(2.2); assert end.is_set(); w.g.gone(w.s[0], key)
    w.run(4.8); assert w.ask(w.s[0])[1] is None
    w.run(.3); assert w.ask(w.s[0])[1] is not None

def test_off_never_acts():
    w = World(on=False); [w.ask(w.s[0]) for _ in range(9)]; w.run(30); assert not w.what()

@pytest.mark.parametrize("fault", ["hang", "frozen"])
def test_the_real_program(fault, version):
    base = 12500 if fault == "hang" else 12600; ps = [subprocess.Popen([sys.executable, str(ROOT / "worker.py"), str(base + i), "vllm"]) for i in range(4)]
    ps.append(subprocess.Popen([sys.executable, str(ROOT / "gate.py"), str(base + 10), *[f"http://127.0.0.1:{base + i}" for i in range(4)]], env=dict(os.environ, WAIT="1", RETRY="2", VERSION=str(version))))
    async def go():
        async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=0)) as s:
            url = [f"http://127.0.0.1:{base + 10 + i}" for i in range(4)]; one = lambda i: post(s, url[i] + "/v1/chat/completions", CHAT, 6)
            for _ in range(100):
                try: assert [(await get(s, u + "/health"))[0] for u in url] == [200] * 4; break
                except (aiohttp.ClientError, AssertionError): await asyncio.sleep(.1)
            assert (await post(s, url[0] + "/v1/chat/completions/render", CHAT))[0] == 403
            assert [counting.verdict(*await one(i)) for i in range(4)] == [""] * 4      # untouched on the way through
            await post(s, f"http://127.0.0.1:{base}/fault", dict(mode="hang")) if fault == "hang" else ps[0].send_signal(signal.SIGSTOP)
            async def peers():
                while True: await asyncio.gather(*[one(i) for i in (1, 2, 3)])
            traffic = asyncio.create_task(peers()); t = asyncio.get_running_loop().time()
            stuck = await asyncio.gather(*[one(0) for _ in range(4)]); took = asyncio.get_running_loop().time() - t
            assert [x[0] for x in stuck] == [503] * 4 and .9 < took < 3                 # let go, not left to time out
            t = asyncio.get_running_loop().time(); assert (await one(0))[0] == 503 and asyncio.get_running_loop().time() - t < .5      # refused at once
            await asyncio.sleep(2.2); assert (await post(s, url[0] + "/v1/chat/completions/render", CHAT))[0] == 503      # not an answer, so it must not use up the probe
            assert [e["what"] for e in json.loads((await get(s, url[1] + "/gate"))[1])] == ["out"]
            await post(s, f"http://127.0.0.1:{base}/fault", dict(mode="ok")) if fault == "hang" else ps[0].send_signal(signal.SIGCONT)
            await asyncio.sleep(2.2); assert counting.verdict(*await one(0)) == ""      # the probe is an ordinary request and succeeds
            assert [counting.verdict(*x) for x in await asyncio.gather(*[one(0) for _ in range(4)])] == [""] * 4
            traffic.cancel(); assert [e["what"] for e in json.loads((await get(s, url[1] + "/gate"))[1])] == ["out", "probe", "in"]
    try: asyncio.run(go())
    finally:
        ps[0].send_signal(signal.SIGCONT)
        for p in ps: p.kill(); p.wait()
