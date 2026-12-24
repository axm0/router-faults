"""A fake OpenAI-style model server that can be told to misbehave."""
import asyncio, json, sys, time
from aiohttp import web
port = int(sys.argv[1]); state = dict(mode="ok"); live = 0; served = 0
FIRST, GAP, TOKENS = 0.05, 0.01, 20

async def gate():
    if state["mode"] == "frozen": await asyncio.sleep(3600)
async def info(r):
    await gate()
    return web.json_response(dict(status="ok", model_path="fake", model_id="fake", tokenizer_path="", is_generation=True, served_model_name="fake", max_total_num_tokens=100000, version="0.31.0"))
async def models(r):
    await gate(); return web.json_response(dict(object="list", data=[dict(id="fake", object="model", owned_by="vllm", max_model_len=32768)]))
async def load(r):
    await gate(); return web.json_response([dict(dp_rank=0, num_reqs=live, num_waiting_reqs=0, num_tokens=live * 100)])
async def metrics(r):
    await gate(); return web.Response(text=f'vllm:num_requests_running{{model_name="fake"}} {live}\nvllm:num_requests_waiting{{model_name="fake"}} 0\nvllm:kv_cache_usage_perc{{model_name="fake"}} 0.1\n')
async def fault(r):
    state["mode"] = (await r.json())["mode"]; return web.json_response(state)
async def stats(r): return web.json_response(dict(served=served, live=live))
async def chat(r):
    global live, served
    body = await r.json(); mode = state["mode"]; served += 1; live += 1; k = 20 if mode == "slow" else 1
    try:
        if mode in ("hang", "frozen"): await asyncio.sleep(3600)
        if mode == "error": return web.json_response(dict(error=dict(message="boom", type="server_error", code=500)), status=500)
        await asyncio.sleep(FIRST * k)
        if not body.get("stream"):
            await asyncio.sleep(GAP * TOKENS * k)
            return web.json_response(dict(id="x", object="chat.completion", created=0, model="fake", choices=[dict(index=0, message=dict(role="assistant", content="t " * TOKENS), finish_reason="stop")], usage=dict(prompt_tokens=5, completion_tokens=TOKENS, total_tokens=5 + TOKENS)), headers={"x-worker": str(port)})
        out = web.StreamResponse(headers={"Content-Type": "text/event-stream", "x-worker": str(port)}); await out.prepare(r)
        for i in range(TOKENS):
            if mode == "cut" and i == TOKENS // 2: r.transport.abort(); return out
            if mode == "stall" and i == TOKENS // 2: await asyncio.sleep(3600)
            c = dict(id="x", object="chat.completion.chunk", created=0, model="fake", choices=[dict(index=0, delta=dict(content=f"{port}:{i} "), finish_reason="stop" if i == TOKENS - 1 else None)])
            await out.write(f"data: {json.dumps(c)}\n\n".encode()); await asyncio.sleep(GAP * k)
        await out.write(b"data: [DONE]\n\n"); await out.write_eof(); return out
    finally: live -= 1
app = web.Application()
for p in ("/health", "/health_generate", "/get_model_info", "/model_info", "/get_server_info", "/server_info", "/version", "/ping"): app.router.add_get(p, info)
app.router.add_get("/v1/models", models); app.router.add_get("/get_load", load); app.router.add_get("/v1/loads", load); app.router.add_get("/load", load); app.router.add_get("/metrics", metrics)
app.router.add_post("/v1/chat/completions", chat); app.router.add_post("/fault", fault); app.router.add_get("/stats", stats)
web.run_app(app, host="127.0.0.1", port=port, print=None, access_log=None)
