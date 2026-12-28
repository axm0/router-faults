"""A thin proxy between a router and its servers. It takes a stuck server out, moves the waiting requests elsewhere, and lets the server back in.

python gate.py FIRST_PORT http://server1 http://server2 ...    one port per server; the router gets these ports as its servers
MODE=off passes everything through and never acts, to measure what the extra hop costs. VERSION=1 and 2 are earlier versions, see judge.py.

A server is taken out when all of this is true:
  - COUNT streaming requests (3) have waited for their first token longer than the patience,
  - it has sent no token at all to anyone for that long,
  - another server has sent one in that time,
  - at least half of the servers would still be in.
Patience is WAIT seconds (2) plus PER_KB seconds (0.125) for every 1000 bytes in all the requests waiting there, because long prompts are
honestly slow and may be read one after another. Version 2 also counts requests whose client gave up without a token, until the next first
token, because the server may still be reading them. That allows for a server that reads about 2,000 tokens a second.
Version 3 counts only what was there before the request came or before the server went silent: a prompt that came later than both cannot be what
the server is busy with. In version 2 every new request made all others more patient, so when more than about 8,000 bytes a second arrived at a
stuck server (1 / PER_KB), it was never taken out.
Requests that got no token yet are answered with 503, so the router tries them on another server. Nothing was sent to the client, so
nothing is sent twice. While a server is out it answers 503 at once, except to one request every RETRY seconds (5). If that one gets a token,
the server is back in. Requests without "stream" are passed on but not judged: they show nothing until they are finished.
GET /gate on any port lists what happened. The idea is old: load balancers call it
outlier detection, and LiteLLM has a limit for the first token (stream_ttft_timeout). For most uses the router's own health check on
/health_generate every second does nearly as well without an extra program, see the README.
"""
import asyncio, bisect, itertools, json, os, re, sys, time
import aiohttp
from aiohttp import web

HOP = {"host", "connection", "keep-alive", "transfer-encoding", "content-length", "te", "trailer", "upgrade", "proxy-authorization", "proxy-authenticate"}
ANSWERS = ("/completions", "/messages", "/responses", "/generate")      # a router also asks /render and /tokenize, which work while the engine is stuck

class Server:
    def __init__(self, url):
        self.url, self.waiting, self.out, self.retry_at, self.probe = url, {}, False, 0.0, None      # waiting: request -> (since, bytes, event that ends it)
        self.last_token = float("-inf"); self.left, self.quit = 0, []      # left: bytes of requests that went away without a token. quit: the same as (since, bytes), for version 3

