# 熄屏指纹图标亮度修复

日期：2026-12-27
状态：已完成（离线实现、离线验证、新 GSI 刷入与实机验证均通过，已提交并归档）

## 问题

用户反馈：熄屏状态下指纹图标亮度太低，在亮光环境几乎不可见；期望接近原厂：
AOD 关/开时，运动/抬起短暂显示指纹图标或 AOD，静默后全黑；保留口袋/距离门控、
双击亮屏、现有相机移除基线、显示颜色模式和 restore 触发器。

## 目标

在不破坏现有熄屏行为（运动/抬起短显、AOD 静默全黑、遮挡门控、双击亮屏）的前提下，
提高熄屏指纹图标 / AOD 在亮光环境下的可读性，尽量接近原厂。

## 约束

- 写设备/设置/安装新 APK 或模块前先征得用户同意；每次新 push 前再确认。
- 修复优先级：gsi-adapt overlay/静态属性 → 镜像内打包 → Xposed → KernelSU 模块。
- 不回退已有 overlay、daemon 1.2.0、DozeFix 0.1.0 行为。
- 汇报分清“已改 / 已验证 / 未验证 / 风险”；单测通过不等于实机可用。
- 复杂任务计划实时更新；所有验证完成前不提交，不留“待验证/尚未验证”字样。

## 已确认证据（只读调研）

### 原厂资源

- 原厂 `FrameworksResCommon_Sys.apk` overlay：
  - `integer/config_screenBrightnessDoze = 17`（基础值 1）
  - `bool/config_dozeAlwaysOnDisplayAvailable = true`
  - `bool/config_dozeAfterScreenOff = true`
  - `bool/config_dozeAlwaysOnEnabled = false`
  - `string/config_dozeComponent = com.android.systemui/com.android.systemui.doze.DozeService`
- 原厂 `SystemUIResCommon_Sys.apk`：`doze_display_state_supported=true`。
- 原厂 base `framework-res`：`dimen/config_screenBrightnessDozeFloat=0.0`、
  `integer/config_screenBrightnessDoze=1`、`dimen/config_screenBrightnessDimFloat=0.05`、
  `dimen/config_screenBrightnessMinimumDimAmountFloat=0.04`。
- 原厂 SystemUI 没有 GSI 的 `config_udfpsFrameworkDimming`、`config_udfpsMtkGhbmDimming`、
  `config_udfpsColor`、`config_udfpsHbmDimLayer`，没有可移植的 UDFPS HBM 资源。
- 原厂 `AlwaysOnDisplayPolicy` 读 `R.integer.config_screenBrightnessDoze`（17），
  原厂 `DozeScreenBrightness` 用整数亮度并做 `clampToUserSetting` /
  `clampToDimBrightnessForScreenOff`（`floor(0.04*255)=10`，上限 `config_screenBrightnessDim=10`）。
  原厂 `DozeMachine$Service$Delegate.setDozeScreenBrightness(int)` 最终转成 float 亮度；
  17 对应 `BrightnessSynchronizer.brightnessIntToFloat(17) = (17-1)/254 ≈ 0.062992`。

### 当前 GSI / 设备路径

- GSI `DisplayDeviceConfig.loadDozeBrightness`：
  1. display-config XML 有 `dozeBrightnessSensorValueToBrightness` 时用其映射；
  2. 否则有 `defaultDozeBrightness` 时用其值（经背光换算）；
  3. 否则读 `dimen/config_screenBrightnessDozeFloat`；
  4. 只有该 float 恰好等于 `-2.0` 才回退读 `integer/config_screenBrightnessDoze` 并
     `brightnessIntToFloat`。
- 设备 `DisplayDeviceConfig` 从 `<config.xml>` 加载，无 display-config XML 默认值，
  `mDozeBrightnessSensorValueToBrightness=null`；GSI
  `config_screenBrightnessDozeFloat=0.0`，所以 `mDefaultDozeBrightness=0.0`，
  `mScreenBrightnessDozeConfig=0.0`。整数 `config_screenBrightnessDoze=1` 被忽略。
