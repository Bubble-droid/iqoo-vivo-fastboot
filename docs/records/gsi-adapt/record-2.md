# tools/gsi-adapt 机型适配层续篇：AOD 开关与补充原厂 overlay

日期：2026-12-30 ~ 2026-12-31
状态：AOD 开关、framework / wifi overlay 与补充资源均已实现、离线验证并刷入实机验证；「自然熄屏后立即晃动时 AOD 时钟与指纹图标同时出现」按用户要求暂不处理，另在 `.agents/works/aod-clock-fingerprint/worklog.md` 留档跟踪。

本文为 `record.md` 的同任务线续篇，完整保留 `aod-settings` 任务工作记录，按原始时间线排列；正文保留原文，仅统一标题层级与更新任务状态。

---

## 1. 目标

排查系统设置中 AOD 开关消失的原因，检查从首次 AOD 修复提交到当前 HEAD
的全部提交，推断可能引入该问题的提交，并与连接设备的真实环境交叉验证。

## 2. 范围与约束

- 只读排查，不改设备、不切提交、不改工作区现有代码。
- 设备当前为 crDroid GSI Android 17 (SDK 37) + 原厂 Android 12 vendor。
- 首次 AOD 修复提交：`bfcacf6`（2026-12-27
  `feat(modules): add screen-off UDFPS/AOD DozeFix and double-tap gesture mode`）。
- 该提交至今共 38 个提交，完整时间线已保存到 `tmp/commits-since-aod.txt`。

## 3. 已查明事实

### 3.1 设备侧状态

- `settings get secure doze_always_on` = `0`
- `settings get secure doze_enabled` = `0`
- `settings get secure ambient_pulse_enabled` = `1`
- `settings get global ambient_enabled` = `1`
- `settings get global ambient_tilt_to_wake` = `1`
- `settings get global ambient_touch_to_wake` = `1`
- `settings get secure doze_always_on_auto_mode` = `0`
- `settings get secure doze_always_on_wallpaper_enabled` = `0`
- `settings get secure lock_screen_custom_clock_aod_anim` = `1`
- `cmd overlay list` 中与 AOD 相关的 overlay 仅见：
  `[ ] me.phh.treble.overlay.misc.aod_systemui`（禁用）。
- 已启用的本仓库 overlay：
  `io.github.bubbledroid.iqoo_vivo_fastboot.overlay.display.pd2172f`、
  `.overlay.fod.pd2172f`、`.overlay.power.pd2172f`。

### 3.2 框架资源与 APK 状态

- 从设备拉取 `/system/framework/framework-res.apk` 到 `tmp/framework-res.apk`，
  `aapt2 dump resources` 结果：
  - `bool/config_dozeAlwaysOnDisplayAvailable = false`
  - `bool/config_dozeAlwaysOnEnabled = true`
  - `bool/config_dozeEnabled = true`
  - `bool/config_dozeSupportsAodInactivityDetection = false`
  - `bool/config_dozeSupportsAodWallpaper = false`
- 从设备拉取 `/system/product/overlay/treble-overlay-misc-aod.apk` 到
  `tmp/treble-overlay-misc-aod.apk`，内容：
  - `bool/config_dozeAlwaysOnDisplayAvailable = true`
  - `bool/config_dozeSupportsAodWallpaper = false`
  - `bool/config_displayBlanksAfterDoze = false`
  - `bool/config_displayBrightnessBucketsInDoze = false`
  - `integer/config_screenBrightnessDoze`
  - 说明该 PHH Treble overlay 是让 AOD 可用（`config_dozeAlwaysOnDisplayAvailable=true`）的关键；
    当前需要确认它为何未生效/未启用（`cmd overlay list` 的过滤结果中
    未出现 `me.phh.treble.overlay.misc.aod`，只出现其 `_systemui` 变体且为禁用）。
- 设备 Settings 为 crDroid GSI Android 17：
  `/system/system_ext/priv-app/Settings/Settings.apk`。
  - 该 APK 内仍有 `doze_always_on`、`ambient_display_always_on`、
    `always_on_display_schedule`、`doze_always_on_inactivity_detection`、
    `ambient_display_always_on_screen` 等字符串，分布在 `classes2.dex`、`classes3.dex`。
  - manifest 中存在 `com.crdroid.settings.fragments.ui.doze.DozeReceiver`
    （ BOOT_COMPLETED receiver）。
  - 尚未定位具体控制该开关显示的 PreferenceController / 判断条件
    （推测依赖 `AmbientDisplayConfiguration.alwaysOnDisplayAvailable` 即
    `config_dozeAlwaysOnDisplayAvailable`，需确认）。

### 3.3 提交时间线初筛（bfcacf6 至今 38 个提交）

值得重点核查的提交：

- `bfcacf6` (2026-12-27)：首次 AOD 修复，新增 `pd2172f-doze` Xposed 模块，
  gsi-adapt 支持 fod values；涉及 `tools/gsi-adapt/gsi_adapt/cli.py` 等。
