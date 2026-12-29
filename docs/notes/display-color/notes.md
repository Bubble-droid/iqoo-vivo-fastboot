# PD2172F GSI 显示颜色模式修复（KernelSU 模块）

日期：2026-12-11 ~ 2026-12-17 22:38
状态：已完成；模块已安装并在设备运行，三档切换与重启自启实机验证通过。

## 结论

crDroid 13.1 GSI（Android 17）在 iQOO 9 Pro（PD2172F）上默认画面绿/红过饱和，
且「设置 → 显示 → 颜色」的 **自然色 / 增强色 / 饱和色** 切换后屏幕没有变化。

根因有两层：

1. **设置链路只到 SF**：`ColorDisplayManager.setColorMode()` 把选择写入
   `Settings.System.display_color_mode`（0=自然色、1=增强色、2=饱和色、3=自动调节），
   `ColorDisplayService` 校验 `config_availableColorModes=[0,1,2,3]` 后写 setting，
   但 `onDisplayColorModeChanged` 只调用 `DisplayTransformManager.setColorMode`；
   本机 SF 只支持 `NATIVE`（`mSupportedColorModes=[0]`），改不到面板。
2. **面板色域在 vendor 侧**：QDCM 路径无本机面板校准文件（ColorManager 模式数为 0、
   active modeId=-1），`IDisplayColor` 1.7 的 mode 方法全是 ENOSYS stub；
   实际可用的是 Pixelworks Iris 的 `irisConfigureSet(0x204, [mode])` 直通链路，
   最终由 `PxlwScPostBlend::setColorMode(mode)` 切换 inParm 色域。

方案：新增 KernelSU 模块 `modules/kernelsu/pd2172f-display-color/`，root daemon
监听 `Settings.System.display_color_mode`，按下面映射调用
`/vendor/bin/irisConfig -configure 516 1 <mode>`：

| `display_color_mode` | 设置页 | Iris mode | inParm 色域 |
| --- | --- | --- | --- |
| 0 | 自然色 | 4 | sRGB / Rec.709 |
| 1 | 增强色 | 13 | P3 |
| 2 | 饱和色 | 28 | BT.2020 |
| 3 | 自动调节 | 4 | 按自然色兜底 |

实机已验证 `settings put system display_color_mode 0/1/2` 分别切到
`irisConfig -get 516 1 0` → `get 4 4` / `get 13 13` / `get 28 28`，
物理屏观感随之变化；设置界面切换也会写入 setting 并被 daemon 捕获。

## 开机时序与竞态修复（2026-12-17 补）

两个开机问题，独立于色域直通本身：

### 1. 开机短暂 1440×3200（“4K”闪烁）

- DMS 持久化的用户首选模式是 `1440 3200 120`（`cmd display
  get-user-preferred-display-mode 0`、`display-manager-state.xml` 里的
  `resolution-width/height/refresh-rate`），开机先按它出图。
- phh TrebleApp 在 `BOOT_COMPLETED` 启动 `EntryService`；`Misc.startup()`
  （`Misc.kt:471`）注册监听后主动对每个 key 调用
  `onSharedPreferenceChanged`，其中 `key_misc_display_fps=0` 走到
  `spListener$lambda$0` → `Misc.forceFps(0, true)`，直接让 SurfaceFlinger
  用 mode index 0 = 1080×2400@120；不走 DMS 持久化，所以每次开机重复出现，
  且与颜色模块无关（颜色模块只写 Iris）。
- 修复：`su -c 'cmd display set-user-preferred-display-mode 1080 2400 120 0 true'`
  （直接用 `adb shell` 会因 SettingsProvider 包归属校验报
  `SecurityException: Package android does not belong to 2000`，必须经 `su`）。
  持久化后 `display-manager-state.xml` 变为 1080×2400；重启日志里
  `IRIS_LOG` 首次 timing 就是 `1080x2400@120`，WindowManager 也是
  1080×2400。回退可用 `cmd display clear-user-preferred-display-mode 0`。

### 2. daemon 启动竞态

- 开机时 daemon 早于 settings 服务启动，`cmd settings get` 输出
  `cmd: Can't find service: settings`；旧实现把它当成 0（自然色）应用，且之后
  只在 settings 文件 mtime 变化时重读，于是重启前若是增强/饱和色会一直停在自然色。
- 修复（`DisplayColor.java`）：`readSetting()` 返回 `Integer`，读取失败返回
  `null`；启动阶段每 2 秒重试直到拿到真实值（`null` 输出仍表示未设置 → 0）；
  15 秒校验时同时重读 setting 兜底，读取失败保留上次已知值。
- 验证：先把 `display_color_mode` 设为 2 再重启，日志为
  `starting` → `settings service not ready, retrying` → `initial
  display_color_mode=2 -> iris mode=28`，开机后 `irisConfig -get 516 1 0`
  直接是 `get 28 28`。
- 已知限制：settings 服务就绪前（实测约 6 秒）面板保持 vendor 默认 Iris mode 1，
  就绪后立即切到用户档位。

## 调研与排除的路线

- **`IDisplayColor` 1.7（HIDL）**：`HwBinder.getService` 可拿到服务，但
  `setColorMode` / `getColorMode` 等方法均返回 ENOSYS，无法切模式。
- **QDCM / `display.qservice`**：经 `vndservice call display.qservice 24` 走
  `IQService::dispatch` 调 `ColorManager::ColorSVCRequestRoute`。注册 client 后
  只读枚举 req2/3/7/8/9，得到显示数 2、模式数 0、active modeId=-1；logcat 报
  `QdcmXmlStorage::EnumerateModes: Mobile: Failed to open file.`。本机 vendor 无
  面板 QDCM XML 校准，故 QDCM 无法作为三档色域来源。探测后已用 req1 `DeInit`
  （16 字节 payload：`i32 1, i32 2, i32 0, i32 0`）释放临时 client slot，返回
  status 0；随后 req2 返回 7（无活跃 client），确认清理完成。
- **SurfaceFlinger 矩阵 / saturation**：`display_engine_mode` 与
  `DisplayTransformManager.setColorMatrix` 链路可下发矩阵，但真机观感无可见变化
  （`display_engine_mode` 0..6 实测均无效）；用户也明确不处理“实景显示引擎”。
- **`irisConfig` 的 mode 直通**：反汇编确认
  `irisConfig -configure 516 1 <mode>` ≡ `IIris::irisConfigureSet(0x204,[mode])`
  → `IrisSoft::configureSet` → `PxlwScPostBlend::setColorMode(mode)`。本机
  `IrisService` 字段 `+0x398=1,+0x39c=1`，走正常路径，不依赖 STC 模式表。
  `-get` 必须带 `<type> <count> <values...>`，否则越界读 argv 段错误；只读命令为
  `irisConfig -get 516 1 0`，输出 `get <mode> <gamut>`。

## 三档观感实测

物理屏点亮后依次执行 `irisConfig -configure 516 1 <mode>` 并由用户肉眼确认：

| mode | `-get` | 观感 | 采用 |
| --- | --- | --- | --- |
| 4 | `get 4 4` | 饱和度明显降低，观感自然 | 自然色 |
| 13 | `get 13 13` | 更鲜艳，但不过度，略偏暖 | 增强色 |
| 16 | `get 16 16` | 鲜艳度与 13 接近，偏黄 | 不采用 |
| 28 | `get 28 28` | 鲜艳度与 13 接近，更亮、偏冷，BT.2020 最广 | 饱和色 |
| 1000 | `get 1000 0` | 无明显效果（DefaultMode） | 不采用 |
| 1 | `get 1 1` | 初始未限幅，绿/红过饱和 | 原值 |

## 最终实现（KernelSU 模块）

模块目录：`modules/kernelsu/pd2172f-display-color/`

- `module.prop`：`id=pd2172f_display_color_fix`。
- `service.sh`：KernelSU 开机脚本，拉起并监管 root `app_process` daemon，
  自动重启、写 `crash.log`、日志轮转，并把运行状态写进 `module.prop` 描述
  （`[starting]` / `[running, PID N]` / `[stopped, ...]`）。
- `daemon/DisplayColor.java`：
  - 轮询 `/data/system/users/0/settings_system.xml` 的 mtime（250 ms），变化时用
    `/system/bin/cmd settings get system display_color_mode` 读取新值；
  - 映射 0→4、1→13、2→28、3→4，变化时调用
    `/vendor/bin/irisConfig -configure 516 1 <mode>`；
  - 启动时等待 `irisConfig -get 516 1 0` 可用并按当前 setting 应用；
  - 每 15 秒校验一次 Iris 当前 mode，若被 vendor 覆盖则补回。
- `build.sh`：用 `modules/common/build-lib.sh` 的 `build_dex_jar` /
  `pack_module_zip` 构建 `dex/displaycolor.jar` 与
  `resources/display-color-fix/pd2172f-display-color-<版本>.zip`。
- 构建产物 zip 内容：`module.prop`、`service.sh`、`README.md`、
  `dex/displaycolor.jar`（6708 字节）。

为什么不用 `ContentProvider`：在 root `app_process` 里通过
`ActivityThread.systemMain()` 拿到的 ContentResolver 查询 settings provider 时
会报 `SecurityException: Unable to find app for caller ... when getting content
provider settings`；改用 `cmd settings get` 子进程最稳，且只在 settings 文件
mtime 变化时才调用。另一个方案 Xposed hook `ColorDisplayService` 仍要跨进程
调用 Iris，复杂度更高，未采用。

## 关键坑

1. **`irisConfig -get` 参数必须齐全**：缺少 `<type> <count> <value>` 会越界读
   argv 导致 `Segmentation fault`；固定用 `-get 516 1 0`。
2. **`irisConfig -configure` 与 `IIris::setColorModeWithRenderIntent` 是两条入口**：
   前者直接写 `PxlwScPostBlend+0x1024`，不更新 `IrisService+0x3a0/+0x3a4` 缓存；
   若系统后续调用 `setColorModeWithRenderIntent`，可能按 `SoftIrisColorModeList`
   覆盖。daemon 的 15 秒校验用于兜底。
3. **`irisConfig` 可在 shell/root 下直接执行**：位于 `/vendor/bin/irisConfig`，
   耗时约 0.02s；`runcon u:r:system_server:s0` 反而会被 SELinux 拒绝。
4. **物理屏输出无法截图验证**：`screencap` / scrcpy 不含面板色域处理；测试前需
   确认 SF 物理屏 `powerMode=On`、`isEnabled=true`（scrcpy `--turn-screen-off`
   会关掉物理屏）。
5. **root `app_process` 的 ContentResolver 不可用**（见上），用文件 mtime + `cmd
   settings get` 替代。
6. **设备临时探测状态要清理**：`display.qservice` req0 注册的 client slot 用
   req1 `DeInit`（16 字节 payload：req id=1、client_id）释放；`/data/local/tmp`
   下的探针 jar 测试后删除。
7. **QService req1 DeInit 的 payload 长度必须是 16**：`DisplayAPIDeInit` 检查
   `[payload+4]` 等于 0x10，client_id 位于数据偏移 +4；8 字节 payload 会返回
   status 7。正确调用示例：
   `vndservice call display.qservice 24 i32 0 i32 16 i32 1 i32 2 i32 0 i32 0`。
8. **settings_system.xml 是二进制 XML**：不能直接 grep 文本；用 `settings get`
   或 daemon 里的 `cmd settings get` 读取。

## 验证

- 模块手动复制到 `/data/adb/modules/pd2172f_display_color_fix/` 后启动
  `service.sh`，`ksud module list` 可见且 `enabled=true`。
- daemon 日志：
  `starting` → `initial display_color_mode=0 -> iris mode=4` →
  `iris ready, current mode=4`。
- 依次执行 `settings put system display_color_mode 1/2/0`，日志与
  `irisConfig -get 516 1 0` 对应变为 `13` / `28` / `4`，`result: 0`。
- 设置界面切换期间 daemon 日志记录多次 `0/1/2` 变化（22:13:34~22:13:55），
  最终停在 `0`，证明设置 UI 写入的 setting 也能被捕获。
- 模块 zip 已生成并检查包含 `module.prop`、`service.sh`、`README.md`、
  `dex/displaycolor.jar`。
- 清理完成：`/data/local/tmp` 下本次探针 jar、测试 jar 与源码副本已删除；
  `display.qservice` 临时 client slot 已 `DeInit`；设备当前
  `display_color_mode=0`、Iris mode=`4`。
- 未验证：重启后的开机自启（模块放在 `/data/adb/modules/`，由 KernelSU 在开机
  执行 `service.sh`；本次未重启设备）。未单独回归亮度/UDFPS/电池修复；模块只
  调用 `irisConfig`，不触碰其他服务。

## 仓库改动与提交

- `modules/kernelsu/pd2172f-display-color/`：模块源码、构建脚本、README。
- `dev/build-device.sh`：构建 UDFPS 与显示颜色修复两个 KernelSU 模块（通用化
  KernelSU 模块构建函数，保留原环境变量覆盖）。
- `dev/clean.sh`：清理显示颜色模块的 dex/日志/zip 产物。
- 根 `README.md` / `README.en.md`：更新 `dev/build-device.sh` 说明。
- 提交：
  - `f5139f8 feat(modules): add display color mode fix KernelSU module`
  - `82a980c build: include display-color KernelSU module in device build and clean`
  - `c4fb6a3 docs(notes): archive the display color mode fix`

---

