# PD2172F GSI 手电筒亮度调节与状态同步（Xposed + KernelSU）

日期：2026-12-30 16:45 ~ 2026-12-30 22:25

## 结论

PD2172F GSI 手电筒 10 档亮度调节及 QS、锁屏快捷开关、熄屏电源长按三处状态同步已通过 Xposed 模块 + KernelSU root bridge 实现并完成实机验证。相机闪光灯、录像补光与 QS 手电筒回归问题已定位为关闭 LED 时 trigger 被解绑，bridge 改为清零前后保留并恢复 active trigger 后修复。

## 阶段结论（2026-12-30 只读分析完成）

### 工期与优先级判定（按 AGENTS.md）

1. `tools/gsi-adapt` overlay / 静态属性：仅能改 framework-res 资源与 system props，**不能**修改 vendor camera HAL 上报的静态 `CameraCharacteristics`，也不能单独写 root sysfs；但可在 `props.*.boot_completed` 中以 `user: root` 启动 root bridge 脚本，作为 KernelSU daemon 之外的承载方式。
2. 镜像内自动生成打包：不适用（需重打包刷机）。
3. **Xposed 模块 + root bridge（选定方案）**：
   - Xposed hook SystemUI（`com.android.systemui`）：让 `FlashlightControllerImpl` 的 `mMaxLevel` / `mStrengthControlSupported` 反映真实档数，替换 `CameraManager.turnOnTorchWithStrengthLevel` / `setTorchMode` 的调用为向 root bridge 下发档位；避免 camera HAL 只支持 1 级导致 `CameraAccessException`。
   - root bridge：以 root 身份监听 `Settings.System flashlight_brightness`（SystemUI 自身已按档位比例持久化该值）并写 `/sys/class/leds/led:torch_*` 与 `led:switch_*`（关灯清零）。
   - 备选（若 sysfs 直写点不亮）：探测 `/dev/vivo_torch` 或 `IDualleds` HIDL 的 `setBrightness`；`dualleds@1.0-impl.so` 反汇编确认是透传 `main_dualleds` legacy `hw_module_t` 的 `setBrightness(int)`/`setMode(int,int)`/`startLed(int)`，但 GSI 中无任何客户端，且 `/dev/vivo_torch` 为 `0600 root:root`，只有 root daemon 可访问。

### SystemUI 关键切入点（dexdump 实证）

- `FlashlightControllerImpl.$r8$lambda$Tg52KqU0V7WN8YyLdqR6Wubie2M`：读 `FLASH_INFO_STRENGTH_DEFAULT_LEVEL` / `MAXIMUM_LEVEL`，写 `mDefaultLevel`、`mMaxLevel`、`mStrengthControlSupported = maxLevel > 1`；同时从 `Settings.System flashlight_brightness`（归一化浮点）恢复 `mCurrentLevel`。该 lambda 由 `FlashlightControllerImpl$$ExternalSyntheticLambda0.run()` 调用。
- `FlashlightTileMapper` 按 `Binary` vs `Level` 选择二值开关或多级入口；`buildAvailableState` 在 `levelSupported=true` 时把 `supportedActions` 设为 `CLICK + TOGGLE_CLICK`。
- `FlashlightTileUserActionInteractor.handleInput`：`Click` 且 `Available$Level` 时先 `setEnabled(true)` 再弹 `FlashlightDialogDelegate.showDialog()`（长按也可进弹窗）。
- `FlashlightDialogDelegate.onCreate`：滑块范围 `[1, max(1, mMaxLevel)]`、步长 1；`onCreate$2.onValueChange` 调 `setFlashlight(true)` 或经 `FlashlightControllerImpl$$ExternalSyntheticLambda3` 调 `CameraManager.turnOnTorchWithStrengthLevel(cameraId, level)` 并写 `flashlight_brightness`。
- 开关：`FlashlightControllerImpl$$ExternalSyntheticLambda1.run` 开灯走 `turnOnTorchWithStrengthLevel`（无强度支持时 `setTorchMode`），关灯走 `setTorchMode(false)`；回调 `FlashlightControllerImpl$1.onTorchModeChanged` / `onTorchStrengthLevelChanged` 负责同步 `mFlashlightEnabled` / `mCurrentLevel` 与 `flashlight_brightness`。
- 注意 `FlashlightControllerImpl$1.onTorchModeChanged` 在硬件 torch 状态变化时覆盖 `mFlashlightEnabled`，root bridge 直接写 sysfs 不会触发 camera torch 回调，需由 Xposed 侧同步状态（`setFlashlight` 拦截或主动派发），避免 QS 图标与真实灯状态不一致。

