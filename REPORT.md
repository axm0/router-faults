# router-faults

Runs real LLM request routers in front of four model servers, breaks one server, and counts what clients lose. Most runs use fake servers. The main results were checked with real vLLM 0.35.0, and the ones about taking a hung server out also with a 7 billion parameter model.

Tested: SMG 1.18.0 and main `7d1f72bc`, vLLM router 0.1.18.1 and main `44aecf3`.

## In short
With default settings both routers keep sending a hung server its share of the requests. A health check that they already have stops most of that, if it asks the right address often enough. This is shown for one kind of hang, where the whole engine process stops. I also wrote a small proxy, the gate. It **failed the rule it had to pass** (28 of 30 points), and it is not the better choice for most people.

One of four servers hung or frozen for 30 seconds, 7 billion parameter model, a graphics card per server, both routers, 3 runs of each:

| | Default | Check every 5 s | Every 1 s, out after 2 failures | Every 1 s, out after 1 | Gate 3 |
|---|---:|---:|---:|---:|---:|
| Failed, of 600 | 150 | 51 | 11 | 5 to 6 | 0 |
| Server gets traffic again after | - | 4.8 to 7.3 s | 0.5 to 1.3 s | 0.5 to 1.3 s | 7.5 to 8.5 s |
| Answers that took over a second | 0 | 0 | 0 | 0 | 13 to 15 |
| Failed at 50% load, of 750 | 187 to 188 | 62 to 63 | 12 to 13 | 6 to 7 | 0 |
| Slowest 1% of the answers at 50% load | 0.8 s | 1.1 s | 1.1 s | 1.1 s | 3.3 to 3.6 s |
| Failed at 70% load, of 1,050 | 262 to 263 | 87 to 88 | 17 to 27 | 9 to 10 | 0 |
| Slowest 1% of the answers at 70% load | 1.1 to 1.2 s | 1.8 to 2.2 s | 1.8 to 2.2 s | 1.8 to 2.2 s | 5.1 to 5.4 s |
| Failed at 90% load, of 1,350 | 337 to 338 | 147 to 321 | 223 to 706 | 261 to 696 | 460 to 538 |
| Extra program to run | no | no | no | no | yes |

The rule was fixed before the runs and judges the gate, against the default and the 5 second check. The 1 second checks are not part of it, they were added afterwards. At 20 requests a second (the first three rows) the 5 second check and the gate were run again next to them, with about the same result as in the judged runs. The rows with a load mix runs from different hours: the 1 second checks ran 4 to 5 hours after the rest, on the same computer, when it was less busy. The slowest 1% is of the answers that came.

- **For a hang like this one, start with the 1 second check:** `--health-check-endpoint /health_generate --health-check-interval-secs 1 --health-check-timeout-secs 1 --health-failure-threshold 2`. It prevents most of what the gate prevents, brings the server back sooner, and its slowest 1% of answers is about the same as with the 5 second check. Out after 1 failure loses fewer, but then a single lost check is enough. The table has the hang at one fixed moment between two checks. Over other moments it was 5 to 10 failed with one failure and 11 to 15 with two. My runs also had `--cb-timeout-duration-secs 5`, which the gate needs. It did nothing here, see below.
- **Its limits, read in the source and not measured:**
  - The engine answers `/health_generate` between two steps, and when it is busy it does not run the model for it (`vllm/v1/engine/core.py`). So an engine that keeps going round and produces nothing would pass. The hang here stops the whole engine process, which this check sees best.
  - A step that takes longer than the timeout looks like a failure. No healthy server was taken out here, not even with far more load than the servers can carry. But by default vLLM reads at most 2,048 prompt tokens per step on a card of this size, about 0.4 seconds here. On most cards with 70 GB or more it is 8,192 or 16,384. Find out how long your longest step takes before you use 1 second.
  - Neither router limits how many servers a check takes out. If all fail it at once, every request gets a 503. The gate stops at half of them.
