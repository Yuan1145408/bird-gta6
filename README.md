# bird-gta6

Free PC GTA 6 is available here.
You can play it on your PC at no cost.

---

## 这是什么

GTA6 Xbox Series 版本在 PC 上的移植版（VIctory 兼容层）**调优工具集与实测数据**。

包含：性能探针、显存管理、环境变量调优、一键启动器，以及完整的诊断报告。

**不含任何游戏文件，也不含 NVIDIA/AMD 的专有组件。** 你需要自己拥有游戏本体。

---

## 硬件实测环境

| 项目 | 配置 |
|---|---|
| 操作系统 | Windows 11 家庭版 26200 |
| 处理器 | Intel Core i7-14700KF（20 核 / 28 线程，8P+12E） |
| 显卡 | NVIDIA GeForce RTX 5060 Ti 8GB |
| 驱动 | 621.40 |
| 内存 | 16 GB DDR4-2666 单通道 |
| 磁盘 | Kingston SNV3S1000G NVMe |
| 显示 | 2560×1440 |

---

## 核心结论（实测）

### RTX 5060 Ti 8GB 上的真实表现

| 场景 | 帧时间 | FPS |
|---|---|---|
| 加载画面 / 菜单 | 33 ms | 30 |
| 实际游戏场景 | **350-500 ms** | **2-3** |

**移植器作者自己在 RTX 5070 Ti 12GB 上的官方记录：**

```
docs/findings.md
"Series X, in the world: 383-410 ms median"
```

换算：**2.4-2.6 FPS**。

作者原话：
```
"never means — the same run's own fps average has read 7.76
 where its median read 2.44"
```

**均值会骗人，中位数才是真实的。**

### 根本原因（作者文档确认）

```
"Inside preparing, the largest single item is a settle waiting for the card
 — 226-326 ms — and a microsecond breakdown by what was read shows it is
 all one thing: a fill of upload memory.
 The blame line then names the blocker: a fill of 0x20 bytes waits for
 shader writes declared over 0x11600000+0xae00000 — 174 MB."
```

**一次 32 字节的上传填充，必须等待 174MB 范围上的着色器写入完成。**

```
"That range is the view's own extent, not an over-wide guess,
 so tightening it is not available"
```

**这个范围是必须的，无法收窄。**

---

## 关键发现：VIEW_LIMIT 是二元开关

实测数据：

| VIEW_LIMIT | draws/frame | FPS | 画面 |
|---|---|---|---|
| 1024 | 7 | 29 | **空白** |
| 4096 | 7 | 26.6 | 空白 |
| 16384 | 7 | 31.1 | 空白 |
| 262144 | 7 | 28.7 | 空白 |
| 999999 | 7 | 28.1 | 空白 |
| **1000000** | **5000** | **1.8** | **完整** |

**只差 1，结果完全不同。**

```
VIEW_LIMIT == 1000000 → 走完整渲染路径 → draws 5000 → 1.8 FPS
VIEW_LIMIT != 1000000 → 走降级路径   → draws 7    → 28 FPS（但画面空白）
```

原因（源码）：

```rust
// 移植器原生 ViewHeap 容量是硬编码的 1000000
"host view heaps hold 1000000 views; view indices are clamped to the null slot"
```

**设成别的值，描述符表很快耗尽，绝大多数 draw 被丢弃。**

---

## 试过但无效的方案（诚实记录）

| 方案 | 结果 |
|---|---|
| 降分辨率 2560×1440 → 1600×900 → 1280×720 | 无改善，画质变差 |
| 关光追 / 关阴影 / 关后效 | 无改善 |
| 纹理预算 3072MB → 1536MB → 512MB | 显存降至 4.7GB，帧率不变 |
| 预编译 25776 个着色器 | 无改善 |
| 预编译 2390 个管线 | 前 55 秒 30FPS，之后仍掉到 3 |
| DLSS 超分 | 作者实测：400ms vs 399ms，无效 |
| 关阴影（省 44ms GPU） | 5.02 → 6.46 fps，画面发黑 |
| 换管线组（GPU 快 21%） | 2.40 → 2.40 fps |
| 锁线程分片（GPU 快 24%） | 2.44 → 2.36 fps |
| `VICTORY_FILL_TITLE=1` 补丁 | 实测略差，已回退 |
| 工作集锁定 11GB | **进程被杀，有害** |
| 61 个 VICTORY_* 变量全开 | **进程 5 秒退出，有害** |

---