- `813964e` (2026-12-27)：`feat(gsi-adapt): support float dimen and raise doze brightness`
  修改 `tools/gsi-adapt/gsi_adapt/display.py` 与
  `profiles/pd2172f-a16-crdroid/overlay/display.json`
  （新增 `config_screenBrightnessDozeFloat: 0.062992`）。
- `8e07e1c` (2026-12-28)：`feat(doze): add fixed SystemUI doze brightness hook`。
- `131dc1e` (2026-12-28)：亮度会话边界修正，涉及 ambient（需细查）。
- `973a319` (2026-12-28)：`feat(gsi-adapt): disable global blur in pd2172f profile`。
- `1f6d2ea` (2026-12-29)：`feat(gsi-adapt): rerun blur handler and preset multi-camera pref at boot`。
- `d0226e2` (2026-12-29)：`feat(gsi-adapt): sync TrebleApp prefs with profile properties`
  会生成 `treble-pref.sh` 改写
  `/data/data/me.phh.treble.app/shared_prefs/me.phh.treble.app_preferences.xml`，
  有可能影响 PHH Treble overlay/设置项开关，需核查是否触及 AOD 相关系统属性/偏好。
- `2a1d7d2` (2026-12-29)：`feat(gsi): clean invalid stock files and shrink partitions`
  新增 `stock_cleanup.py`，可能删除 vendor 文件。
- `43ddc1f` (2026-12-29)：`feat(gsi): remove stock overlays and helper-only apps`
  修改 `stock_cleanup.py` 移除 stock overlay 与 helper-only 应用；需核查是否误删
  与 AOD/显示/设置相关的原厂 overlay 或 APK（如 `FrameworksResTarget_Vendor`、
  `Vivo*Overlay` 等），特别是框架资源 overlay。
- 其余 38 个提交已记录在 `tmp/commits-since-aod.txt`，后续按文件路径过滤
  （`tools/gsi-adapt/profiles/pd2172f-a16-crdroid/**`、`modules/**`、
  `ota2fastboot/stock_cleanup.py`、overrides 等）逐一确认。

### 3.4 已收集的中间产物

- `tmp/commits-since-aod.txt`：`bfcacf6~1..HEAD` 全部提交（38 个）。
- `tmp/framework-res.apk`：设备 framework-res 副本。
- `tmp/treble-overlay-misc-aod.apk`：设备 PHH AOD overlay 副本。

## 4. 当前推断（待验证，非最终结论）

- 最可能的方向：AOD 开关可见性由 `config_dozeAlwaysOnDisplayAvailable`
  控制；GSI 框架默认为 `false`，依赖 PHH overlay
  `me.phh.treble.overlay.misc.aod` 启用后变为 `true`。当前该 overlay 疑似未启用，
  可能因某次提交（尤其 `d0226e2` 的 TrebleApp prefs 同步、或
  `43ddc1f`/`2a1d7d2` 的 stock_cleanup、或旧版 `bfcacf6` 中 gsi-adapt
  对 display/fod overlay 的处理）改变/覆盖了 overlay 或 Treble 偏好。
- 尚未确认 Settings 中具体是谁控制该开关条目隐藏（`AmbientDisplaySettings`
  或 crDroid Doze 设置页面），也未确认首次失效的提交边界。

## 6. 下一步恢复点（2026-12-30 记录，后续以 TODO 为准）

1. 检查 `git show d0226e2` 的 `treble-pref.sh` 与 profile 中所有
   `treble-pref`/`property` 项，确认是否禁用或覆盖 AOD overlay 偏好。
2. 检查 `git show 43ddc1f`、`git show 2a1d7d2` 中 `stock_cleanup.py` 的删除列表
   是否包含 AOD/overlay/设置相关文件。
3. 在设备上 `cmd overlay list` 全量查找 `me.phh.treble.overlay.misc.aod`
   并检查其启用状态及 `cmd overlay dump`。
4. 检查 `tools/gsi-adapt/profiles/pd2172f-a16-crdroid/overlay/*.json`
   是否覆盖或改变了相关 bool。

## 7. 2026-12-31 续查：AOD 开关来源确认 + 新现象（AOD 时钟与指纹图标同时出现）

状态：进行中

### 7.1 用户新增现象

自然熄屏后立即晃动手机，有概率同时显示 AOD 时钟和指纹图标；
静默熄灭后再触发移动则正常只显示指纹图标。

### 7.2 已确认事实