- **The gate only where even those few failed requests matter**, at up to 70% load and with short prompts. It can move waiting requests to another server, a check cannot. The price: those requests wait, one more program can fail, and with prompts of about 16,000 bytes and clients that give up after 8 seconds it never acts.
- At 90% load three servers cannot carry the traffic, and nothing here works well. The gate is worse than doing nothing on both routers. On SMG so is every check, in all 9 runs, if the failures just after the recovery are counted too.
- Nothing here helps a slow server or saves answers that are already streaming.

## The faults
Each copies something from a bug report (links in `run.py`). One of the reports for `hang` comes from reading the source, the others from running servers:
- `hang`: accepts requests and never answers. The engine is stuck, the web part still works.
- `frozen`: the whole process stops, health check included. Connections stay open.
- `slow`: answers 20 times slower. `cut`: drops every stream halfway. `error`: HTTP 500 to every request. `restart`: is killed and comes back.

## Results
These tables had no plan or rule written down before the runs. Only the gate below had.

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

Apart from round_robin the numbers depend on how long the client waits, because a waiting request counts as load. `hang` again, with a client that gives up after 60 seconds, as many do:

| Policy | smg-main, 8 s | smg-main, 60 s | vllm-main, 8 s | vllm-main, 60 s |
|---|---:|---:|---:|---:|
| round_robin | 150 | 150 | 150 | 150 |
| power_of_two | 134 to 138 | 62 to 63 | 13 to 14 | 2 to 5 |
| cache_aware | 29 to 33 | 9 to 10 | 7 | 0 to 1 |

No failures without a fault. `error` and `restart` had none either, except 1 in one run each on vllm-main with power_of_two. That counts requests sent after the fault began. Answers already running when a server is killed are lost too, 0 to 3 per `restart` run here and 2 to 5 on real vLLM. The sender was never more than 0.07 seconds late.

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

## The gate, a proxy I wrote
`gate.py` is a thin proxy between the router and the servers. It takes a server out when three streaming requests have waited too long for a first token (2 seconds, more for long prompts) and the server has sent nothing to anyone, while another server has. The waiting requests get a 503, so the router tries them elsewhere. After that it lets one request through, and a first token brings the server back. If there is none it waits 5 seconds and tries the next. With the wait for the token the first two tries were 10.4 to 10.6 seconds apart.

**Streaming recovery update.** The tables above and below predate this change. The original gate counted a keepalive as a reply and could put a stuck server back in rotation. For uncompressed server-sent events the gate now waits for a complete data event, skipping comments, explicit pings, errors, role-only OpenAI chunks and the end marker. Tool calls can count as progress. This measures the start of a response, which can precede visible text.

The gate uses a bounded buffer before forwarding. See `first_response` in `gate.py` for the exact limit. If the buffer fills without progress, it passes the stream through without crediting recovery. Compressed and non-SSE replies still use the first byte. After the first answer on an uncompressed SSE stream, only complete data events that pass the progress check and fit the event buffer in `StreamProgress` refresh the timer. Keepalives do not. On compressed and non-SSE streams, bytes still refresh it. Run `python -m pytest tests/test_probe.py tests/test_live_stall.py` for local checks. The GPU experiment has not been repeated with this change.

