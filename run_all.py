#!/usr/bin/env python3
"""aura-gc-bench — reproducible GC benchmark harness for Aura #6288.

Runs workloads under multiple GC switch configs against one or two aura
binaries (typically cdfa18227 baseline vs 7f1b5b8bd / main), takes medians
over rounds, and writes results/latest.json.

Usage:
  python3 run_all.py \
    --aura-after /workspace/ad252-gc/aura/build/aura \
    --aura-before /workspace/ad253-gc/aura-base/build/aura \
    --chroot /workspace/aura-ci-root \
    --rounds 3
"""

from __future__ import annotations

import argparse
import json
import os
import re
import resource
import statistics
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BENCH = ROOT / "bench"
RESULTS = ROOT / "results"

WORKLOADS = [
    "01_short_lived.aura",
    "02_old_sticky.aura",
    "03_mixed_promote.aura",
    "04_binarytrees.aura",
    "05_s2_serve.aura",
    "06_fiber_concurrent.aura",
    "07_request_arena.aura",
    "08_long_pause_dist.aura",
    "09_duty_thrash.aura",
    "10_sticky_eval.aura",
]

# Config matrices. MarkBlock has no switch — covered by before/after only.
CONFIGS = [
    {"name": "default", "env": {}},  # sticky=1 duty=1 slo=1 (production defaults on after)
    {"name": "duty_off", "env": {"AURA_GC_DUTY_CYCLE": "0"}},
    {"name": "duty_on", "env": {"AURA_GC_DUTY_CYCLE": "1"}},
    {"name": "sticky_off", "env": {"AURA_GC_STICKY": "0"}},
    {"name": "slo_pace_off", "env": {"AURA_GC_SLO_PACE": "0"}},
    {"name": "arena_escape", "env": {}, "workload_env": {"AURA_GC_ESCAPE_EVERY": "5"},
     "only_workloads": ["07_request_arena.aura"]},
]

SUMMARY_RE = re.compile(r"^SUMMARY\s+(.*)$", re.M)


def parse_summary(text: str) -> dict:
    m = SUMMARY_RE.search(text)
    if not m:
        return {"parse_error": True, "raw_tail": text[-800:]}
    fields = {}
    for tok in m.group(1).split():
        if "=" not in tok:
            continue
        k, v = tok.split("=", 1)
        try:
            if "." in v:
                fields[k] = float(v)
            else:
                fields[k] = int(v)
        except ValueError:
            fields[k] = v
    return fields


def median_of(runs: list[dict], key: str):
    vals = [r[key] for r in runs if isinstance(r.get(key), (int, float))]
    if not vals:
        return None
    return statistics.median(vals)


def run_one(aura_bin: Path, workload: str, env: dict, chroot: Path | None,
            cwd: Path, timeout: int) -> dict:
    wl_path = BENCH / workload
    # aura resolves (load "bench/helpers.aura") relative to cwd = repo root
    cmd_env = os.environ.copy()
    cmd_env.update(env)
    # Ensure incremental+sticky defaults visible when we want them
    cmd_env.setdefault("AURA_GC_INCREMENTAL", "1")

    if chroot:
        # Run inside aura-ci chroot where the binary's glibc matches.
        # Pass env via env= to sudo/chroot by embedding exports safely.
        exports = ["AURA_GC_INCREMENTAL=1"]
        for k, v in env.items():
            exports.append(f"{k}={subprocess.list2cmdline([str(v)])}")
        export_str = " ".join(exports)
        # Always grant sandbox off + preset dev (matches temporal-bench).
        # Poll VmHWM while aura runs (GNU time may be absent in chroot).
        export_str = export_str + " AURA_SANDBOX=off"
        inner = f"""cd {cwd} && export {export_str} && {aura_bin} --quiet --preset dev {wl_path} & pid=$!; maxrss=0; peak_hwm=0; while kill -0 $pid 2>/dev/null; do   for c in $(cat /proc/$pid/task/*/children 2>/dev/null) $pid; do     if [ -r /proc/$c/status ]; then       hwm=$(awk '/^VmHWM:/{{print $2}}' /proc/$c/status 2>/dev/null);       rss=$(awk '/^VmRSS:/{{print $2}}' /proc/$c/status 2>/dev/null);       if [ -n "$hwm" ] && [ "$hwm" -gt "$peak_hwm" ] 2>/dev/null; then peak_hwm=$hwm; fi;       if [ -n "$rss" ] && [ "$rss" -gt "$maxrss" ] 2>/dev/null; then maxrss=$rss; fi;     fi;   done;   sleep 0.02; done; wait $pid; rc=$?; if [ "$peak_hwm" -gt "$maxrss" ] 2>/dev/null; then maxrss=$peak_hwm; fi; echo TIME_RSS max_rss_kb=$maxrss elapsed_sec=0 >&2; exit $rc"""
        cmd = ["sudo", "-n", "chroot", str(chroot), "/bin/bash", "-lc", inner]
        proc_env = os.environ.copy()
    else:
        cmd_env["AURA_SANDBOX"] = "off"
        cmd = ["/usr/bin/time", "-f", "TIME_RSS max_rss_kb=%M elapsed_sec=%e",
               str(aura_bin), "--quiet", "--preset", "dev", str(wl_path)]
        proc_env = cmd_env

    t0 = time.perf_counter()
    try:
        p = subprocess.run(
            cmd, cwd=str(cwd), env=proc_env,
            capture_output=True, text=True, timeout=timeout,
        )
    except subprocess.TimeoutExpired as e:
        return {"ok": False, "error": "timeout", "timeout_s": timeout,
                "stdout": (e.stdout or "")[-1000:], "stderr": (e.stderr or "")[-1000:]}
    wall = (time.perf_counter() - t0) * 1000.0
    out = (p.stdout or "") + "\n" + (p.stderr or "")
    summary = parse_summary(out)
    rss = None
    elapsed = None
    for line in out.splitlines():
        if line.startswith("TIME_RSS"):
            for tok in line.split():
                if tok.startswith("max_rss_kb="):
                    rss = int(tok.split("=", 1)[1])
                if tok.startswith("elapsed_sec="):
                    elapsed = float(tok.split("=", 1)[1])
    summary.update({
        "ok": p.returncode == 0 and "parse_error" not in summary,
        "returncode": p.returncode,
        "host_wall_ms": round(wall, 2),
        "max_rss_kb": rss,
        "time_elapsed_sec": elapsed,
    })
    if p.returncode != 0:
        summary["stderr_tail"] = out[-1200:]
    return summary