## 写入探测记录（2026-12-30 17:07–17:17，已授权）

- `su -c 'echo 100 > /sys/class/leds/led:torch_0/brightness'` 成功，`max_brightness=500`；6 路 torch、6 路 flash（max 1500）、3 路 switch（max 255）均写入成功；`echo 0` 清零后全为 0。
- `led:torch_0..5`、`led:flash_0..5` 均来自 `pm8350c@2/qcom,flash_led@ee00`，`sysfs` 标签 `u:object_r:sysfs:s0`、`root:root 0644`，`system_server`/SystemUI (`CapEff=0`) 无法直写，必须 root。
- root `app_process` 调 `CameraManager.turnOnTorchWithStrengthLevel("0", 1)` 报 `Camera "0" has no flashlight`；`turnOnTorchWithStrengthLevel("15".."24", 1)` 报 `invalid cameraId`；`setTorchMode("0", false)` 成功但不触碰 sysfs。证实 camera torch API 不可用，必须 sysfs（或 dualleds）路径。
- 写 `torch_0=150` + `switch_0=1` 后打开/强停相机 app，sysfs 值未被覆写（相机未点 torch，仍需进一步确认拍照闪光路径是否抢占）。探测结束全部清零，`settings flashlight_brightness` 已删除复原。
- SELinux 策略中存在 `phhsu_daemon` 类型；`gsi-adapt props.*.boot_completed` 支持 `user: root` + `seclabel: u:r:phhsu_daemon:s0`，可作为 root bridge 承载方式；尚未实测该 context 是否允许写 `u:object_r:sysfs:s0`，若拒绝则退回 KernelSU root daemon（root 写 sysfs 已验证）。
- 亮度档位建议：`MAX_LEVEL=10`，`flashlight_brightness` 归一化浮点 `level/10`；sysfs 目标值 `round(level * 500 / 10)`（如 1→50、10→500），写入前清零所有 LED 防残留。

## 阶段计划

1. **只读根因确认（已完成）**：盘点 sysfs、Lights HAL、camera HAL 静态能力、SystemUI 分级代码、dualleds HAL 反汇编、Vector 作用域与现有 KernelSU daemon 模式。
2. **写入探测（已完成）**：验证 torch sysfs 读写与清零、camera torch API 不可用、相机 app 未抢占，确认 root bridge 可行性。
3. **实施与实机验证**（进行中）：复用 `modules/common/build-lib.sh` 新增 SystemUI Xposed 模块；以 KernelSU root daemon（或 gsi-adapt root boot_completed）承载 bridge；安装并实机验证 QS 长按滑块档位、实际亮度变化、开关/相机冲突、重启持久化、与 ShadeFix/FreeformFix/模糊禁用共存。
4. **收尾**：同步根 `README.md` / `README.en.md`、`modules/README.md` 与模块 README；清理 `tmp/`；按规则归档开发记录并合并一个提交。

## 阶段结论修正与补充（2026-12-30 17:40 起，dexdump 实证）

### 新发现：QS 实际使用新架构

- QS 手电筒磁贴实际是 `com.android.systemui.qs.tiles.FlashlightTileWithLevel`，状态来自
  `FlashlightInteractor.state` ← `FlashlightRepositoryImpl.state`（`ReadonlyStateFlow`）。
- `FlashlightRepositoryImpl.loadFlashlightInfo` 读取 `CameraCharacteristics`
  的 `FLASH_INFO_STRENGTH_DEFAULT_LEVEL` / `FLASH_INFO_STRENGTH_MAXIMUM_LEVEL`，
  生成 `LoadedSuccessfully(cameraId, defaultLevel, maxLevel, hasAdjustableLevels)` 并 emit 到
  `flashlightInfo`；`hasAdjustableLevels = maxLevel > 1`。设备两值均为 1，故 state 为
  `Available$Binary`，`FlashlightTileMapper` 只给 `CLICK` 与 `Switch` 形态，长按无滑块入口。
- `FlashlightRepositoryImpl._state` 是 `conflatedCallbackFlow`：通过
  `CameraManager.registerTorchCallback` 注册 `callbackFromSystem$1`，由
  `onTorchModeChanged` / `onTorchStrengthLevelChanged` / `onTorchModeUnavailable`
  发出 `Available$Level(level, max, enabled)` 或 `Binary(enabled)`。