- 设备 `DisplayDeviceConfig` 映射：`mBacklight=[0.011811024,1.0]`、
  `mNits=[2.0,800.0]`、`mBrightness=[0.0,1.0]`、`mBrightnessDim=0.05`、
  `mScreenBrightnessMinimumDimAmount=0.04`、`mDozeScaleFactor=1.0`。
- 设备 `dumpsys display` 确认 `mDefaultDozeBrightness=0.0`、
  `mScreenBrightnessDozeConfig=0.0`、`mBacklight=[0.011811024,1.0]`。
- GSI `DozeScreenBrightness.resetBrightnessToDefault`：取
  `min(mDefaultDozeBrightness, DisplayManager.getBrightness(0))`，再经
  `clampToDimBrightnessForScreenOff`（触发时 `max(0, min(brightness - 0.04, 0.05))`）。
  设备 `config_doze_brightness_sensor_type=""`，不注册 Doze 光感，默认亮度决定
  pulse/AOD 亮度。
- 设备当前设置：`doze_always_on=1`、`doze_enabled=0`、`screen_off_udfps_enabled=null`；
  doze 状态 `DOZE_AOD_PAUSED`；dpms Off、lcd_on=0。
- 现有 display/fod overlay 已启用；`me.phh.treble.overlay.misc.aod_systemui` 未启用。
- GSI SystemUI 资源：`config_doze_brightness_sensor_to_brightness=[-1,2,5,27,28]`，
  `doze_brightness_sensor_type=""`，`config_udfpsColor=#ffffffff`，
  `config_udfpsHbmDimLayer="OnScreenFingerprintDimLayer"`，
  `config_udfpsDimmingBrightnessAlphaArray` 24 对，`config_udfpsFrameworkDimming=false`，
  `config_udfpsMtkGhbmDimming=false`。

## 选定方案

最小改动：在 `gsi-adapt` 的 `display` overlay 中支持 float dimen 资源，并把 profile 的
`overlay/display.json` 增加：

- `dimens.config_screenBrightnessDozeFloat = 0.062992`（等效原厂整数 17）。

这样 `DisplayDeviceConfig.mDefaultDozeBrightness` 从 0.0 提升到约 0.062992，
`DozeScreenBrightness` 的默认 Doze 亮度随之提升；AOD/pulse 静默时仍由现有 Xposed
DozeFix 控制回到 `DOZE_AOD_PAUSED`/全黑，不新增 SystemUI overlay 或 Xposed 改动。
不修改 `config_screenBrightnessDoze` 整数，不修改 UDFPS HBM 资源，不动显示颜色模式、
相机属性和 restore 触发器。

## TODO

- [x] 定位熄屏指纹图标（AUTH_UI pulse）与 AOD 实际亮度链路及可调资源/接口。
- [x] 确定修复方案并评估对显示颜色/亮度模块的影响。
- [x] 验证 aapt2 float dimen 语法：`<dimen name="...">0.062992</dimen>` 可编译，
  `aapt2 dump resources` 输出 `0.062992`。
- [x] 扩展 `tools/gsi-adapt/gsi_adapt/display.py` 支持 `dimens`（float dimen）：
  read/diff/render/validate；更新 `cli.py`、`probe.py`。
- [x] 更新 `overlay/display.json` 增加 `config_screenBrightnessDozeFloat=0.062992`。
- [x] 补充单测与 README（`tools/gsi-adapt/README.md`；用户可见行为同步根 README
  如需）。
- [x] 离线验证：`python3 -m unittest discover -s tools/gsi-adapt/tests`（92 项通过），
  `gsi-adapt probe --json` 显示 `config_screenBrightnessDozeFloat: 0.000000e+00 -> 0.062992`
  且无 errors/warnings；`gsi-adapt build --domain display --dry-run` 计划 10 项变更；
  真实构建 display overlay 到临时目录，`aapt2 dump resources` 确认为
  `dimen/config_screenBrightnessDozeFloat () 0.062992`。
