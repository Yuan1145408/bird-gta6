#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
run_game.py — GTA6 移植版终极启动器 v2
=====================================
针对「victory.exe 申请 20GB 私有内存、物理只驻留 5GB、
每秒缺页 16 万次、CPU 被换页吃满」的问题，做启动时全套治理。

执行链
------
1. 环境预检（进程/服务/页面文件/分辨率）
2. 清理占卡与占内存的后台进程
3. 预热热资源进 OS 缓存
4. 启动 victory.exe（直接跑，绕过启动器 UI）
5. 等待进程出现后立即：
   - 锁定工作集 [2GB, 11GB]（防止被系统无限回收）
   - 优先级 HIGH
   - CPU 亲和性绑 P 核（逻辑核 0-15）
6. 守望模式：工作集被压缩就重新锁定，同时持续记录
7. 输出完整报告

用法
----
    python run_game.py --project 05 --preset series-s --duration 180
    python run_game.py --project 13 --preset series-s --dry-run
    python run_game.py --sample-only      # 只采样当前状态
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
from dataclasses import dataclass, field, asdict

MB = 1024 * 1024
GB = 1024 * MB

GAME_ROOT = r"D:\gta6\GTA6\GTA6 Xbox本体\GTA6.Xbox.v1.0.2.1-CYBERLEEK"
GAME_EXE = os.path.join(GAME_ROOT, "game_scarlett_master.exe")
XDGAME = r"D:\gta6\GTA6\移植启动器-11.27整合版\移植启动器-整合版\XDGAME"
TOOLS = r"D:\gta6\_tools"

PROJECTS = {
    "01": "01-victory-unified",
    "02": "02-victory-fork-4aa6e8c",
    "03": "03-AnyXboxX-b62053f",
    "04": "04-victory-amd-003beef",
    "05": "05-VI-BR-PORT-da55992",
    "06": "06-xcl-06c9f55",
    "07": "07-VIctory-7900XTX-014d52d",
    "08": "08-victory-8gb-484e88e",
    "09": "09-VIctory-Belobug-AMD-4eb6cfd",
    "10": "10-native-engine-e062a82",
    "11": "11-Vice-Tay-1eab36a",
    "12": "12-VIctory-RDNA-2c5a395",
    "13": "13-VIctory-NVIDIA-48ad785",
}

CONSOLE_PRESETS = {
    "series-s": "--console series-s",
    "series-x": "--console series-x",
    "series-s-1080p": "--console series-s-1080p",
    "series-x-1440p": "--console series-x-1440p",
}

# 16GB 物理内存 -> 游戏工作集上限 11GB，下限 2GB
WS_MIN_MB = 2048
WS_MAX_MB = 11264

# P 核掩码（14700KF: 8P = 逻辑核 0-15）
P_CORE_MASK = 0x0000FFFF

# 启动前清理：占显存或占内存但用户不需要的
CLEANUP = [
    "TranslucentTB",
    "EADesktop",
    "EACefSubProcess",
    "EABackgroundService",
    "ArmouryCrate",
    "ArmouryCrate.Service",
    "ArmouryCrate.UserSessionHelper",
    "NVIDIA Overlay",
]

PROTECTED = {
    "explorer", "dwm", "csrss", "winlogon", "services", "lsass", "smss",
    "wininit", "svchost", "System", "Registry", "python", "python3",
    "DeepSeek Harness", "WorkBuddy", "msedge", "msedgewebview2",
    "conhost", "TextInputHost", "SearchHost",
}

k32 = ctypes.WinDLL("kernel32", use_last_error=True)


@dataclass
class Report:
    started_at: str = ""
    project: str = ""
    preset: str = ""
    pid: int | None = None
    stages: list = field(default_factory=list)
    timeline: list = field(default_factory=list)
    warnings: list = field(default_factory=list)

    def add(self, stage, ok, detail=""):
        self.stages.append({"stage": stage, "ok": bool(ok), "detail": str(detail)})
        tag = "OK  " if ok else "FAIL"
        print(f"  [{tag}] {stage:20s} {detail}")


# ---------------------------------------------------------------------------
# Win32
# ---------------------------------------------------------------------------

PRIORITY = {"idle": 0x40, "below": 0x4000, "normal": 0x20,
            "above_normal": 0x8000, "high": 0x80, "realtime": 0x100}


def open_proc(pid, access):
    k32.OpenProcess.restype = wt.HANDLE
    h = k32.OpenProcess(access, False, pid)
    return h or None


