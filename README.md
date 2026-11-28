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