- [x] 实机验证：
  - runtime overlay 路线失败后改用新静态 overlay + 刷入新 GSI；
  - `dumpsys display` 的 `mDefaultDozeBrightness`/`mScreenBrightnessDozeConfig` 为
    `0.062992`，`DozeService` 亮度在 pulse 为 `0.062992`、AOD 路径为 `0.022992`；
  - AOD 关/开、运动/抬起短显、静默全黑、距离门控、双击亮屏、亮光可读性均实机确认正常。
- [x] 更新 README、提交、归档 `docs/notes/fod-brightness/notes.md` 并补
  `docs/notes/README.md` 索引，清理 `tmp/`。

## 离线实现与验证记录（2026-12-27）

- 修改文件：
  - `tools/gsi-adapt/gsi_adapt/display.py`：新增 `dimens` 参数，支持 float dimen 的
    读取、diff、渲染与校验；`config_screenBrightnessDozeFloat` 限定 0.0–1.0，
    dimen 必须为有限数字且不能与 values/arrays/fractions 重名；diff 对数值做等值比较，
    避免 `0.000000e+00` 与 `0.0` 之类的格式差异产生无意义变更。
  - `tools/gsi-adapt/gsi_adapt/cli.py`、`probe.py`：透传 `dimens`。
  - `tools/gsi-adapt/profiles/pd2172f-a16-crdroid/overlay/display.json`：
    `dimens.config_screenBrightnessDozeFloat = 0.062992`。
  - `tools/gsi-adapt/tests/test_gsi_adapt.py`：新增 dimen 渲染/非法值/diff/数值等值/
    校验/内置 profile/overlay plan/probe 断言。
  - `tools/gsi-adapt/README.md`：补充 `dimens` 字段、熄屏指纹/AOD 亮度取值依据和
    `dumpsys display` 检查项。
- 离线验证：
  - `python3 -m unittest discover -s tools/gsi-adapt/tests -v`：92 tests OK。
  - `./tools/gsi-adapt/gsi-adapt probe ... --json`：display changes 10 项，含
    `config_screenBrightnessDozeFloat` 由 `0.000000e+00` 变为 `0.062992`，无 error/warning。
  - `./tools/gsi-adapt/gsi-adapt build ... --domain display --dry-run`：正常输出计划。
  - `./tools/gsi-adapt/gsi-adapt build ... --domain display --verbose --output
    .agents/works/fod-brightness/tmp/gsi-adapt-display`：生成
    `io.github.bubbledroid.iqoo_vivo_fastboot.overlay.display.pd2172f.apk`（12634 bytes）；
    `aapt2 dump resources` 确认 `dimen/config_screenBrightnessDozeFloat () 0.062992`，
    其他 display 资源仍为预期值。
- 当前设备只读状态：
  - `/product/overlay` 静态 display/fod/power overlay 已启用（包名
    `io.github.bubbledroid.iqoo_vivo_fastboot.overlay.{display,fod,power}.pd2172f`）；
  - `dumpsys display` 当前仍为 `mDefaultDozeBrightness=0.0`、
    `mScreenBrightnessDozeConfig=0.0`，符合修改前基线。
- 设备端验证方案（待用户明确同意后执行）：
  - 在 `.agents/works/fod-brightness/tmp/` 复制 profile 并把 display 优先级临时提高到
    600，构建 `--runtime` APK（包名 `.runtime` 后缀，优先级高于现有静态 overlay）；
  - `adb install -r` 并 `cmd overlay enable --user 0` 该 runtime overlay；
  - 只读检查 `dumpsys display` 的 `mDefaultDozeBrightness`/`mScreenBrightnessDozeConfig`、
    `DozeScreenBrightness` 默认亮度与 sensor mapping，确认约为 0.062992/0.022992；
  - 实机观察 AOD 关/开、运动/抬起短显、静默全黑、亮处可读性、口袋/距离门控、
    双击亮屏；
  - 验证结束 `cmd overlay disable` + `adb uninstall` runtime overlay，恢复设备原状；
    每一步写入前再次确认。

