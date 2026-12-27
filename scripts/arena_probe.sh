#!/bin/bash
# usage: arena_probe.sh <aura-bin> <label>
B=$1; L=$2
cd /workspace/aura-gc-bench
run() { sudo -n chroot /workspace/aura-ci-root /bin/bash -lc "cd /workspace/aura-gc-bench && AURA_SANDBOX=off $2 $B --quiet --preset dev $1" 2>&1 | grep -E '^(arenas-entered|arena-allocs|arena-reclaimed|arena-promoted|arena-reclaim-ratio-bps)=|^SUMMARY' | tr '\n' ' '; echo; }
echo "[$L] 07 rounds=1 junk=0"; run results/raw/arena_counters.aura "AURA_GC_ARENA_ROUNDS=1 AURA_GC_BATCH=0"
echo "[$L] 07 rounds=1 junk=1"; run results/raw/arena_counters.aura "AURA_GC_ARENA_ROUNDS=1 AURA_GC_BATCH=1"
echo "[$L] 07 rounds=1 junk=800"; run results/raw/arena_counters.aura "AURA_GC_ARENA_ROUNDS=1 AURA_GC_BATCH=800"
echo "[$L] 07 rounds=200 junk=800"; run results/raw/arena_counters.aura "AURA_GC_ARENA_ROUNDS=200"
echo "[$L] 07 rounds=10 escape_every=5"; run results/raw/arena_counters.aura "AURA_GC_ARENA_ROUNDS=10 AURA_GC_ESCAPE_EVERY=5"
echo "[$L] 05_s2_serve"; run results/raw/arena_counters05.aura ""
