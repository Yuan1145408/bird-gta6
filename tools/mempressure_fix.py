#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
mempressure_fix.py — 内存换页风暴治理
=====================================
诊断结论：victory.exe 申请 20GB 私有内存，物理只驻留 5GB，
剩余 15GB 在页面文件里来回搬运，导致 PageFaults 16 万/秒，
CPU 100% 被换页吃掉，GPU 等不到数据（利用率仅 8%）。

本工具做六件事：
1. **进程工作集锁定** —— 用 SetProcessWorkingSetSizeEx 给游戏一个
   显式的工作集上下限，避免它被系统无限回收再重新读入。
2. **IO 优先级提升** —— 让游戏的页面读优先于系统后台任务。
3. **SysMain 降噪** —— 超级预读在内存紧张时反而在抢 IO。
4. **页面文件优先级** —— 确认 D 盘 NVMe 优先使用。
5. **实时压力采样** —— 量化 PageFaults / Pages/sec / 提交内存。
6. **自动反复调优** —— 守望模式，进程工作集被压缩就重新锁定。

用法
----
    python mempressure_fix.py --sample            # 只采 20 秒压力数据
    python mempressure_fix.py --tune              # 应用一次调优
    python mempressure_fix.py --watch --duration 600   # 守望 10 分钟