## 设备端 runtime overlay 验证结果与原因（2026-12-27）

- 已按授权安装并启用临时 runtime overlay（包名
  `io.github.bubbledroid.iqoo_vivo_fastboot.overlay.display.pd2172f.runtime`，display
  优先级 600）；`cmd overlay list` 显示已启用，`cmd overlay lookup --verbose android
  android:dimen/config_screenBrightnessDozeFloat` 返回 `0.062992`，idmap 已建立。
- 经授权 soft-restart `system_server` 后，`system_server` 新 pid 正常启动，runtime
  overlay 仍为启用状态，但 `dumpsys display` 仍显示
  `mDefaultDozeBrightness=0.0`、`mScreenBrightnessDozeConfig=0.0`。
- 已从 GSI 反汇编确认原因，不是缓存或 system_server 重启顺序问题：
  - `AssetManager.createSystemAssetsInZygoteLocked` 在 zygote 启动时通过
    `OverlayConfig.getZygoteInstance().createImmutableFrameworkIdmapsInZygote()`
    只为 `mutable=false`（系统分区）且已启用的 `android` overlay 创建 idmap，
    并把 overlay APK 直接加载进 `AssetManager.sSystem`。
  - `Resources.getSystem()` / system_server 的系统 Context 使用这个 zygote
    预加载的 `AssetManager.sSystem`；runtime overlay（安装到 `/data/app`，
    `mutable=true`）不进入 immutable framework idmap，只通过 `LoadedApk` /
    `ApplicationInfo.overlayPaths` 作用于普通 app 进程。
  - `DisplayDeviceConfig.loadDozeBrightness` 在 `system_server` 内通过
    `mContext.getResources().getFloat(0x01050138)` 读取，因此 runtime overlay
    无法影响 `mDefaultDozeBrightness`，重启 zygote/整机也不会改变这一点。
  - 现有 `/system/product/overlay` 静态 overlay 属于 immutable 系统 overlay，
    会在 zygote 阶段加载，之前 `mBacklight`/`mNits` 等生效也来自该路径。
- 结论：runtime overlay 无法用于验证 `config_screenBrightnessDozeFloat`；需用
  临时静态 overlay（系统分区/镜像内）验证，或直接构建并刷入包含新静态 overlay 的
  GSI 镜像后验证。
- 设备当前临时 runtime overlay 已按授权禁用并卸载；`pm list packages` 不再包含
  `.runtime`，`cmd overlay lookup android android:dimen/config_screenBrightnessDozeFloat`
  回到 `0.0`，`dumpsys display` 回到基线 `mDefaultDozeBrightness=0.0`。

## 用户确认的验证路线（2026-12-27）

- 用户选择：构建并刷入包含新静态 overlay 的 GSI 镜像后验证；先卸载临时 runtime overlay
  （已完成）。
- 正在执行 `./dev/build-device.sh` 全量构建，输出到
  `build/out/fastboot/PD2172F_EX_A_15.3.19.0.W30.V000L1-crdroid-13.1-gsi-gapps-fastboot/`，
  构建日志写到 `.agents/works/fod-brightness/tmp/build/build.log`。
- 构建完成后由用户手动刷入新包；刷入后只读检查 `dumpsys display` 与
  `cmd overlay lookup` 确认静态 overlay 生效，再实测亮度、AOD/运动触发/静默全黑、
  距离门控、双击亮屏回归。

## 新 GSI 刷入后只读验证结果（2026-12-27）

- 用户已完整构建并刷入包含新静态 display overlay 的 GSI；工作区最新提交为
  `2979b52 refactor(modules): organize by device and feature`，本次修改仍为 6 个未提交文件。