## 附录：原始工作计划与调研记录（2026-12-11 ~ 2026-12-17，已脱敏）

> 以下为原始 `.agents/works/display-color/plan.md` 的完整恢复内容（从会话记录中的
> 写/改操作重放恢复，共 1234 行）。文中“下一步/TODO 未勾选/当前设备状态”等为
> 调研当时的记录；最终落地与验证以上文为准。原文中的设备序列号已移除。

日期：2026-12-11（最后更新 2026-12-17 22:38）
历史状态（归档时已由上文最终实现替代）：Iris 直通实测成功；4=自然/sRGB、13=增强/P3、28=饱和/BT.2020。

> **2026-12-17 新主线**：`display.qservice` 确认 QDCM 当前 0 个模式、active modeId=-1
> （本机无面板 QDCM 校准文件）。已转向 Pixelworks Iris 直通：
> `irisConfig -configure 516 1 <mode>` 与 `IIris::irisConfigureSet(0x204,[mode])`
> 完全同路，最终调用 `PxlwScPostBlend::setColorMode(mode)`，mode 即 inParm 索引
> （4=sRGB、13/16=P3、28=BT.2020、1000=DefaultMode）。详见 §3.5.1–§3.6、§5 E4。

> **2026-12-16 重要更正**：此前"SF 颜色变换路径全部无效"的结论过宽。
> 实测 `dumpsys SurfaceFlinger` 当前有非单位 `colorTransformMatrix`，且 logcat
> 显示 `SDM ColorManager::ColorMgrSetColorTransform` 成功应用；该矩阵与
> `DisplayEngineController.NATURAL_MODE`（`display_engine_mode=4`）逐元素吻合。
> 即 `DisplayTransformManager.setColorMatrix` → SF → SDM 这条矩阵路径**是通的**。
> 失败的只是 color mode 切换与 `cmd color_display set-saturation`。详见 §2.5。

> （原始工作计划；已合入本记录。以下保留调研过程的证据与推理。）
> 所有"已验证"条目都带命令或路径证据；"未验证"条目已明确标注。

---

## 0. 目标与约束

### 目标

crDroid 13.1 GSI（Android 17 / SDK 37）在 PD2172F 上颜色过于鲜艳（绿、红过饱和），
实现类似原厂固件的 **标准 / 专业 / 鲜艳** 三档色调。

用户已确认的语义（对齐原厂）：

| 档位 | 语义 | 期望 vendor 表现 |
| --- | --- | --- |
| 标准 | 自然 / sRGB | 不夸张，绿红不过饱和 |
| 专业 | 广色域准确（P3） | 准确还原，非高饱和 |
| 鲜艳 | 高饱和（Game_Vibrant） | 比标准更艳 |

当前设备处于"过于鲜艳"状态，所以**标准档是首要需求**。

### 硬约束（来自仓库 `AGENTS.md`）

- 优先 overlay，其次 Xposed，再 KernelSU；善用 Treble Settings 与原厂固件。
- **任何设备侧写入（setprop / sysfs / HAL 调用 / 装模块 / 刷 overlay）前必须先说明并征得同意。**
- 不刷分区、不清 userdata、不 `fastboot -w`、不重启到 bootloader/Recovery。
- 不写 `/tmp/`，临时文件放本目录 `tmp/`。
- 实机验证先 `--detect-only` / `--dry-run`。

### 当前设备状态

- **adb 已连接**（2026-12-17，`su` = KernelSU uid=0，context `u:r:ksu:s0`）。
- 所有此前的临时属性改动均已恢复：`persist.sys.sf.color_saturation=1.0`、
  `persist.sys.sf.color_mode=0`、`persist.sys.sf.native_mode=0`、
  `settings system display_color_mode=0`、`screen_off_timeout=30000`。
- `settings secure display_engine_mode=4`（= NATURAL_MODE，来源未知，之前为 0；
  该值会让 SF 应用非单位矩阵，见 §2.5）。
- 当前 SF：`ColorMode::NATIVE (0)`、`renderIntent=COLORIMETRIC (0)`；
  物理屏 `powerMode=Off`、`isEnabled=false`（主机 scrcpy 仍带 `--turn-screen-off`，
  PID 64469），虚拟屏 scrcpy `powerMode=On`。做真机肉眼实验前必须先点亮物理屏。
- qdcmss 未运行；`vendor.display.qdcm_socket_service` 为空。
- **本次通过 QService req0 注册了 client_id=2 的 client slot（设备侧状态）**，
  测完需用 req1 `DeInit` 清理（见 §3.2.1）。
- 设备侧残留：`/data/local/tmp/` 下有 Hybrid-Mount、autoenroll.jar 等非本任务文件，勿删；
  另有本次探针 `displaycolor-probehal.jar`、`displaycolor-listparcel.jar`、
  `displaycolor-probe.jar` 待清理。

---

## 1. 环境事实（已验证）

- 设备：PD2172F（iQOO 9 Pro），vendor 底包 `PD2172F_EX_A_15.3.19.0.W30.V000L1`（A15）。
- 系统：crDroid 13.1 GSI，Android 17 / SDK 37。
- Root：KernelSU + zygisksu + Vector 2.2（libxposed API 102）。
- 屏幕：内置屏 1080×2400（物理 1440×3200），120Hz，`mMaxLuminance=800`，
  `hdrCapabilities mSupportedHdrTypes=[2,3,4]`。
- `/` 是**只读 ext4（dm-6）**，`mount -o rw,remount /` 失败 →
  **无法在运行时向 `/system/product/overlay/` 写文件**。现有
  `/system/product/overlay/dev.gsiadapt.pd2172f.apk`（12705 字节）是刷机时打包进去的。
- 主机无 NDK / 交叉编译工具链（`aarch64-linux-android-*`、`clang++` 均无），
  **不能编译 native HAL 客户端**。可用 Java + `d8`（`/opt/android-sdk/build-tools/37.0.0/d8`）。

---

## 2. 根因分析（已修正）

### 2.1 结论

SurfaceFlinger 只上报一个 color mode：`ColorMode::NATIVE (0)`、
`mSupportedColorModes=[0]`、`mActiveColorMode=0`（`dumpsys display`）。
因此 AOSP 的 **color mode 切换与 `cmd color_display set-saturation`** 在这台设备上
无效。但注意：**`DisplayTransformManager.setColorMatrix` 矩阵路径是通的**
（crDroid Display engine 正在用，见 §2.5）——早期"SF 完全不接受颜色变换"的说法已更正。

真正决定色域/基础色彩的是 **vendor 层**（高通 QDCM + Pixelworks Iris）；
软件矩阵可做色调/饱和度微调。

### 2.2 早期错误判断（已推翻，勿重复）

曾判断"`config_availableColorModes` 为空导致设置无效"，据此做了检测版 RRO overlay。
**该前提错误**：

```
adb shell cmd overlay lookup android android:array/config_availableColorModes
# → 0 1 2 3   （crdroid 的 framework-res__crdroid_gsi__auto_generated_rro_product.apk 早已填好）
```

即设备实际 `config_availableColorModes=[0,1,2,3]`，但 `mSupportedColorModes` 仍是 `[0]`。
**数组已填，设置仍无效** → 根因不在 framework 资源。

（`aapt2 dump` 读的是仓库里 `resources/gsi-adapt/framework-res.apk` 的默认值，
不等于设备运行时值，别再被它误导。RRO 覆盖后要用 `cmd overlay lookup` 看真实值。）

检测版 overlay 产物已删除（`resources/display-color/` 已移除）。

### 2.3 AOSP 颜色 API 实测结果（全部无效，均已恢复）

| 操作 | 结果 | 证据 |
| --- | --- | --- |
| `settings put system display_color_mode 2` | `mActiveColorMode` 恒 0；`persist.sys.sf.color_mode` 不变 | `dumpsys display` |
| `cmd color_display set-saturation 0` | 截图平均 (max−min) 15.781 → 15.780，**无变化** | 截图逐像素统计 |
| `cmd color_display set-saturation 100` 恢复 | 正常 | — |
| `setprop persist.sys.sf.color_saturation 0.0` | 截图饱和度无变化 | 截图统计（38.94 → 38.94） |

**重要未验证假设**：`persist.sys.sf.*` 属性很可能**只在 SF 启动时读取一次**，
运行时 setprop 不生效。因此上面第 4 条不能完全否定该属性，需在
**重启 SF 或重启系统后**复测（见 §5 实验 E0）。

### 2.4 AOSP 侧的 hook 点（若最终仍需 Xposed 兜底）

`services.jar` 的 `com.android.server.display.color` 包（`classes2.dex`，已验证存在）：

`DisplayTransformManager` 方法：
`setColorMode(int,float[],float[],int)Z`、`setColorMatrix(int,float[])`、
`applySaturation(F)V`、`applyColorMatrix([F)V`、`computeColorMatrixLocked`、
`getColorMatrix`、`isDeviceColorManaged`、`needsLinearColorMatrix`、`updateConfiguration`。
常量：`PERSISTENT_PROPERTY_COMPOSITION_COLOR_MODE="persist.sys.sf.color_mode"`、
`PERSISTENT_PROPERTY_DISPLAY_COLOR="persist.sys.sf.native_mode"`、
`PERSISTENT_PROPERTY_SATURATION="persist.sys.sf.color_saturation"`。

`ColorDisplayService` 有 `setColorModeInternal(I)V`、`getCurrentColorModeFromSystemProperties()`、
`getCompositionColorSpace()`、`mDisplayEngineController`。

`ColorDisplayManager` 常量：`NATURAL=0 / BOOSTED=1 / SATURATED=2 / AUTOMATIC=3`，厂商段 `256~511`。

> 注意：`display_engine_mode` 是 `Settings.Secure` 标准常量（`fw3.txt:802600`），
> 不是 vivo 私有 key；但它是 crDroid Display engine 的实际开关，见 §2.5。

### 2.5 新发现：crDroid Display engine（软件矩阵路径可用，2026-12-16）

`services.jar` 的 `com.android.server.display.color.DisplayEngineController`
（继承 `TintController`）由 `ColorDisplayService` 持有，**在本机已激活**。

- 可用性：`DisplayEngineController.isAvailable(ctx)` =
  `ColorDisplayManager.isColorTransformAccelerated(ctx)` → 本机为 true
  （证据：矩阵已实际下发到 SDM）。
- 读取：`Settings.Secure.getIntForUser(cr, "display_engine_mode", 0, user)`；
  `ColorDisplayService` 在 `setUp()` 注册了 `display_engine_mode` 的
  `ContentObserver`（`svc2_d.txt:1cd572`）；变更后 `onChange` case 10 →
  `mHandler.sendEmptyMessage(7)` → `TintHandler.handleMessage` →
  `mDisplayEngineController.updateBalance(ctx, user)` + `applyTint`。
- 写入链路：`updateBalance` 读模式 → `setMatrix(color)` →
  `TintController` 矩阵（`mMatrix`）→ `DisplayTransformManager.setColorMatrix(350, matrix)`
  → `SurfaceFlinger.setColorTransform` → SDM。
  证据：logcat `SDM: ColorManager::ColorMgrSetColorTransform: Success to SetProperty
  prop ColorTransform:1.000000:0.904619:0.896483`。
- **`mNeedsLinear=true`**：本机走线性空间分支（`needsLinearColorMatrix()` 为 true），
  亮度/增益用 `pow(v/255, 2.2)`，饱和度用 `LUMA_LINEAR=(0.2126,0.7152,0.0722)`，
  对比度偏移乘 `pow(0.5, 2.2)`。按此公式手算的 NATURAL 矩阵与设备
  `dumpsys SurfaceFlinger` 的 `colorTransformMatrix` 逐元素吻合（误差 <0.001）。

**模式表**（`DisplayEngineController` 常量数组，7 元素
`{mRed, mGreen, mBlue, mSaturation, mContrast, mValue, mHue}`，
后三项为 ×255 定点，前三个为 8-bit 通道增益）：

| setting 值 | 名称（Settings UI） | 数组值 | 说明 |
| --- | --- | --- | --- |
| 0 | Default | —（关闭，单位矩阵） | 无软件矩阵 |
| 1 | X-Reality | `{252,227,228,278,260,264,0}` | 高饱和/高对比/提亮 |
| 2 | Vivid | `{240,240,225,281,255,262,0}` | 最高饱和 +10% |
| 3 | Triluminous | `{250,235,255,260,260,280,3}` | 广色域、提亮、轻微色相 |
| 4 | Natural（当前） | `{255,246,242,266,258,255,0}` | 压绿/蓝、饱和度 +4.3% |
| 5 | Cinema | `{255,240,222,248,261,252,0}` | 饱和 -2.7%、偏暖 |
| 6 | Reading | `{255,231,205,235,255,250,0}` | 饱和 -7.8%、明显偏暖 |

当前 `display_engine_mode=4` 实际矩阵（与设备 dumpsys 完全一致）：
`[[1.000,-0.028,-0.003,-0.002],[-0.009,0.905,-0.003,-0.002],
[-0.009,-0.028,0.896,-0.002],[0,0,0,1]]`。

**设置 UI 已存在**：Settings.apk 的
`res/xml/display_engine_settings.xml` 用 `SecureSettingListPreference`
（key=`display_engine_mode`，默认值 0），数组
`display_engine_mode_entries/values` = Default/X-Reality/Vivid/Triluminous/
Natural/Cinema/Reading ↔ `"0".."6"`。即 crDroid 已自带入口，无需自建 UI。

