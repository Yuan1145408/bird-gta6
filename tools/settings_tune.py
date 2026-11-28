#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
settings_tune.py — GTA6 移植版 settings.xml 性能调优器
======================================================
直接改游戏内画质配置，是真正能让 GPU 开始干活的地方。

背景
----
13 号项目 crashes.log 实测崩溃：
    host GPU failure: a command list did not close
    (0x8007000E = E_OUTOFMEMORY)
原因是 D3D12 命令列表分配失败 —— 游戏按 2560x1440 + 最高画质
+ 光追阴影向 8GB 显存要资源，要不到就卡死。

档位
----
  ultra_low   1600x900  关光追/关阴影/关后效/低 LOD     <- 8GB 卡救命档
  low         1920x1080 关光追/低阴影/关后效
  medium      1920x1080 关光追/中阴影
  restore     原样恢复（从备份读）

用法
----
    python settings_tune.py --project 13 --preset ultra_low
    python settings_tune.py --project 13 --preset restore
    python settings_tune.py --project 13 --show
"""

import argparse
import os
import re
import shutil
import sys
import time
from xml.etree import ElementTree as ET

PROJ_ROOT = r"D:\gta6\GTA6\移植启动器-11.27整合版\移植启动器-整合版\state\projects"
BACKUP_DIR = r"D:\gta6\_backup\settings-backup"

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

TITLE_ID = "7952987A"


def settings_path(proj: str) -> str:
    d = PROJECTS.get(proj)
    if not d:
        raise ValueError(f"未知项目 {proj}")
    return os.path.join(PROJ_ROOT, d, "data", TITLE_ID, "storage", "settings", "settings.xml")


# ---------------------------------------------------------------------------
# 各档位要设置的值（路径 -> 值）
# ---------------------------------------------------------------------------

PRESETS = {
    "ultra_low": {
        # 视频：直接吃 1600x900
        "video/resolutionFullscreen/width": "1600",
        "video/resolutionFullscreen/height": "900",
        "video/frameRateLimit": "60",
        "video/vSync": "0",              # 关垂直同步，减少等待
        "video/tripleBuffered": "false",
        "video/refreshRate/numerator": "144",
        "video/refreshRate/denominator": "1",
        "video/uiOverlay": "false",
        # 基础画质
        "graphics/graphicsQualityPreset": "0.000000",
        "graphics/desiredFPS": "60",
        "graphics/anisotropicFiltering": "0",
        "graphics/gamma": "15",
        "graphics/hdr": "false",
        "graphics/fsrQuality": "2",
        # 高级画质：能关的全关
        "advancedGraphics/asyncComputeEnabled": "true",   # 保留，异步计算有助吞吐
        "advancedGraphics/damageModelsEnabled": "false",
        "advancedGraphics/decorationResolutionShift": "4",
        "advancedGraphics/directionalScreenSpaceShadowQuality": "0.000000",
        "advancedGraphics/fsrSharpen": "0.000000",
        "advancedGraphics/grassLod": "0.000000",
        "advancedGraphics/lodScale": "0.500000",
        "advancedGraphics/texLodScale_Global": "2.000000",
        "advancedGraphics/texLodScale_Mat_High": "1.000000",
        "advancedGraphics/texLodScale_Mat_Med": "2.000000",
        "advancedGraphics/texLodScale_Mat_Low": "4.000000",
        "advancedGraphics/texLodScale_Buildings": "4.000000",
        "advancedGraphics/texLodScale_Objects": "4.000000",
        "advancedGraphics/texLodScale_HD": "8.000000",
        "advancedGraphics/texLodScale_OrphanHD": "8.000000",
        "advancedGraphics/texLodScale_LOD": "4.000000",
        "advancedGraphics/texLodScale_SLOD1": "8.000000",
        "advancedGraphics/texLodScale_SLOD2": "16.000000",
        "advancedGraphics/texLodScale_SLOD3": "32.000000",
        "advancedGraphics/texLodScale_SLOD4": "64.000000",
        "advancedGraphics/smallCullThreshold": "2.000000",
        "advancedGraphics/maxTexUpgradesPerFrame": "1",
        "advancedGraphics/lensFlaresScreenResDivExponent": "2",
        "advancedGraphics/motionBlur": "false",
        "advancedGraphics/motionBlurLimit": "0.000000",
        "advancedGraphics/motionBlurScale": "0.000000",
        "advancedGraphics/rtLODLightShadows": "false",
        "advancedGraphics/rtDynamicShadows": "false",     # 关键：关光追阴影
        "advancedGraphics/shadowAlphaTintedShadows": "false",
        "advancedGraphics/shadowLongShadows": "false",
        "advancedGraphics/shadowParticleShadows": "false",
        "advancedGraphics/sharpenEnabled": "false",
        "advancedGraphics/sharpenIntensity": "0.000000",
        "advancedGraphics/ssroSampleCount": "1",
        "advancedGraphics/transferQueuesEnabled": "true",
        "advancedGraphics/treeTessellationEnabled": "false",
        "advancedGraphics/vehicleLodBias": "4.000000",
        "advancedGraphics/vehicleHDCount": "0",
        "advancedGraphics/volumetricsRaymarchResolutionUnclamped": "false",
        "advancedGraphics/waterReflectionResX": "256",
        "advancedGraphics/waterReflectionResY": "128",
        "advancedGraphics/waterReflectionSSR": "false",
        "advancedGraphics/worldHeightShadowQuality": "0.000000",
        "advancedGraphics/mapMSAA": "false",
        "advancedGraphics/vrsEnabled": "true",            # 可变着色率，省算力
        "advancedGraphics/manualMipBias": "2.000000",
    },
    "low": {
        "video/resolutionFullscreen/width": "1920",
        "video/resolutionFullscreen/height": "1080",
        "video/frameRateLimit": "60",
        "video/vSync": "0",
        "video/tripleBuffered": "false",
        "graphics/desiredFPS": "60",
        "advancedGraphics/rtDynamicShadows": "false",
        "advancedGraphics/motionBlur": "false",
        "advancedGraphics/sharpenEnabled": "false",
        "advancedGraphics/waterReflectionSSR": "false",
        "advancedGraphics/grassLod": "0.500000",
        "advancedGraphics/lodScale": "0.750000",
        "advancedGraphics/texLodScale_Global": "1.500000",
        "advancedGraphics/maxTexUpgradesPerFrame": "2",
        "advancedGraphics/smallCullThreshold": "1.500000",
        "advancedGraphics/vrsEnabled": "true",
    },
    "medium": {
        "video/resolutionFullscreen/width": "1920",
        "video/resolutionFullscreen/height": "1080",
        "video/frameRateLimit": "60",
        "video/vSync": "0",
        "graphics/desiredFPS": "60",
        "advancedGraphics/rtDynamicShadows": "false",
        "advancedGraphics/motionBlur": "false",
        "advancedGraphics/vrsEnabled": "true",
    },
}


def find_node(root, path):
    """按 'a/b/c' 路径找节点。"""
    node = root
    for part in path.split("/"):
        nxt = node.find(part)
        if nxt is None:
            return None
        node = nxt
    return node


def read_value(root, path):
    n = find_node(root, path)
    if n is None:
        return None
    return n.get("value")


def set_value(root, path, value):
    """设置值；节点不存在则按路径创建。返回 (ok, old, created)。"""
    parts = path.split("/")
    node = root
    created = False
    for i, part in enumerate(parts):
        nxt = node.find(part)
        if nxt is None:
            nxt = ET.SubElement(node, part)
            created = True
        node = nxt
    old = node.get("value")
    node.set("value", value)
    return True, old, created


def load_xml(path):
    # 保留原始声明，用 ElementTree 解析（不依赖第三方）
    with open(path, "rb") as f:
        raw = f.read()
    root = ET.fromstring(raw)
    return root, raw


def save_xml(path, root, original_bytes):
    """写回，保持 UTF-8 声明与缩进风格。"""
    tmp = path + ".tmp"
    # 手工格式化，保持两空格缩进 + 与原始风格一致
    def serialize(elem, level=0):
        pad = "  " * level
        out = []
        if len(elem) == 0:
            attrs = " " + " ".join(f'{k}="{v}"' for k, v in elem.attrib.items()) if elem.attrib else ""
            out.append(f"{pad}<{elem.tag}{attrs} />")
        else:
            attrs = " " + " ".join(f'{k}="{v}"' for k, v in elem.attrib.items()) if elem.attrib else ""
            out.append(f"{pad}<{elem.tag}{attrs}>")
            for child in elem:
                out.append(serialize(child, level + 1))
            out.append(f"{pad}</{elem.tag}>")
        return "\n".join(out)

    body = serialize(root)
    text = '<?xml version="1.0" encoding="UTF-8"?>\n\n' + body + "\n"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def cmd_show(proj):
    p = settings_path(proj)
    if not os.path.exists(p):
        print(f"不存在: {p}")
        return 1
    root, _ = load_xml(p)
    print(f"=== 项目 {proj} settings.xml ===")
    print(f"路径: {p}\n")
    keys = [
        ("video/resolutionFullscreen/width", "渲染宽度"),
        ("video/resolutionFullscreen/height", "渲染高度"),
        ("video/frameRateLimit", "帧率上限"),
        ("video/vSync", "垂直同步"),
        ("video/refreshRate/numerator", "刷新率分子"),
        ("graphics/desiredFPS", "目标FPS"),
        ("graphics/graphicsQualityPreset", "画质预设"),
        ("advancedGraphics/rtDynamicShadows", "光追动态阴影"),
        ("advancedGraphics/motionBlur", "动态模糊"),
        ("advancedGraphics/sharpenEnabled", "锐化"),
        ("advancedGraphics/texLodScale_Global", "全局贴图LOD"),
        ("advancedGraphics/lodScale", "LOD缩放"),
        ("advancedGraphics/maxTexUpgradesPerFrame", "每帧贴图升级"),
        ("advancedGraphics/vrsEnabled", "可变着色率"),
        ("advancedGraphics/waterReflectionSSR", "水面反射SSR"),
    ]
    for path, label in keys:
        v = read_value(root, path)
        print(f"  {label:16s} ({path.split('/')[-1]:32s}) = {v}")
    return 0


def cmd_apply(proj, preset, dry=False):
    p = settings_path(proj)
    if not os.path.exists(p):
        print(f"FATAL: 配置文件不存在 {p}")
        return 2

    # 备份
    os.makedirs(BACKUP_DIR, exist_ok=True)
    bk = os.path.join(BACKUP_DIR, f"{proj}-settings.before-{preset}.xml")
    if not os.path.exists(bk):
        shutil.copy2(p, bk)
        print(f"备份 -> {bk}")

    root, raw = load_xml(p)

    if preset == "restore":
        src = os.path.join(BACKUP_DIR, f"{proj}-settings.orig.xml")
        if not os.path.exists(src):
            print(f"FATAL: 原始备份不存在 {src}")
            return 2
        shutil.copy2(src, p)
        print(f"已恢复原始配置: {src} -> {p}")
        return 0

    values = PRESETS.get(preset)
    if not values:
        print(f"FATAL: 未知档位 {preset}，可选: {', '.join(PRESETS)}")
        return 2

    changed, created, missing = [], [], []
    for path, val in values.items():
        ok, old, is_new = set_value(root, path, val)
        if is_new:
            created.append(path)
        if old != val:
            changed.append((path, old, val))

    print(f"\n=== 项目 {proj} -> {preset} ===")
    print(f"  共 {len(values)} 项，实际修改 {len(changed)} 项，新建 {len(created)} 项")
    for path, old, new in changed[:40]:
        print(f"    {path.split('/')[-1]:34s} {str(old):>10s} -> {new}")
    if len(changed) > 40:
        print(f"    ... 还有 {len(changed)-40} 项")
    if created:
        print(f"  新建节点: {created}")

    if dry:
        print("\n[dry-run] 未写盘")
        return 0

    save_xml(p, root, raw)
    print(f"\n已写入: {p}")

    # 验证
    root2, _ = load_xml(p)
    w = read_value(root2, "video/resolutionFullscreen/width")
    h = read_value(root2, "video/resolutionFullscreen/height")
    rt = read_value(root2, "advancedGraphics/rtDynamicShadows")
    print(f"验证: 渲染 {w}x{h}, 光追阴影={rt}")
    return 0


def cmd_test_all(dry=False):
    """对所有 13 个项目的配置文件做只读检查。"""
    print("=== 所有项目 settings.xml 状态 ===")
    for proj in sorted(PROJECTS):
        p = settings_path(proj)
        if not os.path.exists(p):
            print(f"  {proj} : 无配置文件")
            continue
        try:
            root, _ = load_xml(p)
            w = read_value(root, "video/resolutionFullscreen/width")
            h = read_value(root, "video/resolutionFullscreen/height")
            rt = read_value(root, "advancedGraphics/rtDynamicShadows")
            print(f"  {proj} : {w}x{h}  光追阴影={rt}")
        except Exception as e:
            print(f"  {proj} : 解析失败 {e}")
    return 0


def main(argv):
    ap = argparse.ArgumentParser(description="GTA6 移植版 settings.xml 调优")
    ap.add_argument("--project", default="13", help="项目编号 01-13")
    ap.add_argument("--preset", default="ultra_low",
                    choices=list(PRESETS) + ["restore"])
    ap.add_argument("--show", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--list-projects", action="store_true")
    args = ap.parse_args(argv)

    if args.list_projects:
        return cmd_test_all()
    if args.show:
        return cmd_show(args.project)
    return cmd_apply(args.project, args.preset, dry=args.dry_run)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