- TrebleApp 源码（`.agents/references/treble_app/app/src/main/java/me/phh/treble/app/Misc.kt`
  第 243-247 行）中 `key_misc_aod` 改变时：
  - 写系统属性 `persist.sys.overlay.aod` 为 `true`/`false`；
  - 调用 `OverlayPicker.setOverlayEnabled("me.phh.treble.overlay.misc.aod_systemui", value)`。
  - `Misc.kt` 的 `startup()` 刷新列表不包含 `MiscSettings.aod`，即开机不会主动同步该项；
    因此设备现有 `key_misc_aod=false` 与 `persist.sys.overlay.aod=false` 是此前用户在
    TrebleApp 中关闭（或首次初始化前默认值）后留下的持久状态。
- 设备当前 `persist.sys.overlay.aod=false`；静态 overlay
  `me.phh.treble.overlay.misc.aod` 要求该属性为 `true` 才会被包管理器扫描注册，
  所以该 overlay 不在已安装包列表，`config_dozeAlwaysOnDisplayAvailable` 保持
  framework-res 默认的 `false`，导致设置中 AOD 开关消失。`aod_systemui` 非静态 overlay
  已安装但被禁用。
- 另一份参考源码 `.agents/references/treble_app_own/.../Display.kt` 第 92-95 行逻辑类似，
  但启用 `aod_systemui` 时参数固定为 `true`（旧版本行为）。
- `treble-pref.sh` 只同步 `key_ims_force_enable_setting`、`key_misc_multi_camera`、
  `key_display_sf_blur_algorithm`，未写入 `key_misc_aod`；所以不是该脚本直接关闭的。
- 设备当前 `config_dozeAlwaysOnDisplayAvailable=false` 与设置项 `doze_always_on=0`；
  DozeFix 日志中 `alwaysOn=false`，运动触发走 `requestPulse(13)` →
  `DOZE_PULSING_AUTH_UI`。自然熄屏后 DozeFix 进入 `DOZE`。
- 2026-12-31 19:44-19:45 设备日志显示若干次运动触发 pulse 后，
  DozeMachine 在 1-2.6 秒内记录 `Pulse ended by biometric wake and unlock, finishing doze`
  并进入 FINISH（疑似用户指纹解锁），没有 AOD 状态记录。

### 7.3 待查

- `DOZE_PULSING_AUTH_UI` 在 SystemUI 中显示的 UI 组成（是否包含时钟/AOD 界面），
  以及自然熄屏瞬间的运动触发是否存在与 doze/pulse UI 过渡的竞争；
- `config_dozeAlwaysOnDisplayAvailable=false` 但 `config_dozeAlwaysOnEnabled=true`
  对自然熄屏过渡的影响（是否为锁屏/AOD 时钟闪现来源）。

### 7.4 2026-12-31 续查：SystemUI 状态机源码对照

- 设备按日志明确走 legacy 状态机（无 SceneContainer）：
  `FromGoneTransitionInteractor.start()` 仅在 `SceneContainerFlag.isEnabled == false` 时
  注册 `listenForGoneToAodOrDozing()`；设备日志出现 `GONE -> DOZING` 以及在
  `GONE -> LOCKSCREEN` 被拒绝，说明 SceneContainer 未启用。
- `DozingTransitionFlows.kt` 的映射：
  - `DOZE_PULSING_AUTH_UI`：`lockscreenAlpha = 1f`，`nonAuthUIAlpha = 0f`；
  - `DOZE`、`DOZE_SUSPEND_TRIGGERS`、`DOZE_PULSING_WITHOUT_UI`：`lockscreenAlpha = 0f`，
    `nonAuthUIAlpha = 1f`；
  - `DOZE_PULSING`、`DOZE_PULSING_BRIGHT`：两者均为 `1f`。
- `KeyguardRootViewBinder.kt` 将 `nonAuthUIAlpha` 应用到 `KeyguardRootView` 的全部子视图，
  仅 `authUiIds = {device_entry_icon_view, keyguard_indication_area}` 例外；
  大/小时钟、burn_in_layer、AOD 通知容器等均属于非认证 UI，理论上在
  `DOZE_PULSING_AUTH_UI` 时应被置 alpha=0。
- `KeyguardTransitionInteractor.startedKeyguardTransitionStep` 是“最近一次 STARTED 步骤”的
  StateFlow，进入 FINISHED 后不会清空；`DozingTransitionFlows.nonAuthUIAlpha(from=null)` 在
  最近 STARTED 的目标为 DOZING 时会持续 flatMapLatest 跟随 `dozeTransitionModel`。
  因此按该源码路径，`DOZE -> DOZE_PULSING_AUTH_UI` 后时钟 alpha 应变为 0。
- 对照日志（`logcat-all.txt`）：
  - 19:45:51 电源键熄屏：`LOCKSCREEN -> DOZING` STARTED/FINISHED，未出现
    `GONE -> LOCKSCREEN` 拒绝；
  - 19:45:58 自然熄屏（PowerManager `Going to sleep due to application` 超时路径）：
    19:45:58.571 `NOTIFY_STARTED_GOING_TO_SLEEP`，19:45:58.575 `GONE -> DOZING` STARTED；
    19:45:59.087 `setDozing` 触发 `updateActivityLockScreenState(false, true)`；
    19:45:59.292 `NOTIFY_FINISHED_GOING_TO_SLEEP` 后 19:45:59.293
    `updateActivityLockScreenState(true, true, handleShowInner)`，19:45:59.294
    `FromGoneTransitionInteractor` 拒绝 `GONE -> LOCKSCREEN`（上一次已转 DOZING）；
    19:45:59.542 `GONE -> DOZING` FINISHED。
