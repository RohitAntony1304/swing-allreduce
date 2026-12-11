#!/bin/bash
# run_cluster.sh -- build, test and benchmark the Swing allreduce on the course cluster.
#
#   Usage (on the cluster, from inside the copied swing-project folder):
#       bash run_cluster.sh IMTxxxxxxx
#
# The shared account is used by everyone: this script refuses to run unless the
# project sits inside ~/<YOUR ID>/, and it only writes inside that folder.
# Results go to results/cluster/ ; copy that folder back to your laptop for plotting.
set -u

ID=${1:?"usage: bash run_cluster.sh IMTxxxxxxx (your roll number)"}
HERE=$(cd "$(dirname "$0")" && pwd)
case "$HERE" in
  "$HOME/$ID"/*) ;;
  *) echo "Please put this folder inside ~/$ID/ first (it is at $HERE)."; exit 1 ;;
esac
cd "$HERE"
OUT=results/cluster
mkdir -p "$OUT"
log() { echo "[$(date +%H:%M:%S)] $*" | tee -a "$OUT/run.log"; }

# --- 1. find an MPI compiler ---------------------------------------------------
if ! command -v mpicc >/dev/null 2>&1; then
  for m in openmpi mpi/openmpi-x86_64 mpich mpi/mpich-x86_64 intel-mpi; do
    module load "$m" >/dev/null 2>&1 && command -v mpicc >/dev/null 2>&1 && { log "module load $m"; break; }
  done
fi
command -v mpicc >/dev/null 2>&1 || { log "ERROR: no mpicc found (try 'module avail')"; exit 1; }

# --- 2. record the machine ------------------------------------------------------
{
  echo "== hostname";  hostname
  echo "== lscpu";     lscpu 2>/dev/null
  echo "== numactl";   numactl -H 2>/dev/null || echo "numactl not available"
  echo "== mpirun";    mpirun --version 2>&1 | head -3
  echo "== mpicc";     mpicc --version 2>&1 | head -1
  echo "== load";      uptime
} > "$OUT/machine.txt"
SOCKETS=$(lscpu | awk -F: '/^Socket\(s\)/{gsub(/ /,"",$2);print $2}')
CPS=$(lscpu | awk -F: '/^Core\(s\) per socket/{gsub(/ /,"",$2);print $2}')
CORES=$(( ${SOCKETS:-1} * ${CPS:-$(nproc)} ))
log "machine: ${SOCKETS:-?} socket(s) x ${CPS:-?} cores = $CORES physical cores; load: $(cut -d' ' -f1-3 /proc/loadavg)"

# Each MPI pins processes differently, so detect which one we have.
#   PIN / PIN_RR : environment variables (Intel MPI)     BIND / BIND_RR : mpirun flags
#   contiguous   : ranks 0..k-1 fill socket 0 first      round-robin : rank r on socket r % S
PIN=""; PIN_RR=""
if mpirun --version 2>&1 | grep -qi "intel"; then
  BIND=""; BIND_RR=""
  PIN="I_MPI_PIN=1 I_MPI_PIN_DOMAIN=core I_MPI_PIN_ORDER=compact"
  PIN_RR="I_MPI_PIN=1 I_MPI_PIN_DOMAIN=core I_MPI_PIN_ORDER=scatter"
elif mpirun --version 2>&1 | grep -qi "open mpi\|openrte\|prrte"; then
  BIND="--bind-to core --map-by core"
  BIND_RR="--bind-to core --map-by socket"
else
  BIND="-bind-to core"; BIND_RR="-bind-to core -map-by socket"
fi
log "pinning: contiguous='$PIN $BIND'  round-robin='$PIN_RR $BIND_RR'"

# --- 3. build and test ---------------------------------------------------------
make clean >/dev/null; make 2>&1 | tee -a "$OUT/run.log"
[ -x ./bench ] || { log "ERROR: build failed"; exit 1; }
for np in 4 7 8 $CORES; do
  [ "$np" -le "$CORES" ] || continue
  log "correctness test np=$np"
  env $PIN mpirun -np "$np" $BIND ./bench test > "$OUT/test_np$np.txt" 2>&1
  tail -1 "$OUT/test_np$np.txt" | tee -a "$OUT/run.log"
done

# --- 4. scaling benchmark: powers of two up to the core count, plus all cores ---
NPS=""
for np in 2 4 8 16 32 64 128; do [ "$np" -le "$CORES" ] && NPS="$NPS $np"; done
case " $NPS " in *" $CORES "*) ;; *) NPS="$NPS $CORES" ;; esac
for np in $NPS; do
  log "benchmark np=$np (map-by core)"
  env $PIN mpirun -np "$np" $BIND ./bench bench -t 0.2 -M 67108864 > "$OUT/bench_np${np}_core.csv" 2>>"$OUT/run.log"
done

# --- 5. placement experiment (tests model/socket_traffic.py) ---------------------
if [ "${SOCKETS:-1}" -ge 2 ]; then
  NP=1; while [ $((NP * 2)) -le "$CORES" ]; do NP=$((NP * 2)); done
  log "placement experiment np=$NP: map-by socket (round-robin)"
  # record where each rank was actually pinned, for both placements (Intel MPI prints it)
  env $PIN I_MPI_DEBUG=4 mpirun -np "$NP" $BIND $( [ -z "$PIN" ] && echo --report-bindings ) ./bench test > "$OUT/pinning_np${NP}_core.txt" 2>&1
  env $PIN_RR I_MPI_DEBUG=4 mpirun -np "$NP" $BIND_RR $( [ -z "$PIN" ] && echo --report-bindings ) ./bench test > "$OUT/pinning_np${NP}_socket.txt" 2>&1
  env $PIN_RR mpirun -np "$NP" $BIND_RR ./bench bench -t 0.2 -m 4096 -M 67108864 \
      -a mpi,ring,rd_bw,swing_bw,swing_bw2 > "$OUT/bench_np${NP}_socket.csv" 2>>"$OUT/run.log"
else
  log "single socket: skipping the placement experiment"
fi

log "done. Copy $HERE/$OUT back to your laptop."
