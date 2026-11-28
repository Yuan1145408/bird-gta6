#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
victory_env_tune.py — 移植器环境变量深度调优
=============================================
从 victory.exe 二进制中提取到 200+ 个 VICTORY_* 环境变量，
这些是移植器的全部可调旋钮。本工具按问题类型分组配置。

针对你的实测问题
----------------
  GPU 利用率 6.1%，Priv_MB 从 6.5GB 涨到 20.7GB，缺页 9.3 万/秒
  -> 内存持续膨胀 + GPU 提交管线被等待阻塞

调优策略
--------
  A. 削减等待 —— 让 CPU 不要傻等 GPU 同步点
  B. 削减线程 —— 173 个线程抢 28 个核，降并发数
  C. 削减内存 —— 限制纹理/堆/池的预算
  D. 削减光追 —— 直接关掉 RT 相关全部路径
  E. 稳定性 —— 关看门狗防超时杀进程

用法
----
    python victory_env_tune.py --show                    # 显示当前配置
    python victory_env_tune.py --apply --profile rescue  # 急救档
    python victory_env_tune.py --apply --profile balanced
    python victory_env_tune.py --apply --profile restore # 清空
    python victory_env_tune.py --test --profile rescue   # 立即测试运行
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time

TOOLS = r"D:\gta6\_tools"
ENV_STORE = r"D:\gta6\_tools\victory_env.json"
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


# ===========================================================================
# 档位定义
# ===========================================================================