- 当前疑点（待验证）：既然 `DOZE_PULSING_AUTH_UI` 下 KeyguardRoot 非认证子视图（含时钟）
  理论上 alpha=0，用户看到的“AOD 时钟”可能来自：
  1. `GONE -> DOZING` 期间 `handleShowInner` 使 Keyguard 处于显示请求状态，与 DOZING
     状态机竞争，时钟 path 未走上述 alpha（例如独立 AOD/自定义时钟视图或另一窗口）；
  2. 或 pulse 期间状态/flow 未按预期更新，时钟保持可见；
  3. 或只是熄屏过渡动画的瞬态残影（需确认是否存在整个 pulse 期间常驻）。
  需要设备侧只读验证（dumpsys/源码定位自定义时钟控件）及用户配合复现时抓日志。

## 8. 2026-12-31 修复阶段：先解决 Settings AOD 开关消失

状态：进行中

### 8.1 目标与边界

- 先修复系统设置中 AOD 开关消失的问题；用户明确要求 AOD 时钟异常显示留后。
- 修复优先级按仓库约定：优先 `tools/gsi-adapt` overlay / 静态属性。
- 只改仓库与离线验证；任何设备持久化修改（安装/启用 overlay、写属性、重启验证）
  前须取得用户明确同意。

### 8.2 根因确认（已交叉核对提交）

- 历史设备资源（`docs/records/udfps-aod/record.md` 第 441/443 行）显示
  `config_dozeAlwaysOnDisplayAvailable=true` 来自原厂 `vendor` overlay
  `FrameworksResTarget_Vendor.apk`。
- 提交 `43ddc1f feat(gsi): remove stock overlays and helper-only apps` 删除全部原厂
  overlay（`ota2fastboot/stock_cleanup.py` 明确删除全部 overlay），该资源回落到 GSI
  `framework-res` 默认值 `false`，Settings 据此隐藏 AOD 开关。
- 设备上另一个可能来源 `me.phh.treble.overlay.misc.aod`：
  - ADB `aapt2 dump xmltree` 确认其 manifest 含
    `requiredSystemPropertyName=persist.sys.overlay.aod`、
    `requiredSystemPropertyValue=true`；
  - 当前设备该属性为 `false`，故该静态 overlay 未注册（`cmd overlay list` 中缺失），
    无法把 `config_dozeAlwaysOnDisplayAvailable` 置为 true；
  - 其伴生非静态 overlay `me.phh.treble.overlay.misc.aod_systemui` 当前为
    `STATE_DISABLED`（只改 SystemUI 的 doze display state 等 4 个 bool）。
- 因此首个引入提交确定为 `43ddc1f`：它移除了提供该资源值的原厂 overlay，而 profile
  没有补齐 `config_dozeAlwaysOnDisplayAvailable=true`。

### 8.3 选定修复方案

- 在 `tools/gsi-adapt/profiles/pd2172f-a16-crdroid/overlay/display.json` 的 `values`
  中增加 `"config_dozeAlwaysOnDisplayAvailable": true`。
- 理由：该 overlay 已随 profile 启用并覆盖 framework-res；直接恢复原厂 vendor
  overlay 的关键 bool，不依赖 TrebleApp 偏好、`persist.sys.overlay.aod` 属性或 PHH
  静态/非静态 overlay，改动面最小（KISS）。
- 不改 `config_dozeAlwaysOnEnabled`（GSI 默认 true，非开关可见性条件），不改
  TrebleApp `key_misc_aod` 偏好与 `aod_systemui` overlay。
- 待办：修改 profile JSON、补充单测断言、更新 `tools/gsi-adapt/README.md` 的
  display/AOD 说明；离线运行单测与 `build --domain display`，用 `aapt2 dump resources`
  确认产物包含目标 bool；设备侧验证待用户授权。

### 8.4 原 TODO 状态补充

- “交叉核对历史构建产物确定首次出现提交”已由上述 `43ddc1f` 证据完成。
- AOD 时钟异常显示分析后置，不在本轮修复范围内。

### 8.5 直接控制器确认（只读）