**注意**：这些是软件色调/对比度/饱和度预设，不是真正的色域切换；
真正的 sRGB/P3 色域仍由 vendor QDCM/Iris 决定（§3）。但它提供了
**已验证可用的 `setColorMatrix` 通道**，且无需 root、无需重启、可即时回滚。

#### 2.5.1 实测结果（2026-12-16，已恢复 `display_engine_mode=4`）

用 `settings put secure display_engine_mode N` 逐档切换后，`dumpsys SurfaceFlinger`
的 `colorTransformMatrix` **立即变化**，logcat 每档都有
`ColorDisplayService: Setting DisplayEngineController activated` +
`DisplayTransformManager: SetColorMatrix level: 350`。实测矩阵（R/G/B 三行，第四行恒为单位）：

| 值 | 实测矩阵（行 R / G / B，忽略平移列） | 观感倾向（由矩阵推断） |
| --- | --- | --- |
| 0 | `R[1.000,-0.000,0.000] G[0.000,1.000,0.000] B[0.000,0.000,1.000]` | 单位矩阵，无软件处理 |
| 1 | `R[1.000,-0.048,-0.005] G[-0.018,0.761,-0.005] B[-0.018,-0.048,0.812]` | 线性空间下压绿/蓝明显，偏暖 |
| 2 | `R[1.000,-0.068,-0.006] G[-0.020,0.953,-0.006] B[-0.020,-0.068,0.879]` | 压蓝较多，偏暖、高饱和 |
| 3 | `R[0.941,-0.042,0.047] G[0.004,0.829,-0.016] B[-0.043,0.021,1.000]` | 压红/绿、抬蓝，色相略偏 |
| 4 | `R[1.000,-0.028,-0.003] G[-0.009,0.905,-0.003] B[-0.009,-0.028,0.896]` | 压绿/蓝，偏暖（当前值） |
| 5 | `R[0.976,0.017,0.001] G[0.006,0.866,0.001] B[0.006,0.017,0.716]` | 压蓝明显，偏暖 |
| 6 | `R[0.898,0.043,0.003] G[0.016,0.753,0.003] B[0.016,0.043,0.549]` | 大幅压蓝/绿，明显暖黄、变暗 |

**关键限制（实测踩坑）**：

- **screencap 不能反映显示端颜色变换**：0..6 每档截出的 PNG 饱和度统计
  （`tmp/sat.py`）完全一致（10.95 左右，差异仅来自时钟/动画），连矩阵差异最大的
  0 与 6 也无差别。原因：`colorTransformMatrix` 由 SF 下发到 HWC/SDM 在显示端
  合成时应用，而 `screencap` 抓的是图层缓冲/GPU 合成结果，不含该矩阵。
  因此**不能用截图验证色调档位效果**，只能真机肉眼或外部校色仪。
- **当前物理屏处于 OFF**：`pgrep` 显示主机有 scrcpy
  （`--turn-screen-off --stay-awake`），`dumpsys SurfaceFlinger` 中物理屏
  `powerMode=Off`、`isEnabled=false`，实际输出在 `Virtual display: scrcpy`
  （864×1920，GPU 合成）。物理屏关闭时 SDM 不会应用/记录颜色变换；scrcpy
  虚拟屏的截图同样不体现矩阵。
- **模式 0 是唯一中性选项**；1/2/4/5/6 在 gamma 2.2 线性空间里都明显压绿/蓝
  （偏暖），6 最暗最黄。它们只是色调预设，**不能做 sRGB/P3 色域映射**，
  对"广色域过饱和"大概率治标不治本。
- 如需肉眼验证：必须先让物理屏点亮（`input keyevent KEYCODE_POWER` 或退出
  scrcpy 的 `--turn-screen-off`），由用户在真机屏幕上对比 0..6；注意当前
  设备侧实验已全部恢复为 `display_engine_mode=4`。

#### 2.5.2 真机实测（2026-12-16 深夜，结论：矩阵未作用到面板）

- 临时把 `screen_off_timeout` 改为 600000 并用 `KEYCODE_WAKEUP` 点亮物理屏
  （确认 SF `powerMode=On`、`isEnabled=true`、`mWakefulness=Awake`；测完已恢复 30000）。
- 逐档切换 6/2/4/0 并在真机屏幕观察：**用户确认完全无可见变化**。
- 即使停在 `6 Reading`（实测矩阵 B 增益 0.549、G 0.753，理论应明显发黄变暗），
  物理屏仍无变化。
- logcat 证据（每次切档）：
  - `DisplayTransformManager: SetColorMatrix level: 350`
  - `SDM: ColorManager::ColorMgrSetColorTransform: Success to SetProperty prop ColorTransform:0.898245:0.753055:0.549209`
  - `SDM: DisplayBuiltIn::SyncColorTransform: transform_csc[0]: 0.898245`
- **根因线索（SDM/STC）**：
  - 每次切档伴随大量
    `SDM: StcManager::ProcessModeSwAssets():781 Cannot find mode (gamut 255 gamma 255 intent 65535) in mode list`
    与 `StcManager::ProcessModeRenderIntent():716 Cannot find mode (...)`。
  - 即 SDM 当前 ColorMode 是无效值 `gamut=255 gamma=255 intent=65535`；
    STC/QDCM 模式列表（`qdcm.json` 里有 `Native/P3/sRGB/srgb_Game_Vibrant/p3_Game_Vibrant/HDR`）
    找不到当前模式。
  - `vendor/etc/snapdragon_color_libs_config.xml`：`libsnapdragoncolor-qdcm.so`
    order=1（无 DisableColorTransform），`libsnapdragoncolor-pxlw.so` order=2
    **`DisableColorTransform=true`**。
  - 反汇编 `libsdmcore.so`：`ColorManagerProxy::ColorMgrSetColorTransform` 把 16 元素矩阵
    打包成 STC payload id=0x44 发给 STC；`libsnapdragoncolor-qdcm.so`
    `StcQdcmImpl::SetColorTransform` 校验矩阵后存入 `this+0x140` 并置 dirty；
    `StcQdcmImpl::ApplyColorTransform` 再把变换合入 PostBlendPCC。
  - 推断：因当前 QDCM ColorMode 无效，STC 没有有效模式输出参数，PCC/ColorTransform
    未真正下发到 DPU；同时 QDCM 校准（含 sRGB/P3 色域映射）也未应用 → 面板原生
    广色域直出，导致过饱和。
- **下一步方向（2026-12-17 更新）**：IDisplayColor 已证伪，QDCM 模式列表为空；
  现走 **Iris 直通**（`irisConfig -configure 516 1 <mode>` /
  `IIris::irisConfigureSet(0x204)`），详见 §3.5.1、§5 E4。

---

## 3. Vendor 层机制（核心，已调研，含未验证项）

### 3.1 HAL 服务（已验证在跑）

`lshal` / `service list`：

- `vendor.display.color@1.0~1.7::IDisplayColor/default`（`vendor.display.color@1.0-service`，PID 2073）
- `vendor.pixelworks.hardware.display@1.0/1.1::IIris/default`（PID 2116）
- `vendor.pixelworks.hardware.feature@1.0::IIrisFeature/default`（PID 2081）
- `color_display: [android.hardware.display.IColorDisplayManager]`
- `display: [android.hardware.display.IDisplayManager]`
- `lineagelivedisplay: [lineageos.hardware.ILiveDisplayService]`
- `vendor.qti.hardware.display.config.IDisplayConfig/default`

### 3.2 IDisplayColor HAL（已确认是死路，勿再走）

签名（来自 `vendor.display.color@1.0.hal`，`strings` 交叉确认）：

```
setActiveModesId(unsigned long display_id, unsigned int ?, int mode_id, unsigned int ?)
getActiveModeId(ulong, uint) -> (Result, int, uint, uint)
getModes(ulong, uint, DispModeType, uint) -> (Result, vec<ModeInfo>, uint)
getNumModes(...)
toggleSocketService(...)        // 1.7 独有
```

**2026-12-17 修正结论**：

- 之前“`HwBinder.getService(String)` 在 app_process 被 Killed”是**误判**：
  实际是调了不存在的单参重载抛 `NoSuchMethodException`，被 RuntimeInit 终止。
  改用两参 `HwBinder.getService(String iface, String instance)` 后，已成功拿到
  `android.os.HwRemoteBinder` 服务对象（`ProbeColor.java` 可复现）。
- 但反汇编 `vendor.display.color@1.0-service` 后确认：`IDisplayColor` 1.7
  vtable（0x8048，42 槽）中 **`getNumDisplay` / `getNumModes` / `getModes` /
  `getActiveModeId` / `getDefaultModeId` 全是硬编码返回 ENOSYS(-38) 的 stub**，
  不调用任何 `disp_api_*`。该 HAL 只真正实现了 init、deInit、
  `toggleSocketService(bool)`、`getRenderIntentsMap`、`setSPRMode`/`getSPRMode`。
  （早期把 `0x7260` 的 pps socket helper 当成 mode 方法、把回调 functor
  指针 `[x2+0x20]` 当成后端成员，均已更正；实现对象只有 0x18 字节 vptr+RefBase。）
- 因此 **E1/E2（走 IDisplayColor 枚举/切 mode）已排除**，不要写 Xposed 调它。

`toggleSocketService(bool)` (0x65b4) 会 `property_set("vendor.display.qdcm_socket_service","0"/"1")`，
`qdcmss.rc` 有 `on property:vendor.display.qdcm_socket_service=1 → start qdcmss`；
这是启动 qdcmss 的一条途径（写入属性，需用户同意）。

### 3.2.1 QService 转发通路（当前主线）

- vendor 侧已注册 `display.qservice: [android.display.IQService]`（`vndservice list`），
  `/vendor/bin/vndservice` 在 vendor 分区（不在 `/system/bin`，需绝对路径/su PATH）。
- `libqservice.so`：`BnQService::onTransact` 允许 root/shell/system uid；
  txn `24 (0x18)` 是普通命令转发：`QService::dispatch` 把请求透传给已连接的
  mClient（composer-service 端），mClient 为空时返回 `0x80000002`。
- 客户端调用链：`libsdm-disp-vndapis.so` 的 `disp_api_*` 包装函数 →
  `CommonDisplayAPIHandler` 构造 `int32 disp_id` + `int32 input_len` + 输入结构字节 →
  `IQService::dispatch` txn 24；reply 先读 `int32 status`。
- composer-service 侧 `HWCSession::notifyCallback` @0xa4c50 的 code 24：
  - 读 `int32 display_id`、`int32 payload_size`，要求 `dataAvail()==payload_size`；
  - 校验 `display_id <= 0x15` 且匹配 primary（`this+0x578`）或列表
    （`this+0x590..0x598`），不匹配打 `Skipping QDCM command dispatch on display = %d`
    并返回 status 0 空 payload；**实测 display_id=0 能通过此层**；
  - 调 `display->[+0xa8]->vtable[0xf0]` → `ColorSVCRequestRoute(req, resp, cfg, pending)`；
  - 返回 status 非 0 时只写 4 字节 status；status==0 时才写 `resp_size + payload`。
- `libsdm-color.so` 的 `ColorManager::ColorSVCRequestRoute` @0x3c9dc：
  按请求 payload 首 u32 请求 id 查跳转表（表在 0x1a1e0）分发到 `DisplayAPI*`：
  id 0 Init、1 DeInit、2 GetNumDisplays、3 GetDisplayInfo、4/5/6 GlobalCB、
  7 GetNumDisplayModes、8 GetDisplayModes、9 GetActiveDisplayMode、10 SetActiveMode、
  11 SaveDisplayMode、12 DeleteDisplayMode、13 SetDefaultDisplayMode …（0..0xd5）。
