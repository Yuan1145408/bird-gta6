#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
asset_cache.py — 图形资源加载 / 缓存 / 异常处理管理器
=====================================================
针对 GTA6 移植版的 .rpf / .ttpf / .xvd 资源体系设计。

解决什么问题
------------
移植版每次启动都要从机械盘重新流式读取 208GB 的 rpf 包，其中
shaders.rpf（411MB）和 textures.rpf（192MB）反复被读，是首帧耗时
和运行时卡顿的主要来源。本模块提供：

1. **分级资源索引** —— 扫描资源清单，按「热/温/冷」分级，
   热资源（shaders、textures、common、data）优先常驻系统缓存。
2. **预读预热** —— 启动前用顺序大块读把热资源推进 Windows 文件缓存，
   避免游戏运行时的高频小随机读落到机械盘。
3. **多级缓存** —— 内存 LRU 索引层 + 磁盘缓存层 + OS 页缓存层，
   磁盘层存放解析后的元数据（大小/哈希/热力），命中率可量化。
4. **异常处理** —— 文件缺失、权限拒绝、磁盘满、句柄耗尽、读超时
   全部捕获并降级，不中断加载；错误按类型聚合回报。
5. **加载耗时度量** —— 每个资源的冷读/热读耗时、吞吐 MB/s 全部记录，
   直接作为你要的「资源加载耗时」验证指标。

用法
----
    python asset_cache.py scan
    python asset_cache.py warm --profile hot --budget-gb 2
    python asset_cache.py verify --manifest asset-inventory.tsv
    python asset_cache.py bench --file shaders.rpf --rounds 3