- 拉取设备 Settings APK 的 dex 字符串，并用 crDroid Settings `17.0` 源码核对：
  - `AmbientDisplayAlwaysOnPreferenceScreen.kt` 的 `isAvailable()` 调用
    `AmbientDisplayConfiguration(context).alwaysOnAvailableForUser(UserHandle.myUserId())`；
  - 同文件 `isAvailable()` 另受 `AmbientDisplaySettingsController.isExternallyManaged(context)`
    与 `PROP_AWARE_AVAILABLE` 影响；前者查 `org.lineageos.settings.device.DOZE_SETTINGS`
    Activity，后者是 `prop.aware.available` 系统属性，均非当前隐藏原因。
  - framework `AmbientDisplayConfiguration.alwaysOnAvailableForUser()` →
    `alwaysOnAvailable()` → `(alwaysOnDisplayDebuggingEnabled() ||
    alwaysOnDisplayAvailable()) && ambientDisplayAvailable()`；
    `alwaysOnDisplayAvailable()` 读 `R.bool.config_dozeAlwaysOnDisplayAvailable`，
    `ambientDisplayAvailable()` 检查 `config_dozeComponent` 非空（GSI 为
    `com.android.systemui/com.android.systemui.doze.DozeService`）。
- 结论：Settings 中 AOD 开关可见性的直接判断最终落在
  `config_dozeAlwaysOnDisplayAvailable`；补该 bool 为 true 即可恢复。

### 8.6 已实施改动与离线验证

- 已修改：
  - `tools/gsi-adapt/profiles/pd2172f-a16-crdroid/overlay/display.json`：
    `values` 增加 `"config_dozeAlwaysOnDisplayAvailable": true`。
  - `tools/gsi-adapt/tests/test_gsi_adapt.py`：断言 profile `values`、生成的
    `values.xml` 与 CLI JSON 变更均包含该 bool。
  - `tools/gsi-adapt/README.md`：同步 display 组件说明与资源表（AOD 开关可用性）。
- 已运行 `python3 -m unittest discover -s tools/gsi-adapt/tests -v`：98 项全部通过
  （日志 `tmp/verify/unittest.log`）。
- 已运行 `gsi-adapt build --domain display --dry-run`：报告
  `config_dozeAlwaysOnDisplayAvailable: false -> true`，共 11 项变更
  （日志 `tmp/verify/build-dryrun.log`）。
- 已运行实际构建（非 runtime）：生成
  `tmp/verify/out/product/overlay/io.github.bubbledroid.iqoo_vivo_fastboot.overlay.display.pd2172f.apk`；
  `aapt2 dump resources` 确认 `bool/config_dozeAlwaysOnDisplayAvailable = ( ) true`
  （`tmp/verify/overlay-resources.txt`）。
- 已构建 runtime 测试包到
  `tmp/verify/runtime/io.github.bubbledroid.iqoo_vivo_fastboot.overlay.display.pd2172f.runtime.apk`
  （未安装到设备；需授权）。

### 8.7 实机验证授权

- 用户已明确授权：安装并启用 runtime display overlay 做设备侧验证，验证后执行
  停用并卸载清理，恢复设备原状态。

### 8.8 实机验证结果与清理

- 基线：`cmd overlay lookup android android:bool/config_dozeAlwaysOnDisplayAvailable`
  = `false`。
- 安装 runtime APK 成功（`adb install -r`）；普通 shell `cmd overlay enable` 报
  `SecurityException: commit failed`，改用 `su -c` 启用成功。
- 启用后：`cmd overlay list` 中 runtime overlay 为 `[x]`；
  `cmd overlay lookup --verbose` 显示最终来源为 runtime overlay，值为 `true`。
- 强制停止并重新打开 Settings Display 页面，`uiautomator dump` 中出现
  `text="屏幕常亮"`（`doze_always_on_title2`，对应
  `AmbientDisplayAlwaysOnPreferenceScreenController` 的开关项，bounds 可见）。
- 清理：`su -c cmd overlay disable --user 0 ...runtime` 成功；`adb uninstall` 成功；
  确认 `pm path` 无输出、`dumpsys overlay` 中无 runtime 包、`cmd overlay list` 仅剩
  原静态 display overlay；lookup 恢复 `false`；重启 Settings 后 UI dump 中
  `屏幕常亮` 消失。
- 结论：AOD 开关消失根因与修复已验证；设备已恢复验证前状态。

## 9. 2026-12-31 补充被丢失的其他原厂 overlay/属性

状态：进行中

### 9.1 目标与边界

- 用户要求：继续完成上述修复，同时补充其他同样因删除原厂 overlay 而丢失、但对
  GSI 和设备有实际作用且有益的 overlay 或属性。
- 范围：先盘点原厂 4 个已生效 overlay（`FrameworksResTarget_Vendor.apk`、
  `VivoFrameworksResRRO.apk`、`WifiResTarget.apk`、`WifiResTarget_spf.apk`）的
  全部映射资源，与当前设备/GSI/PHH overlay 实际值对比；只移植有实际收益、无
  冲突/无明显风险的项目，按 gsi-adapt 现有组件模型实现并补单测/README。
- 设备侧验证仍需另行取得用户明确授权（安装/启用 runtime overlay 属于持久化修改）。