def set_ws(pid, lo_mb, hi_mb):
    h = open_proc(pid, 0x0100 | 0x0400)
    if not h:
        return False, f"OpenProcess err={ctypes.get_last_error()}"
    try:
        lo = ctypes.c_size_t(int(lo_mb * MB))
        hi = ctypes.c_size_t(int(hi_mb * MB))
        ok = bool(k32.SetProcessWorkingSetSize(h, lo, hi))
        return ok, ("ok" if ok else f"err={ctypes.get_last_error()}")
    finally:
        k32.CloseHandle(h)


def set_prio(pid, level="high"):
    h = open_proc(pid, 0x0200)
    if not h:
        return False, "OpenProcess 失败"
    try:
        ok = bool(k32.SetPriorityClass(h, PRIORITY[level]))
        return ok, ("ok" if ok else f"err={ctypes.get_last_error()}")
    finally:
        k32.CloseHandle(h)


def set_aff(pid, mask):
    h = open_proc(pid, 0x0200 | 0x0400)
    if not h:
        return False, "OpenProcess 失败"
    try:
        ok = bool(k32.SetProcessAffinityMask(h, ctypes.c_size_t(mask)))
        return ok, ("ok" if ok else f"err={ctypes.get_last_error()}")
    finally:
        k32.CloseHandle(h)


def find_victory():
    r = subprocess.run(["tasklist", "/FI", "IMAGENAME eq victory.exe", "/FO", "CSV", "/NH"],
                       capture_output=True, encoding="utf-8", errors="replace", timeout=15)
    for line in r.stdout.splitlines():
        p = [x.strip('"') for x in line.split('","')]
        if len(p) >= 2 and p[0].lower() == "victory.exe":
            try:
                return int(p[1])
            except ValueError:
                pass
    return None


class PMC(ctypes.Structure):
    _fields_ = [
        ("cb", wt.DWORD), ("PageFaultCount", wt.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
        ("PrivateUsage", ctypes.c_size_t),
    ]


psapi = ctypes.WinDLL("psapi", use_last_error=True)


def mem(pid):
    h = open_proc(pid, 0x0400 | 0x0100)
    if not h:
        return None
    try:
        c = PMC(); c.cb = ctypes.sizeof(c)
        if not psapi.GetProcessMemoryInfo(h, ctypes.byref(c), ctypes.sizeof(c)):
            return None
        return {
            "ws_mb": round(c.WorkingSetSize / MB, 0),
            "priv_mb": round(c.PrivateUsage / MB, 0),
            "pf": c.PageFaultCount,
        }
    finally:
        k32.CloseHandle(h)


def sys_mem():
    class MSE(ctypes.Structure):
        _fields_ = [("dwLength", wt.DWORD), ("dwMemoryLoad", wt.DWORD),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
    s = MSE(); s.dwLength = ctypes.sizeof(s)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s))
    return {
        "free_mb": round(s.ullAvailPhys / MB, 0),
        "total_mb": round(s.ullTotalPhys / MB, 0),
        "commit_limit_gb": round(s.ullTotalPageFile / GB, 2),
    }


def gpu():
    r = subprocess.run(
        ["nvidia-smi", "--query-gpu=memory.used,memory.free,utilization.gpu,clocks.current.graphics,pstate",
         "--format=csv,noheader,nounits"],
        capture_output=True, encoding="utf-8", errors="replace", timeout=15)
    if r.returncode == 0 and r.stdout.strip():
        p = [x.strip() for x in r.stdout.strip().split(",")]
        if len(p) >= 5:
            return {"vram_used_mb": float(p[0]), "vram_free_mb": float(p[1]),
                    "gpu_util": float(p[2]), "clock": float(p[3]), "pstate": p[4]}
    return {}


# ---------------------------------------------------------------------------
# 阶段
# ---------------------------------------------------------------------------

def precheck(rep):
    ok = os.path.exists(GAME_EXE)
    rep.add("game_exe", ok, GAME_EXE if ok else "主程序不存在")

    sm = sys_mem()
    rep.add("system_mem", True,
            f"空闲 {sm['free_mb']}/16384 MB, 提交上限 {sm['commit_limit_gb']} GB")
    if sm["commit_limit_gb"] < 80:
        rep.warnings.append(f"提交上限仅 {sm['commit_limit_gb']}GB，页面文件可能未生效")

    g = gpu()
    if g:
        rep.add("gpu", True, f"显存 {g['vram_used_mb']:.0f}MB 已用, {g['pstate']}")
    return sm


