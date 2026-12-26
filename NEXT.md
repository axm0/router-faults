# Where it stands and what to do next

## Finished
Everything in the README, with its raw results.
- The gate failed its rule in all three versions. Version 3, with a 7 billion parameter model and a card per server: 28 of 30 points, both misses on the vLLM router. The rule and the list of judged runs were committed in `5df5267`, before the first run, and were not changed.
- 279 runs were added after that (`EXTRA` in `matrix.py`, `results-cards-extra.jsonl`). They show that a health check on `/health_generate` every second does nearly as well as the gate for most uses.

## Not done
- A larger, current model. Only the main comparison is worth repeating: default, 1 second check, gate, with a hang at 70% load and long prompts without a fault.
- A hang in which the engine keeps looping and produces nothing. `/health_generate` should miss it, the gate should not. That is the one case where the gate could be clearly better, and it is not measured.
- Servers joining and leaving, more than four servers, uneven traffic.

Before the issue about the 403 answer is posted: look for duplicates again and repeat its steps on the newest main.
