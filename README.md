# router-faults

Runs real LLM request routers in front of four model servers, breaks one server, and counts what clients lose. The servers are fake, and the main results were checked with real vLLM 0.35.0.

Tested: SMG 1.18.0 and main `7d1f72bc`, vLLM router 0.1.18.1 and main `44aecf3`.

The faults, all reported by operators (links in `run.py`):
- `hang`: accepts requests and never answers. The engine is stuck, the web part still works.
- `frozen`: the whole process stops, health check included. Connections stay open.
- `slow`: answers 20 times slower. `cut`: drops every stream halfway. `error`: HTTP 500 to every request. `restart`: is killed and comes back.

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

![Failures by fault and policy](graphs/by-fault.png)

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

- These servers are slower than in the first table. They take 0.59 to 0.88 seconds per answer, the first fake ones 0.26 to 0.28. At the same speed the fake one agrees. The largest gap was `slow` with cache_aware on 0.1.18.1, 11 to 59 real and 19 to 20 fake.
- `frozen` with cache_aware: the median first token went from 0.07 to 0.1 seconds to 1.07 to 1.08, and 582 to 584 of 600 requests took over a second.
- During a hang `/health` said 200 and the running and waiting counts did not move. Frozen, it did not answer.
- In 2 of 12 `restart` runs the server got no more traffic, because it was not up yet when the router tried it. It tries once a minute.

Conversations of 10 turns, no fault, CPU servers, both router versions, 3 runs each:

| Server | Servers touched | Prompt found in cache | First token, later turns |
|---|---:|---:|---:|
| stock | 3.55 to 3.95 | 52 to 61% | 0.57 to 0.97 s |
| `--enable-scale-out` | 1 | 83 to 85% | 0.3 to 0.43 s |

That covers chat, chat with tools and `/v1/completions`. The fake server gave 3.6 to 3.95 and 1. On the graphics card, vLLM router main, the lost cache cost no time. With short prompts the first token took 0.07 to 0.08 s either way. With prompts of about 4,400 tokens a stock server found 60 to 62% in its cache and took 0.1 to 0.12 s, `--enable-scale-out` found 89% and took 0.16 to 0.19 s, so it was slower. I did not find out why. This model is so small that reading a prompt again is cheap.

## A fix: the gate
`gate.py` is a thin proxy between the router and the servers. It takes a server out when three streaming requests have waited too long for a first token (2 seconds, more for long prompts) and the server has sent nothing to anyone, while another server has. The waiting requests get a 503, so the router tries them elsewhere. Every 5 seconds one request is let through, and a first token brings the server back.

600 requests, round_robin, main builds, 3 runs each. Failed requests, and how long the server got no traffic after it recovered:

| Fault | Router | Servers | Default | `/health_generate` every 5 s | Gate 1 | Gate 2 | Back after, gate 2 |
|---|---|---|---:|---:|---:|---:|---:|
| `hang` | vLLM router | fake | 150 | 51 to 52 | 0 | 0 | 0.5 to 0.8 s |
| `hang` | vLLM router | real | 150 | 46 to 48 | 0 | 0 | 0.5 to 0.8 s |
| `hang` | SMG | fake | 150 | 52 | 0 | 0 | 8.6 s |
| `hang` | SMG | real | 150 | 45 to 49 | 0 | 0 | 8.1 to 8.5 s |
| `frozen` | vLLM router | fake | 150 | 52 | 0 | 0 | 0.5 s |
| `frozen` | vLLM router | real | 150 | 46 to 47 | 0 | 0 | 0.5 to 0.8 s |
| `frozen` | SMG | fake | 150 | 52 | 0 | 0 | 4.8 to 7.9 s |
| `frozen` | SMG | real | 150 | 47 to 49 | 0 | 0 | 7.5 to 7.9 s |

![Failed requests over time](graphs/over-time.png)

The table counts requests sent while the server was stuck. Answers already streaming when it got stuck are lost with or without the gate, 1 to 5 in each run of version 2. On SMG the health check brings the server back sooner than the gate.

The rule it had to pass was committed before the runs (`judge.py`). On real vLLM both versions passed every point that was tested. On fake servers **both failed**, so the gate failed its rule:
- Version 1: it added 29 to 70 ms to the first token on a very busy computer, where the limit was 10 (1 ms on a quiet Mac), and once took out a healthy server that was reading long prompts.
- Version 2 also allows for prompts whose client gave up. It took out no healthy server in the judged runs and added 1 to 2 ms on reserved CPU threads. It missed the rule by one request: with long prompts that block a server, 80 of 600 requests failed with it and 79 without.

The two results do not contradict each other. The two points that failed were not tested on real vLLM: there the delay had no limit, because it varies more than 10 ms between runs, and long prompts that block a server ran on fake servers only. Version 1 also met a busier computer on fake servers. How often a real server is blocked like that is not known.

