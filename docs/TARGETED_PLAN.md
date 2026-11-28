# GTA6 移植版 · 针对性调优方案（基于你的实测反馈）

> 你的反馈：1~3 FPS 在**开场动画**；一直低；全屏下有任务栏；GameViewer 未用；没钱加内存

---

## 一、诊断结论：问题不在你想的地方

### 关键判断：开场动画 1~3 FPS = 引擎没真正跑起来

开场动画是 Bink2 预渲染视频，GPU 上几乎不花性能。它只有 1~3 FPS，**说明不是渲染慢，是管线没起来**。

证据链：

| 证据 | 含义 |
|---|---|
| 13 号项目 `data` 目录 **0 文件** | 引擎从未生成运行时数据，初始化没走完 |
| 13 号 shader 缓存仅 **397MB**（05 号有 1055MB） | 着色器根本没编译完 |
| `XblAuthManager / XblGameSave / XboxNetApiSvc` 原本全是 **Stopped** | Xbox GDK 运行环境缺失 |
| 游戏未注册为 MSIX 包 | 移植器在裸跑 exe |
| exe 引用 `pipelinesd3d12_xs.dll` | 走 D3D12，需要完整 GDK 支撑 |

**已修复**：四个 Xbox 服务全部启动到 Running。

### 你看到的「全屏下面有任务栏」= 显示模式问题

实测你的 AOC 显示器 EDID：

```
原生支持：1280x720 / 1280x768 / 1280x800 / 1280x960 / 1280x1024
          1360x768 / 1366x768 / 1440x1080 / 1600x900
不支持  ：1920x1080、2560x1440
```

**你现在跑的 2560x1440@300Hz 是 GPU 缩放出来的**，不是原生模式。
这解释了任务栏露出——窗口不是真正的独占全屏，DWM 在强制合成。

---

## 二、可用的分辨率档位（按像素量排序）

