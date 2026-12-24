# router-faults

Runs real LLM request routers in front of fake model servers, makes one of four servers misbehave, and reports what clients saw.

First results, 2026-12-24. 40 requests a second, 30 second fault, default router settings, 8 second client timeout, one run each.
SMG 1.17.1 and vLLM router 0.1.18.1. The faulty server's health check still answers.

| Fault | Policy | SMG failed | vLLM router failed |
|---|---|---:|---:|
| Accepts requests, never answers | round robin | 300 of 1200 | 300 of 1200 |
| Accepts requests, never answers | power of two | 130 of 1200 | 24 of 1200 |
| Cuts every answer off halfway | round robin | 11 of 1200 | 300 of 1200 |

## Not settled yet
- The fake servers always report an empty waiting queue. SMG's rule for stuck servers looks at that queue, so its hang result may not match a real server.
- Compare with a real vLLM server before calling any of this a bug.
- Repeat runs are needed.
- `run.py` still expects the routers at local build paths.

## Reported
vLLM router, worker that drops streams partway through: https://github.com/vllm-project/router/issues/788 (2026-12-24). On main 44aecf3, 200 of 800 requests failed in each of 3 runs. The short script from the report is `repro.py`.
