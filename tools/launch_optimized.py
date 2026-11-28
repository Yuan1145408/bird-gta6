#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
launch_optimized.py — GTA6 移植版优化启动器
=========================================
功能
----
1. **进程优先级提升** —— 把游戏拉到 HIGH / REALTIME 优先级类，减少被调度器抢占。
2. **CPU 亲和性绑定** —— 14700KF 是 8P+12E 异构核，把游戏绑定到 P 核（物理核 0-15），
   避开 E 核的低 IPC 拖累帧时间。
3. **GPU 抢占清理** —— 启动前关掉 TranslucentTB / NVIDIA Overlay / EA Desktop 等占显存的
   后台进程（可配置白名单）。
4. **资源预热** —— 调用 asset_cache 的 prewarm 把 hot 级资源推进 OS 缓存。
5. **启动并挂接探针** —— 拉起游戏后自动跑 frame_probe 采集，输出报告。
6. **异常处理** —— 每个阶段独立 try/except，任何一步失败都继续下一步并记录。

用法
----
    python launch_optimized.py --dry-run                 # 只显示将做什么
    python launch_optimized.py                           # 完整流程
    python launch_optimized.py --no-kill --duration 120  # 不杀后台 + 采 2 分钟
    python launch_optimized.py --mode offline            # 跳过 DLSS 缓存预热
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

GAME_DIR = r"D:\gta6\GTA6\GTA6 Xbox本体\GTA6.Xbox.v1.0.2.1-CYBERLEEK"
GAME_EXE = "game_scarlett_master.exe"
LAUNCHER_DIR = r"D:\gta6\GTA6\移植启动器-11.27整合版\移植启动器-整合版"
TOOLS_DIR = r"D:\gta6\_tools"

# 14700KF: 8 个 P 核（16 逻辑）+ 12 个 E 核。只绑 P 核。
P_CORE_MASK = 0x0000FFFF        # 逻辑核 0-15

# 启动前建议终止的显存占用进程（不杀系统关键进程）
GPU_HOGS = [
    "TranslucentTB",
    "NVIDIA Overlay",
    "EADesktop",
    "EACefSubProcess",
    "EABackgroundService",
    "ArmouryCrate",
    "ArmouryCrate.Service",
    "ArmouryCrate.UserSessionHelper",
]

# 绝不终止的东西
PROTECTED = {
    "explorer", "dwm", "csrss", "winlogon", "services", "lsass", "smss",
    "wininit", "svchost", "System", "Registry", "python", "python3",
    "DeepSeek Harness", "WorkBuddy", "msedge", "msedgewebview2",
}


@dataclass
class StageResult:
    stage: str
    ok: bool
    detail: str = ""


@dataclass
class RunReport:
    started_at: str = ""
    mode: str = ""
    stages: list = field(default_factory=list)
    pid: Optional[int] = None
    probe_report: Optional[str] = None
    warnings: list = field(default_factory=list)

    def add(self, stage: str, ok: bool, detail: str = "") -> None:
        self.stages.append(StageResult(stage, ok, detail))


# ----------------------------------------------------------------------------
# Win32 封装
# ----------------------------------------------------------------------------

k32 = ctypes.WinDLL("kernel32", use_last_error=True)

PROCESS_SET_INFORMATION = 0x0200
PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_SET_QUOTA = 0x0100

PRIORITY_CLASS = {
    "idle": 0x00000040,
    "below_normal": 0x00004000,
    "normal": 0x00000020,
    "above_normal": 0x00008000,
    "high": 0x00000080,
    "realtime": 0x00000100,
}


def open_process(pid: int, access: int) -> Optional[int]:
    k32.OpenProcess.restype = wt.HANDLE
    h = k32.OpenProcess(access, False, pid)
    return h or None


def set_priority(pid: int, level: str) -> tuple[bool, str]:
    h = open_process(pid, PROCESS_SET_INFORMATION)
    if not h:
        return False, f"OpenProcess 失败 err={ctypes.get_last_error()}"
    try:
        cls = PRIORITY_CLASS[level]
        ok = bool(k32.SetPriorityClass(h, cls))
        return ok, ("ok" if ok else f"SetPriorityClass 失败 err={ctypes.get_last_error()}")
    finally:
        k32.CloseHandle(h)


