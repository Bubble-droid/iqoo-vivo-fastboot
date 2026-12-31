# PD2172F Doze Fix（Xposed 模块）

修复 PD2172F 在 GSI 上的熄屏体验：熄屏后抬起或移动设备时以较高亮度短暂显示
熄屏指纹图标 / AOD，静默后恢复全黑；保留双击亮屏与口袋遮挡检测。

## 原理

该设备的 SystemUI 缺少 crDroid 的 AOD inactivity detection：开启 AOD 后会一直
停留在 `DOZE_AOD`，关闭 AOD 时移动/抬起也不会显示熄屏指纹图标。本模块作用域为
`com.android.systemui`，复用现有 `DozeMachine` / `DozeTriggers` 状态机：

- 在 doze 会话期间自行监听 5 个 wakeup 运动传感器：`raiseup`
  （`android.sensor.raiseup_detect`）、`vivomotion`（type 66540）、`amd`
  （type 33171006）、`sns_tilt`（tilt detector，type 22）与 `sns_smd`
  （significant motion，type 17，one-shot trigger）。主线程去抖 500ms。
  - `amd` / `vivomotion` 是 on-change 传感器：注册后的第一条快照不是用户运动，
    予以忽略；`values[0] >= 2` 表示运动开始，`values[0] ≈ 1` 表示运动停止，停止
    边沿仅在 AOD 可见时延长 8s 超时，不会从黑屏触发显示。
- **未开启 AOD**：移动/抬起时调用
  `DozeTriggers.requestPulse(PULSE_REASON_FINGERPRINT_PULSE_SHOW_AUTH_UI, false, null)`，
  由框架执行距离传感器门控（口袋内丢弃），进入 `DOZE_PULSING_AUTH_UI` 约 6.7s
  后自动熄灭回全黑。
- **开启 AOD**：移动/抬起时先走框架 `proximityCheckThenCall` 距离门控，通过后
  请求 `DOZE_AOD`，并在静默约 8s 后切到 `DOZE_AOD_PAUSED` 全黑。非运动触发
  （如熄屏自动进入）的 `DOZE_AOD` 立即暂停；在 `DozeMachine.transitionTo`
  上阻断距离传感器远离导致的自动 `PAUSED -> DOZE_AOD` 恢复，直到下一次移动/抬起。
  AOD 可见期间移动仅重置定时器。
- **AOD 可见时遮挡**：本机 SystemUI 在 `DOZE_AOD` 屏幕状态下会暂停框架
  `ProxSensor`，因此模块仅在 `DOZE_AOD` 可见期间自行监听 `PROX_1`（type 8）；
  近距时请求 `DOZE_AOD_PAUSING`（随后框架暂停倒计时进入 `DOZE_AOD_PAUSED`），
  远离不自动恢复显示。
- **认证 pulse 隐藏非认证 UI**：在 `DOZE_PULSING_AUTH_UI` 期间通过
  `KeyguardRootViewBinder.bind` 捕获 `KeyguardRootView`，用 `OnDrawListener`
  在绘制前把非认证直接子视图（除 `device_entry_icon_view`、
  `keyguard_indication_area`）的 alpha 强制为 0，离开状态后恢复为 1。
  用于避免 crDroid 自然熄屏的 `ClockSizeTransition` 在动画结束时把时钟 alpha
  写回 1，导致指纹图标与时钟同时显示。
- **Doze 亮度固定**：hook SystemUI
  `DozeScreenBrightness.clampToDimBrightnessForScreenOff(float)`，固定返回
  `hook/DozeFix.java` 中 `DOZE_BRIGHTNESS` 配置的亮度。
  `resetBrightnessToDefault()` 中先按用户当前亮度设置封顶、再经该
  方法做熄屏 Dim 钳位，光感亮度更新也走同一方法；替换其返回值同时绕过这两个上限，
  且不改共享的 `config_screenBrightnessDimFloat` /
  `config_screenBrightnessMinimumDimAmountFloat`，正常亮屏调光与最低亮度不受影响。
  自动熄灭仍决定 doze 面板何时点亮。
- 除 `sns_smd` 的 `TriggerBridge` 需继承抽象类 `android.hardware.TriggerEventListener`
  外，所有 Android 类通过反射访问；`TriggerBridge` 用 `stubs/` 下的最小
  `android.hardware` 编译期 stub 编译（不进 dex），编译期只依赖 libxposed API 与
  JDK 8。

## 依赖

- KernelSU + **zygisksu** + **Vector 2.2+**（libxposed API 102，设备上已装）。
- Vector 作用域：**`com.android.systemui`**，模块已声明为推荐且固定作用域。
- `tools/gsi-adapt` 的 `fod` overlay 需启用
  `config_screen_off_udfps_enabled=true` 与 `config_screen_off_udfps_default_on=true`，
  以开启熄屏 UDFPS 能力并让 DozeService 在默认设置下可启动。

## 构建与安装

```sh
modules/xposed/pd2172f/doze/build.sh
# 产物：build/out/modules/xposed/pd2172f-doze-<版本>.apk
adb install -r build/out/modules/xposed/pd2172f-doze-<版本>.apk
```

产物是**标准 Xposed 模块 APK**（libxposed API 102），用 `adb install` 安装为
普通应用即可——不是 KernelSU 模块。APK 结构：

- `META-INF/xposed/java_init.list`：入口类 `io.github.<owner>.<project>.xposed.dozefix.<model>.DozeFix`
  （继承 `io.github.libxposed.api.XposedModule`，无参构造）；
