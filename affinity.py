"""How many servers does each conversation touch under cache_aware? Four fake servers, no fault.

python affinity.py /path/to/vllm-router PORT 403|404|scaleout
403 is what a stock vLLM answers on /render since v0.32, 404 is what it answered before, scaleout has it turned on.
"""
import asyncio, collections, json, subprocess, sys, tempfile, time, pathlib, aiohttp
router, base, st = sys.argv[1], int(sys.argv[2]), sys.argv[3]
src = (pathlib.Path(__file__).resolve().parent / "worker.py").read_text()
if st != "scaleout": src = src.replace("code=403)), status=403)", f"code={st})), status={st})")
f = pathlib.Path(tempfile.mkdtemp()) / "w.py"; f.write_text(src)
ports = [base + i for i in range(1, 5)]
ps = [subprocess.Popen([sys.executable, str(f), str(p), "vllm-scaleout" if st == "scaleout" else "vllm"]) for p in ports]
async def main():
    seen = collections.defaultdict(set); ask = None
    async with aiohttp.ClientSession() as s:
        async def one(c, t):
            msgs = [dict(role="user", content=f"conversation {c:04d} words{c} " * 30 + f"turn {t}")]
            async with s.post(f"http://127.0.0.1:{base}/v1/chat/completions", json=dict(model="fake", stream=True, messages=msgs)) as r:
                b = await r.text(); assert r.status == 200, b
                if t >= 0: seen[c].add(b.split('"content": "')[1].split(":")[0])
        for _ in range(60):
            try: await one(999, -1); break
            except Exception: await asyncio.sleep(.5)
        for t in range(10):
            for c in range(0, 20, 4): await asyncio.gather(*[one(c + k, t) for k in range(4)])
        ask = (await (await s.get(f"http://127.0.0.1:{ports[0]}/stats")).json())["asked"]
    n = [len(v) for v in seen.values()]
    print(st, "servers touched per conversation, 10 turns each: mean", sum(n) / len(n), "max", max(n), ask)
try:
    time.sleep(4)          # the router checks its servers once at the start, then rarely
    ps.append(subprocess.Popen([router, "--host", "127.0.0.1", "--port", str(base), "--policy", "cache_aware", "--prometheus-port", str(base + 50), "--worker-urls", *[f"http://127.0.0.1:{p}" for p in ports]], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
    asyncio.run(main())
finally: [p.kill() for p in ps]