Where it hurts or does not help:
- Prompts that take 9 seconds to read, 3 times slower than it allows for: SMG lost 8 to 236 of 1200 requests with it and 0 to 14 without.
- cache_aware on the vLLM router: only 6 to 7 requests reach the stuck server, too few for it to act.
- It needs the router's `--cb-timeout-duration-secs 5`. With the default of 60 seconds the server came back after 32.9 to 35.4 seconds.
- It is one more process that can fail, and was tested at 20 requests a second only.
- SMG's `--request-timeout-secs 3` alone lost 23 to 24 (18 to 22 on real vLLM), but it ends every answer that takes longer, and the server got no more traffic in the 10 seconds after it recovered.

## What it means
**Looks like a bug**
1. vLLM router, cache_aware (its default policy), no fault needed: with a stock vLLM server it does not keep a conversation on one server. It asks `/render` for tokens and falls back to `/tokenize` on 404, 405 or 501 (`src/backend/preprocess.rs:619`). Since v0.32 vLLM answers 403 there unless started with `--enable-scale-out`, so the fallback is skipped and requests go by load alone. With tools it also happened when the server answered 404. The docs mention `--enable-scale-out` for `kv_aware`, not here. Not reported as far as I could find. Adding 403 to that list fixes chat and `/v1/completions` but not chat with tools. Open PR [#538](https://github.com/vllm-project/router/pull/538) fixes all three (3 runs each).
1. vLLM router, `cut`: the circuit breaker never opens for a server that drops streams. Reported as [#788](https://github.com/vllm-project/router/issues/788). A stream that hits `--request-timeout-secs` is not counted either. With that set to 3, a hung vLLM server still cost 150 requests, and 23 to 24 on SMG.
1. vLLM router, `frozen` with cache_aware: one frozen server makes every request to the healthy servers about a second slower. The router asks all servers to turn the prompt into tokens and waits for the slowest, up to `--prefix-preparation-timeout-ms` (1000). Only the deadline is documented. With 50 no request took over a second. It ends once health checks drop the server, after 176 seconds by default.
1. vLLM router, `error` and `restart` with power_of_two: a retry can go back to the server that just failed, because a server that fails at once always looks idle. Small: 1 failed request in 2 of 12 short runs. SMG skips servers it already tried and had none in 12.

The low cache_aware numbers for the vLLM router come from the first point: it was choosing by load. With `--enable-scale-out` a hang costs 112 to 193 requests (103 to 142 with real vLLM), because conversations stick to the hung server.

**Not a bug**
- A hung server keeps getting requests under round_robin on both routers. vLLM's `/health` says 200, so the router cannot know. Checking `/health_generate` every 5 seconds ended it after 10.2 to 10.3 seconds (52 failures, not 150).
- SMG's power_of_two sends a hung server almost a full share. It learns the load every 10 seconds, as documented. `--power-of-two-load-metric requests` brings 134 to 138 failures down to 14 to 16, `--load-monitor-interval 1` to 28 to 31.
- If only every second stream is cut, neither breaker opens (75 failures each). Both count failures in a row.

**Longer runs** (260 second fault, main builds, round_robin, 3 runs, fake servers): `hang` on a vLLM server and `cut` on the vLLM router did not stop, 650 of 2600 failed. `frozen`, and `hang` on an SGLang server, stopped after 177 to 178 seconds when the health check failed. SMG lost 13 to 14 to `cut`.

## Not proven
- Real SGLang was not run. Its rows come from a fake server that copies its source code.
- Real vLLM was one tiny model, with four servers on one graphics card and few CPU cores. Larger models, a card per server and heavy load were not tried. power_of_two and `error` ran on fake servers only.
- One traffic shape: 20 requests a second, four servers.
- `cut` breaks every stream. The real report was about 250 in 12 hours, and at that rate neither breaker would open.
- No prefill/decode split, no gRPC. The gate was not compared with other tools that take out bad servers, such as Envoy.

## Where it ran
Ubuntu 24.04 under WSL2, 6 of 24 threads, on a computer busy with other jobs, so only trust latency where the repeats agree. For version 2 of the gate, and for both versions on real vLLM, the 6 threads were reserved. A vLLM server was missing in 3 series of those runs, I don't know why. The runs it hit were not counted and were repeated. Raw results: `results.jsonl` (fake), `results-real.jsonl` (`real` rows, and `twin` rows for the fake server at the same speed), `results-affinity.jsonl` (conversations), `results-mitigation*.jsonl` (the gate), `results-delay.jsonl` (its delay on a quiet Mac), `results-probe.jsonl` (one stuck real server), `results-mac.jsonl` (a check on a Mac, 1 run each). `python check_readme.py` checks every number on this page against them.

## Run it
```
uv sync --locked
uv run pytest -q
python run.py --router smg --bin /path/to/smg --policy round_robin --fault hang
python matrix.py run smg-main=smg:/path/to/smg vllm-main=vllm:/path/to/vllm-router
python matrix.py checks smg-main=smg:/path/to/smg vllm-main=vllm:/path/to/vllm-router
python matrix.py table
python affinity.py /path/to/vllm-router 9000 403
VLLM=/path/to/vllm MODEL=/path/to/model bash real.sh affinity vllm-main=/path/to/vllm-router
python judge.py 2
python graphs.py
```
The tests need no router and no graphics card, and `tests/break_it.py` breaks the code on purpose to show that they notice. Exact versions and commits are in `pyproject.toml`. The first lines of `real.sh` show how to run the real servers.
