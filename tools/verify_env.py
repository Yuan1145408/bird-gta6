#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
verify_env.py — 验证 VICTORY_* 环境变量是否真的注入了进程
=========================================================
原理：Windows 进程环境块可以通过 PEB 读取，但更简单的方式是：
启动一个包装子进程，让子进程打印自己的环境变量，然后对比。

对 victory.exe 本身，用另一种方式验证：
  1. 检查 victory.exe 是否真的读了这些变量（通过行为差异判断）
  2. 更直接：用 WMI 查进程创建时的命令行与环境

实际上最可靠的方式是：让 run_game.py 打印它将要注入的 env，
然后在启动后用 handle.exe / procexp 类工具查。
我们在无第三方工具的情况下，采用「代理启动」方式验证。
"""

import json
import os
import subprocess
import sys

TOOLS = r"D:\gta6\_tools"
ENV_STORE = os.path.join(TOOLS, "victory_env.json")
CHILD = os.path.join(TOOLS, "_env_child.py")


def load_env():
    try:
        with open(ENV_STORE, "r", encoding="utf-8") as f:
            d = json.load(f)
        cur = d.get("current")
        return dict(d.get("profiles", {}).get(cur, {})), cur
    except Exception:
        return {}, None


def write_child():
    code = (
        "import os, json, sys\n"
        "v = {k: val for k, val in os.environ.items() if k.startswith('VICTORY_')}\n"
        "print(json.dumps(v, ensure_ascii=False))\n"
    )
    with open(CHILD, "w", encoding="utf-8") as f:
        f.write(code)


def main():
    env_extra, profile = load_env()
    print("=" * 62)
    print("  VICTORY_* 环境变量注入验证")
    print("=" * 62)
    print(f"  当前档位: {profile or '(未设置)'}")
    print(f"  变量数量: {len(env_extra)}")

    if not env_extra:
        print("\n  [警告] 无环境变量。先运行:")
        print("    python victory_env_tune.py --apply rescue")
        return 1

    write_child()

    # 模拟 run_game.py 的注入方式
    env = os.environ.copy()
    env.update(env_extra)

    r = subprocess.run([sys.executable, CHILD], env=env,
                       capture_output=True, encoding="utf-8", errors="replace", timeout=30)

    if r.returncode != 0:
        print(f"FATAL: 子进程失败 {r.stderr}")
        return 2

    try:
        got = json.loads(r.stdout.strip())
    except json.JSONDecodeError:
        print(f"FATAL: 输出解析失败: {r.stdout[:200]}")
        return 2

    print(f"\n  子进程实际收到 {len(got)} 个 VICTORY_* 变量")

    missing = [k for k in env_extra if k not in got]
    wrong = [(k, env_extra[k], got.get(k)) for k in env_extra
             if k in got and got[k] != env_extra[k]]

    print("\n  === 关键变量抽查 ===")
    for k in ["VICTORY_SCREEN_WAIT_MS", "VICTORY_TEXTURE_BUDGET_MB",
              "VICTORY_THIN_THREADS", "VICTORY_RT_TRACE",
              "VICTORY_NO_WATCHDOG", "VICTORY_RENDER_SCALE",
              "VICTORY_SUBMIT_DEPTH"]:
        if k in env_extra:
            actual = got.get(k)
            mark = "OK" if actual == env_extra[k] else "MISMATCH"
            print(f"    [{mark:8s}] {k:34s} 期望={env_extra[k]:>8s} 实际={str(actual):>8s}")

    if missing:
        print(f"\n  缺失 {len(missing)} 个: {missing[:10]}")
    if wrong:
        print(f"\n  值不符 {len(wrong)} 个: {wrong[:5]}")

    ok = not missing and not wrong and len(got) == len(env_extra)
    print("\n" + "=" * 62)
    print(f"  结论: {'PASS - 注入链路完整' if ok else 'FAIL - 注入有问题'}")
    print("=" * 62)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