## Plan A: the configuration to use on an 8 GB card

Measured 2026-11-28, i7-14700KF / RTX 5060 Ti 8 GB / 16 GB DDR4-2666,
Series S + DLSS quality + 30 fps cap. Environment variables only, no
patched binary.

| Configuration | avg fps | median frame | worst frame | stability |
| --- | --- | --- | --- | --- |
| Stock defaults | 18.3 | 69 ms | 2590 ms | stopped at 10m20s |
| **Plan A** | **20.8** | **56 ms** | **635 ms** | **299 s, no stop** |

The median frame drops 19 %, the worst 76 %, and the run no longer ends.
Double click `launchers/启动_方案A.bat`; the 53 switches are in
`config/planA.json` and the reasoning in `docs/PLAN-A.md`.

### What was actually wrong

The crash log of the run that ended named it:

```
Streaming Requests: 264
TileHeap: used (3878Mb) - total (3977Mb)
Current SRL State: Prestream
```

99 MB of the tile heap free, 264 streaming requests queued, still
prestreaming. The card was out of room, so textures could not reach it.

And the frame line showed where the time went:

```
13.8 fps, 72.5 ms/frame (53.9 preparing: copies 26.2 ms 40.7 MB;
0.0 on the GPU; 14.4 copying back 1.0 MB), 3375 draws/frame,
dropped 398 without a host pipe
```

**0.0 ms on the GPU against 53.9 ms preparing.** The card waits for the
CPU; it is not the bottleneck. About 400 draws a frame are also thrown
away for want of a host pipeline.

---

## 实测优化结果（2026-11-28）

### 从 2-3 FPS 到 18.3 FPS

| 配置 | 帧时间 | FPS |
|---|---|---|
| 官方默认 | 350-500 ms | **2-3** |
| strong 档（50 个环境变量） | 平均 219 ms / 中位 70 ms | **18.3**（最高 26.1） |

5 分钟连续采样的分阶段数据：

```
 0-60s    FPS 20.3   ms  61   draws 2470
 60-120s  FPS 26.1   ms  46   draws  542
 120-180s FPS 11.8   ms 241   draws 3525
 180-240s FPS 16.4   ms 514   draws 1721
 240-300s FPS 15.0   ms 261   draws 3092
```

**提升约 6-7 倍，但仍不稳定。**

### strong 档的关键参数

```powershell
# 源码里有 RTX 4090 实测：最长帧 525 -> 145 ms
VICTORY_PASSES_HOT=1

# 进场景前 20 帧每帧 1.6-2.2 秒在暂存纹理，给足预算
VICTORY_TEXTURE_STAGE_MS=500
VICTORY_TEXTURE_CATCHUP=1

# 全部线程绑 P 核（i7-14700KF 有 8 个 P 核）
VICTORY_FAST_CORES=3

# 默认每帧等管线 500ms，砍到 8ms
VICTORY_PIPELINE_WAIT_MS=8

# 合并提交
VICTORY_JOIN_PARTS=8
VICTORY_JOIN_LISTS=48
VICTORY_ASYNC_SUBMIT=1

# 预读
VICTORY_BUFFERS_AHEAD=16384
VICTORY_RIPE_BLOCKS=24

# 显存（文档验证）
VICTORY_THIN=0
VICTORY_CARD_ROOM_FOR_TARGETS_MB=1536
VICTORY_SLOT_EVICT=1
VICTORY_ALLOCATOR_TRIM=1
VICTORY_BUDGET_PACK=1
VICTORY_LEVELS_ON_DEMAND=1
VICTORY_TEXTURE_BUDGET_MB=2048
```

完整 50 项见 `config/strong-profile.json`。

### 仍然存在的问题

```
日志原文:
WARN host view heap capped at 1000000;
     views past it read a null slot
     count=1245184
```

**游戏需要 1,245,184 个视图，但堆被硬性限制在 1,000,000，超出 245,184 个全部读空槽。**

这就是 draws 在 7 和 5000 之间跳的原因：

```
draws 7     -> 28 FPS，但画面基本空白
draws 5000  -> 完整画面，帧时间 70-500ms
```

### 尝试过的源码补丁（无效，已回退）

**补丁 1：`fill_is_titles` 默认开启**

```rust
// crates/victory-gpu/src/host.rs:3248
// 原本 VICTORY_FILL_TITLE 默认关闭
// 补丁让它默认开启（mode 1：只对游戏自己写过的内存生效）
```

**结果：实测比原版略差，已回退。**

