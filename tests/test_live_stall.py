"""HTTP liveness vs. progress on a server with an existing stream."""

import asyncio
import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
import pytest
import gate

DATA = b'data: {"choices":[{"delta":{"content":"hi"}}]}\n\n'
PING = b": ping\n\n"


@pytest.mark.parametrize("later", [None, PING, DATA])
def test_live_stall(later):
    async def run():
        release = asyncio.Event()
        send = asyncio.Event()
        waiting = asyncio.Queue()

        async def chat(r):
            stream = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
            await stream.prepare(r)
            if r.query.get("old"):
                await stream.write(DATA)
                await send.wait()
                if later:
                    await stream.write(later)
            else:
                await stream.write(PING)
                waiting.put_nowait(True)
            await release.wait()
            return stream

        async def health(r):
            return web.Response(status=200)

        app = web.Application()
        app.router.add_post("/v1/chat/completions", chat)
        app.router.add_get("/health_generate", health)
        async with TestServer(app) as origin, aiohttp.ClientSession() as session:
            now = 100.0
            g = gate.Gate(
                [str(origin.make_url("/")).rstrip("/"), "peer"], clock=lambda: now
            )
            s, peer = g.servers
            async with TestClient(TestServer(gate.app_for(g, s, session))) as client:
                path = "/v1/chat/completions"
                tasks = []
                try:
                    old = await client.post(path + "?old=1", json={"stream": True})
                    assert await old.content.readexactly(len(DATA)) == DATA
                    tasks = [
                        asyncio.create_task(client.post(path, json={"stream": True}))
                        for _ in range(3)
                    ]
                    for _ in tasks:
                        await waiting.get()
                    assert len(s.waiting) == 3
                    for now in (101.0, 102.0, 103.0):
                        assert (await client.get("/health_generate")).status == 200
                    send.set()
                    if later:
                        assert await old.content.readexactly(len(later)) == later
                    peer.last_token = now
                    g.check()
                    assert s.out == (later != DATA)
                    if s.out:
                        assert [r.status for r in await asyncio.gather(*tasks)] == [
                            503
                        ] * 3
                    release.set()
                    assert await old.read() == b""
                finally:
                    release.set()
                    send.set()
                    await asyncio.gather(*tasks, return_exceptions=True)

    asyncio.run(asyncio.wait_for(run(), 8))


@pytest.mark.parametrize("newline", [b"\r", b"\n", b"\r\n"])
def test_mixed_stream_at_every_split(newline):
    # One read can contain the first answer and the start of the next event.
    first = DATA.replace(b"\n", newline)
    prefix = first + PING.replace(b"\n", newline)
    message = prefix + first
    # A CR dispatches the event before the optional LF arrives.
    trailing_lf = int(newline == b"\r\n")
    for i in range(len(message) + 1):
        parser = gate.StreamProgress()
        assert parser.feed(message[:i]) == (i >= len(first) - trailing_lf)
        assert parser.feed(message[i:]) == (i < len(message) - trailing_lf)


def test_large_event_does_not_reclassify_a_partial_tail():
    parser = gate.StreamProgress()
    assert not parser.feed(b"data: " + b"x" * 70000)
    assert not parser.feed(b"\ndata: still the same event\n\n")
    assert parser.feed(DATA)