- **重要更正（2026-12-17）**：req 3/7/8/9 等校验的字段实际是 **client id**
  （ColorManager 的 4 个 client slot），**不是 display id**。此前"display_id=0
  被拒返回 7"的结论作废。
  - ColorManager client slot：4 项，`this+0x90+0xc*n` 为 active、`+0x94` 为
    client_type、`+0x98` 为 client_id；client_id 全局表指针在
    `base+0x66000+0xde0` 指向 `_ZN3sdm12ColorManager13ClientContext13kPredefinedIDE`
    （值 `[2,3,4,0,...]`）。未激活任何 client 时查询返回 7。
  - 先调 req 0 `DisplayAPIInit`（输入 8 字节 `i32 0 i32 0`，即 client_type=0）
    注册 client，返回 **client_id=2**（status 0，payload 8 字节 = 2）。
    这是设备侧状态变更（client slot 激活），测完可用 req 1 `DeInit` 清理。
  - 实测（client_id=2）：
    - req 2 `GetNumDisplays`（输入 16/20 字节，`[4]=flag`、`[8..15]=client_id`；
      返回 4B 活跃显示数）→ **2**；
    - req 3 `GetDisplayInfo`（输入 16 字节，`[4..11]=client_id(u64)`、
      `[12..15]=display_type`；输出 0x118 字节）→ width=1080、height=2400、
      name=`mdss_dsi_pd2172_6bmayz87s10h3e6w3c_dhq_dmcenap...`；
    - req 7 `GetNumDisplayModes`（输入 len 24（flag=0）/28（flag&1）；
      `[4]=flag`、`[8..15]=client_id`、`[20..23]=client_type`；client_type 0/2 →
      GetNumDisplayModes(0)+GetNumDisplayModes(1)，1 → GetNumDisplayModes(2)，3 → 0；
      输出 8B：数量+0）→ **client_type 0/1/2/3 均返回数量 0**
      （`00000000 00000008 00000000 00000000`）；
    - req 8 `GetDisplayModes`（输入 len 必须 28；`[4..11]=client_id`、
      `[16..19]=client_type`、`[24..27]=max_num_modes`；注意 client_id 在 raw+4
      未对齐，不是 raw+8；输出 max×264B）→ status 0、payload 全零；
    - req 9 `GetActiveDisplayMode`（输入 len 20/24；`[4]=flag`、`[8..15]=client_id`；
      输出 12B `mode_id(u32)+0+0`）→ **mode_id=`0xffffffff`(-1)**。
  - **已确认 ColorManager 当前没有任何 QDCM color mode**，且 logcat 在 req8 时出现
    `E/SDM: QdcmXmlStorage::EnumerateModes: Mobile: Failed to open file.`（3 次）。
  - 反汇编证据：
    - `QdcmMobileXmlStorage::EnumerateModes` @0x2fb7c：先调 `XmlDatabase::LoadFile()`，
      失败则打印 `QdcmXmlStorage::%s: Mobile: Failed to open file.`
      （字符串 @0x1718e）并返回 null；成功才调 `XmlDatabase::EnumerateModes`。
    - `QdcmMobileXmlStorage::Init` @0x2eda0（经 0x63bc8 thunk）→ 创建 `XmlDatabase`
      （0x430 字节，file_type=2）并调用 `SetXmlFilePath(file_type=2, panel_name)`。
    - `XmlDatabase::SetXmlFilePath` @0x30530：默认目录先 `stat("/mnt/vendor/persist/display")`，
      存在且为目录则用 `/mnt/vendor/persist/display`，否则 `/persist/display`；
      file_type=2 时路径格式 `%s/%s_%s.xml`（0x1475f），前缀 `disp_user_calib_data`
      （0x1a48c），四个候选目录 `/data/vendor/display`、`/usr/data/display`、
      `/oem/etc`、`/vendor/etc`，再加 panel_name 后缀。
  - 设备文件现状：
    - `/data/vendor/display/` 只有 `qdcm_mode_merge_version.json`；
    - `/mnt/vendor/persist/display/`（= `/persist/display`）只有 Iris 固件
      `irissoft_mdss_dsi_pd2172_amb678zy01_s6e3hc3_wqhd_cmd_panel.fw`、`pxlw_iris5.csv`、
      `pxlw_iris5_std.csv`、`calibration/`；
    - `/vendor/etc/display/` 只有通用 `qdcm_calib_data_*.json`（Sharp/r66451/nt36672e/
      sharp_1080p，非本机面板名）与 `DPU*.xml`、`backlight_calib_*.xml`；
    - **全设备均无 `disp_user_calib_data_*.xml`**，也无匹配本机面板名的
      `qdcm_calib_data_*.json`。
  - 内部 `GetNumDisplayModes`/`EnumerateDisplayModes`：模式列表在
    `PPFeaturesConfig+0xc0+client_type*8`，列表对象 `+8=count`、`+0x10=ptr`、
    内部条目步长 0x414；过滤规则：client_type 2 只接受 mode_id≥2000，client_type 0
    只接受 ≤999，client_type 1 跳过 1000..1999；遇到不合法条目会打日志并返回 0。
  - 下一步（只读）：查 `QdcmMobileXmlStorage::Init`/`QdcmHostXmlStorage::Init`/
    `XmlDatabase::Init` 调用者与 panel_name 来源；查 `QdcmHostXmlStorage` 加载
    `qdcm_calib_data_*.json` 的逻辑；查 `libsdmcore.so` 的 `GetStcColorModes`
    （vtable+0x268）及 STC/QDCM 库初始化，解释 `HWCColorModeStc` 为何只有
    NATIVE + 255/255/65535。
  - 已定位的 `libsdmcore.so` 符号：
    - `DisplayBuiltIn::GetStcColorModes(ColorModeList*)` @0x6fe24
    - `ColorManagerProxy::ColorMgrGetStcModes(ColorModeList*)` @0x94964
    - `DisplayBuiltIn::GetBlendSpaceFromStcColorMode(ColorMode const&)` @0x7d924
    - `ColorManagerProxy::ColorMgrGetModes` @0x954e4、
      `ColorMgrGetDefaultModeIDE` @0x958e0、`ColorMgrSetStcMode` @0x9734c
    - `libsdmcore.so` 在 PID 2096 映射基址需重新读 `/proc/<pid>/maps`

### 3.2.2 composer-service `HWCColorModeStc`（255/255/65535 来源已定位）

已从 `.gnu_debugdata` 提取 mini debuginfo 到 `tmp/composer-debug.elf`（672 符号），
关键地址：`HWCColorModeStc::Init` @0x62dc8、`PopulateColorModes` 内联其中、
`GetColorModeCount` @0x64b84、`GetColorModes` @0x64dbc、`GetRenderIntents` @0x64fac、
`SetColorTransform` @0x653cc、`ApplyCurrentColorModeWithRenderIntent` @0x65724、
`CacheColorModeWithRenderIntent` @0x66dc0、`HWCSession::SetColorMode` @0x9fb94 等。

- `Init` 开头调 `this->[0x8]->vtable[0x268](this+0x150)` 获取 STC 颜色模式列表
  （vector，元素 64 字节）；返回非 0 打印
  `Failed to get Stc color modes, error %d` 并清空 vector；
  vector 为空时走 `No color mode supported, add Native mode` / `Add Native mode`。
- 默认/占位 `snapdragoncolor::ColorMode` 模板值正是
  **`gamut=255, gamma=255, intent=65535, name="standard"`**
  （`movi d8, #0x0000ff000000ff` + `mov w19,#0xffff`），与 SDM 日志
  `StcManager::... Cannot find mode (gamut 255 gamma 255 intent 65535)` 完全吻合。
- 模式表结构（`__tree` 符号）：
  `map<HWC2 ColorMode, map<RenderIntent, map<DynamicRangeType, snapdragoncolor::ColorMode>>>`
  存于 `HWCColorModeStc+0x178`；`current_color_mode_` 在 +0x14，
  `current_render_intent_` 在 +0x18。
- `ApplyCurrentColorModeWithRenderIntent`：若模式表为空，或
  `current_color_mode_` 查表失败，则打印
  `Color mode = %d is not supported` 与
  `Cannot find mode for current_color_mode_ %d, current_render_intent_ %d, hdr_present %d`
  后直接返回 0（不调用 STC）；查表成功才走
  `Applying Stc mode (gamut %d gamma %d intent %d)...` →
  `SetStcColorMode` → 成功/失败日志。
- **当前推断（待验证）**：开机时 `GetStcColorModes` 失败或返回空 → `HWCColorModeStc`
  只挂了 NATIVE 兜底，且其 gamut/gamma/intent 仍是占位无效值 255/255/65535 →
  SF 只看到 NATIVE(0)，每次 `ApplyCurrentColorModeWithRenderIntent` 把无效三元组
  发给 SDM → `StcManager` 查不到模式 → QDCM 校准（含 sRGB/P3）完全不生效 →
  面板原生广色域直出、绿/红过饱和。
- 待查：`GetStcColorModes` 为什么失败/返回空（`libsdmcore.so` 的 vtable[0x268] 实现、
  `libsnapdragoncolor-qdcm`/`manager` 初始化、`qdcm.json` 解析、qdcmss 未启动是否相关）。
  开机日志已被覆盖，可用 `dumpsys`/触发重新初始化/重启 composer（需同意）确认。

### 3.3 QDCM 校准数据（`/vendor/etc/display/qdcm_calib_data_r66451_*.json`）

已拉到 `tmp/qdcm.json`（1.4 MB，含控制字符，需先清洗再 `json.loads`）。
根节点 `r66451_amoled_cmd_mode_dsi_visionox_panel_with_DSC` 下 6 个模式：

| 模式 | ColorPrimaries | GammaTransfer | RenderIntent | RenderIntentName | DynamicRange |
| --- | --- | --- | --- | --- | --- |
| `Native` | sRGB | sRGB | 0 | Standard | SDR |
| `sRGB` | sRGB | sRGB | 1 | Standard | SDR |
| `P3` | P3 | sRGB | 1 | Standard | SDR |
| `srgb_Game_Vibrant` | sRGB | sRGB | 256 | GCP_Vibrant | SDR |
| `p3_Game_Vibrant` | P3 | sRGB | 256 | GCP_Vibrant | SDR |
| `HDR` | P3 | sRGB | 1 | Standard | HDR |

`WhitePoint` 全为 6500。每模式含 `PostBlendPCC/GC/Gamut/IGC/Pa/...`（十六进制串，
是反序列化后的 blob，不是标准 JSON）。

**注意**：JSON 里的模式名**不是**可直接传的 mode id。真实 id 必须用
`getModes`/`getNumModes` 在设备上枚举。

### 3.4 qdcmss（socket daemon）

- `/vendor/etc/init/qdcmss.rc`：`service qdcmss /vendor/bin/qdcmss`、
  `socket qdcmsocket stream 0660 system adb`、`disabled`、
  `on property:vendor.display.qdcm_socket_service=1 → start qdcmss`。
- **当前未运行**：`vendor.display.qdcm_socket_service` 为空、无进程、无 socket。
- **无 CLI 参数**（`-h`/`--help`/`get` 全无输出）。

协议（**反汇编推断，未实机验证**）：

- 收包：`recvfrom(fd, buf, 4)` 先读 4 字节长度，再按长度读剩余。
- 包布局：`[0]=opcode`、`[8]=payload_size`、`[12]=...`。
- opcode 合法范围 `0x51–0xBA`，跳转表在文件 `0x3750`。
- 关键 opcode：`0x69=GetNumDisplayModes`、`0x6b=GetTargetOpMode`、`0x6c=SetTargetOpMode`。
- `SetTargetOpMode` 从 payload 取 `x0=[p]`、`w1..w4=[p+8..+0x14]`。
- 底层：`/vendor/lib64/libsdm-disp-vndapis.so` 的
  `disp_api_set_target_operating_mode` / `disp_api_get_target_operating_mode` /
  `disp_api_get_num_display_modes`。

> 风险：byte order / payload 布局可能有偏差，首次发包前应先用 `0x69` 只读探测。

### 3.5 Iris / IIrisFeature

- `irisConfig` 参数（`strings`）：`-panelread -setcsc -setlut -configure -inparm
  -pqtarget -getfeature -calibration -softcalibration -ccf1update -ccf2update -memc_level`。
  **`-setcsc` / `-setlut` 的完整参数格式未取到**（strings 无 usage，需实机 `irisConfig -h` 或反汇编）。
- `irisdbgc` 走 TCP 1415（`irisdbgd` 是 daemon）。
- 两个 HAL 的业务方法都是 HIDL 生成符号，字符串里没有独立的 `setColorMode`。
- 校准文件：`/mnt/vendor/persist/display/pxlw_iris5.csv`、`pxlw_iris5_std.csv`
  （`iris_configs.xml:189-190` 的 `McfList`，`Type=18`）。
  `adb pull` 直接读被拒，需 `su`。
- `libpwirisservice.so` 被 composer-service（PID 2096）加载；`IIris/default` 也注册在
  PID 2096（`vendor.pixelworks.hardware.display@1.1` 实现 `PxlwIrisHwService`）。
  `libpwirishalwrapper.so`（`PxlwSoftIrisClient` 等）与 `libpwirissoft.so`
  （`irisSetConfig`/`pxlwIrisSetConfigEx`/`QcomColorManager`）均在 PID 2096。
- `IIrisFeature` 只有 `getFeature(int)`；`libpwirisfeature.so` 读
  `persist.vendor.display.pxlw.iris_feature` 并 ioctl `irisGetFeatureIoctl`，与颜色模式无关。
- `irisdbgc`/`irisdbgd` 是 I2C 调试工具（TCP 1415），与颜色模式无关。
  设备无 pixelworks Java HIDL jar。

#### 3.5.1 Iris 直通链路（2026-12-17 已完整反汇编确认）

**`irisConfig` CLI 与 `IIris` HIDL 完全等价（已确认）**：

- 用法：`irisConfig -configure <type> <count> <values...>`、
  `irisConfig -get <type> <count> <values...>`。
  `-get` 必须带 `<count>` 个占位 values，否则越界读 argv 会 **Segmentation fault**。
- `-configure` 分支 @0x918c/0x9444：`atoi(argv[i+1])`→type，`atoi(argv[i+2])`→count
  （上限 0x100），`strtol` 读 count 个值；@0x94dc 调 0x864c → 0x5058 直接调
  `IIris` vtable slot `0x68`（`irisConfigureSet`）。
- `-get` 分支 @0x94f0/0x958c：调 0x5814 → 0x53d0 调 `IIris` vtable slot `0x70`
  （`irisConfigureGet`），打印 `get <values...>` + `result: %d`。
- 因此 **`irisConfig -configure 516 1 <mode>` 就是 `IIris::irisConfigureSet(0x204,[mode])`**；
  `irisConfig -get 516 1 0` 是 `IIris::irisConfigureGet(0x204,[0])`（只读）。

**`IrisService::SetColorModeWithRenderIntent` @0x555cc（HIDL 1.1 入口）**：