PROFILES = {
    # -----------------------------------------------------------------------
    # rescue：急救档。目标是从 6% GPU 利用率往上拉，接受画质损失。
    # -----------------------------------------------------------------------
    "rescue": {
        # --- A. 削减等待：不傻等 GPU 同步 ---
        "VICTORY_SCREEN_WAIT_MS": "0",          # 屏幕等待归零
        "VICTORY_TEXTURE_NO_WAIT": "1",         # 不等纹理就绪
        "VICTORY_WAIT_RESIDENT": "0",           # 不等待驻留
        "VICTORY_LATE_WAIT": "0",               # 不延迟等待
        "VICTORY_QUEUE_WAIT": "0",              # 队列不等待
        "VICTORY_SPLIT_WAITS": "1",             # 拆分等待点
        "VICTORY_CUT_WAITS": "1",               # 削减等待
        "VICTORY_PIPELINE_WAIT_MS": "0",        # 管线等待归零
        "VICTORY_BVH_SIZES_WAIT": "0",
        "VICTORY_TEXTURE_STAGE_MS": "0",
        "VICTORY_TEXTURE_AWAY_MS": "0",
        "VICTORY_BAKE_TEXTURES_MS": "0",
        "VICTORY_EARLY_TEXTURES_MS": "0",
        "VICTORY_GPU_LOAD_MS": "0",             # GPU 负载预算归零
        "VICTORY_STRICT_JOINS": "0",
        "VICTORY_GROUP_SYNC": "0",
        "VICTORY_HEAP_SYNC": "0",
        "VICTORY_HEAP_SYNC_EARLY": "0",

        # --- B. 削减线程：173 线程太多 ---
        "VICTORY_THIN": "1",
        "VICTORY_THIN_THREADS": "4",
        "VICTORY_UNDER_THREADS": "4",
        "VICTORY_MAP_THREADS": "4",
        "VICTORY_VIEW_THREADS": "2",
        "VICTORY_LAND_THREADS": "2",
        "VICTORY_PIPELINE_WORKERS": "4",
        "VICTORY_THREAD_DIMENSIONS": "1",

        # --- C. 削减内存：控制膨胀 ---
        "VICTORY_TEXTURE_BUDGET_MB": "1536",    # 纹理总预算 1.5GB
        "VICTORY_TEXTURE_STAGE_MB": "256",
        "VICTORY_ROOT_UAV_MB": "64",
        "VICTORY_INPLACE_MB": "64",
        "VICTORY_INDIRECT_CARD_BUDGET": "128",
        "VICTORY_CARD_BUFFERS_MIN_MB": "64",
        "VICTORY_CARD_WINDOWS_MB": "128",
        "VICTORY_KEEP_SNAPSHOTS_MB": "64",
        "VICTORY_LEVELS_MIN_KB": "64",
        "VICTORY_SECTION_WINDOW": "1",
        "VICTORY_STALE_TEXTURES": "1",          # 允许丢弃陈旧纹理
        "VICTORY_TEXTURE_SWEEP": "1",
        "VICTORY_KEEP_FREED": "1",              # 及时释放
        "VICTORY_MAP_LEAN": "1",

        # --- D. 削减光追：全部关闭 ---
        "VICTORY_RT_TRACE": "0",
        "VICTORY_RT_SHADOW": "0",
        "VICTORY_SKIP_RT_SHADOW": "1",
        "VICTORY_ACTIVATE_RAYS": "0",
        "VICTORY_RT_RESOLVE": "0",
        "VICTORY_RT_SKIN": "0",
        "VICTORY_RT_MISS": "0",
        "VICTORY_BVH_BUILDER": "0",
        "VICTORY_BVH_QUARANTINE": "1",

        # --- E. 稳定性 ---
        "VICTORY_NO_WATCHDOG": "1",             # 关看门狗，防超时杀进程
        "VICTORY_FAIL_DUMP": "0",
        "VICTORY_EMIT_DUMP": "0",
        "VICTORY_EFFICIENCY_MODE": "1",

        # --- F. 提交管线 ---
        "VICTORY_ASYNC_SUBMIT": "1",
        "VICTORY_SUBMIT_DEPTH": "2",
        "VICTORY_SUBMIT_FRAMES": "2",
        "VICTORY_UPLOAD_AHEAD": "1",
        "VICTORY_UPLOAD_LOW": "1",

        # --- G. 渲染缩放 ---
        "VICTORY_RENDER_SCALE": "0.75",         # 内部 0.75x 再放大
        "VICTORY_OWN_UPSCALER": "0",            # 用系统级缩放
        "VICTORY_UPSCALER": "0",
    },

    # -----------------------------------------------------------------------
    # balanced：平衡档。画质和性能折中。
    # -----------------------------------------------------------------------
    "balanced": {
        "VICTORY_SCREEN_WAIT_MS": "16",
        "VICTORY_TEXTURE_NO_WAIT": "1",
        "VICTORY_WAIT_RESIDENT": "0",
        "VICTORY_CUT_WAITS": "1",
        "VICTORY_SPLIT_WAITS": "1",
        "VICTORY_GPU_LOAD_MS": "16",

        "VICTORY_THIN": "1",
        "VICTORY_THIN_THREADS": "6",
        "VICTORY_UNDER_THREADS": "6",
        "VICTORY_PIPELINE_WORKERS": "6",

        "VICTORY_TEXTURE_BUDGET_MB": "3072",
        "VICTORY_TEXTURE_STAGE_MB": "512",
        "VICTORY_ROOT_UAV_MB": "128",
        "VICTORY_INPLACE_MB": "128",
        "VICTORY_STALE_TEXTURES": "1",
        "VICTORY_TEXTURE_SWEEP": "1",
        "VICTORY_MAP_LEAN": "1",

        "VICTORY_RT_TRACE": "0",
        "VICTORY_SKIP_RT_SHADOW": "1",
        "VICTORY_ACTIVATE_RAYS": "0",
        "VICTORY_BVH_BUILDER": "0",

        "VICTORY_NO_WATCHDOG": "1",
        "VICTORY_EFFICIENCY_MODE": "1",
        "VICTORY_ASYNC_SUBMIT": "1",
        "VICTORY_SUBMIT_DEPTH": "3",
        "VICTORY_UPLOAD_AHEAD": "1",

        "VICTORY_RENDER_SCALE": "0.85",
    },

    # -----------------------------------------------------------------------
    # nostutter：稳定优先，牺牲帧率换不卡死
    # -----------------------------------------------------------------------
    "nostutter": {
        "VICTORY_NO_WATCHDOG": "1",
        "VICTORY_FAIL_DUMP": "0",
        "VICTORY_EMIT_DUMP": "0",
        "VICTORY_CUT_WAITS": "1",
        "VICTORY_SPLIT_WAITS": "1",
        "VICTORY_TEXTURE_NO_WAIT": "1",
        "VICTORY_STALE_TEXTURES": "1",
        "VICTORY_TEXTURE_SWEEP": "1",
        "VICTORY_KEEP_FREED": "1",
        "VICTORY_MAP_LEAN": "1",
        "VICTORY_TEXTURE_BUDGET_MB": "2048",
        "VICTORY_THIN": "1",
        "VICTORY_THIN_THREADS": "4",
        "VICTORY_UNDER_THREADS": "4",
        "VICTORY_RT_TRACE": "0",
        "VICTORY_SKIP_RT_SHADOW": "1",
        "VICTORY_ACTIVATE_RAYS": "0",
    },
}


def load_store():
    try:
        with open(ENV_STORE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {"profiles": {}, "current": None}


def save_store(data):
    os.makedirs(os.path.dirname(ENV_STORE), exist_ok=True)
    tmp = ENV_STORE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, ENV_STORE)


def cmd_show():
    store = load_store()
    cur = store.get("current")
    print("=" * 66)
    print("  victory 环境变量配置")
    print("=" * 66)
    print(f"  当前档位: {cur if cur else '(未设置)'}")
    print(f"  存储位置: {ENV_STORE}")
    env = store.get("profiles", {}).get(cur, {}) if cur else {}
    if env:
        print(f"\n  共 {len(env)} 个变量:")
        for k, v in sorted(env.items()):
            print(f"    {k:40s} = {v}")
    else:
        print("\n  (无变量)")
    return 0


