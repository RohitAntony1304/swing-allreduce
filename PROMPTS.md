# Prompts used with Claude

The code, model and report drafts in this project were generated with Claude Code
(Anthropic, model Claude Opus 5.5), then checked by running the tests and comparing
against the paper. This file lists the prompts as required by the course.

## Prompt 1 (initial request)
Inputs given to Claude:
* the paper PDF (NHPCpaper.pdf = Swing, NSDI'24) and https://arxiv.org/abs/2401.09356
* the authors' simulator repository https://github.com/HLC-Lab/swing-allreduce-sim/tree/main/allocation_simulations
* the course instructions (project goals, evaluation criteria, 2-page PDF + 5-minute video)
* the cluster details (shared account; work inside a directory named after the student ID)

## What Claude did in response (summary of the session)
1. Read the paper and extracted the peer formula (Eq. 2), Listing 1, the deficiency model
   (Table 2) and the simulation parameters (400 Gb/s links, 100 ns + 300 ns per hop).
2. Wrote `src/allreduce_algos.c`: one butterfly engine parameterised by the peer function,
   used for Swing (L/B/2-port mirrored), recursive doubling and Rabenseifner, plus a ring.
3. Found that the paper's Listing 1, taken literally, sends the wrong blocks (7 of 8 blocks at
   step 0 for p = 8, instead of 4). Derived the recursion R(x,s) = R(x,s+1) ∪ R(peer,s+1) and
   checked it against Listing 1 in Python.
4. Wrote `src/bench.c` (exact-arithmetic correctness test and benchmark) and tested p = 1–32.
5. Wrote `model/torus_model.py` to reproduce Table 2 and the Fig. 6 latencies, since the
   paper's 4,096-node SST simulations cannot run on one cluster node.
6. Proposed and wrote the extension `model/socket_traffic.py` (cross-socket bytes), and added
   a placement experiment to `run_cluster.sh` to test its prediction on the cluster.

## Follow-up prompts
* "I can't run on the campus cluster because I'm at home" / "my friend is on campus, can he run
  it" -> Claude wrote step-by-step instructions for a classmate to run `run_cluster.sh`.
* (screenshot of `IPL WARN> Wrong pinning option: core`) -> Claude found the cluster uses Intel
  MPI, which ignores Open MPI pinning flags, and wrote `run_placement.sh` using
  `I_MPI_PIN_ORDER=compact/scatter` with `I_MPI_DEBUG=4` to record the real pinning.
* "ok i got the zip" -> Claude analysed the results, recomputed the model for the real 10/6
  socket split, wrote `model/cluster_figures.py`, and updated the report, README and video script.
* "there are marks for extensions also" -> Claude implemented hierarchical, socket-aware Swing
  (`swing_hier`) and `run_extension.sh`.
* "is this a good extension or can u make it better" -> Claude assessed it honestly (known idea,
  small expected gain), then found that Swing's block sets nest like a binary tree, implemented
  the copy-free layout (`swing_bwc`, `rd_bwc`), and used it inside `swing_hier`.
* (extension results from the cluster) -> Claude analysed them, wrote the 4-panel figure, and
  rewrote the report's extension section and the video script.