1. 先比较缓存 `this+0x3a0`(colorMode) / `this+0x3a4`(renderIntent)，相同则跳过。
2. 检查 `this+0xb94`（当前 0）与全局 `[base+0xb2000+0xe00]`。
3. 立即路径调 `IrisSoft::convertGamut(colorMode, renderIntent)` @0x7801c：
   在 `IrisSoft+0x1ad0` 的 vector（15 个三元组，来自 `iris_configs.xml`
   `SoftIrisColorModeList`）里线性查找匹配的 `(colorMode,renderIntent)`，
   返回第三个数；找不到返回 `IrisSoft+0x1ac8`（DefaultMode=1000）。
   结果写入 `IrisService+0x4394`。
4. 若 `this+0x3f8<=0 && this+0x3b5==0`（当前分别为 0、0），调
   `IrisService::irisConfigureSet(0x204, [mode])`；返回 -40 时把
   `this+0x3a8/0x3ac` 置 -1。

**`IrisService::irisConfigureSet` @0x4cb1c（0x204 分支 @0x4cf48）**：

- 若 `this+0x398==2 && this+0x39c==1` → 走 `convertGamut` 特殊路径；
- 否则 → `IrisSoft::configureSet(0x204, count, values, this+0x9b4)`；
- **本机运行时 `+0x398=1`、`+0x39c=1`，条件为假，走 `IrisSoft::configureSet` 正常路径。**

**`IrisSoft::configureSet` @0x763ec（0x204 分支 @0x765b8）**：

1. 取 `IrisService` 指针（`IrisSoft+0x8`）调 `GetConfig(0x21,1,&local=1)`，
   再 `setSoftIrisConfig(0x21,1,&local)`；
2. 把输入 `values[0]` 存到 `ctx+0x1c`（`ctx = IrisService+0x9b4`，即 `IrisService+0x9d0`；
   2026-12-17 实测该字段当前为 0，说明此前从未用 `irisConfigureSet(0x204)` 写过；
   `+0x9cc` 当前为 1，是另一个字段）；
3. 调 `setSoftIrisConfig(0x204, 1, &ctx+0x1c)`。

**`setSoftIrisConfig` @0x76eb4 → 底层**：

- `IrisSoft+0x1b18` 回调非空（运行时 `0x70f20493f8` =
  `PxlwIrisHwService::configSoftIris` @0x463f8，位于 libpwirisservice），
  `IrisSoft+0x1b20` 为 client 指针（运行时 `0x7226ecdfd0`）。
- `PxlwIrisHwService::configSoftIris` 把请求转发给 `[this+0x58]` 的
  `PxlwSoftIrisClient`（libpwirishalwrapper.so）：`setConfigEmi` @0xad34 →
  `pxlwIrisSetConfigEx` @0x11a20（libpwirissoft.so）。
- `pxlwIrisSetConfigEx(type,count,values)`：**count==1 时直接调
  `irisSetConfig(type, values[0])`**；count>1 才走 `irisSetConfigEx`。
- `irisSetConfig` @0x11a34 的 0x204 分支（跳转表 @0x5e59，base 0x11b68）→ @0x11c14：
  对每个 `PxlwScPostBlend` 实例调用 `setColorMode(mode)`，并把 mode 写入全局 +4。
- `PxlwScPostBlend::setColorMode` @0x30f5c：把 mode 存入 `this+0x1024`，
  清 `+0x1018/+0x101c`，`GamutProcessor::resetGamutBlend()`，置 `+0x2d0=1`（pending），
  下一帧 `processRenderIntent`/`setEdrSetting` 用 `+0x1024` 作为 gamut 索引
  查找固件 gamut 块（type 0x66）与 inParm。
- `IrisSoft::convertGamut(int,int)` @0x7801c 与 `convertGamut(int,bool,bool)` @0x77f2c；
  另有 `IrisService::configureSoftIris` @0x5346c（直接转 `IrisSoft::configureSet`）。

**运行时对象状态（composer PID 2096，2026-12-17 读取 `/proc/2096/mem`）**：

- `libpwirisservice.so` 映射 base `0x70f2003000`；全局 `sIrisService` @base+`0xb5b90`
  → IrisService 对象 `0x71a6ed9430`（scudo 指针掩码 `& 0x00ffffffffffffff`）。
- IrisService 字段：`+0x30`=IrisSoft `0x72b6f14030`；`+0x398`=1；`+0x39c`=1；
  `+0x3a0`=0；`+0x3a4`=0；`+0x3a8/0x3ac`=0；`+0x3b5`=0；`+0x3b8`=1；`+0x3f8`=0；
  `+0xb94`=0；`+0x4394`=-1；`+0x9cc`=1；`+0x9d0`(ctx+0x1c)=0；`+0x9d4`=6500；`+0xa20`=16383。
- IrisSoft 字段：`+0x0`=vtable `0x70f20b50c0`；`+0x8`=IrisService 指针；
  `+0x1ac8`=1000（DefaultMode）；`+0x1ad0` vector 长度 180B=45 int=15 三元组；
  `+0x1b18`=`0x70f20493f8`（`PxlwIrisHwService::configSoftIris`）；
  `+0x1b20`=`0x7226ecdfd0`。
- `IrisSoft+0x1ad0` 三元组来自 `SoftIrisColorModeList`，顺序与 §3.6 一致。

**只读 `irisConfig -get` 实测（设备上已执行，无写入）**：

| type | 命令 | 输出 |
| --- | --- | --- |
| 0x200 (512) | `irisConfig -get 512 1 0` | `get `（空），result 0 |
| 0x201 (513) | `irisConfig -get 513 1 0` | `get `（空），result 0 |
| 0x202 (514) | `irisConfig -get 514 1 0` | `get -1 10000 16383 9312 0 2047 0 1473`，result 0 |
| 0x203 (515) | `irisConfig -get 515 1 0` | `get 1`，result 0 |
| 0x204 (516) | `irisConfig -get 516 1 0` | `get 1 1`，result 0（`getColorMode` 返回 2 个 int：`+0x1024` 当前 mode=1、`+0x101a` 当前 gamut=1） |
| 0x205 (517) | `irisConfig -get 517 1 0` | `get 6500`，result 0 |

- 当前 `PxlwScPostBlend` mode=1（不是 `SoftIrisColorModeList` 里的 4/13/16/28/1000，
  可能是初始化默认值）；恢复原值时应写回 **1**。
- `-get` 输出为空时仍 `result: 0`，属正常。

**`libpwirissoft.so` 其他符号**：`QcomColorManager`（`enumerateDisplayModes` @0x15254、
`getModeInfo` @0x15808、`findGamutIdByModeId` @0x180a8、`convertGamutLut`、
`processHwConfig` @0x1678c）及 C 包装 `qcomEnumerateDisplayModes` @0x137b8、
`qcomGetNumDisplayModes`、`qcomGetDefaultModeID`、`qcomSetDisplayMode`、
`qcomGetCurrentColorModeId`、`qcomApplyDefaultDisplayMode`、`qcomGetModeInfo`；
字符串含 `bt2020`、`display_p3`、`bt2020_hlg`、`bt2020_pq`、`ColorGamut`、
`PostBlendGamut`、`/data/vendor/display/gamut.txt`、`/data/vendor/display/gamut%02d-%02d.txt`。

**`libsnapdragoncolor-pxlw.so` 的 STC 侧**：`PxlwScPostBlend::setColorMode` @0x30f5c /
`getColorMode` @0x310b4 / `processRenderIntent` @0x2e5a8 / `checkHdrSupport` /
`GamutProcessor`（`getGamutIndex` @0x39810、`processConfig` @0x39928 等）。
当前 STC 侧 `PxlwScPostBlend` 只有 fake standard 模式（见 §3.2.2/§3.7），
但 `irisConfig` 直调 `setColorMode` 会直接改同一个 `PxlwScPostBlend+0x1024`。

### 3.6 Iris 颜色模式映射（`/vendor/etc/iris_configs.xml:108-124`）

```xml
<SoftIrisColorModeList DefaultMode="1000">
  <ColorMode ColorMode="0" RenderIntent="0">13</ColorMode>     <!-- NATIVE/COLORIMETRIC -->
  <ColorMode ColorMode="7" RenderIntent="0">4</ColorMode>
  <ColorMode ColorMode="7" RenderIntent="258">28</ColorMode>
  <ColorMode ColorMode="7" RenderIntent="259">13</ColorMode>
  <ColorMode ColorMode="7" RenderIntent="268">4</ColorMode>
  <ColorMode ColorMode="7" RenderIntent="269">1000</ColorMode>
  <ColorMode ColorMode="7" RenderIntent="270">13</ColorMode>
  <ColorMode ColorMode="7" RenderIntent="271">4</ColorMode>
  <ColorMode ColorMode="7" RenderIntent="272">1000</ColorMode>
  <ColorMode ColorMode="7" RenderIntent="500">13</ColorMode>
  <ColorMode ColorMode="7" RenderIntent="502">28</ColorMode>
  <ColorMode ColorMode="7" RenderIntent="510">1000</ColorMode>
  <ColorMode ColorMode="9" RenderIntent="0">16</ColorMode>
  <ColorMode ColorMode="9" RenderIntent="500">13</ColorMode>
  <ColorMode ColorMode="9" RenderIntent="502">28</ColorMode>
</SoftIrisColorModeList>
```

Iris 内部档位取值集合：`{4, 13, 16, 28, 1000}`。

已知 AOSP `ColorMode` 枚举：`NATIVE=0`、`STANDARD=1`、`WIDE_COLOR=2`、`HDR=3`；
`7`、`9` 是 vendor 扩展（含义**未确认**）。
已知 RenderIntent：`0=COLORIMETRIC`、`1=ENHANCED`、`2=TONEMAP_ENHANCED`；
`256=GCP_Vibrant`、`258~272`、`500/502/510` 为 vendor 段。

**未验证**：`{4,13,16,28,1000}` 各自对应"标准/专业/鲜艳"哪一档。
当前系统 `ColorMode=0 + RenderIntent=0 → Iris 13`，很可能就是现在偏鲜艳的来源之一。

**2026-12-17 新线索：mode 值即 `InParmList` 的 Index（Chip=5 / Panel=0x50007）**。
`/vendor/etc/inparm/irissoft_mdss_dsi_pd2172_amb678zy01_s6e3hc3_wqhd_cmd_panel/`
下 `inParm1..30.txt` 的前 6 行是目标色域 primaries（rx,ry,gx,gy,bx,by）：

| mode 值 | InParm Index | 文件 | primaries（前 6 行） | 色域 | 白点（第 7-8 行） |
| --- | --- | --- | --- | --- | --- |
| **4** | 4 | inParm5.txt | 0.640,0.330,0.300,0.600,0.150,0.060 | **sRGB / Rec709** | 0.3127/0.3290 (D65) |
| **13** | 13 | inParm14.txt | 0.6815,0.3185,0.2635,0.6915,0.15,0.06 | **P3 变体** | 0.3010/0.3115 |
| **16** | 16 | inParm17.txt | 0.681,0.319,0.264,0.691,0.1505,0.0605 | **P3（D65）** | 0.3127/0.3290 (D65) |
| **28** | 28 | inParm29.txt | 0.708,0.292,0.170,0.797,0.131,0.046 | **BT.2020** | 0.303/0.313 |
| **1000** | — | `DefaultMode` | — | 默认/不指定 | — |

其余 inParm：Index 0-2 = BT.2020（2500/6500/10000K，Pcs=2 Mcf=0）；
Index 3-5 = sRGB（Pcs=0 Mcf=1）；Index 6-8 为 `Interpolation=10` 多 SubIndex 混合
（SubIndex 0=P3(inParm7-9)、1=P3(inParm13-15)、2=BT.2020(inParm1-3)）；
Index 9-11 = 低色温；Index 12-14 = P3（2500/6500/10000K）；
Index 15-17 = sRGB（2500/6500/10000K，Pcs=0 Mcf=1）；Index 18-29 = 其他色温变体。
`inParm.lst` 每行：`Index, Pcs, Mcf, Interpolation, SubIndex, ColorTemp, file`。

**强假设（待实测）**：
- **标准** → mode **4**（sRGB）
- **专业** → mode **16**（P3 D65；13 为 P3 但白点偏暖，可能作备选）
- **鲜艳** → mode **28**（BT.2020）
- 当前系统默认（未通过 `irisConfigureSet(0x204)` 设置过，mode=1）在原生广色域面板上
  没有做 sRGB 限幅，因此绿/红过饱和。

注意：`iris_configs.xml` 的 `SoftIrisColorModeList` 是按 Android ColorMode/RenderIntent
查表得到 mode 值（`IrisSoft::convertGamut`）；直接用 `irisConfig -configure 516 1 <mode>`
可绕过 Android ColorMode 限制，直接指定 mode。三档映射必须真机肉眼验证后再定。

### 3.7 两库处理顺序

`/vendor/etc/snapdragon_color_libs_config.xml` 同时启用
`libsnapdragoncolor-qdcm.so`（QDCM）与 `libsnapdragoncolor-pxlw.so`（Iris），
顺序 **qdcm → pxlw**。即最终画面 = QDCM 校准 × Iris 调整，调一档要两边都对。

**2026-12-17 状态**：
- `StcManager` 运行时（composer PID 2096）：init 成功、两库加载、map 1 项，
  但模式列表为空。根因链：无本机面板 QDCM 校准文件 → QDCM STC 模式列表空；
  pxlw STC 只提供唯一占位模式 `(gamut=255,gamma=255,intent=0xFFFE,name="standard")`，
  `StcManager::CreateMapForColorMode` 跳过 intent=0xFFFE → `HWCColorModeStc`
  模式表只剩 NATIVE + 占位三元组 255/255/65535。
