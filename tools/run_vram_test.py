#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
run_vram_test.py — 显存专项测试启动器
====================================
用 vram 档环境变量启动，实时监控显存曲线。
不锁工作集、不改亲和性、不改优先级 —— 只注入显存控制变量。
"""

import json, os, subprocess, sys, time

TOOLS = r"D:\gta6\_tools"
ENVF = os.path.join(TOOLS, "victory_env.json")
GAME_EXE = r"D:\gta6\GTA6\GTA6 Xbox本体\GTA6.Xbox.v1.0.2.1-CYBERLEEK\game_scarlett_master.exe"
XDGAME = r"D:\gta6\GTA6\移植启动器-11.27整合版\移植启动器-整合版\XDGAME"

PROJECTS = {"05": "05-VI-BR-PORT-da55992", "08": "08-victory-8gb-484e88e",
            "13": "13-VIctory-NVIDIA-48ad785"}


def load_env():
    try:
        with open(ENVF, encoding="utf-8") as f:
            d = json.load(f)
        cur = d.get("current")
        return (dict(d.get("profiles", {}).get(cur, {})), cur) if cur else ({}, None)
    except Exception:
        return {}, None


def gpu():
    r = subprocess.run(["nvidia-smi",
        "--query-gpu=utilization.gpu,utilization.memory,memory.used,memory.free,"
        "clocks.current.graphics,power.draw,pstate",
        "--format=csv,noheader,nounits"],
        capture_output=True, encoding="utf-8", errors="replace", timeout=15)
    return [x.strip() for x in r.stdout.strip().split(",")]


def find_pid():
    r = subprocess.run(["tasklist", "/FI", "IMAGENAME eq victory.exe", "/FO", "CSV", "/NH"],
                       capture_output=True, encoding="utf-8", errors="replace", timeout=15)
    for line in r.stdout.splitlines():
        p = [x.strip('"') for x in line.split('","')]
        if len(p) >= 2 and p[0].lower() == "victory.exe":
            try: return int(p[1])
            except ValueError: pass
    return None


def main():
    project = sys.argv[1] if len(sys.argv) > 1 else "05"
    preset = sys.argv[2] if len(sys.argv) > 2 else "series-s"
    duration = float(sys.argv[3]) if len(sys.argv) > 3 else 150

    d = PROJECTS.get(project)
    if not d:
        print(f"未知项目 {project}")
        return 2
    exe = os.path.join(XDGAME, d, "victory.exe")
    if not os.path.exists(exe):
        print(f"不存在 {exe}")
        return 2

    env_extra, profile = load_env()
    print("=" * 80)
    print("  显存专项测试启动")
    print("=" * 80)
    print(f"  项目     : {d}")
    print(f"  预设     : {preset}")
    print(f"  环境档位 : {profile}  ({len(env_extra)} 个变量)")
    print(f"  关键变量 :")
    for k in ["VICTORY_LEVELS_ON_DEMAND", "VICTORY_HELD_LEVELS",
              "VICTORY_TEXTURE_BUDGET_MB", "VICTORY_STALE_TEXTURES"]:
        if k in env_extra:
            print(f"      {k:38s} = {env_extra[k]}")

    g0 = gpu()
    print(f"\n  启动前显存: 已用 {g0[2]} MB, 空闲 {g0[3]} MB")

    env = {k: v for k, v in os.environ.items() if not k.startswith("VICTORY_")}
    env.update(env_extra)

    args = [exe, "run", GAME_EXE, "--execute", "--console", preset]
    print(f"\n  启动中 ...")
    try:
        subprocess.Popen(args, cwd=os.path.dirname(exe), env=env,
                         creationflags=0x00000008)
    except Exception as e:
        print(f"  启动失败: {e}")
        return 2

    # 等进程
    pid = None
    for _ in range(45):
        pid = find_pid()
        if pid: break
        time.sleep(2)
    if not pid:
        print("  90 秒内未检测到进程")
        return 1
    print(f"  PID: {pid}\n")

    print(f"  {'t':>5} {'GPU%':>6} {'会显%':>6} {'已用MB':>8} {'空闲MB':>8} {'MHz':>6} {'W':>6} {'PS':>3}")
    print("  " + "-" * 60)

    samples = []
    t0 = time.time()
    while time.time() - t0 < duration:
        if not find_pid():
            print(f"  {time.time()-t0:>5.0f}   进程已退出")
            break
        g = gpu()
        t = time.time() - t0
        samples.append({"t": round(t,0), "gpu": float(g[0]), "mem": float(g[1]),
                        "used": float(g[2]), "free": float(g[3]),
                        "clk": float(g[4]), "w": float(g[5]), "ps": g[6]})
        if int(t) % 5 == 0:
            print(f"  {t:>5.0f} {g[0]:>6} {g[1]:>6} {g[2]:>8} {g[3]:>8} {g[4]:>6} {g[5]:>6} {g[6]:>3}")
        time.sleep(3)

    print("\n" + "=" * 80)
    if samples:
        def stat(k, fn):
            v = [s[k] for s in samples]
            return fn(v)
        print(f"  时长        : {samples[-1]['t']:.0f}s  ({len(samples)} 采样)")
        print(f"  GPU 平均/最高: {stat('gpu', lambda v: sum(v)/len(v)):.1f}% / {stat('gpu', max):.0f}%")
        print(f"  显存已用 平均/最高: {stat('used', lambda v: sum(v)/len(v)):.0f} / {stat('used', max):.0f} MB")
        print(f"  显存空闲 最低: {stat('free', min):.0f} MB")
        print(f"  显存总线 平均: {stat('mem', lambda v: sum(v)/len(v)):.1f}%")
        print(f"  频率 平均   : {stat('clk', lambda v: sum(v)/len(v)):.0f} MHz")
        print(f"  功耗 平均/最高: {stat('w', lambda v: sum(v)/len(v)):.1f} / {stat('w', max):.1f} W")

        avg_used = stat('used', lambda v: sum(v)/len(v))
        print()
        print(f"  === 对比 ===")
        print(f"  修复前显存占用: 7735 MB (空闲 105 MB)")
        print(f"  本次显存占用  : {avg_used:.0f} MB")
        if avg_used < 6000:
            print(f"  >>> 显存下降 {7735-avg_used:.0f} MB，LEVELS_ON_DEMAND 生效 <<<")
        else:
            print(f"  >>> 显存无明显下降，LEVELS_ON_DEMAND 可能未生效 <<<")
    print("=" * 80)
    return 0


if __name__ == "__main__":
    sys.exit(main())
