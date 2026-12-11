# Swing allreduce: reproduction and extension

Course project reproducing **"Swing: Short-cutting Rings for Higher Bandwidth Allreduce"**
(De Sensi, Bonato, Saam, Hoefler, NSDI 2024, [arXiv:2401.09356](https://arxiv.org/abs/2401.09356)).

## The idea in one paragraph
In an *allreduce*, every computer has a list of numbers, and at the end every computer must
hold the element-wise sum of all lists. It is the main communication step when training
neural networks on many GPUs. The classic fast method, *recursive doubling*, pairs each
computer with partners at distance 1, 2, 4, 8, 16 … In a *torus* network (computers wired in
a ring or grid, as in Google TPU pods), far-away partners mean messages travel many hops and
fight over the same cables. **Swing** chooses partners by swinging left and right:
+1, −1, +3, −5, +11 … The distances are 1, 1, 3, 5, 11, 21 instead of 1, 2, 4, 8, 16, 32.
Partners are closer, so links are less congested, while the number of steps stays at log₂p.

## What is in this folder
| Path | What it is |
|---|---|
| `src/allreduce_algos.c/.h` | MPI implementation of Swing (latency-optimal, bandwidth-optimal, and a 2-port plain+mirrored version), the baselines (ring, recursive doubling, Rabenseifner), and **our two extensions**: copy-free `swing_bwc`/`rd_bwc` and hierarchical `swing_hier`. |
| `src/bench.c` | Correctness test against `MPI_Allreduce`, and a timing benchmark that writes CSV. |
| `model/torus_model.py` | Link-level cost model of all algorithms on 2D/3D tori, using the paper's network parameters. It reproduces Table 2 and the Fig. 6 latencies. |
| `model/socket_traffic.py` | Extension: counts how many bytes each algorithm sends across CPU sockets on a multi-socket node. |
| `model/plot_bench.py` | Plots for the benchmark CSVs. |
| `run_cluster.sh` | One-shot script for the course cluster (build, test, benchmark). Detects Intel MPI / Open MPI pinning. |
| `run_extension.sh` | Cluster benchmark of both extensions with ranks split evenly between the sockets (8, 16, 20 ranks). |
| `run_placement.sh` | Placement experiment with Intel MPI pinning (packed vs alternating sockets); run after `run_cluster.sh`. |
| `model/cluster_figures.py` | Figures and summary numbers for the pinned cluster runs and the extensions (`fig_cluster4.png`, `fig_extensions.png`). |
| `results/model/` | Model output (CSV + plots). |
| `results/local/` | Benchmark on a laptop (Apple M3 Pro, 8 ranks), used for development. |
| `results/cluster/` | Cluster results: 2x Intel Xeon E5-2630 v4 (20 cores), Intel MPI 2018. `bench_np*_core.csv` are the scaling runs (2-20 ranks); Intel MPI ignored their pinning flag, so they ran unpinned, and `bench_np16_socket.csv` likewise is *not* a valid placement run. The pinned runs are `placement_np16_{compact,scatter}.csv`, with the actual pinning in `pinning_np16_*.txt`. |
| `report/` | 2-page report (HTML source and PDF) and the 5-minute video script. |
| `PROMPTS.md` | The prompts given to Claude to produce this code (required by the course). |

## How the implementation works
All butterfly-style algorithms share one engine that only needs a *peer function*:

```
recursive doubling : peer(r, s) = r XOR 2^s
Swing              : peer(r, s) = r + rho(s)  if r is even,  r - rho(s)  if r is odd   (mod p)
                     rho(s) = 1 - 2 + 4 - 8 + ... (s+1 terms) = (1 - (-2)^(s+1)) / 3
mirrored Swing     : peer_m(r, s) = -peer(-r, s)   (same pattern, opposite direction)
```

For the bandwidth-optimal (reduce-scatter + allgather) variants, the vector is cut into p
blocks. Let `R(x, s)` be the set of blocks node x is responsible for after steps 0..s-1:

```
R(x, log2 p) = {x}
R(x, s)      = R(x, s+1)  ∪  R(peer(x, s), s+1)
```

At reduce-scatter step s, node r sends `R(q, s+1)` to its peer q and receives (and adds)
`R(r, s+1)`. The allgather replays the steps backwards. The tables are precomputed once per
plan, so a call does no extra planning work.

Non-power-of-two rank counts fold the extra ranks into the first ones (the standard trick).
The same fold is used for every algorithm so the comparison stays fair.

## Build and run

Locally (needs an MPI, e.g. `brew install open-mpi`):
```bash
make
```
```bash
mpirun -np 8 ./bench test
```
```bash
mpirun -np 8 ./bench bench -t 0.2 -M 67108864 > results/local/bench_np8_core.csv
```
```bash
python3 model/torus_model.py && python3 model/socket_traffic.py && python3 model/plot_bench.py results/local
```

On the course cluster (shared account, so work only inside your own ID folder):
```bash
scp -r swing-project <user>@<cluster-ip>:~/IMTxxxxxxx/
```
```bash
ssh <user>@<cluster-ip>
```
```bash
cd ~/IMTxxxxxxx/swing-project && nohup bash run_cluster.sh IMTxxxxxxx > run.out 2>&1 &
```
It finishes in about 5 minutes on the 20-core node. Then run the placement experiment:
```bash
cd ~/IMTxxxxxxx/swing-project && nohup bash run_placement.sh > placement.out 2>&1 &
```
(`run_placement.sh` has the ID `IMT2024071` written in its wait loop; change it for another ID.)
Copy the results back from the laptop:
```bash
scp -r <user>@<cluster-ip>:~/IMTxxxxxxx/swing-project/results/cluster results/
```
```bash
python3 model/plot_bench.py results/cluster && python3 model/cluster_figures.py
```

`./bench bench` options: `-a swing_bw,rd_bw` (subset of algorithms), `-m`/`-M` (min/max
bytes), `-t` (seconds per data point). Algorithms: `mpi ring rd_lat rd_bw swing_lat swing_bw swing_bw2`.

## Our extensions
**1. Copy-free Swing (`swing_bwc`, also `rd_bwc`).** The paper says it "logically remaps" the
blocks so each message is contiguous, but not how. The block sets R(x, s) nest like a binary tree:
R(x, s) splits exactly into R(x, s+1) and R(peer(x, s), s+1) (verified for p = 2 … 1,024). Numbering
the blocks in the depth-first order of that tree (p = 8: 0, 3, 4, 7, 1, 6, 2, 5) makes every set a
contiguous slice, so messages are sent straight from the user buffer and allgather data is
received straight into place: no packing copies (`build_ranges` in the C code).

**2. Hierarchical, socket-aware Swing (`swing_hier`).** A copy-free Swing reduce-scatter among the
k ranks of each socket, then one exchange of each rank's 1/k share with its twin on the other
socket, then a Swing allgather in the socket. Only 2n bytes cross sockets (flat Swing: up to 7n).
Sockets are detected from the core each rank runs on (`/sys/.../physical_package_id`; set
`SWING_SOCKETS=k` to emulate k sockets by rank on other machines). It uses a ring inside a socket if
k is not a power of two, and falls back to flat Swing if the sockets hold different numbers of ranks.
`SWING_DEBUG=1` prints which path it takes.

## Correctness
`./bench test` checks every algorithm against `MPI_Allreduce` on vectors of 1 to 100,003
elements: fewer elements than ranks, sizes not divisible by p, and large sizes. It uses
integer-valued data so sums are exact. Every algorithm passes on p = 1–12, 16 and 32 ranks
with 1–4 (emulated) sockets on the laptop, and on 4, 7, 8, 16 and 20 ranks on the cluster.

## Key results so far
* **Model vs paper, congestion deficiency of Swing (B):** 1.199 / 1.037 / 1.008 for 2D / 3D / 4D
  tori, against the paper's 1.19 / 1.03 / 1.008.
* **Model vs paper, 32 B latency on a 64×64 torus:** Swing 39.6 µs (paper 40), recursive
  doubling 56.5 µs (57), bucket 227 µs (230), rings 7.4 ms (7 ms).
* **Model, 64×64 torus:** Swing is the best algorithm from 32 B to 64 MiB. It is 42–70%
  faster than the next best up to 16 MiB, peaking at 64 KiB (the paper's packet-level
  simulation reports up to 2.2×). Bucket overtakes it from 128 MiB, as in the paper.
* **Cluster (16 pinned ranks):** all algorithms pass the correctness test on 4, 7, 8 and 20 ranks.
  Swing (B) is 3–16% faster than Rabenseifner at every size up to 2 MiB and ties above. Intel's
  `MPI_Allreduce` wins up to 512 KiB and ring wins large vectors (memory-bound past ~2 MiB).
* **Cluster placement test:** alternating ranks between sockets slows Swing (B) 3.15× but
  Rabenseifner only 2.05× (64 KiB–1 MiB), matching the model's prediction (6.7× vs 3.6× more
  cross-socket bytes). For ≥ 4 MiB the effect disappears because memory bandwidth is the limit.
* **Extension 1 on the cluster (16 ranks, 8+8):** copy-free Swing is 1.2–2.2× faster than
  the packing version at every size, halves the gap to ring for 2–16 MiB (3.1× → 1.6× slower),
  and is within 4% of ring at 64 MiB.
* **Extension 2 on the cluster:** with 8+8 ranks, Rabenseifner beats flat Swing by up to 1.27×
  (model: 2n vs 4.5n socket traffic); hierarchical Swing is up to 1.28× faster than flat Swing
  and ties Rabenseifner. With 20 ranks (10+10) it is the fastest of all 7 algorithms from 16 to
  128 KiB, up to 1.34× faster than Intel's `MPI_Allreduce`. Above 2 MiB it is ~5% slower than
  flat Swing (memory-bound).
* **Cross-socket traffic model:** on a 2-socket node with ranks packed per socket,
  Rabenseifner always sends 2n bytes across sockets. Swing (B) sends 3n to 7.1n for 8 to 64
  ranks. No rank placement fixes this (exhaustive check for 8 ranks; random and annealing
  search for 16–64). Swing is designed for tori; on hierarchical machines recursive doubling
  fits the hierarchy better.