| 分辨率 | 刷新率 | 像素量 | 原生 | 建议 |
|---|---|---|---|---|
| **1600x900** | 60/120/**144** | **39%** | ✅ | **首选**：原生 + 省 61% 像素 |
| 1440x1080 | 48-300 全档 | 42% | ✅ | 备选，4:3 比例 |
| 1280x720 | 48-300 全档 | 25% | ✅ | 极限档，实在不行用这个 |
| 1280x1024 | 48-300 全档 | 36% | ✅ | 4:3 备选 |
| 1920x1080 | — | 56% | ❌ | 需 GPU 缩放，会模糊 |
| 2560x1440 | — | 100% | ❌ | 当前状态，最浪费 |

---

## 三、本轮已执行的修复

| 项 | 状态 | 说明 |
|---|---|---|
| XblAuthManager | Stopped → **Running** | Xbox 认证服务 |
| XblGameSave | Stopped → **Running** | Xbox 存档服务（关键） |
| XboxNetApiSvc | Stopped → **Running** | Xbox 网络 API |
| XboxGipSvc | Stopped → **Running** | Xbox 输入设备 |
| GamingServices | 已运行 | GDK 运行时 |
| GamingServicesNet | 已运行 | GDK 网络 |
| HAGS | 已开 (`HwSchMode=2`) | 待重启生效 |
| 页面文件 D 盘 64GB | 已写入注册表 | **待重启生效** |

---

## 四、推荐执行顺序（按收益排序）

### 第 1 步：重启（必须）

让 HAGS、LargeSystemCache、D 盘 64GB 页面文件全部生效。

### 第 2 步：切到 1600x900@144（收益最大）

```powershell
cd D:\gta6\_tools
python display_tune.py --set 1600x900 --hz 144
```

为什么这一步收益最大：
- 像素量从 100% 降到 39%，显存需求直接砍 60%
- 原生模式，不再有 GPU 缩放的双重开销
- 144Hz 对 30 FPS 目标完全够（帧时间有余量）

**想恢复原样**：`python display_tune.py --restore`

### 第 3 步：用优化启动器跑 13 号项目

```powershell
cd D:\gta6\_tools
python launch_optimized.py --mode dlss-fg2 --duration 120
```

这会自动：清掉占显存的 Overlay / ArmouryCrate / EA → 预热热资源 → 启动游戏 →
设优先级 HIGH + 绑 P 核 → 采集 2 分钟性能数据。

### 第 4 步：看报告判断卡在哪

```powershell
notepad D:\gta6\_reports\launch_report_probe.json
```

重点看三个数：

| 指标 | 位置 | 说明 |
|---|---|---|
| **显存峰值** | `metrics.vram_mb.max` | 超过 7900MB 就是显存撞墙 |
| **GPU 利用率** | `metrics.gpu_util_pct.avg` | 接近 100% = GPU 是瓶颈；很低 = CPU/IO 卡住 |
| **进程内存** | `metrics.memory.private_mb.max` | 超过 14GB 就是内存撞墙 |

---

## 五、如果 13 号还是 1~3 FPS，按这个顺序换项目

| 顺序 | 项目 | 参数 | 为什么 |
|---|---|---|---|
| 1 | **05 VI-BR-PORT** | `Series S 1080p` | 官方标注「NVIDIA 8GB 优先尝试」，缓存已有 1055MB（说明作者跑通过） |
| 2 | 08 victory-8gb | `Series S 1080p` | 专门为 8GB 卡设计，关补光 |
| 3 | 03 AnyXboxX | 低显存预设 | Vice-Tay 引擎，默认低显存 |
| 4 | 01 victory-unified | RTX 3070 8GB 配置 | 同为 8GB 卡参考 |

**13 号可能不适合你**：它的公开记录是 RTX 5070 12GB + 1440p，你的 8GB 差了一截。

在启动器里换项目：
1. 打开 `D:\gta6\GTA6\移植启动器-11.27整合版\移植启动器-整合版\移植启动器.exe`
2. 下拉列表选 05 VI-BR-PORT
3. 模式选 Series S 1080p
4. 点开始游戏

---

## 六、16GB 单通道下必须做的三件事（不加内存）

### 6.1 页面文件一定要在 D 盘

已写入注册表，**重启后验证**：

```powershell
python D:\gta6\_tools\lowend_tune.py
```

看到 `pagefiles : C:\pagefile.sys:32768|D:\pagefile.sys:65536` 才算生效。

### 6.2 关闭所有不必要的启动项

你的开机自启里有这些能省资源：

```
Steam            静默启动
EpicGamesLauncher 静默启动
EADM             EA 桌面      <- 占显存
KOOK             语音
Lunar Client     MC 客户端
doubao / WorkBuddy / QQNT
SecurityHealth / RTHDVCPL    <- 可保留
```

**至少关掉 EA Desktop**（任务管理器 → 启动 → 禁用 EADM）。

### 6.3 游戏时用「专注助手」挡住后台

设置 → 系统 → 通知 → 专注助手 → 选「仅提醒」或「仅闹钟」。

---

## 七、诚实的预期管理

**如果你坚持 2560x1440 不降分辨率，30 FPS 在这个硬件上做不到。**

理由：
- 8GB 显存在 1440p 下，仅帧缓冲 + 材质就超限
- 16GB 单通道内存撑不住 42GB 场景的流式加载
- 移植版本身还在早期阶段，作者自己的记录也没有 1440p 30 FPS 的案例

**能实现的路径**：1600x900 + 8GB 优化 + 换到 05 号项目 → 有机会摸到 20~30 FPS。

**这个目标的现实性**：参照官方记录，RTX 4060 Ti 8GB 在 1080p 下 05 号约 24 FPS。
你的 5060 Ti 比 4060 Ti 强，加上 1600x900（比 1080p 少 39% 像素），有希望超过 24。

---

## 八、工具速查

```powershell
# 分辨率
python D:\gta6\_tools\display_tune.py --list          # 看所有模式
python D:\gta6\_tools\display_tune.py --set 1600x900 --hz 144
python D:\gta6\_tools\display_tune.py --restore       # 恢复 2560x1440

# 性能采集
python D:\gta6\_tools\frame_probe.py --exe game_scarlett_master.exe --duration 120

# 一键启动+优化+采集
python D:\gta6\_tools\launch_optimized.py --mode dlss-fg2 --duration 120

# 资源预热
python D:\gta6\_tools\asset_cache.py warm --profile hot --budget-gb 2

# 原版完整性校验
python D:\gta6\_tools\asset_cache.py verify

# 低配诊断
python D:\gta6\_tools\lowend_tune.py
```
