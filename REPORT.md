# Aura 极致性能 GC 对照报告（Epic #6288）

对照对象：

| 侧 | commit | 构建 |
|---|---|---|
| before | `cdfa18227932b3b794c161052c025e77d77b413a`（#6288 之前） | 纯 GCC 16.2.0，`CMAKE_BUILD_TYPE=Release`（`-O3 -DNDEBUG`），`/workspace/ad253-gc/aura-base/build/aura` |
| after | `7f1b5b8bdf84583210df045b88158005565a4acf`（#6288 极致性能 GC 合成） | 纯 GCC 16.2.0，`CMAKE_BUILD_TYPE=Release`（`-O3 -DNDEBUG`），`/workspace/ad252-gc/aura/build/aura` |

说明：两个二进制的 `aura --version` 都可能显示旧的嵌入 SHA（构建信息头在配置阶段生成，之后增量编译不会刷新）。after 二进制内含 `AURA_GC_DUTY_CYCLE` 字符串，before 不含，且两者源码树分别 checkout 在上述 commit，以此确认身份。

测量环境：本机 x86_64，8 核，16 GB，aura-ci chroot（glibc 与二进制匹配）。所有运行设置 `AURA_GC_INCREMENTAL=1`、`AURA_SANDBOX=off`、`--preset dev`。每个配置 3 轮，表中为中位数。时间均为 2026-12-27（CST）。

- before 矩阵：13:52–14:12 CST，`results/before_matrix.json`
- after 矩阵：14:14–14:30 CST，`results/after_matrix.json`（同一时段重跑，含修正后的 RSS）
- 第一次 after 矩阵（12:49–13:06 CST）保留在 `results/after_matrix_run1.json`。那次 RSS 采样错误地读到了外层 bash（约 2 MB），且 01 的三轮 wall 波动很大（887 / 1729 / 4317 ms），因此不作为结论依据。重跑后 01 三轮为 848 / 855 / 859 ms。

RSS 为进程峰值 VmHWM（KB），由 runner 在 aura 运行期间轮询 `/proc` 得到。

## 1. 默认配置：before vs after

| 负载 | wall ms before → after | STW 总 µs before → after | STW p95 µs | STW p99 µs | STW max µs | full 次数 | minor 次数 | RSS KB |
|---|---|---|---|---|---|---|---|---|
| 01_short_lived | 4342 → **855**（−80.3%） | 225944 → 100795（−55.4%） | 1152 → 3488 | 1471 → 3648 | 4191 → 3759 | 25 → 27 | 195 → 14 | 86472 → 89968 |
| 02_old_sticky | 3389 → 3383（−0.2%） | 341460 → 393598（+15.3%） | 5376 → 5261 | 6272 → 6310 | 7927 → 7991 | 7 → 26 | 53 → 34 | 121684 → 121612 |
| 03_mixed_promote | 486 → 479（−1.4%） | 120813 → 118183（−2.2%） | 2816 → 2687 | 3520 → 2912 | 12828 → 11994 | 21 → 20 | 8 → 10 | 99404 → 99492 |
| 04_binarytrees | 40421 → 40738（+0.8%） | 838129 → 1284222（+53.2%） | 2463 → 2783 | 5568 → 4337 | 9410 → 9280 | 44 → 206 | 344 → 219 | 122340 → 99064 |
| 05_s2_serve | 84 → 129 | 3178 → 3284 | 1040 → 1040 | 1040 → 1040 | 1571 → 1608 | 1 → 1 | 1 → 1 | 75244 → 74864 |
| 06_fiber_concurrent | 460 → 606 | 87879 → 90572 | 8182 → 7552 | 8191 → 7744 | 9656 → 9016 | 1 → 3 | 7 → 7 | 114508 → 110680 |
| 07_request_arena | 889 → 837（−5.8%） | 1000 → 910（−9.0%） | 1000 → 904 | 1000 → 904 | 1000 → 910 | 1 → 1 | 0 → 0 | 80208 → 79920 |
| 08_long_pause_dist | 3178 → 3307（+4.1%） | 178158 → 272843（+53.1%） | 2464 → 3263 | 4032 → 3872 | 20769 → 19624 | 7 → 29 | 51 → 29 | 107816 → 106892 |
| 09_duty_thrash | 665 → 655（−1.5%） | 82254 → 90434（+9.9%） | 5375 → 4992 | 5631 → 6080 | 7511 → 6123 | 4 → 10 | 24 → 19 | 93392 → 92748 |
| 10_sticky_eval（old_fraction 97%） | 6967 → 7192（+3.2%） | 516517 → 770910（+49.3%） | 3552 → 2687 | 4403 → 3296 | 14160 → 12946 | 24 → 111 | 186 → 112 | 98564 → 94708 |