def aura_version(aura_bin: Path, chroot: Path | None) -> str:
    try:
        if chroot:
            cmd = ["sudo", "-n", "chroot", str(chroot), str(aura_bin), "--version"]
        else:
            cmd = [str(aura_bin), "--version"]
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        line = (p.stdout or p.stderr or "").strip().splitlines()
        return line[0] if line else "unknown"
    except Exception as e:
        return f"unknown ({e})"


def compiler_info(chroot: Path | None) -> str:
    try:
        if chroot:
            cmd = ["sudo", "-n", "chroot", str(chroot), "g++", "--version"]
        else:
            cmd = ["g++", "--version"]
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        return (p.stdout or "").splitlines()[0]
    except Exception:
        return "unknown"


def machine_info() -> dict:
    mem = {}
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith(("MemTotal:", "MemAvailable:")):
                    k, v, *_ = line.split()
                    mem[k.rstrip(":")] = int(v)
    except OSError:
        pass
    cores = os.cpu_count() or 0
    try:
        load = list(os.getloadavg())
    except OSError:
        load = None
    return {"cores": cores, "loadavg_at_start": load, "mem_total_kb": mem.get("MemTotal"),
            "mem_available_kb": mem.get("MemAvailable"),
            "uname": os.uname().release}


def run_matrix(aura_bin: Path, label: str, chroot: Path | None, rounds: int,
               timeout: int, configs=None, workloads=None) -> dict:
    configs = configs or CONFIGS
    workloads = workloads or WORKLOADS
    out = {"label": label, "aura_bin": str(aura_bin),
           "aura_version": aura_version(aura_bin, chroot), "configs": {}}
    for cfg in configs:
        cfg_env = dict(cfg.get("env") or {})
        only = cfg.get("only_workloads")
        wls = [w for w in workloads if (only is None or w in only)]
        # For before-binary, AURA_GC_DUTY_CYCLE may be unknown — still set it;
        # unknown env vars are ignored by older builds.
        cfg_result = {"env": cfg_env, "workloads": {}}
        print(f"\n=== [{label}] config={cfg['name']} env={cfg_env} ===", flush=True)
        for wl in wls:
            wl_env = dict(cfg_env)
            wl_env.update(cfg.get("workload_env") or {})
            runs = []
            for i in range(rounds):
                print(f"  {wl} round {i+1}/{rounds} ...", flush=True)
                r = run_one(aura_bin, wl, wl_env, chroot, ROOT, timeout)
                runs.append(r)
                status = "ok" if r.get("ok") else f"FAIL rc={r.get('returncode')}"
                print(f"    -> {status} wall={r.get('wall_ms')} stw_total={r.get('gc_stw_total_us')} "
                      f"full={r.get('gc_cycles_full')} minor={r.get('gc_cycles_minor')} "
                      f"rss_kb={r.get('max_rss_kb')}", flush=True)
            ok_runs = [r for r in runs if r.get("ok")]
            med = {}
            for key in ("wall_ms", "gc_stw_total_us", "gc_stw_p50_us", "gc_stw_p95_us",
                        "gc_stw_p99_us", "gc_stw_max_us", "gc_stw_count",
                        "gc_pause_total_us", "gc_pause_p95_us", "gc_pause_max_us",
                        "gc_cycles_full", "gc_cycles_minor", "max_rss_kb",
                        "gc_stw_ratio_bps", "arena_promote_ratio_bps",
                        "arena_reclaim_ratio_bps", "churn_full", "churn_minor",
                        "churn_stw_us", "delta_full", "delta_minor", "delta_stw_us"):
                med[key] = median_of(ok_runs, key)
            cfg_result["workloads"][wl] = {
                "rounds": runs,
                "median": med,
                "ok_rounds": len(ok_runs),
                "n_rounds": rounds,
            }
        out["configs"][cfg["name"]] = cfg_result
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--aura-after", required=True, help="aura binary WITH #6288 GC changes")
    ap.add_argument("--aura-before", default="", help="aura binary BEFORE #6288 (optional)")
    ap.add_argument("--chroot", default="/workspace/aura-ci-root")
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--side", choices=["both", "after", "before"], default="both",
                    help="which binary side(s) to run; 'before' labels the --aura-before run as before")
    ap.add_argument("--configs", default="",
                    help="comma-separated config names to run (default: all)")
    ap.add_argument("--quick", action="store_true",
                    help="fewer workloads / configs for smoke")
    ap.add_argument("--out", default=str(RESULTS / "latest.json"))
    args = ap.parse_args()

    chroot = Path(args.chroot) if args.chroot else None
    if chroot and not chroot.exists():
        print(f"chroot missing: {chroot}", file=sys.stderr)
        sys.exit(2)

    RESULTS.mkdir(parents=True, exist_ok=True)

    workloads = WORKLOADS
    configs = CONFIGS
    if args.configs:
        want = {c.strip() for c in args.configs.split(",") if c.strip()}
        configs = [c for c in configs if c["name"] in want]
    if args.quick:
        workloads = ["01_short_lived.aura", "02_old_sticky.aura", "04_binarytrees.aura",
                     "07_request_arena.aura", "09_duty_thrash.aura", "10_sticky_eval.aura"]
        configs = [c for c in CONFIGS if c["name"] in
                   ("default", "duty_off", "duty_on", "arena_escape")]

    report = {
        "generated_at": datetime.now(timezone.utc).astimezone().isoformat(),
        "timezone": "Asia/Shanghai",
        "machine": machine_info(),
        "compiler": compiler_info(chroot),
        "chroot": str(chroot) if chroot else None,
        "rounds": args.rounds,
        "note": "All numbers from measured runs. MarkBlock has no standalone switch; before/after covers it.",
        "switches": {
            "AURA_GC_DUTY_CYCLE": "default 1; 0 falls back to hard streak=8 (#6289)",
            "AURA_GC_STICKY": "default 1 (#5744/#6088)",
            "AURA_GC_SLO_PACE": "default 1; locality axis always compiled in (#6291)",
            "MarkBlock": "no env switch (#6290) — before/after only",
            "AURA_GC_INCREMENTAL": "forced 1 for all runs",
        },
        "runs": {},
    }

    if args.side in ("both", "after"):
        after = Path(args.aura_after)
        report["runs"]["after"] = run_matrix(after, "after", chroot, args.rounds,
                                             args.timeout, configs, workloads)

    if args.aura_before and args.side in ("both", "before"):
        before = Path(args.aura_before)
        # Before has no DUTY_CYCLE — still run default + sticky_off + slo_pace_off
        before_cfgs = [c for c in configs if c["name"] in
                       ("default", "sticky_off", "slo_pace_off", "arena_escape", "duty_off", "duty_on")]
        report["runs"]["before"] = run_matrix(before, "before", chroot, args.rounds,
                                              args.timeout, before_cfgs, workloads)

    out_path = Path(args.out)
    out_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    print(f"\nWrote {out_path}", flush=True)

    # Also write a compact comparison table to stdout
    print("\n==== compact medians (after / default vs duty_off) ====", flush=True)
    after_runs = report["runs"].get("after", {}).get("configs", {})
    for wl in (workloads if after_runs else []):
        d = after_runs.get("default", {}).get("workloads", {}).get(wl, {}).get("median", {})
        o = after_runs.get("duty_off", {}).get("workloads", {}).get(wl, {}).get("median", {})
        print(f"{wl}: wall {d.get('wall_ms')} vs duty_off {o.get('wall_ms')}; "
              f"stw_total {d.get('gc_stw_total_us')} vs {o.get('gc_stw_total_us')}; "
              f"full {d.get('gc_cycles_full')} vs {o.get('gc_cycles_full')}; "
              f"stw_p95 {d.get('gc_stw_p95_us')} vs {o.get('gc_stw_p95_us')}", flush=True)


if __name__ == "__main__":
    main()
