/*
 * allreduce_algos.c -- Swing allreduce (De Sensi et al., NSDI'24) and baselines,
 * implemented on top of MPI point-to-point (MPI_Isend / MPI_Irecv).
 *
 * Algorithms (all reduce MPI_DOUBLE with SUM):
 *   ring       : classic ring reduce-scatter + allgather (2(p-1) steps)
 *   rd_lat     : latency-optimal recursive doubling   (log2 p steps, full vector each step)
 *   rd_bw      : bandwidth-optimal recursive doubling = Rabenseifner
 *                (recursive-halving reduce-scatter + recursive-doubling allgather)
 *   swing_lat  : latency-optimal Swing                (log2 p steps, full vector each step)
 *   swing_bw   : bandwidth-optimal Swing              (Swing reduce-scatter + allgather)
 *   swing_bw2  : swing_bw split in 2 halves, one "plain" and one "mirrored" collective
 *                running concurrently -- the multi-port trick of Sec. 4.1 for a 1D torus.
 *   rd_bwc, swing_bwc : OUR EXTENSION 1, copy-free ("remapped") versions of rd_bw / swing_bw.
 *                The reduce-scatter block sets of Swing (and of recursive doubling) nest
 *                like a binary tree: R(x,s) splits into R(x,s+1) and R(peer,s+1).  Laying
 *                the blocks out in the depth-first order of that tree makes every set a
 *                contiguous slice, so each message is sent straight from the user buffer
 *                and allgather data is received straight into place: no packing copies.
 *                (The paper mentions "logically remapping" blocks but not how.)
 *   swing_hier : OUR EXTENSION 2, hierarchical (socket-aware) Swing, copy-free inside:
 *                1. Swing reduce-scatter among the k ranks of each CPU socket
 *                2. each rank allreduces its 1/k share with the rank of the same local
 *                   index on the other socket(s) -- the only cross-socket traffic
 *                3. Swing allgather inside each socket
 *                Cross-socket bytes: 2n in total (the minimum), instead of up to 7n for
 *                flat Swing.  If k is not a power of two, steps 1 and 3 use a ring; if
 *                sockets hold different numbers of ranks it falls back to flat swing_bw.
 *
 * The butterfly-style algorithms (rd_*, swing_*) share one engine that is
 * parameterised only by the peer function peer(r, s):
 *   recursive doubling : peer(r,s) = r XOR 2^s
 *   Swing              : peer(r,s) = r + rho(s) (r even) / r - rho(s) (r odd), mod p
 *                        rho(s) = sum_{i=0..s} (-2)^i = (1 - (-2)^(s+1)) / 3
 *   mirrored Swing     : peer_m(r,s) = -peer(-r, s) mod p  (same pattern, opposite direction)
 *
 * Reduce-scatter block sets.  Let L = log2 p.  Define R(x, s) = the blocks node x is
 * responsible for once steps 0..s-1 are done:
 *      R(x, L) = { x }
 *      R(x, s) = R(x, s+1)  U  R(peer(x,s), s+1)
 * At reduce-scatter step s, node r sends R(q, s+1) to q = peer(r,s) and receives
 * (and reduces) R(r, s+1).  The allgather runs the steps in reverse order: at step s
 * node r sends R(r, s+1) and receives R(q, s+1).  This is the recursion behind the
 * paper's get_rs_idxs() (Listing 1).  Blocks are packed into a contiguous buffer
 * before sending (the paper instead remaps them logically; packing is simpler and
 * still correct, at the cost of one extra memory copy).
 *
 * Non-power-of-two p: the p - p' "extra" ranks (p' = largest power of two <= p) first
 * fold their data into ranks 0..p-p'-1, the p' ranks run the algorithm, and the result
 * is sent back.  (The paper has a smarter scheme for Swing on even/odd p, Sec. 3.2;
 * we use the same simple fold for every algorithm so the comparison stays fair.)
 */
#define _GNU_SOURCE            /* sched_getcpu() */
#include "allreduce_algos.h"

#include <sched.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* ---------------------------------------------------------------- helpers */

static int ilog2(int p) { int l = 0; while ((1 << (l + 1)) <= p) l++; return l; }

