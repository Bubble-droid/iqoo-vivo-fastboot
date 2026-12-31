# PD2172F 自然熄屏后立即晃动时 AOD 时钟与指纹图标同时出现修复

日期：2026-12-31 21:52 ~ 22:11
状态：根因定位、DozeFix 修复、实机验证、归档与提交均已完成。

本文为 `udfps-aod` 任务线续篇，前篇见 [record.md](record.md)。以下完整保留任务 worklog。

---

# 自然熄屏后立即晃动时 AOD 时钟与指纹图标同时出现

日期：2026-12-31
状态：已完成并归档（2026-12-31）

## 目标与边界

- 分析自然熄屏后立即晃动手机时，概率同时显示 AOD 时钟与指纹图标的状态路径，给出根因与修复建议。
- 静默熄灭后再触发移动时正常只显示指纹图标。
- 当前不修改代码、不操作设备；后续处理时再按任务流程更新本 worklog。

## 现象与已有排查记录（2026-12-31）

### 现象

自然熄屏后立即晃动手机，有概率同时显示 AOD 时钟和指纹图标；
静默熄灭后再触发移动则正常只显示指纹图标。

### 已确认事实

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

### 待查

- `DOZE_PULSING_AUTH_UI` 在 SystemUI 中显示的 UI 组成（是否包含时钟/AOD 界面），
  以及自然熄屏瞬间的运动触发是否存在与 doze/pulse UI 过渡的竞争；
- `config_dozeAlwaysOnDisplayAvailable=false` 但 `config_dozeAlwaysOnEnabled=true`
  对自然熄屏过渡的影响（是否为锁屏/AOD 时钟闪现来源）。

### SystemUI 状态机源码对照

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

### 2026-12-31 21:56 再次复现（完整 AOD 未开启）

- 用户反馈再次出现，确认当前 `persist.sys.overlay.aod=false`、
  `config_dozeAlwaysOnDisplayAvailable=true`、`doze_always_on=0`，即完整 AOD 未开启。
- 已抓取设备完整 logcat 至 `tmp/logcat/logcat-all.log`，并截取自然熄屏片段
  `tmp/logcat/natural-sleep-2156.log`、Doze 事件 `tmp/logcat/doze-events.log`。
- 时间线（2026-12-31）：
  - 21:56:24.614 `PowerManagerService: Going to sleep due to timeout`；
  - 21:56:24.625 `NOTIFY_STARTED_GOING_TO_SLEEP`，24.626 `GONE -> DOZING` STARTED；
  - 21:56:25.421 `updateActivityLockScreenState(false, true, setDozing)`；
  - 21:56:25.439 DozeFix 进入 `DOZE`，`mDozeScreenState=1`（OFF）；
  - 21:56:25.481 `updateActivityLockScreenState(true, true, handleShowInner)`，
    25.482 `FromGoneTransitionInteractor` 拒绝 `GONE -> LOCKSCREEN`（上一次已转 DOZING）；
  - 21:56:25.494 `NOTIFY_FINISHED_GOING_TO_SLEEP`，25.582 `GONE -> DOZING` FINISHED；
  - 21:56:26.597 运动触发，DozeFix `motion(amd) in DOZE alwaysOn=false`，
    26.600 `requestPulse(13, false, null)`，26.604 `mDozeScreenState=2`（ON），
    26.605 进入 `DOZE_PULSING_AUTH_UI`；
  - 21:56:29.714 `updateActivityLockScreenState(true, false, setDozing)`，
    29.716 `Pulse ended by biometric wake and unlock, finishing doze`（随后指纹解锁）。
- 其他相关日志：
  - 21:56:25.510 `UdfpsController: showUdfpsOverlay | adding window reason=4`；
  - 21:56:25.653 `DeviceEntryIconViewBinder: ... type=FINGERPRINT, useAodVariant=true`；
  - 21:56:25.481-25.582 期间未见 KeyguardRootViewBinder 的 alpha 日志或时钟窗口切换日志。
- 结论：本次复现与 19:45 日志一致，均为自然熄屏 `GONE -> DOZING` 过渡中
  `handleShowInner` 触发被拒绝的 `GONE -> LOCKSCREEN`，随后运动进入
  `DOZE_PULSING_AUTH_UI`。当前日志仍无法区分时钟来自过渡期残影还是 pulse 期间
  非认证 UI 未隐藏；需要在 pulse 期间抓取 `dumpsys window` / View 层级 / alpha 状态。