def set_affinity(pid: int, mask: int) -> tuple[bool, str]:
    h = open_process(pid, PROCESS_SET_INFORMATION | PROCESS_QUERY_INFORMATION)
    if not h:
        return False, f"OpenProcess 失败 err={ctypes.get_last_error()}"
    try:
        old = ctypes.c_size_t(0)
        new = ctypes.c_size_t(mask)
        ok = bool(k32.SetProcessAffinityMask(h, new))
        if ok:
            k32.GetProcessAffinityMask(h, ctypes.byref(old), ctypes.byref(new))
            return True, f"mask=0x{new.value:04X}"
        return False, f"SetProcessAffinityMask 失败 err={ctypes.get_last_error()}"
    finally:
        k32.CloseHandle(h)


def set_io_priority(pid: int, level: int = 3) -> tuple[bool, str]:
    """IO 优先级 = High，让资源流式加载排在系统后台任务之前。"""
    h = open_process(pid, PROCESS_SET_INFORMATION)
    if not h:
        return False, "OpenProcess 失败"
    try:
        IoPriorityInformation = 33
        # PROCESS_INFORMATION_CLASS: 3 = ProcessIoPriority（值 + Index 各一）
        val = ctypes.c_int(level)
        ok = bool(k32.NtSetInformationProcess(h, 33, ctypes.byref(val), ctypes.sizeof(val)))
        return ok, ("ok" if ok else "NtSetInformationProcess 返回非零（可选功能）")
    except Exception as e:
        return False, f"跳过: {e}"
    finally:
        k32.CloseHandle(h)


def find_pid(exe: str) -> Optional[int]:
    try:
        r = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {exe}", "/FO", "CSV", "/NH"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10)
        for line in r.stdout.splitlines():
            parts = [p.strip('"') for p in line.split('","')]
            if len(parts) >= 2 and parts[0].lower() == exe.lower():
                return int(parts[1])
    except Exception:
        pass
    return None


def kill_gpu_hogs(report: RunReport, dry: bool) -> None:
    killed, skipped, failed = [], [], []
    try:
        r = subprocess.run(["tasklist", "/FO", "CSV", "/NH"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15)
        procs = {}
        for line in r.stdout.splitlines():
            parts = [p.strip('"') for p in line.split('","')]
            if len(parts) >= 2:
                try:
                    procs.setdefault(parts[0], []).append(int(parts[1]))
                except ValueError:
                    continue
    except Exception as e:
        report.add("kill_gpu_hogs", False, f"tasklist 失败: {e}")
        return

    for name in GPU_HOGS:
        if name in PROTECTED:
            skipped.append(name)
            continue
        pids = procs.get(name, [])
        if not pids:
            continue
        if dry:
            killed.append(f"{name}(dry:{len(pids)})")
            continue
        for pid in pids:
            try:
                subprocess.run(["taskkill", "/PID", str(pid), "/F"],
                               capture_output=True, timeout=10)
                killed.append(f"{name}:{pid}")
            except Exception:
                failed.append(f"{name}:{pid}")

    detail = f"终止 {len(killed)} 个占卡进程"
    if skipped:
        detail += f"；保护跳过 {skipped}"
    if failed:
        detail += f"；失败 {failed}"
    report.add("kill_gpu_hogs", True, detail)


def prewarm_assets(report: RunReport, budget_gb: float) -> None:
    try:
        sys.path.insert(0, TOOLS_DIR)
        import asset_cache  # noqa: F401
        cmd = [sys.executable, os.path.join(TOOLS_DIR, "asset_cache.py"),
               "warm", "--root", GAME_DIR, "--profile", "hot",
               "--budget-gb", str(budget_gb)]
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
        if r.returncode == 0:
            tail = r.stdout.strip().splitlines()[-8:]
            report.add("prewarm", True, " | ".join(tail)[:400])
        else:
            report.add("prewarm", False, r.stderr.strip()[:300])
    except Exception as e:
        report.add("prewarm", False, f"{type(e).__name__}: {e}")


def launch_game(report: RunReport, mode: str, dry: bool) -> Optional[int]:
    exe_path = os.path.join(GAME_DIR, GAME_EXE)
    if not os.path.exists(exe_path):
        report.add("launch", False, f"找不到 {exe_path}")
        return None
    if dry:
        report.add("launch", True, f"[dry-run] 将启动 {exe_path}")
        return None
    try:
        # 工作目录必须是游戏根目录，否则找不到 rpf
        p = subprocess.Popen([exe_path], cwd=GAME_DIR,
                             creationflags=0x00000008)  # DETACHED_PROCESS
        report.add("launch", True, f"Popen pid={p.pid} mode={mode}")
        return p.pid
    except Exception as e:
        report.add("launch", False, f"{type(e).__name__}: {e}")
        return None


def apply_tuning(pid: int, report: RunReport, priority: str,
                 pin_pcores: bool) -> None:
    ok, msg = set_priority(pid, priority)
    report.add("priority", ok, f"{priority}: {msg}")

    if pin_pcores:
        ok2, msg2 = set_affinity(pid, P_CORE_MASK)
        report.add("affinity_pcore", ok2, msg2)
        if not ok2:
            # 回退：绑全部 28 逻辑核
            ok3, msg3 = set_affinity(pid, (1 << 28) - 1)
            report.add("affinity_fallback", ok3, msg3)

    ok4, msg4 = set_io_priority(pid, 3)
    report.add("io_priority", ok4, msg4)


def run_probe(pid: int, duration: float, out: str, report: RunReport) -> None:
    try:
        cmd = [sys.executable, os.path.join(TOOLS_DIR, "frame_probe.py"),
               "--pid", str(pid), "--duration", str(duration),
               "--interval", "0.5", "--out", out]
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=duration + 120)
        report.probe_report = out
        ok = r.returncode == 0
        report.add("probe", ok, (r.stdout.strip().splitlines() or [""])[-1][:300])
    except Exception as e:
        report.add("probe", False, f"{type(e).__name__}: {e}")