The idea is not new. LiteLLM has a limit for the first token, [`stream_ttft_timeout`](https://docs.litellm.ai/docs/proxy/timeout), with retries on another server, and there are others. What is measured here is two routers without one. vLLM answers 200 before the first token, so to them a hang looks like a request that is going well. The copy of SGLang does not do that, and there the vLLM router's own `--request-timeout-secs 3` was enough: it lost 0 of 600 to a hung SGLang server (25 took over a second).

For most people the routers' own health check every second is the better choice, see the top and the comparison below.

There are three versions, and **none passed its whole rule**. The rule for each was committed before its counted runs (`judge.py`).

### Version 3, with a 7 billion parameter model and a card per server
Four vLLM 0.35.0 servers with Qwen2.5-7B-Instruct, each with its own RTX PRO 4000 Blackwell (24 GB), on a rented computer. I ran nothing else there, but its load went up to 66.1 at times, so others were probably on it too. The sender was never more than 0.04 seconds late. round_robin, main builds, 210 runs, none cut off or left out. Without a fault they answer 50 requests a second for the four servers, the load levels below are shares of that. The longest prompts were 3,900 words (15,212 tokens), which one server reads in 2.89 to 2.95 seconds.

**Version 3 failed its rule. It passed 28 of 30 points**, and one failed point is enough. The two are prompts that hold up the server, and a slow server.

On both routers it passed `hang`, `frozen`, no fault and long prompts, and at 50 and 70% load `hang` and no fault. At 90% only no fault is judged, and it passed. `python judge.py cards` prints every point.

Both misses are on the vLLM router, and in neither did the gate take a server out:
- Prompts that hold up the server: 36 of 600 failed in the worst run with the gate, 35 without. The rule compares worst with worst, so one request decides it, and chance alone can. That was known when the rule was written.
- Slow: in one of 3 runs 13 requests failed with the gate, none without. On SMG it was the other way round, 10 in one run without it. They are requests to the slow server that just missed the 8 seconds.

At 20 requests a second, `hang` and `frozen`, both routers, 3 runs each: with default settings 150 of 600 failed, with the 5 second check 50 to 51, with the gate 0. The server got traffic again after 7.5 to 8.5 s with the gate. The table further down has the same settings again, by router.

A hung server at higher load, share of the requests that failed. The last column is what the gate adds to the first token when nothing is broken:

| Load | Router | Default | `/health_generate` every 5 s | Gate 3 | Back after, gate 3 | Added delay |
|---|---|---:|---:|---:|---:|---:|
| 50%, 25 a second | vLLM router | 24.9% | 8.4% | 0% | 8 s | +0 ms |
| 50%, 25 a second | SMG | 24.9 to 25.1% | 8.3 to 8.4% | 0% | 8 s | +1 ms |
| 70%, 35 a second | vLLM router | 25% | 8.4% | 0% | 7.8 s | +1 ms |
| 70%, 35 a second | SMG | 25% | 8.3 to 8.4% | 0% | 7.5 to 7.8 s | +1 ms |
| 90%, 45 a second | vLLM router | 25% | 10.9 to 11% | 34.1 to 35.9% | 5.3 to 5.5 s | +0 ms |
| 90%, 45 a second | SMG | 25% | 23 to 23.8% | 39.7 to 39.9% | 10.3 s | +1 ms |

![A hung server, by load](graphs/by-load.png)

The graph and the tables count requests sent while the server was stuck. On SMG at 90% load more failed after that, see below.

**At 90% load the gate loses more than doing nothing.** Three servers cannot carry it. The rule does not judge this case, because that was clear before the runs.

Version 2 at 70% load: taken out 0 times in 6 runs, 25% failed, the same as without it.

Long prompts and no fault. No server was taken out. Failed requests:

| Prompts | Router | Runs | Default | Gate 3 | Default, all runs | Gate 3, all runs |
|---|---|---:|---:|---:|---:|---:|
| 3 second prompts, 2% of requests | vLLM router | 6 | 0 to 35 | 0 to 36 | 50 | 52 |
| 3 second prompts, 2% of requests | SMG | 6 | 0 to 46 | 0 to 45 | 59 | 57 |
| 1,800 word prompts, 10% of requests | vLLM router | 3 | 33 to 55 | 29 to 38 | 121 | 102 |
| 1,800 word prompts, 10% of requests | SMG | 3 | 1 to 46 | 2 to 44 | 84 | 71 |

- At 20 requests a second and no fault: it added 1 to 2 ms to the first token.
- With a server stuck, 14 to 15 of 600 took over a second, and the slowest 1% took 2.594 to 2.722 seconds or more. With the health check it was 0 and 0.553 to 0.557.
- It does not save the 2 to 3 answers per run that were already streaming, and does nothing for a server 20 times slower: 0 to 13 of 600 failed with it and 0 to 10 without.

### Against the best settings the routers have, added after the plan
279 extra runs on the same computer, decided after the plan and partly after its first results were seen. They are not part of the verdict. The question: does the gate beat the best that the routers can do themselves? For most cases it does not.

The checks ask `/health_generate` every second, give up after 1 second and have the breaker time of 5 seconds that the gate also gets. The 5 second check keeps the default of 60. That changes nothing here: no breaker opened in any of the 258 runs with a check (`events.py`). Failed requests, 3 runs each. At higher load the 5 second check and the gate are from the judged runs:

| Hung server | Router | Every 5 s | Every 1 s, 2 failures | Every 1 s, 1 failure | Gate 3 | Back after, 1 failure | Back after, gate 3 |
|---|---|---:|---:|---:|---:|---:|---:|
| `hang`, 20 a second | vLLM router | 51 | 11 | 5 to 6 | 0 | 0.8 to 1 s | 8.3 s |
| `hang`, 20 a second | SMG | 51 | 11 | 5 to 6 | 0 | 1.3 s | 8.5 s |
| `frozen`, 20 a second | vLLM router | 51 | 11 | 6 | 0 | 0.5 to 0.8 s | 7.8 s |
| `frozen`, 20 a second | SMG | 51 | 11 | 5 to 6 | 0 | 0.8 s | 7.5 to 7.8 s |
| `hang`, 50% load | vLLM router | 63 | 13 | 6 to 7 | 0 | 0.8 s | 8 s |
| `hang`, 50% load | SMG | 62 to 63 | 12 to 13 | 6 to 7 | 0 | 1 s | 8 s |
| `hang`, 70% load | vLLM router | 88 | 18 to 27 | 9 to 10 | 0 | 0.8 s | 7.8 s |
| `hang`, 70% load | SMG | 87 to 88 | 17 to 18 | 9 | 0 | 0.8 s | 7.5 to 7.8 s |
| `hang`, 90% load | vLLM router | 147 to 149 | 223 to 257 | 261 to 282 | 460 to 485 | 0.5 to 0.8 s | 5.3 to 5.5 s |
| `hang`, 90% load | SMG | 310 to 321 | 280 to 706 | 294 to 696 | 536 to 538 | 0.8 to 1 s | 10.3 s |

- **At 90% load:** three servers cannot carry it. On the vLLM router the 5 second check did best, 147 to 149 of 1,350 failed, then the 1 second one with 223 to 282 (probably because the other three are overloaded sooner), then default settings with 337 to 338, and the gate was worst with 460 to 485. On SMG the 1 second check lost 280 to 706, the 5 second one 310 to 321, the gate 536 to 538, and in 7 of 9 runs with a check another 99 to 275 failed after the server was back. With those, every one of the 9 lost more than default settings, 399 to 706.
- **Why SMG swings at 90% load:** it marks a server as busy when 8 requests wait there, looks every 10 seconds, and avoids marked servers. In the two worst runs, 696 and 706 failed, one server was marked at second 12 of the fault, so two servers got everything. At second 22 the marks changed places, and until second 32 only one server was left without a mark. In the other 7 runs with a check no server was marked before second 22, and one server alone was left only after second 30, when the fault's requests had all been sent. With default settings no server was marked (`events.py`).
- **Hang at other moments:** the hang always began at about the same moment between two checks. 24 more runs moved it over the whole second and changed its length: 5 to 10 failed with one failure and 11 to 15 with two, traffic again after 0.8 to 1.5 s.
- **Hangs of random length with the gate**, 23.4 to 39.9 seconds, 6 runs each: traffic again after a time that varied a lot, vLLM router 0.8 to 8.3 s and SMG 0.5 to 8.3 s. So its "back after" depends on where in its 5 seconds the server recovers.

Is the fast check too eager? Failed requests over all runs, and how often a healthy server was taken out. Default and gate 3 are from the judged runs:

| Traffic | Router | Runs | Default | 1 s, 2 failures | 1 s, 1 failure | Gate 3 | Taken out, 2 failures | Taken out, 1 failure | Taken out, gate 3 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 3 second prompts, no fault | vLLM router | 6 | 50 | 48 | 46 | 52 | 0 | 0 | 0 |
| 3 second prompts, no fault | SMG | 6 | 59 | 57 | 72 | 57 | 0 | 0 | 0 |
| 1,800 word prompts, no fault | vLLM router | 3 | 121 | 116 | 117 | 102 | 0 | 0 | 0 |
| 1,800 word prompts, no fault | SMG | 3 | 84 | 73 | 84 | 71 | 0 | 0 | 0 |

- With short prompts and no fault, 48 runs: 0 failed, healthy servers taken out 0 times. That includes 90% load.
- 90% load with the 3 second prompts, 6 runs: healthy servers taken out 0 times, with 1 failure allowed. That is more than the servers can carry, most requests failed there.

A hang while every prompt has about 16,000 bytes, 3 requests a second, 90 requests per run. The gate allows more time for long prompts, and clients that give up after 8 seconds are gone before that:

| Client gives up after | Router | Default | 1 s, 2 failures | 1 s, 1 failure | Gate 3 | Runs in which the gate acted |
|---|---|---:|---:|---:|---:|---:|
| 8 s | vLLM router | 22 to 23 | 2 to 3 | 1 to 2 | 22 | 0 of 3 |
| 8 s | SMG | 22 | 2 | 1 to 2 | 22 to 23 | 0 of 3 |
| 60 s | vLLM router | 22 to 23 | 2 to 3 | 1 to 2 | 0 | 3 of 3 |
| 60 s | SMG | 22 to 23 | 2 | 1 | 0 | 3 of 3 |

Other settings of the routers, `hang` at 20 requests a second, 3 runs each:
- The vLLM router can send real one-token requests, but only to servers that have none running. A hung server always has some: `--worker-canary-interval-secs 1` lost 150 of 600.
- `--request-timeout-secs 3` with the breaker at 5 seconds, not 60: vLLM router 150, 0.5 to 0.8 s, and SMG 74 to 76, 0.5 to 0.8 s. SMG brings the server back, but tries it with real requests and loses more than with 60.
- SMG has a rule like the gate's built in, `--worker-wedge-secs`, on by default. By its help text HTTP servers give it no signal, only gRPC ones. On the fake servers here it made no difference.

Slow server: 0 of 600 failed with the fast check, but as without it a quarter of the requests took over a second.

### Versions 1 and 2, small model and fake servers
**Do not use version 2.** Every new request made it more patient. Above about 8,000 bytes of prompts a second for each server it never acts, which is why version 3 exists. The runs below are at 20 requests a second with short prompts, where it does act.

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

The table counts requests sent while the server was stuck. Answers already streaming when it got stuck are lost with or without the gate, 1 to 5 in each run of version 2.

The last column is partly luck. Every fault lasted 30 seconds, so the server always recovered at the same point between two tries: just before one on the vLLM router, just after one on SMG. With hangs of random length, version 3 needed anything from under one second to over eight on both.

On real vLLM both versions passed every point that was tested. On fake servers **both failed**, so the gate failed its rule:
- Version 1: it added 29 to 70 ms to the first token on a very busy computer, where the limit was 10 (1 ms on a quiet Mac), and once took out a healthy server that was reading long prompts.
- Version 2 also allows for prompts whose client gave up. It took out no healthy server in the judged runs and added 1 to 2 ms on reserved CPU threads. It missed the rule by one request: with long prompts that block a server, 80 of 600 requests failed with it and 79 without.

The two results do not contradict each other. The two points that failed were not tested on real vLLM: there the delay had no limit, because it varies more than 10 ms between runs, and long prompts that block a server ran on fake servers only. Version 1 also met a busier computer on fake servers. How often a real server is blocked like that is not known.

Two finished runs of version 1 on fake servers (vLLM router, cache_aware, `hang` and `frozen`) were replaced after `gate.py` stopped judging `/render` calls. In both old ones the server got no traffic in the 10 seconds after it recovered. In the new ones that is still so for `frozen`. Three runs on real servers from an overloaded computer were removed too. None of the five is in a table. Other version 1 runs from before that change may still be there. It makes no difference for round_robin.

Where it hurts or does not help:
- Prompts that take 9 seconds to read, 3 times slower than it allows for: SMG lost 8 to 236 of 1200 requests with it and 0 to 14 without.
- cache_aware on the vLLM router: only 6 to 7 requests reach the stuck server, too few for it to act.
- It needs the router's `--cb-timeout-duration-secs 5`. With the default of 60 seconds the server came back after 32.9 to 35.4 seconds.
- It is one more process that can fail. Versions 1 and 2 ran at 20 requests a second only, except for the check of version 2 at 70% load above.
- A slow server: no help. On real vLLM 150 of 600 requests to a server 20 times slower failed with it and without it, in every run. The rule only asks that it is not worse.
- Requests it moves have waited first. With one server stuck, 17 to 21 of 600 took over a second on fake servers, and the slowest 1% took 2.7 to 3.7 seconds or more. With the health check it was 0.27, but there 51 to 52 failed. On real vLLM the slowest 1% took 3 to 4.4 seconds or more.
- Answers already streaming from the stuck server. They are lost with every setting. The 1 to 5 per run are few only because the answers are 20 tokens long. The number is about requests a second for that server times seconds per answer.
- SMG's `--request-timeout-secs 3` alone lost 23 to 24 (18 to 22 on real vLLM), but it ends every answer that takes longer. The server got no more traffic in the 10 seconds after it recovered, probably because these runs kept the breaker's default of 60 seconds, which the gate's runs did not.

## What it means
**Looks like a bug**
1. vLLM router, cache_aware (its default policy), no fault needed: with a stock vLLM server it does not keep a conversation on one server. It asks `/render` for tokens and falls back to `/tokenize` on 404, 405 or 501 (`src/backend/preprocess.rs:619`). Since v0.32 vLLM answers 403 there unless started with `--enable-scale-out`, so the fallback is skipped and requests go by load alone. With tools it also happened when the server answered 404. The docs mention `--enable-scale-out` for `kv_aware`, not here. Not reported as far as I could find. Adding 403 to that list fixes chat and `/v1/completions` but not chat with tools. Open PR [#538](https://github.com/vllm-project/router/pull/538) fixes all three (3 runs each).
1. vLLM router, `cut`: the circuit breaker never opens for a server that drops streams. I reported it as [#788](https://github.com/vllm-project/router/issues/788). A stream that hits `--request-timeout-secs` is not counted either. With that set to 3, a hung vLLM server still cost 150 requests, and 23 to 24 on SMG.
1. vLLM router, `frozen` with cache_aware: one frozen server makes every request to the healthy servers about a second slower. The router asks all servers to turn the prompt into tokens and waits for the slowest, up to `--prefix-preparation-timeout-ms` (1000). Only the deadline is documented. With 50 no request took over a second. It ends once health checks drop the server, after 176 seconds by default.
1. vLLM router, `error` and `restart` with power_of_two: a retry can go back to the server that just failed, because a server that fails at once always looks idle. Small: 1 failed request in 2 of 12 short runs. SMG skips servers it already tried and had none in 12.

The low cache_aware numbers for the vLLM router come from the first point: it was choosing by load. With `--enable-scale-out` a hang costs 112 to 193 requests (103 to 142 with real vLLM), because conversations stick to the hung server.

**Not a bug**
- A hung server keeps getting requests under round_robin on both routers. vLLM's `/health` says 200, so the router cannot know. Checking `/health_generate` every 5 seconds ended it after 10.2 to 10.3 seconds (52 failures, not 150). Every second is better still, see the top.
- SMG's power_of_two sends a hung server almost a full share. It learns the load every 10 seconds, as documented. `--power-of-two-load-metric requests` brings 134 to 138 failures down to 14 to 16, `--load-monitor-interval 1` to 28 to 31.
- If only every second stream is cut, neither breaker opens (75 failures each). Both count failures in a row.

**Longer runs** (260 second fault, main builds, round_robin, 3 runs, fake servers): `hang` on a vLLM server and `cut` on the vLLM router did not stop, 650 of 2600 failed. `frozen`, and `hang` on an SGLang server, stopped after 177 to 178 seconds when the health check failed. SMG lost 13 to 14 to `cut`.

## Not proven
- Real SGLang was not run. Its rows come from a fake server that copies its source code.
- The router tables with real vLLM come from one tiny model, four servers on one graphics card and few CPU cores. Only the runs around the gate had a larger model, a card per server and more load, and only with round_robin. 7 billion parameters is still small. power_of_two and `error` ran on fake servers only.
- Four servers, short answers of 20 tokens, requests at an even pace. With one of ten servers stuck, or with bursts, the numbers are different. Three runs of the same traffic show that a number is stable, not how it varies between kinds of traffic.
- Version 3 was only tried on fake servers, not judged there. It was written after a trial on fake servers showed that version 2 stops working at higher load.
- The 1 second check was added after the first judged results were seen, and no rule was set for it. At higher load and with long prompts it is compared with judged runs from 4 to 5 hours earlier on the same computer. Its load was at most 9.2 then, and up to 66.1 before. Where judged runs of a hang had both a high and a low load, they agree.
- `cut` breaks every stream. The real report was about 250 in 12 hours, and at that rate neither breaker would open.
- No prefill/decode split, no gRPC. The gate was not compared with LiteLLM, Envoy, NVIDIA Dynamo or SMG over gRPC.

## Where it ran
The runs with Qwen2.5-7B: a rented computer with four RTX PRO 4000 Blackwell and 32 processor cores. `results-cards.jsonl` has the judged ones, `results-cards-extra.jsonl` those added later, `results-cards-measured.jsonl` the capacity.

Everything else: Ubuntu 24.04 under WSL2, 6 of 24 threads, on a computer busy with other jobs, so only trust latency where the repeats agree. For version 2 of the gate, and for both versions on real vLLM, the 6 threads were reserved. A vLLM server was missing in 3 series of those runs, I don't know why. The runs it hit were not counted and were repeated. Raw results: `results.jsonl` (fake), `results-real.jsonl` (`real` rows, and `twin` rows for the fake server at the same speed), `results-affinity.jsonl` (conversations), `results-mitigation*.jsonl` (the gate), `results-delay.jsonl` (its delay on a quiet Mac), `results-probe.jsonl` (one stuck real server), `results-mac.jsonl` (a check on a Mac, 1 run each). The full router logs are too large to keep here. `router-events.jsonl` has what this page uses from them, and `python events.py` shows how often a breaker opened and when SMG marked servers. `python check_readme.py` checks the measured numbers on this page against all of these.

## Run it
```
uv sync --locked
uv run pytest -q
uv run python run.py --router direct --fault hang      # no router needed: 150 of 600 fail
uv run python judge.py cards
uv run python run.py --router smg --bin /path/to/smg --policy round_robin --fault hang
OUT=mine.jsonl uv run python matrix.py run smg-main=smg:/path/to/smg vllm-main=vllm:/path/to/vllm-router
OUT=mine.jsonl uv run python matrix.py checks smg-main=smg:/path/to/smg vllm-main=vllm:/path/to/vllm-router
OUT=mine.jsonl uv run python matrix.py table
uv run python affinity.py /path/to/vllm-router 9000 403
VLLM=/path/to/vllm MODEL=/path/to/model PY="uv run python" OUT=mine-affinity.jsonl bash real.sh affinity vllm-main=/path/to/vllm-router
uv run python graphs.py
```
Without `OUT` the finished runs in this repository are skipped, so nothing runs. The tests need no router and no graphics card, and `tests/break_it.py` breaks the code on purpose to show that they notice. Exact versions and commits are in `pyproject.toml`. The first lines of `real.sh` and `pod.sh` show how to run the real servers.
