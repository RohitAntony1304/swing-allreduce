#!/usr/bin/env python3
"""explainer_figure.py -- who does node 0 talk to at each step?  Recursive doubling vs Swing
on a 16-node ring (the picture used in the report and the video)."""
import math
import os

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import FancyArrowPatch


def rho(s):
    return (1 - (-2) ** (s + 1)) // 3


def ring_dist(a, b, p):
    d = (b - a) % p
    return min(d, p - d)


def main(out='results/model/explainer.png'):
    p = 16
    pos = {i: (math.cos(math.pi / 2 - 2 * math.pi * i / p), math.sin(math.pi / 2 - 2 * math.pi * i / p))
           for i in range(p)}
    cols = ['#1b9e77', '#d95f02', '#7570b3', '#e7298a']
    fig, axes = plt.subplots(1, 2, figsize=(7.2, 3.5))
    for ax, (title, peer) in zip(axes, [
            ('Recursive doubling: 0 ↔ 1, 2, 4, 8', lambda s: (1 << s) % p),
            ('Swing: 0 ↔ +1, −1, +3, −5', lambda s: rho(s) % p)]):
        for i, (x, y) in pos.items():
            ax.add_patch(plt.Circle((x, y), 0.09, color='#e0e0e0' if i else '#444', zorder=2))
            ax.text(x, y, str(i), ha='center', va='center', fontsize=7,
                    color='white' if i == 0 else 'black', zorder=3)
        tot = 0
        for s in range(4):
            q = peer(s)
            d = ring_dist(0, q, p)
            tot += d
            arc = FancyArrowPatch(pos[0], pos[q], connectionstyle=f"arc3,rad={0.25 if q < p // 2 else -0.25}",
                                  arrowstyle='-|>', mutation_scale=9, color=cols[s], lw=1.8, zorder=1)
            ax.add_patch(arc)
            ax.text(-1.35, -1.22 - 0.17 * s, f'step {s}: node {q}, {d} hop{"s" if d > 1 else ""}',
                    color=cols[s], fontsize=7)
        ax.text(0.35, -1.73, f'total distance {tot} hops', fontsize=8, weight='bold')
        ax.set_title(title, fontsize=9)
        ax.set_xlim(-1.4, 1.4)
        ax.set_ylim(-1.92, 1.2)
        ax.set_aspect('equal')
        ax.axis('off')
    fig.tight_layout()
    os.makedirs(os.path.dirname(out), exist_ok=True)
    fig.savefig(out, dpi=200)
    print('wrote', out)


if __name__ == '__main__':
    main()
