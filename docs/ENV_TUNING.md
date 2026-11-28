# 下一轮：环境变量深度调优

## 一、你上一轮的数据说明了什么

```
私有内存增长曲线
  0s    6534 MB
  50s   9763 MB
  91s  15860 MB   <- 突破 16GB 物理内存
  178s 20669 MB   <- 20.2 GB，还在涨

缺页总量 1658 万次 / 178 秒 = 平均 93,041 次/秒
GPU 利用率 0.0 ~ 19.0%，平均 6.1%
```

**这不是单纯的「内存不够」，是移植器在不断申请内存却几乎不释放。**

## 二、从 victory.exe 挖出的真正调优入口

我扫描了 `victory.exe` 的二进制字符串，提取到 **200+ 个 `VICTORY_*` 环境变量**——
这是移植器的全部可调旋钮，官方启动器 UI 一个都没暴露。

### 命中你问题的关键变量

| 变量 | 作用 | 我设为什么 |
|---|---|---|
| `VICTORY_SCREEN_WAIT_MS` | 每帧屏幕等待毫秒数 | **0** |
| `VICTORY_TEXTURE_NO_WAIT` | 不等纹理就绪 | **1** |
| `VICTORY_WAIT_RESIDENT` | 不等待驻留 | **0** |
| `VICTORY_GPU_LOAD_MS` | GPU 负载预算 | **0** |
| `VICTORY_PIPELINE_WAIT_MS` | 管线等待 | **0** |
| `VICTORY_THIN_THREADS` | 线程数上限 | **4**（原 173 线程） |
| `VICTORY_TEXTURE_BUDGET_MB` | 纹理总预算 | **1536**（原无上限） |
| `VICTORY_STALE_TEXTURES` | 允许丢弃陈旧纹理 | **1** |
| `VICTORY_KEEP_FREED` | 及时释放 | **1** |
| `VICTORY_RT_TRACE` | 光追总开关 | **0** |
| `VICTORY_SKIP_RT_SHADOW` | 跳过光追阴影 | **1** |
| `VICTORY_NO_WATCHDOG` | **关看门狗** | **1** |
| `VICTORY_RENDER_SCALE` | 内部渲染缩放 | **0.75** |
| `VICTORY_SUBMIT_DEPTH` | 提交队列深度 | **2** |

**`VICTORY_NO_WATCHDOG=1` 这一条可能最关键**——你的崩溃日志里是
`host GPU device removed` 和 `command list did not close`，
看门狗超时很可能就是直接杀手。

## 三、三个档位

| 档位 | 变量数 | 定位 | 预期 |
|---|---|---|---|
| **rescue** | 61 | 急救，画质让步 | 优先把 GPU 利用率拉起来 |
| balanced | 33 | 平衡 | 画质和帧率折中 |
| nostutter | 18 | 求稳 | 牺牲帧率换不崩 |

当前已应用 **rescue** 档。

## 四、执行（按顺序）

### 第 1 步：重启（TDR 和 HAGS 需要）

刚改了 TDR 超时（2 秒 → 60 秒），**必须重启生效**。

```
重启电脑
```

### 第 2 步：验证配置

```powershell
cd D:\gta6\_tools
python verify_env.py
```

**必须看到 `PASS - 注入链路完整`**

### 第 3 步：跑 rescue 档

```powershell
python run_game.py --project 05 --preset series-s --duration 180
```

盯着这行输出：

```
  [OK  ] env_inject   档位 'rescue'，61 个 VICTORY_* 变量
```

然后看时间线的 GPU% 列。

### 第 4 步：判断结果

| GPU% 平均 | 判定 | 下一步 |
|---|---|---|
| ≥ 60% | **成功** | 换 balanced 档提画质 |
| 25~60% | 有进步 | 看 Priv_MB 是否还在涨 |
| < 25% | 仍被卡 | 试其他项目 + nostutter 档 |

**同时看 Priv_MB 那一列**：

| Priv_MB 走势 | 含义 |
|---|---|
| 从 6GB 涨到 20GB | 纹理预算变量没生效 |
| 稳定在 8~10GB | **`VICTORY_TEXTURE_BUDGET_MB` 生效了** |
| 出现回落 | 释放机制生效，最好情况 |

## 五、如果 rescue 不行——矩阵测试

```powershell
# 换项目
python run_game.py --project 08 --preset series-s --duration 120
python run_game.py --project 01 --preset series-s --duration 120
python run_game.py --project 03 --preset series-s --duration 120

# 换档位
python victory_env_tune.py --apply nostutter
python run_game.py --project 05 --preset series-s --duration 120

# 换控制台预设
python run_game.py --project 05 --preset series-x --duration 120
```

**最快的测试法**：每个组合只跑 90 秒，看 GPU% 能否突破 25%。

如果某个组合 GPU% 能到 40%+，就锁定它继续优化。

## 六、已完成的系统层改动（本轮新增）

| 项 | 值 | 生效 |
|---|---|---|
| TdrDelay | 2 秒 → **60 秒** | 需重启 |
| TdrDdiDelay | — → **60 秒** | 需重启 |
| TdrLevel | 默认 → **3**（仅记录不杀） | 需重启 |
| TdrLimitTime | — → **0**（不限时） | 需重启 |
| TdrLimitCount | — → **0**（不限次） | 需重启 |
| AutoHDR | 开 → **关** | 立即 |

**TDR 放宽是这轮最重要的改动**——直接针对 `0x887A0005 DEVICE_REMOVED`。

## 七、当前完整状态

```
系统层
  HAGS                 HwSchMode = 2
  页面文件             C 32GB + D 64GB
  提交上限             111.76 GB
  LargeSystemCache     1
  DisablePagingExecutive 1
  大页内存特权         已授予
  SysMain              已停止
  GameDVR              关闭
  AutoHDR              关闭
  TDR                  60 秒超时
  电源                 卓越性能
  Xbox 六服务          全部 Running
  分辨率               1600x900@144Hz

游戏配置（13号/05号各42项）
  渲染分辨率           1600x900
  光追动态阴影         false
  垂直同步             0
  帧率上限             60
  动态模糊/锐化        关闭
  贴图 LOD             降档
  VRS                  开启

移植器环境变量（rescue 档，61 项）
  等待削减             13 项
  线程控制             8 项
  内存预算             9 项
  光追关闭             10 项
  稳定性               5 项
  提交流线             7 项
  渲染缩放             9 项
```

## 八、工具清单

```
run_game.py           终极启动器（含 env 注入 + 工作集锁定 + 监控）
victory_env_tune.py   环境变量档位管理
verify_env.py         注入链路验证
mempressure_fix.py    内存压力采样
gpu_idle_diag.py      GPU 工作状态诊断
settings_tune.py      settings.xml 画质调优
display_tune.py       分辨率切换
asset_cache.py        资源缓存 + 原版校验
```