- `FlashlightTileUserActionInteractor.handleInput`：`Click` 且 `Available$Level` 时先
  `setEnabled(true)` 再 `showDialog()`（新 Compose 滑块）；`ToggleClick` 切换开关；
  `LongClick` 不处理。
- `FlashlightRepositoryImpl.setEnabled(Z)` / `setLevel(IZ)` 启动协程后调用
  `CameraManager.turnOnTorchWithStrengthLevel` / `setTorchMode`；旧 hook 将其 no-op，
  因此新架构状态流不会更新，UI 与真实灯状态脱节。
- `FlashlightRepositoryImpl$state$2` 会把 state 写回 `Settings.Secure flashlight_available`
  与 `flashlight_enabled`，不写 `flashlight_brightness`。
- 旧 `FlashlightControllerImpl` 仍被 `AxPlatformFeatureController`、
  `TorchIslandManager`、`AxPlatformObservers` 使用，需与新架构保持状态同步。

### 修正后的 Xposed 实施方案

1. hook `CameraCharacteristics.get(Key)`：对 `FLASH_INFO_STRENGTH_MAXIMUM_LEVEL` 返回 10，
   `FLASH_INFO_STRENGTH_DEFAULT_LEVEL` 返回 5（仅 SystemUI 进程，仅这两个 key）。
   让新架构与旧 controller 都自然得到 10 档、默认 5 档。
2. hook `CameraManager.registerTorchCallback` / `unregisterTorchCallback`：仅保存/移除
   `_state$1$callbackFromSystem$1`，不向真实 camera service 注册，避免 HAL 回调覆盖状态；
   注册时从 settings 恢复档位/开关并向回调派发初始状态。
3. hook `CameraManager.getTorchStrengthLevel`：返回插件侧当前档位。
4. hook `FlashlightRepositoryImpl.setEnabled` / `setLevel`：不执行原协程，统一更新
   插件状态、写 bridge settings、维护 `defaultEnabledLevelForUser`、派发回调
   （开灯/调档用 `onTorchStrengthLevelChanged("0", level)`，关灯用
   `onTorchModeChanged("0", false)`），并同步旧 controller 字段与 listener。
5. hook `CameraManager.turnOnTorchWithStrengthLevel` / `setTorchMode`：同样走统一状态更新，
   覆盖旧 controller 或其他 SystemUI 路径直接调用 CameraManager 的情况。
6. 旧 controller hook 保留，`apply()` 额外通知新架构回调；新架构 hook 同步旧 controller。

### 风险与注意

- 滑块高频拖动会频繁写 settings；bridge 200ms 轮询，需实机确认无卡顿/无残留亮度。
- 派发回调在调用线程执行，`ProducerScope.trySend` 线程安全；状态字段用锁保护。
- `stateIn(StartedWhileSubscribed)` 在无订阅者时会取消 `_state` 流，重新订阅时重新
  `registerTorchCallback`，因此注册时初始同步必须可靠。
- 仍需验证整机重启、SystemUI 重启、相机闪光抢占恢复、旧 controller 相关 UI
  （TorchIslandManager/Ax）与新 QS 状态一致。

## TODO

- [x] 盘点设备 torch sysfs、Lights HAL、camera HAL 静态能力与 SystemUI 分级代码。
- [x] 反汇编 `dualleds` HAL：确认为 `main_dualleds` legacy `hw_module_t` 透传，GSI 中无客户端，`/dev/vivo_torch` 需 root。
- [x] 确认 SystemUI 亮度弹窗、QS 多级入口、档位持久化与 `CameraManager` hook 切入点。
- [x] 按 AGENTS.md 优先级定案并申请授权。
- [x] 授权后探测 sysfs 点亮组合与亮度曲线、camera torch API 与相机抢占。
- [x] 实现 Xposed 模块 + root bridge，构建、安装并实机验证亮度档位与开关/相机冲突。
- [x] 同步文档、清理临时物、归档与提交。

## 实机调试结论（2026-12-30 20:40 起）

- 新架构 repo 回调已可靠捕获：`FlashlightRepositoryImpl` hook 安装成功，重启 SystemUI 后
  `dumpsys activity service com.android.systemui/.SystemUIService` 显示
  `flashlightInfo=LoadedSuccessfully(cameraId=0, defaultLevel=5, maxLevel=10)`，
  `state=Level(enabled=false, level=10, max=10)`。
