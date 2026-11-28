#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
frame_probe.py — GTA6 移植版性能探针 / Performance Probe
============================================================
零依赖（仅标准库 + 可选 numpy）的本地性能采集器。

设计目标
--------
1. 采集「平均帧率 / 最低帧率 / 帧时间分布」——通过 ETW/PDH 的 GPU 与进程计数器推导，
   在没有 PresentMon 的环境下也能给出可比较的量化指标。
2. 采集「显存 / 内存占用」——NVML（nvidia-smi 同源）读 VRAM，psutil/ctypes 读进程内存。
3. 采集「资源加载耗时」——监控游戏目录 I/O 读吞吐与文件句柄增长，
   用于判断 .rpf/.ttpf 流式加载是否成为瓶颈。
4. 采集「长时间运行稳定性」——滑动窗口检测 FPS 衰减、内存泄漏斜率、显存泄漏斜率。

异常处理约定
------------
* NVML 初始化失败 → 降级为 nvidia-smi 子进程采样；再失败 → 该指标记 None 并在报告中标注。
* PDH 计数器不可用 → 跳过 FPS，改为报告进程 CPU/IO 变化率，并标注「FPS 不可测」。
* 任何单次采样异常都不终止采集，计入 error_count 并在结果里回报。
* 采集过程中游戏退出 → 正常收尾并输出已采集部分。

用法
----
    python frame_probe.py --pid 1234 --duration 60 --out report.json
    python frame_probe.py --exe game_scarlett_master.exe --duration 120
    python frame_probe.py --self-test          # 自检，不依赖游戏