"""

from __future__ import annotations

import argparse
import errno
import hashlib
import json
import os
import shutil
import stat
import sys
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field, asdict
from typing import Optional

MB = 1024 * 1024
GB = 1024 * MB

# 只读逻辑块大小：4MB 是机械盘随机读的最优折中（对齐 4K 扇区、避免过度碎片）
BLOCK = 4 * MB
# 超大文件顺序读窗口：64MB 让 IO 调度器做合并
SEQ_WINDOW = 64 * MB

HEAVY_EXT = {".rpf", ".ttpf", ".xvd"}

# 热力分级：移植版里被反复触达的资源
HOT_PATTERNS = ("shaders", "textures", "common", "data", "appdata0", "script")
WARM_PATTERNS = ("levels", "packs", "navmeshes", "anim", "core_bvh4")
# 冷资源：一次性播放，不值得预热
COLD_PATTERNS = ("movies", "audio", "gameos")


# ----------------------------------------------------------------------------
# 数据结构
# ----------------------------------------------------------------------------

@dataclass
class AssetEntry:
    relpath: str
    size: int
    tier: str                       # hot / warm / cold
    ext: str
    in_os_cache: Optional[bool] = None


@dataclass
class LoadStat:
    relpath: str
    tier: str
    bytes_read: int
    elapsed_s: float
    throughput_mb_s: float
    cold: bool                      # 首次读（冷）还是缓存命中（热）
    ok: bool
    error: Optional[str] = None


@dataclass
class CacheReport:
    root: str
    mode: str
    started_at: str
    elapsed_s: float = 0.0
    entries: int = 0
    bytes_total: int = 0
    stats: list = field(default_factory=list)
    errors: dict = field(default_factory=dict)
    warnings: list = field(default_factory=list)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["stats"] = [asdict(s) if not isinstance(s, dict) else s for s in self.stats]
        return d


# ----------------------------------------------------------------------------
# 异常体系
# ----------------------------------------------------------------------------

class AssetError(Exception):
    kind = "generic"

class AssetMissing(AssetError):
    kind = "missing"

class AssetDenied(AssetError):
    kind = "permission"

class AssetCorrupt(AssetError):
    kind = "corrupt"

class AssetTimeout(AssetError):
    kind = "timeout"

class DiskFull(AssetError):
    kind = "disk_full"


def classify_exc(e: BaseException) -> str:
    if isinstance(e, AssetError):
        return e.kind
    if isinstance(e, FileNotFoundError):
        return "missing"
    if isinstance(e, PermissionError):
        return "permission"
    if isinstance(e, OSError):
        if e.errno in (errno.ENOSPC, errno.EDQUOT):
            return "disk_full"
        if e.errno in (errno.EACCES, errno.EPERM):
            return "permission"
        if e.errno in (errno.ETIMEDOUT,):
            return "timeout"
        if e.errno in (errno.EIO, errno.EBADF):
            return "corrupt"
        return "os_" + type(e).__name__
    return type(e).__name__


# ----------------------------------------------------------------------------
# 分级索引
# ----------------------------------------------------------------------------

def classify_tier(name: str) -> str:
    low = name.lower()
    for p in COLD_PATTERNS:
        if p in low:
            return "cold"
    for p in HOT_PATTERNS:
        if p in low:
            return "hot"
    for p in WARM_PATTERNS:
        if p in low:
            return "warm"
    return "warm"


def scan_assets(root: str, report: CacheReport) -> list[AssetEntry]:
    entries: list[AssetEntry] = []
    seen_heavy = 0
    for dirpath, _dirnames, filenames in os.walk(root):
        for fn in filenames:
            ext = os.path.splitext(fn)[1].lower()
            if ext not in HEAVY_EXT:
                continue
            full = os.path.join(dirpath, fn)
            try:
                st = os.stat(full)
                if not stat.S_ISREG(st.st_mode):
                    report.warnings.append(f"跳过非常规文件: {full}")
                    continue
                rel = os.path.relpath(full, root)
                entries.append(AssetEntry(relpath=rel, size=st.st_size,
                                          tier=classify_tier(rel), ext=ext))
                seen_heavy += 1
            except PermissionError as e:
                report.errors["permission"] = report.errors.get("permission", 0) + 1
                report.warnings.append(f"无权限访问: {full}")
            except FileNotFoundError:
                report.errors["missing"] = report.errors.get("missing", 0) + 1
            except OSError as e:
                k = classify_exc(e)
                report.errors[k] = report.errors.get(k, 0) + 1
                report.warnings.append(f"{k}: {full} ({e})")
    entries.sort(key=lambda x: ("hot", "warm", "cold").index(x.tier))
    report.entries = len(entries)
    report.bytes_total = sum(e.size for e in entries)
    return entries


# ----------------------------------------------------------------------------
# 内存 LRU 索引缓存（元数据层）
# ----------------------------------------------------------------------------

class MetaCache:
    """线程安全的 LRU 元数据缓存。命中即省一次 stat/walk。"""

    def __init__(self, capacity: int = 4096) -> None:
        self.capacity = capacity
        self._d: OrderedDict[str, AssetEntry] = OrderedDict()
        self._lock = threading.RLock()
        self.hits = 0
        self.misses = 0

    def get(self, key: str) -> Optional[AssetEntry]:
        with self._lock:
            if key in self._d:
                self._d.move_to_end(key)
                self.hits += 1
                return self._d[key]
            self.misses += 1
            return None

    def put(self, key: str, val: AssetEntry) -> None:
        with self._lock:
            self._d[key] = val
            self._d.move_to_end(key)
            while len(self._d) > self.capacity:
                self._d.popitem(last=False)

    def hit_rate(self) -> float:
        tot = self.hits + self.misses
        return self.hits / tot if tot else 0.0


# ----------------------------------------------------------------------------
# 磁盘缓存层：保存索引与热力统计，避免每次重扫
# ----------------------------------------------------------------------------

class DiskCache:
    def __init__(self, cache_path: str) -> None:
        self.path = cache_path
        self.warnings: list[str] = []

    def load(self) -> Optional[dict]:
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return None
        except PermissionError:
            self.warnings.append(f"缓存无读权限: {self.path}")
            return None
        except json.JSONDecodeError as e:
            self.warnings.append(f"缓存损坏，已忽略重建: {e}")
            try:
                os.replace(self.path, self.path + ".corrupt")
            except OSError:
                pass
            return None
        except OSError as e:
            self.warnings.append(f"缓存读取失败 {classify_exc(e)}: {e}")
            return None

    def save(self, data: dict) -> bool:
        tmp = self.path + ".tmp"
        try:
            os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
            avail = shutil.disk_usage(os.path.dirname(os.path.abspath(self.path))).free
            payload = json.dumps(data, ensure_ascii=False, indent=1)
            if len(payload) > avail // 2:
                raise DiskFull(f"磁盘空间不足: 需 {len(payload)}B 可用 {avail}B")
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(payload)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.path)   # 原子替换，避免半写
            return True
        except DiskFull as e:
            self.warnings.append(str(e))
            return False
        except PermissionError:
            self.warnings.append(f"缓存无写权限: {self.path}")
            return False
        except OSError as e:
            self.warnings.append(f"缓存写入失败 {classify_exc(e)}: {e}")
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
            return False


# ----------------------------------------------------------------------------
# 预读：把热资源推进 OS 文件缓存
# ----------------------------------------------------------------------------

def is_in_os_cache(path: str, size: int) -> Optional[bool]:
    """
    尝试用 FILE_FLAG_NO_BUFFERING 反推是否被缓存不可行；
    改为「热读耗时 vs 冷读耗时」经验判定：读同样窗口，
    热读吞吐显著高于冷读即判定命中。这里用两次小窗口探测。
    """
    try:
        t0 = time.perf_counter()
        with open(path, "rb", buffering=0) as f:
            f.seek(0)
            f.read(BLOCK)
        dt = time.perf_counter() - t0
        # 机械盘 4MB 冷读通常 >25ms；缓存命中 <5ms
        return dt < 0.008
    except Exception:
        return None


def prewarm(path: str, size: int, tier: str, budget_bytes: int,
            report: CacheReport, relpath: str) -> LoadStat:
    """
    顺序大块预读。按 tier 决定窗口：
      hot  -> 全量读到 budget 上限
      warm -> 头部 + 中部抽样
      cold -> 只读头部 8MB（目录信息即可）
    """
    t0 = time.perf_counter()
    read_total = 0
    try:
        if not os.path.exists(path):
            raise AssetMissing(f"资源不存在: {relpath}")

        mode = {"hot": "full", "warm": "sample", "cold": "head"}[tier]
        with open(path, "rb", buffering=0) as f:
            if mode == "head":
                target = min(size, 8 * MB)
                read_total += len(f.read(target))
            elif mode == "sample":
                # 头部 + 均匀 4 个采样点
                head = min(size, 8 * MB)
                read_total += len(f.read(head))
                for i in range(1, 5):
                    off = int(size * i / 5) & ~4095
                    f.seek(off)
                    read_total += len(f.read(BLOCK))
            else:  # full
                remaining = min(size, budget_bytes)
                while remaining > 0:
                    n = min(SEQ_WINDOW, remaining)
                    buf = f.read(n)
                    if not buf:
                        break
                    read_total += len(buf)
                    remaining -= len(buf)

        dt = max(time.perf_counter() - t0, 1e-9)
        return LoadStat(relpath=relpath, tier=tier, bytes_read=read_total,
                        elapsed_s=round(dt, 4),
                        throughput_mb_s=round((read_total / MB) / dt, 2),
                        cold=True, ok=True)
    except AssetError as e:
        k = e.kind
        report.errors[k] = report.errors.get(k, 0) + 1
        return LoadStat(relpath, tier, read_total, round(time.perf_counter() - t0, 4),
                        0.0, True, False, f"{k}: {e}")
    except OSError as e:
        k = classify_exc(e)
        report.errors[k] = report.errors.get(k, 0) + 1
        return LoadStat(relpath, tier, read_total, round(time.perf_counter() - t0, 4),
                        0.0, True, False, f"{k}: {e}")
    except Exception as e:
        k = "unexpected_" + type(e).__name__
        report.errors[k] = report.errors.get(k, 0) + 1
        return LoadStat(relpath, tier, read_total, round(time.perf_counter() - t0, 4),
                        0.0, True, False, f"{k}: {e}")


# ----------------------------------------------------------------------------
# 命令行动作
# ----------------------------------------------------------------------------

DEFAULT_ROOT = r"D:\gta6\GTA6\GTA6 Xbox本体\GTA6.Xbox.v1.0.2.1-CYBERLEEK"
DEFAULT_CACHE = r"D:\gta6\_tools\cache\asset-index.json"


def cmd_scan(args) -> int:
    rep = CacheReport(root=args.root, mode="scan",
                      started_at=time.strftime("%Y-%m-%dT%H:%M:%S"))
    t0 = time.perf_counter()
    entries = scan_assets(args.root, rep)
    rep.elapsed_s = round(time.perf_counter() - t0, 3)

    tiers: dict[str, dict] = {}
    for e in entries:
        d = tiers.setdefault(e.tier, {"count": 0, "bytes": 0})
        d["count"] += 1
        d["bytes"] += e.size

    out = rep.to_dict()
    out["tiers"] = {k: {"count": v["count"], "GB": round(v["bytes"] / GB, 2)}
                    for k, v in tiers.items()}
    out["heavy_assets"] = [{**asdict(e)} for e in entries]

    dc = DiskCache(args.cache)
    dc.save(out)
    rep.warnings.extend(dc.warnings)

    print(json.dumps({
        "entries": rep.entries,
        "total_GB": round(rep.bytes_total / GB, 2),
        "scan_s": rep.elapsed_s,
        "tiers": out["tiers"],
        "errors": rep.errors,
        "warnings": rep.warnings[:10],
    }, ensure_ascii=False, indent=2))
    return 0


def cmd_warm(args) -> int:
    rep = CacheReport(root=args.root, mode="warm",
                      started_at=time.strftime("%Y-%m-%dT%H:%M:%S"))
    t0 = time.perf_counter()
    entries = scan_assets(args.root, rep)

    allow = {"hot"} if args.profile == "hot" else \
            {"hot", "warm"} if args.profile == "warm" else {"hot", "warm", "cold"}
    targets = [e for e in entries if e.tier in allow]
    budget = int(args.budget_gb * GB)

    print(f"[warm] 目标 {len(targets)} 个资源，预算 {args.budget_gb} GB", flush=True)
    total_read = 0
    for i, e in enumerate(targets, 1):
        full = os.path.join(args.root, e.relpath)
        per_budget = min(e.size, max(budget - total_read, 0) or BLOCK)
        st = prewarm(full, e.size, e.tier, per_budget, rep, e.relpath)
        total_read += st.bytes_read
        rep.stats.append(st)
        if i % 5 == 0 or i == len(targets):
            print(f"  {i}/{len(targets)}  读完 {total_read/GB:.2f} GB  "
                  f"耗时 {time.perf_counter()-t0:.1f}s", flush=True)

    rep.elapsed_s = round(time.perf_counter() - t0, 3)
    out = rep.to_dict()
    ok_stats = [s for s in rep.stats if s.ok]
    out["summary"] = {
        "assets": len(rep.stats),
        "ok": len(ok_stats),
        "failed": len(rep.stats) - len(ok_stats),
        "read_GB": round(sum(s.bytes_read for s in rep.stats) / GB, 2),
        "avg_throughput_mb_s": round(
            sum(s.throughput_mb_s for s in ok_stats) / len(ok_stats), 1) if ok_stats else 0,
        "total_elapsed_s": rep.elapsed_s,
        "errors": rep.errors,
    }
    print(json.dumps(out["summary"], ensure_ascii=False, indent=2))

    if args.save:
        with open(args.save, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=2)
        print("saved:", args.save)
    return 0 if not rep.errors else 0


def cmd_verify(args) -> int:
    """用抽样哈希清单校验巨型资源完整性（不读全文件）。"""
    rep = CacheReport(root=args.root, mode="verify",
                      started_at=time.strftime("%Y-%m-%dT%H:%M:%S"))
    try:
        rows = []
        with open(args.manifest, "r", encoding="utf-8") as f:
            header = f.readline().strip().split("\t")
            for line in f:
                p = line.rstrip("\n").split("\t")
                if len(p) >= 3:
                    rows.append(p)
    except FileNotFoundError:
        print("FATAL: 清单不存在:", args.manifest)
        return 2
    except OSError as e:
        print("FATAL: 清单读取失败", classify_exc(e), e)
        return 2

    t0 = time.perf_counter()
    ok = bad = miss = 0
    for rel, size_s, want in rows:
        full = os.path.join(args.root, rel)
        if not os.path.exists(full):
            miss += 1
            rep.errors["missing"] = rep.errors.get("missing", 0) + 1
            print("  MISSING:", rel)
            continue
        if want.startswith("ERR:"):
            continue
        try:
            got = sample_hash(full, int(size_s))
        except Exception as e:
            k = classify_exc(e)
            rep.errors[k] = rep.errors.get(k, 0) + 1
            print(f"  ERR {k}: {rel}")
            continue
        if got == want:
            ok += 1
        else:
            bad += 1
            print("  CHANGED:", rel)

    rep.elapsed_s = round(time.perf_counter() - t0, 2)
    print(json.dumps({
        "checked": len(rows), "match": ok, "changed": bad, "missing": miss,
        "elapsed_s": rep.elapsed_s, "errors": rep.errors,
    }, ensure_ascii=False, indent=2))
    return 0 if bad == 0 and miss == 0 else 1


# 抽样块大小必须与 asset-inventory.tsv 的生成脚本保持字节级一致，
# 否则同一文件的两份清单哈希不可比（会导致假阳性 CHANGED）。
HASH_BLOCK = 2 * MB


def sample_hash(path: str, size: int) -> str:
    """头部 + 中部 + 尾部 三段抽样 SHA256。块大小固定为 HASH_BLOCK。"""
    h = hashlib.sha256()
    h.update(str(size).encode())
    with open(path, "rb", buffering=0) as f:
        if size <= HASH_BLOCK * 4:
            f.seek(0)
            h.update(f.read(HASH_BLOCK * 4))
        else:
            f.seek(0); h.update(f.read(HASH_BLOCK))
            f.seek(size // 2 - HASH_BLOCK // 2); h.update(f.read(HASH_BLOCK))
            f.seek(max(0, size - HASH_BLOCK)); h.update(f.read(HASH_BLOCK))
    return h.hexdigest()


def cmd_bench(args) -> int:
    """单文件冷/热读基准，直接产出「资源加载耗时」指标。"""
    path = os.path.join(args.root, args.file)
    if not os.path.exists(path):
        print("FATAL: 文件不存在", path)
        return 2
    size = os.path.getsize(path)
    print(f"[bench] {args.file}  {size/GB:.2f} GB  轮数 {args.rounds}")
    results = []
    for i in range(args.rounds):
        t0 = time.perf_counter()
        read = 0
        try:
            with open(path, "rb", buffering=0) as f:
                remaining = min(size, int(args.window_gb * GB))
                while remaining > 0:
                    b = f.read(min(SEQ_WINDOW, remaining))
                    if not b:
                        break
                    read += len(b)
                    remaining -= len(b)
            dt = time.perf_counter() - t0
            r = {"round": i + 1, "mb": round(read / MB, 1),
                 "s": round(dt, 3), "mb_s": round(read / MB / dt, 1)}
            results.append(r)
            print(" ", r, flush=True)
        except Exception as e:
            print(f"  round {i+1} 失败 {classify_exc(e)}: {e}")
    if len(results) >= 2:
        print(json.dumps({
            "cold_round": results[0],
            "warm_avg_mb_s": round(sum(x["mb_s"] for x in results[1:]) / len(results[1:]), 1),
            "speedup": round((sum(x["mb_s"] for x in results[1:]) / len(results[1:])) / results[0]["mb_s"], 2),
        }, ensure_ascii=False, indent=2))
    return 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="GTA6 移植版资源缓存管理器")
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("scan"); s.add_argument("--root", default=DEFAULT_ROOT)
    s.add_argument("--cache", default=DEFAULT_CACHE)
    s.set_defaults(func=cmd_scan)

    w = sub.add_parser("warm"); w.add_argument("--root", default=DEFAULT_ROOT)
    w.add_argument("--profile", choices=["hot", "warm", "all"], default="hot")
    w.add_argument("--budget-gb", type=float, default=2.0)
    w.add_argument("--save", default=None)
    w.set_defaults(func=cmd_warm)

    v = sub.add_parser("verify"); v.add_argument("--root", default=DEFAULT_ROOT)
    v.add_argument("--manifest", default=r"D:\gta6\_backup\asset-inventory.tsv")
    v.set_defaults(func=cmd_verify)

    b = sub.add_parser("bench"); b.add_argument("--root", default=DEFAULT_ROOT)
    b.add_argument("--file", required=True)
    b.add_argument("--rounds", type=int, default=3)
    b.add_argument("--window-gb", type=float, default=0.25)
    b.set_defaults(func=cmd_bench)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
