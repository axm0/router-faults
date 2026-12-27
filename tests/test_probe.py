"""Recovery probes should wait for actual data, not an SSE keepalive."""
import asyncio

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
import pytest

import gate


@pytest.mark.parametrize('send_data', [True, False])
def test_probe_after_keepalive(send_data):
    async def run():
        sent, release, finish = asyncio.Event(), asyncio.Event(), asyncio.Event()
        prefix = b': keepalive\r\n\r\nevent: ping\ndata: {"type":"ping"}\n\n'
        prefix += b'data: {"choices":[{"delta":{"role":"assistant","content":""}}]}\n\n'
        data = b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\n'

        async def stream(request):
            response = web.StreamResponse(headers={'Content-Type': 'text/event-stream; charset=utf-8'})
            await response.prepare(request)
            await response.write(prefix)
            sent.set()
            await release.wait()
            if send_data:
                await response.write(data)
                await finish.wait()
            return response

        app = web.Application()
        app.router.add_post('/v1/chat/completions', stream)
        async with TestServer(app) as origin, aiohttp.ClientSession() as session:
            proxy = gate.Gate([str(origin.make_url('/')).rstrip('/')])
            server = proxy.servers[0]
            server.out = True
            async with TestClient(TestServer(gate.app_for(proxy, server, session))) as client:
                task = asyncio.create_task(client.post('/v1/chat/completions', json={'stream': True}))
                try:
                    await sent.wait()
                    await asyncio.wait({task}, timeout=0.1)
                    assert server.out and not task.done()
                    release.set()
                    response = await task
                    assert server.out == (not send_data)
                    finish.set()
                    assert await response.read() == prefix + (data if send_data else b'')
                finally:
                    release.set()
                    finish.set()
                    await asyncio.gather(task, return_exceptions=True)

    asyncio.run(asyncio.wait_for(run(), 5))


def test_fragmented_sse():
    async def run():
        stream = b': hello\r\n\r\ndata: {"type":"ping"}\n\ndata: hello\r\n\r\n'
        class Fragmented:
            async def read(self, limit):
                return next(self.source, b"")
        class Response:
            status = 200
            content_type = 'text/event-stream'
            headers = {}
            content = Fragmented()
        resp = Response()
        for n in range(1, len(stream)):
            resp.content.source = iter((stream[:n], stream[n:]))
            first, ok = await gate.first_response(resp)
            assert ok and first + b"".join(resp.content.source) == stream
        resp.content.source = iter([bytes([c]) for c in stream])
        first, ok = await gate.first_response(resp)
        assert ok and first + b"".join(resp.content.source) == stream
        for newline in (b"\r", b"\n", b"\r\n"):
            raw = b"\xef\xbb\xbfdata: hello" + newline * 2
            resp.content.source = iter(bytes([c]) for c in raw)
            first, ok = await gate.first_response(resp)
            assert ok and first + b"".join(resp.content.source) == raw
        resp.content.source = iter([b"data: hello\r", b"\n"])
        assert not (await gate.first_response(resp))[1]
        resp.content.source = iter([b': hi\n\ndata: [DONE]\n\n'])
        assert not (await gate.first_response(resp))[1]
    asyncio.run(run())


def test_stalled_probe_still_times_out():
    async def run():
        sent, finish = asyncio.Event(), asyncio.Event()
        async def stuck(request):
            response = web.StreamResponse(headers={'Content-Type': 'text/event-stream'})
            await response.prepare(request)
            await response.write(b': ping\n\n')
            sent.set()
            await finish.wait()
            return response
        app = web.Application()
        app.router.add_post('/v1/chat/completions', stuck)
        async with TestServer(app) as origin, aiohttp.ClientSession() as session:
            now = [0.]
            proxy = gate.Gate([str(origin.make_url('/')).rstrip('/')], clock=lambda: now[0])
            server = proxy.servers[0]
            server.out = True
            async with TestClient(TestServer(gate.app_for(proxy, server, session))) as client:
                try:
                    task = asyncio.create_task(client.post('/v1/chat/completions', json={'stream': True}))
                    await sent.wait()
                    now[0] = 5
                    proxy.check()
                    response = await task
                    assert response.status == 503
                    assert server.out and not server.waiting
                finally:
                    finish.set()
    asyncio.run(asyncio.wait_for(run(), 4))


@pytest.mark.parametrize('payload, expected', [
    (b'{"choices":[]}', False),
    (b'{"choices":[{"delta":{},"finish_reason":"stop"}]}', False),
    (b'{"choices":[{"delta":{"role":"assistant"}}]}', False),
    (b'{"choices":[{"delta":{"content":" "}}]}', True),
    (b'{"choices":[{"text":"hi"}]}', True),
    (b'{"choices":[{"delta":{"tool_calls":[{"index":0}]}}]}', True),
    (b'{"error":{"message":"failed"}}', False),
])
def test_progress(payload, expected):
    assert gate.data_event(b'data: ' + payload) is expected


def test_bounded_prelude_preserves_remaining_data():
    async def run():
        stream = b': ping\n\n' * 8192 + b'data: ok\n\n'

        class Response:
            status = 200
            content_type = 'text/event-stream'
            headers = {}
            content = asyncio.StreamReader()

        resp = Response()
        resp.content.feed_data(stream)
        resp.content.feed_eof()
        first, progress = await gate.first_response(resp)
        assert not progress and len(first) == 65536
        assert first + await resp.content.read() == stream
    asyncio.run(run())


@pytest.mark.parametrize("kind", ["response.created", "response.in_progress",
                                  "message_start", "content_block_start"])
def test_metadata_before_output(kind):
    assert not gate.data_event(b'data: {"type":"' + kind.encode() + b'"}')
    assert gate.data_event(b'data: {"type":"response.output_text.delta","delta":"Hi"}')
