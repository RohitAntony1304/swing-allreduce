#!/usr/bin/env python3
"""
cluster_figures.py -- figures and summary numbers from the pinned cluster runs.

Inputs (written by run_placement.sh on the 2-socket Xeon E5-2630 v4 node, 16 ranks):
  results/cluster/placement_np16_compact.csv   ranks 0-9 on socket 0, 10-15 on socket 1
  results/cluster/placement_np16_scatter.csv   ranks alternate between the sockets
The actual placement is confirmed by Intel MPI's pinning report (pinning_np16_*.txt).

Outputs:
  results/cluster/fig_cluster.png      (a) goodput, compact pinning  (b) slowdown when scattered
  printed table: measured slowdown vs predicted increase in cross-socket bytes
"""
import csv
import math
import os
import sys

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

sys.path.insert(0, os.path.dirname(__file__))
import socket_traffic as st  # noqa: E402

D = 'results/cluster'
ALGS = [('mpi', '#7f7f7f', 'MPI_Allreduce (Intel MPI)'), ('ring', '#2ca02c', 'Ring'),
        ('rd_bw', '#1f77b4', 'Rabenseifner (B)'), ('swing_bw', '#d62728', 'Swing (B)'),
        ('swing_bw2', '#8c1a1a', 'Swing (B) plain+mirrored')]


def load(path):
    d = {}
    for r in csv.DictReader(open(path)):
        if not (r.get('bytes') or '').isdigit():      # skip MPI warnings mixed into the file
            continue
        d.setdefault(r['algo'], {})[int(r['bytes'])] = float(r['median_us'])
    return d


def fmt(b):
    for u, s in (('MiB', 20), ('KiB', 10)):
        if b >= 2 ** s:
            return f"{b / 2 ** s:g}{u}"
    return f"{b}B"


def main():
    c = load(os.path.join(D, 'placement_np16_compact.csv'))
    s = load(os.path.join(D, 'placement_np16_scatter.csv'))
    p = 16
    compact = [0 if r < 10 else 1 for r in range(p)]   # 10 cores per socket
    scatter = [r % 2 for r in range(p)]
    pred = {
        'ring': st.crossing_ring(p, scatter) / st.crossing_ring(p, compact),
        'rd_bw': st.crossing_bw(st.rd, p, scatter) / st.crossing_bw(st.rd, p, compact),
        'swing_bw': st.crossing_bw(st.swing, p, scatter) / st.crossing_bw(st.swing, p, compact),
    }
    print("Cross-socket bytes (units of n): compact  rd_bw %.2f  swing_bw %.2f  ring %.2f" % (
        st.crossing_bw(st.rd, p, compact), st.crossing_bw(st.swing, p, compact), st.crossing_ring(p, compact)))
    print("                                 scatter  rd_bw %.2f  swing_bw %.2f  ring %.2f" % (
        st.crossing_bw(st.rd, p, scatter), st.crossing_bw(st.swing, p, scatter), st.crossing_ring(p, scatter)))

    mid = [b for b in c['rd_bw'] if 64 * 2 ** 10 <= b <= 2 ** 20]
    big = [b for b in c['rd_bw'] if b >= 4 * 2 ** 20]
    print(f"\n{'algo':10s} {'predicted x bytes':>18s} {'slowdown 64K-1M':>16s} {'slowdown >=4M':>14s}")
    for a, _, _ in ALGS:
        g1 = math.exp(sum(math.log(s[a][b] / c[a][b]) for b in mid) / len(mid))
        g2 = math.exp(sum(math.log(s[a][b] / c[a][b]) for b in big) / len(big))
        pr = f"{pred[a]:.1f}" if a in pred else '-'
        print(f"{a:10s} {pr:>18s} {g1:16.2f} {g2:14.2f}")

    print(f"\nSwing(B) vs Rabenseifner, compact pinning (time ratio rd_bw/swing_bw):")
    for b in sorted(c['rd_bw']):
        print(f"  {fmt(b):>7s}: {c['rd_bw'][b] / c['swing_bw'][b]:.2f}   "
              f"best overall: {min(c, key=lambda a: c[a][b])}")

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(7.4, 2.9))
    for a, col, lab in ALGS:
        xs = sorted(c[a])
        ax1.plot(xs, [x * 8 / (c[a][x] * 1e-6) / 1e9 for x in xs], marker='o', ms=2.5, color=col, label=lab)
        ax2.plot(xs, [s[a][x] / c[a][x] for x in xs], marker='o', ms=2.5, color=col, label=lab)
    for ax in (ax1, ax2):
        ax.set_xscale('log', base=2)
        ticks = sorted(c['rd_bw'])[::3]
        ax.set_xticks(ticks)
        ax.set_xticklabels([fmt(t) for t in ticks], fontsize=6.5)
        ax.tick_params(axis='y', labelsize=7)
        ax.grid(alpha=.3)
        ax.set_xlabel('Allreduce size', fontsize=8)
    ax1.set_ylabel('Goodput (Gb/s)', fontsize=8)
    ax1.set_title('(a) 16 ranks, packed per socket', fontsize=8.5)
    ax1.legend(fontsize=5.8, loc='upper left')
    ax2.axhline(1, color='k', lw=.8)
    ax2.set_ylabel('time(alternating) / time(packed)', fontsize=8)
    ax2.set_title('(b) slowdown when ranks alternate sockets', fontsize=8.5)
    fig.tight_layout()
    out = os.path.join(D, 'fig_cluster.png')
    fig.savefig(out, dpi=200)
    print('\nwrote', out)
    if os.path.exists(os.path.join(D, 'ext_np16_8x8.csv')):
        extensions(c, s)


