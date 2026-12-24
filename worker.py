"""A fake model server that reports what a real vLLM or SGLang server reports while it misbehaves.

python worker.py PORT vllm|vllm-scaleout|sglang      (vllm-scaleout is vLLM started with --enable-scale-out)

What is copied, and from where, is listed in the README under "The fake server".
POST /fault {"mode": ...} sets the fault. "frozen" and "restart" are done from outside by run.py, with signals.
"""
import asyncio, json, sys, time, zlib
from collections import Counter
from aiohttp import web

port, engine = int(sys.argv[1]), sys.argv[2].split("-")[0]
scaleout = sys.argv[2].endswith("-scaleout")
FIRST, GAP, TOKENS, SLOW = 0.05, 0.01, 20, 20
mode, served, live, started = "ok", 0, 0, time.time()
running = 0                      # requests the engine is working on
gauge = 0                        # what the last finished engine step reported for running
accepted = received = 0          # SGLang: requests the web process took, and those the scheduler took in
last_step = time.time()
asked = Counter()                # every path a router asked for, so a missing one is noticed

def step():
    """An engine step finished: only now do the reported numbers move."""
    global gauge, last_step
    if mode != "hang": gauge, last_step = running, time.time()

async def stuck(r):
    """The engine never answers. Return only when the caller gives up."""
    while r.transport is not None and not r.transport.is_closing(): await asyncio.sleep(0.05)

async def health(r):
    if engine == "vllm": return web.Response()     # checks only that the engine process has not died
    t = time.monotonic()                                # SGLang waits up to 20 s for any sign of life
    while time.monotonic() < t + 20:
        await asyncio.sleep(1)
        if mode != "hang": return web.Response()
    return web.Response(status=503)

async def health_generate(r):
    if engine == "sglang": return await health(r)
    if mode != "hang": return web.Response()
    await asyncio.sleep(float(r.query.get("timeout_s", 20)))
    return web.json_response(dict(status="not_ready", reason="probe_timeout"), status=503)

async def metrics(r):
    lab = '{engine="0",model_name="fake"}'
    rows = [("num_requests_running", gauge), ("num_requests_waiting", 0), ("kv_cache_usage_perc", gauge * 0.002)]
    return web.Response(text="".join(f"# HELP vllm:{n} x\n# TYPE vllm:{n} gauge\nvllm:{n}{lab} {float(v)}\n" for n, v in rows))

async def loads(r):
    row = dict(timestamp=last_step, dp_rank=0, num_running_reqs=gauge, num_waiting_reqs=0, num_unreceived_reqs=accepted - received,
               num_used_tokens=gauge * 200, num_total_tokens=gauge * 200, max_total_num_tokens=100000, max_running_requests=256,
               token_usage=gauge * 0.002, gen_throughput=0.0, cache_hit_rate=0.0, utilization=gauge / 256, total_received_reqs=received)
    return web.json_response(dict(timestamp=time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime()), version="0.5.23", accelerator="fake",
                                  num_accelerators=1, process_start_time=started, loads=[row]))

async def info(r):
    if mode == "hang" and "server_info" in r.path: await stuck(r)   # asks the scheduler, which is stuck
    return web.json_response(dict(model_path="fake", served_model_name="fake", tokenizer_path="", is_generation=True, version="0.5.23",
                                  max_total_num_tokens=100000, dp_size=1))

async def models(r):
    return web.json_response(dict(object="list", data=[dict(id="fake", object="model", created=int(started), owned_by=engine, root="fake", max_model_len=32768)]))
async def version(r): return web.json_response(dict(version="0.32.0"))
async def load(r): return web.json_response(dict(server_load=0))    # vLLM counts here only with --enable-server-load-tracking
def token_ids(b):
    text = b.get("prompt") or " ".join(str(m.get("content")) for m in b.get("messages", []))
    return [zlib.crc32(w.encode()) % 30000 for w in text.split()]
async def render(r):                            # a stock vLLM answers 403 here
    if scaleout: return web.json_response(dict(request_id="x", token_ids=token_ids(await r.json()), model="fake", sampling_params={}))
    msg = "Scale-out endpoints are disabled. Restart vllm serve with --enable-scale-out to enable them."
    return web.json_response(dict(error=dict(message=msg, type="PermissionDeniedError", param=None, code=403)), status=403)
async def tokenize(r):                          # answered by the web process, so it still works when the engine hangs
    ids = token_ids(await r.json())
    return web.json_response(dict(count=len(ids), max_model_len=32768, tokens=ids, token_strs=None))
async def fault(r):
    global mode
    mode = (await r.json())["mode"]; return web.json_response(dict(mode=mode))
async def stats(r): return web.json_response(dict(served=served, live=live, asked=asked))

async def chat(r):
    global served, live, running, accepted, received
    body = await r.json(); served += 1; live += 1; accepted += 1; in_engine = False
    async def head():
        out = web.StreamResponse(headers={"Content-Type": "text/event-stream"}); await out.prepare(r); return out
    try:
        if mode == "error":
            received += 1
            return web.json_response(dict(error=dict(message="Internal server error", type="InternalServerError", param=None, code=500)), status=500)
        # vLLM sends "200 OK" before the first token exists. SGLang holds the reply until the first token.
        out = await head() if engine == "vllm" and body.get("stream") else None
        if mode == "hang": await stuck(r); return out or web.Response(status=500)
        received += 1; running += 1; in_engine = True; k = SLOW if mode == "slow" else 1
        step(); await asyncio.sleep(FIRST * k)
        if not body.get("stream"):
            await asyncio.sleep(GAP * TOKENS * k)
            return web.json_response(dict(id="x", object="chat.completion", created=0, model="fake", choices=[dict(index=0, message=dict(role="assistant", content="t " * TOKENS), finish_reason="stop")], usage=dict(prompt_tokens=5, completion_tokens=TOKENS, total_tokens=5 + TOKENS)))
        out = out or await head()
        for i in range(TOKENS):
            if mode == "hang": await stuck(r); return out
            if i == TOKENS // 2 and (mode == "cut" or mode == "cut-half" and served % 2): r.transport.abort(); return out
            c = dict(id="x", object="chat.completion.chunk", created=0, model="fake", choices=[dict(index=0, delta=dict(content=f"{port}:{i} "), finish_reason="stop" if i == TOKENS - 1 else None)])
            await out.write(f"data: {json.dumps(c)}\n\n".encode()); step(); await asyncio.sleep(GAP * k)
        await out.write(b"data: [DONE]\n\n"); await out.write_eof(); return out
    except (ConnectionError, asyncio.CancelledError): return web.Response(status=499)
    finally:
        live -= 1
        if in_engine: running -= 1; step()

@web.middleware
async def count(r, handler):
    if r.path not in ("/stats", "/fault"): asked[f"{r.method} {r.path}"] += 1
    return await handler(r)

app = web.Application(middlewares=[count])
get, post = app.router.add_get, app.router.add_post
get("/health", health); get("/health_generate", health_generate); get("/v1/models", models); get("/stats", stats); post("/fault", fault)
post("/v1/chat/completions", chat); get("/ping", health)
if engine == "vllm": get("/version", version); get("/load", load); get("/metrics", metrics); post("/tokenize", tokenize); post("/v1/chat/completions/render", render)
else:
    get("/v1/loads", loads)
    for p in ("/model_info", "/get_model_info", "/server_info", "/get_server_info"): get(p, info)
web.run_app(app, host="127.0.0.1", port=port, print=None, access_log=None)