05 和 06 的 wall 在矩阵里看起来 after 更慢，但这两个负载本身抖动大。随后做了 6 轮 before/after 交替运行（`results/ab_interleaved_05_06.log`）：

- 05 wall：before 107 / 132 / 110 / 80 / 106 / 79，after 115 / 113 / 78 / 77 / 96 / 79。
- 06 wall：before 622 / 577 / 535 / 494 / 538 / 512，after 638 / 560 / 506 / 559 / 474 / 490。

交替复测中两侧分布重叠，因此**不把 05、06 的矩阵差异判定为回归**。

## 2. 开关消融（after 内部，以及 before 的 sticky / SLO pacer）

### duty-cycle：`AURA_GC_DUTY_CYCLE=0` 与默认（=1）

| 负载 | wall ms 默认 / duty_off | STW 总 µs 默认 / duty_off | full 默认 / duty_off | minor 默认 / duty_off | STW p95 默认 / duty_off |
|---|---|---|---|---|---|
| 01_short_lived | 855 / 4225 | 100795 / 217644 | 27 / 25 | 14 / 195 | 3488 / 1121 |
| 02_old_sticky | 3383 / 3249 | 393598 / 259532 | 26 / 7 | 34 / 53 | 5261 / 4672 |
| 03_mixed_promote | 479 / 483 | 118183 / 118986 | 20 / 21 | 10 / 8 | 2687 / 2854 |
| 04_binarytrees | 40738 / 40534 | 1284222 / 827048 | 206 / 44 | 219 / 346 | 2783 / 2495 |
| 05_s2_serve | 129 / 107 | 3284 / 3146 | 1 / 1 | 1 / 1 | 1040 / 1016 |
| 06_fiber_concurrent | 606 / 784 | 90572 / 121322 | 3 / 2 | 7 / 12 | 7552 / 8960 |
| 07_request_arena | 837 / 835 | 910 / 934 | 1 / 1 | 0 / 0 | 904 / 928 |
| 08_long_pause_dist | 3307 / 3219 | 272843 / 168867 | 29 / 7 | 29 / 51 | 3263 / 2528 |
| 09_duty_thrash | 655 / 662 | 90434 / 82786 | 10 / 4 | 19 / 24 | 4992 / 5440 |
| 10_sticky_eval | 7192 / 6992 | 770910 / 504272 | 111 / 24 | 112 / 186 | 2687 / 3360 |

`duty_on` 与默认一致（例如 01 wall 867，10 full 111），确认默认就是开启。

after `duty_off` 的 full/minor 次数与 before 默认几乎完全相同（02：7/53，04：44/346，08：7/51，09：4/24，10：24/186）。因此老年代负载上 full 次数暴涨可以归因于 duty-cycle，而不是 MarkBlock、Work Packet 等其他 #6288 改动。

02 的 churn 阶段（老化之后的年轻垃圾阶段）full 次数：before 4，after 默认 18，after duty_off 4。09 的 waves 阶段 delta_full：before 1，after 默认 4，after duty_off 1。

### sticky 与 SLO pacer

| 负载 | sticky_off STW 总 µs before / after | sticky_off full before / after | slo_pace_off STW 总 µs before / after | slo_pace_off full before / after |
|---|---|---|---|---|
| 01_short_lived | 336093 / 326857 | 199 / 199 | 245506 / 305922 | 28 / 129 |
| 02_old_sticky | 544353 / 513663 | 61 / 61 | 328452 / 417723 | 8 / 29 |
| 04_binarytrees | 1942161 / 1919743 | 439 / 439 | 773081 / 1285588 | 43 / 208 |
| 08_long_pause_dist | 399287 / 407496 | 58 / 59 | 168268 / 257454 | 7 / 29 |
| 10_sticky_eval | 1099472 / 1093931 | 226 / 226 | 500461 / 751831 | 24 / 111 |

- 关闭 sticky 后两侧都退化为全部 full，before/after 基本一致，说明 sticky minor 本身的收益在 #6288 前后保持。
- `AURA_GC_SLO_PACE=0` 不会关闭 duty-cycle：after 在 slo_pace_off 下 full 次数仍然很高（01：129，04：208，10：111），并且 01 的 full 比默认（27）更多。SLO pacer 与 duty-cycle 是独立开关。

### request arena 逃逸

07 在 `AURA_GC_ESCAPE_EVERY=5` 下逃逸 40 个对象，`arena_promote_ratio_bps` 为 4，before wall 909 ms，after 866 ms。没有观察到隔离失效或异常晋升。

MarkBlock（#6290）没有独立开关，只能看 before 与 after duty_off 的差异。after duty_off 相对 before：04 STW −1.3%，08 −5.2%，10 −2.4%，02 中位数 −24%（三轮 254426 / 259532 / 323962，第三轮接近 before）。其余负载差异在 ±6% 内。这些差异不足以单独量化 MarkBlock 的收益。

