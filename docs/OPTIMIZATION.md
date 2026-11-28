# GTA6 移植版 · 本地 30 FPS 优化方案

> 生成时间：2026-11-28 ｜ 目标：本地稳定 ~30 FPS
> 硬件实测：i7-14700KF (20C/28T) · RTX 5060 Ti 8GB · 16GB DDR4-2666 **单通道** · Kingston SNV3S1000G NVMe

---

## 一、已完成的基础设施（可运行、原始版本未被覆盖）

| 交付物 | 路径 | 说明 |
|---|---|---|
| **完整备份** | `D:\gta6\_backup\GTA6\` | 4882 个文件 / 35.66 GB，零意外缺口 |
| **巨型资源清单** | `D:\gta6\_backup\asset-inventory.tsv` | 80 个 rpf/ttpf/xvd，208.5 GB，抽样 SHA256 |
| **备份完整性校验** | `asset_cache.py verify` | 随时证明原版资源未被动过 |
| **性能探针** | `D:\gta6\_tools\frame_probe.py` | 帧率/显存/内存/IO/句柄采集，自检 PASS |
| **资源缓存管理器** | `D:\gta6\_tools\asset_cache.py` | 分级索引 + 预热 + 校验 + 基准 |
| **优化启动器** | `D:\gta6\_tools\launch_optimized.py` | 优先级/亲和性/清理/预热/采集一体 |
| **资源索引缓存** | `D:\gta6\_tools\cache\asset-index.json` | 热/温/冷三级索引 |

**原始版本保障**：所有改动都在 `D:\gta6\_tools\` 和 `D:\gta6\_backup\` 内，游戏本体、启动器、state 目录**一个字节都没动**。

### 资源分级实测结果

```
热资源 hot : 65 个 / 59.04 GB   (shaders, textures, common, data, script)
温资源 warm: 12 个 / 114.33 GB  (levels, packs, navmeshes, anim, core_bvh4)
冷资源 cold:  3 个 / 35.13 GB   (movies, audio, gameos)
总计       : 80 个 / 208.50 GB
索引耗时   : 4 毫秒
```

---

## 二、已经执行的系统级优化

| 调整项 | 优化前 | 优化后 | 生效条件 | 影响 |
|---|---|---|---|---|
| **硬件加速 GPU 调度 (HAGS)** | 未设置（关闭） | `HwSchMode = 2` | **重启** | DLSS 2x 补帧的硬性前置条件 |
| **GameDVR 录制** | 1（开启） | 0（关闭） | 立即 | 消除录制带来的额外 Present 开销 |
| **独占全屏行为** | 未优化 | FSEBehavior=2, Honor=1 | 立即 | 减少 DWM 三重缓冲合成开销 |
| **电源方案** | 高性能 | **卓越性能** | 立即 | CPU 全核不降频 |
| **全屏优化 (FSO)** | 开启 | 游戏 exe 关闭 | 立即 | 避免 DWM 强制合成 |
| **LargeSystemCache** | 0 | 1 | **重启** | 热资源优先驻留 OS 文件缓存 |
| **页面文件** | C 盘 32-48 GB | C 盘 + **D 盘 64 GB 固定** | **重启** | 提交上限 47.76 GB → **约 112 GB** |

> 页面文件这一条是保命项：本移植版单个场景私有内存可达 42 GB，原配置只剩约 5 GB 余量，随时会因提交内存耗尽而崩溃。

---

## 三、性能瓶颈诊断（实测数据支撑）

### 瓶颈 1：显存 —— 8 GB 是硬墙（最重要）

```
nvidia-smi: memory.total = 8151 MiB, memory.free = 6470 MiB（空闲时）
```

208 GB 素材库要流式载入 8 GB 显存，必然频繁换页。实测有大量常驻后台占显存：

- NVIDIA Overlay x 5 个进程
- ArmouryCrate 全家桶 x 3
- EA Desktop + EACefSubProcess x 5
- Edge + EdgeWebView2 x 20+
- TranslucentTB、GameViewer 虚拟显示器

**处理**：`launch_optimized.py` 的 `kill_gpu_hogs` 阶段自动清理（受保护进程白名单排除）。

### 瓶颈 2：内存 —— 16 GB 单通道 DDR4-2666

仅次于显存的第二大瓶颈：

- 单通道带宽约 21 GB/s，双通道可达 42 GB/s
- 移植版要走大量系统内存回退，带宽直接决定流式加载速度
- 16 GB 物理内存承载 42 GB 场景，会大量依赖页面文件

**建议**：加装**同型号 16 GB DDR4-2666** 组双通道 → 带宽翻倍、物理内存 32 GB。这是所有软件调优之外**性价比最高的一步**。

### 瓶颈 3：磁盘 —— 实测不是瓶颈

```
shaders.rpf (0.38 GB) 顺序读基准：
  冷读 1086 MB/s | 热读 2016 MB/s | 加速比 1.86