- 点击 QS 手电筒曾触发 `FlashlightRepositoryImpl$setEnabled$1.invokeSuspend` 未被拦截，
  导致 `turnOnTorchWithStrengthLevel` 抛 `Camera "0" has no flashlight` 并崩溃 SystemUI。
  追加 hook `$setEnabled$1.invokeSuspend` / `$setLevel$1.invokeSuspend` 后不再崩溃，
  长按可显示 10 档滑块，拖动会写 `flashlight_brightness` / `flashlight_enabled`。
- **LED 不亮根因**：`leds-qti-flash` 驱动（PM8350C）的 `qti_flash_led_brightness_set`
  只配置 torch 电流与 `configured=true`，真正 strobe 点亮依赖 `led:switch_0`
  从 0→1 触发 `qti_flash_switch_enable()`；且 switch 驱动有 `snode->enabled == state`
  去重，必须在关闭时把 switch 清零，开灯时重新置 1。之前 bridge 只写
  `led:torch_0`、从不置 `led:switch_0=1`，所以只配置不点亮；手动写 switch=1 时曾亮起，
  随后 off 清零又熄灭。已在 `FlashlightBridge` 开灯序列补 `switch_0=1`（torch 先配置、
  switch 后 strobe），关闭序列保持先 torch 清零再 switch 清零。
- `service.sh` 曾在手动重复启动时产生双 daemon；已用 KernelSU busybox `flock`
  包装 `__run` 模式保证单实例，并把后台 flock 的标准输入输出重定向到 `/dev/null`，
  避免阻塞调用方。
- 后续 UI 操作交由用户执行，按用户列出的测试项反馈结果。

## 锁屏快捷手电筒与 QS 状态不同步（2026-12-30 21:03 修复）

- 根因 1：`FlashlightControllerImpl.dispatchListeners` 的真实签名是 `(IZ)V`
  （0=error, 1=onFlashlightChanged, 2=onFlashlightAvailabilityChanged），旧 hook 用
  `(boolean, boolean)` 反射一直抛 `NoSuchMethodException`，导致锁屏快捷开关
  （`FlashlightQuickAffordanceConfig` 监听 `FlashlightControllerImpl`）收不到状态变化。
  已改为 `dispatchListeners(int, boolean)` 并传 event=1。
- 根因 2：`FlashlightQuickAffordanceConfig.onTriggered` 要求 `mTorchAvailable=true`；
  旧 hook 拦截了 legacy torch callback 且 `prepare()` 未补 `mTorchAvailable`，可能保持 false。
  已在 `prepare()` 设置 `mTorchAvailable=true`，并在 init lambda hook 中同步静态状态。
- 根因 3：`FlashlightRepositoryImpl` 的 repo callback 实际由真实 CameraManager 注册
  （boot class `CameraManager.registerTorchCallback` hook 在 repo 路径未命中），
  真实 camera service 在订阅时回调 `onTorchModeChanged("0", false)`；旧 hook 直接使用回调参数
  `enabled=false` 发出 `Level(enabled=false)`，`state$2` 随即写 `flashlight_enabled=0`，
  bridge 把手电筒熄灭，表现为解锁下拉 QS 后自动熄灭、QS 显示关闭。
  已改为 repo callback 三个 hook 始终使用插件权威状态 `sEnabled/sLevel` 发状态；
  `captureRepoCallback` 首次捕获时也派发一次权威状态。
- 移除 `apply()` / `syncLegacyController()` 的“字段相同就 return”，保证 listener 与 repo 状态始终被通知。
- 相机闪光灯“不可用”待确认：vendor camera HAL 对 camera 0 仍上报
  `android.flash.info.available=true` 与 `Has a flash unit: true`；本模块仅 hook SystemUI 进程，
  bridge 在关闭时节点全 0 且空闲时不写 sysfs。需用户确认相机 App、具体现象与是否此前就不可用。

## 熄屏电源长按同步实现（2026-12-30 21:20 起）

- 拆分 `FlashlightFix.java`（原 893 行超限）为职责文件：
  `FlashlightFix`（入口）、`FlashlightCore`（反射/设置/状态）、
  `FlashlightSystemUiHooks`（SystemUI 全部 hook 与设置监听）、
  `FlashlightSystemHooks`（system_server 电源长按）、
  `FlashlightSettingsObserver`（ContentObserver 子类）。
