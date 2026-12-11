# Prompts used with Claude

The code, models and report drafts in this project were generated with Claude Code (Anthropic,
Claude Opus 5.5). I checked them by running the correctness tests and comparing with the paper.
The prompts below are listed in the order I used them. They are paraphrased for clarity, but what
each one asked for is unchanged.

## 1. Project setup

**Prompt:** "Reproduce the Swing allreduce paper (De Sensi et al., NSDI 2024) on our course cluster.
Here are the paper, the authors' simulator repository, the course requirements (code, extensions,
a 2-page report, a 5-minute video) and the cluster access rules (shared account; work only
inside a folder named after my student ID)."

**Result:**
- Claude read the paper and took out the key parts: the peer formula, Listing 1, the congestion
  model and the simulation settings.
- It wrote `src/allreduce_algos.c`: one butterfly engine that takes a peer function and runs
  Swing (latency- and bandwidth-optimal, plus a mirrored variant), recursive doubling and
  Rabenseifner. A ring allreduce is included too.
- It found that Listing 1 in the paper, taken literally, sends the wrong blocks (7 instead of 4
  at step 0 for 8 ranks). It worked out the correct recursion and checked it in Python.
- It wrote `src/bench.c`, which runs an exact correctness test and a benchmark, and tested it
  with 1–32 ranks.
- It wrote `model/torus_model.py` to reproduce the paper's congestion table and latencies,
  because the paper's 4,096-node simulations can't run on one node.
- It wrote `model/socket_traffic.py` and a placement experiment to study cross-socket traffic
  on the cluster.

## 2. Running remotely

**Prompt:** "I can't reach the cluster from home, but a classmate on campus can run jobs for me.
Make the runs easy for someone else to do."

**Result:** One self-checking script (`run_cluster.sh`) that saves all logs, plus step-by-step
instructions.

## 3. Debugging process pinning

**Prompt:** "The cluster run printed `IPL WARN> Wrong pinning option: core`. What went wrong?"

**Result:** The cluster uses Intel MPI, which ignores Open MPI's pinning flags. Claude wrote
`run_placement.sh`, which uses Intel's `I_MPI_PIN_ORDER` and logs where every rank actually ran
(`I_MPI_DEBUG=4`).

## 4. Analysing the cluster results

**Prompt:** "Here are the cluster results. Analyse them and update the figures, report and video
script."

**Result:** Claude re-ran the model for the real 10 + 6 socket split, wrote
`model/cluster_figures.py`, and updated the report, README and video script.

## 5. Designing an extension

**Prompt:** "The course gives marks for extensions. Propose and implement one that builds on
what we found."

**Result:** Hierarchical, socket-aware Swing (`swing_hier`) and `run_extension.sh`.

## 6. Improving the extension

**Prompt:** "Critically evaluate this extension. Is it novel enough, and can it be made
stronger?"

**Result:** Claude judged the hierarchical idea to be known and its expected gain small. It then
showed that Swing's block sets nest like a binary tree, implemented a copy-free block layout
(`swing_bwc`, `rd_bwc`), and used it inside `swing_hier`.

## 7. Final analysis

**Prompt:** "Here are the extension results from the cluster. Analyse them and update the
report and video."

**Result:** The 4-panel cluster figure, a rewritten extensions section, and a new video script.
