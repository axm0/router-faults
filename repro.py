# pip install aiohttp; python repro.py, then start the router, then python repro.py send
import asyncio, sys
from aiohttp import web, ClientSession, ClientError

def worker(bad):
    async def info(r): return web.json_response({"status": "ok", "data": [{"id": "m"}]})
    async def chat(r):
        out = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await out.prepare(r)
        await out.write(b'data: {"choices":[{"index":0,"delta":{"content":"hi"}}]}\n\n')
        await asyncio.sleep(0.02)
        if bad:
            r.transport.abort()  # the worker dies mid-stream
        else:
            await out.write(b"data: [DONE]\n\n")
        return out
    app = web.Application()
    app.router.add_get("/health", info); app.router.add_get("/v1/models", info)
    app.router.add_post("/v1/chat/completions", chat)
    return app

async def serve():
    for port, bad in ((9001, True), (9002, False)):
        runner = web.AppRunner(worker(bad)); await runner.setup()
        await web.TCPSite(runner, "127.0.0.1", port).start()
    await asyncio.Event().wait()

async def send():
    broken = []
    async with ClientSession() as s:
        for i in range(200):
            body = {"model": "m", "stream": True, "messages": [{"role": "user", "content": "hi"}]}
            try:
                async with s.post("http://127.0.0.1:9000/v1/chat/completions", json=body) as r:
                    if b"[DONE]" not in await r.read(): broken.append(i)
            except ClientError: broken.append(i)
    print(f"{len(broken)} of 200 requests broken, last one was request {broken[-1] if broken else None}")

asyncio.run(send() if "send" in sys.argv else serve())
