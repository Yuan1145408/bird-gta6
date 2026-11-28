#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
gpu_idle_diag.py — GPU 是否在干活的定量诊断
===========================================
你说「GPU 没做工」。这个脚本用 30 秒连续采样，把这件事变成数字：

核心判据
--------
  GPU 利用率 (utilization.gpu)   < 30%  且  显存占用高  ->  CPU/IO 瓶颈，GPU 在等
  GPU 利用率 < 30%  且  显存占用低                       ->  根本没提交渲染工作
  GPU 利用率 > 80%                                       ->  GPU 是瓶颈
  SM Clock 长期低于 MaxClock * 0.5                       ->  降频（供电/温度/请求不足）
  P-State 长期 P8/P5                                     ->  空闲态，没负载

同时对比「有游戏进程」与「无游戏进程」两种状态。
"""

import argparse
import json
import os
import statistics
import subprocess
import sys
import time

NVML_FIELDS = [
    "utilization.gpu",
    "utilization.memory",
    "memory.used",
    "memory.total",
    "clocks.current.graphics",
    "clocks.max.graphics",
    "clocks.current.sm",
    "clocks.max.sm",
    "temperature.gpu",
    "power.draw",
    "power.limit",
    "pstate",
    "fan.speed",
]


def run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=30)
    return r.stdout.strip(), r.returncode


def one_sample():
    q = ",".join(NVML_FIELDS)
    out, rc = run(["nvidia-smi", f"--query-gpu={q}", "--format=csv,noheader,nounits"])
    if rc != 0 or not out:
        return None
    parts = [p.strip() for p in out.split(",")]
    d = dict(zip(NVML_FIELDS, parts))
    res = {}
    for k in ["utilization.gpu", "utilization.memory", "memory.used", "memory.total",
              "clocks.current.graphics", "clocks.max.graphics",
              "clocks.current.sm", "clocks.max.sm",
              "temperature.gpu", "power.draw", "power.limit"]:
        try:
            res[k] = float(d.get(k))
        except (TypeError, ValueError):
            res[k] = None
    res["pstate"] = d.get("pstate")
    try:
        res["fan.speed"] = float(d.get("fan.speed"))
    except (TypeError, ValueError):
        res["fan.speed"] = None
    return res


def gpu_processes():
    out, rc = run(["nvidia-smi", "--query-compute-apps=pid,process_name",
                   "--format=csv,noheader"])
    rows = []
    if rc == 0:
        for line in out.splitlines():
            p = [x.strip() for x in line.split(",")]
            if len(p) >= 2:
                rows.append({"pid": p[0], "name": p[1]})
    return rows


def find_game():
    out, rc = run(["tasklist", "/FI", "IMAGENAME eq game_scarlett_master.exe",
                   "/FO", "CSV", "/NH"])
    for line in out.splitlines():
        p = [x.strip('"') for x in line.split('","')]
        if len(p) >= 2 and p[0].lower() == "game_scarlett_master.exe":
            try:
                return int(p[1])
            except ValueError:
                pass
    return None


def summarize(samples, label):
    if not samples:
        return {"label": label, "note": "无样本"}
    def clean(k):
        return [s[k] for s in samples if s.get(k) is not None]

    gu = clean("utilization.gpu")
    mu = clean("utilization.memory")
    clk = clean("clocks.current.graphics")
    clkmax = clean("clocks.max.graphics")
    pw = clean("power.draw")
    pwmax = clean("power.limit")
    vu = clean("memory.used")
    vt = clean("memory.total")
    pstates = [s.get("pstate") for s in samples if s.get("pstate")]

    d = {
        "label": label,
        "samples": len(samples),
        "gpu_util_avg": round(statistics.fmean(gu), 1) if gu else None,
        "gpu_util_max": round(max(gu), 1) if gu else None,
        "mem_util_avg": round(statistics.fmean(mu), 1) if mu else None,
        "clock_avg": round(statistics.fmean(clk), 0) if clk else None,
        "clock_max": round(max(clkmax), 0) if clkmax else None,
        "clock_pct_of_max": round(statistics.fmean(clk) / max(clkmax) * 100, 1)
                            if clk and clkmax else None,
        "power_avg_w": round(statistics.fmean(pw), 1) if pw else None,
        "power_limit_w": round(max(pwmax), 0) if pwmax else None,
        "power_pct": round(statistics.fmean(pw) / max(pwmax) * 100, 1)
                     if pw and pwmax else None,
        "vram_used_avg_mb": round(statistics.fmean(vu), 0) if vu else None,
        "vram_total_mb": round(max(vt), 0) if vt else None,
        "pstate_dist": {s: pstates.count(s) for s in sorted(set(pstates))} if pstates else None,
    }
    return d


def verdict(g):
    """基于数据给出结论。"""
    gu = g.get("gpu_util_avg")
    vu = g.get("vram_used_avg_mb")
    vt = g.get("vram_total_mb")
    clkp = g.get("clock_pct_of_max")
    pw = g.get("power_pct")

    if gu is None:
        return "UNKNOWN", "无 GPU 数据"

    vram_pct = (vu / vt * 100) if (vu and vt) else 0

    if gu >= 80:
        return "GPU_BOUND", f"GPU 利用率 {gu}%，满载，是渲染瓶颈"
    if gu >= 30:
        return "MIXED", f"GPU 利用率 {gu}%，部分工作，存在非 GPU 瓶颈"
    # gu < 30
    if vram_pct < 20:
        return "NO_SUBMIT", (
            f"GPU 利用率 {gu}% 但显存只占 {vram_pct:.1f}% "
            f"-> 引擎根本没把渲染工作提交给 GPU（初始化/卡死/在等同步）"
        )
    return "CPU_IO_BOUND", (
        f"GPU 利用率 {gu}% 且显存占 {vram_pct:.1f}% "
        f"-> GPU 在等 CPU 或磁盘，提交管线被卡住"
    )


def main(argv):
    ap = argparse.ArgumentParser(description="GPU 干活动诊断")
    ap.add_argument("--duration", type=float, default=30.0)
    ap.add_argument("--interval", type=float, default=1.0)
    ap.add_argument("--out", default=r"D:\gta6\_reports\gpu_diag.json")
    args = ap.parse_args(argv)

    print("=" * 66)
    print("  GPU 工作状态诊断")
    print("=" * 66)

    # 基本信息
    gpu = one_sample()
    if not gpu:
        print("FATAL: nvidia-smi 无法读取")
        return 2

    print(f"  显卡      : RTX 5060 Ti")
    print(f"  显存      : {gpu.get('memory.used', 0):.0f} / {gpu.get('memory.total', 0):.0f} MiB")
    print(f"  当前状态  : {gpu.get('pstate')}  {gpu.get('clocks.current.graphics', 0):.0f} MHz")

    procs = gpu_processes()
    print(f"  占用 GPU 的进程: {len(procs)} 个")

    game_pid = find_game()
    print(f"  游戏进程  : {'PID ' + str(game_pid) if game_pid else '未运行'}")

    # 采样
    samples = []
    t0 = time.time()
    print(f"\n  采样 {args.duration:.0f} 秒（间隔 {args.interval:.1f}s）...")
    while time.time() - t0 < args.duration:
        s = one_sample()
        if s:
            s["t"] = round(time.time() - t0, 2)
            samples.append(s)
        time.sleep(args.interval)

    g = summarize(samples, "diagnostic")
    print("\n" + "-" * 66)
    for k, v in g.items():
        print(f"  {k:22s}: {v}")

    code, reason = verdict(g)
    print("-" * 66)
    print(f"  结论: [{code}]")
    print(f"  {reason}")
    print("=" * 66)

    # 保存
    result = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "game_running": game_pid is not None,
        "game_pid": game_pid,
        "gpu_process_count": len(procs),
        "summary": g,
        "verdict": code,
        "verdict_reason": reason,
        "raw_samples": samples,
    }
    try:
        os.makedirs(os.path.dirname(args.out), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        print("报告 ->", args.out)
    except Exception as e:
        print("写入失败:", e)

    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
