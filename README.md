# router-faults

Runs real LLM request routers in front of four fake model servers, breaks one server, and counts what clients lose.

Tested: SMG 1.18.0 and main `7d1f72bc`, vLLM router 0.1.18.1 and main `44aecf3`.

## Results
600 requests at 20 a second while one of four servers is broken for 30 seconds. Default router settings, client gives up after 8 seconds, 3 runs each. The number is failed requests, lowest to highest run. For `slow` nothing failed, so it is requests that took over 1 second.

| Fault | Policy | smg-1.18.0 | smg-main | vllm-0.1.18.1 | vllm-main |
|---|---|---:|---:|---:|---:|
| `none` | round_robin | 0 | 0 | 0 | 0 |
| `none` | power_of_two | 0 | 0 | 0 | 0 |
| `none` | cache_aware | 0 | 0 | 0 | 0 |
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
| `error` | round_robin | 0 | 0 | 0 | 0 |
| `error` | power_of_two | 0 | 0 | 0 | 0 to 1 |
| `error` | cache_aware | 0 | 0 | 0 | 0 |
| `restart` | round_robin | 0 | 0 | 0 | 0 |
| `restart` | power_of_two | 0 | 0 | 0 | 0 to 1 |
| `restart` | cache_aware | 0 | 0 | 0 | 0 |

An even split sends the broken server 150 requests, so 150 means the router did nothing about it.

Every run without a fault had 0 failures, through the routers and without one. The sender was never more than 0.07 seconds late.

`frozen` with cache_aware on the vLLM router has few failures, but 591 to 594 of 600 requests took over a second. See below.