def cleanup(rep, dry):
    killed = []
    r = subprocess.run(["tasklist", "/FO", "CSV", "/NH"],
                       capture_output=True, encoding="utf-8", errors="replace", timeout=20)
    table = {}
    for line in r.stdout.splitlines():
        p = [x.strip('"') for x in line.split('","')]
        if len(p) >= 2:
            try:
                table.setdefault(p[0], []).append(int(p[1]))
            except ValueError:
                pass
    for name in CLEANUP:
        if name.lower() in {x.lower() for x in PROTECTED}:
            continue
        for pid in table.get(name, []):
            if dry:
                killed.append(f"{name}(dry)")
            else:
                subprocess.run(["taskkill", "/PID", str(pid), "/F"],
                               capture_output=True, timeout=10)
                killed.append(f"{name}:{pid}")
    rep.add("cleanup", True, f"清理 {len(killed)} 个: {', '.join(killed[:8])}" if killed else "无需清理")


def prewarm(rep):
    try:
        cmd = [sys.executable, os.path.join(TOOLS, "asset_cache.py"),
               "warm", "--profile", "hot", "--budget-gb", "1.5"]
        r = subprocess.run(cmd, capture_output=True, encoding="utf-8",
                           errors="replace", timeout=600)
        ok = r.returncode == 0
        tail = (r.stdout or "").strip().splitlines()[-3:]
        rep.add("prewarm", ok, " | ".join(tail)[:200])
    except Exception as e:
        rep.add("prewarm", False, f"{type(e).__name__}: {e}")


ENV_STORE = os.path.join(TOOLS, "victory_env.json")


def load_victory_env():
    """读取 victory_env_tune.py 保存的当前档位环境变量。"""
    try:
        with open(ENV_STORE, "r", encoding="utf-8") as f:
            data = json.load(f)
        cur = data.get("current")
        if not cur:
            return {}, None
        return dict(data.get("profiles", {}).get(cur, {})), cur
    except (FileNotFoundError, json.JSONDecodeError):
        return {}, None
    except Exception:
        return {}, None


def launch(rep, project, preset, dry):
    d = PROJECTS.get(project)
    if not d:
        rep.add("launch", False, f"未知项目 {project}")
        return None
    exe = os.path.join(XDGAME, d, "victory.exe")
    if not os.path.exists(exe):
        rep.add("launch", False, f"找不到 {exe}")
        return None
    console = CONSOLE_PRESETS.get(preset, f"--console {preset}")
    args = [exe, "run", GAME_EXE, "--execute"] + console.split()

    env_extra, profile = load_victory_env()
    if env_extra:
        rep.add("env_inject", True, f"档位 '{profile}'，{len(env_extra)} 个 VICTORY_* 变量")
    else:
        rep.add("env_inject", True, "无环境变量档位（使用移植器默认值）")

    if dry:
        rep.add("launch", True, "[dry] " + " ".join(a if " " not in a else f'"{a}"' for a in args))
        return None
    try:
        env = os.environ.copy()
        env.update(env_extra)
        p = subprocess.Popen(args, cwd=os.path.dirname(exe), env=env,
                             creationflags=0x00000008)
        rep.add("launch", True, f"PID {p.pid}  {console}")
        return p.pid
    except Exception as e:
        rep.add("launch", False, f"{type(e).__name__}: {e}")
        return None


def tune_process(rep, pid):
    ok, m = set_ws(pid, WS_MIN_MB, WS_MAX_MB)
    rep.add("workset_lock", ok, f"[{WS_MIN_MB},{WS_MAX_MB}]MB {m}")
    ok, m = set_prio(pid, "high")
    rep.add("priority", ok, m)
    ok, m = set_aff(pid, P_CORE_MASK)
    rep.add("affinity_pcore", ok, f"0x{P_CORE_MASK:04X} {m}")


