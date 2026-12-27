# aura-gc-bench

轻量、可复现的 Aura 极致性能 GC 基准与对抗测试仓（针对 `cybrid-systems/aura` Epic `#6288` / 子单 `#6289`–`#6295`）。

对照 #6288 之前的 `cdfa18227` 与落地后的 `7f1b5b8bd`，并在改动后的二进制上分别开关 duty-cycle、sticky minor、SLO pacer，检查 young/old duty-cycle、MarkBlock、SLO pacer 局部性轴、request-private 隔离等改动在多种负载下的收益和退化。

## 快速运行

在 aura-ci 同源环境（纯 GCC 16.2.0 Release 构建）下，于本仓根目录执行：

```bash
# before：cdfa18227
python3 run_all.py --aura-before /path/to/before/build/aura --side before \
  --rounds 3 --configs default,sticky_off,slo_pace_off,arena_escape --out results/before_matrix.json

# after：7f1b5b8bd，含 duty_off / duty_on 等开关
python3 run_all.py --aura-after /path/to/after/build/aura --side after \
  --rounds 3 --out results/after_matrix.json
```

默认通过 `sudo -n chroot /workspace/aura-ci-root` 运行，可用 `--chroot` 修改。

## 负载（`bench/`）

| 编号 | 文件 | 形态 |
|---|---|---|
| 01 | `01_short_lived.aura` | 分配密集、短命对象（年轻代为主） |
| 02 | `02_old_sticky.aura` | 大存活集老化后年轻垃圾 churn（老年代占优） |
| 03 | `03_mixed_promote.aura` | 混合保留/丢弃（晋升压力） |
| 04 | `04_binarytrees.aura` | 指针密集图 |
| 05 | `05_s2_serve.aura` | 多 fiber 请求 + request-arena |
| 06 | `06_fiber_concurrent.aura` | 高并发 fiber 分配 |
| 07 | `07_request_arena.aura` | 请求私有 arena（零提升 / 可逃逸） |
| 08 | `08_long_pause_dist.aura` | 较长运行，停顿分布 |
| 09 | `09_duty_thrash.aura` | 对抗：老年代占优下反复年轻突发 |
| 10 | `10_sticky_eval.aura` | sticky live-mix 探针（`old_fraction_pct` 等） |

## 开关对照

| 配置名 | 环境变量 | 说明 |
|---|---|---|
| `default` | （生产默认） | after 上 sticky=1、duty=1、slo_pace=1 |
| `duty_off` / `duty_on` | `AURA_GC_DUTY_CYCLE=0/1` | PEP 848 duty-cycle（`#6289`） |
| `sticky_off` | `AURA_GC_STICKY=0` | 关闭 sticky minor |
| `slo_pace_off` | `AURA_GC_SLO_PACE=0` | 关闭 SLO pacer |
| `arena_escape` | `AURA_GC_ESCAPE_EVERY=5` | 仅 07：每 5 轮逃逸一个对象 |

MarkBlock（`#6290`）没有独立环境开关，只能通过 before 与 after `duty_off` 间接对照。

## 核心结论（3 轮中位数）

- 年轻代为主的 01：after 默认 wall 855 ms，before 4342 ms（−80%）；after 关闭 duty-cycle 为 4225 ms。收益来自 duty-cycle。
- 老年代占优的 02 / 04 / 08 / 10：after 默认 full 次数分别为 26 / 206 / 29 / 111，before 为 7 / 44 / 7 / 24；STW 总量分别 +15% / +53% / +53% / +49%。after 关闭 duty-cycle 后 full 次数回到 7 / 44 / 7 / 24。
- `arena-reclaim-ratio-bps` 超过 10000，before 与 after 都存在。

完整数据和根因见 [REPORT.md](REPORT.md)。

## 发现的问题

| Issue | 摘要 |
|---|---|
| [aura#6296](https://github.com/cybrid-systems/aura/issues/6296) | cell TLAB 预留但未发布的槽位计入 `arena-reclaimed`，未计入 `arena-allocs`，回收比例可超过 100% |
| [aura#6297](https://github.com/cybrid-systems/aura/issues/6297) | duty-cycle 默认开启时，老年代占优负载 full GC 次数增至 2.5–4.7 倍，STW 总量最多 +53% |

## 相关

- Epic: https://github.com/cybrid-systems/aura/issues/6288
- 先例仓: https://github.com/cybrid-systems/aura-temporal-bench
