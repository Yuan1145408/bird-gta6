#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
clean_test.py — 纯净对照测试
============================
完全复现「用户手动点启动器」的行为，不加任何优化：
  - 不注入环境变量
  - 不改工作集
  - 不改优先级
  - 不绑亲和性
  - 只观察

目的：确认在「无任何干预」下进程能活多久、GPU 能否起来。
这是排除法：如果纯净启动也 5 秒退出，说明问题不在我的工具。
"""

import argparse
import json
import os
import subprocess
import sys
import time

GAME_EXE = r"D:\gta6\GTA6\GTA6 Xbox本体\GTA6.Xbox.v1.0.2.1-CYBERLEEK\game_scarlett_master.exe"
XDGAME = r"D:\gta6\GTA6\移植启动器-11.27整合版\移植启动器-整合版\XDGAME"

PROJECTS = {
    "01": "01-victory-unified", "02": "02-victory-fork-4aa6e8c",
    "03": "03-AnyXboxX-b62053f", "04": "04-victory-amd-003beef",
    "05": "05-VI-BR-PORT-da55992", "06": "06-xcl-06c9f55",
    "07": "07-VIctory-7900XTX-014d52d", "08": "08-victory-8gb-484e88e",
    "09": "09-VIctory-Belobug-AMD-4eb6cfd", "10": "10-native-engine-e062a82",
    "11": "11-Vice-Tay-1eab36a", "12": "12-VIctory-RDNA-2c5a395",
    "13": "13-VIctory-NVIDIA-48ad785",
}


def gpu():
    r = subprocess.run(
        ["nvidia-smi", "--query-gpu=memory.used,utilization.gpu,clocks.current.graphics,pstate",
         "--format=csv,noheader,nounits"],
        capture_output=True, encoding="utf-8", errors="replace", timeout=15)
    if r.returncode == 0 and r.stdout.strip():
        p = [x.strip() for x in r.stdout.strip().split(",")]
        if len(p) >= 4:
            return {"vram": float(p[0]), "util": float(p[1]),
                    "clock": float(p[2]), "pstate": p[3]}
    return {}


def proc_info(name):
    r = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {name}", "/FO", "CSV", "/NH"],
                       capture_output=True, encoding="utf-8", errors="replace", timeout=15)
    for line in r.stdout.splitlines():
        p = [x.strip('"') for x in line.split('","')]
        if len(p) >= 5 and p[0].lower() == name.lower():
            return {"pid": p[1], "mem": p[4]}
    return None


def sysmem():
    class MSE(__import__("ctypes").Structure):
        _fields_ = [("dwLength", __import__("ctypes").wintypes.DWORD),
                    ("dwMemoryLoad", __import__("ctypes").wintypes.DWORD),
                    ("ullTotalPhys", __import__("ctypes").c_ulonglong),
                    ("ullAvailPhys", __import__("ctypes").c_ulonglong),
                    ("ullTotalPageFile", __import__("ctypes").c_ulonglong),
                    ("ullAvailPageFile", __import__("ctypes").c_ulonglong),
                    ("ullTotalVirtual", __import__("ctypes").c_ulonglong),
                    ("ullAvailVirtual", __import__("ctypes").c_ulonglong),
                    ("ullAvailExtendedVirtual", __import__("ctypes").c_ulonglong)]
    import ctypes
    s = MSE(); s.dwLength = ctypes.sizeof(s)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s))
    return round(s.ullAvailPhys / (1024 * 1024), 0)


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", default="05")
    ap.add_argument("--preset", default="series-s")
    ap.add_argument("--duration", type=float, default=120.0)
    ap.add_argument("--out", default=r"D:\gta6\_reports\clean_test.json")
    args = ap.parse_args(argv)

    d = PROJECTS.get(args.project)
    if not d:
        print(f"未知项目 {args.project}")
        return 2
    exe = os.path.join(XDGAME, d, "victory.exe")
    if not os.path.exists(exe):
        print(f"找不到 {exe}")
        return 2

    print("=" * 70)
    print("  纯净对照测试（无任何优化干预）")
    print("=" * 70)
    print(f"  项目  : {d}")
    print(f"  预设  : {args.preset}")
    print(f"  时长  : {args.duration}s")
    print()

    # 完全干净的环境：不注入任何 VICTORY_*
    env = {k: v for k, v in os.environ.items() if not k.startswith("VICTORY_")}
    print(f"  注入的 VICTORY_* 变量: {sum(1 for k in env if k.startswith('VICTORY_'))} (应为 0)")

    args_list = [exe, "run", GAME_EXE, "--execute", "--console", args.preset]
    print(f"  命令  : {' '.join(args_list[:3])} ... --console {args.preset}\n")

    try:
        p = subprocess.Popen(args_list, cwd=os.path.dirname(exe), env=env,
                             creationflags=0x00000008)
    except Exception as e:
        print(f"FATAL 启动失败: {e}")
        return 2

    t0 = time.time()
    timeline = []
    print(f"  {'t':>5} {'victory':>10} {'game':>10} {'GPU%':>6} {'VRAM':>7} {'MHz':>6} {'PS':>4} {'FreeMB':>8}")
    print("  " + "-" * 64)

    last_seen = None
    while time.time() - t0 < args.duration:
        v = proc_info("victory.exe")
        g = proc_info("game_scarlett_master.exe")
        gp = gpu()
        fm = sysmem()
        t = time.time() - t0

        row = {
            "t": round(t, 1),
            "victory_pid": v["pid"] if v else None,
            "game_pid": g["pid"] if g else None,
            "gpu_util": gp.get("util"),
            "vram_mb": gp.get("vram"),
            "clock": gp.get("clock"),
            "pstate": gp.get("pstate"),
            "free_mb": fm,
        }
        timeline.append(row)

        print(f"  {t:>5.0f} {('P' + v['pid']) if v else '---':>10} "
              f"{('P' + g['pid']) if g else '---':>10} "
              f"{str(gp.get('util', '?')):>6} {str(gp.get('vram', '?')):>7} "
              f"{str(gp.get('clock', '?')):>6} {str(gp.get('pstate', '?')):>4} {fm:>8.0f}")

        if v:
            last_seen = t
        elif last_seen is not None and t - last_seen > 10:
            print(f"\n  >>> victory.exe 在 {last_seen:.0f}s 后消失，已退出")
            break

        time.sleep(3)

    # 汇总
    print("\n" + "=" * 70)
    alive = [r for r in timeline if r["victory_pid"]]
    if alive:
        utils = [r["gpu_util"] for r in alive if r["gpu_util"] is not None]
        vrams = [r["vram_mb"] for r in alive if r["vram_mb"] is not None]
        clk = [r["clock"] for r in alive if r["clock"] is not None]
        print(f"  victory 存活样本   : {len(alive)} / {len(timeline)}")
        print(f"  存活时长           : {alive[-1]['t']:.0f}s")
        if utils:
            print(f"  GPU 利用率 avg/max : {sum(utils)/len(utils):.1f}% / {max(utils):.0f}%")
        if vrams:
            print(f"  显存 avg/max       : {sum(vrams)/len(vrams):.0f} / {max(vrams):.0f} MB")
        if clk:
            print(f"  核心频率 avg/max   : {sum(clk)/len(clk):.0f} / {max(clk):.0f} MHz")
        print(f"  游戏进程是否出现   : {'是' if any(r['game_pid'] for r in timeline) else '否'}")
    else:
        print("  victory 从未成功启动")

    try:
        os.makedirs(os.path.dirname(args.out), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump({"project": args.project, "preset": args.preset,
                       "timeline": timeline}, f, ensure_ascii=False, indent=2)
        print(f"\n  报告 -> {args.out}")
    except Exception as e:
        print(f"  报告写入失败: {e}")

    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