### 9.2 初始计划

1. 从原厂 OTA `vendor.new.dat*` 还原 vendor 镜像，提取 4 个原厂 overlay APK，
   `aapt2 dump resources` 获取完整资源名与精确值（不凭记录摘要猜测）。
2. 只读查询设备当前资源值与 PHH overlay（如 `me.phh.treble.overlay.wifi`）覆盖，
   逐项分类：已等价 / 已丢失且有益 / 有冲突或风险 / 不可移植（如引用不存在的原厂
   组件）。
3. 在 `tools/gsi-adapt` profile 中补充对应组件（可能扩展 RRO 构建支持目标包
   `com.android.wifi.resources` 的 Wi-Fi overlay，以及 framework-res 其他资源），
   同步 README 与单测。
4. 离线验证：单测、dry-run、实际构建、`aapt2 dump resources` 检查产物。
5. 如需实机验证，先向用户说明并取得授权；验证后按授权方式清理/保留。
6. 用户确认完工后再归档/提交。

### 9.3 资源选型结论（2026-12-31）

已逐项核对原厂 4 个 overlay 资源与当前设备/GSI/PHH 覆盖，决定如下：

- 移植到新的 `framework` overlay（target `android`）：
  - `config_showNavigationBar=true`：本机无实体导航键，GSI 默认 false；恢复原厂值。
  - `config_telephony5gStandalone=true`、`config_telephony5gNonStandalone=true`：恢复 5G 能力标志。
  - `config_bluetooth_idle_cur_ma=6`、`operating_voltage_mv=3700`、`rx_cur_ma=28`、
    `tx_cur_ma=36`：恢复原厂蓝牙功耗模型参数（GSI 当前全 0）。
  - `config_defaultPinnerServiceFiles`：原厂 8 项中仅保留 GSI/设备实际存在的 6 项
    （`boot-framework.oat`、`updatable-media.jar`、`libllvm-qgl.so`、`libllvm-glnext.so`、
    `libhwui.so`、`NotoSansCJK-Regular.ttc`）；`boot-QPerformance.oat` 与
    `boot-UxPerformance.oat` 在 GSI 上不存在，剔除。
  - 圆角：`rounded_corner_radius` / `rounded_corner_radius_top` /
    `rounded_corner_radius_bottom` 均为 `81px`（原厂 Vivo overlay 优先级 1000 的生效值；
    `adjustment` 与 `content_padding` 当前已为 0，不覆盖）。
  - 状态栏/挖孔：`status_bar_height`、`status_bar_height_default`、
    `status_bar_height_landscape`、`status_bar_height_portrait` 为 `32dp`；
    `config_mainBuiltInDisplayCutout` 为原厂 `M -40,0 L -40,116 L 40,116 L 40,0 Z`
    （AOSP 解析器默认按屏幕水平居中平移，见 `CutoutSpecification.Parser.translateMatrix()`）；
    `config_mainBuiltInDisplayCutoutRectApproximation` 保持原厂引用
    `@string/config_mainBuiltInDisplayCutout`。
- 移植到新的 `wifi` overlay（target `com.android.wifi.resources`，
  targetName `WifiCustomization`，priority 500）：
  - 原厂 `WifiResTarget_spf` 中 Android 17 仍存在的 10 个 bool：
    `config_wifi5ghzSupport`、`config_wifi6ghzSupport`、`config_wifiEnablePartialInitialScan`、
    `config_wifiSaeH2eSupported`、`config_wifiSoftap6ghzSupported`、
    `config_wifiSoftapHeSuBeamformeeSupported`、`config_wifiSoftapHeSuBeamformerSupported`、
    `config_wifiSoftapIeee80211axSupported`、`config_wifi_background_scan_support`、
    `config_wifi_softap_acs_supported`，以及 `config_wifi_tcp_buffers` 原厂值
    `524288,1048576,2097152,524288,1048576,4194304`。
  - 排除 Android 17 缺失的 5 个资源：`config_vendor_softap_beacon_protection_supported`、
    `config_vendor_softap_ocv_supported`、`config_wifiConnectedFrequencyEnhancementEnabled`、
    `config_wifi_framework_enable_quick_connect`、
    `integer/config_wifi_partial_scan_results_fetching_period_ms`。
  - `WifiResTarget.apk` 的 4 个 bool 原厂与当前均为 false，无实际变化，排除。
  - 现有 PHH `me.phh.treble.overlay.wifi`（priority 105）只覆盖
    `config_wifi5ghzSupport` 与 `config_wifiAllowInsecureEnterpriseConfigurationsForSettingsAndSUW`；
    新 overlay priority 500，5GHz 值相同，其余资源不冲突。