static int mod(long a, int p) { long m = a % p; return (int)(m < 0 ? m + p : m); }

/* rho(s) = (1 - (-2)^(s+1)) / 3 */
long swing_rho(int s)
{
    long t = 1;
    for (int i = 0; i <= s; i++) t *= -2;
    return (1 - t) / 3;
}

int peer_swing(int r, int s, int p)
{
    long rho = swing_rho(s);
    return (r % 2 == 0) ? mod(r + rho, p) : mod(r - rho, p);
}

int peer_swing_mirror(int r, int s, int p)
{
    return mod(-(long)peer_swing(mod(-(long)r, p), s, p), p);
}

int peer_rd(int r, int s, int p) { (void)p; return r ^ (1 << s); }

typedef int (*peer_fn)(int, int, int);

/* Block layout of `count` elements split into p near-equal blocks. */
static void block_range(int count, int p, int b, int *off, int *len)
{
    int base = count / p, rem = count % p;
    *len = base + (b < rem ? 1 : 0);
    *off = b * base + (b < rem ? b : rem);
}

/* R-table: bit set R[(x*(L+1) + s)*p + b] != 0  <=>  block b in R(x, s). */
static uint8_t *build_rtable(peer_fn peer, int p, int L)
{
    uint8_t *R = calloc((size_t)p * (L + 1) * p, 1);
#define RT(x, s) (R + ((size_t)(x) * (L + 1) + (s)) * p)
    for (int x = 0; x < p; x++) RT(x, L)[x] = 1;
    for (int s = L - 1; s >= 0; s--)
        for (int x = 0; x < p; x++) {
            int q = peer(x, s, p);
            uint8_t *dst = RT(x, s), *a = RT(x, s + 1), *b = RT(q, s + 1);
            for (int i = 0; i < p; i++) dst[i] = a[i] | b[i];
        }
#undef RT
    return R;
}

static const uint8_t *rset(const uint8_t *R, int p, int L, int x, int s)
{
    return R + ((size_t)x * (L + 1) + s) * p;
}

/*
 * Copy-free layout.  slot_of[b] = position of block b in the depth-first order of the
 * block-set tree.  Returns lo[x*(L+1)+s] = first slot of R(x,s); R(x,s) then occupies
 * slots lo .. lo + p/2^s - 1.
 */
static int set_min(const uint8_t *set, int p) { for (int i = 0; i < p; i++) if (set[i]) return i; return p; }

static void dfs_order(const uint8_t *R, peer_fn peer, int p, int L, int x, int s, int *slot_of, int *next)
{
    if (s == L) { slot_of[x] = (*next)++; return; }
    int a = x, b = peer(x, s, p);
    if (set_min(rset(R, p, L, b, s + 1), p) < set_min(rset(R, p, L, a, s + 1), p)) { int t = a; a = b; b = t; }
    dfs_order(R, peer, p, L, a, s + 1, slot_of, next);
    dfs_order(R, peer, p, L, b, s + 1, slot_of, next);
}

static int *build_ranges(const uint8_t *R, peer_fn peer, int p, int L)
{
    int *slot_of = malloc(p * sizeof(int)), next = 0;
    int *lo = malloc((size_t)p * (L + 1) * sizeof(int));
    dfs_order(R, peer, p, L, 0, 0, slot_of, &next);
    for (int x = 0; x < p; x++)
        for (int s = 0; s <= L; s++) {
            const uint8_t *set = rset(R, p, L, x, s);
            int m = p;
            for (int b = 0; b < p; b++) if (set[b] && slot_of[b] < m) m = slot_of[b];
            lo[x * (L + 1) + s] = m;
        }
    free(slot_of);
    return lo;
}

/* Element range of the contiguous slots holding R(x, s). */
static void set_range(const int *lo, int count, int p, int L, int x, int s, int *off, int *len)
{
    int a = lo[x * (L + 1) + s], n = p >> s, end, l;
    block_range(count, p, a, off, &l);
    if (a + n >= p) end = count; else block_range(count, p, a + n, &end, &l);
    *len = end - *off;
}

