#!/usr/bin/env python3
"""
torus_model.py -- link-level cost model of allreduce algorithms on D-dimensional tori.

Why: the paper's headline results come from a packet-level SST simulation of
4,096-node tori, which we cannot run on one cluster node.  This model keeps the part
of the physics that matters for Swing -- how many bytes cross the *busiest* link in
every step -- and drops packet-level detail.

Cost of one algorithm step (cut-through routing, all concurrent messages of the step
share the links they cross):

    T_step = alpha + h * (max hops of any message) + beta * (max bytes on any link)

    alpha = 0.5 us   per-step software/injection overhead (the only fitted value)
    h     = 0.4 us   per hop = 100 ns link latency + 300 ns router latency (paper, Sec. 5)
    beta  = 1/(400 Gb/s) per byte                                      (paper, Sec. 5)

Swing and recursive doubling communicate along one torus dimension per step, and the
pattern is identical on every line of that dimension, so link loads are computed on a
1D ring of that dimension's size.  Messages take the shorter way round; on a tie they
split half/half.

Algorithms (names follow Fig. 6 of the paper):
  swing    best of Swing latency-optimal (L) / bandwidth-optimal (B), 2D ports
           (D plain + D mirrored collectives, each on n/(2D) bytes)
  rd       best of recursive doubling L / B (Rabenseifner), single port (torus-optimised:
           one dimension per step)
  mrd      "mirrored" recursive doubling: rd with the same 2D-ports trick as Swing
  ring     2D Hamiltonian rings (analytic: 2(p-1) steps, each link carries one ring)
  bucket   2D concurrent bucket algorithms (analytic, steps synchronised on the
           largest dimension, Sec. 5.2)

Usage:  python3 model/torus_model.py [--out results/model]
"""
import argparse
import csv
import math
import os

ALPHA = 0.5e-6
HOP = 0.4e-6
BETA = 8.0 / 400e9          # seconds per byte on one 400 Gb/s link


# ----------------------------------------------------------------- peer functions
def rho(s):
    return (1 - (-2) ** (s + 1)) // 3


def swing_peer(a, s, d):
    return (a + rho(s)) % d if a % 2 == 0 else (a - rho(s)) % d


def rd_peer(a, s, d):
    return a ^ (1 << s)


def mirrored(peer):
    return lambda a, s, d: (-peer((-a) % d, s, d)) % d


# ---------------------------------------------------------------- link loads on 1D
def ring_loads(d, flows):
    """flows: list of (src, dst, bytes) on a ring of size d.
    Returns (max bytes on a directed link, max hop count)."""
    plus = [0.0] * d       # link i -> i+1
    minus = [0.0] * d      # link i -> i-1
    hops = 0
    for a, b, nbytes in flows:
        f = (b - a) % d
        if f == 0:
            continue
        g = d - f
        parts = [(+1, f, nbytes)] if f < g else [(-1, g, nbytes)] if g < f else \
                [(+1, f, nbytes / 2), (-1, g, nbytes / 2)]
        for direction, dist, w in parts:
            hops = max(hops, dist)
            x = a
            for _ in range(dist):
                if direction > 0:
                    plus[x] += w
                    x = (x + 1) % d
                else:
                    minus[x] += w
                    x = (x - 1) % d
    return max(max(plus), max(minus)), hops


# ----------------------------------------------------- butterfly-style algorithms
def schedule(dims, start):
    """(dim, sigma) per step, visiting dimensions round-robin from `start`,
    skipping dimensions whose log2(size) steps are used up (Sec. 4.2)."""
    D = len(dims)
    left = [int(math.log2(x)) for x in dims]
    used = [0] * D
    out, k = [], start
    while sum(used) < sum(left):
        if used[k] < left[k]:
            out.append((k, used[k]))
            used[k] += 1
        k = (k + 1) % D
    return out


def butterfly_time(dims, n, peer, multiport, variant):
    """Time of a Swing / recursive-doubling allreduce of n bytes.
    multiport: run 2D collectives (D plain + D mirrored) on n/(2D) bytes each.
    variant 'L': whole (per-collective) vector every step;  'B': reduce-scatter+allgather."""
    D = len(dims)
    colls = [(k, peer) for k in range(D)] + [(k, mirrored(peer)) for k in range(D)] \
        if multiport else [(0, peer)]
    m = n / len(colls)
    scheds = [schedule(dims, start) for start, _ in colls]
    nsteps = len(scheds[0])
    step_ids = list(range(nsteps)) if variant == 'L' else \
        list(range(nsteps)) + list(reversed(range(nsteps)))
    total, bw_part = 0.0, 0.0
    cache = {}
    for j in step_ids:
        chunk = m if variant == 'L' else m / 2 ** (j + 1)
        flows_by_dim = {}
        for (start, pf), sch in zip(colls, scheds):
            dim, sig = sch[j]
            flows_by_dim.setdefault(dim, []).append((pf, sig))
        load, hops = 0.0, 0
        for dim, lst in flows_by_dim.items():
            key = (dims[dim], tuple((id(pf), sig) for pf, sig in lst))
            if key not in cache:   # unit-chunk loads, reused across sizes/steps
                d = dims[dim]
                flows = [(a, pf(a, sig, d), 1.0) for pf, sig in lst for a in range(d)]
                cache[key] = ring_loads(d, flows)
            l1, h1 = cache[key]
            load, hops = max(load, l1 * chunk), max(hops, h1)
        total += ALPHA + HOP * hops + BETA * load
        bw_part += BETA * load
    return total, bw_part


