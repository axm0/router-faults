"""Send steady traffic through one router while one of four fake servers misbehaves, and report what clients saw."""
import asyncio, json, subprocess, sys, time, aiohttp
router, policy, mode, base = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4])
import os
RATE, WARM, FAULT, AFTER, LIMIT = 40, 4, int(os.environ.get('FAULT', 12)), 4, 8
EXTRA = os.environ.get('EXTRA', '').split(); TAG = os.environ.get('TAG', '')
ports = [base + i for i in range(1, 5)]; urls = [f"http://127.0.0.1:{p}" for p in ports]
def cmd():
    if router == "smg": return ["v/bin/smg", "launch", "--host", "127.0.0.1", "--port", str(base), "--worker-urls", *urls, "--policy", policy, "--prometheus-port", str(base + 50), *EXTRA]
    if router == "vllm": return ["vllm-router/target/release/vllm-router", "--host", "127.0.0.1", "--port", str(base), "--worker-urls", *urls, "--policy", policy, "--prometheus-port", str(base + 50), *EXTRA]
    raise SystemExit("unknown router")
async def one(s, t0, rows, i):
    t = time.time(); r = dict(at=t - t0, ok=False, why="", worker=None, first=None)
    try:
        async with s.post(f"http://127.0.0.1:{base}/v1/chat/completions", json=dict(model="fake", stream=True, messages=[dict(role="user", content=f"question {i:06d} " * 8)]), timeout=aiohttp.ClientTimeout(total=LIMIT)) as resp:
            if resp.status != 200: r["why"] = f"http {resp.status}"
            else:
                buf = ""
                async for chunk in resp.content.iter_any():
                    if r["first"] is None: r["first"] = time.time() - t
                    buf += chunk.decode()
                n = buf.count('"delta"'); i0 = buf.find('"content": "'); i0 = i0 if i0 >= 0 else buf.find('"content":"')
                import re; m = re.search(r'(\d{4,5}):0 ', buf); r["worker"] = int(m.group(1)) if m else None
                r["ok"] = "[DONE]" in buf and n >= 20
                if not r["ok"]: r["why"] = "error event" if '"error"' in buf else "silent cut"
    except asyncio.TimeoutError: r["why"] = "timeout"
    except Exception as e: r["why"] = type(e).__name__
    r["took"] = time.time() - t; rows.append(r)
async def main():
    procs = [subprocess.Popen(["v/bin/python", "worker.py", str(p)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) for p in ports]
    await asyncio.sleep(1.5); log = open(f"log-{router}-{policy}-{mode}{TAG}.txt", "w"); rp = subprocess.Popen(cmd(), stdout=log, stderr=log)
    try:
        async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=0)) as s:
            for _ in range(60):
                rows = []; await one(s, time.time(), rows, 0)
                if rows[0]["ok"]: break
                await asyncio.sleep(.5)
            else: print(json.dumps(dict(router=router, policy=policy, mode=mode, error="router never served", last=rows[0]["why"]))); return
            await asyncio.sleep(3)
            st = lambda: asyncio.gather(*[(lambda u: s.get(u + "/stats"))(u) for u in urls])
            async def served(): return [(await (await s.get(u + "/stats")).json())["served"] for u in urls]
            rows, tasks, t0, i, on, off, a, b = [], [], time.time(), 0, False, False, None, None
            while (now := time.time() - t0) < WARM + FAULT + AFTER:
                if not on and now >= WARM: a = await served(); await s.post(urls[0] + "/fault", json=dict(mode=mode)); on = True
                if on and not off and now >= WARM + FAULT: b = await served(); await s.post(urls[0] + "/fault", json=dict(mode="ok")); off = True
                tasks.append(asyncio.create_task(one(s, t0, rows, i))); i += 1; await asyncio.sleep(max(0, i / RATE - (time.time() - t0)))
            await asyncio.gather(*tasks)
            d = [r for r in rows if WARM <= r["at"] < WARM + FAULT]; got = [y - x for x, y in zip(a, b)]; bad = {}
            for r in d:
                if not r["ok"]: bad[r["why"]] = bad.get(r["why"], 0) + 1
            q = lambda v, p: round(sorted(v)[min(len(v) - 1, int(p * len(v)))], 2) if v else None
            late = [r for r in d if r["at"] >= WARM + FAULT - 4]
            print(json.dumps(dict(router=router, policy=policy, mode=mode, tag=TAG, last_to_bad=max([round(r['at'] - WARM, 1) for r in d if not r['ok']], default=None), sent=len(d), failed=sum(bad.values()), why=bad, failed_last4s=f"{sum(not r['ok'] for r in late)}/{len(late)}", to_bad_server=f"{got[0]}/{sum(got)}", p50=q([r["took"] for r in d if r["ok"]], .5), p99=q([r["took"] for r in d if r["ok"]], .99), before_failed=sum(not r["ok"] for r in rows if r["at"] < WARM), after_failed=sum(not r["ok"] for r in rows if r["at"] >= WARM + FAULT))))
    finally:
        rp.terminate(); [p.kill() for p in procs]
asyncio.run(main())