class Gate:
    def __init__(self, urls, on=True, wait=2.0, per_kb=0.125, count=3, retry=5.0, version=3, clock=time.monotonic):
        self.servers = [Server(u) for u in urls]; self.on, self.wait, self.per_kb, self.count, self.retry, self.clock = on, wait, per_kb, count, retry, clock
        self.events, self.version = [], version
    def note(self, s, what): self.events.append(dict(at=self.clock(), server=self.servers.index(s), what=what))
    def late(self, s, now):
        """The requests that waited too long, and the longest time any of them was allowed."""
        if self.version < 3: limit = self.patience(s); return [k for k, (t, _, _) in s.waiting.items() if now - t > limit], limit
        came = sorted([*s.quit, *((t, n) for t, n, _ in s.waiting.values())]); times = [t for t, _ in came]; total = [0, *itertools.accumulate(n for _, n in came)]; late, most = [], self.wait
        for k, (t, _, _) in s.waiting.items():
            limit = self.wait + self.per_kb * total[bisect.bisect_right(times, max(t, s.last_token))] / 1000
            if min(now - t, now - s.last_token) > limit: late.append(k); most = max(most, limit)
        return late, most
    def patience(self, s): return self.wait + self.per_kb * (s.left + sum(n for _, n, _ in s.waiting.values())) / 1000

    def admit(self, s, key, size):
        """May this request go to the server? Returns the event that ends its wait, or None for no."""
        now = self.clock()
        if s.out:
            if s.probe is not None or now < s.retry_at: return None
            s.probe = key; self.note(s, "probe")
        s.waiting[key] = (now, size, asyncio.Event()); return s.waiting[key][2]
    def token(self, s, key):
        """The server sent something for this request."""
        w = s.waiting.pop(key, None); s.last_token = self.clock(); s.left = 0; s.quit = [x for x in s.quit if w and x[0] > w[0]]
        if s.out: s.out, s.probe = False, None; self.note(s, "in")
    def gone(self, s, key):
        """The request ended, for whatever reason."""
        w = s.waiting.pop(key, None)
        if w and self.version > 1 and not s.out: s.left += w[1]; s.quit.append(w[:2])
        if s.probe == key: s.probe = None; s.retry_at = self.clock() + self.retry
    def check(self):
        now = self.clock()
        if not self.on: return
        for s in self.servers:
            late, limit = self.late(s, now)
            if s.out:
                if s.probe in late: s.waiting[s.probe][2].set()
                continue
            if len(late) < self.count or now - s.last_token <= limit: continue
            if not any(p.last_token > now - limit for p in self.servers if p is not s and not p.out): continue
            if 2 * (sum(p.out for p in self.servers) + 1) > len(self.servers): continue
            s.out, s.retry_at, s.left, s.quit = True, now + self.retry, 0, []; self.note(s, "out")
            for _, _, end in s.waiting.values(): end.set()

def no(why): return web.json_response(dict(error=dict(message=why, type="ServiceUnavailable", code=503)), status=503)

PRELUDE = {"ping", "keepalive", "error", "response.created", "response.in_progress",
           "response.output_item.added", "response.content_part.added",
           "message_start", "content_block_start"}
PRELUDE_FIELDS = {name.encode() for name in PRELUDE}


def data_event(event):
    """A complete SSE data event is evidence of progress, not necessarily a model token."""
    data = []
    for line in event.splitlines():
        field, _, value = line.partition(b":")
        if field == b"event" and value.strip() in PRELUDE_FIELDS:
            return False
        if field == b"data":
            data.append(value)
    payload = b"\n".join(data).strip()
    if not payload or payload == b"[DONE]":
        return False
    try:
        message = json.loads(payload)
    except (ValueError, UnicodeError):
        return True  # SSE also permits plain text
    if not isinstance(message, dict):
        return True
    kind = message.get("type")
    if "error" in message or (isinstance(kind, str) and kind in PRELUDE):
        return False
    # OpenAI-compatible streams can announce a role before inference starts.
    if isinstance(message.get("choices"), list):
        for choice in message["choices"]:
            if not isinstance(choice, dict):
                continue
            if choice.get("text"):
                return True
            delta = choice.get("delta")
            if isinstance(delta, dict) and any(value for key, value in delta.items() if key != "role"):
                return True
        return False
    return True


class StreamProgress:
    """Keep SSE framing across reads, even past the first output event."""
    def __init__(self):
        self.event = bytearray()
        self.in_line = self.after_cr = self.oversized = False
        self.first = True

    def feed(self, chunk):
        progress = False
        start = 0
        for match in re.finditer(rb"\r\n?|\n", chunk):
            i = match.start()
            if i == 0 and self.after_cr and chunk[0] == 10:
                start = 1
                continue
            if self.in_line or i > start:
                self.append(chunk[start:i])
                self.append(b"\n")
                self.in_line = False
            else:
                event = bytes(self.event)
                if self.first:
                    event = event.removeprefix(b"\xef\xbb\xbf")
                if not self.oversized and data_event(event):
                    progress = True
                self.event.clear()
                self.first = self.oversized = False
            start = match.end()
        if start < len(chunk):
            self.in_line = True
            self.append(chunk[start:])
        self.after_cr = chunk.endswith(b"\r")
        return progress

    def append(self, part):
        if len(self.event) + len(part) > 65536:
            self.oversized = True
        if not self.oversized:
            self.event.extend(part)