# ------------------------------------------------------------ analytic baselines
def ring_time(dims, n):
    p = math.prod(dims)
    m = n / (2 * len(dims))
    return 2 * (p - 1) * (ALPHA + HOP + BETA * m / p)


def bucket_time(dims, n):
    D = len(dims)
    m = n / (2 * D)
    dmax = max(dims)
    t = 0.0
    for phase in range(D):            # each phase: dmax-1 synchronised ring steps
        chunk = 0.0
        for start in range(D):        # bucket k reduces dims in order start, start+1, ...
            order = [(start + i) % D for i in range(D)]
            chunk = max(chunk, m / math.prod(dims[o] for o in order[:phase + 1]))
        t += 2 * (dmax - 1) * (ALPHA + HOP + BETA * chunk)   # x2: reduce-scatter + allgather
    return t


def all_algos(dims, n):
    sL = butterfly_time(dims, n, swing_peer, True, 'L')[0]
    sB = butterfly_time(dims, n, swing_peer, True, 'B')[0]
    rL = butterfly_time(dims, n, rd_peer, False, 'L')[0]
    rB = butterfly_time(dims, n, rd_peer, False, 'B')[0]
    mL = butterfly_time(dims, n, rd_peer, True, 'L')[0]
    mB = butterfly_time(dims, n, rd_peer, True, 'B')[0]
    return {
        'swing': min(sL, sB), 'swing_L': sL, 'swing_B': sB,
        'rd': min(rL, rB), 'mrd': min(mL, mB),
        'ring': ring_time(dims, n), 'bucket': bucket_time(dims, n),
    }


def congestion_deficiency(dims, peer, multiport):
    """Bandwidth term of the B variant divided by the ideal (2 n (p-1)/p bytes spread over
    2D ports).  For Swing this is the paper's congestion deficiency Xi (Table 2);
    for single-port recursive doubling it is Psi*Xi."""
    n = 2.0 ** 30
    p = math.prod(dims)
    _, bw = butterfly_time(dims, n, peer, multiport, 'B')
    ideal = BETA * 2 * (n / (2 * len(dims))) * (p - 1) / p
    return bw / ideal


SIZES = [2 ** k for k in range(5, 30)]     # 32 B .. 512 MiB