- **Iris 服务侧独立可用**：`libpwirisservice.so` / `libpwirissoft.so` 的
  `IIris::irisConfigureSet(0x204)` → `PxlwScPostBlend::setColorMode(mode)` 不依赖
  STC 模式表，可直接切换 inParm gamut（见 §3.5.1、§3.6）。
- pxlw STC 库 `PxlwScPostBlend` 自身有 `setColorMode`/`GetModeList`/
  `ColorModeManager`（`initModeList`/`initFakeModeList`/`initVivoCoexistModeList`），
  但当前只有 fake standard；不要误以为 `ColorModeManager` 里有三档。

### 3.8 无简单属性/节点开关（已验证）

- `getprop` 里没有色彩切换属性；唯一相关 `vendor.display.qdcm_socket_service` 只控制 daemon 启停。
- `find /sys -type f | grep -iE 'color|gamut|qdcm|dspp|iris|gamma'` 无有效节点。
- **必须走 HAL/Binder 或 socket**，没有 `setprop` 一劳永逸的开关。

### 3.9 原厂固件

- 固件在 `.android/firmwares/update-full/PD2172F_EX_A_15.3.19.0.W30.V000L1-update-full/`，
  含 `system.new.dat` / `product.new.dat`（未解包）。
- **缺解包工具**：无 `brotli` 模块、无 `sdat2img`。
- 已知设备侧值：`settings get system display_color_mode` = **0**，
  `settings get secure display_engine_mode` = **0**，system `display_engine_mode` = `null`。
- grep 固件 `.dat` 未命中 `Standard/Professional/Vivid` 关联串 →
  **原厂三档的整数值映射未取到**。

---

## 4. 已尝试且失败的方案（勿重复）

1. **RRO overlay 填 `config_availableColorModes`** → 前提错误，设备早已是 `[0,1,2,3]`，
   `mSupportedColorModes` 仍 `[0]`。产物已删。
2. **`adb install` 静态 overlay** → `INSTALL_FAILED_INTERNAL_ERROR`：
   静态 overlay 必须与 framework 同签名且放系统分区。
3. **push 到 `/system/product/overlay/`** → `/` 只读（dm-6），remount 失败。
   `hybrid_mount` 模块（v6.2.6，OverlayFS/Magic Mount）理论上可 bind mount，
   但对颜色无效（根因不在 overlay），不必再试。
4. **`settings put system display_color_mode 2`** → 无效（`mActiveColorMode` 恒 0）。
5. **`cmd color_display set-saturation`** → 截图无变化。
6. **`setprop persist.sys.sf.color_saturation`（运行时）** → 无变化
   （**可能只是需要重启 SF，见 E0**）。

---

## 5. 下一步实验（按优先级，均需先征得用户同意）

### E-1. crDroid Display engine 七档实测（2026-12-16 已完成矩阵切换验证）

**已验证（只读 + 已获授权的 setting 切换）**：
- `display_engine_mode` 0..6 切换后 SF `colorTransformMatrix` 立即变化（见 §2.5.1 表）；
  logcat 有 `DisplayEngineController activated/deactivated` + `SetColorMatrix level: 350`。
- **但 `screencap` 截图不包含显示端颜色变换**：0..6 截图饱和度统计无差异。
- **物理屏当前被 scrcpy `--turn-screen-off` 关闭**，SDM 未实际输出。
- 已恢复 `display_engine_mode=4`。

**结论**：软件矩阵通道可用，但现有 7 档只是色调/对比度预设（且多数偏暖），
**无法替代真正的 sRGB/P3 色域切换**。仍需真机肉眼确认哪档观感可接受，或转 vendor 层。

**剩余可选验证**（需用户同意/配合）：
1. 点亮物理屏（退出 scrcpy `--turn-screen-off` 或 `input keyevent KEYCODE_POWER`），
   用户真机肉眼对比 0/2/4/6；同时看 logcat 是否出现
   `SDM: ColorManager::ColorMgrSetColorTransform: Success to SetProperty ...`。
2. 若模式 0（单位矩阵）下仍明显过饱和 → 确认根因在 vendor 色域/校准，直接转 E1/E2。

### E0. 属性 + 重启 SF 复测（次便宜，先做这个）

**假设**（未验证）：`persist.sys.sf.*` 只在 SF 启动时读取，运行时 setprop 无效。

**风险提示**：`stop surfaceflinger` 会让画面黑掉，且 system_server 依赖 SF，
可能连锁导致系统异常。更稳的做法是 `adb reboot`（重启整机，数据不丢）。
先问用户选哪个；**不要**在没确认恢复手段的情况下 stop SF。

```bash
# 1) 记录基线截图（用固定画面，如纯色测试图或系统设置页）
adb shell screencap -p > tmp/base.png

# 2) 强制 sRGB（AOSP 老牌开关；先记录原值以便回滚）
adb shell 'getprop persist.sys.sf.native_mode'
adb shell su -c 'setprop persist.sys.sf.native_mode 1'

# 3) 重启生效（二选一，优先整机重启）
adb reboot
# 或（风险较高）：adb shell su -c 'stop surfaceflinger; sleep 2; start surfaceflinger'

# 4) 等开机后截图对比；若生效，native_mode=1 就是"标准档"
adb shell screencap -p > tmp/native1.png

# 5) 回滚
adb shell su -c 'setprop persist.sys.sf.native_mode 0'
adb reboot
```

同样方法可复测 `persist.sys.sf.color_saturation`（0.0 / 0.5 / 1.0）。
注意 `color_saturation` 是 float，回滚值必须是 `1.0`。

**判据**：截图平均 (max−min) 明显下降 → 属性生效，标准档可以用它实现。
若仍无变化 → SF 完全忽略这些属性，转 E1。

> 若 E0 成功，**最简落地形态**是 KernelSU 模块：`service.sh` 里按 setting 值
> setprop + 触发 SF 重读（或开机时读 setting 决定属性值），不需要 Xposed。

### E1. 枚举真实 QDCM mode id（已改走 QService，见 E-2）

**IDisplayColor 路线已排除**：其 mode 方法全是 ENOSYS stub（§3.2）。
原计划用 Xposed 调 `IDisplayColor` 已作废。`app_process` 两参 `HwBinder.getService`
其实可用，但拿到服务也没用。

### E-2. 走 `display.qservice` txn 24 只读枚举/切换（当前主线）

```bash
# 注意：校验字段是 client_id，不是 display id。
# 先 req0 DisplayAPIInit(client_type=0) 注册 client（返回 client_id=2；状态变更，测完 req1 DeInit）
adb shell su -c 'vndservice call display.qservice 24 i32 0 i32 8 i32 0 i32 0'
# req2 GetNumDisplays
adb shell su -c 'vndservice call display.qservice 24 i32 0 i32 16 i32 2 i32 0 i64 2'
# req3 GetDisplayInfo(display_type=0)
adb shell su -c 'vndservice call display.qservice 24 i32 0 i32 16 i32 3 i64 2 i32 0'
# req7 GetNumDisplayModes，payload: [0]=7 [4]=flag [8..15]=client_id [20..23]=client_type
adb shell su -c 'vndservice call display.qservice 24 i32 0 i32 24 i32 7 i32 0 i64 2 i32 0 i32 0'
# req8 GetDisplayModes（client_id 在 raw+4；输出大，先过滤）
adb shell su -c 'vndservice call display.qservice 24 i32 0 i32 28 i32 8 i64 2 i32 0 i32 0 i32 0 i32 64'
# req9 GetActiveDisplayMode
adb shell su -c 'vndservice call display.qservice 24 i32 0 i32 20 i32 9 i32 0 i64 2 i32 0'
```

实测结果：req2=2、req3 正常、req7 各 client_type 均为 0、req8 全零、req9 modeId=-1。
说明 ColorManager 当前没有可枚举的 QDCM 模式；logcat 显示
`QdcmXmlStorage::EnumerateModes: Mobile: Failed to open file.`。
写操作 req 10 `SetActiveMode` 当前无模式可切，需用户明确同意后再测。

### E2b. 修复 HWCColorModeStc 初始化（治本方向）

若 qservice 证明 QDCM 模式存在且可切，但 HWC 仍只上报 NATIVE / 仍传 255/255/65535，
则问题在 `GetStcColorModes` 失败或模式表为空。排查 `libsdmcore.so` vtable+0x268 的
实现、STC/qdcm 库加载、`qdcm.json`、`vendor.display.qdcm_socket_service`/qdcmss，
以及 composer-service 启动参数/属性；必要时通过 overlay 配置或 Xposed hook
system_server（不能 hook vendor native 的 composer-service，除非用 zygisk 原生模块）。

### E3. qdcmss socket（E-2 不通时）

```bash
adb shell su -c 'setprop vendor.display.qdcm_socket_service 1'   # 拉起 daemon
# 用 Java/Python over adb forward 连 /dev/socket/qdcmsocket
# 先发 0x69 GetNumDisplayModes 只读探测，确认字节序
# 再发 0x6c SetTargetOpMode
```

### E4. Iris 直通切换 mode（2026-12-17 当前最高优先级，可逆，需用户同意）

**已确认**：`irisConfig -configure 516 1 <mode>` ≡
`IIris::irisConfigureSet(0x204,[mode])` → `IrisSoft::configureSet(0x204)` →
`PxlwScPostBlend::setColorMode(mode)`；本机走正常路径（§3.5.1）。
`irisConfig -get 516 1 0` 只读返回当前 `[mode, gamut]`（当前 `1 1`）。

**前置条件**：
1. 先让物理屏点亮（当前 scrcpy `--turn-screen-off` 使物理屏 `powerMode=Off`）。
   方法：退出 scrcpy 的 turn-screen-off（scrcpy 快捷键 `MOD+Shift+O`）或重启 scrcpy
   去掉 `--turn-screen-off`；确认 `dumpsys SurfaceFlinger` 物理屏 `powerMode=On`、
   `isEnabled=true`。必要时临时把 `screen_off_timeout` 改大，测完恢复 30000。
2. 用户在场观察真机屏幕（scrcpy/截图不能反映面板实际色域）。

**实验步骤（每步记录，可逆）**：
```bash
# 0) 记录原值（只读）
adb shell "su -c 'irisConfig -get 516 1 0'"
# 预期：get 1 1 / result: 0

# 1) 依次切换 mode 并肉眼观察（每步后停顿看屏幕，同时 logcat 看 Iris 日志）
for m in 4 13 16 28 1000; do
  adb shell "su -c 'irisConfig -configure 516 1 $m'"
  sleep 2
  adb shell "su -c 'irisConfig -get 516 1 0'"
done

# 2) 结束时恢复原值（当前 mode=1）
adb shell "su -c 'irisConfig -configure 516 1 1'"
adb shell "su -c 'irisConfig -get 516 1 0'"   # 确认回到 1
```

**实测结果（2026-12-17 深夜，物理屏点亮，用户肉眼确认）**：

| mode | `irisConfig -get 516 1 0` | 用户观感 |
| --- | --- | --- |
| 4 | `get 4 4` | **肉眼可见的饱和度降低，观感自然**（标准/自然色） |
| 13 | `get 13 13` | **更鲜艳，但没有原始值（mode 1）那样过度**（增强色/专业候选） |
| 16 | `get 16 16` | 鲜艳度与 13 差不多，但**偏黄**（不选） |
| 28 | `get 28 28` | 鲜艳度与 13 差不多，但**更亮**（饱和色/鲜艳候选） |
| 1000 | `get 1000 0` | 无效果 |
| 1（原值） | `get 1 1` | 初始广色域未限幅，绿/红过饱和 |

- 测试顺序 `4→13→16→28→1000→4`，全部返回 `result: 0`；当前设备停在
  `mode=1000`（用户手动测试后未恢复）。
- 结论：映射定为 **4=sRGB（自然色/标准）**、**13=P3（增强色/专业）**、
  **28=BT.2020（饱和色/鲜艳）**；16 偏黄不用；1000 无效。

**用户明确的新目标（2026-12-17）**：只做「设置 → 显示 → 颜色」里的
**自然色 / 增强色 / 饱和色**，让它们真正切换 Iris 色域：
- `Settings.System.display_color_mode`：0=自然色、1=增强色、2=饱和色、3=自动调节
  （`config_color_mode_options_values=[0,1,2,3]`，UI 由 `ColorModeScreen` /
  `ColorModePreferenceFragment` 调 `ColorDisplayManager.setColorMode()` 写入）。
- `ColorDisplayService` 已注册 `display_color_mode` 的 ContentObserver，
  但 `onDisplayColorModeChanged` 只走 `DisplayTransformManager.setColorMode`
  → SF；本机 SF 仅支持 NATIVE，所以**设置被写入但面板无变化**。
- 落地映射：0→4、1→13、2→28、3→4（自动调节暂按自然色兜底，用户只需前三档）。
- 落地形态：**KernelSU 模块 `pd2172f-display-color`**，root daemon 监听
  `display_color_mode`（或轮询），变化时执行
  `irisConfig -configure 516 1 <mapped>`；开机按当前 setting 应用。

**注意**：
- 若某档无变化或报错，记录 `irisConfig` 输出与 logcat；可再测 HIDL 入口
  `IIris::setColorModeWithRenderIntent(0, colorMode, renderIntent)`（走
  `SetColorModeWithRenderIntent` 缓存逻辑，可能因 `this+0x3a0/0x3a4` 缓存跳过）。