/* Copy the blocks selected by `set` from data (a slice of `count` elems) into buf. */
static int pack(const double *data, int count, int p, const uint8_t *set, double *buf)
{
    int n = 0, off, len;
    for (int b = 0; b < p; b++)
        if (set[b]) { block_range(count, p, b, &off, &len); memcpy(buf + n, data + off, len * sizeof(double)); n += len; }
    return n;
}

static int set_elems(int count, int p, const uint8_t *set)
{
    int n = 0, off, len;
    for (int b = 0; b < p; b++) if (set[b]) { block_range(count, p, b, &off, &len); n += len; }
    return n;
}

/* --------------------------------------------- generic butterfly engine */

/*
 * One "collective" works on a contiguous slice of the vector and has its own peer
 * function.  Several collectives (plain + mirrored) run concurrently: at every step
 * all their messages are posted with non-blocking calls before waiting, so they can
 * use different links at the same time.
 */
typedef struct {
    peer_fn peer;
    uint8_t *R;        /* reduce-scatter block table (bandwidth-optimal only) */
    const int *lo;     /* non-NULL: copy-free contiguous layout (see build_ranges) */
    double *data;      /* slice of the user buffer */
    int count;         /* elements in the slice */
    double *sbuf, *rbuf;
} coll_t;

/* Reduce-scatter, steps 0 .. L-1.  Afterwards rank r holds the fully reduced block r. */
static void butterfly_rs(coll_t *c, int nc, int p, MPI_Comm comm)
{
    int L = ilog2(p), r;
    MPI_Comm_rank(comm, &r);
    MPI_Request req[8];
    for (int s = 0; s < L; s++) {
        int nr = 0;
        if (c[0].lo) {                       /* copy-free: one contiguous slice each way */
            int roff[2], rlen[2];
            for (int k = 0; k < nc; k++) {
                int q = c[k].peer(r, s, p), soff, slen;
                set_range(c[k].lo, c[k].count, p, L, q, s + 1, &soff, &slen);
                set_range(c[k].lo, c[k].count, p, L, r, s + 1, &roff[k], &rlen[k]);
                MPI_Irecv(c[k].rbuf, rlen[k], MPI_DOUBLE, q, 100 + k, comm, &req[nr++]);
                MPI_Isend(c[k].data + soff, slen, MPI_DOUBLE, q, 100 + k, comm, &req[nr++]);
            }
            MPI_Waitall(nr, req, MPI_STATUSES_IGNORE);
            for (int k = 0; k < nc; k++) {
                double *d = c[k].data + roff[k], *b = c[k].rbuf;
                for (int i = 0; i < rlen[k]; i++) d[i] += b[i];
            }
            continue;
        }
        for (int k = 0; k < nc; k++) {
            int q = c[k].peer(r, s, p);
            const uint8_t *sset = rset(c[k].R, p, L, q, s + 1);
            const uint8_t *rcv  = rset(c[k].R, p, L, r, s + 1);
            int ns = pack(c[k].data, c[k].count, p, sset, c[k].sbuf);
            int nrv = set_elems(c[k].count, p, rcv);
            MPI_Irecv(c[k].rbuf, nrv, MPI_DOUBLE, q, 100 + k, comm, &req[nr++]);
            MPI_Isend(c[k].sbuf, ns, MPI_DOUBLE, q, 100 + k, comm, &req[nr++]);
        }
        MPI_Waitall(nr, req, MPI_STATUSES_IGNORE);
        for (int k = 0; k < nc; k++) {       /* reduce received blocks into place */
            const uint8_t *rcv = rset(c[k].R, p, L, r, s + 1);
            int n = 0, off, len;
            for (int b = 0; b < p; b++)
                if (rcv[b]) {
                    block_range(c[k].count, p, b, &off, &len);
                    for (int i = 0; i < len; i++) c[k].data[off + i] += c[k].rbuf[n + i];
                    n += len;
                }
        }
    }
}

