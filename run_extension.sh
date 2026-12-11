#!/bin/bash
# run_extension.sh -- benchmark our two extensions on the 2-socket course cluster node
# (Intel MPI).  About 5 minutes.
#   extension 1: copy-free ("remapped") Swing and Rabenseifner  (swing_bwc, rd_bwc)
#   extension 2: hierarchical, socket-aware Swing                (swing_hier)
#
#   bash run_extension.sh IMTxxxxxxx
#
# Runs the same rank count with an equal number of ranks on each socket:
#    8 ranks: cores 0-3  + 10-13   (4 per socket, Swing inside each socket)
#   16 ranks: cores 0-7  + 10-17   (8 per socket, Swing inside each socket)
#   20 ranks: cores 0-9  + 10-19   (10 per socket, ring inside each socket)
# and compares them with the original Swing / Rabenseifner, ring and Intel's MPI_Allreduce.
set -u
ID=${1:?"usage: bash run_extension.sh IMTxxxxxxx (your roll number)"}
HERE=$(cd "$(dirname "$0")" && pwd)
case "$HERE" in
  "$HOME/$ID"/*) ;;
  *) echo "Please put this folder inside ~/$ID/ first (it is at $HERE)."; exit 1 ;;
esac
cd "$HERE"
OUT=results/cluster
mkdir -p "$OUT"
log() { echo "[$(date +%H:%M:%S)] $*" | tee -a "$OUT/extension.log"; }
mpirun --version 2>&1 | grep -qi intel || log "WARNING: not Intel MPI; the I_MPI_* pinning below will be ignored"

make clean >/dev/null; make >>"$OUT/extension.log" 2>&1
[ -x ./bench ] || { log "ERROR: build failed"; exit 1; }

ALGS=mpi,ring,rd_bw,swing_bw,rd_bwc,swing_bwc,swing_hier
for cfg in "8 0-3,10-13 4x4" "16 0-7,10-17 8x8" "20 0-19 10x10"; do
  set -- $cfg; NP=$1; CPUS=$2; NAME=$3
  export I_MPI_PIN=1 I_MPI_PIN_PROCESSOR_LIST=$CPUS
  log "np=$NP on cpus $CPUS: correctness test + pinning report"
  SWING_DEBUG=1 I_MPI_DEBUG=4 mpirun -np "$NP" ./bench test > "$OUT/ext_test_np${NP}_${NAME}.txt" 2>&1
  grep -h -E "ALL PASSED|FAILED|swing_hier:" "$OUT/ext_test_np${NP}_${NAME}.txt" | sort -u | tee -a "$OUT/extension.log"
  log "np=$NP benchmark"
  mpirun -np "$NP" ./bench bench -t 0.2 -m 4096 -M 67108864 -a $ALGS > "$OUT/ext_np${NP}_${NAME}.csv" 2>>"$OUT/extension.log"
done
log "extension done"