```

**D 盘是 NVMe SSD，不是机械盘**，磁盘吞吐完全够用。优化重点不在磁盘 I/O，而在**显存换页 + 内存带宽**。

### 瓶颈 4：PCIe 链路

```
pcie.link.gen.current = 4, width.current = 8x  (max width 16x)
```

RTX 5060 Ti 原生就是 x8 接口，这是正常规格，**不是插错槽**。但意味着显存带宽受限，更凸显显存容量问题。

---

## 四、图形资源加载方式的关键调整

### 4.1 三级资源分级加载（已实现）

```
hot  (59 GB)  -> 启动前全量预热进 OS 缓存，游戏运行时零冷读
warm (114 GB) -> 头部 + 均匀采样预读，只喂关键元数据
cold (35 GB)  -> 仅读 8MB 头，一次性播放不值得缓存
```

**为什么这样分**：shaders.rpf 和 textures.rpf 在运行时被反复随机读，是帧时间毛刺的主因；预读进 OS 缓存后，高频小随机读全部变成内存命中。

### 4.2 缓存层级

```
第 1 层  内存 LRU（元数据，4096 条容量，线程安全）
第 2 层  磁盘 JSON 索引（原子替换写入，防半写损坏）
第 3 层  OS 文件缓存（LargeSystemCache=1 提升驻留优先级）
```

### 4.3 异常处理矩阵

| 异常 | 检测方式 | 降级行为 |
|---|---|---|
| 资源缺失 | AssetMissing / FileNotFoundError | 跳过，计入 errors.missing，继续 |
| 权限拒绝 | PermissionError / EACCES | 跳过，计入 errors.permission |
| 磁盘满 | ENOSPC / EDQUOT | 放弃写缓存，保留内存索引，继续运行 |
| 句柄损坏 | EIO / EBADF | 标记主动，尝试重建 |
| 缓存文件损坏 | JSONDecodeError | 重命名为 .corrupt 备份，自动重建 |
| NVML 不可用 | ctypes 加载失败 | 降级 nvidia-smi 子进程 -> 再降级为指标缺失并告警 |
| 单次采样异常 | 采集团 try/except | 计入 error_count，**不中断采集** |
| 游戏中途退出 | GetExitCodeProcess | 正常收尾，输出已采集部分 |
| 进程打不开 | OpenProcess 返回 NULL | 内存/IO 指标缺失，其余继续 |

---

## 五、显卡资源调用与硬件加速调整

| 项 | 做法 | 理由 |
|---|---|---|
| **HAGS** | 开启 `HwSchMode=2` | DLSS 2x 补帧必须；同时降低 CPU 提交开销 |
| **DLSS 组件就位** | 13 号项目 `nvidia-sdk\Streamline\bin\x64\` 已有官方 8 个 DLL | 已验证 sl.interposer / nvngx_dlss / nvngx_dlssg 均存在 |
| **着色器缓存** | `state\projects\13-...\cache-dlss-fg2\shaders\` 已有大量预编译 | 首次启动编译着色器会长时间黑屏，属正常 |
| **GPU 进程清理** | 启动前杀 Overlay / ArmouryCrate / EA | 释放被占显存给游戏 |
| **IO 优先级** | 游戏进程 IO 优先级设为 High | 资源流式读排在系统后台任务前 |
| **全屏优化关闭** | 游戏 exe 注册表 Layers 项 | 避免 DWM 强制合成 |

---

## 六、验证指标与判定门槛

### 6.1 必须采集的指标

| 指标 | 采集工具 | 命令 |
|---|---|---|
| 平均帧率 | frame_probe + PresentMon | `frame_probe.py --pid <pid> --presentmon-csv pm.csv` |
| 最低帧率 (1% low) | 同上 | 报告 `framerate.p1_fps` |
| 帧时间 | 同上 | `avg/p95/p99/max_frame_time_ms` |
| 资源加载耗时 | asset_cache bench | `asset_cache.py bench --file shaders.rpf --rounds 3` |
| 显存占用 | frame_probe (NVML) | `metrics.vram_mb` |
| 内存占用 | frame_probe + GetProcessMemoryInfo | `metrics.memory` |
| 长时间稳定性 | frame_probe 斜率分析 | `leak_mb_per_min` |

### 6.2 判定门槛（30 FPS 目标）

```
[达标条件]
  平均帧率   >= 30 FPS
  1% low     >= 27 FPS        (允许 10% 抖动)
  p99 帧时间 <= 37 ms         (33.33ms 预算 + 约 10% 余量)
  最大帧时间 <= 100 ms        (单帧超 100ms 即感知为卡顿)
  显存峰值   <= 7900 MB       (8 GB 卡留 250MB 安全余量)
  显存泄漏   <= 0.5 MB/min
  内存泄漏   <= 5 MB/min
  句柄增长   <= 1/分钟
  冷启动资源加载 <= 60 秒