/* Allgather, steps L-1 .. 0 (most distant peer first), starting from block r on rank r. */
static void butterfly_ag(coll_t *c, int nc, int p, MPI_Comm comm)
{
    int L = ilog2(p), r;
    MPI_Comm_rank(comm, &r);
    MPI_Request req[8];
    for (int s = L - 1; s >= 0; s--) {
        int nr = 0;
        if (c[0].lo) {                       /* copy-free: receive straight into place */
            for (int k = 0; k < nc; k++) {
                int q = c[k].peer(r, s, p), soff, slen, roff, rlen;
                set_range(c[k].lo, c[k].count, p, L, r, s + 1, &soff, &slen);
                set_range(c[k].lo, c[k].count, p, L, q, s + 1, &roff, &rlen);
                MPI_Irecv(c[k].data + roff, rlen, MPI_DOUBLE, q, 200 + k, comm, &req[nr++]);
                MPI_Isend(c[k].data + soff, slen, MPI_DOUBLE, q, 200 + k, comm, &req[nr++]);
            }
            MPI_Waitall(nr, req, MPI_STATUSES_IGNORE);
            continue;
        }
        for (int k = 0; k < nc; k++) {
            int q = c[k].peer(r, s, p);
            const uint8_t *sset = rset(c[k].R, p, L, r, s + 1);
            const uint8_t *rcv  = rset(c[k].R, p, L, q, s + 1);
            int ns = pack(c[k].data, c[k].count, p, sset, c[k].sbuf);
            int nrv = set_elems(c[k].count, p, rcv);
            MPI_Irecv(c[k].rbuf, nrv, MPI_DOUBLE, q, 200 + k, comm, &req[nr++]);
            MPI_Isend(c[k].sbuf, ns, MPI_DOUBLE, q, 200 + k, comm, &req[nr++]);
        }
        MPI_Waitall(nr, req, MPI_STATUSES_IGNORE);
        for (int k = 0; k < nc; k++) {       /* copy gathered blocks into place */
            int q = c[k].peer(r, s, p);
            const uint8_t *rcv = rset(c[k].R, p, L, q, s + 1);
            int n = 0, off, len;
            for (int b = 0; b < p; b++)
                if (rcv[b]) {
                    block_range(c[k].count, p, b, &off, &len);
                    memcpy(c[k].data + off, c[k].rbuf + n, len * sizeof(double));
                    n += len;
                }
        }
    }
}

static void butterfly_bw(coll_t *c, int nc, int p, MPI_Comm comm)
{
    butterfly_rs(c, nc, p, comm);
    butterfly_ag(c, nc, p, comm);
}

static void butterfly_lat(coll_t *c, int nc, int p, MPI_Comm comm)
{
    int L = ilog2(p), r;
    MPI_Comm_rank(comm, &r);
    MPI_Request req[8];
    for (int s = 0; s < L; s++) {
        int nr = 0;
        for (int k = 0; k < nc; k++) {
            int q = c[k].peer(r, s, p);
            MPI_Irecv(c[k].rbuf, c[k].count, MPI_DOUBLE, q, 300 + k, comm, &req[nr++]);
            MPI_Isend(c[k].data, c[k].count, MPI_DOUBLE, q, 300 + k, comm, &req[nr++]);
        }
        MPI_Waitall(nr, req, MPI_STATUSES_IGNORE);
        for (int k = 0; k < nc; k++)
            for (int i = 0; i < c[k].count; i++) c[k].data[i] += c[k].rbuf[i];
    }
}

/* ------------------------------------------------------------- ring */

/* Ring reduce-scatter: afterwards rank r holds the fully reduced block (r+1) mod p. */
static void ring_rs(double *data, int count, int p, MPI_Comm comm, double *tmp)
{
    int r; MPI_Comm_rank(comm, &r);
    int right = (r + 1) % p, left = (r - 1 + p) % p, off, len, roff, rlen;
    for (int s = 0; s < p - 1; s++) {
        int sb = mod(r - s, p), rb = mod(r - s - 1, p);
        block_range(count, p, sb, &off, &len);
        block_range(count, p, rb, &roff, &rlen);
        MPI_Sendrecv(data + off, len, MPI_DOUBLE, right, 400, tmp, rlen, MPI_DOUBLE, left, 400, comm, MPI_STATUS_IGNORE);
        for (int i = 0; i < rlen; i++) data[roff + i] += tmp[i];
    }
}

