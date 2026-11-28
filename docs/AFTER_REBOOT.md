# 重启后操作手册（照着做就行）

## 为什么要重启

三个关键改动都还没生效：

| 项 | 状态 | 卡在哪 |
|---|---|---|
| D 盘 64GB 页面文件 | 注册表已写入 | Windows 不支持在线扩容，**必须重启** |
| HAGS 硬件加速 GPU 调度 | `HwSchMode=2` 已写 | 需要重启加载内核驱动 |
| LargeSystemCache | 已设为 1 | 需要重启 |

**当前 CommitLimit 只有 47.76GB**，而 `0x8007000E` 就是报的「内存资源不足」。
重启后 CommitLimit 会变成 **约 112GB**，这是解决崩溃的第一个前提。

---

## 第 1 步：重启电脑

直接重启，不用做别的。

---

## 第 2 步：验证三个改动生效

```powershell
cd D:\gta6\_tools
python lowend_tune.py
```

**必须看到这三行才算成功**：

```
commit_limit_gb : 112.00        <- 原来是 47.76
pagefiles       : C:\pagefile.sys:32768|D:\pagefile.sys:65536
current_mode    : 1600x900@144Hz
```

如果 `pagefiles` 还是只有 C 盘，回来找我，说明注册表被系统覆盖了。

---

## 第 3 步：清理后台占卡进程

```powershell
taskkill /F /IM TranslucentTB.exe 2>$null
taskkill /F /IM EADesktop.exe 2>$null
taskkill /F /IM ArmouryCrate.exe 2>$null
```

这三个占显存但对你没用。

---

## 第 4 步：启动 13 号（配置已优化好）

用启动器启动，**不要**用我写的 launch_optimized（先排除变量）：

```
打开 D:\gta6\GTA6\移植启动器-11.27整合版\移植启动器-整合版\移植启动器.exe
选 13 VIctory-NVIDIA
模式选: Series S · 1080p 离线模式（先别用 dlss-fg2）
点开始游戏
```

**为什么先不用 dlss-fg2**：DLSS 补帧会在显存紧张时额外占资源。
先用离线模式确认能跑起来、GPU 真的在干活，再开补帧。

---

## 第 5 步：进游戏后立刻采一次数据

游戏跑起来后（哪怕在菜单），**另开一个 PowerShell 窗口**：

```powershell
cd D:\gta6\_tools
python gpu_idle_diag.py --duration 30
```

**看结论那一行**：

| 结论 | 含义 | 下一步 |
|---|---|---|
| `GPU_BOUND` | GPU 利用率 ≥80%，**正常了** | 继续调画质降负载 |
| `MIXED` | 30-80%，部分工作 | 看 CPU/IO |
| `CPU_IO_BOUND` | <30% 但显存占用高 | GPU 在等 CPU/磁盘 |
| `NO_SUBMIT` | <30% 且显存占用低 | **引擎还是没提交工作** |

---

## 第 6 步：根据结论分支

### 如果是 GPU_BOUND（成功方向）

改回 05 号项目再跑一次（05 有完整管线缓存，最稳）：

```powershell
在启动器里选 05 VI-BR-PORT
模式选 Series S 1080p
```

两个都通了之后，再试 13 号的 dlss-fg2 补帧。

### 如果还是 NO_SUBMIT

说明问题不在画质，在移植层本身。这时候按顺序换项目：

```
05 VI-BR-PORT  <- 首选，有 126MB 管线缓存
08 victory-8gb  <- 8GB 卡专用
03 AnyXboxX
01 victory-unified
```

每个都跑 `gpu_idle_diag.py`，哪个能出 GPU_BOUND 就用哪个。

---

## 已经帮你改好的东西（不用再动）

| 项目 | 改动 |
|---|---|
| 13 号 settings.xml | 渲染 1600×900、光追阴影关、垂直同步关、帧率上限 60、贴图 LOD 降档（42 项） |
| 05 号 settings.xml | 同上（42 项） |
| Xbox 六个服务 | 全部 Running |
| 原版配置备份 | `D:\gta6\_backup\settings-backup\` |

**想恢复原画质**：
```powershell
python settings_tune.py --project 13 --preset restore
python settings_tune.py --project 05 --preset restore
```

---

## 关于 30~60 帧的现实判断

**GPU 完全没干活这件事已经证实**（利用率 0.1%，频率 217/3090MHz，功耗 4.7/180W）。

重启 + 配置降档后，如果 GPU 开始工作，按你的硬件推算：
- 1600×900 比 2560×1440 少 61% 像素
- 关掉光追阴影能省大量带宽
- 5060 Ti 比官方记录的 4060 Ti 强

**RTX 4060 Ti 8GB 在 1080p 跑 05 号约 24 FPS**（官方记录）。
你 1600×900 + 全低画质，有机会上到 35~50 FPS。

**但前提是 GPU 真的开始干活。** 如果重启后还是 `NO_SUBMIT`，
那就是移植层本身的兼容问题，不是画质能解决的。