- `IrisService+0x3a0/+0x3a4` 缓存当前为 0/0；`irisConfig -configure` 不改这两个缓存，
  只改 `ctx+0x1c` 并下发 `setColorMode`。若之后系统调用
  `setColorModeWithRenderIntent`，可能覆盖我们的 mode，需要落地时考虑。
- 实验后把 `irisConfig -get 516` 恢复为 `1`，并确认物理屏状态/超时恢复原样。
- 仅当 CLI 路线确认有效后才实现持久化落地（KernelSU service / Xposed）。

### E5. 解包原厂固件取三档定义（可选，需先装工具）

需要：`pip install brotli`（或 `brotli` 命令）+ `sdat2img`。
解 `product.new.dat.br` / `product.new.dat` → 找 vivo Settings / SettingsProvider /
framework 里的 `display_color_mode` 取值与三档文案。

---

## 6. 落地形态（调研时的方案对比；最终采用 KernelSU 模块，见上文）

| 方案 | 做法 | 优点 | 缺点 |
| --- | --- | --- | --- |
| **KernelSU 模块 + CLI** | `service.sh` 里放一个 Java/脚本 CLI，通过 `app_process` 或 su 调用；快捷方式或 Termux 切档 | 开机可持久化，无需重启 | 需解决 `display.qservice` 的 display_id/模式切换；或走 qdcmss socket |
| **Xposed 模块** | hook `ColorDisplayService`，读 `display_color_mode` setting → 调 vendor HAL / socket | 能拿到 system_server 上下文，可直接调 HIDL | 需要 hook 与重启；三档 UI 要自己做 |
| **RRO overlay** | 仅用于填 framework 资源 | 最干净 | **对颜色无效，已排除** |

倾向：**Xposed 模块**（唯一稳定拿到 system_server 上下文的途径），
内部按 setting 值调用 vendor HAL；若 qdcmss socket 可用，则 KernelSU 脚本更轻。

参考现有模块：
- Xposed 骨架：`modules/xposed/pd2172f-brightness/`（`hook/BrightnessFix.java` + `build.sh`）
- 反射 system_server 类范例：`modules/xposed/pd2172f-battery/hook/BatteryFix.java`（`param.getClassLoader()`）
- KernelSU 模块骨架：`modules/kernelsu/pd2172f-udfps/`（`module.prop` + `service.sh` + `build.sh`）
- 公共构建库：`modules/common/build-lib.sh`；libxposed 桩：`modules/common/libxposed-api-stubs/`

---

## 7. TODO

- [x] 仓库现有实现盘点（无颜色相关实现）
- [x] 设备只读探测（SF / HAL / 属性 / 资源）
- [x] 原厂固件与 vendor 色彩机制调研
- [x] 排除 RRO overlay 路线（实测前提错误）
- [x] 排除 AOSP 运行时颜色 API（settings / set-saturation / 运行时 setprop）
- [x] 梳理 vendor 三条候选（IDisplayColor / qdcmss / Iris）
- [x] **新发现**：crDroid Display engine（`display_engine_mode` 0..6）可用，
      SF 矩阵路径通，当前值 4=Natural；Settings 已有 UI（2026-12-16 只读验证）
- [x] **E-1**：`display_engine_mode` 逐档切换，矩阵即时变化；但 screencap 不体现显示端变换，
      物理屏被 scrcpy `--turn-screen-off` 关闭；已恢复为 4（2026-12-16）
- [x] **E-1b**：点亮物理屏真机肉眼测 6/2/4/0：完全无可见变化；SDM 日志显示 STC 找不到
      当前 QDCM 模式（gamut 255 gamma 255 intent 65535）；已恢复 mode=4 / timeout=30000
- [ ] **E-1c**：只读 `IDisplayColor` 已证伪（mode 方法全 ENOSYS），改走 `display.qservice` txn 24（§3.2.1）
- [x] **E-2**：已用 client_id=2 只读枚举 req 2/3/7/8/9；当前 QDCM 模式数为 0、active modeId=-1（2026-12-17）
- [x] **新发现**：QDCM 无本机面板校准 → 模式列表为空；转 Iris 直通，已完整反汇编
      `IIris::irisConfigureSet(0x204)` → `PxlwScPostBlend::setColorMode(mode)` 链路，
      `irisConfig -configure 516 1 <mode>` 与 HAL 完全等价（2026-12-17）
- [x] **只读**：`irisConfig -get 512..517` 已测；当前 mode=1，ctx+0x1c=0；
      已确认 inParm Index 4=sRGB、13/16=P3、28=BT.2020、1000=Default（2026-12-17）
- [ ] **E4（当前最高优先级）**：点亮物理屏，可逆实测
      `irisConfig -configure 516 1 {4,13,16,28,1000}`，确定三档映射，结束恢复 mode=1
- [ ] **E-2b**：`StcQdcmImpl` 模式列表为空是否仅因缺本机 QDCM XML（低优先级，已被 Iris 绕过）
- [ ] **E0**：`persist.sys.sf.native_mode=1` + 重启，验证是否强制 sRGB（待用户同意）
- [ ] **E3**：qdcmss socket（备用）
- [ ] **E5**：解包固件取原厂三档定义（可选）
- [ ] 确定三档映射（标准/专业/鲜艳 → 具体参数）
- [ ] 选定落地形态并实现（dry-run 先行）
- [ ] 实机验证三档切换、绿红过饱和消失
- [ ] 回归：亮度修复 / UDFPS / 电池修复不受影响
- [ ] 归档 `docs/notes/display-color/notes.md` + 补 `docs/notes/README.md` 索引
- [ ] 清理 `tmp/`

---

## 8. 文件清单

### 本任务目录 `.agents/works/display-color/`

| 文件 | 用途 | 可否删除 |
| --- | --- | --- |
| `plan.md` | 本文件 | 保留至归档 |
| `tmp/sat.py` | 截图饱和度对比脚本（附录 A） | 归档前保留 |
| `tmp/qdcm.json` | QDCM 校准数据（1.4 MB） | 归档前保留 |
| `tmp/iris_configs.xml` | Iris 配置（含 SoftIrisColorModeList） | 归档前保留 |
| `tmp/libpwirisservice.so`, `tmp/pwirisservice-all.txt` | IrisService/IrisSoft 反汇编（0x204 链路） | 归档前保留 |
| `tmp/libpwirissoft.so`, `tmp/softcfg.txt`, `tmp/irissetex.txt` | IrisSoft::configureSet / irisSetConfig / PxlwScPostBlend::setColorMode | 归档前保留 |
| `tmp/libpwirishalwrapper.so` | PxlwSoftIrisClient / PxlwSoftirisWrapper | 归档前保留 |
| `tmp/vendor.pixelworks.hardware.display@1.0.so`, `@1.1.so`, `tmp/vendor.pixelworks.hardware.feature@1.0.so` | IIris HIDL 接口定义 | 归档前保留 |
| `tmp/irisConfig`, `tmp/irisconfig-all.txt` | irisConfig CLI 反汇编（-configure/-get） | 归档前保留 |
| `tmp/convertgamut.txt` | IrisSoft::convertGamut 反汇编 | 归档前保留 |
| `tmp/libsnapdragoncolor-pxlw.so`, `tmp/pxlw-all.txt` | pxlw STC 库与 GamutProcessor 反汇编 | 归档前保留 |
| `tmp/svc2_d.txt` | `dexdump -d` services classes2.dex（含 DisplayEngineController 反编译） | 归档前保留 |
| `tmp/fw3.txt` | framework classes3.dex dexdump（Settings.Secure 常量） | 可删 |
| `tmp/Settings.apk` | 设备 Settings.apk（106 MB，用于查 display_engine_settings.xml/字符串） | 归档前删 |
| `tmp/settings-apk/` | 尝试解包产物（失败，可删） | 可删 |
| `tmp/ProbeHal.java` | HwBinder 反射探针（app_process 被 Killed） | 可删，结论已记录 |
| `tmp/hal-out/`, `tmp/color-out/`, `tmp/color2-out/` | 探针编译产物 | 可删 |
| `tmp/framework.jar`, `tmp/services.jar` | 设备拉取的 jar | 可删 |
| `tmp/fw_dex/`, `tmp/svc_dex/`, `tmp/fw3.txt`, `tmp/svc2.txt` | dexdump 产物 | 可删 |
| `tmp/framework-res.apk` | 设备 framework-res | 可删 |

已删除：`resources/display-color/`（错误前提的 overlay 产物）、
`tmp/overlay-build/`、`tmp/build_probe_overlay.py`、`tmp/screen_*.png`。

### 相关仓库文件

- `tools/gsi-adapt/gsi_adapt/rro.py` — `build_rro()` 静态 RRO 构建（本次已证对颜色无效）
- `tools/gsi-adapt/gsi_adapt/display.py` — `render_values_xml()`，支持 `integer-array`
- `resources/gsi-adapt/framework-res.apk` — 构建用 framework-res（默认值，非运行时值）
- `modules/xposed/pd2172f-brightness/` — Xposed 模块模板
- `modules/xposed/pd2172f-battery/hook/BatteryFix.java` — 反射 system_server 范例
- `modules/kernelsu/pd2172f-udfps/` — KernelSU 模块范例
- `dev/build-device.sh`, `dev/clean.sh` — 新增模块/产物需接入

---

## 9. 未解问题

1. `display_engine_mode` 0..6 的真机肉眼效果？是否足以解决"绿/红过饱和"？
   （矩阵切换已验证；截图无法判效，待 E-1b 真机肉眼）
2. 现有 `display_engine_mode=4` 是用户手选还是系统默认？来源需确认。
   （矩阵显示 4 会压绿/蓝且 +4.3% 饱和，可能反而加重偏色）
3. `persist.sys.sf.native_mode` / `color_saturation` 是否只在 SF 启动时读取？（E0 回答）
4. QDCM mode id 列表与当前 modeId？（改由 `display.qservice` req 7/8/9 回答）
5. ~~ColorManager 内部的有效 display id~~ 已更正：校验字段是 client_id（req0 注册得 2）；当前 QDCM 模式数为 0、active modeId=-1。
6. `HWCColorModeStc::Init` 调用的 `GetStcColorModes`（display vtable+0x268）为何
   失败或返回空？是 qdcm 库加载失败、qdcm.json 解析失败，还是需要 qdcmss/属性？
   （低优先级：已确认本机无 QDCM 面板校准文件，且 Iris 直通可绕过）
7. **Iris mode `{4,13,16,28,1000}` 与"标准/专业/鲜艳"的对应关系？**
   已按 inParm 推断 4=sRGB、16=P3 D65、13=P3 偏暖、28=BT.2020、1000=Default，
   待 E4 真机实测确认。
8. `irisConfig -setcsc` / `-setlut` 参数格式？（不再需要，`-configure` 已够用）
9. 原厂 `display_color_mode` 三档整数值？（E5）
10. 当前偏鲜艳到底来自 QDCM `Native` 还是 Iris 13 的增强？需要分别关闭验证。
    （QDCM 模式列表为空已排除 QDCM 贡献；Iris mode=1 未走 SoftIrisColorModeList 的 13）
11. `cmd color_display set-saturation` 无效，是 SF 不支持还是 ColorDisplayService 未接线？
    可查 `dumpsys SurfaceFlinger --color` 与 `DisplayTransformManager` 是否被调用。
    （现已确认 `setColorMatrix` 路径本身可用，重点查 GlobalSaturationTintController 的 level 语义）
12. **落地时如何让三档选择持久化且不被系统覆盖**：
    `irisConfig -configure` 直接改 Iris mode，但系统后续若调用
    `IIris::setColorModeWithRenderIntent` 会按 `SoftIrisColorModeList` 覆盖；
    需在落地前确认谁调用它、是否会在亮屏/切应用时触发，以及如何同步 SF ColorMode。

---

## 10. 已排除的替代方案（记录以免重复调研）

| 方案 | 排除原因 |
| --- | --- |
| LiveDisplay（crDroid/Lineage） | `lineagelivedisplay` 服务存在但无 shell 命令；且其实现走 AOSP 颜色 API，同样受 SF 只支持 NATIVE 限制 |
| Treble Settings 厂商颜色键 | explore agent 已确认无相关键；本机厂商颜色键无效 |
| `vendor.qti.hardware.display.config.IDisplayConfig` | 是 QDCM **配置**服务（读 JSON、绑 blob），不是运行时切模式入口 |
| `/sys/class/...` 色彩节点 | `find /sys` 无有效 gamut/qdcm/dspp 节点 |
| 改 framework-res 资源（RRO） | 设备已是 `[0,1,2,3]`，SF 仍只 NATIVE，无效 |
| 装 magisk/ksu 模块 bind mount overlay | 根因不在 overlay 层，无意义 |

---

## 11. 关键坑与经验

1. **`aapt2 dump resources` 读的是 APK 里的默认值，不是运行时值。**
   判断资源实际值必须用 `adb shell cmd overlay lookup android <res>`。
   这次就是被 `aapt2` 的"空数组"误导，做了无用的 overlay。
2. **`adb install` 装不了静态 overlay**：报
   `Overlay ... and target android signed with different certificates, and the overlay lacks <overlay android:targetName>`。
   静态 overlay 必须与 framework 同签名 + 放系统分区。
