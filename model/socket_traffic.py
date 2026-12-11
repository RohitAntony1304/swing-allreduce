#!/usr/bin/env python3
"""
socket_traffic.py -- how much allreduce data crosses between CPU sockets?

Our cluster node is not a torus: it is a multi-socket shared-memory machine.  Ranks
0..p/S-1 sit on socket 0, the next p/S on socket 1, ... (mpirun --map-by core).
Traffic between ranks on different sockets must cross the inter-socket link
(UPI / Infinity Fabric), which is the "congested link" of this machine.

For each algorithm we count, for an allreduce of n bytes, the total bytes that cross
a socket boundary (in units of n).  We then ask: can a smarter rank->core placement
make Swing as socket-friendly as recursive doubling?  We search placements with
simulated annealing.

Usage: python3 model/socket_traffic.py [--sockets 2]
"""
import argparse
import math
import random


def rho(s):
    return (1 - (-2) ** (s + 1)) // 3


def swing(r, s, p):
    return (r + rho(s)) % p if r % 2 == 0 else (r - rho(s)) % p


def rd(r, s, p):
    return r ^ (1 << s)


def rtable(peer, p):
    """R[s][x] = set of blocks x is responsible for after steps 0..s-1 (see C code)."""
    L = int(math.log2(p))
    R = [[None] * p for _ in range(L + 1)]
    for x in range(p):
        R[L][x] = frozenset([x])
    for s in range(L - 1, -1, -1):
        for x in range(p):
            R[s][x] = R[s + 1][x] | R[s + 1][peer(x, s, p)]
    return R


def crossing_bw(peer, p, sock):
    """Bytes (in units of n) crossing sockets in a bandwidth-optimal allreduce.
    sock[r] = socket of the core that hosts virtual rank r."""
    L = int(math.log2(p))
    R = rtable(peer, p)
    tot = 0.0
    for s in range(L):
        for r in range(p):
            q = peer(r, s, p)
            if sock[r] != sock[q]:
                tot += 2 * len(R[s + 1][q]) / p      # x2: reduce-scatter + allgather
    return tot


def crossing_lat(peer, p, sock):
    L = int(math.log2(p))
    return sum(1.0 for s in range(L) for r in range(p) if sock[r] != sock[peer(r, s, p)])


def crossing_ring(p, sock):
    return sum(2 * (p - 1) / p for r in range(p) if sock[r] != sock[(r + 1) % p])


def crossing_hier(p, sock):
    """Hierarchical Swing (our extension): each rank sends its 1/k share to its twin on the
    other socket and receives the twin's share; nothing else crosses.  Needs equal sockets."""
    S = len(set(sock))
    k = p // S
    return 2.0 * k * (1.0 / k) if S == 2 else float('nan')   # k ranks x n/k bytes x 2 directions = 2n


def anneal(peer, p, S, iters=20000, seed=1):
    """Search a placement (virtual rank -> socket, equal sizes) minimising crossing."""
    rng = random.Random(seed)
    sock = [r * S // p for r in range(p)]
    cur = crossing_bw(peer, p, sock)
    best = cur
    T = 1.0
    for i in range(iters):
        a, b = rng.randrange(p), rng.randrange(p)
        if sock[a] == sock[b]:
            continue
        sock[a], sock[b] = sock[b], sock[a]
        new = crossing_bw(peer, p, sock)
        if new <= cur or rng.random() < math.exp((cur - new) / T):
            cur = new
            best = min(best, cur)
        else:
            sock[a], sock[b] = sock[b], sock[a]
        T = max(0.01, T * 0.9995)
    return best


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--sockets', type=int, default=2)
    args = ap.parse_args()
    S = args.sockets
    print(f"Bytes crossing between {S} sockets during one allreduce of n bytes (units of n)")
    print(f"{'p':>4} {'ring':>6} {'rd_lat':>7} {'swing_lat':>9} {'rd_bw':>6} {'swing_bw':>8} "
          f"{'swing_bw best placement':>24} {'swing_hier':>10}")
    for p in (8, 16, 32, 64):
        sock = [r * S // p for r in range(p)]
        best = anneal(swing, p, S, iters=4000 if p >= 64 else 20000)
        print(f"{p:>4} {crossing_ring(p, sock):6.2f} {crossing_lat(rd, p, sock):7.2f} "
              f"{crossing_lat(swing, p, sock):9.2f} {crossing_bw(rd, p, sock):6.2f} "
              f"{crossing_bw(swing, p, sock):8.2f} {best:24.2f} {crossing_hier(p, sock):10.2f}")
    print(f"\nSame, with round-robin placement (mpirun --map-by socket: rank r on socket r % {S})")
    print(f"{'p':>4} {'ring':>6} {'rd_lat':>7} {'swing_lat':>9} {'rd_bw':>6} {'swing_bw':>8}")
    for p in (8, 16, 32, 64):
        sock = [r % S for r in range(p)]
        print(f"{p:>4} {crossing_ring(p, sock):6.2f} {crossing_lat(rd, p, sock):7.2f} "
              f"{crossing_lat(swing, p, sock):9.2f} {crossing_bw(rd, p, sock):6.2f} "
              f"{crossing_bw(swing, p, sock):8.2f}")
    print("\nWhy: with XOR pairing, recursive doubling splits the ranks into nested halves,\n"
          "so only the last step (with the least data) crosses sockets.  Swing's peers\n"
          "alternate left/right and its reach sets overlap, so no placement confines its\n"
          "early, data-heavy steps to one socket.")


if __name__ == '__main__':
    main()
