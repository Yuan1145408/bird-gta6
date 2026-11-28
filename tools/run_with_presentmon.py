#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
run_with_presentmon.py — 用 PresentMon 抓真实帧率
================================================
PresentMon 是微软官方帧率采集器，通过 ETW 直接读取 Present 事件，
能拿到最准确的帧时间数据。

用法: python run_with_presentmon.py [project] [preset] [seconds]
"""

import json, os, re, subprocess, sys, time, csv

TOOLS = r"D:\gta6\_tools"
ENVF = os.path.join(TOOLS, "victory_env.json")
GAME_EXE = r"D:\gta6\GTA6\GTA6 Xbox本体\GTA6.Xbox.v1.0.2.1-CYBERLEEK\game_scarlett_master.exe"
XDGAME = r"D:\gta6\GTA6\移植启动器-11.27整合版\移植启动器-整合版\XDGAME"
PRESENTMON = r"C:\Program Files\NVIDIA Corporation\FrameView\bin\PresentMon_x64.exe"

PROJECTS = {
    "05": "05-VI-BR-PORT-da55992",
    "08": "08-victory-8gb-484e88e",
    "11": "11-Vice-Tay-1eab36a",
    "03": "03-AnyXboxX-b62053f",
    "13": "13-VIctory-NVIDIA-48ad785",
}


def main():
    project = sys.argv[1] if len(sys.argv) > 1 else "05"
    preset = sys.argv[2] if len(sys.argv) > 2 else "series-s"
    secs = float(sys.argv[3]) if len(sys.argv) > 3 else 180

    d = PROJECTS.get(project)
    if not d:
        print(f"未知项目 {project}")
        return 2
    exe = os.path.join(XDGAME, d, "victory.exe")
    if not os.path.exists(exe):
        print(f"找不到 {exe}")
        return 2
    if not os.path.exists(PRESENTMON):
        print(f"找不到 PresentMon: {PRESENTMON}")
        return 2

    env_extra, profile = ({}, None)
    try:
        dd = json.load(open(ENVF, encoding="utf-8"))
        cur = dd.get("current")
        if cur:
            env_extra = dict(dd["profiles"][cur])
            profile = cur
    except Exception:
        pass

    print("=" * 84)
    print("  真实帧率测量（PresentMon）")
    print("=" * 84)
    print(f"  项目    : {d}")
    print(f"  预设    : {preset}")
    print(f"  档位    : {profile} ({len(env_extra)} 项)")
    print(f"  时长    : {secs:.0f}s")

    # 清理旧进程
    subprocess.run(["taskkill","/F","/IM","victory.exe"], capture_output=True, timeout=20)
    subprocess.run(["taskkill","/F","/IM","PresentMon_x64.exe"], capture_output=True, timeout=10)
    time.sleep(3)

    # CSV 输出路径
    csv_path = os.path.join(TOOLS, f"pm_{project}_{int(time.time())}.csv")
    if os.path.exists(csv_path):
        os.remove(csv_path)

    # 启动 PresentMon（后台采集）
    print(f"\n  启动 PresentMon → {csv_path}")
    pm_args = [
        PRESENTMON,
        "--process_name", "victory.exe",
        "--output_file", csv_path,
        "--timed", str(secs + 20),
        "--terminate_after_timed",
        "--no_console_stats",
        "--restart_as_admin",
    ]
    try:
        pm = subprocess.Popen(pm_args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              creationflags=0x00000008)
        print(f"  PresentMon PID: {pm.pid}")
    except Exception as e:
        print(f"  PresentMon 启动失败: {e}")
        return 2

    time.sleep(3)

    # 启动游戏
    env = {k: v for k, v in os.environ.items() if not k.startswith("VICTORY_")}
    env.update(env_extra)
    print(f"\n  启动游戏 ...")
    try:
        subprocess.Popen([exe, "run", GAME_EXE, "--execute", "--console", preset],
                         cwd=os.path.dirname(exe), env=env, creationflags=0x00000008)
    except Exception as e:
        print(f"  游戏启动失败: {e}")
        return 2

    print(f"  采集 {secs:.0f} 秒 ...")
    t0 = time.time()
    last_size = 0
    while time.time() - t0 < secs:
        time.sleep(10)
        if os.path.exists(csv_path):
            sz = os.path.getsize(csv_path)
            alive = subprocess.run(["tasklist","/FI","IMAGENAME eq victory.exe","/FO","CSV","/NH"],
                                   capture_output=True, encoding="utf-8", errors="replace", timeout=10)
            running = "victory" in alive.stdout.lower()
            print(f"    {time.time()-t0:>5.0f}s  CSV {sz/1024:.0f}KB  "
                  f"{'游戏运行中' if running else '游戏已退出'}")

    time.sleep(3)

    # 解析 CSV
    print(f"\n  解析结果 ...")
    if not os.path.exists(csv_path):
        print(f"  [X] CSV 不存在")
        return 1

    rows = []
    try:
        with open(csv_path, "r", encoding="utf-8-sig", errors="replace") as f:
            reader = csv.DictReader(f)
            for row in reader:
                rows.append(row)
    except Exception as e:
        print(f"  解析失败: {e}")
        return 1

    print(f"  总记录: {len(rows)} 行")
    if not rows:
        print("  无数据")
        return 1

    print(f"\n  CSV 列名: {list(rows[0].keys())[:12]}")

    # 找帧时间列
    ms_col = None
    for cand in ["msBetweenPresents", "MsBetweenPresents", "msBetweenDisplayChange",
                 "MsBetweenDisplayChange"]:
        if cand in rows[0]:
            ms_col = cand
            break

    if not ms_col:
        print("  找不到帧时间列")
        return 1

    times = []
    for r in rows:
        try:
            v = float(r[ms_col])
            if v > 0:
                times.append(v)
        except (ValueError, TypeError):
            pass

    if not times:
        print("  无有效帧时间")
        return 1

    times.sort()
    fps_list = [1000.0 / t for t in times]
    n = len(times)

    def pct(arr, p):
        k = (len(arr) - 1) * p / 100.0
        i = int(k)
        j = min(i + 1, len(arr) - 1)
        return arr[i] * (j - k) + arr[j] * (k - i)

    print("\n" + "=" * 84)
    print("  真实帧率结果")
    print("=" * 84)
    print(f"  总帧数        : {n}")
    print(f"  平均帧率      : {sum(1000.0/t for t in times)/n:.2f} FPS")
    print(f"  最低帧率      : {min(fps_list):.2f} FPS")
    print(f"  1% low        : {pct(sorted(fps_list), 1):.2f} FPS")
    print(f"  5% low        : {pct(sorted(fps_list), 5):.2f} FPS")
    print(f"  中位帧率      : {pct(sorted(fps_list), 50):.2f} FPS")
    print(f"  最高帧率      : {max(fps_list):.2f} FPS")
    print()
    print(f"  帧时间 平均   : {sum(times)/n:.2f} ms")
    print(f"  帧时间 P50    : {pct(times, 50):.2f} ms")
    print(f"  帧时间 P95    : {pct(times, 95):.2f} ms")
    print(f"  帧时间 P99    : {pct(times, 99):.2f} ms")
    print(f"  帧时间 最大   : {max(times):.2f} ms")
    print()
    af = sum(1000.0/t for t in times)/n
    print(f"  30FPS 达标    : {'是' if af >= 30 else '否'}")
    print(f"  结果文件      : {csv_path}")
    print("=" * 84)

    return 0


if __name__ == "__main__":
    sys.exit(main())