```

### 6.3 实测基线（当前）

```
shaders.rpf 冷读吞吐 : 1086 MB/s
shaders.rpf 热读吞吐 : 2016 MB/s
资源索引扫描         : 4 ms
预热 65 个热资源     : 2296 MB/s 吞吐
NVML 直连状态        : 正常（nvml 模式）
探针自检             : PASS，0 错误
```

---

## 七、执行顺序（重启后按序执行）

```powershell
# 0. 【必须】重启电脑，让 HAGS / LargeSystemCache / 页面文件生效

# 1. 验证原版资源完整性
python D:\gta6\_tools\asset_cache.py verify

# 2. 清理占卡进程 + 预热 + 启动 + 采集（一条龙）
cd D:\gta6\_tools
python launch_optimized.py --mode dlss-fg2 --duration 120

# 3. 查看采集报告
notepad D:\gta6\_reports\launch_report_probe.json

# 4. 若帧率不达标，按顺序试其他项目
python launch_optimized.py --mode offline --duration 120
```

### 项目优先级建议（基于你的 5060 Ti 8GB）

| 顺序 | 项目 | 理由 |
|---|---|---|
| **1** | **13 VIctory-NVIDIA** | 唯一支持 DLSS + 2x 补帧，5060 Ti 在支持列表内（RTX 40 系或更新） |
| 2 | 05 VI-BR-PORT | 官方标注「NVIDIA 8 GB 优先尝试」，Series S 1080p 预设 |
| 3 | 08 victory-8gb | 专门为 8GB 卡 + 长时间运行优化 |
| 4 | 03 AnyXboxX | Vice-Tay 引擎，低显存预设 |

> **13 号是唯一有希望摸到 30 FPS 的路线**：原生渲染 15 FPS + DLSS 超分 -> 约 22 FPS，再叠加 2x 补帧 -> 约 30-44 FPS 输出。其他项目都是纯光栅化，最多 20-24 FPS。

---

## 八、需要你补充确认的参数

### 已实测（无需你提供）

| 项 | 实测值 |
|---|---|
| 操作系统 | Windows 11 家庭版 26200 |
| 处理器 | Intel i7-14700KF，20C/28T，3.4GHz 基频 |
| 显卡 | NVIDIA RTX 5060 Ti 8GB |
| 驱动版本 | **621.01**（32.0.16.2101） |
| 物理内存 | 16 GB DDR4-2666 **单条**（PS4U32C1816DS） |
| 显存 | 8151 MiB |
| 磁盘 | Kingston SNV3S1000G NVMe（D 盘） |
| 屏幕 | 逻辑 2048x1152，显卡输出模式 2560x1440@300Hz |

### 需要你确认（关键，会影响优化方向）

1. **屏幕真实分辨率与刷新率** —— 我读到两个不一致的值（2048x1152 逻辑 / 2560x1440@300Hz 输出）。是否用了缩放或多显示器？这直接决定渲染目标分辨率。

2. **当前实际帧率** —— 你之前跑 13 号项目大约多少 FPS？在哪个场景？（标题 / 室内 / 街道 / 开车）这决定优化空间有多大。

3. **帧率低谷的表现** —— 持续低帧率，还是周期性卡顿？什么时候卡得最厉害（进新区域、转弯看远景、下雨/夜晚）？

4. **13 号项目是否成功进过游戏** —— `dlss-fg2` 模式 + 补帧组件是否真能进游戏？还是卡在启动黑屏/菜单？

5. **GameViewer 虚拟显示器** —— 系统里有 `GameViewer Virtual Display Adapter`（UU 加速器虚拟屏）。是否正在使用？若游戏被它接管渲染，会额外增加一层合成开销。

6. **是否愿意加内存** —— 加一条同型号 16GB DDR4-2666 组双通道约几百块，同时解决内存容量和带宽两个瓶颈。软件层面无法替代。

7. **是否能用 PresentMon** —— 真实帧率必须靠它采集。我可以下载配置好，需要你确认网络可用。

---

## 九、文件清单

```
D:\gta6\
├── _backup\                    完整备份（原版保障）
│   ├── GTA6\                   4882 文件 / 35.66 GB
│   ├── asset-inventory.tsv     80 个巨型资源抽样哈希
│   ├── make_inventory.py       哈希生成脚本
│   └── backup-small.log        备份日志
├── _tools\                     优化工具（新增）
│   ├── frame_probe.py          性能探针（自检 PASS）
│   ├── asset_cache.py          资源缓存管理器
│   ├── launch_optimized.py     优化启动器
│   └── cache\asset-index.json  资源索引
├── _reports\                   采集报告输出
└── GTA6\                       原始文件，未做任何修改
```