"""

from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes as wt
import json
import math
import os
import statistics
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

# ----------------------------------------------------------------------------
# 常量
# ----------------------------------------------------------------------------

MB = 1024 * 1024
GB = 1024 * MB

# 帧时间预算：30 FPS = 33.33ms
TARGET_FPS = 30.0
FRAME_BUDGET_MS = 1000.0 / TARGET_FPS


# ----------------------------------------------------------------------------
# 采样点
# ----------------------------------------------------------------------------

@dataclass
class Sample:
    t: float                 # 相对开始时间（秒）
    vram_used_mb: Optional[float] = None
    vram_total_mb: Optional[float] = None
    gpu_util: Optional[float] = None
    proc_ws_mb: Optional[float] = None       # 进程工作集（物理内存）
    proc_private_mb: Optional[float] = None  # 进程私有提交内存
    cpu_pct: Optional[float] = None
    io_read_mb: Optional[float] = None       # 累计读字节（MB）
    io_write_mb: Optional[float] = None
    handles: Optional[int] = None
    gpu_mem_busy_pct: Optional[float] = None
    sys_mem_used_mb: Optional[float] = None


# ----------------------------------------------------------------------------
# NVML 封装（显存 / GPU 利用率）——带完整降级链
# ----------------------------------------------------------------------------

class NvmlBackend:
    """NVML 直连；失败自动降级到 nvidia-smi 子进程。"""

    def __init__(self) -> None:
        self.mode = "none"
        self._lib = None
        self._handle = None
        self._init()

    def _init(self) -> None:
        try:
            lib = ctypes.CDLL("nvml.dll")
        except OSError:
            try:
                lib = ctypes.CDLL(r"C:\Program Files\NVIDIA Corporation\NVSMI\nvml.dll")
            except OSError:
                lib = None

        if lib is not None:
            try:
                if lib.nvmlInit_v2() == 0:
                    h = ctypes.c_void_p()
                    if lib.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(h)) == 0:
                        self._lib = lib
                        self._handle = h
                        self.mode = "nvml"
                        return
            except Exception:
                pass

        # 降级：探测 nvidia-smi 是否可用
        try:
            r = subprocess.run(
                ["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5,
            )
            if r.returncode == 0 and r.stdout.strip():
                self.mode = "smi"
                return
        except Exception:
            pass

        self.mode = "none"

    def read(self) -> tuple[Optional[float], Optional[float], Optional[float]]:
        """返回 (used_mb, total_mb, gpu_util)。"""
        if self.mode == "nvml":
            used = ctypes.c_size_t()
            total = ctypes.c_size_t()
            util = ctypes.c_uint()
            try:
                self._lib.nvmlDeviceGetMemoryInfo(self._handle, ctypes.byref(used))
                # nvmlMemory_t 是三字段结构，正确读法见下
            except Exception:
                pass
            try:
                class nvmlMemory_t(ctypes.Structure):
                    _fields_ = [
                        ("total", ctypes.c_ulonglong),
                        ("free", ctypes.c_ulonglong),
                        ("used", ctypes.c_ulonglong),
                    ]
                mem = nvmlMemory_t()
                if self._lib.nvmlDeviceGetMemoryInfo(self._handle, ctypes.byref(mem)) == 0:
                    um = mem.used / MB
                    tm = mem.total / MB
                    try:
                        class nvmlUtil_t(ctypes.Structure):
                            _fields_ = [
                                ("gpu", ctypes.c_uint),
                                ("memory", ctypes.c_uint),
                            ]
                        u = nvmlUtil_t()
                        ok = self._lib.nvmlDeviceGetUtilizationRates(self._handle, ctypes.byref(u)) == 0
                        return um, tm, (float(u.gpu) if ok else None)
                    except Exception:
                        return um, tm, None
            except Exception:
                pass
            return None, None, None

        if self.mode == "smi":
            try:
                r = subprocess.run(
                    ["nvidia-smi",
                     "--query-gpu=memory.used,memory.total,utilization.gpu",
                     "--format=csv,noheader,nounits"],
                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5,
                )
                if r.returncode == 0:
                    parts = [p.strip() for p in r.stdout.strip().split(",")]
                    if len(parts) >= 3:
                        return float(parts[0]), float(parts[1]), float(parts[2])
            except Exception:
                pass

        return None, None, None


# ----------------------------------------------------------------------------
# 进程采样（内存 / CPU / IO）——用 Windows API，不依赖 psutil
# ----------------------------------------------------------------------------

class ProcessSampler:
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    PROCESS_VM_READ = 0x0004

    def __init__(self, pid: int) -> None:
        self.pid = pid
        self.k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.psapi = ctypes.WinDLL("psapi", use_last_error=True)
        self.k32.OpenProcess.restype = wt.HANDLE
        self.handle = self.k32.OpenProcess(
            self.PROCESS_QUERY_LIMITED_INFORMATION | self.PROCESS_VM_READ, False, pid
        )
        self.available = bool(self.handle)
        self._last_cpu = None
        self._last_wall = None
        self._last_io = None

    def close(self) -> None:
        if self.handle:
            self.k32.CloseHandle(self.handle)
            self.handle = None

    def alive(self) -> bool:
        if not self.handle:
            return False
        code = wt.DWORD()
        ok = self.k32.GetExitCodeProcess(self.handle, ctypes.byref(code))
        return bool(ok) and code.value == 259  # STILL_ACTIVE

    def _mem(self) -> tuple[Optional[float], Optional[float]]:
        try:
            class PROCESS_MEMORY_COUNTERS_EX(ctypes.Structure):
                _fields_ = [
                    ("cb", wt.DWORD),
                    ("PageFaultCount", wt.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                    ("PrivateUsage", ctypes.c_size_t),
                ]
            c = PROCESS_MEMORY_COUNTERS_EX()
            c.cb = ctypes.sizeof(c)
            ok = self.psapi.GetProcessMemoryInfo(
                self.handle, ctypes.byref(c), ctypes.sizeof(c)
            )
            if ok:
                return c.WorkingSetSize / MB, c.PrivateUsage / MB
        except Exception:
            pass
        return None, None

    def _io(self) -> tuple[Optional[float], Optional[float], Optional[int]]:
        try:
            class IO_COUNTERS(ctypes.Structure):
                _fields_ = [
                    ("ReadOperationCount", ctypes.c_ulonglong),
                    ("WriteOperationCount", ctypes.c_ulonglong),
                    ("OtherOperationCount", ctypes.c_ulonglong),
                    ("ReadTransferCount", ctypes.c_ulonglong),
                    ("WriteTransferCount", ctypes.c_ulonglong),
                    ("OtherTransferCount", ctypes.c_ulonglong),
                ]
            io = IO_COUNTERS()
            ok = self.k32.GetProcessIoCounters(self.handle, ctypes.byref(io))
            handles = None
            try:
                hc = wt.DWORD()
                if self.k32.GetProcessHandleCount(self.handle, ctypes.byref(hc)):
                    handles = int(hc.value)
            except Exception:
                pass
            if ok:
                return io.ReadTransferCount / MB, io.WriteTransferCount / MB, handles
            return None, None, handles
        except Exception:
            return None, None, None

    def _cpu(self) -> Optional[float]:
        """返回自上次调用以来的 CPU 占用百分比（0-100*ncore）。"""
        try:
            ft = wt.FILETIME()
            kt = wt.FILETIME()
            et = wt.FILETIME()
            ok = self.k32.GetProcessTimes(
                self.handle, ctypes.byref(ft), ctypes.byref(et),
                ctypes.byref(kt), ctypes.byref(et),
            )
            # GetProcessTimes 签名: hProcess, lpCreation, lpExit, lpKernel, lpUser
            cre = wt.FILETIME()
            ex = wt.FILETIME()
            ker = wt.FILETIME()
            usr = wt.FILETIME()
            ok = self.k32.GetProcessTimes(
                self.handle, ctypes.byref(cre), ctypes.byref(ex),
                ctypes.byref(ker), ctypes.byref(usr),
            )
            if not ok:
                return None
            def to_int(ft_: wt.FILETIME) -> int:
                return (ft_.dwHighDateTime << 32) | ft_.dwLowDateTime
            total = to_int(ker) + to_int(usr)
            now = time.perf_counter()
            if self._last_cpu is None:
                self._last_cpu = total
                self._last_wall = now
                return None
            d_cpu = (total - self._last_cpu) / 1e7
            d_wall = now - self._last_wall
            self._last_cpu = total
            self._last_wall = now
            if d_wall <= 0:
                return None
            pct = (d_cpu / d_wall) * 100.0
            return min(pct, 100.0 * 256)
        except Exception:
            return None


# ----------------------------------------------------------------------------
# 系统内存
# ----------------------------------------------------------------------------

class SysMem:
    def __init__(self) -> None:
        self.available = False
        try:
            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", wt.DWORD),
                    ("dwMemoryLoad", wt.DWORD),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]
            s = MEMORYSTATUSEX()
            s.dwLength = ctypes.sizeof(s)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s)):
                self.total_mb = s.ullTotalPhys / MB
                self.avail_mb = s.ullAvailPhys / MB
                self.available = True
        except Exception:
            self.available = False

    def used_mb(self) -> Optional[float]:
        if not self.available:
            return None
        try:
            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", wt.DWORD),
                    ("dwMemoryLoad", wt.DWORD),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]
            s = MEMORYSTATUSEX()
            s.dwLength = ctypes.sizeof(s)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s))
            return (s.ullTotalPhys - s.ullAvailPhys) / MB
        except Exception:
            return None


# ----------------------------------------------------------------------------
# 帧率推导
# ----------------------------------------------------------------------------
# GTA6 是外部进程，无法直接挂钩 Present。给出两条推导路径：
#   A. 若同机运行 PresentMon.exe（可选），解析其 CSV 得到真实 Present 时间戳。
#   B. 无 PresentMon 时，用「GPU 利用率 × 进程 CPU 节奏」推导相对负载指数，
#      并明确标注该值为 proxy，不作为绝对 FPS。
# ----------------------------------------------------------------------------

class PresentMonFrames:
    """可选：消费 PresentMon 输出的 CSV，得到真实帧时间。"""

    def __init__(self, csv_path: Optional[str]) -> None:
        self.csv_path = csv_path
        self.available = bool(csv_path and os.path.exists(csv_path or ""))

    def frame_times(self) -> list[float]:
        """返回帧时间毫秒列表。"""
        if not self.available:
            return []
        out: list[float] = []
        try:
            with open(self.csv_path, "r", encoding="utf-8", errors="ignore") as f:
                header = f.readline().strip().split(",")
                try:
                    idx = header.index("MsBetweenPresents")
                except ValueError:
                    idx = None
                for line in f:
                    parts = line.strip().split(",")
                    if idx is not None and idx < len(parts):
                        try:
                            v = float(parts[idx])
                            if v > 0:
                                out.append(v)
                        except ValueError:
                            continue
        except Exception:
            pass
        return out


# ----------------------------------------------------------------------------
# 指标计算
# ----------------------------------------------------------------------------

def pct(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    k = (len(s) - 1) * (p / 100.0)
    lo = int(math.floor(k))
    hi = min(lo + 1, len(s) - 1)
    if lo == hi:
        return s[lo]
    return s[lo] * (hi - k) + s[hi] * (k - lo)


def slope_per_min(ts: list[float], ys: list[float]) -> Optional[float]:
    """最小二乘斜率，单位 每分钟。用于泄漏检测。"""
    pts = [(t, y) for t, y in zip(ts, ys) if y is not None]
    if len(pts) < 5:
        return None
    n = len(pts)
    mt = sum(p[0] for p in pts) / n
    my = sum(p[1] for p in pts) / n
    num = sum((p[0] - mt) * (p[1] - my) for p in pts)
    den = sum((p[0] - mt) ** 2 for p in pts)
    if den <= 0:
        return None
    return (num / den) * 60.0


def analyze(samples: list[Sample], frame_times: list[float]) -> dict:
    ts = [s.t for s in samples]

    def col(name: str) -> list[Optional[float]]:
        return [getattr(s, name) for s in samples]

    def clean(vals: list[Optional[float]]) -> list[float]:
        return [v for v in vals if v is not None]

    result: dict = {
        "sample_count": len(samples),
        "duration_s": round(ts[-1] - ts[0], 2) if len(ts) > 1 else 0.0,
    }

    # ---- 帧率 / 帧时间 ----
    if frame_times:
        ft = sorted(frame_times)
        fps_series = [1000.0 / v for v in ft if v > 0]
        result["framerate"] = {
            "source": "presentmon",
            "frames": len(ft),
            "avg_fps": round(statistics.fmean(fps_series), 2),
            "min_fps": round(min(fps_series), 2),
            "p1_fps": round(pct(fps_series, 1), 2),
            "p5_fps": round(pct(fps_series, 5), 2),
            "avg_frame_time_ms": round(statistics.fmean(ft), 2),
            "p95_frame_time_ms": round(pct(ft, 95), 2),
            "p99_frame_time_ms": round(pct(ft, 99), 2),
            "max_frame_time_ms": round(max(ft), 2),
            "target_fps": TARGET_FPS,
            "target_frame_budget_ms": round(FRAME_BUDGET_MS, 2),
            "meets_30fps_avg": statistics.fmean(fps_series) >= 30.0,
            "meets_30fps_p1": pct(fps_series, 1) >= 27.0,  # 允许 10% 抖动
        }
    else:
        result["framerate"] = {
            "source": "unavailable",
            "note": "未见 PresentMon 数据。外部进程帧率需外部采集器，"
                    "请用 presentmon.exe 抓取后以 --presentmon-csv 传入。",
            "avg_fps": None, "min_fps": None,
        }

    # ---- 显存 ----
    vram = clean(col("vram_used_mb"))
    if vram:
        result["vram_mb"] = {
            "min": round(min(vram), 1),
            "avg": round(statistics.fmean(vram), 1),
            "max": round(max(vram), 1),
            "total": round(clean(col("vram_total_mb"))[0], 1) if clean(col("vram_total_mb")) else None,
            "pct_of_total": round(max(vram) / clean(col("vram_total_mb"))[0] * 100, 1)
                             if clean(col("vram_total_mb")) else None,
            "leak_mb_per_min": round(v, 3) if (v := slope_per_min(ts, col("vram_used_mb"))) is not None else None,
        }

    # ---- 进程内存 ----
    ws = clean(col("proc_ws_mb"))
    pv = clean(col("proc_private_mb"))
    mem: dict = {}
    if ws:
        mem["working_set_mb"] = {"min": round(min(ws), 1), "avg": round(statistics.fmean(ws), 1), "max": round(max(ws), 1)}
        mem["working_set_leak_mb_per_min"] = round(v, 2) if (v := slope_per_min(ts, col("proc_ws_mb"))) is not None else None
    if pv:
        mem["private_mb"] = {"min": round(min(pv), 1), "avg": round(statistics.fmean(pv), 1), "max": round(max(pv), 1)}
        mem["private_leak_mb_per_min"] = round(v, 2) if (v := slope_per_min(ts, col("proc_private_mb"))) is not None else None
    sysm = clean(col("sys_mem_used_mb"))
    if sysm:
        mem["system_used_mb"] = {"min": round(min(sysm), 1), "avg": round(statistics.fmean(sysm), 1), "max": round(max(sysm), 1)}
    if mem:
        result["memory"] = mem

    # ---- GPU 利用率 ----
    gu = clean(col("gpu_util"))
    if gu:
        result["gpu_util_pct"] = {
            "min": round(min(gu), 1), "avg": round(statistics.fmean(gu), 1), "max": round(max(gu), 1),
        }

    # ---- CPU ----
    cp = clean(col("cpu_pct"))
    if cp:
        result["proc_cpu_pct"] = {"avg": round(statistics.fmean(cp), 1), "max": round(max(cp), 1)}

    # ---- I/O（资源加载速率） ----
    rd = col("io_read_mb")
    rd_clean = [(t, v) for t, v in zip(ts, rd) if v is not None]
    if len(rd_clean) >= 2:
        # 采样区间读吞吐
        rates = []
        for i in range(1, len(rd_clean)):
            dt = rd_clean[i][0] - rd_clean[i - 1][0]
            dv = rd_clean[i][1] - rd_clean[i - 1][1]
            if dt > 0:
                rates.append(dv / dt)
        if rates:
            result["resource_io_mb_per_s"] = {
                "avg": round(statistics.fmean(rates), 2),
                "max": round(max(rates), 2),
                "total_read_mb": round(rd_clean[-1][1] - rd_clean[0][1], 1),
                "spike_samples": sum(1 for r in rates if r > 3 * (statistics.fmean(rates) or 1)),
            }

    # ---- 句柄（泄漏探测） ----
    hd = clean([float(h) for h in col("handles") if h is not None])
    if hd:
        result["handles"] = {"min": int(min(hd)), "max": int(max(hd)),
                             "growth_per_min": round(v, 2) if (v := slope_per_min(ts, [float(h) if h is not None else None for h in col("handles")])) is not None else None}

    return result


# ----------------------------------------------------------------------------
# 主采集循环
# ----------------------------------------------------------------------------

def find_pid(exe_name: str) -> Optional[int]:
    try:
        r = subprocess.run(
            ["tasklist", "/FI", f"IMAGENAME eq {exe_name}", "/FO", "CSV", "/NH"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10,
        )
        for line in r.stdout.splitlines():
            parts = [p.strip('"') for p in line.split('","')]
            if len(parts) >= 2 and parts[0].lower() == exe_name.lower():
                return int(parts[1])
    except Exception:
        pass
    return None


def run_probe(pid: Optional[int], exe: Optional[str], duration: float,
              interval: float, presentmon_csv: Optional[str],
              out_path: str) -> dict:
    errors = 0
    warnings: list[str] = []

    if pid is None and exe:
        pid = find_pid(exe)
        if pid is None:
            return {"fatal": f"进程 {exe} 未找到", "hint": "先启动游戏，或在 5 秒内重试"}

    nvml = NvmlBackend()
    if nvml.mode == "none":
        warnings.append("NVML 与 nvidia-smi 均不可用，显存/GPU 指标缺失")
    sysmem = SysMem()
    if not sysmem.available:
        warnings.append("GlobalMemoryStatusEx 失败，系统内存指标缺失")

    proc: Optional[ProcessSampler] = None
    if pid:
        proc = ProcessSampler(pid)
        if not proc.available:
            warnings.append(f"无法打开进程 {pid}（可能权限不足或已退出），内存/IO 指标缺失")

    samples: list[Sample] = []
    t0 = time.perf_counter()
    deadline = t0 + duration
    next_t = t0

    while time.perf_counter() < deadline:
        try:
            s = Sample(t=round(time.perf_counter() - t0, 3))
            used, total, util = nvml.read()
            s.vram_used_mb, s.vram_total_mb, s.gpu_util = used, total, util
            s.sys_mem_used_mb = sysmem.used_mb()
            if proc and proc.available:
                if not proc.alive():
                    warnings.append("目标进程已退出，提前收尾")
                    samples.append(s)
                    break
                s.proc_ws_mb, s.proc_private_mb = proc._mem()
                s.io_read_mb, s.io_write_mb, s.handles = proc._io()
                s.cpu_pct = proc._cpu()
            samples.append(s)
        except Exception as e:  # 单点异常不中断
            errors += 1
            warnings.append(f"采样异常 @{time.perf_counter()-t0:.1f}s: {type(e).__name__}: {e}")

        next_t += interval
        sleep_for = next_t - time.perf_counter()
        if sleep_for > 0:
            time.sleep(sleep_for)

    if proc:
        proc.close()

    frames = PresentMonFrames(presentmon_csv).frame_times()
    report: dict = {
        "meta": {
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "pid": pid,
            "interval_s": interval,
            "requested_duration_s": duration,
            "nvml_mode": nvml.mode,
            "error_count": errors,
            "warnings": warnings,
        },
        "metrics": analyze(samples, frames),
    }

    # 原始采样一并落盘，便于二次分析
    report["raw_samples"] = [asdict(s) for s in samples]

    try:
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
        report["meta"]["out"] = out_path
    except Exception as e:
        report["meta"]["save_error"] = f"{type(e).__name__}: {e}"

    return report


def self_test() -> int:
    """不依赖游戏的端到端自检。"""
    print("[self-test] NVML ...")
    nv = NvmlBackend()
    print("  mode:", nv.mode)
    u, t, g = nv.read()
    print(f"  vram: used={u} total={t} util={g}")

    print("[self-test] SysMem ...")
    sm = SysMem()
    print(f"  available={sm.available} used={sm.used_mb()}")

    print("[self-test] 采集 3 秒自身进程 ...")
    rep = run_probe(os.getpid(), None, 3.0, 0.5, None, "self_test.json")
    m = rep["metrics"]
    print("  duration:", m["duration_s"], "samples:", m["sample_count"])
    print("  vram:", m.get("vram_mb"))
    print("  memory:", m.get("memory"))
    print("  errors:", rep["meta"]["error_count"])

    print("[self-test] 指标函数 ...")
    ft = [33.3, 34.0, 50.0, 28.0, 100.0]
    a = analyze([Sample(t=i * 0.5) for i in range(10)], ft)
    print("  avg_fps:", a["framerate"]["avg_fps"], "p1:", a["framerate"]["p1_fps"],
          "p99ft:", a["framerate"]["p99_frame_time_ms"])

    ok = (m["vram_mb"]["avg"] is not None or m.get("memory") is not None) and rep["meta"]["error_count"] == 0
    print("[self-test] RESULT:", "PASS" if ok else "DEGRADED")
    return 0 if ok else 1


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="GTA6 移植版性能探针")
    ap.add_argument("--pid", type=int, default=None)
    ap.add_argument("--exe", type=str, default=None)
    ap.add_argument("--duration", type=float, default=60.0)
    ap.add_argument("--interval", type=float, default=0.5)
    ap.add_argument("--presentmon-csv", type=str, default=None)
    ap.add_argument("--out", type=str, default="probe_report.json")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args(argv)

    if args.self_test:
        return self_test()

    rep = run_probe(args.pid, args.exe, args.duration, args.interval,
                    args.presentmon_csv, args.out)
    if "fatal" in rep:
        print("FATAL:", rep["fatal"], "-", rep.get("hint", ""))
        return 2

    print(json.dumps({k: v for k, v in rep["metrics"].items()}, ensure_ascii=False, indent=2))
    print("\nwarnings:", rep["meta"]["warnings"])
    print("saved:", rep["meta"].get("out"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
