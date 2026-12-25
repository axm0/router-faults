# router-faults

Runs real LLM request routers in front of four model servers, breaks one server, and counts what clients lose. The servers are fake, and the main results were checked with real vLLM 0.35.0.

Tested: SMG 1.18.0 and main `7d1f72bc`, vLLM router 0.1.18.1 and main `44aecf3`.

## Results
600 requests at 20 a second while one of four servers is broken for 30 seconds. Fake servers, default router settings, client gives up after 8 seconds, 3 runs each. The number is failed requests, lowest to highest run. For `slow` nothing failed, so it is requests that took over 1 second.

| Fault | Policy | smg-1.18.0 | smg-main | vllm-0.1.18.1 | vllm-main |
|---|---|---:|---:|---:|---:|
| `hang` | round_robin | 150 | 150 | 150 | 150 |
| `hang` | power_of_two | 135 to 140 | 134 to 138 | 14 to 15 | 13 to 14 |
| `hang` | cache_aware | 29 to 32 | 29 to 33 | 6 to 7 | 7 |
| `frozen` | round_robin | 150 | 150 | 150 | 150 |
| `frozen` | power_of_two | 15 to 16 | 15 | 13 to 14 | 14 to 15 |
| `frozen` | cache_aware | 20 to 25 | 22 to 24 | 6 to 7 | 6 to 9 |
| `slow` | round_robin | 150 | 150 | 150 | 150 |
| `slow` | power_of_two | 105 to 106 | 103 to 108 | 20 to 23 | 22 |
| `slow` | cache_aware | 38 to 45 | 34 to 43 | 12 | 12 to 13 |
| `cut` | round_robin | 9 | 9 to 10 | 150 | 150 |
| `cut` | power_of_two | 9 to 11 | 9 to 10 | 166 to 183 | 171 to 189 |
| `cut` | cache_aware | 10 to 11 | 9 to 12 | 178 to 191 | 185 to 190 |

An even split sends the broken server 150 requests, so 150 means the router did nothing.

No failures without a fault. `error` and `restart` had none either, except 1 in one run each on vllm-main with power_of_two. The sender was never more than 0.07 seconds late.

## With real vLLM servers
Four vLLM 0.35.0 servers with SmolLM2-135M, all sharing one RTX 4060 Ti and 6 CPU cores, same traffic. The last column is the fake server set to the same speed. Failed requests, 3 runs each, vLLM router main (0.1.18.1 gave the same picture).

| Fault | Policy | Real vLLM | Fake, same speed |
|---|---|---:|---:|
| `none`, `restart` | both | 0 | 0 |
| `hang` | round_robin | 150 | 150 |
| `hang` | cache_aware | 14 to 17 | 16 to 17 |
| `frozen` | round_robin | 150 | 150 |
| `frozen` | cache_aware | 17 to 18 | 16 to 17 |
| `slow` | round_robin | 150 | 150 |
| `slow` | cache_aware | 15 to 17 | 19 to 20 |
| `cut` | round_robin | 147 to 150 | 150 |
| `cut` | cache_aware | 202 to 213 | 213 to 216 |
| `cut`, SMG main | round_robin | 7 to 8 | 10 to 11 |
| `cut`, SMG main | cache_aware | 8 to 11 | 9 to 10 |

- The numbers differ from the first table because these servers take 0.59 to 0.88 seconds per answer, the first fake ones 0.26 to 0.28. At the same speed the fake one agrees. The largest difference was `slow` with cache_aware on 0.1.18.1, 11 to 59 real and 19 to 20 fake.
- `frozen` with cache_aware: the median first token went from 0.07 to 0.1 seconds to 1.07 to 1.08, and 582 to 584 of 600 requests took over a second.
- During a hang `/health` said 200 and the running and waiting counts did not move. Frozen, it did not answer.
- In 2 of 12 `restart` runs the server got no more traffic, because it was not up yet when the router tried it. It tries once a minute.

Conversations of 10 turns, no fault, CPU servers, both router versions, 3 runs each:

| Server | Servers touched | Prompt found in cache | First token, later turns |
|---|---:|---:|---:|
| stock | 3.55 to 3.95 | 52 to 61% | 0.57 to 0.97 s |
| `--enable-scale-out` | 1 | 83 to 85% | 0.3 to 0.43 s |

That covers chat, chat with tools and `/v1/completions`. The fake server gave 3.6 to 3.95 and 1. On the graphics card the cache numbers were similar, but the first token took 0.07 to 0.08 s either way: this model is too small for a lost cache to cost time there.