def cmd_apply(profile):
    if profile == "restore":
        save_store({"profiles": {}, "current": None})
        print("已清空全部 victory 环境变量配置")
        return 0

    if profile not in PROFILES:
        print(f"FATAL: 未知档位 '{profile}'")
        print(f"可选: {', '.join(PROFILES)}")
        return 2

    env = PROFILES[profile]
    store = load_store()
    store.setdefault("profiles", {})[profile] = env
    store["current"] = profile
    save_store(store)

    print("=" * 66)
    print(f"  已应用档位: {profile}  ({len(env)} 个变量)")
    print("=" * 66)
    groups = {
        "等待削减": [k for k in env if "WAIT" in k or "SYNC" in k],
        "线程控制": [k for k in env if "THREAD" in k or "WORKERS" in k or "THIN" in k],
        "内存预算": [k for k in env if "MB" in k or "KB" in k or "BUDGET" in k],
        "光追关闭": [k for k in env if "RT_" in k or "RAY" in k or "BVH" in k],
        "稳定性": [k for k in env if "WATCHDOG" in k or "DUMP" in k or "EFFICIENCY" in k],
        "提交流线": [k for k in env if "SUBMIT" in k or "UPLOAD" in k],
        "渲染缩放": [k for k in env if "SCALE" in k or "UPSCALER" in k],
    }
    for gname, keys in groups.items():
        if keys:
            print(f"\n  [{gname}] {len(keys)} 项")
            for k in keys[:6]:
                print(f"    {k:40s} = {env[k]}")
            if len(keys) > 6:
                print(f"    ... 还有 {len(keys)-6} 项")
    return 0


def build_env():
    """把当前档位转成进程环境变量字典。"""
    store = load_store()
    cur = store.get("current")
    if not cur:
        return {}
    return dict(store.get("profiles", {}).get(cur, {}))


def cmd_test(profile, project, preset, duration):
    """应用档位后立即启动测试。"""
    if profile:
        rc = cmd_apply(profile)
        if rc != 0:
            return rc

    env_extra = build_env()
    print(f"\n  将注入 {len(env_extra)} 个环境变量")

    d = PROJECTS.get(project)
    if not d:
        print(f"FATAL: 未知项目 {project}")
        return 2
    exe = os.path.join(XDGAME, d, "victory.exe")
    if not os.path.exists(exe):
        print(f"FATAL: 找不到 {exe}")
        return 2

    env = os.environ.copy()
    env.update(env_extra)

    args = [exe, "run", GAME_EXE, "--execute", "--console", preset]
    print(f"\n  启动: {d}")
    print(f"  预设: {preset}")
    print(f"  环境变量已注入")

    try:
        p = subprocess.Popen(args, cwd=os.path.dirname(exe), env=env,
                             creationflags=0x00000008)
        print(f"  PID: {p.pid}\n")
    except Exception as e:
        print(f"FATAL: 启动失败 {e}")
        return 2

    # 等进程出现
    print("  等待 victory.exe ...")
    pid = None
    deadline = time.time() + 90
    while time.time() < deadline:
        r = subprocess.run(["tasklist", "/FI", "IMAGENAME eq victory.exe", "/FO", "CSV", "/NH"],
                           capture_output=True, encoding="utf-8", errors="replace", timeout=15)
        for line in r.stdout.splitlines():
            pp = [x.strip('"') for x in line.split('","')]
            if len(pp) >= 2 and pp[0].lower() == "victory.exe":
                try:
                    pid = int(pp[1])
                    break
                except ValueError:
                    pass
        if pid:
            break
        time.sleep(2)

    if not pid:
        print("  FAIL: 90 秒内未出现进程")
        return 1
    print(f"  进程 PID: {pid}")

    # 调优
    time.sleep(4)
    try:
        subprocess.run([sys.executable, os.path.join(TOOLS, "run_game.py"),
                        "--project", project, "--preset", preset,
                        "--duration", str(duration), "--no-cleanup"],
                       timeout=duration + 200)
    except subprocess.TimeoutExpired:
        print("  监控超时")
    except Exception as e:
        print(f"  监控失败: {e}")

    return 0


def main(argv):
    ap = argparse.ArgumentParser(description="victory 环境变量调优")
    ap.add_argument("--show", action="store_true")
    ap.add_argument("--apply", default=None, help="应用档位: rescue/balanced/nostutter/restore")
    ap.add_argument("--test", action="store_true", help="应用后立即启动测试")
    ap.add_argument("--profile", default=None)
    ap.add_argument("--project", default="05")
    ap.add_argument("--preset", default="series-s")
    ap.add_argument("--duration", type=float, default=180.0)
    args = ap.parse_args(argv)

    if args.show:
        return cmd_show()
    if args.test:
        prof = args.profile or "rescue"
        return cmd_test(prof, args.project, args.preset, args.duration)
    if args.apply:
        return cmd_apply(args.apply)
    return cmd_show()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
