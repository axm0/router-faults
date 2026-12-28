# router-faults

What happens to a streaming LLM request when one of four inference servers stops
responding? This benchmark runs SMG and the vLLM router, injects faults and counts
what clients actually receive. A connection that opens but never delivers the
answer still counts as a failure.

**For a stalled engine, start with the router's built-in health checks.** In the
experiment below, checking once a second and removing a server after two failed
checks cut failures from 150 to 11. A custom proxy recovered more requests, but
some clients waited longer and the proxy failed two of its planned checks.

## Try it locally

These commands use saved GPU results and a simulated worker. No model download,
GPU or router binary is needed.

```sh
uv sync --locked
uv run pytest -q
uv run python run.py --router direct --fault hang
uv run python check_readme.py
```

The direct run sends requests to workers without a router. It gives a baseline
for how many clients lose their answer when one worker hangs.

## What changed with real servers?

Four vLLM servers ran Qwen2.5-7B-Instruct on separate GPUs. One engine stopped
for 30 seconds while clients sent 20 requests per second. Both routers used
round robin. The columns compare the default configuration, three health check
policies and the third version of the proxy.

| | Default | Check every 5 s | Every 1 s, out after 2 failures | Every 1 s, out after 1 | Gate 3 |
|---|---:|---:|---:|---:|---:|
| Failed, of 600 | 150 | 51 | 11 | 5 to 6 | 0 |
| Server gets traffic again after | - | 4.8 to 7.3 s | 0.5 to 1.3 s | 0.5 to 1.3 s | 7.5 to 8.5 s |
| Answers that took over a second | 0 | 0 | 0 | 0 | 13 to 15 |
| Failed at 90% load, of 1,350 | 337 to 338 | 147 to 321 | 223 to 706 | 261 to 696 | 460 to 538 |

The last row is a separate high-load test. At 90% load the remaining servers
couldn't absorb the traffic. Even the proxy lost more requests than the default.
The one-second checks were added after the planned experiment.

## How the proxy works

[The gate](gate.py) watches for progress in the response stream. It asks the
router to retry requests that haven't received a token yet. Before restoring
normal traffic, it waits for a probe request to receive streaming data. A router
health check can redirect future requests, but it can't rescue a request
that's already waiting.

In the original GPU runs the gate passed 28 of 30 checks. With long prompts the worst run lost 36
requests versus 35 without the gate. With a slow server one run lost 13
versus none. [The scoring rules](judge.py) count both as failures.

A [local HTTP test](tests/test_live_stall.py) covers a separate case. The server
answers health checks and sends keepalives on an old stream while new requests
stall. The updated gate ignores those keepalives even after the first answer.
This change has not been measured in the GPU runs above.

## Limits and reproduction

A stopped engine is easier to detect than one that still answers health probes
but stops generating tokens. A healthy model with long processing steps can
also miss a short timeout. Measure those steps before copying the settings.

- [Full report](REPORT.md) covers router versions, fault definitions, graphs,
  configuration flags, all three proxy versions and the hardware used.
- [Reproduce the experiments](REPORT.md#run-it) with router binaries or real GPUs.
- [Inspect the raw stream measurements](counting.py) and [router events](events.py).