def wait_for_process(exe: str, timeout_s: float = 120.0) -> Optional[int]:
    t0 = time.time()
    while time.time() - t0 < timeout_s:
        pid = find_pid(exe)
        if pid:
            return pid
        time.sleep(2)
    return None


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="GTA6 移植版优化启动器")
    ap.add_argument("--mode", choices=["offline", "dlss", "dlss-fg2"], default="dlss-fg2")
    ap.add_argument("--priority", choices=list(PRIORITY_CLASS), default="high")
    ap.add_argument("--no-pin", action="store_true", help="不绑定 P 核")
    ap.add_argument("--no-kill", action="store_true", help="不清理占卡进程")
    ap.add_argument("--warm-gb", type=float, default=1.5)
    ap.add_argument("--duration", type=float, default=60.0)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--out", default=r"D:\gta6\_reports\launch_report.json")
    args = ap.parse_args(argv)

    rep = RunReport(started_at=time.strftime("%Y-%m-%dT%H:%M:%S"), mode=args.mode)

    # 阶段 1：环境自检
    issues = []
    if not os.path.exists(os.path.join(GAME_DIR, GAME_EXE)):
        issues.append("游戏主程序缺失")
    if not os.path.exists(os.path.join(LAUNCHER_DIR, "移植启动器.exe")):
        rep.warnings.append("启动器缺失（不影响直接拉起 exe）")
    rep.add("env_check", not issues, "; ".join(issues) or "OK")

    # 阶段 2：清理占卡进程
    if not args.no_kill:
        kill_gpu_hogs(rep, args.dry_run)

    # 阶段 3：资源预热
    prewarm_assets(rep, args.warm_gb)

    # 阶段 4：启动
    pid = launch_game(rep, args.mode, args.dry_run)

    # 阶段 5：等进程起来并调优
    if args.dry_run:
        rep.add("wait_process", True, "[dry-run] 跳过")
    else:
        real_pid = pid or wait_for_process(GAME_EXE, 180)
        if real_pid:
            rep.pid = real_pid
            # 给引擎 5 秒完成 DXGI 初始化再改优先级
            time.sleep(5)
            apply_tuning(real_pid, rep, args.priority, not args.no_pin)
        else:
            rep.add("wait_process", False, "180 秒内未检测到游戏进程")

    # 阶段 6：采集
    if rep.pid and not args.dry_run and args.duration > 0:
        run_probe(rep.pid, args.duration, args.out.replace(".json", "_probe.json"), rep)

    # 落盘
    try:
        os.makedirs(os.path.dirname(args.out), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump({
                "meta": asdict(rep)["started_at"], "mode": rep.mode, "pid": rep.pid,
                "stages": [asdict(s) for s in rep.stages],
                "warnings": rep.warnings, "probe_report": rep.probe_report,
            }, f, ensure_ascii=False, indent=2)
        print("report ->", args.out)
    except Exception as e:
        print("报告写入失败:", e)

    print("\n=== 阶段结果 ===")
    for s in rep.stages:
        print(f" [{'OK ' if s.ok else 'FAIL'}] {s.stage:16s} {s.detail}")
    if rep.warnings:
        print("\nwarnings:", rep.warnings)

    return 0 if all(s.ok for s in rep.stages if s.stage in ("env_check", "launch")) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