## 3. 发现的问题

### 3.1 `arena-reclaim-ratio-bps` 超过 10000（[aura#6296](https://github.com/cybrid-systems/aura/issues/6296)）

before 和 after 都存在。原始计数见 `results/raw/arena_counters.log`。

| 场景 | arena-allocs | arena-reclaimed | arena-promoted | arena-reclaim-ratio-bps |
|---|---:|---:|---:|---:|
| 07，1 轮，junk=0 | 1 | 64 | 0 | 640000 |
| 07，1 轮，junk=1 | 1 → allocs 4 | 67 | 0 | 167500 |
| 07，1 轮，junk=800 | 2401 | 2464 | 0 | 10262 |
| 07，200 轮，junk=800（after） | 1287969 | 1300041 | 528 | 10093 |
| 05_s2_serve，160 个 arena | 92640 | 102400 | 0 | 11053 |

根因：request arena 内第一次分配 cell 时预留 64 个 cell TLAB 槽位，并把全部 64 个 id 挂到 `frame->cells_head`（`src/compiler/evaluator.ixx` 约 9310–9346 行），但只有发布出去的 cell 才 `note_alloc`。frame 弹出时 `exit_request_arena` 遍历 `cells_head`，把未使用的预留槽位也计入 `reclaimed`（`src/compiler/evaluator_gc.cpp` 约 7134–7158 行）。于是分子 `arena_reclaimed_total`（`src/core/request_arena.hh:574`）包含了从未计入分母 `arena_allocs_total`（同文件 572 行）的槽位，`evaluator_primitives_obs_eval.cpp:3177-3181` 算出的比例就超过 10000。

数量关系：`reclaimed + promoted − allocs` 等于未使用的预留 cell 数。07 每个 arena 用 1 个 cell，多出 63；200 轮时 12072 + 528 = 12600 = 200 × 63。05 每个请求用 3 个 cell，每个 arena 多出 61，9760 / 160 = 61。

影响：观测指标失真；同一个 `reclaimed_objs` 还会进入 `escape::record_site_arena_exit`，使 #6090 的站点回收统计偏高。

### 3.2 duty-cycle 在老年代占优负载上的退化（[aura#6297](https://github.com/cybrid-systems/aura/issues/6297)）

`src/compiler/sticky_duty_cycle.hh` 的 `decide_cycle`：当 `old_live_pairs > new_live_pairs * 3` 时，只要 `minor_streak >= 1` 就选择 major。关闭 duty-cycle 时使用旧规则 `minor_streak >= 8`。

老年代占优不等于老年代有很多垃圾。sticky 负载中老年代大多是长期存活对象，频繁 major 会反复扫描整个老年代，回收很少，所以 full 次数增加到 2.5–4.7 倍，STW 总量最多增加约 53%。wall 时间只变化 −1.5% 到 +4%。

这与 `test_gc_pacer_cpu_budget_and_burst_recovery`（#5739）在 `7f1b5b8bd` 之后的 p99 超限一致：默认配置下该测试失败，`AURA_GC_DUTY_CYCLE=0` 时通过。

## 4. 调优建议

1. **不要默认关闭 `AURA_GC_DUTY_CYCLE`。** 年轻代为主的 01 上，默认开启让 wall 从 4342 ms 降到 855 ms（−80%），STW 总量 −55%，minor 从 195 次降到 14 次。关闭后退回 before 水平（4225 ms）。
2. **放宽老年代占优分支。** 把 `minor_streak >= 1` 提高到 4–6，或者根据上一次 major 实际回收的老年代比例反馈调节：回收率低时拉长 major 间隔，向旧的 streak=8 靠拢。目标是 02/04/08/09/10 的 full 次数和 STW 总量回到接近 duty_off 的水平，同时保留 01 的收益。
3. **增加阈值开关**（例如 `AURA_GC_DUTY_OLD_STREAK`），便于在本仓扫描阈值。目前只有开/关两种状态。
4. 01 的 STW p95/p99 在默认开启时升高（p95 1152 → 3488 µs，p99 1471 → 3648 µs），虽然 STW 总量下降。如果业务关注单次停顿尾延迟，需要一并观察。
5. 验收建议同时使用 `test_gc_pacer_cpu_budget_and_burst_recovery` 和本仓 01/02/04/08/09/10。

## 5. 复现

```bash
python3 run_all.py --aura-before /path/to/cdfa18227/build/aura --side before \
  --rounds 3 --configs default,sticky_off,slo_pace_off,arena_escape --out results/before_matrix.json

python3 run_all.py --aura-after /path/to/7f1b5b8bd/build/aura --side after \
  --rounds 3 --out results/after_matrix.json

scripts/arena_probe.sh /path/to/aura after
scripts/ab_interleaved_05_06.sh
```
