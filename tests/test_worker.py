"""The fake server: what it answers when healthy and in each fault. Starts the real program."""
import asyncio, contextlib, os, pathlib, signal, subprocess, sys
import aiohttp, pytest
import counting
ROOT = pathlib.Path(__file__).resolve().parent.parent
CHAT = dict(model="fake", stream=True, messages=[dict(role="user", content="hello there")])

@contextlib.asynccontextmanager
async def server(port, engine="vllm", **env):
    p = subprocess.Popen([sys.executable, str(ROOT / "worker.py"), str(port), engine], env=dict(os.environ, **env))
    try:
        async with aiohttp.ClientSession(f"http://127.0.0.1:{port}") as s:
            for _ in range(100):
                try: await get(s, "/stats"); break
                except aiohttp.ClientError: await asyncio.sleep(.1)
            yield s, p
    finally: p.send_signal(signal.SIGCONT); p.kill(); p.wait()

async def get(s, path, timeout=5):
    async with s.get(path, timeout=aiohttp.ClientTimeout(total=timeout)) as r: return r.status, await r.text()
async def post(s, path, body, timeout=5):
    async with s.post(path, json=body, timeout=aiohttp.ClientTimeout(total=timeout)) as r: return r.status, await r.text()
async def running(s): return [l.split()[-1] for l in (await get(s, "/metrics"))[1].splitlines() if l.startswith("vllm:num_requests_running")][0]

def test_healthy():
    async def go():
        async with server(9811) as (s, _):
            status, text = await post(s, "/v1/chat/completions", CHAT)
            assert counting.verdict(status, text) == "" and text.count('"delta"') == counting.TOKENS
            for path in ("/health", "/health_generate", "/v1/models", "/version"): assert (await get(s, path))[0] == 200
            for path in ("/v1/chat/completions/render", "/v1/completions/render"): assert (await post(s, path, CHAT))[0] == 403      # as a stock vLLM
            assert (await post(s, "/tokenize", CHAT))[0] == 200
            assert '"served": 1' in (await get(s, "/stats"))[1]
        async with server(9811, "vllm-scaleout") as (s, _): assert (await post(s, "/v1/chat/completions/render", CHAT))[0] == 200
        async with server(9811, RENDER_STATUS="404") as (s, _): assert (await post(s, "/v1/chat/completions/render", CHAT))[0] == 404
    asyncio.run(go())

def test_hang_keeps_health_good_and_the_counts_frozen():
    async def go():
        async with server(9812) as (s, _):
            busy = [asyncio.create_task(post(s, "/v1/chat/completions", CHAT, 3)) for _ in range(3)]; await asyncio.sleep(.1)
            await post(s, "/fault", dict(mode="hang")); before = await running(s)
            busy += [asyncio.create_task(post(s, "/v1/chat/completions", CHAT, 1)) for _ in range(4)]; await asyncio.sleep(.5)
            assert (await get(s, "/health"))[0] == 200 and before == await running(s) == "3.0"
            assert (await get(s, "/health_generate?timeout_s=0.2"))[0] == 503
            assert all(isinstance(x, asyncio.TimeoutError) for x in await asyncio.gather(*busy, return_exceptions=True))
            await asyncio.sleep(.2); assert await running(s) == "3.0"      # nobody waits any more, and the count still has not moved
            await post(s, "/fault", dict(mode="ok")); assert counting.verdict(*await post(s, "/v1/chat/completions", CHAT)) == ""
    asyncio.run(go())

def test_error_cut_and_slow():
    async def go():
        async with server(9813) as (s, _):
            await post(s, "/fault", dict(mode="error")); assert (await post(s, "/v1/chat/completions", CHAT))[0] == 500
            await post(s, "/fault", dict(mode="cut"))
            with pytest.raises(aiohttp.ClientError): await post(s, "/v1/chat/completions", CHAT)
            await post(s, "/fault", dict(mode="cut-half")); got = await asyncio.gather(*[post(s, "/v1/chat/completions", CHAT) for _ in range(6)], return_exceptions=True)
            assert sum(isinstance(x, aiohttp.ClientError) for x in got) == 3
            await post(s, "/fault", dict(mode="slow")); t = asyncio.get_running_loop().time(); assert counting.verdict(*await post(s, "/v1/chat/completions", CHAT, 9)) == ""
            assert 4.5 < asyncio.get_running_loop().time() - t < 7      # 20 times 0.25 seconds
    asyncio.run(go())

def test_frozen_answers_nothing_not_even_health():
    async def go():
        async with server(9814) as (s, p):
            p.send_signal(signal.SIGSTOP)
            with pytest.raises(asyncio.TimeoutError): await get(s, "/health", 1)
            p.send_signal(signal.SIGCONT); assert (await get(s, "/health"))[0] == 200
    asyncio.run(go())

def test_sglang_sends_no_status_before_the_first_token():
    async def go():
        async with server(9815, "sglang") as (s, _):
            assert counting.verdict(*await post(s, "/v1/chat/completions", CHAT)) == "" and (await get(s, "/v1/loads"))[0] == 200
            await post(s, "/fault", dict(mode="hang"))
            with pytest.raises(asyncio.TimeoutError):
                async with s.post("/v1/chat/completions", json=CHAT, timeout=aiohttp.ClientTimeout(total=1)): pass
            with pytest.raises(asyncio.TimeoutError): await get(s, "/health", 2)
    asyncio.run(go())

def test_long_prompts_take_longer():
    async def go():
        async with server(9816, PER_WORD="0.001") as (s, _):
            loop = asyncio.get_running_loop(); t = loop.time(); await post(s, "/v1/chat/completions", CHAT); short = loop.time() - t
            t = loop.time(); await post(s, "/v1/chat/completions", dict(CHAT, messages=[dict(role="user", content="w " * 1100)])); assert .8 < loop.time() - t - short < 1.5
    asyncio.run(go())