/* Ring allgather, starting from block (r+1) mod p on rank r. */
static void ring_ag(double *data, int count, int p, MPI_Comm comm)
{
    int r; MPI_Comm_rank(comm, &r);
    int right = (r + 1) % p, left = (r - 1 + p) % p, off, len, roff, rlen;
    for (int s = 0; s < p - 1; s++) {
        int sb = mod(r + 1 - s, p), rb = mod(r - s, p);
        block_range(count, p, sb, &off, &len);
        block_range(count, p, rb, &roff, &rlen);
        MPI_Sendrecv(data + off, len, MPI_DOUBLE, right, 401, data + roff, rlen, MPI_DOUBLE, left, 401, comm, MPI_STATUS_IGNORE);
    }
}

static void ring_allreduce(double *data, int count, int p, MPI_Comm comm, double *tmp)
{
    ring_rs(data, count, p, comm, tmp);
    ring_ag(data, count, p, comm);
}

/* -------------------------------------------------- socket detection */

/*
 * Which CPU socket is this process running on?  On Linux we ask the kernel for the
 * current core (processes should be pinned) and read its package id from sysfs.
 * Elsewhere (e.g. macOS, single socket) we pretend there are SWING_SOCKETS sockets
 * (default 2) and that ranks are packed in order -- handy for testing.
 * SWING_SOCKETS_BY_RANK=1 forces the rank-based rule on Linux as well.
 */
static int my_socket(int rank, int p)
{
#ifdef __linux__
    if (!getenv("SWING_SOCKETS_BY_RANK")) {
        int cpu = sched_getcpu();
        char path[128];
        snprintf(path, sizeof path, "/sys/devices/system/cpu/cpu%d/topology/physical_package_id", cpu);
        FILE *f = cpu >= 0 ? fopen(path, "r") : NULL;
        int id = -1;
        if (f) { if (fscanf(f, "%d", &id) != 1) id = -1; fclose(f); }
        if (id >= 0) return id;
    }
#endif
    const char *e = getenv("SWING_SOCKETS");
    int S = e ? atoi(e) : 2;
    if (S < 1) S = 1;
    if (S > p) S = p;
    return (int)((long)rank * S / p);
}

/* ------------------------------------------------------ public interface */

struct allreduce_plan {
    algo_t algo;              /* what the user asked for */
    algo_t core;              /* what runs on the power-of-two core (fallbacks) */
    int p, p2, rank;          /* p2 = power-of-two core size */
    int count;
    uint8_t *R[2];
    int *lo[2];               /* copy-free layouts (rd_bwc, swing_bwc, swing_hier) */
    double *sbuf[2], *rbuf[2];
    /* swing_hier */
    int hier;                 /* 1 if the hierarchical algorithm is usable */
    MPI_Comm local, cross;    /* ranks on my socket / ranks with my local index */
    int k, lrank, S, crank;   /* ranks per socket, my local rank, sockets, my socket index */
    int local_ring;           /* k not a power of two: use ring inside the socket */
};

const char *algo_name(algo_t a)
{
    static const char *names[] = {"mpi", "ring", "rd_lat", "rd_bw", "swing_lat", "swing_bw", "swing_bw2", "swing_hier",
                                  "rd_bwc", "swing_bwc"};
    return names[a];
}

int algo_from_name(const char *s)
{
    for (int a = 0; a < ALGO_COUNT; a++) if (!strcmp(s, algo_name((algo_t)a))) return a;
    return -1;
}