3. **`/` 只读（dm-6）**，`mount -o rw,remount` 一定失败，别再试 push 系统分区。
4. **`HwBinder.getService` 在 `app_process` 里会被 Killed**，不是权限问题，是 HIDL
   binder 上下文限制。必须在 system_server（Xposed）或 vendor 侧客户端里调。
5. **`display_engine_mode` 是 AOSP 标准 `Settings.Secure` 常量**，不是 vivo 私有 key。
6. **`qdcm.json` 含控制字符**，直接 `json.load` 会失败，需先
   `re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', ' ', raw)` 再 `json.loads(strict=False)`。
7. **截图对比必须同画面**：跨画面比较平均饱和度无意义（桌面 38.94 vs 设置页 15.78）。
8. **`irisConfig` / `qdcmss` 无参数时不打印帮助**，别指望 `-h`。
9. **不要被"SF 只支持 NATIVE"误导为"SF 不能做颜色变换"**：color mode 切换失效，
   但 `DisplayTransformManager.setColorMatrix` 仍有效（crDroid Display engine 正在用）。
   判断矩阵是否生效直接看 `dumpsys SurfaceFlinger | grep colorTransformMatrix`。
10. **DisplayEngineController 模式数组是 `{R,G,B,Sat,Contrast,Value,Hue}`（后三项/255）**，
   且本机 `mNeedsLinear=true`（gamma 2.2），手算矩阵必须走线性分支才能对上。
11. **Settings 已有 Display engine UI**：`res/xml/display_engine_settings.xml`，
   key=`display_engine_mode`，值 `0..6`，默认值 0；别重复造 UI。
12. **`screencap` 抓不到 SF 显示端颜色变换**（`colorTransformMatrix` 在 HWC/SDM 合成阶段
   应用），所以切档后截图饱和度不变属正常现象，别误判为"切档无效"；验证矩阵是否变化
   看 `dumpsys SurfaceFlinger | grep colorTransformMatrix`，验证实际观感只能靠真机肉眼。
13. **scrcpy `--turn-screen-off` 会让物理屏 `powerMode=Off`**（SF 中物理屏
   `isEnabled=false`，只有 `Virtual display: scrcpy` 在输出）；此时 SDM 不应用/不记录
   ColorTransform。做真机颜色实验前先确认物理屏点亮。
14. **DisplayEngine 7 档实测矩阵见 §2.5.1**：除 0 外都压绿/蓝（偏暖），6 最暗最黄；
    0=单位矩阵是唯一中性档。
15. **SDM 日志成功 ≠ 面板生效**：切 `display_engine_mode` 后 SDM 有
    `ColorMgrSetColorTransform: Success` + `SyncColorTransform`，但真机屏幕完全无变化；
    同时 SDM 持续报 `StcManager::... Cannot find mode (gamut 255 gamma 255 intent 65535)
    in mode list`。排查颜色问题必须同时看 STC/QDCM 当前 ColorMode 是否有效。
16. **vendor 颜色库顺序**：`/vendor/etc/snapdragon_color_libs_config.xml` 中 qdcm(order1)
    启用 ColorTransform，pxlw(order2) 设 `DisableColorTransform=true`；当前 STC 模式查找失败。
17. **测真机颜色时注意 scrcpy 与息屏**：scrcpy `--turn-screen-off` 会关物理屏；普通
    `KEYCODE_WAKEUP` 在 Wakefulness=Awake 时不生效，必要时先 `KEYCODE_POWER` 再
    `KEYCODE_WAKEUP`；`screen_off_timeout=30000` 容易在测试中息屏，可临时改大再恢复。
18. **`screencap`/scrcpy 都不含显示端 QDCM/PCC 变换**，不能作为颜色档位判据。
19. **`HwBinder.getService` 两参可用**（`(iface, instance)`）；之前 app_process 被
    Killed 是误用单参重载抛 `NoSuchMethodException`。看真实异常查 `logcat -b crash`。
20. **`IDisplayColor` 1.7 的 mode 方法全是 ENOSYS stub**（getNumDisplay/getNumModes/
    getModes/getActiveModeId/getDefaultModeId），别再花时间写 Xposed 调它。
21. **`vndservice call display.qservice 24` 的 reply**：status 非 0 时只有 4 字节
    status（无 resp_size/payload）。`status=7` = `DisplayAPIGetNumDisplayModes`
    的无效 display id 错误，不是 payload 布局错误；HWC 层接受 display_id=0，
    但 ColorManager 内部 display id 不同（需另找）。
22. **`HWCColorModeStc` 默认 `snapdragoncolor::ColorMode` 模板是
    `gamut=255 gamma=255 intent=65535`**，与 SDM `Cannot find mode` 日志一致；
    排查 STC 失效先看 `GetStcColorModes` 是否失败导致模式表为空。
23. **composer-service 符号靠 `.gnu_debugdata`**：`dd` 取 offset `0xdfae9` size
    `0x5fa4` 后 `xz -dc` 得 mini debuginfo ELF；`objcopy` 不支持该 aarch64 输入。
24. **`llvm-objdump -s --start-address` 的地址是 VMA**，不是文件偏移。
25. **HIDL 服务日志 tag 为 NULL**（`vendor.display.color@1.0-service`），
    `logcat --pid` 抓不到；`adb pull` 读 `/vendor/lib64` 部分文件被拒，需 `su` 或
    `adb exec-out su -c cat`。
26. **`irisConfig -get` 必须带 `<type> <count> <values...>`**：
    `irisConfig -get 516 1` 会因缺 values 越界读 argv 直接 Segmentation fault；
    正确只读写法是 `irisConfig -get 516 1 0`（返回 `get 1 1`）。
27. **`irisConfig -configure 516 1 <mode>` 不是改 QDCM，而是改 Pixelworks SoftIris gamut**：
    type `0x204` 最终落到 `PxlwScPostBlend::setColorMode(mode)`（`+0x1024`），
    mode 即 inParm 索引（4=sRGB、13/16=P3、28=BT.2020、1000=Default）。
28. **Iris 直通绕过 `SetColorModeWithRenderIntent` 缓存**：
    `IrisService+0x3a0`(colorMode)/`+0x3a4`(renderIntent) 当前 0/0；
    `irisConfigureSet(0x204)` 不更新这两个缓存，只更新 `ctx+0x1c`(IrisService+0x9d0)
    并调用 `setSoftIrisConfig(0x204)`。落地时若系统再调
    `setColorModeWithRenderIntent`，可能覆盖。
29. **`IrisService::irisConfigureSet` 0x204 有特殊分支**：
    仅当 `+0x398==2 && +0x39c==1` 时走 `convertGamut`；本机是 1/1，走
    `IrisSoft::configureSet` 正常路径。别被 `+0x398` 的 "2" 分支误导。
30. **`IrisSoft+0x1b18` 回调**：运行时 `0x70f20493f8` 是
    `PxlwIrisHwService::configSoftIris`（libpwirisservice），它再调
    `PxlwSoftIrisClient`（libpwirishalwrapper）→ `pxlwIrisSetConfigEx`
    （libpwirissoft）；count==1 时走 `irisSetConfig`（不是 `irisSetConfigEx`）。
31. **`pxlwIrisSetConfigEx` 与 `irisSetConfigEx` 是两条路**：
    `pxlwIrisSetConfigEx(type,count,values)` 在 count==1 时调
    `irisSetConfig(type, values[0])`；`irisSetConfigEx` 的跳转表里 0x204 反而
    是未处理返回，别只看 `irisSetConfigEx` 就以为 0x204 无效。
32. **`/proc/<pid>/mem` 读取地址用十进制**：`dd bs=1 skip=<十进制>`；
    对象地址可能带 scudo tag，需 `& 0x00ffffffffffffff`；
    读到的 `IrisService+0x9cc=1` 与 `+0x9d0=0` 不要混（`ctx+0x1c` 是 `+0x9d0`）。
33. **Iris 直通是否生效必须真机看屏**：screencap/scrcpy 不含面板色域处理；
    且当前 scrcpy `--turn-screen-off` 会让物理屏 `powerMode=Off`，
    测试前先确认 SF 物理屏 `powerMode=On`、`isEnabled=true`。

---

## 12. 工作区与恢复步骤（调研结束时的记录；最终清理与状态见上文）

- **git**：本任务**无任何提交**，`git status --short` 仅 `.agents/works/display-color/` 未跟踪产物。
- **设备**（2026-12-17）：无持久改动；`display_engine_mode=4`、`display_color_mode=0`、
  `screen_off_timeout=30000`、`persist.sys.sf.native_mode=0`，其余临时属性已恢复原值。
  **注意**：通过 `display.qservice` req0 注册了 client_id=2 的 client slot（未清理）；
  Iris mode 仍为 1（未写入过）；物理屏当前被 scrcpy 关闭（`powerMode=Off`）。
- **产物**：只在 `.agents/works/display-color/` 下，未触碰 `resources/`、`modules/`、`dev/`。
- 设备 `/data/local/tmp/displaycolor-*.jar` 为本次探针产物，归档前可清理（勿删其它文件）。

恢复工作：

1. `adb devices` 确认设备在线，`adb shell su -c id` 确认 root 可用。
2. 读本文件 §3.5.1、§3.6、§5 E4，先点亮物理屏，再做可逆 Iris mode 实验
   （`irisConfig -configure 516 1 <mode>`，结束恢复 `1`）。
3. 任何写入（`settings put`、setprop、HAL、装模块、刷 overlay）前先征得用户同意；
   `irisConfig -configure` 属设备侧写入，必须先获得用户明确同意。
4. 清理：用 `vndservice call display.qservice 24 ...` req1 `DeInit` 释放 client_id=2；
   确认 `irisConfig -get 516 1 0` 回到 `1 1`；恢复 `display_engine_mode=4`、
   `screen_off_timeout=30000`、物理屏状态；删除 `/data/local/tmp/displaycolor-*.jar`。
5. 若 E4 成功，再确定三档映射与落地形态（KernelSU service / Xposed），先 dry-run。
   每次实验前后记录 `dumpsys SurfaceFlinger` 的 colorTransformMatrix 与
   `irisConfig -get 516 1 0`。

---

## 附录 A：截图饱和度统计脚本

用于量化验证"画面是否真的变了"。脚本已存于 `tmp/sat.py`，
用法 `python3 .agents/works/display-color/tmp/sat.py a.png b.png`。

```python
import struct, sys, zlib

def read_png(path):
    d = open(path, 'rb').read()
    assert d[:8] == b'\x89PNG\r\n\x1a\n'
    pos = 8; idat = b''; w = h = ct = None
    while pos < len(d):
        ln = struct.unpack('>I', d[pos:pos+4])[0]
        typ = d[pos+4:pos+8]; data = d[pos+8:pos+8+ln]; pos += 12 + ln
        if typ == b'IHDR': w, h, _bd, ct = struct.unpack('>IIBB', data[:10])
        elif typ == b'IDAT': idat += data
        elif typ == b'IEND': break
    raw = zlib.decompress(idat); ch = {0:1, 2:3, 4:2, 6:4}[ct]
    stride = w * ch; rows = []; prev = bytearray(stride); i = 0
    for _ in range(h):
        f = raw[i]; i += 1; cur = bytearray(raw[i:i+stride]); i += stride
        for x in range(stride):
            a = cur[x-ch] if x >= ch else 0
            b = prev[x]
            c = prev[x-ch] if x >= ch else 0
            if f == 1: cur[x] = (cur[x] + a) & 255
            elif f == 2: cur[x] = (cur[x] + b) & 255
            elif f == 3: cur[x] = (cur[x] + ((a + b) >> 1)) & 255
            elif f == 4:
                p = a + b - c
                pa, pb, pc = abs(p-a), abs(p-b), abs(p-c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                cur[x] = (cur[x] + pr) & 255
        rows.append(cur); prev = cur
    return w, h, ch, rows

def sat(path):
    w, h, ch, rows = read_png(path)
    tot = 0; n = 0
    for y in range(0, h, 4):
        r = rows[y]
        for x in range(0, w, 4):
            if ch >= 3:
                R, G, B = r[x*ch], r[x*ch+1], r[x*ch+2]
                tot += max(R, G, B) - min(R, G, B); n += 1
    return tot / n

for p in sys.argv[1:]:
    print(p, round(sat(p), 3))
```

历史基线值（1080×2400 全屏截图，平均 max−min）：
- 正常桌面 ≈ 38.94
- 某系统页 ≈ 15.78

只做**同画面**前后对比，跨画面绝对值无意义。

---

## 附录 B：常用只读探测命令

```bash
# SF / display 状态
adb shell dumpsys display | grep -E 'mSupportedColorModes|mActiveColorMode|ColorMode'
adb shell dumpsys SurfaceFlinger | grep -iE 'ColorMode|renderIntent|dataspace'

# 属性与设置
adb shell 'getprop | grep -iE "persist.sys.sf|qdcm|iris"'
adb shell 'settings get system display_color_mode; settings get secure display_engine_mode'

# HAL 服务
adb shell lshal | grep -iE 'display|iris'
adb shell service list | grep -iE 'display|color|iris'

# overlay 真实运行时值（关键！不要用 aapt2 dump 判断）
adb shell cmd overlay lookup android android:array/config_availableColorModes
adb shell cmd overlay dump --verbose android

# vendor 配置
adb shell su -c 'cat /vendor/etc/init/qdcmss.rc'
adb shell su -c 'ls -la /vendor/etc/display/'
```