def is_sse(resp):
    return resp.content_type == "text/event-stream" and resp.headers.get("Content-Encoding", "identity") == "identity"


async def first_response(resp, events=None):
    if resp.status != 200:
        return b"", False
    if not is_sse(resp):
        first = await resp.content.readany()
        return first, bool(first)
    # Keep retries possible until a data event arrives or the prelude hits its cap.
    events = events or StreamProgress()
    prefix = bytearray()
    while len(prefix) < 65536:
        chunk = await resp.content.read(65536 - len(prefix))
        if not chunk:
            break
        prefix.extend(chunk)
        if events.feed(chunk):
            return bytes(prefix), True
    return bytes(prefix), False


def app_for(gate, s, session):
    async def handle(r):
        if r.path == "/gate": return web.json_response(gate.events)
        body = await r.read(); key = object(); end = None; judged = False
        if gate.on and r.method == "POST":
            try: judged = r.path.endswith(ANSWERS) and bool(json.loads(body).get("stream"))
            except (ValueError, AttributeError): pass
            if judged:
                end = gate.admit(s, key, len(body))
                if end is None: return no("server is out")
            elif s.out: return no("server is out")
        out = None
        events = StreamProgress() if judged else None
        async def ask():
            resp = await session.request(r.method, s.url + r.path_qs, data=body or None, headers={k: v for k, v in r.headers.items() if k.lower() not in HOP}, allow_redirects=False)
            try: return resp, (await first_response(resp, events) if judged else (b"", False))
            except BaseException: resp.close(); raise
        task = asyncio.create_task(ask()); resp = None
        try:
            if judged:
                stop = asyncio.create_task(end.wait())
                try: await asyncio.wait({task, stop}, return_when=asyncio.FIRST_COMPLETED)
                finally: stop.cancel()
                if not task.done(): return no("no first token in time")
            resp, (first, progress) = await task
            if progress: gate.token(s, key)
            out = web.StreamResponse(status=resp.status, headers={k: v for k, v in resp.headers.items() if k.lower() not in HOP}); await out.prepare(r)
            if first: await out.write(first)
            async for chunk in resp.content.iter_any():
                if progress and (not is_sse(resp) or events.feed(chunk)):
                    s.last_token = gate.clock()
                await out.write(chunk)
            await out.write_eof(); return out
        except (aiohttp.ClientError, ConnectionError):      # the server refused or broke off: do the same to the router
            if out is None: return no("server unreachable")
            if r.transport: r.transport.abort()
            return out
        finally:
            task.cancel(); gate.gone(s, key)
            if resp is not None: resp.close()
    app = web.Application(client_max_size=1 << 30); app.router.add_route("*", "/{p:.*}", handle); return app

async def start(gate, first_port):
    """Listens on one port per server. Returns a function that stops it."""
    session = aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=0), timeout=aiohttp.ClientTimeout(total=None), auto_decompress=False); runners = []
    for i, s in enumerate(gate.servers):
        x = web.AppRunner(app_for(gate, s, session), access_log=None, handler_cancellation=True, shutdown_timeout=1); await x.setup(); runners.append(x)
        await web.TCPSite(x, "127.0.0.1", first_port + i).start()
    async def tick():
        while True: gate.check(); await asyncio.sleep(.1)
    ticking = asyncio.create_task(tick())
    async def stop():
        ticking.cancel(); await asyncio.gather(*[x.cleanup() for x in runners]); await session.close()
    return stop

async def main():
    env = os.environ.get
    gate = Gate(sys.argv[2:], env("MODE", "on") != "off", float(env("WAIT", 2)), float(env("PER_KB", .125)), int(env("COUNT", 3)), float(env("RETRY", 5)), int(env("VERSION", 3)))
    await start(gate, int(sys.argv[1])); await asyncio.Event().wait()
if __name__ == "__main__": asyncio.run(main())