def fmt_size(b):
    for unit, s in (('GiB', 30), ('MiB', 20), ('KiB', 10)):
        if b >= 2 ** s:
            return f"{b / 2 ** s:g}{unit}"
    return f"{b}B"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', default='results/model')
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)

    # 1) Table 2 check: congestion deficiency of Swing (B) on large square tori.
    print("== Congestion deficiency of bandwidth-optimal algorithms (paper Table 2) ==")
    print(f"{'torus':>14} {'Swing(B) model':>15} {'paper':>6} {'mirr.RD(B)':>11} {'paper':>6}")
    paper = {2: 1.19, 3: 1.03, 4: 1.008}
    rows = []
    for D, side in ((2, 1024), (3, 256), (4, 64)):
        dims = [side] * D
        xs = congestion_deficiency(dims, swing_peer, True)
        xr = congestion_deficiency(dims, rd_peer, True)
        pr = (2 ** D - 1) / (2 ** D - 2)
        name = 'x'.join(map(str, dims))
        print(f"{name:>14} {xs:15.3f} {paper[D]:6.3f} {xr:11.3f} {pr:6.3f}")
        rows.append((name, xs, paper[D], xr, pr))
    with open(os.path.join(args.out, 'congestion_deficiency.csv'), 'w', newline='') as f:
        w = csv.writer(f)
        w.writerow(['torus', 'swing_model', 'swing_paper', 'mrd_model', 'rd_paper_bound'])
        w.writerows(rows)

    # 2) Fig. 6 analogue: 64x64 torus, 32 B .. 512 MiB.
    configs = {'64x64': [64, 64], '64x16': [64, 16], '128x8': [128, 8], '256x4': [256, 4],
               '32x32': [32, 32], '8x8x8': [8, 8, 8]}
    allrows = []
    for name, dims in configs.items():
        for n in SIZES:
            t = all_algos(dims, n)
            for alg in ('swing', 'swing_L', 'swing_B', 'rd', 'mrd', 'ring', 'bucket'):
                allrows.append((name, n, alg, t[alg], n * 8 / t[alg] / 1e9))
    with open(os.path.join(args.out, 'model_goodput.csv'), 'w', newline='') as f:
        w = csv.writer(f)
        w.writerow(['torus', 'bytes', 'algo', 'time_s', 'goodput_gbps'])
        w.writerows(allrows)

    print("\n== 32 B allreduce latency on 64x64 torus (paper Fig. 6 annotations) ==")
    t = all_algos([64, 64], 32)
    paper32 = {'swing': '40us', 'rd': '57us', 'mrd': '57us', 'bucket': '230us', 'ring': '7ms'}
    for alg in ('swing', 'rd', 'mrd', 'bucket', 'ring'):
        print(f"  {alg:7s} model {t[alg] * 1e6:9.1f} us   paper {paper32[alg]}")

    print("\n== Swing goodput gain over best other algorithm ==")
    for name in configs:
        best_gain, at = -1, None
        line = []
        for n in SIZES:
            r = {a: tt for (c, nn, a, tt, g) in allrows if c == name and nn == n for _ in [0]}
            other = min(r['rd'], r['mrd'], r['ring'], r['bucket'])
            gain = other / r['swing'] - 1
            line.append(gain)
            if gain > best_gain:
                best_gain, at = gain, n
        cross = next((fmt_size(n) for n, g in zip(SIZES, line) if g < 0 and n > 2 ** 20), 'never')
        print(f"  {name:6s}: max gain {best_gain * 100:5.0f}% at {fmt_size(at):>7}; "
              f"Swing stops winning at {cross}")
    plot(allrows, configs, args.out)


def plot(allrows, configs, out):
    try:
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
    except ImportError:
        print("matplotlib not found: skipping plots")
        return
    style = {'swing': ('#d62728', 'Swing'), 'rd': ('#1f77b4', 'Rec. doubling'),
             'mrd': ('#9467bd', 'Mirrored rec. doubling'), 'ring': ('#2ca02c', 'Hamiltonian rings'),
             'bucket': ('#ff7f0e', 'Bucket')}
    names = ['64x64', '64x16', '128x8', '256x4']
    fig, axes = plt.subplots(1, 4, figsize=(16, 3.6), sharey=True)
    for ax, name in zip(axes, names):
        for alg, (col, lab) in style.items():
            pts = [(n, g) for (c, n, a, t, g) in allrows if c == name and a == alg]
            ax.plot([p[0] for p in pts], [p[1] for p in pts], marker='o', ms=2.5, color=col, label=lab)
        ax.set_xscale('log', base=2)
        ax.set_title(f"{name} torus (model)")
        ax.set_xlabel('Allreduce size (bytes)')
        ax.grid(alpha=.3)
        ticks = [2 ** k for k in range(5, 30, 4)]
        ax.set_xticks(ticks)
        ax.set_xticklabels([fmt_size(x) for x in ticks], rotation=45, fontsize=7)
    axes[0].set_ylabel('Goodput (Gb/s)')
    axes[0].legend(fontsize=7)
    fig.tight_layout()
    fig.savefig(os.path.join(out, 'model_goodput.png'), dpi=160)

    fig, ax = plt.subplots(figsize=(6, 3.4))
    for name in names:
        g = []
        for n in SIZES:
            r = {a: t for (c, nn, a, t, _) in allrows if c == name and nn == n}
            g.append((min(r['rd'], r['mrd'], r['ring'], r['bucket']) / r['swing'] - 1) * 100)
        ax.plot(SIZES, g, marker='o', ms=3, label=name)
    ax.axhline(0, color='k', lw=.8)
    ax.set_xscale('log', base=2)
    ax.set_ylabel('Swing gain vs best other (%)')
    ax.set_xlabel('Allreduce size (bytes)')
    ticks = [2 ** k for k in range(5, 30, 4)]
    ax.set_xticks(ticks)
    ax.set_xticklabels([fmt_size(x) for x in ticks], fontsize=7)
    ax.grid(alpha=.3)
    ax.legend(fontsize=7, title='1,024 / 4,096-node tori', title_fontsize=7)
    fig.tight_layout()
    fig.savefig(os.path.join(out, 'model_gain.png'), dpi=160)
    print(f"\nplots written to {out}/")


if __name__ == '__main__':
    main()
