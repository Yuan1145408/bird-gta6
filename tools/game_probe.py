#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
game_probe.py — 只测游戏真实窗口的帧率
====================================
修正之前的错误：之前枚举窗口时抓到过任何标题含 "fps" 的窗口，
可能是别的程序。现在强制只认 victory.exe / game_scarlett_master.exe
所属的窗口。

用法：
    python game_probe.py --duration 300
"""

import argparse
import ctypes
import ctypes.wintypes as wt
from ctypes import byref
import json
import os
import re
import subprocess
import sys
import time

user32 = ctypes.windll.user32

GAME_PROCS = {"victory.exe", "game_scarlett_master.exe", "victory", "game_scarlett_master"}


def pid_map():
    m = {}
    try:
        r = subprocess.run(["tasklist", "/FO", "CSV", "/NH"],
                           capture_output=True, encoding="utf-8", errors="replace", timeout=20)
        for line in r.stdout.splitlines():
            p = [x.strip('"') for x in line.split('","')]
            if len(p) >= 2:
                try:
                    m[int(p[1])] = p[0]
                except ValueError:
                    pass
    except Exception:
        pass
    return m


def enum_windows():
    wins = []
    WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

    def cb(hwnd, lparam):
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            n = user32.GetWindowTextLengthW(hwnd)
            title = ""
            if n > 0:
                buf = ctypes.create_unicode_buffer(n + 1)
                user32.GetWindowTextW(hwnd, buf, n + 1)
                title = buf.value
            cb2 = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, cb2, 256)
            r = wt.RECT()
            user32.GetWindowRect(hwnd, byref(r))
            pid = wt.DWORD()
            user32.GetWindowThreadProcessId(hwnd, byref(pid))
            w, h = r.right - r.left, r.bottom - r.top
            if w > 320 and h > 240:
                wins.append({"hwnd": hwnd, "title": title, "class": cb2.value,
                             "w": w, "h": h, "pid": pid.value})
        except Exception:
            pass
        return True

    user32.EnumWindows(WNDENUMPROC(cb), 0)
    return wins


def parse_fps(title):
    m = re.search(r'([\d.]+)\s*fps', title, re.I)
    ms = re.search(r'([\d.]+)\s*ms/frame', title, re.I)
    if m:
        return float(m.group(1)), (float(ms.group(1)) if ms else None)
    return None, None


def get_game_window():
    """只返回游戏进程的窗口。"""
    pm = pid_map()
    wins = enum_windows()
    out = []
    for w in wins:
        pname = pm.get(w["pid"], "").lower()
        if pname in GAME_PROCS:
            fps, ms = parse_fps(w["title"])
            w["proc"] = pname
            w["fps"] = fps
            w["ms"] = ms
            out.append(w)
    return out


def gpu():
    try:
        r = subprocess.run(["nvidia-smi",
            "--query-gpu=utilization.gpu,memory.used,memory.free,clocks.current.graphics,power.draw",
            "--format=csv,noheader,nounits"],
            capture_output=True, encoding="utf-8", errors="replace", timeout=10)
        if r.returncode == 0 and r.stdout.strip():
            return [x.strip() for x in r.stdout.strip().split(",")]
    except Exception:
        pass
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--duration", type=float, default=300.0)
    ap.add_argument("--interval", type=float, default=2.0)
    ap.add_argument("--out", default=r"D:\gta6\_reports\game_probe.json")
    args = ap.parse_args()

    print("=" * 84)
    print("  游戏真实窗口帧率监测（只认 victory.exe / game_scarlett_master.exe）")
    print("=" * 84)

    gw = get_game_window()
    if not gw:
        print("\n  [X] 没有找到游戏窗口。")
        print("      请先启动游戏，再运行本脚本。")
        print("\n      启动命令:")
        print(r"        python D:\gta6\_tools\start_game.py 05 series-s")
        return 2

    print(f"\n  [OK] 找到 {len(gw)} 个游戏窗口:")
    for w in gw:
        print(f"    {w['proc']:<26} {w['w']}x{w['h']}  class={w['class'][:26]}")
        print(f"    title = {w['title'][:80]!r}")
        if w["fps"] is not None:
            print(f"    >>> 窗口内置 FPS 显示: {w['fps']:.0f} fps")
        else:
            print(f"    >>> 窗口标题不含 FPS，需外部测量")

    target = gw[0]
    print(f"\n  监测目标: {target['proc']}")
    print(f"\n  {'时间':>6} {'FPS':>6} {'帧时间':>9} {'GPU%':>6} {'显存MB':>9} {'阶段':<12}")
    print("  " + "-" * 58)

    samples = []
    t0 = time.time()
    last_title = ""

    while time.time() - t0 < args.duration:
        gw = get_game_window()
        g = gpu()
        t = time.time() - t0

        if not gw:
            print(f"  {t:>6.0f}   游戏进程已退出")
            break

        w = gw[0]
        fps, ms = w["fps"], w["ms"]
        # 标题变化说明切换了场景
        stage = "场景切换" if w["title"] != last_title else ""
        last_title = w["title"]

        if g:
            used = float(g[1])
            phase = "高显存" if used > 6500 else ("正常" if used < 4000 else "中")
        else:
            used, phase = 0.0, "?"

        if fps is not None:
            samples.append({"t": round(t, 1), "fps": fps, "ms": ms,
                            "gpu": float(g[0]) if g else None,
                            "used": used, "phase": phase})

        print(f"  {t:>6.0f} {(f'{fps:.0f}' if fps is not None else '---'):>6} "
              f"{(f'{ms:.0f}' if ms else '---'):>9} "
              f"{(g[0] if g else '---'):>6} {used:>9.0f} {phase:<12} {stage}")

        time.sleep(args.interval)

    print()
    print("=" * 84)
    if samples:
        fps = [s["fps"] for s in samples]
        print(f"  样本数     : {len(samples)}")
        print(f"  FPS 平均   : {sum(fps)/len(fps):.1f}")
        print(f"  FPS 中位数 : {sorted(fps)[len(fps)//2]:.0f}")
        print(f"  FPS 最低   : {min(fps):.0f}")
        print(f"  FPS 最高   : {max(fps):.0f}")

        # 分阶段统计
        high = [s["fps"] for s in samples if s["used"] > 6500]
        mid = [s["fps"] for s in samples if 4000 <= s["used"] <= 6500]
        low = [s["fps"] for s in samples if s["used"] < 4000]
        print(f"\n  按显存分段:")
        if low:
            print(f"    显存<4000MB : n={len(low):<3} FPS平均 {sum(low)/len(low):.1f}")
        if mid:
            print(f"    4000-6500MB : n={len(mid):<3} FPS平均 {sum(mid)/len(mid):.1f}")
        if high:
            print(f"    显存>6500MB : n={len(high):<3} FPS平均 {sum(high)/len(high):.1f}")

        try:
            os.makedirs(os.path.dirname(args.out), exist_ok=True)
            with open(args.out, "w", encoding="utf-8") as f:
                json.dump({"samples": samples}, f, ensure_ascii=False, indent=2)
            print(f"\n  报告 -> {args.out}")
        except Exception as e:
            print(f"  保存失败: {e}")
    print("=" * 84)
    return 0


if __name__ == "__main__":
    sys.exit(main())
