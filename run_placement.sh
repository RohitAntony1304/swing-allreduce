#!/bin/bash
# run_placement.sh -- rank-placement experiment for Intel MPI (tests model/socket_traffic.py).
# Waits for run_cluster.sh to finish, then benchmarks the same rank count twice:
#   compact : ranks 0..k-1 fill socket 0 first (contiguous placement)
#   scatter : neighbouring ranks on different sockets (round-robin placement)
# and saves Intel MPI's pinning report (I_MPI_DEBUG=4) to show where each rank really ran.
cd "$(dirname "$0")" || exit 1
OUT=results/cluster
while pgrep -f "run_cluster.sh IMT2024071" >/dev/null; do sleep 30; done
S=$(lscpu | awk -F: '/^Socket\(s\)/{gsub(/ /,"",$2);print $2}')
C=$(lscpu | awk -F: '/^Core\(s\) per socket/{gsub(/ /,"",$2);print $2}')
[ "${S:-1}" -ge 2 ] || { echo "single socket: nothing to do"; exit 0; }
NP=1; while [ $((NP * 2)) -le $((S * C)) ]; do NP=$((NP * 2)); done
for O in compact scatter; do
  echo "[$(date +%T)] np=$NP order=$O"
  I_MPI_PIN=1 I_MPI_PIN_DOMAIN=core I_MPI_PIN_ORDER=$O I_MPI_DEBUG=4 \
    mpirun -np $NP ./bench test > $OUT/pinning_np${NP}_$O.txt 2>&1
  I_MPI_PIN=1 I_MPI_PIN_DOMAIN=core I_MPI_PIN_ORDER=$O \
    mpirun -np $NP ./bench bench -t 0.2 -m 4096 -M 67108864 -a mpi,ring,rd_bw,swing_bw,swing_bw2 \
    > $OUT/placement_np${NP}_$O.csv 2>>$OUT/placement.err
done
echo "[$(date +%T)] placement done"
