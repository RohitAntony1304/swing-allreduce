/*
 * bench.c -- correctness test and timing benchmark for the allreduce algorithms.
 *
 *   mpirun -np P ./bench test                 # check every algorithm against MPI_Allreduce
 *   mpirun -np P ./bench bench [opts]         # time every algorithm, CSV on stdout
 *       -a ALGO[,ALGO...]   algorithms (default: all)
 *       -m MIN_BYTES        smallest vector (default 32)
 *       -M MAX_BYTES        largest vector  (default 64 MiB)
 *       -t SECONDS          target time per (algo, size) point (default 0.3)
 *
 * Timing method: every iteration starts after an MPI_Barrier; the iteration time is
 * the maximum over ranks (the allreduce is done only when the slowest rank is done).
 * We report the median and the minimum over iterations, and the "goodput" =
 * vector bytes / median time, the metric used in the paper's plots.
 */
#include "allreduce_algos.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int cmp_d(const void *a, const void *b)
{
    double x = *(const double *)a, y = *(const double *)b;
    return (x > y) - (x < y);
}

/* Integer-valued doubles so the sum is exact whatever the reduction order. */
static void fill(double *v, int n, int rank, int seed)
{
    for (int i = 0; i < n; i++) v[i] = (double)((i * 7 + rank * 13 + seed) % 101) - 50.0;
}

static int run_tests(MPI_Comm comm)
{
    int rank, p, fails = 0;
    MPI_Comm_rank(comm, &rank);
    MPI_Comm_size(comm, &p);
    /* sizes chosen to hit: fewer elements than ranks, not divisible by p, large */
    int counts[] = {1, 3, p - 1 > 0 ? p - 1 : 1, p, p + 1, 7 * p + 3, 1000, 4097, 100003};
    int nc = sizeof counts / sizeof counts[0];
    for (int a = 1; a < ALGO_COUNT; a++)
        for (int c = 0; c < nc; c++) {
            int n = counts[c];
            double *v = malloc(n * sizeof(double)), *ref = malloc(n * sizeof(double));
            fill(v, n, rank, c); fill(ref, n, rank, c);
            MPI_Allreduce(MPI_IN_PLACE, ref, n, MPI_DOUBLE, MPI_SUM, comm);
            allreduce_plan_t *pl = allreduce_plan_create((algo_t)a, n, comm);
            allreduce_run(pl, v, comm);
            allreduce_run(pl, v, comm);           /* run twice: plan must be reusable */
            for (int i = 0; i < n; i++) ref[i] *= (double)p;   /* 2nd run sums p copies */
            int bad = 0;
            for (int i = 0; i < n; i++) if (v[i] != ref[i]) { bad = 1; break; }
            int anybad;
            MPI_Allreduce(&bad, &anybad, 1, MPI_INT, MPI_MAX, comm);
            if (anybad) fails++;
            if (rank == 0) printf("%-10s p=%-4d n=%-7d %s\n", algo_name((algo_t)a), p, n, anybad ? "FAIL" : "ok");
            allreduce_plan_free(pl);
            free(v); free(ref);
        }
    if (rank == 0) printf("%s: %d failure(s)\n", fails ? "FAILED" : "ALL PASSED", fails);
    return fails ? 1 : 0;
}

static void run_bench(MPI_Comm comm, int *algos, int na, long minb, long maxb, double target)
{
    int rank, p;
    MPI_Comm_rank(comm, &rank);
    MPI_Comm_size(comm, &p);
    if (rank == 0) printf("algo,p,bytes,iters,median_us,min_us,goodput_gbps\n");
    for (long bytes = minb; bytes <= maxb; bytes *= 2) {
        int n = (int)(bytes / sizeof(double));
        if (n < 1) n = 1;
        double *v = malloc(n * sizeof(double));
        for (int ai = 0; ai < na; ai++) {
            allreduce_plan_t *pl = allreduce_plan_create((algo_t)algos[ai], n, comm);
            fill(v, n, rank, 0);
            /* warm-up and calibrate the number of iterations */
            double t0 = MPI_Wtime();
            for (int w = 0; w < 3; w++) allreduce_run(pl, v, comm);
            double one = (MPI_Wtime() - t0) / 3, onemax;
            MPI_Allreduce(&one, &onemax, 1, MPI_DOUBLE, MPI_MAX, comm);
            int iters = (int)(target / (onemax > 1e-9 ? onemax : 1e-9));
            if (iters < 5) iters = 5;
            if (iters > 2000) iters = 2000;
            double *ts = malloc(iters * sizeof(double));
            for (int it = 0; it < iters; it++) {
                fill(v, n, rank, it);   /* reset values (outside the timed region) */
                MPI_Barrier(comm);
                double s = MPI_Wtime();
                allreduce_run(pl, v, comm);
                double t = MPI_Wtime() - s, tmax;
                MPI_Reduce(&t, &tmax, 1, MPI_DOUBLE, MPI_MAX, 0, comm);
                ts[it] = tmax;
            }
            if (rank == 0) {
                qsort(ts, iters, sizeof(double), cmp_d);
                double med = ts[iters / 2];
                printf("%s,%d,%ld,%d,%.3f,%.3f,%.4f\n", algo_name((algo_t)algos[ai]), p, (long)n * 8, iters,
                       med * 1e6, ts[0] * 1e6, (double)n * 8 * 8 / med / 1e9);
                fflush(stdout);
            }
            free(ts);
            allreduce_plan_free(pl);
        }
        free(v);
    }
}

int main(int argc, char **argv)
{
    MPI_Init(&argc, &argv);
    int ret = 0;
    if (argc < 2 || !strcmp(argv[1], "test")) {
        ret = run_tests(MPI_COMM_WORLD);
    } else {
        int algos[ALGO_COUNT], na = 0;
        long minb = 32, maxb = 64L << 20;
        double target = 0.3;
        char *alist = NULL;
        for (int i = 2; i < argc; i++) {
            if (!strcmp(argv[i], "-a") && i + 1 < argc) alist = argv[++i];
            else if (!strcmp(argv[i], "-m") && i + 1 < argc) minb = atol(argv[++i]);
            else if (!strcmp(argv[i], "-M") && i + 1 < argc) maxb = atol(argv[++i]);
            else if (!strcmp(argv[i], "-t") && i + 1 < argc) target = atof(argv[++i]);
        }
        if (alist) {
            for (char *tok = strtok(alist, ","); tok; tok = strtok(NULL, ",")) {
                int a = algo_from_name(tok);
                if (a < 0) { fprintf(stderr, "unknown algo %s\n", tok); MPI_Abort(MPI_COMM_WORLD, 1); }
                algos[na++] = a;
            }
        } else {
            for (int a = 0; a < ALGO_COUNT; a++) algos[na++] = a;
        }
        run_bench(MPI_COMM_WORLD, algos, na, minb, maxb, target);
    }
    MPI_Finalize();
    return ret;
}
