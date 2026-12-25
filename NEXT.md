# Where it stands and what to do next

## Finished
Everything in the README, with its raw results. The gate passed its rule on real vLLM and failed it on fake servers. The two points it failed there were not tested on real vLLM.

## Not started: a larger model with a graphics card per server
Nothing was rented and no such run exists. The code for it is written but has never run from start to end. The dry run was stopped after a few minutes, so its results do not count and were deleted.

- `pod.sh`: setup, measure, then seven series in order of importance: stuck servers, long prompts, 70% load, the gate's delay, 50% load, 90% load, `slow`.
- `measure.py`: how long a prompt a server reads in 3 seconds, and the capacity. Runs before anything is counted.
- `matrix.py`: the list of runs (tags `pod1` to `pod5`), 204 in total.
- `judge.py cards`: the pass rule. It may still be changed until the first counted run, not after. Rules 1, 2, 4 and 5 are the old ones. New: the 10 ms delay limit also counts on real servers, prompts that hold up a server run on real vLLM with 6 runs each, and there is a rule for higher load. The exact text is at the top of `judge.py`.

Settings planned for the rented computer:
- 4x RTX 4090, else 4x RTX PRO 4500 Blackwell, else 4x RTX PRO 4000 Blackwell, at most $3.56 an hour and $25 in total
- image `runpod/pytorch:1.0.3-cu1281-torch291-ubuntu2404`, 80 GB container disk, port `22/tcp`, `--min-cuda-version 13.0` (vLLM 0.35.0 needs torch 2.14.0, built for CUDA 13)
- Qwen2.5-7B-Instruct, revision `a09a35458c702b33eeacc393d103063234e8bc28`, no account needed
- my estimate, not measured: 45 minutes for setup and measuring, then about 4 hours of runs. If time is short, drop `slow` first, then 90% load, then 50% load.

## Next steps
1. Dry run `pod.sh` on Linux with a small model on the CPU, and the `pod` runs with fake servers (`ENGINE=vllm`). Use different ports for the two.
2. Commit the rule, then rent. Start a timer on the computer that removes it after 6.5 hours and check that its command works there.
3. Copy the results back after every series. Remove the computer when the last one is checked.
4. Update the README, "Not proven", graphs and `check_readme.py`.

Before the issue about the 403 answer is posted: look for duplicates again and repeat its steps on the newest main.