- `modules/common/build-lib.sh` 的 `build_xposed_module` 改为编译 `hook/*.java`，
  并只 dex 入口包目录下的 class，避免打包 libxposed/android 编译 stub。
  新增 `stubs/android/os/Handler.java` 与 `stubs/android/database/ContentObserver.java`
  以匹配真实构造函数签名。
- `modules/xposed/pd2172f/flashlight/build.sh` 作用域改为 `com.android.systemui system`。
- system_server 侧：
  - hook `PhoneWindowManager.toggleTorch()`：执行前读取 `Settings.Secure flashlight_enabled`
    同步 `mTorchEnabled`，使原方法按当前真实状态计算目标；保留原 `mTorchTimeout`
    自动关闭逻辑（`mTorchTimeout>0` 时仍由原 AlarmManager 触发下一次 toggle）。
  - hook `CameraManager.setTorchMode(String, boolean)`：仅拦截 `PhoneWindowManager`
    调用栈，写 `Settings.Secure flashlight_enabled`（不改亮度档位），不调用 camera service。
- SystemUI 侧新增 ContentObserver 监听 `flashlight_enabled` 与 `flashlight_brightness`：
  外部值变化时更新 `sEnabled/sLevel`，经 `notifyRepo` 与 `syncLegacyController`
  同步 QS、锁屏快捷开关和旧 controller；与当前状态相同则直接返回，避免回写循环。
- 待验证：安装新 APK、Vector scope 增加 `system/0`、重启 framework 后测试三处联动。
- 已构建安装并重启：scope 为 `com.android.systemui/0` 与 `system/0`；SystemUI 启动后
  `flashlightInfo=LoadedSuccessfully(cameraId=0, defaultLevel=5, maxLevel=10)`，
  state 为 `Level(enabled=false, level=10, max=10)`，bridge 单实例运行。
- 实机发现真实 camera service 在启动后会向 repo callback 发 `onTorchModeUnavailable`，
  旧 hook 会 emit `CameraInUse` 导致 QS 磁贴不可用。已改为忽略不可用事件并重新 emit
  当前权威 `Level` 状态；重启后 state 保持 `Level(...)`。
- 模块日志改为通过 `XposedInterface.log` 输出到 logcat（System.out 在 release 进程中指向
  `/dev/null`），便于后续排查。

## 用户实测反馈与相机闪光回归排查（2026-12-30 21:35）

- 用户反馈：禁用两个模块（Xposed 手电筒模块 + KernelSU bridge）后，系统相机与 AGC 相机
  的闪光灯、录像补光恢复正常；QS/锁屏/熄屏电源长按同步与 10 档滑块等其余测试全部通过。
- 已确认当前设备状态：`/data/adb/modules/pd2172f_flashlight_bridge/disable` 存在，
  bridge 未运行，SystemUI 回到原生 `flashlightInfo=LoadedSuccessfully(defaultLevel=1, maxLevel=1)`
  与 `state=Binary(enabled=false)`；camera 测试日志中 `CAM-FLASH` 正常初始化。
- 分析：Xposed 模块仅作用于 SystemUI 与 system_server，相机 App 不在作用域内；system_server
  仅 hook `PhoneWindowManager.toggleTorch` 与来自 PhoneWindowManager 的 `setTorchMode`，
  理论上不影响相机闪光。最可疑为 bridge 写 sysfs 改变 `leds-qti-flash` 驱动内部状态
  （`configured` / `ref_count` / `switch_0` / `torch_*` 与 flash 共用同一 LED 驱动与寄存器）。
- 已做隔离实验 1：在模块禁用、bridge 停止的状态下，由 root 手动模拟 bridge 的开关序列
  （`torch_0=250`、`switch_0=1`、延时后清零 `torch_0..5` 与 `switch_0`），等待用户测试
  相机闪光与录像补光是否仍正常，以确认问题是否来自 sysfs 写入序列。

## LED trigger 解绑根因与 bridge 修复（2026-12-30 21:50 起）