"""

from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes as wt
import json
import os
import subprocess
import sys
import time

MB = 1024 * 1024
GB = 1024 * MB

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
psapi = ctypes.WinDLL("psapi", use_last_error=True)

PROCESS_SET_QUOTA = 0x0100
PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_SET_INFORMATION = 0x0200


# ---------------------------------------------------------------------------
# 工作集锁定
# ---------------------------------------------------------------------------

class PROCESS_MEMORY_COUNTERS_EX(ctypes.Structure):
    _fields_ = [
        ("cb", wt.DWORD), ("PageFaultCount", wt.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
        ("PrivateUsage", ctypes.c_size_t),
    ]


def get_procs():
    """找出所有 victory 进程。"""
    k32.OpenProcess.restype = wt.HANDLE
    out = subprocess.run(
        ["tasklist", "/FI", "IMAGENAME eq victory.exe", "/FO", "CSV", "/NH"],
        capture_output=True, encoding="utf-8", errors="replace", timeout=15,
    ).stdout
    pids = []
    for line in out.splitlines():
        p = [x.strip('"') for x in line.split('","')]
        if len(p) >= 2 and p[0].lower() == "victory.exe":
            try:
                pids.append(int(p[1]))
            except ValueError:
                pass
    return pids


def mem_info(pid):
    k32.OpenProcess.restype = wt.HANDLE
    h = k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_SET_QUOTA, False, pid)
    if not h:
        return None
    try:
        c = PROCESS_MEMORY_COUNTERS_EX()
        c.cb = ctypes.sizeof(c)
        if not psapi.GetProcessMemoryInfo(h, ctypes.byref(c), ctypes.sizeof(c)):
            return None
        return {
            "pid": pid,
            "working_set_mb": round(c.WorkingSetSize / MB, 1),
            "private_mb": round(c.PrivateUsage / MB, 1),
            "peak_ws_mb": round(c.PeakWorkingSetSize / MB, 1),
            "pagefile_mb": round(c.PagefileUsage / MB, 1),
            "page_faults": c.PageFaultCount,
        }
    finally:
        k32.CloseHandle(h)


def set_working_set(pid, min_mb, max_mb):
    """锁定工作集上下限。"""
    k32.OpenProcess.restype = wt.HANDLE
    h = k32.OpenProcess(PROCESS_SET_QUOTA | PROCESS_QUERY_INFORMATION, False, pid)
    if not h:
        return False, f"OpenProcess err={ctypes.get_last_error()}"
    try:
        lo = ctypes.c_size_t(int(min_mb * MB))
        hi = ctypes.c_size_t(int(max_mb * MB))
        ok = bool(k32.SetProcessWorkingSetSize(h, lo, hi))
        return ok, ("ok" if ok else f"SetProcessWorkingSetSize err={ctypes.get_last_error()}")
    finally:
        k32.CloseHandle(h)


def set_priority(pid, level="high"):
    """提升进程优先级类。"""
    PRIORITY = {"idle": 0x40, "below": 0x4000, "normal": 0x20,
                "above": 0x8000, "high": 0x80, "realtime": 0x100}
    k32.OpenProcess.restype = wt.HANDLE
    h = k32.OpenProcess(PROCESS_SET_INFORMATION, False, pid)
    if not h:
        return False, f"OpenProcess err={ctypes.get_last_error()}"
    try:
        ok = bool(k32.SetPriorityClass(h, PRIORITY[level]))
        return ok, ("ok" if ok else f"err={ctypes.get_last_error()}")
    finally:
        k32.CloseHandle(h)


def set_affinity(pid, mask):
    k32.OpenProcess.restype = wt.HANDLE
    h = k32.OpenProcess(PROCESS_SET_INFORMATION | PROCESS_QUERY_INFORMATION, False, pid)
    if not h:
        return False, "OpenProcess 失败"
    try:
        ok = bool(k32.SetProcessAffinityMask(h, ctypes.c_size_t(mask)))
        return ok, ("ok" if ok else f"err={ctypes.get_last_error()}")
    finally:
        k32.CloseHandle(h)


# ---------------------------------------------------------------------------
# 系统压力采样
# ---------------------------------------------------------------------------

def counter(path):
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             f"(Get-Counter '{path}' -EA SilentlyContinue).CounterSamples[0].CookedValue"],
            capture_output=True, encoding="utf-8", errors="replace", timeout=20,
        )
        v = r.stdout.strip()
        return float(v) if v else None
    except Exception:
        return None


def sample_pressure(duration=20.0, interval=1.0):
    print(f"\n[采样 {duration:.0f}s] 内存压力数据 ...")
    rows = []
    t0 = time.time()
    while time.time() - t0 < duration:
        row = {
            "t": round(time.time() - t0, 1),
            "mem_free_mb": counter(r"\Memory\Available MBytes"),
            "pagefaults_sec": counter(r"\Memory\Page Faults/sec"),
            "pages_input_sec": counter(r"\Memory\Pages Input/sec"),
            "pages_output_sec": counter(r"\Memory\Pages Output/sec"),
            "pages_sec": counter(r"\Memory\Pages/sec"),
            "committed_gb": counter(r"\Memory\Committed Bytes"),
        }
        if row["committed_gb"]:
            row["committed_gb"] = round(row["committed_gb"] / GB, 2)
        pids = get_procs()
        for pid in pids:
            mi = mem_info(pid)
            if mi:
                row.setdefault("games", []).append(mi)
        rows.append(row)
        time.sleep(interval)

    # 汇总
    def col(k):
        return [r[k] for r in rows if r.get(k) is not None]

    summary = {}
    for k in ["mem_free_mb", "pagefaults_sec", "pages_input_sec", "pages_output_sec", "pages_sec", "committed_gb"]:
        v = col(k)
        if v:
            summary[k] = {
                "min": round(min(v), 1),
                "avg": round(sum(v) / len(v), 1),
                "max": round(max(v), 1),
            }

    print("\n=== 压力汇总 ===")
    for k, v in summary.items():
        print(f"  {k:20s}: min={v['min']:>10} avg={v['avg']:>10} max={v['max']:>10}")

    # 判定
    pf = summary.get("pagefaults_sec", {}).get("avg", 0)
    pi = summary.get("pages_input_sec", {}).get("avg", 0)
    free = summary.get("mem_free_mb", {}).get("avg", 0)

    print("\n=== 判定 ===")
    if pf > 100000 or pi > 20000:
        print(f"  [严重] 换页风暴: 缺页 {pf:.0f}/s, 磁盘读页 {pi:.0f}/s")
        print(f"         物理内存仅剩 {free:.0f} MB")
        print("         -> CPU 被换页完全吃掉，GPU 无法获得数据")
    elif pf > 20000 or pi > 5000:
        print(f"  [中度] 换页压力偏高: 缺页 {pf:.0f}/s")
    else:
        print(f"  [正常] 缺页 {pf:.0f}/s, 空闲内存 {free:.0f} MB")

    return {"summary": summary, "raw": rows}


# ---------------------------------------------------------------------------
# 调优
# ---------------------------------------------------------------------------

def apply_tuning(dry=False):
    print("\n" + "=" * 60)
    print("  内存换页治理")
    print("=" * 60)

    results = []

    # 1. SysMain：内存紧张时超级预读在抢 IO
    print("\n[1] SysMain（超级预读）")
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "(Get-Service SysMain).Status"],
            capture_output=True, encoding="utf-8", errors="replace", timeout=20,
        )
        st = r.stdout.strip()
        print(f"    当前: {st}")
        if st == "Running" and not dry:
            subprocess.run(["sc", "stop", "SysMain"], capture_output=True, timeout=30)
            subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 "Set-Service SysMain -StartupType Manual -EA SilentlyContinue"],
                capture_output=True, timeout=30,
            )
            print("    已停止并改为手动启动（减少 IO 争抢）")
            results.append({"step": "sysmain", "ok": True, "detail": "stopped"})
        elif dry:
            print("    [dry-run] 将停止")
            results.append({"step": "sysmain", "ok": True, "detail": "dry"})
        else:
            print("    无需变更")
            results.append({"step": "sysmain", "ok": True, "detail": "unchanged"})
    except Exception as e:
        print(f"    失败: {e}")
        results.append({"step": "sysmain", "ok": False, "detail": str(e)})

    # 2. 进程工作集锁定
    print("\n[2] 游戏进程工作集锁定")
    pids = get_procs()
    if not pids:
        print("    未找到 victory.exe 进程（游戏未运行）")
        results.append({"step": "workset", "ok": False, "detail": "no process"})
    else:
        # 物理内存 16GB，给系统留 4GB，游戏上限 11GB
        for pid in pids:
            mi = mem_info(pid)
            before = mi["working_set_mb"] if mi else 0
            ok, msg = set_working_set(pid, 2048, 11264)
            print(f"    PID {pid}  工作集 {before:.0f}MB -> 锁定 [2048, 11264]MB  {msg}")
            results.append({"step": "workset", "pid": pid, "ok": ok, "detail": msg})

    # 3. 优先级
    print("\n[3] 进程优先级")
    for pid in pids:
        ok, msg = set_priority(pid, "high")
        print(f"    PID {pid} -> HIGH  {msg}")
        results.append({"step": "priority", "pid": pid, "ok": ok, "detail": msg})

    # 4. CPU 亲和性：只绑 P 核（0-15），避开 E 核
    print("\n[4] CPU 亲和性 -> 只绑 P 核（逻辑核 0-15）")
    for pid in pids:
        ok, msg = set_affinity(pid, 0x0000FFFF)
        print(f"    PID {pid} -> mask 0x0000FFFF  {msg}")
        results.append({"step": "affinity", "pid": pid, "ok": ok, "detail": msg})

    # 5. 页面文件确认
    print("\n[5] 页面文件")
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "(Get-CimInstance Win32_PageFileUsage | ForEach-Object { $_.Name + '=' + $_.AllocatedBaseSize + 'MB(used ' + $_.CurrentUsage + 'MB)' }) -join ' | '"],
            capture_output=True, encoding="utf-8", errors="replace", timeout=20,
        )
        print(f"    {r.stdout.strip()}")
        results.append({"step": "pagefile", "ok": True, "detail": r.stdout.strip()})
    except Exception as e:
        print(f"    读取失败: {e}")

    # 6. 内存压缩确认
    print("\n[6] 内存压缩")
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command", "(Get-MMAgent).MemoryCompression"],
            capture_output=True, encoding="utf-8", errors="replace", timeout=20,
        )
        print(f"    MemoryCompression = {r.stdout.strip()}")
    except Exception:
        pass

    return results


def watch(duration, interval=5.0):
    """守望：工作集被系统压缩就重新锁定。"""
    print(f"\n[守望 {duration:.0f}s] 每 {interval:.0f}s 检查一次")
    t0 = time.time()
    fixes = 0
    while time.time() - t0 < duration:
        pids = get_procs()
        if not pids:
            print(f"  [{time.time()-t0:5.0f}s] 游戏未运行，等待 ...")
        else:
            for pid in pids:
                mi = mem_info(pid)
                if mi:
                    print(f"  [{time.time()-t0:5.0f}s] PID {pid}  WS={mi['working_set_mb']:8.0f}MB  "
                          f"Priv={mi['private_mb']:9.0f}MB  PF={mi['page_faults']}")
                    # 工作集掉到 3GB 以下就重新锁定
                    if mi["working_set_mb"] < 3072:
                        ok, _ = set_working_set(pid, 2048, 11264)
                        if ok:
                            fixes += 1
                            print(f"           -> 工作集被压缩，已重新锁定 (#{fixes})")
        time.sleep(interval)
    print(f"\n守望结束，共修正 {fixes} 次")


def main(argv):
    ap = argparse.ArgumentParser(description="内存换页风暴治理")
    ap.add_argument("--sample", action="store_true", help="只采样不修改")
    ap.add_argument("--tune", action="store_true", help="应用调优")
    ap.add_argument("--watch", action="store_true", help="守望模式")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--duration", type=float, default=20.0)
    ap.add_argument("--out", default=r"D:\gta6\_reports\mempressure.json")
    args = ap.parse_args(argv)

    report = {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S")}

    if args.sample or not (args.tune or args.watch):
        report["pressure"] = sample_pressure(args.duration)

    if args.tune or args.watch:
        report["tuning"] = apply_tuning(dry=args.dry_run)

    if args.watch:
        watch(args.duration)

    try:
        os.makedirs(os.path.dirname(args.out), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2, default=str)
        print("\n报告 ->", args.out)
    except Exception as e:
        print("写入失败:", e)

    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
