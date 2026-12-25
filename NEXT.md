# Where it stands and what to do next

## Finished
Everything in the README, with its raw results. The gate passed its rule on real vLLM and failed it on fake servers. The two points it failed there were not tested on real vLLM.

## Under way: a larger model with a graphics card per server
Tried from start to end on the PC with small servers on the processor, and with fake servers. Trial results do not count and were deleted. What the trial changed is in the commit message.
The rule (`judge.py cards`), the runs (`POD` in `matrix.py`, 210) and version 3 of the gate are frozen. They may not change after the first counted run.

## Next steps
1. Dry run `pod.sh` on Linux with a small model on the CPU, and the `pod` runs with fake servers (`ENGINE=vllm`). Use different ports for the two.
2. Commit the rule, then rent. Start a timer on the computer that removes it after 6.5 hours and check that its command works there.
3. Copy the results back after every series. Remove the computer when the last one is checked.
4. Update the README, "Not proven", graphs and `check_readme.py`.

Before the issue about the 403 answer is posted: look for duplicates again and repeat its steps on the newest main.