## What it means
**Looks like a bug**
1. vLLM router, cache_aware (its default policy), no fault needed: with a stock vLLM server it does not keep a conversation on one server. It asks `/render` for tokens and falls back to `/tokenize` on 404, 405 or 501 (`src/backend/preprocess.rs:619`). Since v0.32 vLLM answers 403 there unless started with `--enable-scale-out`, so the fallback is skipped and requests go by load alone. With tools it also happened when the server answered 404. The docs mention `--enable-scale-out` for `kv_aware`, not here. Not reported as far as I could find. Adding 403 to that list fixes chat and `/v1/completions` but not chat with tools. Open PR [#538](https://github.com/vllm-project/router/pull/538) fixes all three (3 runs each).
1. vLLM router, `cut`: the circuit breaker never opens for a server that drops streams. Reported as [#788](https://github.com/vllm-project/router/issues/788). The cause is wider than cuts: a stream that hits `--request-timeout-secs` is not counted either. With that set to 3, a hung vLLM server still cost 150 requests, and 23 to 24 on SMG.
1. vLLM router, `frozen` with cache_aware: one frozen server makes every request to the healthy servers about a second slower. The router asks all servers to turn the prompt into tokens and waits for the slowest, up to `--prefix-preparation-timeout-ms` (1000). The deadline is documented, this effect is not. With 50 no request took over a second. It ends once health checks drop the server, after 176 seconds by default. [#557](https://github.com/vllm-project/router/issues/557) is about the same wait with a busy server.
1. vLLM router, `error` and `restart` with power_of_two: a retry can go back to the server that just failed, because a server that fails at once always looks idle. This is small: 1 failed request in 2 of 12 short runs. SMG skips servers it already tried and had none in 12.

The low cache_aware numbers for the vLLM router come from the first point: it was choosing by load. With `--enable-scale-out` a hang costs 112 to 193 requests (103 to 142 with real vLLM), because conversations stick to the hung server.

**Not a bug**
- A hung server keeps getting requests under round_robin on both routers. vLLM's `/health` says 200 during a hang, so the router cannot know. Checking `/health_generate` every 5 seconds ended it after 10.2 to 10.3 seconds (52 failures, not 150). Neither default does this.
- SMG's power_of_two sends a hung server almost a full share. It only learns the load every 10 seconds, as its docs say. `--power-of-two-load-metric requests` brings 134 to 138 failures down to 14 to 16, `--load-monitor-interval 1` to 28 to 31.
- SMG's `--worker-wedge-secs` does nothing for HTTP servers. The code says so, the help text does not.
- If only every second stream is cut, neither breaker opens (75 failures each). Both count failures in a row, as documented.

**Longer runs** (260 second fault, main builds, round_robin, 3 runs, fake servers): `hang` on a vLLM server and `cut` on the vLLM router did not stop, 650 of 2600 failed. `frozen`, and `hang` on an SGLang server, stopped after 177 to 178 seconds when the health check failed. SMG lost 13 to 14 to `cut`.

## Not proven
- Real SGLang was not run. Its rows come from a fake server that copies its source code.
- Real vLLM was one tiny model, with four servers on one graphics card and few CPU cores. Larger models, a card per server and heavy load were not tried. power_of_two and `error` ran on fake servers only.
- One traffic shape: 20 requests a second, four servers. The size of each number depends on that.
- `cut` breaks every stream. The real report was about 250 in 12 hours, and at that rate neither breaker would open.
- No prefill/decode split, no gRPC.

## Where it ran
Ubuntu 24.04 under WSL2, 6 of 24 threads, on a computer busy with other jobs, so only trust latency where the repeats agree. Raw results: `results.jsonl` (fake), `results-real.jsonl` (`real` rows, and `twin` rows for the fake server at the same speed), `results-affinity.jsonl` (conversations), `results-probe.jsonl` (one stuck real server), `results-mac.jsonl` (a check on a Mac, 1 run each). `python check_readme.py` checks every number on this page against them.

## Run it
```
pip install aiohttp
python run.py --router smg --bin /path/to/smg --policy round_robin --fault hang
python matrix.py run smg-main=smg:/path/to/smg vllm-main=vllm:/path/to/vllm-router
python matrix.py checks smg-main=smg:/path/to/smg vllm-main=vllm:/path/to/vllm-router
python matrix.py table
python affinity.py /path/to/vllm-router 9000 403
VLLM=/path/to/vllm MODEL=/path/to/model bash real.sh affinity vllm-main=/path/to/vllm-router
```
`real.sh` runs the real servers, its first lines show the rest. `python real.py probe` checks what one real server answers when it is stuck or dead.
The paths can also come from `SMG_BIN` and `VLLM_ROUTER_BIN`. `repro.py` is the short script from issue #788.

## The faults
| Name | What the bad server does | Reported in |
|---|---|---|
| `hang` | Accepts requests and never answers. The engine is stuck, the web part still works. | [vllm#70054](https://github.com/vllm-project/vllm/issues/70054), [vllm#41530](https://github.com/vllm-project/vllm/issues/41530), [sglang#52854](https://github.com/sgl-project/sglang/issues/52854) |
| `frozen` | The whole process stops, health check included. Connections still open. | [vllm#63667](https://github.com/vllm-project/vllm/issues/63667) |
| `slow` | Answers 20 times slower, health check fine. | [sglang#56642](https://github.com/sgl-project/sglang/issues/56642) |
| `cut` | Drops every stream halfway. | [sglang#3198](https://github.com/sgl-project/sglang/issues/3198) |
| `error` | HTTP 500 to every request. | [vllm#31859](https://github.com/vllm-project/vllm/issues/31859) |
| `restart` | Is killed, stays down, comes back. | [vllm#40926](https://github.com/vllm-project/vllm/issues/40926) |
