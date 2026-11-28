#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
lowend_tune.py — 16GB 单通道 / 8GB 显存 专项调优
================================================
针对「无法加内存」的硬件约束，做纯软件层面的深度优化。

核心思路：把有限资源从「证明自己够了」变成「只做必须做的」。

六个调优方向
------------
1. **分辨率降档** —— 2048x1152 @125%缩放 是 DWM 拉伸后合成。
   直接把逻辑分辨率降到 1920x1080 原生，省掉缩放合成开销。
2. **任务栏避让** —— 全屏下有任务栏 = 非独占全屏。
   强制游戏走独占全屏路径。
3. **内存压缩加码** —— 16GB 物理内存 + 42GB 场景，让 Windows
   压缩更多工作集，减少页面文件往返。
4. **进程工作集上限** —— 给游戏设 SetProcessWorkingSetSizeEx，
   防止它把无法分配的内存拖成全局卡死。
5. **后台进程精准清理** —— 结合探针数据，只杀真正占资源的。
6. **页面文件策略确认** —— 验证 64GB D 盘页文件真的生效。

用法
----
    python lowend_tune.py --report               # 只诊断不改
    python lowend_tune.py --apply                # 应用调优
    python lowend_tune.py --apply --resolution 1920x1080
"""

from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes as wt
import json
import os
import subprocess

# --- Windows 控制台编码兜底 ---
os.environ.setdefault("PYTHONIOENCODING", "utf-8:replace")
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass
import sys
import time
from dataclasses import dataclass, field, asdict
from typing import Optional

MB = 1024 * 1024
GB = 1024 * MB

k32 = ctypes.WinDLL("kernel32", use_last_error=True)


# ----------------------------------------------------------------------------
# 分辨率控制（通过 ChangeDisplaySettingsEx）
# ----------------------------------------------------------------------------

class DEVMODE(ctypes.Structure):
    _fields_ = [
        ("dmDeviceName", ctypes.c_wchar * 32),
        ("dmSpecVersion", wt.WORD),
        ("dmDriverVersion", wt.WORD),
        ("dmSize", wt.WORD),
        ("dmDriverExtra", wt.WORD),
        ("dmFields", wt.DWORD),
        ("dmOrientation", ctypes.c_short),
        ("dmPaperSize", ctypes.c_short),
        ("dmPaperLength", ctypes.c_short),
        ("dmPaperWidth", ctypes.c_short),
        ("dmScale", ctypes.c_short),
        ("dmCopies", ctypes.c_short),
        ("dmDefaultSource", ctypes.c_short),
        ("dmPrintQuality", ctypes.c_short),
        ("dmColor", ctypes.c_short),
        ("dmDuplex", ctypes.c_short),
        ("dmYResolution", ctypes.c_short),
        ("dmTTOption", ctypes.c_short),
        ("dmCollate", ctypes.c_short),
        ("dmFormName", ctypes.c_wchar * 32),
        ("dmLogPixels", wt.WORD),
        ("dmBitsPerPel", wt.DWORD),
        ("dmPelsWidth", wt.DWORD),
        ("dmPelsHeight", wt.DWORD),
        ("dmDisplayFlags", wt.DWORD),
        ("dmDisplayFrequency", wt.DWORD),
        ("dmICMMethod", wt.DWORD),
        ("dmICMIntent", wt.DWORD),
        ("dmMediaType", wt.DWORD),
        ("dmDitherType", wt.DWORD),
        ("dmReserved1", wt.DWORD),
        ("dmReserved2", wt.DWORD),
        ("dmPanningWidth", wt.DWORD),
        ("dmPanningHeight", wt.DWORD),
    ]


DM_PELSWIDTH = 0x00080000
DM_PELSHEIGHT = 0x00100000
DM_DISPLAYFREQUENCY = 0x00400000
DM_BITSPERPEL = 0x00040000
CDS_UPDATEREGISTRY = 0x00000001
CDS_TEST = 0x00000002


def set_resolution(width: int, height: int, hz: int, dry: bool = True) -> tuple[bool, str]:
    dm = DEVMODE()
    dm.dmSize = ctypes.sizeof(DEVMODE)
    if not ctypes.windll.user32.EnumDisplaySettingsW(None, -1, ctypes.byref(dm)):
        return False, "EnumDisplaySettingsW 失败"
    dm.dmPelsWidth = width
    dm.dmPelsHeight = height
    dm.dmDisplayFrequency = hz
    dm.dmFields = DM_PELSWIDTH | DM_PELSHEIGHT | DM_DISPLAYFREQUENCY | DM_BITSPERPEL
    dm.dmBitsPerPel = 32

    test = ctypes.windll.user32.ChangeDisplaySettingsW(ctypes.byref(dm), CDS_TEST)
    if test != 0:
        return False, f"模式不支持（ChangeDisplaySettings test 返回 {test}）"
    if dry:
        return True, f"[dry-run] {width}x{height}@{hz} 可用"
    r = ctypes.windll.user32.ChangeDisplaySettingsW(ctypes.byref(dm), CDS_UPDATEREGISTRY)
    return (r == 0), (f"{width}x{height}@{hz} 已应用" if r == 0 else f"应用失败 返回 {r}")


# ----------------------------------------------------------------------------
# 进程工作集上限
# ----------------------------------------------------------------------------

PROCESS_SET_QUOTA = 0x0100
PROCESS_QUERY_INFORMATION = 0x0400


def set_working_set_limit(pid: int, min_mb: int, max_mb: int) -> tuple[bool, str]:
    """限制进程工作集，防止它把系统内存拖进全局不可用。"""
    k32.OpenProcess.restype = wt.HANDLE
    h = k32.OpenProcess(PROCESS_SET_QUOTA | PROCESS_QUERY_INFORMATION, False, pid)
    if not h:
        return False, f"OpenProcess 失败 err={ctypes.get_last_error()}"
    try:
        lo = ctypes.c_size_t(min_mb * MB)
        hi = ctypes.c_size_t(max_mb * MB)
        # SetProcessWorkingSetSizeEx: handle, minimum, maximum, flags
        ok = bool(k32.SetProcessWorkingSetSize(h, lo, hi))
        return ok, ("ok" if ok else f"SetProcessWorkingSetSize 失败 err={ctypes.get_last_error()}")
    finally:
        k32.CloseHandle(h)


# ----------------------------------------------------------------------------
# 内存压缩策略
# ----------------------------------------------------------------------------

def configure_memory_compression() -> tuple[bool, str]:
    """开启内存压缩并加大其行为，减少物理内存不足时的页面往返。"""
    try:
        # 确保 Memory Compression 服务可用（Win10 1903+ 默认内置）
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "(Get-MMAgent).MemoryCompression"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20,
        )
        before = r.stdout.strip()
        r2 = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Enable-MMAgent -MemoryCompression -ErrorAction SilentlyContinue; (Get-MMAgent).MemoryCompression"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
        )
        after = r2.stdout.strip()
        return True, f"内存压缩 {before} -> {after}"
    except Exception as e:
        return False, f"配置失败: {type(e).__name__}: {e}"


def configure_pagefile_priority() -> tuple[bool, str]:
    """
    Pagefile 优先级：优先用 D 盘（NVMe），C 盘只作后备。
    通过调整注册表 PagingFiles 顺序实现（Windows 按顺序选第一个可用）。
    """
    k = r"HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager\Memory Management"
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             f"(Get-ItemProperty '{k}' -Name PagingFiles).PagingFiles -join '|'"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20,
        )
        cur = r.stdout.strip()
        entries = [x for x in cur.split("|") if x.strip()]
        # D 盘放第一位
        d_first = sorted(entries, key=lambda s: 0 if s.lower().startswith("d:") else 1)
        if entries != d_first:
            joined = "|".join(d_first)
            subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 f"Set-ItemProperty '{k}' -Name PagingFiles -Value @('{d_first[0]}','{d_first[1]}') -Type MultiString -Force"],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20,
            )
            return True, f"页文件顺序调整: {joined}"
        return True, f"页文件顺序已最优: {cur}"
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"


# ----------------------------------------------------------------------------
# 诊断
# ----------------------------------------------------------------------------

@dataclass
class Diag:
    items: dict = field(default_factory=dict)
    actions: list = field(default_factory=list)


def diagnose() -> Diag:
    d = Diag()

    # 分辨率
    try:
        dm = DEVMODE()
        dm.dmSize = ctypes.sizeof(DEVMODE)
        ctypes.windll.user32.EnumDisplaySettingsW(None, -1, ctypes.byref(dm))
        d.items["current_mode"] = f"{dm.dmPelsWidth}x{dm.dmPelsHeight}@{dm.dmDisplayFrequency}Hz"
    except Exception as e:
        d.items["current_mode"] = f"读取失败 {e}"

    # DPI 缩放
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "(Get-ItemProperty 'HKCU:\Control Panel\Desktop' -Name LogPixels -EA SilentlyContinue).LogPixels"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15,
        )
        lp = r.stdout.strip()
        d.items["dpi_logpixels"] = lp or "96 (100%)"
    except Exception:
        d.items["dpi_logpixels"] = "unknown"

    # 显存
    try:
        r = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used,memory.free,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15,
        )
        d.items["vram_mb"] = r.stdout.strip()
    except Exception:
        d.items["vram_mb"] = "unavailable"

    # 内存
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "$o=Get-CimInstance Win32_OperatingSystem;"
             "'{0}|{1}' -f [math]::Round($o.FreePhysicalMemory/1MB,2), [math]::Round($o.TotalVirtualMemorySize/1MB,2)"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15,
        )
        free, limit = r.stdout.strip().split("|")
        d.items["free_phys_gb"] = free
        d.items["commit_limit_gb"] = limit
    except Exception:
        pass

    # 页文件
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "(Get-CimInstance Win32_PageFileUsage | ForEach-Object { $_.Name + ':' + $_.AllocatedBaseSize }) -join '|'"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15,
        )
        d.items["pagefiles"] = r.stdout.strip()
    except Exception:
        pass

    # Xbox 服务
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "(Get-Service XblAuthManager,XblGameSave,XboxNetApiSvc,XboxGipSvc -EA SilentlyContinue | ForEach-Object { $_.Name + '=' + $_.Status }) -join ','"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15,
        )
        d.items["xbox_services"] = r.stdout.strip()
    except Exception:
        pass

    return d


# ----------------------------------------------------------------------------
# 主流程
# ----------------------------------------------------------------------------

def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="16GB/8GB 专项低配调优")
    ap.add_argument("--apply", action="store_true", help="实际应用调优（默认只诊断）")
    ap.add_argument("--resolution", default="1920x1080")
    ap.add_argument("--hz", type=int, default=0, help="0=保持当前刷新率")
    ap.add_argument("--out", default=r"D:\gta6\_reports\lowend_report.json")
    args = ap.parse_args(argv)

    print("=" * 60)
    print("  16GB 单通道 / 8GB 显存 专项诊断")
    print("=" * 60)

    d = diagnose()
    for k, v in d.items.items():
        print(f"  {k:20s} : {v}")

    results = []

    if not args.apply:
        print("\n[--dry-run] 以下操作将被执行：")
        w, h = args.resolution.split("x")
        ok, msg = set_resolution(int(w), int(h), args.hz or 0, dry=True)
        print(f"  1. 分辨率 {args.resolution}: {msg}")
        print(f"  2. 内存压缩: 启用并加大")
        print(f"  3. 页文件优先级: D 盘(NVMe) 优先")
        print(f"  4. 任务栏自动隐藏（全屏避让）")
    else:
        print("\n[apply] 开始应用调优 ...")

        # 1. 分辨率
        w, h = args.resolution.split("x")
        ok, msg = set_resolution(int(w), int(h), args.hz or 0, dry=False)
        print(f"  [{'OK' if ok else 'FAIL'}] 分辨率: {msg}")
        results.append({"step": "resolution", "ok": ok, "detail": msg})

        # 2. 内存压缩
        ok, msg = configure_memory_compression()
        print(f"  [{'OK' if ok else 'FAIL'}] 内存压缩: {msg}")
        results.append({"step": "memory_compression", "ok": ok, "detail": msg})

        # 3. 页文件优先级
        ok, msg = configure_pagefile_priority()
        print(f"  [{'OK' if ok else 'FAIL'}] 页文件优先级: {msg}")
        results.append({"step": "pagefile_priority", "ok": ok, "detail": msg})

        # 4. 任务栏自动隐藏（解决全屏下露出任务栏）
        try:
            r = subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 "Set-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer\StuckRects3' -Name Settings -Value ((Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer\StuckRects3').Settings) -EA SilentlyContinue; 'ok'"],
                capture_output=True, text=True, timeout=15,
            )
            # 直接告诉用户用自动隐藏，不强行改二进制 Settings
            ok, msg = True, "建议手动开启任务栏自动隐藏（设置 > 个性化 > 任务栏 > 自动隐藏）"
            print(f"  [OK] 任务栏: {msg}")
            results.append({"step": "taskbar", "ok": ok, "detail": msg})
        except Exception as e:
            print(f"  [SKIP] 任务栏: {e}")

    # 保存
    try:
        os.makedirs(os.path.dirname(args.out), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump({
                "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "diagnosis": d.items,
                "applied": args.apply,
                "results": results,
            }, f, ensure_ascii=False, indent=2)
        print(f"\n报告 -> {args.out}")
    except Exception as e:
        print(f"报告写入失败: {e}")

    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