def monitor(rep, pid, duration, interval=5.0):
    print(f"\n[监控 {duration:.0f}s] 每 {interval:.0f}s 采样 ...")
    print(f"  {'t':>5} {'WS_MB':>8} {'Priv_MB':>9} {'GPU%':>6} {'VRAM':>7} {'Free_MB':>9} {'PF':>10}")
    t0 = time.time()
    fixes = 0
    while time.time() - t0 < duration:
        m = mem(pid)
        g = gpu()
        s = sys_mem()
        if m:
            row = {
                "t": round(time.time() - t0, 1),
                "ws_mb": m["ws_mb"], "priv_mb": m["priv_mb"],
                "gpu_util": g.get("gpu_util"),
                "vram_used_mb": g.get("vram_used_mb"),
                "free_mb": s["free_mb"],
                "page_faults": m["pf"],
            }
            rep.timeline.append(row)
            print(f"  {row['t']:>5.0f} {row['ws_mb']:>8.0f} {row['priv_mb']:>9.0f} "
                  f"{str(row['gpu_util']):>6} {str(row['vram_used_mb']):>7} "
                  f"{row['free_mb']:>9.0f} {row['page_faults']:>10}")
            if row["ws_mb"] < 3072:
                ok, _ = set_ws(pid, WS_MIN_MB, WS_MAX_MB)
                if ok:
                    fixes += 1
                    print(f"         -> 工作集被压缩，已重新锁定 (#{fixes})")
        else:
            print(f"  {time.time()-t0:>5.0f}  进程已退出")
            break
        time.sleep(interval)

    # 汇总
    if rep.timeline:
        rows = rep.timeline
        def avg(k):
            v = [r[k] for r in rows if r.get(k) is not None]
            return round(sum(v) / len(v), 1) if v else None
        def mx(k):
            v = [r[k] for r in rows if r.get(k) is not None]
            return round(max(v), 1) if v else None

        summary = {
            "samples": len(rows),
            "gpu_util_avg": avg("gpu_util"),
            "gpu_util_max": mx("gpu_util"),
            "ws_avg_mb": avg("ws_mb"),
            "priv_avg_mb": avg("priv_mb"),
            "vram_avg_mb": avg("vram_used_mb"),
            "free_avg_mb": avg("free_mb"),
            "refixes": fixes,
        }
        print("\n=== 监控汇总 ===")
        for k, v in summary.items():
            print(f"  {k:16s}: {v}")

        gu = summary["gpu_util_avg"] or 0
        if gu >= 60:
            print(f"\n  判定: [GPU_BOUND] GPU 利用率 {gu}% —— 达到正常工作状态")
        elif gu >= 25:
            print(f"\n  判定: [MIXED] GPU 利用率 {gu}% —— 部分工作，仍有瓶颈")
        else:
            print(f"\n  判定: [STARVED] GPU 利用率 {gu}% —— GPU 仍在等待")
        rep.timeline = rows


def main(argv):
    ap = argparse.ArgumentParser(description="GTA6 终极启动器 v2")
    ap.add_argument("--project", default="05")
    ap.add_argument("--preset", default="series-s")
    ap.add_argument("--duration", type=float, default=180.0)
    ap.add_argument("--interval", type=float, default=5.0)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-cleanup", action="store_true")
    ap.add_argument("--out", default=r"D:\gta6\_reports\run_game.json")
    args = ap.parse_args(argv)

    rep = Report(started_at=time.strftime("%Y-%m-%dT%H:%M:%S"),
                 project=args.project, preset=args.preset)

    print("=" * 68)
    print(f"  GTA6 终极启动器 v2  |  项目 {args.project}  |  预设 {args.preset}")
    print("=" * 68)

    print("\n[阶段 1] 环境预检")
    precheck(rep)

    print("\n[阶段 2] 清理后台")
    if args.no_cleanup:
        rep.add("cleanup", True, "已跳过 (--no-cleanup)")
    else:
        cleanup(rep, args.dry_run)

    print("\n[阶段 3] 资源预热")
    if args.dry_run:
        rep.add("prewarm", True, "[dry] 跳过")
    else:
        prewarm(rep)

    print("\n[阶段 4] 启动")
    pid = launch(rep, args.project, args.preset, args.dry_run)
    if args.dry_run:
        print("\n[dry-run] 结束")
        return 0

    print("\n[阶段 5] 等待进程并调优")
    target = None
    deadline = time.time() + 120
    while time.time() < deadline:
        target = find_victory()
        if target:
            break
        time.sleep(2)
    if not target:
        rep.add("wait", False, "120 秒内未检测到 victory.exe")
    else:
        rep.pid = target
        rep.add("wait", True, f"PID {target}")
        time.sleep(4)
        tune_process(rep, target)

        print("\n[阶段 6] 运行监控")
        monitor(rep, target, args.duration, args.interval)

    try:
        os.makedirs(os.path.dirname(args.out), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(asdict(rep), f, ensure_ascii=False, indent=2)
        print(f"\n报告 -> {args.out}")
    except Exception as e:
        print("报告写入失败:", e)

    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
