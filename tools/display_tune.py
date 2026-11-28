#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
display_tune.py — 分辨率/全屏专项调优
=====================================
实测你的 AOC 显示器 EDID 原生模式：
  1280x720 / 1280x768 / 1280x800 / 1280x960 / 1280x1024
  1360x768 / 1366x768 / 1440x1080 / 1600x900
  2560x1440 和 1920x1080 都不在原生列表 —— 当前是缩放输出

像素量对比（相对 2560x1440 = 100%）：
  2560x1440 = 100%   368.6 万像素
  2048x1152 =  64%   236.0 万像素
  1600x900  =  44%   144.0 万像素   <- 原生支持，最划算
  1280x720  =  25%    92.2 万像素

用法：
    python display_tune.py --list                 # 列出所有可用模式
    python display_tune.py --set 1600x900 --hz 144
    python display_tune.py --restore              # 恢复到 2560x1440@300
    python display_tune.py --test 1600x900        # 只测试不应用
"""

import argparse
import ctypes
import ctypes.wintypes as wt
import json
import os
import sys
import time
from ctypes import Structure, byref, sizeof


class DEVMODE(Structure):
    _fields_ = [
        ("dmDeviceName", ctypes.c_wchar * 32), ("dmSpecVersion", wt.WORD),
        ("dmDriverVersion", wt.WORD), ("dmSize", wt.WORD), ("dmDriverExtra", wt.WORD),
        ("dmFields", wt.DWORD), ("dmOrientation", ctypes.c_short),
        ("dmPaperSize", ctypes.c_short), ("dmPaperLength", ctypes.c_short),
        ("dmPaperWidth", ctypes.c_short), ("dmScale", ctypes.c_short),
        ("dmCopies", ctypes.c_short), ("dmDefaultSource", ctypes.c_short),
        ("dmPrintQuality", ctypes.c_short), ("dmColor", ctypes.c_short),
        ("dmDuplex", ctypes.c_short), ("dmYResolution", ctypes.c_short),
        ("dmTTOption", ctypes.c_short), ("dmCollate", ctypes.c_short),
        ("dmFormName", ctypes.c_wchar * 32), ("dmLogPixels", wt.WORD),
        ("dmBitsPerPel", wt.DWORD), ("dmPelsWidth", wt.DWORD),
        ("dmPelsHeight", wt.DWORD), ("dmDisplayFlags", wt.DWORD),
        ("dmDisplayFrequency", wt.DWORD), ("dmICMMethod", wt.DWORD),
        ("dmICMIntent", wt.DWORD), ("dmMediaType", wt.DWORD),
        ("dmDitherType", wt.DWORD), ("dmReserved1", wt.DWORD),
        ("dmReserved2", wt.DWORD), ("dmPanningWidth", wt.DWORD),
        ("dmPanningHeight", wt.DWORD),
    ]


u32 = ctypes.windll.user32

DM_PELSWIDTH = 0x00080000
DM_PELSHEIGHT = 0x00100000
DM_DISPLAYFREQUENCY = 0x00400000
DM_BITSPERPEL = 0x00040000
CDS_UPDATEREGISTRY = 0x00000001
CDS_TEST = 0x00000002

DISP_CHANGE_SUCCESSFUL = 0
DISP_CHANGE_RESTART = 1
DISP_CHANGE_FAILED = -1
DISP_CHANGE_BADMODE = -2
DISP_CHANGE_NOTUPDATED = -3
DISP_CHANGE_BADFLAGS = -4
DISP_CHANGE_BADPARAM = -5
DISP_CHANGE_BADDUALVIEW = -6

CODE_MSG = {
    0: "成功",
    1: "需要重启",
    -1: "失败：显卡不支持",
    -2: "模式不支持（该分辨率/刷新率不在 EDID 列表）",
    -3: "无法写入注册表",
    -4: "无效标志",
    -5: "无效参数",
    -6: "双屏模式下不支持",
}


def enum_modes():
    modes = []
    i = 0
    while i < 500:
        dm = DEVMODE(); dm.dmSize = sizeof(DEVMODE)
        if not u32.EnumDisplaySettingsW(None, i, byref(dm)):
            break
        if dm.dmBitsPerPel == 32:
            modes.append((dm.dmPelsWidth, dm.dmPelsHeight, dm.dmDisplayFrequency))
        i += 1
    return modes


def current_mode():
    dm = DEVMODE(); dm.dmSize = sizeof(DEVMODE)
    u32.EnumDisplaySettingsW(None, -1, byref(dm))
    return dm.dmPelsWidth, dm.dmPelsHeight, dm.dmDisplayFrequency


def change_mode(w, h, hz, test_only=False):
    dm = DEVMODE()
    dm.dmSize = sizeof(DEVMODE)
    if not u32.EnumDisplaySettingsW(None, -1, byref(dm)):
        return False, "EnumDisplaySettings 失败"
    dm.dmPelsWidth = w
    dm.dmPelsHeight = h
    dm.dmDisplayFrequency = hz
    dm.dmBitsPerPel = 32
    dm.dmFields = DM_PELSWIDTH | DM_PELSHEIGHT | DM_DISPLAYFREQUENCY | DM_BITSPERPEL

    flags = CDS_TEST if test_only else CDS_UPDATEREGISTRY
    r = u32.ChangeDisplaySettingsW(byref(dm), flags)
    ok = (r == DISP_CHANGE_SUCCESSFUL)
    return ok, CODE_MSG.get(r, f"未知返回码 {r}")


def main(argv):
    ap = argparse.ArgumentParser(description="显示器分辨率调优")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--set", default=None, help="如 1600x900")
    ap.add_argument("--hz", type=int, default=0)
    ap.add_argument("--test", default=None, help="只测试，不应用")
    ap.add_argument("--restore", action="store_true", help="恢复 2560x1440@300")
    ap.add_argument("--out", default=r"D:\gta6\_reports\display_report.json")
    args = ap.parse_args(argv)

    cw, ch, chz = current_mode()
    modes = enum_modes()

    if args.list:
        print(f"当前模式: {cw}x{ch}@{chz}Hz\n")
        by_res = {}
        for w, h, hz in modes:
            by_res.setdefault((w, h), set()).add(hz)
        px = cw * ch
        print(f"{'分辨率':<14}{'刷新率':<40}{'像素量':>8}")
        print("-" * 64)
        for (w, h) in sorted(by_res):
            hzs = sorted(by_res[(w, h)])
            pct = (w * h) / px * 100
            print(f"{w}x{h:<9}{str(hzs):<40}{pct:>6.0f}%")
        return 0

    target = None
    if args.set:
        target = args.set
    elif args.test:
        target = args.test
    elif args.restore:
        target = "2560x1440"

    if not target:
        ap.print_help()
        return 0

    w, h = target.lower().split("x")
    w, h = int(w), int(h)

    avail = sorted(set(hz for ww, hh, hz in modes if ww == w and hh == h))
    if args.hz:
        hz = args.hz
    elif args.restore:
        hz = 300
    elif avail:
        hz = max(avail)
    else:
        hz = chz

    test_only = bool(args.test)
    if not test_only and not avail:
        print(f"警告: {w}x{h} 不在 EDID 原生列表，将由 GPU 缩放（可能模糊）")

    ok, msg = change_mode(w, h, hz, test_only=test_only)
    tag = "测试" if test_only else "应用"
    print(f"[{tag}] {w}x{h}@{hz}Hz -> {'成功' if ok else '失败'}: {msg}")

    result = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "before": f"{cw}x{ch}@{chz}",
        "target_requested": f"{w}x{h}@{hz}",
        "test_only": test_only,
        "ok": ok,
        "message": msg,
        "available_refresh": avail,
    }

    if ok and not test_only:
        time.sleep(1)
        nw, nh, nhz = current_mode()
        result["after"] = f"{nw}x{nh}@{nhz}"
        result["pixel_ratio_vs_2560x1440"] = round((nw * nh) / (2560 * 1440) * 100, 1)
        print(f"确认: {nw}x{nh}@{nhz}Hz  =  2560x1440 像素量的 "
              f"{result['pixel_ratio_vs_2560x1440']}%")

    try:
        os.makedirs(os.path.dirname(args.out), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        print("报告 ->", args.out)
    except Exception as e:
        print("报告写入失败:", e)

    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