- 明确排除的 framework 资源：
  - `config_dozeAlwaysOnEnabled=false`：保留 GSI 默认 true，避免影响 AOD 行为。
  - `config_useDevInputEventForAudioJack=true`：本机无 3.5mm 耳机孔，无收益。
  - `config_biometric_sensors=["0:2:15"]`：设备 `dumpsys biometric` 已报告指纹
    ID(0)/modality 2/strength 15 与人脸 ID(1008)/modality 8/strength 255，且已装
    `co.aospa.sense`；不重复覆盖，避免冲突。
  - `config_supportsCamToggle`/`config_supportsMicToggle=false`：GSI 当前 true 是隐私
    开关功能，保留。
  - 主题颜色、`config_dialogCornerRadius=8dp`：GSI/crDroid 主题值，非设备硬件配置，不覆盖。
  - `config_fillMainBuiltInDisplayCutout`、`config_useRoundIcon`、`config_icon_mask`、
    `config_secondaryHomePackage`、圆角 adjustment/content_padding：当前设备有效值已与
    原厂一致，不重复覆盖。
  - `config_secondaryHomeComponent`：Android 17 已无该资源，不可移植。
  - `xml/power_profile`：已由现有 `power` overlay 覆盖。
- 实现方式：新增通用 `resources` overlay 格式（支持 `values` bool/int、`strings`、
  `dimens` 带单位字符串、`arrays`），在 profile 的 overlay 组件上支持可选
  `target_package` / `target_name`；扩展 `rro.py` manifest 与 `cli.py` 构建参数。
  `framework` 与 `wifi` 作为独立 overlay 组件，便于单独启停。

### 9.4 实现与离线验证（2026-12-31）

- 新增 `tools/gsi-adapt/gsi_adapt/overlay_resources.py`：通用 `resources` overlay
  格式，支持 `values`（bool/int）、`strings`、`dimens`（带单位）、`arrays`，
  提供读取当前值、diff、校验与 `values.xml` 渲染；字符串按 XML 转义，字符串数组
  支持原厂 pinner 路径，dimen 比较忽略数值格式差异（如 `81.000000px` 与 `81px`）。
- `profile.py` 支持 overlay 组件可选 `target_package` / `target_name`；
  `rro.py` manifest 使用可配置目标包，并在显式 `target_name` 时对静态与 runtime
  都保留该值（未显式指定时 runtime 仍沿用 `public`）。
- `cli.py` / `probe.py` 接入 `resources` 格式与目标包字段；构建时把目标包/名称传给
  `build_rro`。
- 新增 profile 数据文件：
  - `overlay/framework.json`：7 个 values、2 个 strings、7 个 dimens、1 个 6 项
    string array。
  - `overlay/wifi.json`：10 个 bool values、1 个 string。
- 新增单测 `tools/gsi-adapt/tests/test_overlay_resources.py`（12 项），并更新
  `test_gsi_adapt.py` 中已有 profile/CLI/probe mock 与组件期望。
- 文档同步 `tools/gsi-adapt/README.md`：overlay 列表、输出树、profile 示例与资源
  格式、`framework`/`wifi` 取值依据、验证命令与 runtime targetName 说明。

离线验证结果：

- `python3 -m unittest discover -s tools/gsi-adapt/tests -v`：110 项全部通过
  （日志 `tmp/verify/unittest-new.log`）。
- `build --dry-run`：framework 16 项变更、wifi 11 项变更，与选型一致
  （日志 `tmp/verify/dryrun-supplement.log`）。
- 实际构建（非 runtime）：
  - `io.github.bubbledroid.iqoo_vivo_fastboot.overlay.framework.pd2172f.apk`
    （12634 bytes），`aapt2 dump resources` 确认 7 values / 2 strings / 7 dimens /
    1 array 与 6 项 pinner 路径；manifest target `android`、priority 500、static。
  - `io.github.bubbledroid.iqoo_vivo_fastboot.overlay.wifi.pd2172f.apk`
    （8538 bytes），`aapt2 dump resources` 确认 10 bool + 1 string；manifest target
    `com.android.wifi.resources`、targetName `WifiCustomization`、priority 500、
    static。
  - 日志与 dump：`tmp/verify/build-framework.log`、`tmp/verify/build-wifi.log`、
    `tmp/verify/supplement-apk-dump.txt`。
- 实际构建 runtime 产物：framework runtime manifest targetName `public`；wifi
  runtime manifest 保留 targetName `WifiCustomization`（日志
  `tmp/verify/build-framework-runtime.log`、`tmp/verify/build-wifi-runtime.log`）。
- `python3 -m compileall -q tools/gsi-adapt/gsi_adapt common ota2fastboot` 与
  `git diff --check` 通过。
- 未做设备侧验证：新增 overlay 尚未安装/启用，需用户明确授权后执行。

### 9.5 实机验证（2026-12-31）

用户执行 `dev/build-device.sh` 构建并刷入后，仅做只读设备查询（未写入、未安装
runtime overlay、未重启）：