allreduce_plan_t *allreduce_plan_create(algo_t algo, int count, MPI_Comm comm)
{
    allreduce_plan_t *pl = calloc(1, sizeof *pl);
    MPI_Comm_size(comm, &pl->p);
    MPI_Comm_rank(comm, &pl->rank);
    pl->algo = algo;
    pl->core = algo;
    pl->count = count;
    pl->local = pl->cross = MPI_COMM_NULL;
    pl->p2 = 1 << ilog2(pl->p);
    int L = ilog2(pl->p2);
    size_t bytes = (size_t)(count + pl->p2) * sizeof(double);
    for (int k = 0; k < 2; k++) { pl->sbuf[k] = malloc(bytes); pl->rbuf[k] = malloc(bytes); }
    if (algo == ALGO_RD_BW) pl->R[0] = build_rtable(peer_rd, pl->p2, L);
    if (algo == ALGO_SWING_BW || algo == ALGO_SWING_BW2) pl->R[0] = build_rtable(peer_swing, pl->p2, L);
    if (algo == ALGO_SWING_BW2) pl->R[1] = build_rtable(peer_swing_mirror, pl->p2, L);
    if (algo == ALGO_RD_BWC) {
        pl->R[0] = build_rtable(peer_rd, pl->p2, L);
        pl->lo[0] = build_ranges(pl->R[0], peer_rd, pl->p2, L);
    }
    if (algo == ALGO_SWING_BWC) {
        pl->R[0] = build_rtable(peer_swing, pl->p2, L);
        pl->lo[0] = build_ranges(pl->R[0], peer_swing, pl->p2, L);
    }
    if (algo == ALGO_SWING_HIER) {
        int sock = my_socket(pl->rank, pl->p), kmin, kmax;
        MPI_Comm_split(comm, sock, pl->rank, &pl->local);
        MPI_Comm_size(pl->local, &pl->k);
        MPI_Comm_rank(pl->local, &pl->lrank);
        MPI_Comm_split(comm, pl->lrank, pl->rank, &pl->cross);
        MPI_Comm_size(pl->cross, &pl->S);
        MPI_Comm_rank(pl->cross, &pl->crank);
        MPI_Allreduce(&pl->k, &kmin, 1, MPI_INT, MPI_MIN, comm);
        MPI_Allreduce(&pl->k, &kmax, 1, MPI_INT, MPI_MAX, comm);
        pl->hier = (kmin == kmax);
        if (pl->hier) {
            pl->local_ring = (1 << ilog2(pl->k)) != pl->k;
            if (!pl->local_ring) {
                pl->R[0] = build_rtable(peer_swing, pl->k, ilog2(pl->k));
                pl->lo[0] = build_ranges(pl->R[0], peer_swing, pl->k, ilog2(pl->k));
            }
        } else {                       /* uneven sockets: plain Swing instead */
            pl->core = ALGO_SWING_BW;
            pl->R[0] = build_rtable(peer_swing, pl->p2, L);
        }
        if (getenv("SWING_DEBUG") && pl->rank == 0)
            fprintf(stderr, "swing_hier: p=%d, ranks per socket %d..%d, sockets=%d -> %s\n", pl->p, kmin, kmax,
                    pl->S, !pl->hier ? "uneven sockets, using flat swing_bw" :
                    pl->local_ring ? "hierarchical (ring inside socket)" : "hierarchical (Swing inside socket)");
    }
    return pl;
}

void allreduce_plan_free(allreduce_plan_t *pl)
{
    for (int k = 0; k < 2; k++) { free(pl->R[k]); free(pl->lo[k]); free(pl->sbuf[k]); free(pl->rbuf[k]); }
    if (pl->local != MPI_COMM_NULL) MPI_Comm_free(&pl->local);
    if (pl->cross != MPI_COMM_NULL) MPI_Comm_free(&pl->cross);
    free(pl);
}

/* Run the power-of-two core algorithm on ranks 0..p2-1 of comm. */
static void run_core(allreduce_plan_t *pl, double *data, MPI_Comm comm)
{
    int p = pl->p2, n = pl->count;
    coll_t c[2] = {{0}};
    for (int k = 0; k < 2; k++) { c[k].sbuf = pl->sbuf[k]; c[k].rbuf = pl->rbuf[k]; }
    switch (pl->core) {
    case ALGO_RD_LAT:
        c[0].peer = peer_rd; c[0].data = data; c[0].count = n;
        butterfly_lat(c, 1, p, comm); break;
    case ALGO_SWING_LAT:
        c[0].peer = peer_swing; c[0].data = data; c[0].count = n;
        butterfly_lat(c, 1, p, comm); break;
    case ALGO_RD_BW:
        c[0].peer = peer_rd; c[0].R = pl->R[0]; c[0].data = data; c[0].count = n;
        butterfly_bw(c, 1, p, comm); break;
    case ALGO_SWING_BW:
        c[0].peer = peer_swing; c[0].R = pl->R[0]; c[0].data = data; c[0].count = n;
        butterfly_bw(c, 1, p, comm); break;
    case ALGO_RD_BWC:
        c[0].peer = peer_rd; c[0].R = pl->R[0]; c[0].lo = pl->lo[0]; c[0].data = data; c[0].count = n;
        butterfly_bw(c, 1, p, comm); break;
    case ALGO_SWING_BWC:
        c[0].peer = peer_swing; c[0].R = pl->R[0]; c[0].lo = pl->lo[0]; c[0].data = data; c[0].count = n;
        butterfly_bw(c, 1, p, comm); break;
    case ALGO_SWING_BW2: {
        int h = n / 2;
        c[0].peer = peer_swing;        c[0].R = pl->R[0]; c[0].data = data;     c[0].count = h;
        c[1].peer = peer_swing_mirror; c[1].R = pl->R[1]; c[1].data = data + h; c[1].count = n - h;
        butterfly_bw(c, 2, p, comm); break;
    }
    default: break;
    }
}

