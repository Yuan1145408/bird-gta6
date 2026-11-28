#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
start_game.py — GTA6 移植版一键启动（30FPS 配置）
================================================
双击运行即可。自动完成：
  1. 读取已固化的 final 档环境变量（31 项显存控制）
  2. 清理占显存的后台进程
  3. 启动游戏
  4. 实时显示帧率/GPU/显存

用法：
  双击 start_game.py
  或命令行: python start_game.py [项目] [预设]
"""

import json
import os
import re
import subprocess
import sys
import time

TOOLS = r"D:\gta6\_tools"
ENVF = os.path.join(TOOLS, "victory_env.json")
GAME_EXE = r"D:\gta6\GTA6\GTA6 Xbox本体\GTA6.Xbox.v1.0.2.1-CYBERLEEK\game_scarlett_master.exe"
XDGAME = r"D:\gta6\GTA6\移植启动器-11.27整合版\移植启动器-整合版\XDGAME"

PROJECTS = {
    "01": "01-victory-unified", "03": "03-AnyXboxX-b62053f",
    "05": "05-VI-BR-PORT-da55992", "08": "08-victory-8gb-484e88e",
    "11": "11-Vice-Tay-1eab36a", "13": "13-VIctory-NVIDIA-48ad785",
}

CLEANUP_TARGETS = [
    "TranslucentTB.exe", "EADesktop.exe", "NVIDIA Overlay.exe",
    "ArmouryCrate.exe", "ArmouryCrate.Service.exe", "SearchHost.exe",
    "ShellExperienceHost.exe", "TextInputHost.exe", "TabTip.exe",
]

PROTECT = {"dwm", "explorer", "csrss", "winlogon", "lsass", "svchost",
           "python", "python3", "conhost", "WindowsTerminal"}

user32 = None


def init_win32():
    global user32
    try:
        import ctypes, ctypes.wintypes as wt
        user32 = ctypes.windll.user32
        return True
    except Exception:
        return False


def get_fps():
    if not user32:
        return None
    import ctypes, ctypes.wintypes as wt
    WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    res = []

    def enum(hwnd, lparam):
        if user32.IsWindowVisible(hwnd):
            n = user32.GetWindowTextLengthW(hwnd)
            if n > 0:
                buf = ctypes.create_unicode_buffer(n + 1)
                user32.GetWindowTextW(hwnd, buf, n + 1)
                t = buf.value
                if "fps" in t.lower():
                    m = re.search(r'([\d.]+)\s*fps', t, re.I)
                    ms = re.search(r'([\d.]+)\s*ms/frame', t, re.I)
                    if m:
                        res.append((float(m.group(1)), float(ms.group(1)) if ms else None))
        return True

    user32.EnumWindows(WNDENUMPROC(enum), 0)
    return res[0] if res else None


def gpu():
    try:
        r = subprocess.run(["nvidia-smi",
            "--query-gpu=utilization.gpu,memory.used,memory.free,clocks.current.graphics",
            "--format=csv,noheader,nounits"],
            capture_output=True, encoding="utf-8", errors="replace", timeout=10)
        if r.returncode == 0 and r.stdout.strip():
            return [x.strip() for x in r.stdout.strip().split(",")]
    except Exception:
        pass
    return None


def load_env():
    try:
        with open(ENVF, encoding="utf-8") as f:
            d = json.load(f)
        cur = d.get("current")
        if cur:
            return dict(d.get("profiles", {}).get(cur, {})), cur
    except Exception:
        pass
    return {}, None


def cleanup():
    print("\n[清理占显存的后台进程]")
    killed = 0
    for exe in CLEANUP_TARGETS:
        name = exe.replace(".exe", "").lower()
        if name in PROTECT:
            continue
        try:
            r = subprocess.run(["taskkill", "/F", "/IM", exe],
                               capture_output=True, timeout=10)
            if r.returncode == 0:
                killed += 1
                print(f"   已关闭 {exe}")
        except Exception:
            pass
    if killed == 0:
        print("   无需清理")


def main():
    project = sys.argv[1] if len(sys.argv) > 1 else "05"
    preset = sys.argv[2] if len(sys.argv) > 2 else "series-s"

    d = PROJECTS.get(project)
    if not d:
        print(f"未知项目 {project}，可选: {', '.join(PROJECTS)}")
        input("按回车退出...")
        return 2

    exe = os.path.join(XDGAME, d, "victory.exe")
    if not os.path.exists(exe):
        print(f"找不到 {exe}")
        input("按回车退出...")
        return 2

    init_win32()
    env_extra, profile = load_env()

    print("=" * 68)
    print("  GTA6 移植版 · 30FPS 优化启动")
    print("=" * 68)
    print(f"  项目     : {d}")
    print(f"  预设     : {preset}")
    print(f"  配置档位 : {profile} ({len(env_extra)} 项)")
    print(f"  渲染分辨率: 1600x900")
    print(f"  光追阴影 : 关闭")
    print(f"  帧率上限 : 45")

    g = gpu()
    if g:
        print(f"\n  启动前 GPU: {g[0]}%  显存 {g[1]}MB (空闲 {g[2]}MB)")

    cleanup()

    print("\n[启动游戏]")
    env = {k: v for k, v in os.environ.items() if not k.startswith("VICTORY_")}
    env.update(env_extra)

    try:
        subprocess.Popen([exe, "run", GAME_EXE, "--execute", "--console", preset],
                         cwd=os.path.dirname(exe), env=env,
                         creationflags=0x00000008)
    except Exception as e:
        print(f"  启动失败: {e}")
        input("按回车退出...")
        return 1

    print("  已启动，等待窗口 ...")
    for i in range(60):
        time.sleep(3)
        if get_fps():
            print(f"  窗口已出现（{i*3} 秒）")
            break
    else:
        print("  窗口未出现，可能仍在编译着色器（首次启动需 5~10 分钟）")
        input("按回车退出...")
        return 1

    print("\n" + "=" * 68)
    print("  实时监控（Ctrl+C 退出监控，不会关闭游戏）")
    print("=" * 68)
    print(f"\n  {'时间':>6} {'FPS':>6} {'帧时间':>9} {'GPU%':>6} {'显存MB':>9}")
    print("  " + "-" * 44)

    t0 = time.time()
    try:
        while True:
            time.sleep(3)
            f = get_fps()
            g = gpu()
            t = time.time() - t0
            fps_s = f"{f[0]:.0f}" if f else "---"
            ms_s = f"{f[1]:.0f}" if f and f[1] else "---"
            gpu_s = g[0] if g else "---"
            mem_s = g[1] if g else "---"
            print(f"  {t:>6.0f} {fps_s:>6} {ms_s:>9} {gpu_s:>6} {mem_s:>9}")
    except KeyboardInterrupt:
        print("\n  监控已停止（游戏仍在运行）")

    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        print(f"\n错误: {e}")
        import traceback
        traceback.print_exc()
        input("按回车退出...")