- `cmd overlay list`：`overlay.framework.pd2172f`、`overlay.wifi.pd2172f` 与
  `overlay.display.pd2172f` 均为 `[x]`；`dumpsys overlay` 显示 framework overlay
  target `android`、wifi overlay target `com.android.wifi.resources` /
  `WifiCustomization`，均 `STATE_ENABLED`，idmap 映射完整（framework 17 条、
  wifi 11 条）。
- `cmd overlay lookup --verbose` 逐项确认当前生效值：
  - framework：`config_showNavigationBar=true`、`config_telephony5gStandalone=true`、
    `config_telephony5gNonStandalone=true`、蓝牙 4 项整数为 `6/3700/28/36`；
    `config_mainBuiltInDisplayCutout=M -40,0 L -40,116 L 40,116 L 40,0 Z`，
    `RectApproximation` 解析到同一字符串；圆角 3 项 `81px`；状态栏 4 项
    `32dp`；`config_defaultPinnerServiceFiles` 6 项完整；`config_dozeAlwaysOnDisplayAvailable=true`
    来自 display overlay。
  - wifi：10 个 bool 全部 `true`，`config_wifi_tcp_buffers` 为原厂值
    `524288,1048576,2097152,524288,1048576,4194304`。
  - 以上所有资源最终来源均为对应 `io.github.bubbledroid.iqoo_vivo_fastboot.overlay.*.pd2172f.apk`。
- 运行态证据：
  - `dumpsys pinner` 的 `Group:system` 已固定 6 个目标文件
    （`boot-framework.oat`、`updatable-media.jar`、`libllvm-qgl.so`、
    `libllvm-glnext.so`、`libhwui.so`、`NotoSansCJK-Regular.ttc`）。
  - `dumpsys window displays` 显示 cutoutSpec 为原厂值、状态栏高度 88px
    （32dp × density 2.75）、圆角半径 61px（81px × 0.75）、navigationBars
    insets 存在。
  - `cmd wifi status` 显示 Wi-Fi 已连接 5GHz（5240MHz）网络。
- 日志目录：`tmp/verify-device/`（`overlay-list.log`、`overlay-dumpsys.log`、
  `lookup-all.log`、`pinner.log`、`window-displays.log`、`wifi-status.log`）。
- 结论：新增 framework/wifi overlay 已随静态系统镜像启用并生效，无需 runtime
  安装或清理；AOD 开关恢复已由用户实机确认。

## 5. TODO 清单

- [x] 确定首次 AOD 修复提交（bfcacf6）与提交范围（38 个）。
- [x] 采集设备当前 AOD 相关设置项、overlay 状态、framework-res 默认值。
- [x] 确认 `me.phh.treble.overlay.misc.aod` 在设备上的实际状态（enabled/disabled/未安装）
      及 `treble-overlay-misc-aod.apk` 的包名、是否被 `stock_cleanup` 或构建清理影响。
- [x] 在设备上定位 Settings 中 AOD 开关隐藏的直接判断条件
      （Settings `AmbientDisplayAlwaysOnPreferenceScreen.isAvailable()` →
      `AmbientDisplayConfiguration.alwaysOnAvailableForUser()` →
      `config_dozeAlwaysOnDisplayAvailable`）。
- [x] 逐个审查 38 个提交对 `gsi-adapt` profile、overlay、TrebleApp prefs、
      `stock_cleanup`、overrides 的改动，重点核对 `d0226e2`、`43ddc1f`、`2a1d7d2`。
- [x] 交叉核对历史 release/构建产物（如存在）与当前设备，确定问题首次出现的提交
      （`43ddc1f` 删除原厂 `FrameworksResTarget_Vendor.apk` overlay）。
- [x] 修复 Settings AOD 开关消失：在 `overlay/display.json` 增加
      `config_dozeAlwaysOnDisplayAvailable=true`，补单测与 README。
- [x] 离线验证修复：运行 gsi-adapt 单测，构建 display overlay 并用 `aapt2` 确认资源。
- [x] 设备侧验证修复：runtime overlay 启用后 Settings 出现“屏幕常亮”，清理后消失。
- [x] 汇总 AOD 开关消失的根因、证据链与修复结论。
- [ ] 后置：分析新现象：自然熄屏后立即晃动时 AOD 时钟与指纹图标同时出现的状态路径，
      给出根因与修复建议（用户要求先修开关问题）。
- [x] 完成第 9 节资源选型与记录（framework/wifi 移植项、排除项与依据）。
- [x] 实现通用 `resources` overlay 格式与 overlay `target_package`/`target_name` 支持。
- [x] 新增 profile `framework` 与 `wifi` overlay 资源文件并接入 `profile.json`。
- [x] 补充新格式单测与 profile/CLI/构建断言，同步 `tools/gsi-adapt/README.md`。
- [x] 离线验证：单测、`--dry-run`、实际构建并用 `aapt2 dump resources` 检查产物。
- [x] 实机验证新增 framework/wifi overlay 的资源生效与运行态表现。