- 用户随后反馈“暂停，无法稳定复现”，任务暂停，保留本记录与日志待后续复现时继续。

### 2026-12-31 根因定位（21:58 复现日志 + crDroid 17.0 源码）

- 21:58 复现时间线（`tmp/logcat/logcat-2.log`、`tmp/dumpsys/systemui.txt`）：
  - 21:58:50.132 自然熄屏 timeout；50.138 `GONE -> DOZING` STARTED；
  - 50.941 `updateActivityLockScreenState(false, true, setDozing)`；50.971 DozeFix `DOZE`；
  - 51.006 `handleShowInner`，51.007 `GONE -> LOCKSCREEN` 被 `FromGoneTransitionInteractor` 拒绝；
  - 51.078 `ClockSizeTransition` 开始 small -> large 切换（KeyguardBlueprintLog），
    51.102 动画开始，51.569 结束并设置 large clock `alpha=1.0; vis=VISIBLE`；
  - 51.225 运动触发，51.227 `requestPulse(13)`，51.234 进入 `DOZE_PULSING_AUTH_UI`；
  - 51.569 时钟过渡动画结束，把已由 `nonAuthUIAlpha=0` 隐藏的时钟重新置为 `alpha=1`；
  - 57.573 `DOZE_PULSE_DONE` -> 57.576 `DOZE`，pulse 自动结束回全黑。
- 源码确认（crDroid 17.0）：
  - `DozingTransitionFlows`：`DOZE_PULSING_AUTH_UI` 时 `lockscreenAlpha=1f`、
    `nonAuthUIAlpha=0f`；`KeyguardRootViewBinder` 用 `nonAuthUIAlpha` 把非认证子视图
    （含时钟）alpha 置 0。
  - `ClockSizeTransition.VisibilityBoundsTransition` 用 `OnPreDrawListener` 在每一帧
    把时钟视图 alpha 写回动画值，动画结束时写 `alpha=1`；该 listener 注册于
    `onTransitionStart`，晚于普通 flow 更新时就会覆盖 `nonAuthUIAlpha=0`。
- 结论：自然熄屏后 `GONE -> DOZING` 会触发 `ClockSizeTransition`（small -> large 时钟）；
  若运动触发的 `DOZE_PULSING_AUTH_UI` 落在该过渡动画期间，时钟动画在后续帧/结束时
  把时钟 alpha 恢复为 1，导致指纹图标与时钟同时显示，直到 pulse 结束回 `DOZE` 才熄灭。
  静默后触发时时钟过渡已结束，`nonAuthUIAlpha=0` 不会被覆盖，因此只显示指纹图标。
- 修复方案（DozeFix Xposed 模块，新增 `hook/PulseUiHider.java`，不改 SystemUI 资源）：
  - hook `KeyguardRootViewBinder.bind` 捕获 `KeyguardRootView`；
  - 进入 `DOZE_PULSING_AUTH_UI` 时在根视图 `ViewTreeObserver` 注册 `OnDrawListener`，
    在 pre-draw 动画回调之后、实际绘制之前，把所有非认证直接子视图（除
    `device_entry_icon_view`、`keyguard_indication_area`）alpha 强制为 0；
  - 离开 `DOZE_PULSING_AUTH_UI` 时移除 listener 并把非认证子视图 alpha 恢复为 1，
    避免影响后续锁屏/AOD 显示。
  - 该方案优先级：overlay 无法解决（属 SystemUI 运行时动画竞争），按约定使用 Xposed。

### 2026-12-31 第三次复现（22:02 日志）与修复构建

- 用户再次反馈复现后抓取 `tmp/logcat/logcat-3.log`、`tmp/dumpsys/systemui-3.txt`：
  - 22:02:53.812 自然熄屏 timeout；53.833 `GONE -> DOZING` STARTED；
  - 54.568 `updateActivityLockScreenState(false, true, setDozing)`；54.585 DozeFix `DOZE`；
  - 54.622 `handleShowInner`，54.624 `GONE -> LOCKSCREEN` 被拒绝；
  - 54.689 `ClockSizeTransition` 开始 small -> large 切换；54.694 `onTransitionStart`；
  - 54.830 运动触发 `requestPulse(13)`，54.833 DozeFix `DOZE_PULSING_AUTH_UI`；
  - 54.863 大钟 `ClockFaceInTransition` 开始，55.135 结束并设置 large clock `alpha=1.0`；
  - 55.137 之后 pulse 期间无其他时钟变化，直到 22:03:01.137 `DOZE_PULSE_DONE` 回 `DOZE`。