## What it means
**Looks like a bug**
1. vLLM router, cache_aware (its default policy), no fault needed: with a stock vLLM server it does not keep a conversation on one server. It asks `/render` for tokens and falls back to `/tokenize` on 404, 405 or 501 (`src/backend/preprocess.rs:619`). Since v0.32 vLLM answers 403 there unless started with `--enable-scale-out`, so the fallback is skipped and requests go by load alone. Over 10 turns a conversation touched 3.75 to 3.9 of 4 servers. With 404, or with `--enable-scale-out`, it touched 1. The docs mention `--enable-scale-out` for `kv_aware`, not here. Not reported as far as I could find. Open PR [#538](https://github.com/vllm-project/router/pull/538) may cover it. Try it with `affinity.py`.
1. vLLM router, `cut`: the circuit breaker never opens for a server that drops streams. Reported as [#788](https://github.com/vllm-project/router/issues/788). The cause is wider than cuts: a stream that hits `--request-timeout-secs` is not counted either. With that set to 3, a hung vLLM server still cost 150 requests, and 23 to 24 on SMG. Lowering `--cb-failure-threshold` to 3 changed nothing.
1. vLLM router, `frozen` with cache_aware: one frozen server makes every request to the healthy servers about a second slower. The router asks all servers to turn the prompt into tokens and waits for the slowest, up to `--prefix-preparation-timeout-ms` (1000). The deadline is documented. That one dead server uses it up on every request is not. Setting it to 50 removes most of the delay. It ends once health checks drop the server, after about 176 seconds by default. [#557](https://github.com/vllm-project/router/issues/557) is about the same wait, but for a busy server and its effect on cache hits.
1. vLLM router, `error` and `restart` with power_of_two: a retry can go back to the server that just failed, because a server that fails at once always looks idle. Now and then every retry lands there and the client gets the error. This is small: 1 failed request in 2 of 12 short runs. SMG skips servers it already tried and had none in 12.

The low cache_aware numbers for the vLLM router in the table come from the first point: it was choosing by load. With `--enable-scale-out` a hang costs 112 to 193 requests, because conversations stick to the hung server.

**Not a bug**
- A hung server keeps getting requests under round_robin on both routers. vLLM's `/health` says 200 during a hang, so the router cannot know. Checking `/health_generate` every 5 seconds ends it after about 10 seconds (52 failures, not 150). Neither default does this, so change it on any real setup.
- SMG's power_of_two sends a hung server almost a full share. It counts requests as unfinished until the next load report, 10 seconds apart, so busy and stuck servers look alike. SMG's docs describe this. `--power-of-two-load-metric requests` brings 134 to 140 failures down to 14 to 16, `--load-monitor-interval 1` to 28 to 31.
- SMG's `--worker-wedge-secs` does nothing for HTTP servers, even at 1 second. The code says so, the help text does not. That is a gap in the docs.
- If only every second stream is cut, neither breaker opens (75 failures each). Both count failures in a row, as documented.

**Longer runs** (260 second fault, 10 requests a second, round_robin, main builds, 3 runs)

| Fault | SMG failed | vLLM router failed | Stops after |
|---|---:|---:|---|
| `hang`, vLLM server | 650 of 2600 | 650 of 2600 | never |
| `hang`, SGLang server | 443 to 444 | 443 to 446 | 177 seconds, health check fails |
| `frozen` | 443 to 444 | 443 to 444 | 177 seconds, health check fails |
| `cut` | 13 to 14 | 650 of 2600 | SMG: 2 seconds, then a few retries each minute |

## Not proven
- No real vLLM or SGLang server was run. The fake one copies their source code, not their timing.
- One traffic shape: short prompts, 20 requests a second, four servers. The size of each number depends on that. Which router notices which fault should not.
- `cut` breaks every stream. The real report was about 250 in 12 hours, and at that rate neither breaker would open.
- Streaming chat only. No prefill/decode split, no gRPC.

## Where it ran
Everything in the tables: Ubuntu 24.04 under WSL2, 6 of 24 threads, 3 runs at a time. That computer was busy with other jobs (load about 40), so only trust latency numbers where the repeats agree. Its clock also jumps by 46 seconds, so all timing uses a clock that cannot jump.

Cross-check on a Mac (macOS 27, arm64), 1 run each, SMG 1.17.1 and vLLM router main: same picture, in `results-mac.jsonl`. The one difference is `frozen` with round_robin, 130 failures and not 150, probably because macOS refuses connections once about 128 are waiting and the router then retries. The `affinity.py` numbers are from the Mac, 3 runs or more, main and 0.1.18.1.

Raw results from the Ubuntu computer are in `results.jsonl`.

## Run it
```
pip install aiohttp
python run.py --router smg --bin /path/to/smg --policy round_robin --fault hang
python matrix.py run smg-main=smg:/path/to/smg vllm-main=vllm:/path/to/vllm-router
python matrix.py checks smg-main=smg:/path/to/smg vllm-main=vllm:/path/to/vllm-router
python matrix.py table
python affinity.py /path/to/vllm-router 9000 403
```
The paths can also come from `SMG_BIN` and `VLLM_ROUTER_BIN`. It refuses to start if a port it needs is taken. `repro.py` is the short script from issue #788.

## The faults
Each one copies something operators have reported.

| Name | What the bad server does | Reported in |
|---|---|---|
| `hang` | Accepts requests and never answers. The engine is stuck, the web part still works. | [vllm#70054](https://github.com/vllm-project/vllm/issues/70054), [vllm#41530](https://github.com/vllm-project/vllm/issues/41530), [sglang#52854](https://github.com/sgl-project/sglang/issues/52854) |
| `frozen` | The whole process stops, health check included. Connections still open. | [vllm#63667](https://github.com/vllm-project/vllm/issues/63667) |
| `slow` | Answers 20 times slower, health check fine. | [sglang#56642](https://github.com/sgl-project/sglang/issues/56642) |
| `cut` | Drops every stream halfway. The report had about 250 cuts in 12 hours, so cutting all of them is the extreme case. | [sglang#3198](https://github.com/sgl-project/sglang/issues/3198) |
| `error` | HTTP 500 to every request. | [vllm#31859](https://github.com/vllm-project/vllm/issues/31859) |
| `restart` | Is killed, stays down, comes back. | [vllm#40926](https://github.com/vllm-project/vllm/issues/40926) |

## The fake server
It copies what a real server reports while it is broken. Read from vLLM `70b7578` and SGLang `e5af336`.

vLLM:
- `/health` only fails once the engine process has died, so it stays 200 during a hang (`vllm/entrypoints/serve/instrumentator/health.py:29`, `vllm/v1/engine/async_llm.py:1192`). A real server kills a stuck engine after 300 seconds (`vllm/envs.py:284`), which these runs never reach.
- Running and waiting counts change only when an engine step finishes, so they freeze during a hang (`vllm/v1/metrics/loggers.py:1192`).
- A stream gets its 200 status before the first token exists (`vllm/entrypoints/openai/chat_completion/api_router.py:79`).
- `/load` says 0 unless the server was started with `--enable-server-load-tracking` (`vllm/entrypoints/serve/utils/api_utils.py:193`).
- `/v1/chat/completions/render` answers 403 unless the server was started with `--enable-scale-out` (`vllm/entrypoints/scale_out/factories.py:103`). `--engine vllm-scaleout` copies a server that has it on.

SGLang:
- `/health` waits 20 seconds for a sign of life, then says 503 (`entrypoints/http_server.py:812`).
- `/v1/loads` shows the last snapshot plus the number of requests the scheduler has not picked up (`entrypoints/v1_loads.py:111`, `managers/load_snapshot.py:448`).
- No status is sent until the first token exists (`entrypoints/openai/serving_chat.py:4097`).

The old question was whether an always empty waiting queue made the hang result unfair. It did not. On a hung vLLM server the reported queue really does stay at its last value. SMG's rule for stuck servers also never applies to HTTP servers, whatever the queue says (`crates/worker/src/health/liveness.rs:72`). The old fake server was wrong in two other ways: its running count kept rising, and it never sent the 200 status.
