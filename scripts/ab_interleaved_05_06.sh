#!/bin/bash
B=/workspace/ad253-gc/aura-base/build/aura
A=/workspace/ad252-gc/aura/build/aura
cd /workspace/aura-gc-bench
for i in 1 2 3 4 5 6; do
 for wl in 05_s2_serve 06_fiber_concurrent; do
  for side in B A; do
   bin=$B; [ $side = A ] && bin=$A
   out=$(sudo -n chroot /workspace/aura-ci-root /bin/bash -lc "cd /workspace/aura-gc-bench && AURA_SANDBOX=off AURA_GC_INCREMENTAL=1 $bin --quiet --preset dev bench/$wl.aura" 2>&1 | grep '^SUMMARY')
   echo "r$i $wl $side $(echo "$out" | tr ' ' '\n' | grep -E '^(wall_ms|gc_stw_total_us|gc_cycles_full|gc_cycles_minor|req_max_ms)=' | tr '\n' ' ') load=$(cut -d' ' -f1 /proc/loadavg)"
  done
 done
done