/* Hierarchical Swing (our extension): reduce-scatter in the socket, one exchange
 * across sockets on 1/k of the data, allgather in the socket. */
static void hier_allreduce(allreduce_plan_t *pl, double *data)
{
    int n = pl->count, k = pl->k, off, len;
    coll_t c = {0};
    c.peer = peer_swing; c.R = pl->R[0]; c.lo = pl->lo[0]; c.data = data; c.count = n;
    c.sbuf = pl->sbuf[0]; c.rbuf = pl->rbuf[0];

    if (pl->local_ring) ring_rs(data, n, k, pl->local, pl->rbuf[0]);
    else                butterfly_rs(&c, 1, k, pl->local);

    if (pl->local_ring)                  /* ring: I own block (lrank+1) mod k */
        block_range(n, k, (pl->lrank + 1) % k, &off, &len);
    else                                 /* Swing: I own R(lrank, L), one slot */
        set_range(pl->lo[0], n, k, ilog2(k), pl->lrank, ilog2(k), &off, &len);
    if (pl->S == 2) {                    /* one sendrecv with my twin on the other socket */
        int twin = 1 - pl->crank;
        MPI_Sendrecv(data + off, len, MPI_DOUBLE, twin, 600, pl->rbuf[1], len, MPI_DOUBLE, twin, 600,
                     pl->cross, MPI_STATUS_IGNORE);
        for (int i = 0; i < len; i++) data[off + i] += pl->rbuf[1][i];
    } else if (pl->S > 2) {
        MPI_Allreduce(MPI_IN_PLACE, data + off, len, MPI_DOUBLE, MPI_SUM, pl->cross);
    }

    if (pl->local_ring) ring_ag(data, n, k, pl->local);
    else                butterfly_ag(&c, 1, k, pl->local);
}

void allreduce_run(allreduce_plan_t *pl, double *data, MPI_Comm comm)
{
    if (pl->algo == ALGO_SWING_HIER && pl->hier) { hier_allreduce(pl, data); return; }
    if (pl->algo == ALGO_MPI) { MPI_Allreduce(MPI_IN_PLACE, data, pl->count, MPI_DOUBLE, MPI_SUM, comm); return; }
    if (pl->algo == ALGO_RING) { ring_allreduce(data, pl->count, pl->p, comm, pl->rbuf[0]); return; }
    if (pl->p2 == 1) return;

    int r = pl->rank, p = pl->p, p2 = pl->p2, extra = p - p2;
    if (r >= p2) {                       /* extra rank: fold in, wait for result */
        MPI_Send(data, pl->count, MPI_DOUBLE, r - p2, 500, comm);
        MPI_Recv(data, pl->count, MPI_DOUBLE, r - p2, 501, comm, MPI_STATUS_IGNORE);
        return;
    }
    if (r < extra) {
        MPI_Recv(pl->rbuf[0], pl->count, MPI_DOUBLE, r + p2, 500, comm, MPI_STATUS_IGNORE);
        for (int i = 0; i < pl->count; i++) data[i] += pl->rbuf[0][i];
    }
    run_core(pl, data, comm);           /* ranks >= p2 never take part */
    if (r < extra) MPI_Send(data, pl->count, MPI_DOUBLE, r + p2, 501, comm);
}