- 用户反馈手动模拟 bridge 关闭序列后，相机闪光灯、录像补光与 QS 手电筒全部失效。
- 根因：向 `/sys/class/leds/led:<node>/brightness` 写 0 时，LED 核心会把该节点从
  默认 trigger（`torch0_trigger` / `switch0_trigger`）解绑，`trigger` 文件中的 active
  项变成 `[none]`。vendor camera flash 驱动 `qti_flash_led_prepare()` 通过
  `trigger_to_lcdev()` 在 `led_cdevs` 列表中按 `default_trigger` 查找设备，解绑后报
  `qti-flash: qti_flash_led_prepare: Invalid led_cdev in trigger switch0_trigger`，
  导致相机闪光、录像补光与依赖 camera service 的 stock QS 手电筒同时失效。
- 修复：bridge 关闭时只处理实际使用的 `torch_0` 与 `switch_0`，不再写 `torch_1..5`。
  清零前读取 `/sys/class/leds/led:<node>/trigger` 中 `[active]` trigger 名，清零后把
  同名 trigger 写回 `trigger` 文件恢复绑定，并校验恢复结果后记录日志。
- 已用 root shell 手动验证：写入 `torch_0=250`、`switch_0=1` 后清零 `torch_0`，
  trigger 变为 `none`，写回 `torch0_trigger` 后恢复为 `torch0_trigger`；`switch_0`
  同样从 `switch0_trigger` 清零后恢复。已重建 bridge zip。
- 已确认新启动的 SystemUI（pid 4476）挂载命名空间内已看到 `font-patch-*` overlay
  （`fonts.xml` 命中 15 处、`/system/fonts` 含 8 个 `font-patch-*` 文件），当前系统
  界面、Launcher、Phone 未再出现 minikin 崩溃；先前崩溃发生在 `zygote64` 未挂载
  overlay 的启动实例中，重启后已恢复。暂不修改字体模块或 `/data/fonts`。
- 下一步：安装重建的 bridge，启用模块，确认 trigger 保持绑定后请用户测试相机闪光、
  录像补光、QS 10 档与三处开关联动。

## 完工记录（2026-12-30 22:25）

- 重建后的 KernelSU bridge 已安装到设备，Xposed 模块已启用（作用域
  `com.android.systemui/0`、`system/0`）并重启。SystemUI 状态为
  `flashlightInfo=LoadedSuccessfully(cameraId=0, defaultLevel=5, maxLevel=10)`、
  `state=Level(enabled=false, level=10, max=10)`；bridge 单实例运行。
- 手动 root 序列与 bridge 实测：`torch_0=250`、`switch_0=1` 点亮，关闭后两节点为 0，
  `torch_0` / `switch_0` 的 trigger 仍分别为 `torch0_trigger` / `switch0_trigger`；
  Java 写 trigger 文件不带换行也可恢复绑定。
- 用户实测全部通过：QS 10 档亮度与实际亮度变化、QS/锁屏快捷开关同步、熄屏电源长按
  同步、系统相机与 AGC 相机拍照闪光灯及录像补光正常、相机使用后 QS 手电筒仍可正常
  点亮关闭；未出现 SystemUI、Launcher 或相机崩溃。
- 构建说明：Xposed 模块拆分为 5 个源码文件并新增 2 个编译期 stub，因此
  `modules/common/build-lib.sh` 的 `build_xposed_module()` 改为编译全部
  `hook/*.java`，且只 dex 入口包目录下的 class；单文件模块等价兼容，stub 不进入
  APK。`javac` 汇总 note 对应 `FlashlightCore` 的 raw `Map.put` 与
  `FlashlightSystemUiHooks` 的 `AtomicReference<Object>` 转换，均有运行时类型检查
  或异常捕获，不影响功能与产物。
- 系统界面崩溃调查结论：崩溃栈为 `libminikin.so` 的 `Font::prepareFont` /
  `FontFamily::getClosestMatch` 空指针，非手电筒模块；崩溃启动实例中 zygote64 /
  SystemUI 挂载命名空间未见 `hybrid_mount` 的 `fontpatch` overlay，而 system_server /
  root shell 看到的是 `font-patch-*` 字体视图，同时 `/data/fonts/config/config.xml`
  指向空的 updatable 字体目录。重启后 SystemUI 正常看到 `fontpatch` overlay，崩溃
  不再出现；未修改字体模块和 `/data/fonts`。
- 文档同步：已更新根 `README.md` / `README.en.md`、`modules/README.md`、Xposed 与
  KernelSU 模块 README；已归档到 `docs/notes/pd2172f-flashlight/notes.md` 并更新
  `docs/notes/README.md` 索引；已清理任务临时目录。