**补丁 2：扩大 view heap 探测范围**

```rust
// crates/victory-gpu/src/descriptor/host.rs:1932
// 在 PORTABLE_VIEWS(1,000,000) 和 UNCAPPED_VIEWS(2,097,152) 之间
// 插入 1,900,000 / 1,700,000 / 1,600,000 / 1,400,000 / 1,200,000 五档探测
```

**结果：帧时间降到 70ms，但画质明显变差，已回退。**

---

## 有效的方案

### 1. 系统层

```powershell
# 硬件加速 GPU 调度（DLSS 补帧必需）
HwSchMode = 2

# 页面文件（16GB 内存必须，防止提交耗尽）
C:\pagefile.sys  32768-49152
D:\pagefile.sys  65536

# LargeSystemCache = 1
# DisablePagingExecutive = 1
# SysMain 停止
# GameDVR 关闭
# AutoHDR 关闭
# TDR 超时 2秒 → 60秒
# 电源方案 → 卓越性能
```

### 2. 显存管理

```powershell
VICTORY_LEVELS_ON_DEMAND=1     # 纹理按需逐层加载（关键）
VICTORY_TEXTURE_BUDGET_MB=2048
VICTORY_STALE_TEXTURES=1
VICTORY_TEXTURE_SWEEP=1
VICTORY_KEEP_FREED=1
```

**效果：显存峰值 7867MB → 2493MB，GPU 利用率 28% → 99%。**

### 3. 一键启动

双击 `launchers/启动_优化版.bat`

---

## 目录说明

```
bird-gta6/
├── README.md              本文件
├── tools/                 调优与诊断工具（16 个）
│   ├── frame_probe.py         性能探针（帧率/显存/内存/IO）
│   ├── gpu_idle_diag.py       GPU 工作状态诊断
│   ├── asset_cache.py         资源缓存管理 + 完整性校验
│   ├── victory_env_tune.py    VICTORY_* 环境变量档位管理
│   ├── settings_tune.py       游戏内画质配置调优
│   ├── display_tune.py        分辨率切换
│   ├── lowend_tune.py         低配诊断
│   ├── mempressure_fix.py     内存压力治理
│   └── ...                    其他
├── config/
│   └── victory_env.json       验证过的环境变量档位组合
├── launchers/
│   ├── 启动_优化版.bat         一键启动（含全部优化参数）
│   └── 启动游戏.bat           基础启动
└── docs/
    ├── OPTIMIZATION.md        完整优化方案
    ├── ROOT_CAUSE.md          根因分析
    ├── FINAL_DIAGNOSIS.md     最终诊断
    ├── TARGETED_PLAN.md       针对性调优计划
    ├── ENV_TUNING.md          环境变量深度调优
    └── AFTER_REBOOT.md        重启后操作手册
```

---

## 快速开始

### 1. 前置条件

- 拥有 GTA6 Xbox Series v1.0.2.1 游戏本体
- 已安装 VIctory 兼容层（[trustno1-coder/VIctory-NVIDIA](https://github.com/trustno1-coder/VIctory-NVIDIA)）
- NVIDIA RTX 20 系或更新显卡

### 2. 下载 DLSS 组件

```
从 VIctory-NVIDIA 仓库运行 Get-NVIDIA-DLSS.cmd
```

或使用已有的 Streamline SDK，设置：

```powershell
$env:VICTORY_STREAMLINE_DIR = "<你的 Streamline\bin\x64 路径>"
```

### 3. 启动

```
双击 launchers/启动_优化版.bat
```

游戏中：
- **F1** = 设置菜单
- **F3** = 统计面板

---

## 源码修改记录

尝试过修改 `crates/victory-gpu/src/host.rs` 的 `fill_is_titles` 函数，
让 `VICTORY_FILL_TITLE` 默认开启（原本默认关闭）。

**结果：实测比原版略差，已回退。**

补丁保留了更安全的 mode 1（只对游戏自己写过的内存生效），
但整体收益为负，说明这个方向不是瓶颈所在。

---

## 上游项目

- [VIctory-NVIDIA](https://github.com/trustno1-coder/VIctory-NVIDIA) — Xbox Series 兼容层，GPL-3.0
- [NVIDIA Streamline](https://github.com/NVIDIA-RTX/Streamline) — DLSS 与补帧

---

## 许可证

本仓库中的工具脚本为 GPL-3.0（与上游 VIctory 一致）。

不含任何游戏文件或 NVIDIA/AMD 专有组件。