- 静态 overlay 已生效：
  - `cmd overlay list` 显示 `overlay.display.pd2172f`、`overlay.fod.pd2172f`、
    `overlay.power.pd2172f` 均启用；无 `.runtime` 残留。
  - `cmd overlay lookup android android:dimen/config_screenBrightnessDozeFloat` 返回 `0.062992`。
  - `cmd overlay lookup android android:array/config_udfps_sensor_props` 返回 `720 2500 127 4`
    （fod overlay 未回归）。
  - `cmd overlay lookup android android:integer/config_screenBrightnessSettingMinimum` 返回 `720`
    对应 power/display 既有资源仍正常。
- `dumpsys display`：
  - `mDefaultDozeBrightness= 0.062992`
  - `mScreenBrightnessDozeConfig=0.062992`
  - `mBacklight=[0.011811024, 1.0]`、`mNits=[2.0, 800.0]`、`mActiveColorMode=0` 保持基线。
- `dumpsys activity service com.android.systemui/.doze.DozeService`：
  - `doze screen brightness: 0.062992`
  - `mDefaultDozeBrightness=0.062992`
  - `mScreenOffUdfpsEnabled=true`、`mUdfpsEnrolled=true`、`mOpticalUdfpsEnrolled=true`
  - `ProxSensor` 已配置 `PROX_1 Proximity Sensor Wakeup`（`mListeningProxSensors=true`）。
- 当前设置：`doze_always_on=0`、`doze_enabled=0`、`screen_off_udfps_enabled=null`、
  `double_tap_to_wake=1`。
- 实机日志（23:27–23:29，AOD 关、`alwaysOn=false`）：
  - 运动/抬起（`amd`、`vivomotion`、`raiseup`）触发
    `requestPulse(13, false, null)` → `DOZE_REQUEST_PULSE` → `DOZE_PULSING_AUTH_UI`，
    `UpdateDoze mDozeScreenState=2 mDozeScreenBrightness=0.062992`（亮屏显示指纹图标）。
  - 超时后 `DOZE_PULSE_DONE` → `DOZE`，
    `UpdateDoze mDozeScreenState=1 mDozeScreenBrightness=0.062992`（屏 OFF，静默全黑）。
  - `DozeScreenBrightness` 反汇编与日志确认：pulse 路径使用 `0.062992`；AOD 进入/
    `DOZE_AOD_PAUSED` 路径经 `clampToDimBrightnessForScreenOff` 减去 0.04，实际为
    `0.022992`（仍明显高于修复前的 0.0）。
- 相机属性 `vendor.camera.aux.packagelist=org.codeaurora.snapcam,...` 保持基线；
  `me.phh.treble.overlay.misc.aod_systemui` 仍未启用。
- 实机确认（用户配合，2026-12-27）：
  - 亮光下熄屏指纹图标/AOD 清晰可读；
  - 手掌遮挡顶部传感器可阻止触发；
  - 双击亮屏正常。
- AOD 开验证（经授权临时设置 `doze_always_on=1`，验证后已恢复为 `0`）：
  - 静默进入 `DOZE_AOD_PAUSED`，`UpdateDoze mDozeScreenState=1`（OFF，全黑），
    `mDozeScreenBrightness=0.022992`，`mDefaultDozeBrightness=0.062992`。
  - 用户拿起/晃动手机：`motion(amd) in DOZE_AOD_PAUSED -> proximity check before AOD`
    → `prox clear; request DOZE_AOD` → `AOD shown by motion; timeout=8000ms` →
    `UpdateDoze mDozeScreenState=2 mDozeScreenBrightness=0.022992`；8 秒后
    `AOD timeout -> DOZE_AOD_PAUSED`，`UpdateDoze mDozeScreenState=1` 回到全黑。
  - 用户确认“短暂显示后全黑”。
- 设备最终设置已恢复：`doze_always_on=0`、`double_tap_to_wake=1`。