- 结论再次确认：进入 `DOZE_PULSING_AUTH_UI` 后，`ClockSizeTransition` 仍在运行并在结束时
  把大钟 alpha 恢复为 1，覆盖 `nonAuthUIAlpha=0`；时钟显示窗口与复现时间完全对应。
- 已实现 `PulseUiHider`（`modules/xposed/pd2172f/doze/hook/PulseUiHider.java`）并接入
  `DozeFix`：
  - 捕获 `KeyguardRootView`，在 `DOZE_PULSING_AUTH_UI` 期间通过根视图
    `ViewTreeObserver.OnDrawListener` 在绘制前把非认证直接子视图 alpha 置 0；
  - 离开状态时移除 listener 并恢复非认证子视图 alpha 为 1；
  - 修正为在 pulse 开始时获取实时 `ViewTreeObserver`，避免使用 bind 时尚未 attach 的
    floating observer。
- `modules/xposed/pd2172f/doze/build.sh` 构建通过，产物
  `build/out/modules/xposed/pd2172f-doze-0.2.2.apk`；尚未安装到设备。

### 2026-12-31 实机验证与最终构建

- 安装 0.2.2 并仅重启 SystemUI 后，日志确认：
  `hooked KeyguardRootViewBinder.bind`、`captured KeyguardRootView; authIds=2131428059,2131428506`、
  `hooked DozeTriggers... dozeBrightnessHook=true`，传感器全部注册成功。
- 22:06:49 自然熄屏竞态复现：48.293 timeout；49.152 motion(amd)；49.163
  `pulse UI hide active` 进入 `DOZE_PULSING_AUTH_UI`；49.238 `ClockSizeTransition`
  开始，49.562 大钟动画结束并写 `alpha=1.0`；hide 保持 active；01.501 离开 pulse
  时 `pulse UI hide stopped` 回 `DOZE`。
- 22:08:56 黑屏 pulse 截图 `tmp/screenshot-pulse.png` 只有指纹图标，无时钟；
  22:09:05 当前 `mWakefulness=Dozing`。
- 22:09:44 自然熄屏竞态截图验证：
  - 44.641 自然熄屏 timeout；44.654 `GONE -> DOZING` STARTED；
  - 45.437 `DOZE`；45.472 `handleShowInner`（`GONE -> LOCKSCREEN` 被拒绝）；
  - 45.595 `motion(amd)`；45.603 `pulse UI hide active` 进入 `DOZE_PULSING_AUTH_UI`；
  - 45.519 `ClockSizeTransition` 开始，45.699 大钟开始动画，45.908 结束并写
    `alpha=1.0`；截图 `tmp/screenshot-race.png` 在动画结束后捕获，画面只有指纹图标，
    无时钟；
  - 51.913 `pulse UI hide stopped` -> `DOZE`；52.148-58.479 第二次 pulse 同样正常
    active/stopped；随后亮屏截图 `tmp/screenshot-lockscreen.png` 显示锁屏时钟正常，
    说明退出 pulse 后 alpha 已恢复，不影响后续锁屏显示。
- 模块版本升至 0.2.3 / versionCode 5，更新 README；构建产物
  `build/out/modules/xposed/pd2172f-doze-0.2.3.apk`，已安装到设备并重启 SystemUI，
  日志确认 0.2.3 的 `KeyguardRootViewBinder.bind` 与 Doze hook 均加载成功。

## TODO 清单

- [x] 复现“自然熄屏后立即晃动”场景并抓取完整 logcat / 屏幕状态 / Doze 状态。
- [x] 确认同时显示的“AOD 时钟”来自哪个窗口/视图，检查 Keyguard 非认证 UI alpha 与过渡竞争。
- [x] 给出根因与修复建议；按优先级评估 gsi-adapt overlay / Xposed / KernelSU 方案。
- [x] 在 DozeFix 模块新增 `PulseUiHider`，构建 APK 并检查日志/编译。
- [x] 安装新模块并实机验证自然熄屏后立即晃动只显示指纹图标，pulse 结束后全黑。
- [x] 更新模块 README 与版本号。
- [x] 用户确认完工后归档到 docs/records 并提交，清理任务工作目录。