def style_x(ax, sizes):
    ax.set_xscale('log', base=2)
    ticks = sizes[::3]
    ax.set_xticks(ticks)
    ax.set_xticklabels([fmt(t) for t in ticks], fontsize=6)
    ax.tick_params(axis='y', labelsize=6.5)
    ax.grid(alpha=.3)
    ax.set_xlabel('Allreduce size', fontsize=7.5)


def extensions(c, s):
    """Extension results (run_extension.sh): ranks split evenly between the sockets."""
    e = {np_: load(os.path.join(D, f'ext_np{np_}_{name}.csv'))
         for np_, name in ((8, '4x4'), (16, '8x8'), (20, '10x10'))}
    e16 = e[16]
    sizes = sorted(e16['ring'])

    print("\nExtension 1, copy-free Swing (16 ranks, 8+8): speed-up over packed Swing, gap to ring")
    for b in sizes:
        print(f"  {fmt(b):>7s}: x{e16['swing_bw'][b] / e16['swing_bwc'][b]:.2f}   "
              f"swing_bwc/ring {e16['swing_bwc'][b] / e16['ring'][b]:.2f}   "
              f"swing_bw/ring {e16['swing_bw'][b] / e16['ring'][b]:.2f}")
    print("\nExtension 2, hierarchical Swing: speed-up over flat copy-free Swing / over best other")
    for np_, d in sorted(e.items()):
        print(f"  {np_} ranks: " + '  '.join(
            f"{fmt(b)} x{d['swing_bwc'][b] / d['swing_hier'][b]:.2f}/"
            f"{min(t[b] for a, t in d.items() if a != 'swing_hier') / d['swing_hier'][b]:.2f}"
            for b in sorted(d['ring']) if b <= 4 << 20))

    def goodput(d, a):
        return [x * 8 / (d[a][x] * 1e-6) / 1e9 for x in sizes]

    # 4-panel figure for the report: (a)(b) baseline cluster results, (c)(d) extensions
    fig, axs = plt.subplots(1, 4, figsize=(10.4, 2.55))
    for a, col, lab in ALGS:
        axs[0].plot(sizes, [x * 8 / (c[a][x] * 1e-6) / 1e9 for x in sizes], marker='o', ms=2, color=col, label=lab)
        axs[1].plot(sizes, [s[a][x] / c[a][x] for x in sizes], marker='o', ms=2, color=col, label=lab)
    axs[0].set_title('(a) 16 ranks packed (10+6)', fontsize=7.5)
    axs[0].set_ylabel('Goodput (Gb/s)', fontsize=7.5)
    axs[0].legend(fontsize=5, loc='upper left')
    axs[1].axhline(1, color='k', lw=.8)
    axs[1].set_title('(b) slowdown, ranks alternate sockets', fontsize=7.5)
    axs[1].set_ylabel('time ratio', fontsize=7.5)
    for a, col, lab, ls in (('ring', '#2ca02c', 'Ring', '-'), ('mpi', '#7f7f7f', 'MPI_Allreduce', '-'),
                            ('swing_bw', '#d62728', 'Swing (B), packing', '--'),
                            ('swing_bwc', '#d62728', 'Swing (B), copy-free', '-'),
                            ('rd_bwc', '#1f77b4', 'Rabens., copy-free', '-')):
        axs[2].plot(sizes, goodput(e16, a), marker='o', ms=2, color=col, ls=ls, label=lab)
    axs[2].set_title('(c) Ext. 1: copy-free, 16 ranks (8+8)', fontsize=7.5)
    axs[2].set_ylabel('Goodput (Gb/s)', fontsize=7.5)
    axs[2].legend(fontsize=5, loc='upper left')
    for (np_, col) in ((8, '#ff7f0e'), (16, '#8c1a1a'), (20, '#9467bd')):
        d = e[np_]
        axs[3].plot(sizes, [d['swing_bwc'][x] / d['swing_hier'][x] for x in sizes], marker='o', ms=2,
                    color=col, label=f'{np_} ranks ({np_ // 2}+{np_ // 2})')
    axs[3].plot(sizes, [e16['swing_bwc'][x] / e16['rd_bwc'][x] for x in sizes], color='#1f77b4', ls=':',
                lw=1.2, label='Rabens. vs flat Swing, 16')
    axs[3].axhline(1, color='k', lw=.8)
    axs[3].set_title('(d) Ext. 2: hierarchical Swing', fontsize=7.5)
    axs[3].set_ylabel('speed-up over flat Swing', fontsize=7.5)
    axs[3].legend(fontsize=5, loc='upper left')
    for ax in axs:
        style_x(ax, sizes)
    fig.tight_layout(w_pad=0.6)
    out = os.path.join(D, 'fig_cluster4.png')
    fig.savefig(out, dpi=220)
    print('wrote', out)

    # 2-panel version of (c)(d) for the video
    fig, (a1, a2) = plt.subplots(1, 2, figsize=(7.4, 2.9))
    for src, dst in ((axs[2], a1), (axs[3], a2)):
        for ln in src.get_lines():
            dst.plot(ln.get_xdata(), ln.get_ydata(), marker=ln.get_marker(), ms=2.5, color=ln.get_color(),
                     ls=ln.get_linestyle(), label=ln.get_label() if not ln.get_label().startswith('_') else None)
        dst.set_title(src.get_title(), fontsize=8.5)
        dst.set_ylabel(src.get_ylabel(), fontsize=8)
        dst.legend(fontsize=6)
        style_x(dst, sizes)
    fig.tight_layout()
    out = os.path.join(D, 'fig_extensions.png')
    fig.savefig(out, dpi=200)
    print('wrote', out)


if __name__ == '__main__':
    main()