- `META-INF/xposed/module.prop`：`minApiVersion=101`、`targetApiVersion=102`、
  `staticScope=true`；
- `META-INF/xposed/scope.list`：`com.android.systemui`；
- 二进制 `AndroidManifest.xml`（`aapt2 link` 生成）带 `android:description`，
  描述用 `@string/module_desc` 引用 `resources.arsc` 里的字符串；
- `classes.dex` 只含 hook 类，`io.github.libxposed.api` 由 framework 运行时
  提供，绝不打包进 APK（Vector 会拒绝自带 API 的模块）。

离线构建：hook 用 `modules/common/libxposed-api-stubs/` 里的 libxposed 编译期 stub
以及本模块 `stubs/` 里的 `android.hardware` 最小 stub（仅 javac classpath，不进
dex），`aapt2 link -I` 用
`build/input/gsi-adapt/framework-res.apk` 作 framework，无需 Android SDK。
签名复用 gsi-adapt 的 `~/.config/iqoo-vivo-fastboot/gsi-adapt.p12`（可用
`XPOSED_KEYSTORE` 覆盖）。

安装后用 Vector CLI 或管理器：

```sh
# CLI（设备上，root）
/data/adb/modules/zygisk_vector/cli modules enable io.github.<owner>.<project>.xposed.dozefix.<model>
/data/adb/modules/zygisk_vector/cli scope set io.github.<owner>.<project>.xposed.dozefix.<model> com.android.systemui/0
```

管理器里作用域会显示模块声明的推荐值 `com.android.systemui`，勾选即可。

## 验证

1. `adb logcat -s DozeFix`：SystemUI 启动后应有
   `hooked KeyguardRootViewBinder.bind`、`captured KeyguardRootView; authIds=...`、
   `hooked DozeTriggers.transitionTo/destroy, DozeMachine.requestState/transitionTo, dozeBrightnessHook=true`；
   进入 doze 时应有
   `motion sensors registered: raiseup=true vivomotion=true amd=true sns_tilt=true sns_smd=true`。
2. 关闭 AOD：自然熄屏后立即抬起/移动，日志出现 `motion(...) in DOZE alwaysOn=false`、
   `requestPulse(13, false, null)`、`pulse UI hide active`，屏幕只显示指纹图标约
   6.7s 后全黑；pulse 结束出现 `pulse UI hide stopped`。静默熄灭后再移动同样只显示
   指纹图标；亮屏后锁屏时钟正常显示。
3. 开启 AOD：熄屏后抬起/移动，日志出现 `prox clear; request DOZE_AOD`，显示约
   8s 后 `AOD timeout -> DOZE_AOD_PAUSED`；遮挡距离传感器时日志为
   `prox near -> drop`，不亮屏。
4. AOD 显示期间遮挡距离传感器，日志出现 `AOD prox near -> DOZE_AOD_PAUSING`，
   随后 `state DOZE_AOD_PAUSED`；移开遮挡并保持静止不自动恢复，需再次移动/抬起。
5. 显示期间 `dumpsys display` 的 `mPowerRequest` 中 `dozeScreenBrightness` 应与模块
   设定的 Doze 亮度一致（DozeService dump 的 `doze screen brightness` 相同）；
   正常亮屏后的 `screen_brightness` 设置与亮度条保持不变。
6. 双击亮屏仍可用；亮屏后传感器注销（`DozeTriggers destroyed; cleanup done`）。

## 回滚

在 Vector 里禁用模块，或 `adb uninstall io.github.<owner>.<project>.xposed.dozefix.<model>`；
无需重刷任何分区。若需完全恢复原始 Doze 行为，同时撤回 overlay 中的
`fod` values。

## 已知限制

- hook 的是 AOSP `DozeTriggers` / `DozeMachine`、
  `DozeScreenBrightness.clampToDimBrightnessForScreenOff` 与
  `KeyguardRootViewBinder.bind`；若 GSI 更新后类被重命名或签名变化，需同步修改
  `hook/DozeFix.java` 或 `hook/PulseUiHider.java`。缺失关键字段或方法时只记录日志并降级
  （亮度 hook 失败时日志为 `dozeBrightnessHook=false`，退回 overlay 的默认 Doze
  亮度），不影响 SystemUI 正常流程。
- 熄屏显示期间亮度固定为模块设定的 Doze 亮度，功耗与烧屏风险高于默认 Doze 亮度；
  自动熄灭、静默超时与口袋遮挡门控仍生效。
- 抬起/移动触发依赖设备传感器 `raiseup`、`vivomotion`、`amd`、`sns_tilt`、
  `sns_smd`；全部不可用时只记录 `no motion sensor could be registered`，不触发。
- `vivomotion`/`amd` 按 `values[0] >= 2` 判断运动开始、`< 1.5` 判断停止；其他
  机型若传感器数值语义不同，需要调整 `isRestEvent()`。
- AOD 静默时间与去抖时间按手感设为常量（8s / 500ms），可按实际体验调整。
- AOD 可见时遮挡走框架 `DOZE_AOD_PAUSING` 暂停倒计时（约 10s 后进入
  `DOZE_AOD_PAUSED` 全黑）。
- SystemUI 内 hook 异常可能导致异常；模块已用 `PROTECTIVE` 异常模式，出问题时
  在 Vector 里禁用本模块后重启即可恢复。
- `targetApiVersion=102` 下 Vector 会封锁 legacy `de.robv.android.xposed` API；
  本模块全程使用 libxposed API，不依赖 legacy。
