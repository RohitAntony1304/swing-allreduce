/* allreduce_algos.h -- Swing allreduce and baselines on MPI point-to-point. */
#ifndef ALLREDUCE_ALGOS_H
#define ALLREDUCE_ALGOS_H

#include <mpi.h>

typedef enum {
    ALGO_MPI = 0,     /* the MPI library's own MPI_Allreduce (reference) */
    ALGO_RING,
    ALGO_RD_LAT,
    ALGO_RD_BW,       /* Rabenseifner */
    ALGO_SWING_LAT,
    ALGO_SWING_BW,
    ALGO_SWING_BW2,   /* plain + mirrored Swing, two halves in parallel */
    ALGO_SWING_HIER,  /* extension 2: socket-aware hierarchical Swing */
    ALGO_RD_BWC,      /* extension 1: copy-free Rabenseifner */
    ALGO_SWING_BWC,   /* extension 1: copy-free Swing */
    ALGO_COUNT
} algo_t;

typedef struct allreduce_plan allreduce_plan_t;

/* Precomputes block tables and scratch buffers for `count` doubles. */
allreduce_plan_t *allreduce_plan_create(algo_t algo, int count, MPI_Comm comm);
void allreduce_plan_free(allreduce_plan_t *plan);

/* In-place SUM allreduce of `count` doubles (count fixed at plan creation). */
void allreduce_run(allreduce_plan_t *plan, double *data, MPI_Comm comm);

const char *algo_name(algo_t a);
int algo_from_name(const char *s);

/* Peer functions, exposed for testing. */
long swing_rho(int s);
int peer_swing(int r, int s, int p);
int peer_swing_mirror(int r, int s, int p);
int peer_rd(int r, int s, int p);

#endif
