#!/usr/bin/env python3
"""
plot_bench.py -- plots for the MPI benchmark CSVs written by ./bench.

  python3 model/plot_bench.py results/cluster      # or results/local

Writes, into the same folder:
  goodput_np<P>_<map>.png   goodput vs vector size, one line per algorithm
  speedup_summary.csv       per size: best algorithm and Swing-bw speed vs Rabenseifner
"""
import csv
import glob
import os
import re
import sys

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

STYLE = {
    'mpi': ('#7f7f7f', 'MPI_Allreduce (library)'), 'ring': ('#2ca02c', 'Ring'),
    'rd_lat': ('#aec7e8', 'Rec. doubling (L)'), 'rd_bw': ('#1f77b4', 'Rabenseifner (B)'),
    'swing_lat': ('#ff9896', 'Swing (L)'), 'swing_bw': ('#d62728', 'Swing (B)'),
    'swing_bw2': ('#8c1a1a', 'Swing (B) plain+mirrored'),
}


def fmt(b):
    for u, s in (('GiB', 30), ('MiB', 20), ('KiB', 10)):
        if b >= 2 ** s:
            return f"{b / 2 ** s:g}{u}"
    return f"{b}B"


def load(path):
    data = {}
    with open(path) as f:
        for row in csv.DictReader(f):
            if not (row.get('bytes') or '').isdigit():   # skip MPI warnings mixed into the file
                continue
            data.setdefault(row['algo'], []).append((int(row['bytes']), float(row['median_us'])))
    return data


def plot_one(path, out):
    data = load(path)
    m = re.search(r'np(\d+)_?(\w*)\.csv', os.path.basename(path))
    np_, mapping = (m.group(1), m.group(2) or 'core') if m else ('?', '')
    fig, ax = plt.subplots(figsize=(6.4, 3.6))
    for alg, pts in data.items():
        col, lab = STYLE.get(alg, ('k', alg))
        pts.sort()
        ax.plot([b for b, _ in pts], [b * 8 / (t * 1e-6) / 1e9 for b, t in pts],
                marker='o', ms=2.5, color=col, label=lab)
    ax.set_xscale('log', base=2)
    ax.set_xlabel('Allreduce size')
    ax.set_ylabel('Goodput (Gb/s)')
    ax.set_title(f'{np_} ranks on one node (map-by {mapping})')
    sizes = sorted({b for pts in data.values() for b, _ in pts})
    ticks = sizes[::3]
    ax.set_xticks(ticks)
    ax.set_xticklabels([fmt(t) for t in ticks], fontsize=7, rotation=30)
    ax.grid(alpha=.3)
    ax.legend(fontsize=6.5)
    fig.tight_layout()
    name = os.path.join(out, f'goodput_np{np_}_{mapping}.png')
    fig.savefig(name, dpi=160)
    plt.close(fig)
    return np_, mapping, data


def main():
    folder = sys.argv[1] if len(sys.argv) > 1 else 'results/cluster'
    files = sorted(glob.glob(os.path.join(folder, 'bench_np*.csv')))
    if not files:
        sys.exit(f'no bench_np*.csv in {folder}')
    summary = []
    runs = {}
    for f in files:
        np_, mapping, data = plot_one(f, folder)
        runs[(np_, mapping)] = data
        times = {a: dict(p) for a, p in data.items()}
        for b in sorted(next(iter(times.values()))):
            avail = {a: t[b] for a, t in times.items() if b in t}
            best = min(avail, key=avail.get)
            ratio = avail['rd_bw'] / avail['swing_bw'] if 'rd_bw' in avail and 'swing_bw' in avail else ''
            summary.append([np_, mapping, b, best, f'{avail[best]:.1f}',
                            f'{ratio:.2f}' if ratio else ''])
    with open(os.path.join(folder, 'speedup_summary.csv'), 'w', newline='') as f:
        w = csv.writer(f)
        w.writerow(['np', 'map', 'bytes', 'best_algo', 'best_us', 'rabenseifner_over_swing_bw'])
        w.writerows(summary)

    # (the placement experiment is plotted by model/cluster_figures.py)
    print(f'plots and speedup_summary.csv written to {folder}/')


if __name__ == '__main__':
    main()
