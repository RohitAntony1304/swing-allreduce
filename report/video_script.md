# 5-minute video script

**Target:** about 4:40. That is about 595 spoken words at 140 words per minute (about 4:15),
plus about 25 seconds while the demo commands run. Spoken lines are in quotes and **[ ]**
marks what is on screen. The section headings follow the brief: code, experiments, analysis,
challenges and how they were overcome.

---

## Before you record (2 minutes of setup)

1. Open these in separate windows or tabs so you can switch fast:
   - `results/model/explainer.png`
   - `report/report.pdf` (you need Table I, Table II and Fig. 3)
   - `results/cluster/fig_cluster.png`
   - `results/cluster/fig_extensions.png`
   - `src/allreduce_algos.c`, scrolled to line 76 (`peer_swing`)
   - the Swing paper PDF, at Listing 1
2. Open a terminal in the `swing-project` folder. Make the font big (Cmd + several times).
   Run `make clean` and then `clear`, so the build happens live on camera.
3. Paste the demo commands (below) into a notes app, so you copy them instead of typing.

---

## 0:00–0:15 Intro  [title: first page of report.pdf]
> "Hi, I'm Rohit Antony, IMT2024071. I reproduced the NSDI 2024 paper *Swing: Short-cutting
> Rings for Higher Bandwidth Allreduce* on our course cluster, found a new effect the paper
> doesn't cover, and built two extensions that make Swing faster."

## 0:15–0:50 The problem and the idea  [explainer.png: left half, then right half]
> "When a model trains on thousands of GPUs, each one computes a list of numbers, and everyone
> needs the *sum* of all the lists. That's **allreduce**, often the bottleneck. Recursive
> doubling pairs you with someone 1, 2, 4, then 8 places away. Swing also takes four rounds but
> swings left and right: plus 1, minus 1, plus 3, minus 5. Total distance drops from 15 hops to
> 10, so messages share fewer links."

## 0:50–1:40 Code and live demo  [allreduce_algos.c line 76, then the terminal]
> "I implemented Swing and four other allreduce algorithms in C with MPI, about 550 lines.
> This is Swing's whole partner rule [point at `peer_swing`]. One shared engine runs every
> algorithm; only this partner function changes."

[terminal] `make`
> "It builds with plain mpicc."

[terminal] `mpirun -np 4 ./bench test`
> "This test runs every algorithm on exact data at awkward sizes and compares the result with
> MPI's own allreduce. All passed, here and on the cluster at 4, 7, 8 and 20 processes."

[terminal] `mpirun -np 4 ./bench bench -a ring,rd_bw,swing_bw,swing_bwc -m 65536 -M 1048576 -t 0.1 | column -t -s,`
> "And this is the benchmark. Look at the last rows: `swing_bw` is basic Swing, and
> `swing_bwc` is my copy-free version, already more than twice as fast. More on that soon."

## 1:40–2:15 Experiment 1: reproducing the paper  [report.pdf Table I, then Fig. 2]
> "The paper's results come from simulating 4,096 machines on a torus network. I built a model
> that counts the bytes on every link at every step. It matches the paper closely: Swing's
> congestion factor is 1.199 against the paper's 1.19, and its latency is 39.6 against 40
> microseconds. So the paper's main claims reproduce."

## 2:15–3:00 Experiment 2 and analysis: a real server  [report.pdf Table II, then fig_cluster.png]
> "Our cluster node isn't a torus, though. It's one server with two CPU sockets, and the link
> between them is the slow part. My model predicted Swing pushes up to 3.6 times more data
> across it than Rabenseifner's algorithm. I tested it by putting processes on alternating
> sockets: Swing slowed 3.15 times, Rabenseifner only 2.05. The prediction held."

## 3:00–3:55 Two extensions  [fig_extensions.png: left panel, then right panel]
> "So I improved Swing twice. **Extension one: copy-free Swing.** My first version copied data
> into a buffer before every send, making it three times slower than ring on big messages. The
> paper never explains how to avoid that. I showed that Swing's blocks nest like a binary tree,
> so with the right block order every message is one contiguous piece. No copies, and up to 2.2
> times faster on the cluster.
> **Extension two: hierarchical Swing.** Swing inside each socket, one small exchange across,
> then Swing inside again, so only the minimum data crosses the slow link. It's up to 1.28 times
> faster than flat Swing, and at 20 processes it beat Intel MPI's own allreduce by up to 1.34
> times for medium messages. Above 2 MiB it's about 5% slower, so it's not a win everywhere."

## 3:55–4:35 Challenges and how I overcame them  [Listing 1 in the paper, then report.pdf Section VI]
> "Four challenges. One: the paper's pseudocode is wrong. For 8 machines it sends 7 blocks instead
> of 4. I derived the correct rule and checked it up to 1,024 machines, and that rule made
> Extension one possible. Two: no 4,096-machine system, so I built the model and checked it
> against the paper's numbers. Three: Intel MPI silently ignored my pinning flags, so I used
> Intel's own settings and logged where every process ran. Four: I'm off campus, so a friend ran
> my scripts. I made each one a single self-checking command that saves every log."

## 4:35–4:50 Wrap-up  [fig_cluster4.png or report.pdf page 2]
> "The takeaway: the best allreduce depends on the machine's shape, and with these two
> extensions Swing also works well on a multi-socket server. All the code, data, figures and
> Claude prompts are in the submission. Thanks for watching."

---

## Optional extra shot (only if you have spare time)

This shows hierarchical Swing detecting sockets by itself:

```bash
SWING_SOCKETS=2 SWING_DEBUG=1 mpirun -np 8 ./bench bench -a swing_bwc,swing_hier -m 1048576 -M 1048576 -t 0.2 | column -t -s,
```

> "Here it reports it found two sockets and chose the hierarchical path."

A laptop has only one real socket and `SWING_SOCKETS=2` just pretends it has two, so the times
here won't show a speedup. Don't point at the numbers; use the cluster figure for those.

---

**Recording tips**
- Use QuickTime (File → New Screen Recording) or OBS at 1080p. Use earphones with a mic for
  clearer sound.
- Rehearse once with a timer. If you run long, shorten the Experiment 2 section first.
- Laptop benchmark numbers change a little on each run. That's normal, and the cluster figures
  are the official results.
- Upload to Google Drive and set sharing to "Anyone with the link: Viewer". Test the link in a
  private browser window before you submit it.
