# PD2172F 屏下指纹、熄屏 AOD 与图标亮度修复

日期：2026-12-09 18:23 ~ 2026-12-28 18:42
状态：UDFPS 录入与解锁、熄屏图标/双击亮屏/AOD 行为及图标亮度调整均已实现并实机验证；DozeFix 的“Vector 禁用/卸载模块回退”经用户同意跳过实测。

本文合并同任务线原记录 `udfps-enroll`（屏下指纹录入与解锁修复，2026-12-09 ~ 12-18）、`aod-udfps`（熄屏指纹图标、双击亮屏与 AOD 行为修复，2026-12-23 ~ 12-27）与 `fod-brightness`（熄屏指纹图标亮度修复与调整，2026-12-27 ~ 12-28），按原始时间线排列；正文保留原文，仅统一标题层级并更新交叉链接。

---

## iQOO 9 Pro（PD2172F）GSI 屏下指纹录入与解锁修复

日期：2026-12-09 18:23 ~ 2026-12-18 22:37

目标读者：需要在其他 vivo/iQOO 机型或 GSI 上复刻 UDFPS 修复的人。
本文记录从根因定位到实机验证的完整链路，以及最终的交付形态。

状态：**录入与解锁均实机验证通过**（2026-12-09）；2026-12-10 刷入修正图标几何的
overlay 后，按图标中心即可正确触发传感器，全链闭环。

本文合并了早期两份工作记录（`fod-fix`：overlay 几何修复与 FOD 场景位排查；
`udfps-enroll`：cmd 32534 根因与交付）的最终结论。

---

### 1. 症状与目标

设备：iQOO 9 Pro（PD2172F，taro，vndk 32），crDroid 13.1 / Android 17 GSI，KernelSU root。

- 指纹录入必定卡住，59s 后 `ERROR_TIMEOUT`（code 3）。
- 无法用指纹解锁。
- `dumpsys fingerprint`：`Fps state` 正常，但 `prints count=0`；HAL 日志 `evSensor` 恒为 0。

目标：让录入能完成（count+1）、解锁成功，且不改 GSI system 分区、模块可装可卸。

---

### 2. 根因

问题由**两个独立缺陷**叠加，必须分别修复：

1. **framework/SystemUI 不识别屏下指纹**（图标不显示、不注册 UDFPS 触摸）——
   GSI 的 `config_udfps_sensor_props` 为空。修复见第 3 节（gsi-adapt overlay）。
2. **即使识别了也无法录入**——没人向 vivo HAL 发 cmd 32534，sensor 事件永远不产生。
   相关排查见第 4 节（FOD 场景位），修复见第 5 节（root daemon）。本节先讲 cmd 32534 的根因。

#### 2.1 framework 为何把空数组判成后置传感器

- `config_udfps_sensor_props` 为空 → `HidlFingerprintSensorConfig.mapHidlToAidlSensorConfiguration()`
  里 `isUdfps=false`、`config_is_powerbutton_fps=false` → `sensorType=TYPE_REAR(1)`。
- SystemUI `AuthController.handleAllFingerprintAuthenticatorsRegistered()` 用
  `props.isAnyUdfpsType()` 过滤；`REAR` 不在其中 → `mUdfpsProps=null` →
  不显示屏下指纹图标、不注册 UDFPS 触摸。
- A17 `framework.jar` dex 实测：数组非空即 `sensorType=3`（`TYPE_UDFPS_OPTICAL`）；
  数组须为 `[x,y,radius]` 长度 3 才 `setSensorLocation`，否则回落硬编码 `(540,1636,130)`。
- 原厂 RRO（`VivoFrameworksResRRO.apk` / `VivoResRRO.apk` /
  `FrameworksResTarget_Vendor.apk`）只补 `config_biometric_sensors=["0:2:15"]`、
  圆角/状态栏/图标等，**不含 UDFPS 几何**——所以从原厂 `vivo-res.apk` 取几何并做
  overlay 是唯一途径。

#### 2.2 cmd 32534：HAL sensor DOWN/UP 的唯一来源

GSI 没有原厂 `FingerprintUI`，而 vivo HAL 的 sensor DOWN/UP 依赖一条 HIDL 命令：

```
sendCommandWithBundle(32534, state, 0, "x y")
  → udfp so send_common_cmd
      → qfp_set_touch_info       → QfpService::updateCoordsCache（只更新坐标）
      → qfp_screen_event(state)  → QfpService::setFingerState
                                 → QfpTz::setFingerState → write(eventfd)
  → QfpTz::readEvent 命中 → 返回 DOWN/UP → 录入/认证线程推进
```

没人发 32534 → `readEvent` 永远等不到 sensor 事件 → 只收到 cancel → `evSensor` 恒 0 → 超时。

#### 关键判别：40000 不是主入口

早期误判 `40000 (CMD_ON_TOUCH)` 是触摸主入口。从运行中的 HAL 进程内存读虚表实测确认：

- `qfp_set_touch_info`（40000 调用）尾部走 `vptr+0x1e0` = `updateCoordsCache`，**不写 eventfd**。
- `qfp_screen_event`（32534 调用）走 `vptr+0x1d0` = `setFingerState`，**才写 eventfd**。

即 **32534 是唯一写 eventfd 的路径**，40000 只更新坐标缓存。

#### 静态分析踩坑

`libqfs2630_hal.so` 的 `.rela.dyn` 是 APS2 打包格式，静态解析器反复失败。
改用 `dd if=/proc/<pid>/mem` 读运行中虚表才拿到真实槽位。教训：遇到厂商自定义重定位格式，
直接读进程内存比死磕静态解析可靠。

---

### 3. 修复一：gsi-adapt overlay 让 SystemUI 识别 UDFPS

在 `tools/gsi-adapt` 增加 `fod` domain，把 `config_udfps_sensor_props` 写进
`dev.gsiadapt.pd2172f.apk`（静态 overlay，随 `product` 开机启用）。几何最终值
`[720, 2500, 127]` 来自实机 coverage 测定（见第 5 节），初版 `[720, 2684, 127]`
来自原厂 `vivo-res.apk` 的 `fingerprint_view_*`（A12/A15 固件交叉验证一致）：

| 资源 | 值（1080×2400 逻辑） |
| --- | --- |
| `fingerprint_view_x` | 445 |
| `fingerprint_view_y` | 1918 |
| `fingerprint_view_width` | 190 |
| `fingerprint_view_height` | 190 |

中心 `(540, 2013)`、半径 `95`；物理 1440×3200、`mScaleFactor=0.75` → 物理中心 `(720,2684)`。

实机验证（刷入初版 overlay）：
`cmd overlay lookup android android:array/config_udfps_sensor_props` → `[720,2684,127]`；
`dumpsys activity service com.android.systemui/.SystemUIService` →
`mSensorProps=(ID:0, Strength:2, Type:3)`、`fingerprintSensorLocation=Point(540,2013)`、
`udfpsBounds=Rect(445,1918-635,2108)` —— UDFPS 识别成功，图标与原厂一致。

#### 已知但不必修的差异

- AOSP 把 UDFPS 识别为 `TYPE_UDFPS_OPTICAL`（3），本机 HAL 是超声波
  （`udfp_qcom_qfs2630`，QBT）。`isOptical()` 只影响 illuminate/HBM 与动画，
  录入/解锁本身不受影响。
- `config_udfps_touch_detection_options` 沿用 GSI 默认，实测触摸判定正常。

---

### 4. 插曲：FOD 场景位系统（确认不是录入主因）

overlay 修好后录入仍 59s `ERROR_TIMEOUT`，排查发现 vivo 触控驱动有一套 FOD 场景位：

- 按压瞬间内核 dmesg：`sec_ts_read_event: FOD Detect` →
  `vts_report_event_down: KEY_FINGER_DETECT ... was ignored`。
- `/sys/devices/virtual/vts/vivo_ts/status/fingerprint` 原厂 SystemUI/指纹 app 会置 1，
  AOSP SystemUI 不懂这套机制，全机无进程持有，恒为 0 → 事件被驱动丢弃。

授权写 `status/fingerprint=1` 后按压：

- `KEY_FINGER_DETECT` 不再 ignored，内核出现 `[FP_KERN] fp_dispatch_event` +
  `fp_netlink_sendmsg ... success`，触控 FOD 事件经 netlink 成功发出。
- 但 HAL 的 qbt_fd 线程 `readEvent` 仍 `evSensor 0 evCancel 1`，无采集进度，仍超时。
- 结论：netlink 只是 UI 触摸反馈通道；采集真正需要 `/dev/qbt_fd` 的 sensor IRQ
  （`evSensor 1`），该路径未打通（内核/DT 层，`fp_gpio=-1`、`qbt_ipc` IRQ 恒 0）。
- 另试 `aoi_int_pin=1`，但该次按压落在物理 (688,2677)，超出 AOI y 上限 2599，
  未触发 FOD Detect，无法判断；已把两个节点写回 0 恢复现场。

kprobe 补充：按压时 `qbt_touch_report_event`=697、`qbt_gpio_isr`=0、
`qbt_fd_report_event`=0、`qbt_ioctl`=2（仅 107/108）；dtbo 里 `qcom_qfs2630`
只有 `gpio_irq`，没有 `intr2-gpio`/`finger-detect-gpio`（在 `status=disabled` 的
`qcom,qbt_handler` 上）。这条内核 qbt 通道没完整上报，但录入阻塞点在**上层 eventfd**，
只要能发出 32534 链路就能走通，因此不改 dtbo、不刷分区。

---

### 5. 修复二：root daemon 转触摸事件

#### 为什么不用 Xposed / 自包含 HIDL

- Xposed hook SystemUI 需重新验证 hook 点，且 SystemUI（system uid）读不了 `/dev/input`（0660 root:input）。
- 自包含复刻 HIDL proxy（`HwParcel` + `IHwBinder.transact`）在 Android 17 上反复踩坑：
  `HwRemoteBinder` 不实现 `android.os.IBinder`，4 参数 `HwParcel` transact 在 native 层抛
  `IllegalArgumentException`。放弃了去原厂 dex 依赖的尝试。

最可靠且唯一实测成功的路径：**root 下 `app_process` 读 input + 反射原厂 dex 的类**。

#### daemon 逻辑（AutoEnroll.java）

1. 反射加载原厂 `FingerprintUI` dex 的 `H1.c` proxy：
   - `H1.c.a()` 单例 = `sendCommandWithBundle` 代理。
   - `H1.c.b(int,long,long,String)` = 发命令。
2. 读 `/dev/input/event4`（`vivo_ts`）。注意：专用 `vivo_ts_fp` / `vivo_fp` 设备在这套固件上无事件。
3. 解 24 字节 `input_event`（小端，timeval 16 + type/code/value）：
   - `type=3(ABS)`，`code=0x35(X)`、`0x36(Y)`、`0x39(TRACKING_ID)`。
   - `TRACKING_ID != -1` = DOWN，`== -1` = UP。
4. DOWN/UP 时同进程反射调用
   `H1.c.b(32534, state, 0, "px py")`，坐标 = 原始值 / 7.68（物理 1440×3200）。
5. 过滤首帧 `(0,0)` 误触发（`x>0 && y>0`）；2026-12-18 起另加传感器区域与界面状态门控。
6. `seconds<=0` 时常驻，供 KernelSU `service.sh` 开机自启。

#### 触摸区域与状态门控（2026-12-18）

旧版 daemon 会转发主触摸屏上的所有单指按压，导致任意界面、任意位置的触摸都向 HAL 发
32534。新版改为只转发同时满足以下条件的触摸，其余静默忽略（不调 HAL、不写逐次日志）：

- 落点在运行时 `config_udfps_sensor_props` 的传感器圆内：启动时执行
  `cmd overlay lookup android android:array/config_udfps_sensor_props`，当前设备为
  `720 2500 127`（物理像素）；可用环境变量 `UDFPS_SENSOR_PROPS=x,y,r` 覆盖。
  几何读取失败时每 2s 重试，30 次后退出。
- 亮屏：`dumpsys power` 首行 `mWakefulness=Awake`。
- 且满足任一：
  - 锁屏：`dumpsys window` 的 `isKeyguardShowing=true`；
  - Settings 指纹录入前台：`mFocusedApp` 包名为 `com.android.settings`，类名含
    `FingerprintEnroll`（实测设备上同时有旧版 `FingerprintEnroll` 与
    `FingerprintEnrollmentV2Activity`）；
  - 指纹验证会话：`dumpsys biometric` 的 `CurrentSession` 非 null、未取消、
    `BiometricRequested: true`，且 `Eligible` 含 `modality 2` 的传感器 ID
    （当前设备指纹传感器为 `ID(0)`，人脸为 `ID(1008)` modality 8）；或
    `dumpsys fingerprint` 的 `Current operation` 为 `State: 2` 的
    `FingerprintAuthenticationClient`（Settings 已录入指纹的验证界面走此路径，
    `CurrentSession` 为 null，1.1.0 因此漏放行，1.1.1 补上）。
- 熄屏：`dumpsys pocket` 的 `isDeviceInPocket` 为 `false` 时转发；为 `true` 或读不到
  口袋状态时不转发。
- 录入发生在 Settings 中、不在锁屏，所以亮屏条件是“锁屏 || 录入界面 || 验证会话”，
  不能要求录入时也必须锁屏。
- 每个触摸在首帧有效坐标时判定一次；圆外按压不产生 DOWN，未发送 DOWN 的触摸不发送 UP；
  已发送 DOWN 的触摸滑出区域后仍补发 UP。
- 只在按压瞬间同步查询状态，不常驻轮询；单次按压增加约 0.2s 状态查询延迟。

主机侧临时测试类覆盖几何解析、圆边界、状态解析、取消/仅人脸/仅凭证会话拒绝、录入界面
匹配、指纹服务 `FingerprintAuthenticationClient` 运行态判定、熄屏口袋状态解析与
fail-closed 等 38 项，全部通过；模块离线构建通过。2026-12-18 已安装 1.1.0 到设备并
完成实机门控验证，随后补上 Settings 验证界面路径并以 1.1.1 实机验证通过，另用
Authenticator 的 BiometricPrompt 实机验证 `CurrentSession` 指纹会话路径，最后以 1.1.2
实机验证熄屏非口袋转发与口袋状态拦截（详见第 7 节）。

#### 原厂命令语义（实测）

- `extras=0` → `setFingerState(0)` → `read sensor 1 DOWN` → `Finger event 3`
- `extras=1` → `setFingerState(1)` → `read sensor 0 UP` → `Finger event 4`
- `enroll result -2/-3` 是正常中间态；连续几次后 `enroll result 1` + `commit result 0` 完成。
- `asp_detect 24 / aiq_score` 非零 = 采到真实图像。

---

### 6. ⚠️ 关键事实：原厂图标位置偏低（已在 gsi-adapt 修正）

按压**原厂图标中心无效**，须按图标上方。根因：原厂 `vivo-res.apk` 的图标几何
（中心物理 y≈2684）画得比**真实传感器位置**偏低，传感器有效区在物理 y≈2461~2616。

实测（HAL `printEnrollResult` 的 `c` = coverage 采集质量）：

| 落点物理 y | coverage | 结果 |
| --- | --- | --- |
| 2461 | 99 | 成功 |
| 2533 / 2540 | 96 / 91 | 成功 |
| 2616 | 76 | 成功 |
| 2656 / 2682 / 2699 | 35~43 | 失败 |

触控 AOI（`/sys/class/vts/vivo_ts/touch_aoi/aoi_set`）为 `414 2209 1026 2599`
@1440×3200，中心 y=2404，与实测高覆盖区吻合。

修复：`tools/gsi-adapt` 的 `config_udfps_sensor_props` y 由 2684 改为 **2500**
（AOI 中心 2404 与高覆盖区 2461~2540 折中），让 SystemUI 图标画到真实传感器上方。
模块本身不改图标，只按真实触摸坐标触发；任何复刻方案都要按实体传感器位置，不能假设图标中心。

2026-12-10 用修正后的 profile 全量构建线刷包（`dev/build-device.sh`）并刷入，
产物 overlay `aapt2 dump resources` 确认 `[720,2500,127]`；用户实机测试
**按图标中心即可正确触发传感器**，图标与传感器位置最终对齐。

---

### 7. 验证证据

录入（2026-12-09 23:03）：

```
QfpThreadEnroll::execute: enroll result 1
QfpThreadEnroll::execute: commit result 0
onEnroll: groupId: 0 fingerprintId: 16157473 progress: 0
onEnrollResult(fid=16157473, gid=0, rem=0)
BiometricLogger: Enrolled! Modality: fingerprint, latency: 43331
dumpsys fingerprint: count 0 -> 1
```

解锁（2026-12-09 23:05，同一 daemon，锁屏界面按一次指纹）：

```
KeyguardUnlock: surfaceBehindEntryAnimator#onAnimationEnd
WindowManagerShell: reason= keyguard unlocked.
Bubbles: handleKeyguardOrDreamChange keyguardShowing=false
NearbySharing: Screen is unlocked
```

#### 触摸门控实机验证（2026-12-18，1.1.0）

- 安装：`ksud module install` 后重启，active 模块为 `1.1.0 / versionCode 2`；
  `autoenroll.jar`、`fpui.dex`、`service.sh` 摘要与构建 zip 一致；daemon PID 正常，
  日志输出 `sensor center=(720,2500) radius=127 px` 与 `LISTENING forever...`。
- 锁屏亮屏：传感器内物理触摸被转发（日志 #1~#8）并成功解锁；锁屏下用 `sendevent`
  注入区域外坐标 `raw=(2000,4000)`，日志无对应 DOWN/UP。
- 普通应用（Launcher 前台）：`sendevent` 注入传感器内坐标 `raw=(5530,19200)`
  （物理 `720,2500`），日志不增长，daemon 未调用 HAL。
- Settings 指纹录入界面（`FingerprintEnrollEnrolling` 前台）：注入区域外坐标
  `raw=(1000,22000)` 日志不增长；注入传感器内坐标 `raw=(5530,19200)` 新增
  DOWN/UP #9，发送 `32534 extras=0/1 bundle="720 2500" rc=0`。退出后
  `dumpsys fingerprint` 仍为 `count=2`、`Fps state: 0`，未完成新指纹录入。
- 休眠熄屏：`KEYCODE_SLEEP` 后注入传感器内坐标，日志保持 40 行不增长。
- 主机侧解析/判定测试 30 项与离线构建通过。

#### Settings 指纹验证修复与验证（2026-12-18，1.1.1）

- 1.1.0 实机反馈：Settings 已录入指纹的验证界面按压传感器无反应。检查发现该界面
  `dumpsys biometric` 为 `CurrentSession: null`，而 `dumpsys fingerprint` 为
  `Current operation: {[20] ...FingerprintAuthenticationClient, ...}, State: 2`、
  `Fps state: 4`。
- 修复：`AutoEnroll.java` 增加 `dumpsys fingerprint` 的 `Current operation` 解析，
  仅认 `FingerprintAuthenticationClient` 且 `State: 2`；版本 `1.1.1 / versionCode 3`。
- 安装 1.1.1 并重启，active 模块为 `1.1.1 / versionCode 3`，daemon PID 3369 正常；
  进入 Settings 指纹验证界面确认 `FingerprintAuthenticationClient State: 2`。用户按压传感器
  后验证成功，`dumpsys fingerprint` 记录
  `authEndedFor(... requestId=3, wasSuccessful=true)`，daemon 日志 #6~#10 为本次
  验证期间的转发。
- 验证结束后 `Fps state: 0`、`Current operation: null`；在 Settings 页面注入传感器内
  坐标 `raw=(5530,19200)`，日志保持 56 行不增长。指纹数量仍为 `count=2`。
- 应用内 BiometricPrompt 验证（Authenticator `PrivacyScreenLockActivity`）：前台
  `mCurrentFocus=Window{... BiometricPrompt}`，`dumpsys biometric` 为
  `CurrentSession: State: 3, ..., BiometricRequested: true, ..., Eligible:{0 }, ...`；
  区域外注入 `raw=(1000,22000)` 日志保持 248 行不增长。用户物理按压传感器后验证成功，
  daemon 日志新增 #62（`raw=(5620,19159) px=(732,2495)`，发送
  `32534 extras=0/1 rc=0`），`dumpsys fingerprint` 记录
  `authEndedFor(... requestId=6, wasSuccessful=true)`，弹框关闭、`CurrentSession: null`、
  `Fps state: 0`。随后在普通页面注入传感器内坐标 `raw=(5530,19200)`，日志保持 252 行
  不增长；指纹数量仍为 `count=2`。

#### 熄屏非口袋转发验证（2026-12-18，1.1.2）

- 需求：熄屏且未处于口袋检测状态时也转发，支持熄屏直接按压指纹解锁；口袋检测
  激活时仍不转发。
- 修复：`AutoEnroll.java` 在 `SCREEN=0` 分支查询 `dumpsys pocket`，解析
  `"isDeviceInPocket"`；`false` 放行，`true` 或解析失败不放行。版本
  `1.1.2 / versionCode 4`；主机侧判定测试扩展到 38 项，全部通过。
- 安装 1.1.2 并重启，active 模块为 `1.1.2 / versionCode 4`，daemon PID 3384 正常。
- 熄屏非口袋（`mWakefulness=Asleep`、`isDeviceInPocket=false`）：区域外注入
  `raw=(1000,22000)` 日志保持 16 行不增长；传感器内注入 `raw=(5530,19200)` 新增
  DOWN/UP #4，发送 `32534 extras=0/1 bundle="720 2500" rc=0`。
- 熄屏口袋状态（`isDeviceInPocket=true`、`proximityState=1`）：传感器内注入同一坐标，
  日志保持 20 行不增长。
- 移开遮挡、恢复 `isDeviceInPocket=false` 后，用户熄屏按压传感器直接解锁成功，
  `isKeyguardShowing=false`、`authEndedFor(... requestId=16, wasSuccessful=true)`，
  指纹数量仍为 `count=2`。

---

### 8. 交付形态

模块：`modules/kernelsu/pd2172f-udfps/`（KernelSU 模块，非 Xposed）。

- `module.prop` / `service.sh`：开机自启 daemon（含 HAL 未就绪时 60×2s 重试）；
  supervisor 在 daemon 异常退出后记录 `crash.log` 并自动重启，状态写到
  `module.prop` 的 `description` 开头（`[running, PID N]` / `[stopped, ...]` /
  `restarted xN`），KernelSU Manager 可直接看到。
- `daemon/AutoEnroll.java`：DOWN 事件在 `SYN_REPORT` 帧末发送，避免坐标错位；
  只转发传感器圆内且处于亮屏锁屏 / Settings 指纹录入 / 指纹验证会话，或熄屏且
  未处于口袋检测状态时的触摸。
- `build.sh`：编译 daemon + 从 `resources/udfps-fix/` 取 `fpui.dex` + 产出可安装 zip。
- `dex/fpui.dex`：固件派生，**不入库**；由 `dev/prepare-inputs.sh` 从 release
  `build-inputs` 下载（锁定底包 `PD2172F_EX_A_15.3.19.0.W30.V000L1`），构建全程离线。
- `README.md`：安装 / 验证 / 回滚 / 传感器位置说明。

**不接入主构建流程**：模块独立构建、刷机后手动安装（KernelSU Manager 或复制到模块目录），
跨 GSI 升级存活。

---

### 9. 能否集成进 GSI system 分区

技术上可行，但**不建议**，保持 KernelSU 模块形态。

能集成：daemon 是纯 Java（`app_process` + dex），不依赖 KernelSU 内核 hook。
集成等价于把 dex 放进 system + 加 init rc 开机启动 + 补 SELinux allow 规则，
需 avb 自签 + 重打包 system（仓库已具备这套能力）。

不建议的理由：

1. **SELinux**：当前能读 `/dev/input` 靠 `su` 的 root + permissive 上下文。
   实测设备 `getenforce=Enforcing`、`/dev/input/event4` 是 `u:object_r:input_device:s0`、
   `app_process64` 是 `zygote_exec`。集成后无 `su`，`app_process` 读 `input_device`
   会被拒绝，必须改 sepolicy（新增域 + allow 规则），比模块复杂得多。
2. **原厂 dex 与 GSI 通用性矛盾**：`fpui.dex`（1.7MB、vivo `H1.c` 混淆类）是固件派生文件，
   塞进 system 会让 GSI 绑死 PD2172F，且固件升级后混淆类名变化需重打包 system。
3. **升级成本**：GSI 高频更新，每次都要重注入 dex + sepolicy + init rc 并重签；
   模块则跨 GSI 升级存活。
4. **可卸性**：模块随时禁用/删除、不改分区；集成回滚须重刷 system。

仅当要求"无 root、开机即用、面向不懂模块的用户"时才值得集成，且应做成
GSI 构建流程里的可选 `--tool` 回调（类似 `gsi-adapt`）自动注入 dex + sepolicy + init rc。
当前版本不采用。

### 10. 约束与风险

- 依赖原厂 `fpui.dex` 内部混淆类名 `H1.c`，固件大版本更新后需重新提取并核对。
- daemon 需 root 读 input 设备；机型/内核不同需改 `AutoEnroll.java` 中的设备路径。
- daemon 由 supervisor 监管，异常退出会自动重启并写入 `crash.log`（上限 4 KiB）；
  描述里的 `restarted xN` 持续增长时应检查该日志。
- `daemon.pid` 跨重启保留，启动判断必须校验 `/proc/<pid>/cmdline` 而不是只看 PID，
  否则重启后 PID 被复用会让整次开机跳过 daemon。
- 门控依赖 `dumpsys power` / `window` / `biometric` / `fingerprint` 的输出格式；
  传感器几何读取失败时 daemon 会重试后退出，指纹会话解析失败按不放行处理。
- 不写任何分区、不改系统文件，仅运行时读 input + 调 HAL。

---

## 熄屏指纹图标、双击亮屏与 AOD 行为修复

日期：2026-12-23 ~ 2026-12-27 21:37
状态：已完成（overlay + Xposed DozeFix 0.1.0 + KernelSU pd2172f-udfps 1.2.0 已实现、实机验证并归档；核心场景全部通过，仅“Vector 禁用/卸载模块回退”经用户同意跳过实测）

### 目标

在 crDroid 13.1 GSI（Android 17，PD2172F）上达到接近原厂的熄屏体验：

1. 双击亮屏可用。
2. 不启用“屏幕常亮 / Always show time and info”时，熄屏也能在设备移动或抬起后短暂显示指纹图标。
3. 长时间静默后完全黑屏。
4. 启用“屏幕常亮 / Advance AOD”时，也只在熄屏后设备抬起或移动触发时短暂显示，长时间静默后完全黑屏；未启用该设置时指纹图标仍可单独可见。
5. 口袋遮挡时禁止误显示或误触发，保留现有口袋门控可用性。
6. 保留已清理后的原厂相机移除基线；不回退显示颜色模式、相机枚举、restore 触发器。

### 当前基线与约束

- 当前 HEAD 为 `ec05d4b docs(agents): add image-baked fix option to priority`，工作区干净。
- 原厂相机移植方向已放弃并归档清理。
- 未经明确同意：不刷分区、不清 userdata、不 `fastboot -w`、不重启到 bootloader/Recovery、不写设备设置或节点。
- 涉及设置修改、daemon 扩展、overlay 改动、HIDL/sysfs 写入测试或刷机前先取得用户同意。
- 复用 `common/` 与既有 helper；旧行为不拆，新行为旁加；兼容旧版更新器与旧布局。

### 当前现象（用户反馈）

- 熄屏后、进入深度睡眠前，盲按指纹传感器位置可触发解锁（现有 UDFPS daemon 转发触摸）。
- 开启系统设置“屏幕常亮”后，熄屏后始终显示时间和指纹图标，也能双击亮屏，但长时间静默不会自动隐藏。
- 期望不启用 AOD 时也能在移动/抬起后显示指纹图标，静默后彻底黑屏，并保持口袋检测可用。

### 已确认证据（只读）

#### Framework / SystemUI Doze 与熄屏指纹

- Android 17 设备上 aconfig flag `biometrics_integration/android.hardware.biometrics.screen_off_unlock_udfps=true`、`systemui/com.android.systemui.disable_screen_off_low_light_behavior=true`、`media_solutions/com.android.media.flags.enable_screen_off_scanning=true`；`aflags list` 未发现 AOD inactivity 相关 flag。
- `screenOffUdfpsEnabled(user)` 需要同时满足：`config_screen_off_udfps_enabled=true`、`Flags.screenOffUnlockUdfps()` 为真、secure 设置 `screen_off_udfps_enabled != 0`。
- 设备当前 `config_screen_off_udfps_enabled=false`、`config_screen_off_udfps_default_on=false`，secure 设置 `screen_off_udfps_enabled` 未设置；因此单独打开 aconfig flag 不够。
- `DozeServiceHost.listenForScreenOffFingerprintPulseEvents()` / `startCollectingScreenOffFingerprintPulseEvents()` 条件：UDFPS 传感器存在 + `screenOffUdfpsEnabled` +（`!alwaysOnEnabled` 或省电模式）。满足时监听 `DeviceEntryFingerprintAuthInteractor.getFingerprintHelp()`：前两次 help 请求 `PULSE_REASON_FINGERPRINT_PULSE_SHOW_AUTH_UI`，第 3 次起请求 `PULSE_REASON_FINGERPRINT_PULSE_SHOW_FULL_UI`。
- `DozeTriggers.onSensor()` 的 UDFPS long-press 分支：可 pulse 状态设置 `mAodInterruptRunnable`，屏幕点亮后调用 `mAuthController.onAodInterrupt((int) screenX, (int) screenY, rawValues[3], rawValues[4])`。普通 TriggerSensor 只保证 `values[0]`/`[1]`，接入 long-press 前必须确认事件至少有 5 个值，否则越界。
- `UdfpsController.onAodInterrupt()` 在 `isScreenOffUnlockEnabled() || mScreenOn` 时立即执行指纹触摸注入。
- `DozeMachine.State` 屏幕状态：`DOZE`、`DOZE_AOD_PAUSED`、`DOZE_SUSPEND_TRIGGERS` 为 `STATE_OFF`；`DOZE_AOD`、`DOZE_AOD_PAUSING` 为 `STATE_DOZE_SUSPEND`；`DOZE_PULSING`、`DOZE_PULSING_WITHOUT_UI`、`DOZE_PULSING_AUTH_UI`、`DOZE_PULSING_BRIGHT` 为 `STATE_ON`。
- `DozeUi.pulseWhileDozing()` 映射：`UDFPS_LONG_PRESS`、`QUICK_PICKUP` -> `DOZE_PULSING_WITHOUT_UI`；`FINGERPRINT_PULSE_SHOW_AUTH_UI` -> `DOZE_PULSING_AUTH_UI`；`WAKE_REACH` -> `DOZE_PULSING_BRIGHT`；其他 -> `DOZE_PULSING`。
- `DozeTriggers.requestPulse()` 在 `DOZE_PULSING_WITHOUT_UI`/`DOZE_PULSING_AUTH_UI` 下：`PULSE_REASON_FINGERPRINT_PULSE_SHOW_AUTH_UI` 转 `DOZE_PULSING_AUTH_UI`，其他 reason 转 `DOZE_PULSING`；sig motion 走最终 `else`，经 proximity 检查后仅 `mDozeHost.extendPulse(pulseReason)`，不会发起新 pulse。
- `DozeSensors` 关键条件：
  - sig motion 触发器无 setting 依赖，`requiresAod=false`。
  - pickup 硬编码 `TYPE_PICK_UP_GESTURE`（type 25），设备无此传感器。
  - quickPickup 要求 `quickPickUpConfigured()` = 已录入 UDFPS 且 `quickPickupEnabled`；`quickPickupEnabled` 依赖 `DOZE_QUICK_PICKUP_GESTURE` 默认开 + `config_quickPickupSensorType` 非空 + `pickupGestureEnabled` + `!alwaysOnEnabled`。
  - `pickupGestureEnabled` 需要 `DOZE_PICK_UP_GESTURE` 且 `config_dozePulsePickup=true`。
  - UDFPS long-press 的 `requiresAod = !screenOffUdfpsEnabled`；`udfpsLongPressConfigured()` 需已录入 UDFPS 且（`alwaysOnEnabled || screenOffUdfpsEnabled`），按传感器 `getStringType()` 匹配 `config_dozeUdfpsLongPressSensorType`。
  - `AmbientDisplayConfiguration.enabled(user)` 由 pulseOnNotification、longPress、alwaysOn、edgeLight、ambientTicker、wakeLockScreen、wakeDisplay、pickup、tilt、handwave、pocket、tap、doubleTap、quickPickup、screenOffUdfps 任一为真决定；当前设置下 `doze_enabled=0`，仅设置 `doze.pulse.sigmotion=true` 不会注册任何 Doze 传感器。
- `DozeParameters` 的 sigmotion、pulse 时长、proximity 开关由 `SystemProperties` 读取，不是 `TunerService` 或 secure 设置。
- 设备当前 `dumpsys` 值：`getAlwaysOn=false`、`getPulseDuration=6730`、`getPulseOnSigMotion=false`、`getProxCheckBeforePulse=true`、`getPickupVibrationThreshold=2000`、`isQuickPickupEnabled=false`、`pickupSensor=null`。
- 设备当前设置：`doze_always_on=0`、`doze_enabled=0`、`doze_pick_up_gesture=0`、`doze_handwave_gesture=0`、`doze_tilt_gesture=0`、`doze_on_charge=0`、`double_tap_to_wake=1`、`wake_gesture_enabled=1`、`raise_to_wake_gesture=0`、`ambient_pulse_enabled=1`、`lockscreen_pulse_enabled=0`、`double_tap_sleep_lockscreen=1`；`doze_pulse_on_double_tap=null`、`doze_tap_gesture=null`、`doze_pocket_gesture=0`、`doze_always_on_auto_mode=0`、`doze_always_on_wallpaper_enabled=0`；`doze_quick_pickup_gesture=null`、`doze_pulse_on_pick_up=null`；`notification_light_pulse=1` 在 system 设置，global 中 `ambient_enabled=1`、`ambient_tilt_to_wake=1`、`ambient_touch_to_wake=1`。
- 设备当前 framework 资源：`config_dozeEnabled=true`、`config_dozeAlwaysOnDisplayAvailable=true`、`config_dozeAlwaysOnEnabled=false`、`config_dozePickupGestureEnabled=true`、`config_dozeDoubleTapGestureEnabled=true`、`config_dozeTapGestureEnabled=true`、`config_dozePulsePickup=false`、`config_dozePulseProximity=false`、`config_dozePulseTilt=false`、`config_dozeSupportsAodInactivityDetection=false`、`config_dozeWakeLockScreenSensorAvailable=false`、`config_supportDoubleTapWake=false`、`config_supportDoubleTapSleep=false`、`config_screen_off_udfps_enabled=false`、`config_screen_off_udfps_default_on=false`、`config_displayBlanksAfterDoze=false`、`config_dozeAfterScreenOffByDefault=false`、`config_dozeComponent=com.android.systemui/com.android.systemui.doze.DozeService`、`config_dozeDoubleTapSensorType=""`、`config_dozeTapSensorType=""`、`config_dozeLongPressSensorType=""`、`config_dozeUdfpsLongPressSensorType=""`、`config_quickPickupSensorType=""`、`config_udfps_sensor_props=[720,2500,127]`、`config_pulseOnNotificationsAvailable=true`、`config_deviceHaveWakeUpProximity=false`、`config_suspendWhenScreenOffDueToProximity=false`、`config_screenBrightnessDoze=1`。
- 设备当前 SystemUI 资源：`doze_display_state_supported=false`、`doze_double_tap_proximity_check=false`、`doze_double_tap_reports_touch_coordinates=false`、`doze_long_press_proximity_check=false`、`doze_long_press_uses_prox=true`、`doze_proximity_check_before_pulse=true`、`doze_proximity_sensor_supported=true`、`doze_pulse_on_significant_motion=false`、`doze_selectively_register_prox=false`、`doze_single_tap_uses_prox=true`、`doze_suspend_display_state_supported=false`、`config_udfpsFrameworkDimming=false`、`config_udfpsColor=#ffffffff`、`doze_pulse_duration_in=130`、`doze_pulse_duration_out=600`、`doze_pulse_duration_visible=6000`、`doze_pickup_vibration_threshold=2000`、`doze_brightness_sensor_type=""`、`proximity_sensor_type=""`。
- 已启用 overlay 来源：`FrameworksResTarget_Vendor.apk`（`android.overlay.target`）把 `config_dozeAlwaysOnDisplayAvailable=true`、`config_dozeAlwaysOnEnabled=false`；`framework-res__crdroid_gsi__auto_generated_rro_product.apk` 映射 `config_dozeComponent`、`config_dozeSupportsAodWallpaper` 等；`me.phh.treble.overlay.misc.aod_systemui` 与 `me.phh.treble.overlay.systemui.falselocks` 当前未启用；`gsi_overlay_systemui.apk` 只改 `status_bar_header_height_keyguard`；其余 RRO 不涉及关键 doze 项。
- 设备 SystemUI 实际构建（2026-12-02，versionName 17）不含 crDroid 17.0 上游新增的 AOD inactivity detection 资源或代码；`config_dozeSupportsAodInactivityDetection=false`，不能只靠 overlay 开启 AOD 静默检测。
- `DozeServiceHost` 现有 `firePowerSaveChanged()`、`startDozing()`、`stopDozing()` 会启动/停止熄屏指纹 help 监听。
- `PulsingGestureListener` 仅在 `statusBarStateController.isDozing` 且屏幕仍 ON / 过渡到 AOD 时处理触摸单击/双击唤醒：双击要求 `(doubleTapEnabled || singleTapEnabled || doubleTapEnabledNative)` 且 `!falsingManager.isProximityNear`、`!isFalseDoubleTap`；`doubleTapEnabledNative` 来自 `double_tap_to_wake` setting。真正 AOD 显示状态下唤醒由 `DozeSensors` 按 `config_dozeDoubleTapSensorType`/`config_dozeTapSensorType` 处理，目前两资源均为空。
- `DozeMachine.State.screenState()` 映射：`DOZE`/`DOZE_AOD_PAUSED`/`DOZE_SUSPEND_TRIGGERS` -> `STATE_OFF`，`DOZE_AOD`/`DOZE_AOD_PAUSING` -> `STATE_DOZE_SUSPEND`，`DOZE_PULSING`/`DOZE_PULSING_WITHOUT_UI`/`DOZE_PULSING_AUTH_UI`/`DOZE_PULSING_BRIGHT` -> `STATE_ON`；`canPulse()` 包含 `DOZE`、`DOZE_AOD`、`DOZE_AOD_PAUSED`、`DOZE_AOD_PAUSING`、`DOZE_AOD_DOCKED`、`DOZE_AOD_MINMODE`。SystemUI 资源 `doze_display_state_supported=false`、`doze_suspend_display_state_supported=false` 目前只看到 `DozeParameters` 的 getter，未找到消费点；AOD 开启时双击可用大概率是屏幕处于可触控的 dozing 状态，待实机确认。
- `DozeTriggers.TriggerReceiver` 接收 `com.android.systemui.doze.pulse` 广播，调用 `requestPulse(PULSE_REASON_INTENT, false, null)`；该广播由 `BroadcastDispatcher` 注册，代码未见权限校验，shell/root 广播是否可达待实机验证。
- `DozeTriggers.requestPulse()` 先在 `DOZE_PULSING_WITHOUT_UI`/`DOZE_PULSING_AUTH_UI` 下按 reason 转 `DOZE_PULSING_AUTH_UI`/`DOZE_PULSING`，再经 `canPulse` 与 `proximityCheckThenCall`（缓存 prox 或 500ms 检查，近距丢弃）后才 `mMachine.requestPulse(reason)`；`proximityCheckThenCall` 在 `getProxCheckBeforePulse=true`（当前值）且触发源标记 `performedProxCheck=false` 时会做有效距离门控。
- `DozeSensors` 的 quickPickup 触发源参数为 `requiresProx=false`、`performsProxCheck=true`（`DozeTriggers` 将其视为已做 proximity 检查而不再复检），pocket 门控不能只依赖框架 proximity 路径；`TriggerSensor.enabledBySetting()` 仍要求 `AmbientDisplayConfiguration.enabled(user)` 为真。
- `PowerManagerService` 仅在 `config_supportDoubleTapWake=true` 时读取 `double_tap_to_wake` 并调用 `nativeSetPowerMode(Mode.DOUBLE_TAP_TO_WAKE, enabled)`；当前 `config_supportDoubleTapWake=false`，设备 `dumpsys power` 显示 `mDoubleTapWakeEnabled=false`、`mDozeAfterScreenOff=true`、`mStayOn=true`、`mStayOnWhilePluggedInSetting=7`、`mScreenOffTimeoutSetting=30000`、`mUseNormalBrightnessForDoze=false`。

#### 传感器

- 设备传感器：`sns_smd`（type 17 significant_motion，wakeup）、`sns_tilt`（type 22 tilt_detector，wakeup）、`raiseup`（vivo type 66538，string `android.sensor.raiseup_detect`，wakeup）、`smartprox`（type 66554）、`lit_up`（type 66544）、`PROX_1`（type 8 wakeup）；无 type 25 pickup sensor。
- `dumpsys sensorservice` 显示 `sns_smd`、`sns_tilt` 等已有 active-count；SystemUI 是否订阅、以及订阅对功耗/触发的影响待确认。
- 设备已有 `screen_off_unlock_udfps=true`，但未发现 AOD inactivity 相关 aconfig flag；`dumpsys aconfig` 服务不存在。
- `DozeSensors` 中 `quickPickUpConfigured()` = `mOpticalUdfpsEnrolled && mConfig.quickPickupSensorEnabled(user)`；`quickPickupSensorEnabled` 依赖 `DOZE_QUICK_PICKUP_GESTURE` 默认开、`config_quickPickupSensorType` 非空、`pickupGestureEnabled` 与 `!alwaysOnEnabled`；`pickupGestureEnabled` 需 `DOZE_PICK_UP_GESTURE != 0` 且 `config_dozePulsePickup=true`。
- `udfpsLongPressConfigured()` = `mUdfpsEnrolled && (alwaysOnEnabled || screenOffUdfpsEnabled)`，按 `config_dozeUdfpsLongPressSensorType` 与 `sensor.getStringType()` 匹配；`requiresAod = !screenOffUdfpsEnabled`。设备 `config_dozeUdfpsLongPressSensorType=""`，需要配置可用传感器字符串（`vivo_ts_fp`/`vivo_fp` 是 input device，不是 sensor；候选 vendor sensor string 待确认）。
- `DozeParameters.getPulseOnSigMotion()` 使用 `SystemProperties.getBoolean("doze.pulse.sigmotion", R.bool.doze_pulse_on_significant_motion)`；但 `DozeTriggers.onSensor()` 对 sigmotion 走最终 `else` 分支，只调用 `mDozeHost.extendPulse(pulseReason)`（延长已有 pulse，不会从黑屏发起新 pulse），因此 `doze.pulse.sigmotion=true` 不能单独实现“抬起/移动后亮屏”。
- `DozeTriggers.onSensor()` 中可发起新 pulse 的路径：`PULSE_REASON_INTENT`（广播）、`REASON_SENSOR_NOTIFICATION`（`pulseOnNotificationEnabled` 且需 `doze_enabled=1` 等）、`PULSE_REASON_SENSOR_LONG_PRESS`、`REASON_SENSOR_QUICK_PICKUP`（`isWakeDisplayEvent` 为真时）、`REASON_SENSOR_UDFPS_LONG_PRESS`（经 `isUdfpsLongPress` 分支，要求 `rawValues` 至少 5 个值并进入 `doze` 可脉冲状态）。

#### 触摸驱动、手势与 vendor 节点

- 触摸 IC 为 `gt9897`（I2C 2-005d，compatible `goodix,gt9897`，`OF_NAME=gt9916`），驱动走 goodix/gt9897 路径。
- 手势实际由 vivo 专用内核模块 `vivo_ts`（`vivo_ts.ko`，未 strip，含完整符号与字符串）实现。
- `vivo_ts.ko` 关键符号：`vts_update_dclick_point`、`vts_phone_state_get_when_dclick`、`vts_suspend_resume`、`vts_lcm_state_callback`、`vts_lcm_state_process`、`vts_drm_event_notif_callback`、`vts_state_change_handler`、`vts_state_sync_handler`、`vts_policy_on_state_changed`、`vts_gesture_switch_count_collect`、`vts_update_gesture_enter_time`、`vts_report_phone_state_when_lcd_off`、`vts_update_enter_time_when_lcd_on`、`vts_resume_to_touch`、`vts_incell_init`、`vts_classdev_register`、`vts_node_sysfs_add`；模块包含 `goodix_ts_suspend_V2`、`goodix_ts_resume_V2`、`bbk_goodix_enter_gesture_V2`、`bbk_goodix_set_gesture`、`bbk_goodix_set_doze_state`、`bbk_goodix_set_finger_mode`、`bbk_goodix_set_screen_clock_region`、`bbk_goodix_long_press_enable`、`gsx_gesture_V2_ist`、`goodix_gsx_gesture_V2_init`、`goodix_set_i2c_doze_mode_V2` 等。
- 字符串包含 `Gesture : Double Click.`、`Double Click key event`、`VTS_EVENT_GESTURE_DOUBLE_CLICK`、`VTS_EVENT_GESTURE_SCREEN_CLOCK_DCLICK`、`KEY_SCREEN_CLOCK_DCLICK`、`enter gesture mode`、`suspend with gesture`、`enable dclick faild`、`need enable dclick`、`screen dclick wakeup has enabled, skip screen area cmd`、`set doze state FAILED`、`KEY_WAKEUP`、`KEY_FINGER_DOUBLE_DETECT`、`KEY_SCREEN_CLOCK_DCLICK`。
- `vts_gesture_show/store` 通过 `__vts_state_set(..., 4, value, 1)` 设置状态 id 4 并触发状态回调/notifier；存在 `vts_notifier_chain_register` / `vts_notifier_call_chain` / `vts_state_set` / `vts_state_broadcast`。
- `vts_update_dclick_point` 写设备结构 `0xb60`/`0xb64`，并把 `0xb68` 置 1；`vts_phone_state_get_when_dclick` 返回 0；`touchscreen_screen_clock_support_show/store` 与 `touchscreen_screen_clock_point_show` 使用设备结构 `0xb50`、`0xb38`/`0xb3c`/`0xb48`；`/sys/touchscreen/screen_clock_support` 当前为 1。
- `vts_lcm_state_process` 当前按 `device+0x78` 维护 0–4 状态，接收事件参数 1/2/16 并经 notifier 回调链；反汇编尚在还原状态表与事件编号（`ann_lcm.s`、`ann_state_core.s`、`ann_goodix.s` 已加注记）。
- root 下 vivo_ts 节点值：`status/gesture=0`、`status/lcd_on=1`、`status/proximity=1`、`status/screen_clock_support=1`、`status/fingerprint=0`、`status/finger_up=0`、`status/fingerunlock=0`、`status/faceprint=0`、`status/idle=0`、`status/rotation=1`、`status/virtual_key=0`、`status/virt_prox_enable=0`；`properties/support_singletap=0`、`properties/long_press=1`、`properties/policy=0`、`properties/type=0`、`properties/vendor=0`、`properties/virt_prox=0`、`properties/display_x=1440`、`properties/display_y=3200`、`properties/dimension_x=11059`、`properties/dimension_y=24576`、`properties/ic=72`、`properties/lcmid=32`。
- `/sys/devices/virtual/vts/vivo_ts/` 节点包括 `add_incell_panel`、`apk_test`、`card_region`、`ddr_timeout`、`factory_key`、`firmware*`、`gesture_points`、`ic_ops/{game_state,high_rate,idle_time}`、`lpm_timeout`、`points_inject`、`power`、`report_flags`、`rom`、`sched_flags`、`sensor_test`、`simulator_file`、`special_calibration_status`、`threshold`、`touch_aoi`、`touch_area`、`touch_edge_area`、`touch_ic_mode`、`ts_data_info`、`version`、`status/`、`properties/`；`gesture_points` 读取返回 `Device or resource busy`。
- `bbk_goodix_set_doze_state` 只调用内部 `goodix_modules_V2` 的 doze 状态函数并返回，未发现 sysfs 节点路径。
- `/dev/input/event4`（vivo_ts）具备 `KEY_WAKEUP`、`BTN_TOUCH`、`ABS_MT_*`，无显式 gesture 事件；input props 为 `INPUT_PROP_DIRECT`；另有 `vivo_ts_fp`（event5）、`vivo_fp`（event6）、`qbt_key_input`（event3）。
- `/sys/touchscreen/` 当前存在 `app_name`、`at_sensor_test`、`cali_support`、`cali_twice_support`、`edge_version`、`erd_grip`、`factory_key`、`firmware_module_id`、`firmware_version`、`game_para_adjust`、`gesture_point`、`gesture_time_stamp`、`imei_ctl`、`imei_write_support`、`screen_clock_point`、`screen_clock_support`、`sensor_rx_tx`、`touchpanel_devices`、`tp_count`、`ts_log_switch`、`ts_super_node`。
- `/sys/touchscreen/` 缺少 `dclick_switch`、`dclick_proximity_switch`、`dclick_lcd_state`、`dclick_simulate_switch`、`gesture_switch`、`gesture_switch_export`、`swipe_switch`、`finger_gesture_switch`、`edge_suppress_switch`、`touch_ic_mode` 等节点；对缺失路径访问预计返回 `-ENOENT`。
- `/vendor/etc/init/hw/init.at.rc` 与 `init.at.dl.rc` 启动段仍对大量缺失的 `/sys/touchscreen/*` 节点执行 chown/chmod；`/vendor/etc/init/vts_app.rc` 只给部分实际存在节点配置属主，并只注册 `touchupdate`、`touchaddpanel`、`touchtest`、`touchrecord`、`touch_property-set` 服务。
- `/vendor/bin/vts_app` 为 stripped ARM64 可执行文件，用于读写/导出 `status/gesture`、`lcd_on`、`gesture_points` 等状态及固件/触控测试操作；当前非常驻，`ps` 仅见 `bbkts` 服务和 `vtsthread0` 内核线程。
- 设备无 vivo 触控应用包；`/vendor`、`/system`、`/product`、`/system_ext`、`/odm` 中未发现调用 `IBbkts` 的消费方。
- `vendor.vivo.hardware.bbkts@1.0-service` 正常运行；`lshal` 可见 `vendor.vivo.hardware.bbkts@1.0::IBbkts/default`；进程 maps 含 `/vendor/lib64/hw/bbktouchscreen.default.so`、`/vendor/lib64/hw/vendor.vivo.hardware.bbkts@1.0-impl.so`、`/vendor/lib64/vendor.vivo.hardware.bbkts@1.0.so`。
- `vendor.vivo.hardware.bbkts@1.0-impl.so` 导出 `getBbktsDevice`、`vts_sys_file_read`、`touchscreen_sys_file_read`、`Bbkts::dclick_enable`、`Bbkts::dclick_switch`、`Bbkts::lcd_state_set`、`Bbkts::gesture_switch`、`Bbkts::gesture_switch_export`、`Bbkts::gesture_sign_switch`、`Bbkts::gesture_letter_switch`、`Bbkts::dclick_simulate_switch`、`Bbkts::swipe_wakeup_switch`、`Bbkts::FingerGestureSwitch`、`Bbkts::touchScreenSysFileRead/Write` 等。
- `bbktouchscreen.default.so` 导出 `touchscreen_dclick_switch`、`touchscreen_dclick_enable`、`touchscreen_dclick_simulate_switch`、`touchscreen_lcd_state_set`、`touchscreen_gesture_switch`、`touchscreen_gesture_switch_export` 等；反汇编显示写 `/sys/touchscreen/dclick_switch`、`dclick_proximity_switch`、`dclick_lcd_state`、`dclick_simulate_switch`，写 `"1"`/`"0"`，打开失败返回 `-errno`。
- `PowerManagerService` 仅在 `config_supportDoubleTapWake=true` 时读取 `double_tap_to_wake` 并调用 `nativeSetPowerMode(Mode.DOUBLE_TAP_TO_WAKE, enabled)`；设备 `config_supportDoubleTapWake=false`、`dumpsys power` 显示 `mDoubleTapWakeEnabled=false`、`mDozeAfterScreenOff=true`、`mStayOn=true`、`mScreenOffTimeoutSetting=30000`。
- QTI PowerHAL 与 AOSP `power.default.so` 未发现可用于触摸、dt2w 或手势的节点路径；仅打开 `config_supportDoubleTapWake=true` 预计只把 `Mode.DOUBLE_TAP_TO_WAKE` 交给 PowerHAL，无法单独驱动双击亮屏。
- `PulsingGestureListener` 仅在 `statusBarStateController.isDozing` 且屏幕仍 ON / 过渡到 AOD 时处理触摸双击/单击唤醒（详见上方 Framework/SystemUI 记录）；真正 AOD 显示状态下唤醒由 `DozeSensors` 处理。
- 最新反汇编/符号补充（`vivo_ts.ko`）：
  - 状态数组位于 `dev+0x498`，`state[i] = *(u32*)(dev+0x498 + 4*i)`；关键偏移：state[0] LCD=`0x498`、state[1] TDDI_LCD=`0x49c`、state[2] PROX_STATE=`0x4a0`、state[3] VIRTUAL_PROX_STATE=`0x4a4`、state[4] GESTURE=`0x4a8`、state[5] FINGER_HIGHLIGHT=`0x4ac`、state[6] FACE_HIGHLIGHT=`0x4b0`、state[9] SAVE_POWER=`0x4bc`、state[10] FORCE_NORMAL=`0x4c0`、state[11] NOTICE_UP=`0x4c4`、state[12] FORCE_DOUBLE=`0x4c8`、state[16] FINGER_UNLOCK_OPEN=`0x4d8`、state[18] VIRTUAL_KEY=`0x4e0`、state[23] IN_CALL=`0x4f4`、state[26] SCREEN_CLOCK_OPEN=`0x500`、state[33] SCREEN_CLOCK_HIGHLIGHT=`0x51c`、state[37] FP_AOI=`0x52c`、state[41] FOLD=`0x53c`；原始 gesture 值缓存在 `dev+0x46b8`，值含 bit `0x80000` 时 state[4] 额外 OR `0x100`。
  - `vts_gesture_store` 解析整数后调用 `__vts_state_set(dev, 4, value, 1)`；`vts_gesture_show` 读 `dev+0x4a8`；`vts_update_dclick_point` 写 `dev+0xb60`/`0xb64` 并将 `dev+0xb68` 置 1。
  - `vts_policy_expected_mode`：policy 数据指针 `P=*(dev+0x478)`，字段 `P[0x3c]/[0x6c]/[0x7c]/[0xd0]/[0x130]` 与各状态联合判定；任一以下条件返回 NORMAL(0)：`state[10] FORCE_NORMAL!=0`、`state[3] VIRTUAL_PROX_STATE!=0`、屏幕亮（`P[0x3c]==0` 看 state[0] LCD，否则看 state[1] TDDI_LCD，非 0 即 NORMAL）；返回 SLEEP(1)：`state[9] SAVE_POWER!=0`、折叠双策略条件（policy 模块数>=2 且 state[41] FOLD 与 `dev+0x484` 设备类型组合）、`P[0xd0]`/`P[0x7c]`/state[26]/state[2] 组合；返回 GESTURE(2)：`state[12] FORCE_DOUBLE!=0`、`state[11] NOTICE_UP!=0`、`state[16] FINGER_UNLOCK_OPEN!=0 && state[2]==1`、`state[5] FINGER_HIGHLIGHT!=0`、`state[6] FACE_HIGHLIGHT!=0`、`state[37] FP_AOI!=0`、`P[0x6c]!=0 && state[18] VIRTUAL_KEY!=0 && (state[23] IN_CALL!=0 || state[2]==1)`、state[4] 条件（`(state[4] & 0x60000)!=0 && P[0x130]==1 && state[2]==1` 或 `(state[4] & 0xfff8cfff)!=0 && state[2]==1`）、`P[0xd0]!=0` 时 state[33] SCREEN_CLOCK_HIGHLIGHT 与 state[26]/state[2]/`P[0x7c]` 组合。
  - vts_policy_expected_mode 中 state[4] 掩码 `0xfff8cfff` 忽略 bit `0x73000`；`vts_policy_on_state_changed` 检查 `state[4] & 0x10`。
  - `vts_suspend_resume` 通过 ops 首项 `run_mode` 调用 `vts_policy_expected_mode`（模式枚举 0=NORMAL/1=SLEEP/2=GESTURE/3=UNKNOWN），模式变化时调用 `vts_change_to_mode`，失败置 3；`vts_state_change_handler` 直接调用 `vts_suspend_resume`，`vts_state_sync_handler` 在同步模式匹配时调用 `vts_mode_in_normal_process`/`vts_mode_in_gesture_process`。
  - `vts_mode_in_gesture_process` 会按各状态同步情况调用大量 IC ops（`set_bus_state`、`set_long_press`、`set_aoi_zone`、`set_gesture`、`set_virtual_key`、`set_vk_longpress`、`set_vk_activemode`、`broken_disable`、`set_card_region`、`set_leather_cover`、`set_finger_center`、`set_screen_clock_report_abs` 等），缺少 op 时打印 `ic didn't implement ...`；其中存在读取 state[4]（`0x4a8`）并打印/调用 `set_gesture with value %d success` 的路径，`state[4]` bit0 另走 `dev+0x13f4`/`0x13f8` 相关分支；具体 gt9897 ops 表中 `set_gesture`/`change_mode` 的实现与所需掩码仍待确认。
  - `vts_change_to_mode` 会调用 `vts_policy_modechange_allow`、执行退出准备（如 `set_virtual_prox`）、调用 IC `change_mode`，再进入新模式的同步/处理流程；`vts_policy_modechange_allow` 对 TDDI panel 打印 `force mode change is not allowd on tddi panel!!`。
  - `bbk_goodix_set_gesture` 内部由 `gesture.gesture_mask` 组装位并调用 `goodix_send_gesture_bit_cmd`；驱动含 `bbk_goodix_enter_gesture_V2`、`bbk_goodix_set_doze_state`、`goodix_ts_suspend_V2`/`resume_V2`、`bbk_goodix_set_screen_clock_region` 等实现；`goodix_ts_suspend_V2` 会调用 `blocking_notifier_call_chain` 并遍历 `goodix_modules_V2` 回调。
  - 设备 DT：`tp_module1/vts-gesture=1`、`vts-screen-clock=1`、`vts-long-press=1`；`tp_module2/vts-gesture=1`、`vts-double-click-collect=1`、`vts-sclock-hilight=1`；`mobileevent/vivo-dclick-misidentify=1`；`tp_module1` 无 `vts-policy`/`vts-policy-name`，驱动走默认 policy（`properties/policy=0`）。
  - `/dev/input/event4`（vivo_ts）具备 `KEY_WAKEUP`、`BTN_TOUCH`、`ABS_MT_*`，无显式 gesture 事件；input props 为 `INPUT_PROP_DIRECT`；另有 `vivo_ts_fp`（event5）、`vivo_fp`（event6）、`qbt_key_input`（event3）。

#### 设备 SystemUI dex 与 Doze 行为补充

- `DozeStateModel`：`DOZE_PULSING` 显示完整 UI；`DOZE_PULSING_WITHOUT_UI` 屏幕亮但不显示锁屏 UI；`DOZE_PULSING_AUTH_UI` 只显示认证 UI（指纹图标/认证消息）；`DOZE_PULSING_BRIGHT` 显示亮壁纸 UI。
- `DozingTransitionFlows`：`lockscreenAlpha` 对 `DOZE_PULSING_WITHOUT_UI`/`DOZE`/`DOZE_SUSPEND_TRIGGERS` 为 0，对 `DOZE_PULSING_AUTH_UI`/`DOZE_PULSING`/`DOZE_PULSING_BRIGHT` 为 1；`nonAuthUIAlpha` 对 `DOZE_PULSING_AUTH_UI` 为 0，对其它 pulsing/DOZE 为 1；`LockscreenAlphaViewModel` 合入 `lockscreenAlpha(null)`，`nonAuthUIAlpha` 通过 `Modifier.nonAuthUI` 作用于非认证锁屏元素。
- 设备 dex 的选择性 pulsing 映射在 `DozeScrimController$1.onDisplayBlanked`（classes2.dex）：`reason==8 (WAKE_REACH)` -> `DOZE_PULSING_BRIGHT`；`reason==10 (UDFPS_LONG_PRESS)` 或 `11 (QUICK_PICKUP)` -> `DOZE_PULSING_WITHOUT_UI`；`reason==13 (FINGERPRINT_PULSE_SHOW_AUTH_UI)` -> `DOZE_PULSING_AUTH_UI`；其它（含 `0 INTENT`、`1 NOTIFICATION`、`2 SIGMOTION`、`14 FULL_UI`）-> `DOZE_PULSING`。
- `DozeServiceHost` 经 R8 优化仅保留 7 个未内联方法：`extendPulse`、`listenForScreenOffFingerprintPulseEvents`、`pulseWhileDozing`、`setAodDimmingScrim`、`startCollectingScreenOffFingerprintPulseEvents`、`toString`、`updateDozing`；其余访问被内联为直接字段访问（`mPulsePending`、`mPulsing` 等为 public 字段，可反射）。
- 设备 `DozeServiceHost.pulseWhileDozing(DozeUi$2,int)` 为旧式实现：reason 5 调 `PowerManager.wakeUp(..., "com.android.systemui:LONG_PRESS")` 并 `AssistManager.startAssist`；其它走 `DozeScrimController` pulse callback。
- 设备 `DozeTriggers.requestPulse(IZDozeServiceHost$$ExternalSyntheticLambda2;)` 与 crDroid 源码一致：先 `mDozeHost.extendPulse(reason)`；已有 pulsing 时按 reason 13/14 提前返回；`selectiveUiPulsing` 状态可直接转 `DOZE_PULSING_AUTH_UI`（reason 13）或 `DOZE_PULSING`（其它 reason）；普通请求需 `mAllowPulseTriggers`、非 `mPulsePending`、`canPulse`，并通过 `proximityCheckThenCall`（`doze.pulse.proxcheck` 资源 bool + `SystemProperties.getBoolean("doze.pulse.proxcheck", ...)`），`performedProxCheck=true` 时跳过 prox 检查；广播 `PULSE_ACTION = "com.android.systemui.doze.pulse"` 调 `requestPulse(PULSE_REASON_INTENT, false, null)`。
- 设备 `DozeTriggers.onSensor` 与 crDroid 源码一致：quickPickup 触发源 `performsProxCheck=true`，仅 `isWakeDisplayEvent` 为真时 `requestPulse(QUICK_PICKUP, true, null)`；UDFPS long-press 需 `rawValues[3]`/`[4]` 并走 prox 检查后设置 `mAodInterruptRunnable` + `requestPulse(..., true, null)`；sig motion 走最终 `else`，只 `mDozeHost.extendPulse(pulseReason)`，不会从全黑发起新 pulse。
- 设备 `DozeTriggers$2.onFingerprintPulseWhileScreenOff`：每次 help 事件计数，`counter < 3`（前 2 次）请求 reason 13 `PULSE_REASON_FINGERPRINT_PULSE_SHOW_AUTH_UI`（`performedProxCheck=true`），`counter >= 3` 请求 reason 14 `PULSE_REASON_FINGERPRINT_PULSE_SHOW_FULL_UI`（均跳过框架 prox 检查，口袋风险）。
- `DozeServiceHost.listenForScreenOffFingerprintPulseEvents()` 需 UDFPS + `screenOffUdfpsEnabled` +（`!alwaysOnEnabled` 或省电模式）；由 `DozeUi.transitionTo` 在 dozing 进入/退出时调用 `startCollectingScreenOffFingerprintPulseEvents()`/取消 Job 控制。
- `HelpFingerprintAuthenticationStatus` 仅由 `DeviceEntryFingerprintAuthRepositoryImpl$authenticationStatus$1$callback$1.onBiometricHelp`（BiometricService 的 `onBiometricHelp` 回调）创建；经 `DeviceEntryFingerprintAuthInteractor.fingerprintHelp` 流到 `DozeServiceHost` 收集器，再调用 `DozeTriggers$2.onFingerprintPulseWhileScreenOff`；运动/抬起本身不会产生 help 事件。
- 设备 framework `AmbientDisplayConfiguration.screenOffUdfpsEnabled(int)`（classes2.dex）只检查 `mScreenOffUdfpsAvailable` 与 `config_screen_off_udfps_default_on` + `boolSetting("screen_off_udfps_enabled", ...)`，**不检查** `udfpsLongPressSensorType` 是否为空（tmp/aosp 新源码有该检查，设备实际构建更旧，需以设备 dex 为准）。
- `findSensor(sensorManager, type, name)` 按 `sensor.getStringType()` 匹配（name/type 可空）；`raiseup` 的 string type 为 `android.sensor.raiseup_detect`，可映射 `config_quickPickupSensorType`；`quickPickUpConfigured()` 还需光学 UDFPS 已录入且 `quickPickupSensorEnabled` 全条件满足。
- `PowerManagerService.handleSandman` 在熄屏进入 DOZING 时通过 `DreamManager.startDream(doze=true)` 启动 DozeService；`doze_enabled=0` 不影响 DozeService 启动，只影响 `AmbientDisplayConfiguration.enabled()` 下的传感器注册/通知 pulse。
- `/sys/class/vts/vivo_ts/status/gesture` 权限 `-rw-r--r-- system root u:object_r:vts_fs:s0`，root 可写；SystemUI 以 system uid 运行，SELinux 写权限当时未实测（最终实现由 KernelSU root daemon 写入，不依赖该权限；已实机验证），KernelSU root 写入更可靠；`Generic.kl` 将 key 143 映射为 `WAKEUP`（`KEYCODE_WAKEUP`）。
- 设备 SystemUI 实际构建缺少 crDroid 17.0 上游新增的 AOD inactivity detection 资源或代码；`config_dozeSupportsAodInactivityDetection=false`。`DOZE_AOD_PAUSED` 屏幕状态为 `STATE_OFF`，但 `onProximityFar` 可能自动恢复 AOD，AOD 静默超时仍需额外机制。

#### vivo_ts 反汇编补充

- `gt9897s_ops`（`.rodata` 0xa5328，472 字节）函数表：`+0x00 goodix_start_later_init`、`+0x10 bbk_gdix_get_rawordiff_data`、`+0x18 bbk_gdix_brl_get_fw_version`、`+0x20 gt9897_get_ic_mode`、`+0x28 bbk_gdix_setEdgeRestainSwitch`、`+0x30 gt9897s_set_charging`、`+0x38 bbk_gdix_brl_idleEnableOrDisable`、`+0x60` 为空（`set_virtual_prox` 未实现）、`+0x68 bbk_goodix_long_press_enable.13342`、`+0x70 bbk_goodix_set_finger_mode.13343`、`+0x78 goodix_ts_set_gesture`、`+0x90 bbk_gdix_brl_mode_change`、`+0x98 goodix_gt9897s_fw_update`、`+0x108 gt9897_set_aoi_intpin`、`+0x110 gt9897_get_flash_size`、`+0x118 bbk_gdix_brl_readUdd`、`+0x120 bbk_gdix_brl_writeUdd`、`+0x130 gt9897_set_screen_clock_area`、`+0x148 bbk_gt9897_get_channel_comp`、`+0x168 bbk_gdix_brl_get_fw_resolution`、`+0x170 gt9897_set_rejection_zone`、`+0x188 goodix_set_card_region`、`+0x190 bbk_gt9897_set_game_mode`、`+0x198 bbk_gt9897_set_high_report_rate`、`+0x1a0 bbk_gt9897_set_idle_time`、`+0x1a8 bbk_gt9897_set_leather_cover`、`+0x1b8 bkk_goodix_set_click_sensitivity`、`+0x1d0 bbk_gt9897_get_fw_param`。
- `gt9886_ops`（`.rodata` 0xa2b78，472 字节）仅旧 `goodix_ts_probe` 使用；设备实际绑定 `gt9897s_ops`（`goodix_ts_probe.13209` 在 `186a24`/`186a30` 将 `.rodata+0xa5328` 写入 `[x20+0x40]`）。
- ops 偏移语义：`dev+0x40` 为 IC ops；`ops+0x60 = set_virtual_prox`；`ops+0x90 = change_mode`；`ops+0x78 = set_gesture`。`dev+0x488` 为 policy ops（`+0x8 = vts_policy_modechange_allow`，`+0x50/+0x58/+0x60` 为其余 policy 回调），`dev+0x478` 为 policy 数据。
- `vts_change_to_mode(dev, old_mode, new_mode, reason)`：先调 policy ops `+0x8`（`vts_policy_modechange_allow`），返回 0 时打印 `mode change operation is not allowed` 并返回 -1；调用 `ops+0x60 set_virtual_prox`（gt9897s 未实现，仅打印 `ic didn't implement set_virtual_prox, no need call`）；按 NORMAL/SLEEP 处理 policy 回调并清理状态；调用 `ops+0x90 change_mode(dev, new_mode)` 并检查返回值；之后调用 `.text+0x2d80`（`vts_send_msg`）；成功返回 0。
- `vts_policy_modechange_allow(dev, old_mode, new_mode, reason)`：仅当 `policy_data[0x3c] != 0`（TDDI panel 标志）且 `reason == 0xe` 时打印 `force mode change is not allowd on tddi panel!!` 并拒绝（返回 0）；其他情况返回 1 允许。设备 `tp_module1`/`tp_module2` 的 `vts-incell=0`，该拒绝分支不触发。
- gt9897s `change_mode`（`bbk_gdix_brl_mode_change`）：mode 1 (SLEEP) 调 `.text+0x18b07c`（`goodix_ts_suspend`）后 `gt9897_ts_power_off`；mode 2 (GESTURE) 在 last_mode==1 时 `gt9897_ts_power_on`，条件调用 `[dev+0x1e8]+0x10`/`+0x30` 模块回调，调用 `goodix_ts_suspend`；mode 0 (NORMAL) `gt9897_ts_power_on`、清零 `dev+0x200`（0x38c 字节）、调 `.text+0x18ad10`（`goodix_ts_report_finger`）、向 input 设备发送取消触摸事件（含 `input_mt_report_slot_state`、`BTN_TOUCH`）、清 `dev+0x644/0x648`、执行模块回调、`blocking_notifier_call_chain(.data+0x1e570, 4, NULL)`；未知 mode 返回 -1；最后保存 `last_mode`。
- `goodix_ts_set_gesture`（`ops+0x78`）将 gesture mask 逐位映射到 6 字节 Goodix 命令（涉及 bit `0x40/0x20/0x400/0x10/0x4/0x8/0x200/0x100/0x2/0x80/0x1/0x60000`，读取 `goodix_modules_gt9897+0x70` 指向结构，`policy_data[0x130]==0` 时额外对第 6 字节 OR `0x10`），最终经 `[goodix_modules_gt9897+0x70]+0x48` 回调下发；`state[4]` bit `0x100` 处理为清命令字节 5 的 bit `0x08`。
- `vts_policy_on_event_down` 事件表（`.rodata+0x9c650`，30 项 × 24 字节）字段 `{event_id, keycode, name_ptr, mask, ?}`；`VTS_EVENT_GESTURE_DOUBLE_CLICK` 为 `event_id=4`、`keycode=143`（`KEY_WAKEUP`）、`mask=0x100`；`SINGLE_CLICK` 为 `event_id=29`、`keycode=640`、`mask=0x60000`。
- `vts_policy_on_event_down` 判定：事件仅在 `state[4] & entry.mask != 0` 且 `state[2] PROX_STATE == 1` 时允许上报；事件 4（双击）调用 `vts_report_event_down(dev, 5)`，事件 0（指纹）调用 `vts_report_event_down(dev, 2)`；`vts_report_event_down` 从 `[dev+0x8d0]` 回调（`vts_on_event_down` thunk，转发 policy ops `on_event_down`）取得 keycode 后，向 input 设备发 `EV_KEY`（`input_event`）并补 `EV_SYN`，维护 `dev+0x7f8` 事件链表；实测双击最终 keycode 为 143，`vivo_ts` KEY 位图包含 bit 143。
- `vts_register_driver` 中 `dev+0x478` 指向由 `vts_parse_module_in_dts` 从 DT 解析出的 912 字节 panel module 结构（`vts_panel_modules` 链表节点 `x28-8`），字段映射：`P[0x3c]=vts-incell`、`P[0x6c]=vts-virtual-key`、`P[0x7c]=vts-screen-clock`、`P[0xd0]=vts-sclock-hilight`、`P[0x130]=vts-singletap-support`、`P[0x240]=vts-policy-name`；设备 DT `tp_module1`/`tp_module2` 的 `vts-incell=0`，`vts-singletap-support`/`vts-virtual-key` 未设置（0），`vts-screen-clock=1`；`tp_module2/vts-sclock-hilight=1`。`vts_policy_init` 因未匹配命名 policy 而选中 `policy_default`（144 字节函数表对象），`vts_register_driver` 在 `e8dc` 将 `x28-8` 存入 `dev+0x478`。
- 双击路径结论：`state[4]=0x100` 在 `state[2] PROX_STATE==1` 时满足 `vts_policy_expected_mode` 的 GESTURE 条件（`P[0x130]=0` 使 `0x60000` 分支不成立）；`P[0x3c]=vts-incell=0` 使 TDDI 拒绝分支不触发；默认 policy 不阻挡进入 GESTURE；`vts_gesture_store` 写 `status/gesture=256` 是待授权实测的首选双击路径。`tp_module1` 与 `tp_module2` 哪个匹配 `dev+0x478` 仍待最终核对（对双击结论影响较小）。

#### 实机最小实测结果（2026-12-27，已恢复现场）

- 双击亮屏路径实测成功（root）：
  - 仅写 `status/gesture=256` 而 `status/lcd_on=1` 时不会进入 GESTURE（`vts_policy_expected_mode` 返回 NORMAL）。
  - 先写 `status/lcd_on=0` 再写 `status/gesture=256`，dmesg 显示 `vts_policy_expected_mode` 进入 `VTS_ST_GESTURE`（`VTS_ST_SET`），真实双击后产生 `KEY_WAKEUP`(143) 并唤醒（`mWakefulness=Awake`），记录见 `tmp/tests/doubletap_dmesg.txt`。
  - 唤醒后若未及时恢复 `status/lcd_on=1`/`status/gesture=0`，用户观察到屏幕亮但触屏操作无效；恢复顺序写 `lcd_on=1` 再写 `gesture=0` 后 dmesg 回到 `VTS_ST_NORMAL`。
  - 结论：KernelSU daemon 需在熄屏时写 `gesture=256` 并配合 `lcd_on=0`，亮屏/卸载时必须及时恢复 `lcd_on=1`、`gesture=0`。
- AOD 开启实测（临时 `secure doze_enabled=1`、`doze_always_on=1`，`screen_off_udfps_enabled=null`）：
  - 熄屏后 `DozeService state=DOZE_AOD`，屏幕持续显示时钟 + 指纹图标（截图 `tmp/tests/aod_current.png`），等待数分钟仍不熄灭，确认设备无 AOD inactivity timeout。
  - `dumpsys activity service com.android.systemui/.doze.DozeService` 完整状态保存在 `tmp/tests/doze_aod_dump.txt`：`mScreenOffUdfpsEnabled=false`；`DozeSensors` 的 `mListening=true`、`mUdfpsEnrolled=true`、`mOpticalUdfpsEnrolled=true`，sig motion（`sns_smd`）与 quickPickup 的 `mConfigured=false`，各 TriggerSensor `mRegistered=false`，`ProxSensor registered=false paused=true near=null`。
  - `dumpsys sensorservice` 当时的活跃传感器：`PROX_1`（PocketService + SystemUI 连接）、`sns_smd`（connections=2）、`sns_tilt`；`raiseup` 存在但不在活跃列表。
  - `DozePauser` 进入 `DOZE_AOD_PAUSING` 后按 `proxScreenOffDelayMs` 定时切到 `DOZE_AOD_PAUSED`；`DozeTriggers.onProximityFar()` 在远距时自动从 PAUSED/PAUSING 恢复 `DOZE_AOD`，后续 Xposed 方案需拦截该自动恢复。
  - `status/gesture=256` 在 AOD/Doze 状态与完全熄屏下的交互，以及 `DOZE_AOD_PAUSED` 屏幕实际状态，当时未做实机遮挡实测（见“未确认/待验证”；最终已由第 11/12 节实机验证）。
- AOD 关闭 + 单独开启 `screen_off_udfps_enabled=1` 实测（临时 `doze_enabled=1`、`doze_always_on=0`、`screen_off_udfps_enabled=1`）：
  - 亮屏再熄屏后状态 `DOZE`，`mScreenOffUdfpsEnabled` 仍为 `false`：仅写 secure 设置 `screen_off_udfps_enabled=1` 因 framework 资源 `config_screen_off_udfps_enabled=false` 不会生效，仍需 overlay 置 true。
  - 发送 `am broadcast -a com.android.systemui.doze.pulse` 首次成功：t+1s 与 t+5s 为 `state=DOZE_PULSING`、屏幕 `mScreenState=ON`，t+9s 回到 `state=DOZE`、屏幕 OFF；`DreamService UpdateDoze` 记录 17:27:52.384 `state=2` -> 17:27:58.711 `state=1`，持续约 6.3s，与 `getPulseDuration=6730` 一致。
  - 随后 17:28:10、17:28:14 再次发送同一广播，ActivityManager 显示已 Enqueued 但未出现 `UpdateDoze`，状态保持 `DOZE`；原因尚未确认（可能与该广播触发器/`mAllowPulseTriggers`/prox 检查状态有关）。Xposed 走直接 `DozeTriggers.requestPulse(...)` 而非广播，但实现后需实机复核连续 pulse 行为（最终已由第 12 节实机验证连续触发正常）。
- 现场恢复（已确认）：
  - `doze_enabled=0`、`doze_always_on=0`、`doze_pick_up_gesture=0`、`double_tap_to_wake=1`、`screen_off_udfps_enabled` 删除（`null`）。
  - `mWakefulness=Awake`；`status/lcd_on=1`、`status/gesture=0`、`status/proximity=1`；`dumpsys dreams` `mCurrentDream=null`。
- `cmd sensorservice` 仅提供 uid-state 命令，无法软件注入 prox 传感器；AOD proximity near/PAUSED 与“远距不自动恢复”仍需真实遮挡距离传感器验证（需用户配合或先实现 Xposed 后实机测试）。

#### 现有模块与运行环境

- 设备已安装 LSPosed（`/data/adb/lspd`）与 Zygisk；`zygiskd64`/`zygisk-ptrace64` 运行；已装 Xposed 包 `io.github.bubbledroid.iqoo_vivo_fastboot.xposed.batteryfix.pd2172f`、`.brightnessfix.pd2172f`；`/data/adb/modules` 含 `zygisksu`、`zygisk_vector`、`hma_oss_zygisk`、`pd2172f_udfps_fix`、`pd2172f_display_color_fix` 等。
- 仓库 `modules/kernelsu/pd2172f-udfps/` 已有 root daemon 转发 UDFPS 触摸到 vivo 指纹 HAL（cmd 32534），含 pocket 检测 fail-closed 门控与 `service.sh` 监督。
- 仓库 `modules/xposed/` 已有 battery、brightness Xposed 模块可复用构建与安装方式。
- `tools/gsi-adapt` 当前生成 framework-res overlay，支持 `power`/`display`/`fod` 格式与 `--runtime` 临时 overlay；尚未支持 SystemUI overlay 或 secure settings（最终方案未扩展该工具，改用 Xposed 模块）。
- 设备当前正在充电且 Awake（`mStayOn=true`、`mStayOnWhilePluggedInSetting=7`、`mUseNormalBrightnessForDoze=false`），测试 Doze 行为时需注意电源/充电状态影响。
- 设备无 `unzip` 命令（需 Python `zipfile`）；可用 `aapt2`、`dexdump`、`d8`、`llvm-objdump`、`readelf`、`zipalign`、`apksigner`、`java`、`javac`；无 jadx、apktool、baksmali、smali、androguard。

- 现有 `modules/kernelsu/pd2172f-udfps` 的 `AutoEnroll` 读取 `/dev/input/event4`，在 UDFPS 圆形区内转发 DOWN/UP 到指纹 HAL `sendCommandWithBundle(32534, ...)`；`stateAllowsForwarding()` 亮屏时仅允许 keyguard/指纹认证/设置录入页，熄屏时要求 `dumpsys pocket` 状态已知且 `isDeviceInPocket=false`（未知则 fail-closed）；`service.sh` 负责监督重启、日志截断与 module.prop 状态显示，可作为后续运动触发/口袋门控扩展的落点。
- 设备已安装 LSPosed（`/data/adb/lspd`）与 Zygisk（`zygiskd64`/`zygisk-ptrace64` 运行）；已装 Xposed 包 `io.github.bubbledroid.iqoo_vivo_fastboot.xposed.batteryfix.pd2172f`、`.brightnessfix.pd2172f`；`/data/adb/modules` 含 `zygisksu`、`zygisk_vector`、`hma_oss_zygisk`、`pd2172f_udfps_fix`、`pd2172f_display_color_fix` 等；仓库 `modules/xposed/` 有 battery、brightness 示例构建方式。

### 关键结论

1. 只开 `doze.pulse.sigmotion=true` 不够：当前 `doze_enabled=0` 使 `AmbientDisplayConfiguration.enabled(user)` 为假，所有 Doze 传感器（含 sig motion）不会注册。
2. 启用熄屏指纹显示需要同时处理：`config_screen_off_udfps_enabled=true`（当前 false）、`Flags.screenOffUnlockUdfps()` 已为真、secure 设置 `screen_off_udfps_enabled=1`；并且需要可用的 UDFPS long-press 传感器配置（`config_dozeUdfpsLongPressSensorType` 当前为空）或等价的事件/daemon 触发路径。
3. 设备 SystemUI 实际构建早于 crDroid 17.0 的 AOD inactivity detection 代码，且设备 dex 没有根据 motion/抬起直接请求 `PULSE_REASON_FINGERPRINT_PULSE_SHOW_AUTH_UI` 的逻辑；overlay 只能改资源，不能补代码，因此“运动/抬起 -> 只显示指纹图标”和“AOD 静默超时全黑”都无法只靠 overlay/静态属性实现，需进入 Xposed（SystemUI 模块）或镜像内改 SystemUI。
4. 双击亮屏：AOD 开启时可用大概率走 `PulsingGestureListener`（`isDozing` 且屏幕仍可触控）；完全熄屏（`STATE_OFF`）时触摸 IC 休眠，只能走 vivo_ts 手势模式（`status/gesture` -> state[4] `0x4a8` -> `vts_policy_expected_mode` GESTURE -> `vts_change_to_mode`/`vts_mode_in_gesture_process` -> gt9897s `set_gesture`）。已确认双击掩码 `0x100`（写 `status/gesture=256`）、默认 policy 与 TDDI 限制不阻挡、双击事件最终发 `KEY_WAKEUP`(143)；`/sys/touchscreen/dclick_*` 节点缺失且当前驱动未创建，`bbkts` 路径不可用。落地用现有 KernelSU root daemon 写 sysfs 最可靠，待实测。
5. 运动/抬起触发：`raiseup`（string `android.sensor.raiseup_detect`）可映射 `config_quickPickupSensorType`，但 quickPickup 需要 `DOZE_PICK_UP_GESTURE != 0`、`config_dozePulsePickup=true`、`!alwaysOnEnabled`、已录入光学 UDFPS 与 `AmbientDisplayConfiguration.enabled()`，且默认映射到 `DOZE_PULSING_WITHOUT_UI`（不显示指纹图标）并跳过 prox 检查；`sns_smd`（significant motion）只 `extendPulse` 不发起新 pulse。因此纯配置路径无法满足“显示指纹图标”且 AOD 开启时 quickPickup 被禁用；最小可行方案是 Xposed 在 SystemUI 内监听 `raiseup`/`sns_smd`（或复用 quickPickup 触发）并在熄屏时调用 `DozeTriggers.requestPulse(13, false, null)`，由框架 prox 检查门控后进入 `DOZE_PULSING_AUTH_UI`（只显示认证 UI/指纹图标，约 6.7s 后自动熄灭）。
6. 口袋门控：`DozeTriggers.requestPulse` 对 `performedProxCheck=false` 的路径会经 `proximityCheckThenCall` 检查并在近距时丢弃 pulse；现有 daemon 的 `dumpsys pocket` fail-closed 门控仍需保留用于指纹触摸转发，Xposed 触发必须传 `performedProxCheck=false` 叠加框架 prox 检查（不要走 quickPickup 的 `performedProxCheck=true` 跳过检查）。
7. `config_screen_off_udfps_enabled=true` + secure `screen_off_udfps_enabled=1` 是 Android 17 熄屏指纹图标/认证的主路径；设备 framework `screenOffUdfpsEnabled` 不要求 `config_dozeUdfpsLongPressSensorType` 非空，`DozeServiceHost` 会因 `screenOffUdfpsEnabled` 启动 help 监听，但 help 事件仅来自 BiometricService `onBiometricHelp`，运动/抬起本身不会产生。因此 motion 触发需由 Xposed 直接请求 reason 13，而不是依赖 HAL help；`config_screen_off_udfps_enabled` 仍需 overlay 置 true、secure 设置需置 1 才能让 `UdfpsController.onAodInterrupt`/指纹图标认证链路生效。
8. AOD 开启时静默全黑：设备 SystemUI 无 crDroid 17.0 inactivity detection 代码/flag，overlay 不能凭空启用；候选为 Xposed hook `DozeMachine`/`DozeTriggers` 在进入 `DOZE_AOD` 或 pulse 结束后超时请求 `DOZE_AOD_PAUSED`，并拦截 `onProximityFar` 自动恢复直到下次 motion 触发；需实机核对 `DOZE_AOD_PAUSED` 的屏幕状态与恢复行为。落地优先级：overlay/静态属性（仅能提供 `config_screen_off_udfps_enabled=true`、可选 quickPickup 资源）-> Xposed SystemUI（motion 触发 AUTH_UI + AOD 超时）-> 现有 KernelSU daemon（双击 `status/gesture` 写入、口袋 fail-closed 门控）。镜像内改 SystemUI 代价过高，暂不选。
9. 推荐最小组合方案（待授权后实测再实现）：
   - gsi-adapt overlay：`config_screen_off_udfps_enabled=true`（可选 `config_quickPickupSensorType="android.sensor.raiseup_detect"`、`config_dozePulsePickup=true`，但 Xposed 自监听后可不依赖 quickPickup）。
   - Xposed SystemUI 模块：熄屏/dozing 时监听 `raiseup`（`android.sensor.raiseup_detect`）与 `sns_smd`（significant motion），去抖后调用 `DozeTriggers.requestPulse(PULSE_REASON_FINGERPRINT_PULSE_SHOW_AUTH_UI, false, null)`；AOD 开启时进入 `DOZE_AOD`/pulse 结束后启动静默定时器，超时切到 `DOZE_AOD_PAUSED` 并阻止 `onProximityFar` 自动恢复，motion 时再触发；所有触发走框架 prox 检查，口袋近距丢弃。
   - KernelSU daemon（扩展现有 `pd2172f-udfps`）：熄屏时确保 `/sys/class/vts/vivo_ts/status/gesture` 为 256（双击掩码），亮屏/卸载时恢复；保留现有 `dumpsys pocket` fail-closed 指纹转发门控。
   - 需实机验证后再决定是否把 overlay 配置固化进 profile，以及是否需要额外 secure 设置 `screen_off_udfps_enabled=1`（可由模块/安装脚本设置或提示用户）。

### 实现设计（最小组合方案，待授权）

#### 1. `tools/gsi-adapt`：fod overlay 支持资源值

- `profile/overlay/fod.json` 增加 `values`：
  - `config_screen_off_udfps_enabled: true`（当前 false，开启熄屏 UDFPS 能力）。
  - `config_screen_off_udfps_default_on: true`（设备 `AmbientDisplayConfiguration.screenOffUdfpsEnabled()` 以该默认值读取未设置的 secure `screen_off_udfps_enabled`，可避免改写用户设置；若实机确认默认值路径不生效，再改 secure 为 1，仍需另行授权写设置）。
  - 保留现有 `arrays.config_udfps_sensor_props: [720, 2500, 127]`。
- `fod.py`：对齐 `display.py` 增加 `values: dict[str, bool|int]` 支持；`read_current` 同时读 values 键，`diff` 为 values 生成 `kind="item"` 差异，`validate` 校验 bool/int；实际渲染复用现有 `render_values_xml(values, arrays, fractions)`，不另写 XML 生成。保持无 `values` 的旧 fod profile 行为，必填键仍只有 `config_udfps_sensor_props`。
- `cli.py` / `probe.py` 的 `fod` 分支把 `section.get("values", {})` 传入 read/diff/validate 与渲染变量（`profile.py` probe 同步调用）。
- 单测：补 fod values 渲染（`<bool>`/`<integer>` + 原 array）、非法类型/键拒绝、旧 profile 兼容、diff/plan/probe 输出；全部现有 `gsi-adapt` 测试通过。
- 不改 secure 设置，不写设备；overlay 生效后仍需实测 `mScreenOffUdfpsEnabled=true` 与 `screenOffUdfpsEnabled(user)`。

#### 2. Xposed SystemUI 模块（新增 `modules/xposed/pd2172f-doze/`）

- 目标与作用域：SystemUI 进程 `com.android.systemui`（user 0）；不是 system_server。复用 brightness 的离线构建模板（javac + d8 + aapt2 + apksigner，复用 gsi-adapt 签名），`hook/DozeFix.java`（包前缀由 `modules/common/naming.sh` 推出，如 `io.github.bubbledroid.iqoo_vivo_fastboot.xposed.dozefix.pd2172f`）。
- libxposed stub 补齐 API 102 的 `PackageLoadedParam`（`getPackageName`/`getDefaultClassLoader`/`isFirstPackage`/`getApplicationInfo`）、`PackageReadyParam`（`getClassLoader`/`getAppComponentFactory`）及 `onPackageLoaded`/`onPackageReady` 默认方法；构建前核对 Vector 的 `scope.list` 元数据格式（`com.android.systemui` 与 CLI 显示 `com.android.systemui/0` 的写法差异，安装后用 Vector CLI 确认实际 scope）。
- 入口流程：`onPackageReady` 取 SystemUI ClassLoader，加载 `com.android.systemui.doze.DozeTriggers` / `DozeMachine` 及枚举 `DozeMachine$State`；仅当类存在时安装 hook，重复加载去重。Android 类全部用反射（参照 BrightnessFix 不依赖 android.jar；日志用 `XposedModule.log`），`Handler`/`SensorManager`/`SensorEventListener` 用反射与 `Proxy`。
- Hook 最小集：
  - `DozeTriggers.transitionTo(oldState, newState)`（public final）：先 `proceed()`，再跟踪实例与状态，驱动监听注册与 AOD 定时器。
  - `DozeServiceHost`/`DozeMachine` 获句柄：用 `DozeTriggers.mMachine`（public 字段）的 `getState()` 读当前状态，动作通过 `mMachine.requestState(...)`、`requestPulse(...)`、`proximityCheckThenCall(...)` 调用（字段/方法反射缓存）。
  - 传感器监听（SystemUI 进程内自建，不依赖 `doze_enabled`/`AmbientDisplayConfiguration.enabled()`）：
    - `raiseup`：`Sensor.getStringType()=="android.sensor.raiseup_detect"`（或名称 `raiseup`）。
    - `sns_smd`：`Sensor.TYPE_SIGNIFICANT_MOTION`(17)。
    - 进入 doze 相关状态（`DOZE`/`DOZE_AOD`/`DOZE_AOD_PAUSING`/`DOZE_AOD_PAUSED`/`DOZE_PULSING*`）时注册，`FINISH`/`UNINITIALIZED`/`DOZE_SUSPEND_TRIGGERS` 时注销；单实例只注册一次。
    - 事件去抖：主线程 Handler，约 1–1.5s 冷却（raiseup/sns 连续事件合并）；只处理 `SENSOR_DELAY_NORMAL` 即可。
  - 运动触发：
    - 判断系统 AOD 是否开启：优先反射调用 `DozeTriggers.mConfig.alwaysOnEnabled(user)`（`AmbientDisplayConfiguration`），失败回退读 `Settings.Secure` 的 `doze_always_on`；每次触发时重新读取。
    - AOD 关闭：若当前状态为 `DOZE`（或其它可 pulse 状态），调用 `DozeTriggers.requestPulse(PULSE_REASON_FINGERPRINT_PULSE_SHOW_AUTH_UI=13, performedProxCheck=false, null)`（按名称/参数个数定位设备上的 3 参方法，第三参为 synthetic lambda 类型，反射传 `null`）。`performedProxCheck=false` 让框架走 `proximityCheckThenCall` 的 500ms 近距门控，近距丢弃；通过后进入 `DOZE_PULSING_AUTH_UI` 仅显示认证 UI/指纹图标约 6.7s 后自然回 `DOZE` 全黑。若处于 `DOZE_PULSING_AUTH_UI/DOZE_PULSING`，框架自身提前返回不重复触发。若 `!mAllowPulseTriggers` 丢弃则可在短延时（约 200ms）重试一次，不绕过门控。
    - AOD 开启：不调用 `requestPulse(13)`（那会显示认证 UI 而非 AOD），改为管理 `DOZE_AOD`/`DOZE_AOD_PAUSED`：
      - 进入 `DOZE_AOD`：若由本次运动触发（`allowMotionAod=true`），启动静默定时器（初始约 8s，以 `DozeParameters.getPulseDuration()` 或常量配置，实测调整）；否则（熄屏自动进入 AOD）立即 post `requestState(DOZE_AOD_PAUSED)`，使熄屏后保持全黑。
      - 定时器到期：主线程 `requestState(DOZE_AOD_PAUSED)`；进入 `DOZE_AOD_PAUSING/DOZE_AOD_PAUSED` 时取消定时器并标记暂停状态；进入其他状态复位标记。
      - 运动发生在 `DOZE_AOD_PAUSED`/`DOZE_AOD_PAUSING`：先反射调用 `DozeTriggers.proximityCheckThenCall(consumer, false, reason)` 复用框架 prox 检查（近距/不可用按框架语义丢弃；回调后再次确认仍为 paused 状态且设备未亮屏），通过后置 `allowMotionAod=true`，调用 `mMachine.requestState(DOZE_AOD)`，清标记并启动静默定时器。运动发生在 `DOZE_AOD` 时仅重置定时器。
      - 拦截 `onProximityFar` 自动恢复：hook `DozeMachine.requestState(State)`（以及 2 参重载若存在）：当目标为 `DOZE_AOD`、当前为 `DOZE_AOD_PAUSED/DOZE_AOD_PAUSING` 且 `!allowMotionAod` 时跳过 `proceed()`，阻断远距自动 unpause；由本模块运动触发时放行。其它目标与正常状态转换不拦截。
  - 说明：若实机发现 `requestState(DOZE_AOD)` 需要额外条件或被阻止，再启用备选方案（hook `DozeTriggers.canPulse` 在 PAUSED/PAUSING 放行 `performedProxCheck=false` 的 `requestPulse(...)` 路径）；默认不提前加该 hook。
- 日志：关键状态转换、传感器触发、prox 结果、脉冲/暂停请求及丢弃原因统一 `DozeFix` tag（走 `XposedModule.log`），便于 `logcat -s DozeFix` 实机核对与回退。

#### 3. KernelSU daemon 扩展（`modules/kernelsu/pd2172f-udfps/daemon/AutoEnroll.java` + `service.sh`）

- 新增手势模式管理器（与现有触摸转发同一 daemon 进程内）：
  - 节点：`/sys/class/vts/vivo_ts/status/lcd_on`、`/sys/class/vts/vivo_ts/status/gesture`。
  - 进入顺序（已实测）：先写 `lcd_on=0`，再写 `gesture=256`（双击掩码）；退出恢复顺序：先写 `lcd_on=1`，再写 `gesture=0`。synchronized/幂等（仅在状态变化或屏幕 OFF 分支重复校正时写），写失败记录日志不崩溃。
  - 熄屏判定：轮询轻量 DRM 节点 `/sys/class/drm/card0-DSI-1/dpms`（当前全黑时 `Off`）约 100–200ms；仅当确认面板完全 OFF（`DOZE`/`DOZE_AOD_PAUSED` 等）才进入手势模式；屏幕 ON/AOD 可见/`DOZE_PULSING_AUTH_UI` 时保持或恢复普通模式（`lcd_on=1`/`gesture=0`），避免手势模式破坏可见屏幕/触控。AOD 可见期间 DPMS 的实际值需在实机核对（必要时以 `dumpsys display`/背光节点校准，但不做高频 dumpsys）。
  - 唤醒恢复：输入循环读到 `event4` 的 `EV_KEY` code=143 (`KEY_WAKEUP`) value=1 时立即恢复普通模式；后台轮询发现屏幕非 OFF（电源键/指纹/其他唤醒）也在一个轮询周期内恢复，保证亮屏触控可用。
  - 退出保护：daemon `finally` 及 `service.sh` 启动/退出路径恢复普通模式；daemon 被 supervisor 重启时重新判定屏幕状态；模块停用时不再停留在手势模式（重启后驱动默认恢复，service.sh 启动先写回 `lcd_on=1`/`gesture=0` 再进入判断）。
  - 保留原有 `stateAllowsForwarding()` 与 `dumpsys pocket` fail-closed 门控、HAL 32534 转发逻辑不变；口袋误触由 `vts_policy_on_event_down` 的 `PROX_STATE==1` 要求、Xposed 框架 prox 检查与现有 daemon 门控三层保护。

#### 4. 验证顺序（每步写设备前再确认授权）

1. 主机：`tools/gsi-adapt` 单测与 `--runtime` overlay 检查；`modules/xposed/pd2172f-doze/build.sh` 产出签名 APK；`modules/kernelsu/pd2172f-udfps/build.sh --no-zip` 与打包检查；全部通过后，所有验证项完成前不提交、不留待验证字样。
2. 设备只读初检：安装/推送前核对 Vector scope 加载日志、现有模块与设置；用 `--detect-only`/`--dry-run` 确认 overlay 变更。
3. 获准写设备后按可回退顺序分段实测：先 overlay（核 `mScreenOffUdfpsEnabled=true`）→ 再安装 Xposed 模块并 `logcat -s DozeFix` 核对启动/绑定 → 再 push/启用 daemon 模块测双击亮屏与亮屏恢复 → 最后组合测运动触发 AUTH_UI、AOD 抬起显示/静默全黑、连续触发、口袋遮挡（需用户配合遮挡）与卸载/重启回退。任何异常先恢复普通模式与设置并停用对应模块。

### 调研阶段未确认项（历史记录；最终结论见文末实施与验证记录）

- `vts_lcm_state_process` 的状态表与 LCM 事件编号、`incell_early_suspend`/`incell_suspend`/`incell_early_resume`/`incell_resume` 对 `goodix_ts_suspend_V2`/`goodix_ts_resume_V2` 与 gesture/doze 状态的调用链。
- `/sys/touchscreen/dclick_*`、`gesture_switch` 等节点为何缺失，是否由其他驱动/配置/初始化条件创建，当前内核能否通过现有驱动路径替代，或必须触发驱动初始化/重载模块。
- `vts_app` 与 `bbkts` HIDL 的实际可调用性、权限要求及在缺失 sysfs 节点下的返回行为；未测试任何写入。
- `status/gesture`（state[4]）中双击对应的掩码位、gt9897 的 IC ops 表是否实现 `set_gesture`/`change_mode`/`set_bus_state` 等以及参数语义；默认 policy（`P` 初值）是否允许进入 GESTURE 模式；`vts_change_to_mode` 在 TDDI panel 上的限制是否会阻止手势模式。
- `DOZE_PULSING_AUTH_UI` 与 `DOZE_PULSING_WITHOUT_UI` 在设备实际 SystemUI dex 中的 UI 表现（是否只显示指纹图标、是否显示时钟、是否触发 AOD 布局）。
- 指纹 HAL 产生 fingerprint help 事件的实际路径与 `onFingerprintPulseWhileScreenOff` 在设备上的实际触发次数/行为；`DeviceEntryFingerprintAuthInteractor.getFingerprintHelp()` 在设备上的事件来源。
- `config_dozeUdfpsLongPressSensorType` 应填的传感器字符串，以及现有触摸设备是否提供满足 `onAodInterrupt` 5 个 rawValues 的事件来源；避免使用普通 trigger sensor 导致越界。
- `sns_smd`、`sns_tilt`、`raiseup` 当前 active-count 订阅者；SystemUI 是否能/是否已订阅 `TYPE_SIGNIFICANT_MOTION` 或 vendor 传感器。
- 设备 SystemUI dex 与 crDroid 17.0 源码的差异（若需 Xposed hook 或 daemon 触发 Doze pulse，需要明确类/方法/资源名）。
- `com.android.systemui.doze.pulse` 广播已实测 root/shell 可达（首次触发 `DOZE_PULSING` 约 6.3s 后自动熄灭）；但紧接着的后续广播入队后未生效，原因待查。`DOZE_PULSING_AUTH_UI`/`DOZE_PULSING_WITHOUT_UI` 实际显示内容与口袋门控交互仍待实机验证。
- AOD 开启时设备屏幕实际停留在 `STATE_DOZE_SUSPEND` 还是仍为 `STATE_ON`（影响双击路径判断）；`doze_display_state_supported=false` 对 AOD 行为的影响。
- 充电/Awake 状态下 Doze、`doze_enabled`、AOD 的实际行为；实机测试前需确认电源条件。
- 在 AOD 开启时实现“运动后短暂显示、静默后全黑”的最小方案（overlay/静态属性/Xposed/KernelSU daemon）与回退方式。

### 下一步计划 / TODO

- [x] 盘点现有 UDFPS daemon、显示模块与 GSI Doze/AmbientDisplay 资源/服务行为
- [x] 只读检查设备：Doze/AOD 设置、组件、传感器、触摸手势、口袋/距离传感器、vendor 节点
- [x] 确认 `screen_off_unlock_udfps` aconfig flag、framework 资源缺口与 Doze 触发条件
- [x] 确认设备 SystemUI 实际构建缺少 crDroid 17.0 AOD inactivity detection 代码
- [x] 确认 `bbkts`/`bbktouchscreen` 写入的 `/sys/touchscreen/dclick_*` 节点缺失及 `vivo_ts` 手势模块存在
- [x] 反汇编 `vts_policy_expected_mode`、`vts_suspend_resume`、`vts_state_change_handler`/`sync_handler`、`vts_mode_in_gesture_process`、`vts_change_to_mode`、`vts_policy_modechange_allow`/`enter_after`、状态名与存储布局，确认 `status/gesture` 走 state[4]（`0x4a8`）并进入策略模式判定
- [x] 确认 `/sys/touchscreen/dclick_*` 节点缺失原因（当前内核模块/vendor dlkm 未创建，无消费方），确认 `bbkts` HIDL 服务与底层库使用缺失节点、设备无 vivo 触控应用
- [x] 补齐 `vts_mode_in_gesture_process`/IC ops 调用细节，确认 `status/gesture` 双击掩码与 gt9897 `set_gesture`/`change_mode` 实现，以及默认 policy 限制
- [x] 按需继续反汇编 `vts_lcm_state_process`、`incell_*`、`goodix_ts_suspend_V2`/`resume_V2`、`bbk_goodix_enter_gesture_V2` 等（已止损；实机验证 `status/gesture=256` 双击链路成功，无需继续反汇编）
- [x] 核对设备 SystemUI dex 中 `DOZE_PULSING_AUTH_UI`/`DOZE_PULSING_WITHOUT_UI` 的实际 UI 表现与 fingerprint help 事件来源
- [x] 评估运动触发路径：`raiseup` + quickPickup、`sns_smd`/`sns_tilt`、`smartprox`/`lit_up`、`doze_enabled`/`screen_off_udfps` overlay 或 daemon 触发 `com.android.systemui.doze.pulse` 广播的可行性与资源目标
- [x] 评估 AOD 静默超时方案（overlay/静态属性/Xposed/KernelSU daemon），确认最小可回退实现
- [x] 核对口袋遮挡门控与 Doze proximity 检查/quickPickup 跳过复检的叠加行为
- [x] 更新计划与结论；向用户汇报方案和需授权项
- [x] 获授权后做最小只读/可回退实测：
  - [x] 写 `status/lcd_on=0` + `status/gesture=256` 测双击亮屏并恢复（成功）
  - [x] 测 AOD 开启后无静默超时（确认持续显示）
  - [x] 测 `doze_enabled=1`/`doze_always_on=0`/`screen_off_udfps_enabled=1` + pulse（约 6.3s 熄灭；`mScreenOffUdfpsEnabled=false`）
  - [x] 测完恢复 secure 设置、`lcd_on=1`/`gesture=0`、亮屏与现场
- [x] 完成最小组合方案实现设计并写入计划（overlay values、Xposed SystemUI hook 点、daemon 手势模式管理、验证顺序）
- [x] 确认连续 pulse 广播未生效原因（overlay 前 `DreamComponentsResolver.getDozeComponent()` 返回 null；overlay 后 DozeService 启动）
- [x] 实机验证 AOD proximity near/PAUSING/PAUSED 与“远距不自动恢复”（21:32 遮挡进入 PAUSING，10s 后 PAUSED；远距自动恢复被拦截）
- [x] 实现组合方案（overlay + Xposed SystemUI hook + KernelSU daemon 扩展）并完成离线单测/构建
- [x] 实机验证组合方案（overlay、daemon 1.2.0、DozeFix 0.1.0 均已在实机验证；详见第 4-12 节）
- [x] 更新 README/开发记录并原子化提交（已获用户同意跳过禁用/卸载回退实测）

### 实施记录（离线部分已完成，未写设备）

#### 1. gsi-adapt overlay（已完成，88 项单测通过）

- 修改 `tools/gsi-adapt/gsi_adapt/{fod.py,cli.py,probe.py}`、`profiles/pd2172f-a16-crdroid/overlay/fod.json`、`tests/test_gsi_adapt.py`、`tools/gsi-adapt/README.md`。
- `fod` profile 支持 `values`（bool/int），校验键名与类型，`read_current`/`diff` 同时处理 values 与 arrays；无 `values` 的旧 profile 行为不变。
- profile 置 `config_screen_off_udfps_enabled=true`、`config_screen_off_udfps_default_on=true`，保留 `config_udfps_sensor_props=[720,2500,127]`。
- 离线实际构建 overrides 到 `.agents/works/aod-udfps/tmp/overrides`（未刷机）：`aapt2 dump resources` 确认 fod overlay APK 中两个 bool 为 `true`、数组为 `[720, 2500, 127]`。
- `--dry-run` 输出 `fod changes: 3`，两项 bool 均 `false -> true`。

#### 2. Xposed SystemUI 模块 `modules/xposed/pd2172f-doze/`（已完成离线构建）

- 新增 `hook/DozeFix.java`、`build.sh`、`module.prop`、`README.md`；入口 `io.github.<owner>.<project>.xposed.dozefix.pd2172f.DozeFix`，scope.list=`com.android.systemui`，minApi=101/targetApi=102/staticScope=true。
- 补齐 `modules/common/libxposed-api-stubs/.../XposedModuleInterface.java` 的 API 102 `PackageLoadedParam`/`PackageReadyParam`/`onPackageLoaded`/`onPackageReady`。
- Hook 集：`DozeTriggers.transitionTo(State,State)`、`DozeTriggers.destroy()`、`DozeMachine.requestState(State)`；所有 Android 类反射访问，异常模式 `PROTECTIVE`。
- 行为：
  - `INITIALIZED` 起注册自建传感器监听（`raiseup` 用 `registerListener`，`sns_smd` 优先 `requestTriggerSensor` 并在 100ms 后重新 arm，失败回退 `registerListener`）；`FINISH`/`UNINITIALIZED`/`DOZE_SUSPEND_TRIGGERS` 注销。
  - 主线程去抖 1200ms；AOD 关闭时在 `DOZE` 调 `requestPulse(13,false,null)`，`!mAllowPulseTriggers` 或 `mPulsePending` 为 true 时 250ms 后重试一次，不绕过框架 prox 门控。
  - AOD 开启时：`DOZE_AOD_PAUSED`/`DOZE_AOD_PAUSING` 或 AOD 开启的 `DOZE` 先 `proximityCheckThenCall(callback,false,13)`；仅 `near==false` 且 `PowerManager.isInteractive()==false` 才 `allowMotionAod=true` 并 `requestState(DOZE_AOD)`；`near==null`/`near==true`/屏幕已亮/状态变化均丢弃（fail-closed）。
  - 进入 `DOZE_AOD`：运动来源启动 8s 静默定时器，否则立即请求 `DOZE_AOD_PAUSED`；`DOZE_AOD` 可见时运动重置定时器；定时器到期请求 `DOZE_AOD_PAUSED`。
  - `DozeMachine.requestState(State)` hook：目标 `DOZE_AOD`、当前 `mState` 为 `PAUSED/PAUSING` 且 `!allowMotionAod` 时跳过 `proceed()`，阻断 `onProximityFar` 自动恢复；`DOZE_AOD` 被 transitionPolicy 映射为 `DOZE` 时回退请求 auth pulse。
  - `destroy()` 取消定时器/重试、注销传感器、清理 WeakHashMap。
- 离线构建：`modules/xposed/pd2172f-doze/build.sh` 成功产出 `build/out/modules/xposed/pd2172f-doze-0.1.0.apk`；`apksigner verify` v2/v3 通过；`aapt2 dump badging` 包名/标签正确；`dexdump` 确认 dex 只定义 DozeFix 类，不含 `io.github.libxposed` 类（仅有类型引用）。

#### 3. KernelSU daemon 扩展（已完成离线编译）

- `modules/kernelsu/pd2172f-udfps/daemon/AutoEnroll.java` 新增 `GestureMode`：
  - 后台线程每 150ms 读 `/sys/class/drm/card0-DSI-1/dpms`，连续 2 次 `Off` 才进入手势模式：先写 `status/lcd_on=0` 再写 `status/gesture=256`；非 `Off`（含不可读）恢复普通模式：先 `lcd_on=1` 再 `gesture=0`。
  - 输入线程识别 `EV_KEY` code=143 (`KEY_WAKEUP`) value=1 立即恢复普通模式，并设 1.5s 冷却避免面板状态翻转前重新进入。
  - daemon 启动先强制恢复普通模式，`finally` 退出时恢复；写失败记录日志（同类错误 5s 限流）不崩溃；同步化幂等。
- `service.sh` 启动先恢复 `lcd_on=1`/`gesture=0`，并加 `EXIT`/`INT`/`TERM` trap 恢复。
- `module.prop` 版本升至 1.2.0/5 并更新描述；README 增补手势模式、验证与限制。
- `modules/kernelsu/pd2172f-udfps/build.sh --no-zip` 编译通过（本机有 `build/input/udfps-fix/fpui-dex-pd2172f-a15.dex`）。

#### 4. 实机验证进度

##### overlay 已刷入（2026-12-27，只读核对）

- 用户执行 `./dev/build-device.sh --skip prepare-inputs,udfps-module,display-color-module,brightness-module,battery-module,font-patch` 并刷入构建产物；`cmd overlay list` 显示 `overlay.display/fod/power.pd2172f` 均为 `[x]`。
- `cmd overlay lookup` 确认 `config_screen_off_udfps_enabled=true`、`config_screen_off_udfps_default_on=true`、`config_udfps_sensor_props=[720, 2500, 127]`。
- secure 设置未改：`screen_off_udfps_enabled=null`、`doze_enabled=0`、`doze_always_on=0`。
- 熄屏（`mWakefulness=Dozing`、`dpms=Off`、`dumpsys display mScreenState=OFF`）时：
  - `dumpsys dreams` 的 `getDozeComponent()` 已从 `null` 变为 `ComponentInfo{com.android.systemui/com.android.systemui.doze.DozeService}`，`mCurrentDream` 为 DozeService，`dozeScreenState=1`(OFF)。
  - `dumpsys activity service com.android.systemui/.doze.DozeService` 显示 `state=DOZE`，`DozeSensors: mListening=true, mScreenOffUdfpsEnabled=true, mUdfpsEnrolled=true`；框架自带 doze 传感器大多 `mSensors=[null]` 且 `mRegistered=false`（仅 sns_smd 有传感器但未注册），印证必须由 Xposed 模块自建监听。
- 设备仍为旧模块：`pd2172f_udfps_fix` 1.1.2（未安装 1.2.0 zip），未安装 `pd2172f-doze` APK；`status/lcd_on=1`、`status/gesture=0`。
- 已离线生成 `build/out/modules/kernelsu/pd2172f-udfps-1.2.0.zip` 与 `build/out/modules/xposed/pd2172f-doze-0.1.0.apk`，待授权安装/推送。

#### 5. 模块安装后首次实机核对（2026-12-27 20:26）

- 用户已安装 DozeFix APK、`pd2172f-udfps-1.2.0.zip` 并重启；Vector `modules ls` 显示 `dozefix` enabled，`scope ls` 为 `com.android.systemui 0`。
- 模块 1.2.0 正常运行：`daemon.log` 有 `GESTURE normal (startup)`、多次 `GESTURE enter (dpms Off)` / `GESTURE exit (dpms On)`；实测进入/退出顺序与 `lcd_on=0 gesture=256` / `lcd_on=1 gesture=0` 正确。当时尚未观察到 `GESTURE exit (KEY_WAKEUP)`（此前唤醒由 dpms On 轮询发现；后续第 11/12 节已多次观察到 `GESTURE exit (KEY_WAKEUP): lcd_on=1 gesture=0`）。
- DozeFix 实机日志确认：
  - 熄屏 `state=DOZE` 时 `motion(raiseup) in DOZE alwaysOn=false` -> `requestPulse(13, false, null)` -> `DOZE_REQUEST_PULSE` -> `DOZE_PULSING_AUTH_UI`。
  - 未触碰情况下 `DOZE_PULSING_AUTH_UI` 持续约 6.32s（20:26:59.822 -> 20:27:06.135），自动 `DOZE_PULSE_DONE` -> `DOZE`，回到全黑，未依赖用户交互。
  - 用户解锁时 `DOZE_PULSE_DONE` -> `FINISH` -> `DozeTriggers destroyed; cleanup done`，清理正常。
- 发现并修复一个 bug：`android.hardware.TriggerEventListener` 是抽象类不是接口，`Proxy.newProxyInstance` 抛 `IllegalArgumentException`，导致 `sns_smd` 未注册（仅 raiseup 工作；日志误报 `sns_smd=true` 已一并修正）。
  - 修复：新增 `stubs/android/hardware/{SensorEvent,TriggerEventListener}.java` 编译期 stub（不进 dex），DozeFix 内 `TriggerBridge extends TriggerEventListener`；`build.sh` 把 stubs 加入 javac 但不 dex。已重新构建 `pd2172f-doze-0.1.0.apk`，`dexdump` 确认 `TriggerBridge` 父类为 `android/hardware/TriggerEventListener` 且 dex 不含 android stub 类。
  - 待重新安装 APK 后确认 `motion sensors registered: raiseup=true sns_smd=true` 且无 warning。
- 当前设备状态（20:27）：`dpms=Off`、`lcd_on=0`、`gesture=256`（手势模式已进入），等待双击测试。

#### 6. 交互测试首轮（2026-12-27 20:34，发现 API 37 签名差异）

- 新 APK 安装后日志 `motion sensors registered: raiseup=true sns_smd=true` 且无 `TriggerEventListener` 警告；双击链路此前已确认 `GESTURE exit (KEY_WAKEUP)`。
- AOD 关闭 + 抬起：20:34:44.160 `motion(raiseup) in DOZE` -> `requestPulse(13,false,null)` -> `DOZE_PULSING_AUTH_UI` -> 20:34:50.489 `DOZE_PULSE_DONE` -> `DOZE`（约 6.32s 自动熄灭，正常）。
- **新发现 bug**：`sns_smd` 触发时 SystemUI 崩溃（pid 12410 退出，随后 13408 重启）：
  `java.lang.AbstractMethodError: abstract method "void android.hardware.TriggerEventListener.onTrigger(android.hardware.TriggerEvent)" on receiver ...DozeFix$TriggerBridge`
  - 反汇编设备 `/system/framework/framework.jar`（`classes2.dex`）确认 Android 17 (API 37) 的
    `android.hardware.TriggerEventListener.onTrigger` 参数类型是
    `android.hardware.TriggerEvent`，不是 `SensorEvent`（隐藏 API 签名变化）。
  - 修复：`stubs/android/hardware/TriggerEvent.java` 替换 `SensorEvent.java`，`TriggerBridge.onTrigger(android.hardware.TriggerEvent)`；重新构建 APK，`dexdump` 确认方法描述符为 `(Landroid/hardware/TriggerEvent;)V`。
  - 待重新安装后重测 `sns_smd`（轻晃不抬起）、遮挡距离传感器、口袋与双击。
- 当前设备：AOD 关闭、`state=DOZE`、`dpms=Off`、`lcd_on=0`、`gesture=256`，`dumpsys pocket` `isDeviceInPocket=false, proximityState=2`。

#### 7. 阶段验证清单（历史记录；已由后续实施记录覆盖）

- overlay 刷入后核对 `mScreenOffUdfpsEnabled=true`、DozeService 启动、`dumpsys dreams` 不再为 null。
- 安装 APK 并在 Vector 启用 scope `com.android.systemui`，`logcat -s DozeFix` 核对 hook、传感器注册与状态日志。
- 推送/启用 daemon 模块，核对手势模式进入/退出、双击亮屏、亮屏触控恢复、AOD 可见时保持普通模式。
- 组合验证：AOD 关闭运动触发 `DOZE_PULSING_AUTH_UI` 约 6.7s 熄灭；AOD 开启运动显示约 8s 后 `DOZE_AOD_PAUSED` 全黑；prox near 阻止/PAUSING/PAUSED；口袋遮挡；连续触发；卸载/重启回退。
- 已知风险：DPMS 在 AOD 可见/脉冲期间的实际值待实机核对；`DozeTriggers.transitionTo` 内调用 `requestState` 依赖设备 `requestState` 的队列语义（crDroid 源码已确认，设备 dex 需实测日志确认）；`AmbientDisplayConfiguration.alwaysOnEnabled(int)` 反射可能受 hidden API 策略影响（有 `Settings.Secure.getInt(doze_always_on)` 回退）。

#### 8. AOD 开启场景交互反馈与诊断（2026-12-27 20:49-20:54）

- 用户反馈（AOD 开启、`doze_always_on=1`）：
  1. 只晃动/平移、不抬起时未显示；
  2. 遮挡距离传感器后抬起未显示（符合预期）；
  3. 双击能亮屏；
  4. 静止后全黑，抬起能显示。
- 实时 logcat（`.agents/works/aod-udfps/tmp/tests/live_20_49.log`）与 `dumpsys sensorservice` 核对：
  - 用户晃动测试期间（约 20:50:13-14）`sns_smd` **没有产生任何事件**（最近事件仍为 20:44:16.074），`raiseup` 也没有事件（符合未抬起）；`DozeFix` 无 `motion(...)` 日志。
  - 20:50:13.628-14.232 `PROX_1` 连续上报 near/far，随后 20:50:14.245/20:50:14.265 两次出现 `AOD entered without motion; pausing` -> `state DOZE_AOD_PAUSED`，说明框架 `onProximityFar` 在 `DOZE_AOD_PAUSED` 自动请求 `DOZE_AOD` 未被现有 `requestState(State)` hook 拦截（没有 `blocked automatic DOZE_AOD` 日志）。
  - 推断：`DozeMachine.requestState(State)` 是 `public final` 小方法，可能被 ART 内联进 `DozeTriggers$$ExternalSyntheticLambda3.accept` 等调用方，导致方法入口 hook 不触发（libxposed API 文档 `deoptimize()` 明确提到内联场景）。
  - 设备 dex 确认 `DozeMachine.transitionTo(State,int)` 也是 `public final`（`requestState(State,int)` 亦为 public final）；所有状态转换最终都经过 `transitionTo(State,int)`，在其上增加门控更可靠。
  - 同时确认设备框架 `DozeSensors` 的 `sns_smd` TriggerSensor 为 `mConfigured=false, mRegistered=false`，不会替模块工作。
- 方案调整（待安装验证）：
  - 增加 `DozeMachine.transitionTo(State,int)` hook：目标 `DOZE_AOD`、当前 `mState` 为 `DOZE_AOD_PAUSED/PAUSING` 且 `!allowMotionAod` 时直接跳过，阻断 prox far 自动 unpause；保留原 `requestState(State)` hook 并加诊断日志。
  - 运动源扩展：除 `raiseup`、`sns_smd` 外，新增 wakeup on-change 传感器 `vivomotion`（type 66540）、`amd`（type 33171006）、`sns_tilt`（type 22）监听；事件日志附带前 4 个数值用于判断 on-change 初值/状态值；去抖从 1200ms 调整为 500ms。
  - 绑定日志增加 `stateField` 是否找到及 `readStateField()` 当前值，用于确认反射读取 `mState` 是否正常。
- 离线构建：`modules/xposed/pd2172f-doze/build.sh` 成功生成新 `build/out/modules/xposed/pd2172f-doze-0.1.0.apk`；`apksigner verify` 通过；`dexdump` 确认新增字符串/类，无 android stub 类。当时尚未安装到设备（后续已安装并验证，见第 9-12 节）。

#### 9. 新 DozeFix（21:15 重启后）实机诊断与 initial snapshot 修复

- 新 APK（含 vivomotion/amd/sns_tilt 监听 + `transitionTo` 拦截）已安装并重启（21:15:47 boot_completed，SystemUI pid 4385）。
- 实机日志确认：
  - `bound DozeTriggers instance; stateField=true current=INITIALIZED`；
  - `motion sensors registered: raiseup=true vivomotion=true amd=true sns_tilt=true sns_smd=true`；
  - 21:16:05.255 8s 超时 `AOD timeout -> DOZE_AOD_PAUSED`，10ms 后 `blocked automatic DOZE_AOD transition from DOZE_AOD_PAUSED` —— **`transitionTo(State,int)` 拦截生效**，prox far 自动 unpause 被阻断；
  - `sensorservice` 确认 DozeFix 注册 5 个传感器（sns_smd 为 TriggerSensor，其余 4 个 continuous）。
- 新发现问题：熄屏进入 INITIALIZED 注册传感器时，on-change 传感器 `amd`/`vivomotion` 立即上报当前状态快照（`amd [1,0,0,0]`、`vivomotion [2,2,0,0]`），被误判为运动，导致每次熄屏后立刻显示 8s AOD（`amd` 快照触发 `PowerManagerService: onFlip(): Face up`）。`raiseup`/`sns_tilt`/`sns_smd` 注册时无初始快照。
- 修复：`SensorSession` 对 `amd`、`vivomotion` 每个注册周期忽略第一条事件（记录 `ignored initial <source> [..]`），`raiseup`/`sns_tilt`/`sns_smd` 不忽略；去抖 500ms。
- 离线构建新 APK 成功（`build/out/modules/xposed/pd2172f-doze-0.1.0.apk`），`apksigner verify` 通过；**待安装验证**。

#### 10. 21:18 实机复测：传感器语义与 rest 事件过滤

- 新 APK（忽略初始快照）安装并重启后（21:18:15 boot_completed，SystemUI pid 4334）：
  - 21:18:53 熄屏 `INITIALIZED -> DOZE_AOD_PAUSED`，日志 `ignored initial amd [1.0,..]`、`ignored initial vivomotion [2.0,2.0,..]`。
  - 但 21:18:56.366 `vivomotion [1.0,1.0]` 仍被当作运动，触发 AOD 8s 后超时熄灭。结合 `sensorservice` 事件历史确认语义：
    - `amd`（type 33171006）values[0]：`2` = 运动开始，`1` = 运动停止（静止）；
    - `vivomotion`（type 66540）values[0]：`2` = 运动开始，`1`（含 1.00001 抖动）= 运动停止（静止）；
    - 静止时两传感器不再上报；注册后先收到初始快照（`amd 1.0`、`vivomotion 2.0`），vivomotion 还会在约 2.5s 后补一条 `1.0` 停止边沿（并非用户运动）。
  - 用户配合测试（21:21:38-21:22:36）：
    - 静止 2 分钟期间仅出现被拦截的 `blocked automatic DOZE_AOD transition from DOZE_AOD_PAUSED`（约 21:20:55/57、21:21:00/10），屏幕保持全黑；
    - 晃动/平移不抬起：`amd 2.0`、`vivomotion 2.0` 触发 `prox clear -> request DOZE_AOD`，显示约 8s（最后一条运动事件 21:21:43.847 后 21:21:51.852 超时回 `DOZE_AOD_PAUSED`）全黑；
    - 遮挡距离传感器：`amd 2.0`/`vivomotion 2.0`/`sns_smd` 均 `prox near -> drop`；但遮挡移除瞬间 `amd 1.0`（停止边沿）被当作运动，`prox clear` 后显示 AOD，属于误触发。
- 修复：新增 `isRestEvent()`，对 `amd`/`vivomotion` 的 `values[0] < 1.5` 停止边沿只允许在 `DOZE_AOD` 可见时延长 8s 超时，不作为触发运动；`raiseup`/`sns_tilt`/`sns_smd` 仍按运动处理；保留注册后首条快照忽略与 500ms 去抖。
- 离线构建成功（`build/out/modules/xposed/pd2172f-doze-0.1.0.apk`），`apksigner verify` 通过；**待安装验证**。

#### 11. 21:25 AOD 开启完整验证与 AOD 可见时遮挡处理

- 21:24:29 重启后（SystemUI pid 4430，rest 过滤版）实机结果：
  - 熄屏静止：21:24:36 `INITIALIZED -> DOZE_AOD_PAUSED`，无 `AOD shown by motion`，保持全黑；21:24:40 框架自动 `DOZE_AOD` 被 `blocked automatic DOZE_AOD transition from DOZE_AOD_PAUSED` 拦截。
  - 晃动/平移不抬起（21:25:33）：`amd 2.0` -> prox clear -> `DOZE_AOD`，`vivomotion 2.0` 与停止边沿延长，最后停止 21:25:36.768 后 21:25:44.778 超时回 `DOZE_AOD_PAUSED` 全黑（约 8s）。
  - 显示期间连续运动（21:25:46-21:26:04）：多次 `vivomotion 2/1`、`amd stop` 持续延长，最后 21:26:04.180 后 21:26:12.186 超时全黑。
  - 遮挡距离传感器后抬起/晃动（21:26:14-17）：`amd 2.0`、`vivomotion 2.0` 均 `prox near -> drop`，未显示；移开手静止期间 21:26:21 框架自动 `DOZE_AOD` 被拦截，仍全黑。
  - 显示期间遮挡距离传感器（21:26:31.211 PROX_1 near，34.819 far）：**AOD 未进入 PAUSING/PAUSED**。原因：本机 `DozeScreenState` 在 `DOZE_AOD` 时下发 `mDozeScreenState=2`（非 STATE_DOZE/SUSPEND/OFF），`DozeTriggers.onScreenState` 判定 `lowPowerStateOrOff=false`，调用 `DozeSensors.setProxListening(false)` 暂停框架 ProxSensor；`PROX_1` 事件仅来自 PocketService，`DozeTriggers$$ExternalSyntheticLambda3` 的 near->PAUSING 分支收不到事件。
  - 双击亮屏（21:26:42.614）：`WAKE_REASON_WAKE_KEY` 亮屏，`state FINISH`、`DozeTriggers destroyed; cleanup done`。
- 修复：DozeFix 自建 `PROX_1`（type 8）on-change 监听，仅在 `DOZE_AOD`（由运动显示）期间注册；near（`values[0] < maxRange/2`，默认阈值 1.0）→ `requestState(DOZE_AOD_PAUSING)`；far 不自动恢复；离开 `DOZE_AOD` 或销毁时注销。
- 离线构建成功（`build/out/modules/xposed/pd2172f-doze-0.1.0.apk`），`apksigner verify` 通过；**待安装验证**。


#### 12. AOD 关闭场景回归验证与收尾（2026-12-27 21:34-21:35）

- 经用户同意将 `doze_always_on` 改为 `0`（`doze_enabled=0`、`screen_off_udfps_enabled=null` 保持原值），亮屏再熄屏后重新进入 `DOZE`：
  - 静止 10s：无 `motion`/pulse，保持全黑。
  - 晃动/平移不抬起（21:34:38.788）：`motion(amd [2.0,..]) in DOZE alwaysOn=false` -> `requestPulse(13, false, null)` -> `DOZE_REQUEST_PULSE` -> `DOZE_PULSING_AUTH_UI`（21:34:38.797），无交互下 21:34:45.108 自动 `DOZE_PULSE_DONE` -> `DOZE`（6.31s，全黑）；21:34:48.430 再次触发同样 6.32s 后熄灭。
  - 抬起：`raiseup` 事件到达（21:34:39.734 `motion(raiseup [1.0,2.63,..]) ignored in DOZE_PULSING_AUTH_UI`）；此前 20:34/20:41 已确认单独 `raiseup` -> `requestPulse(13,false,null)` -> `DOZE_PULSING_AUTH_UI` 约 6.32s 熄灭，代码路径未变。
  - 遮挡距离传感器后抬起/晃动（21:34:55.676、57.679、58.280）：模块调用 `requestPulse(13,false,null)`，框架 `proximityCheckThenCall` 近距丢弃，未进入 pulsing；移开手保持静止不显示。
  - 双击亮屏（21:35:03）：`state FINISH` -> `DozeTriggers destroyed; cleanup done`；`daemon.log` 记录 `GESTURE enter (dpms Off): lcd_on=0 gesture=256` / `GESTURE exit (KEY_WAKEUP): lcd_on=1 gesture=0`。
  - 现场恢复：`doze_always_on=0`、`doze_enabled=0`、`screen_off_udfps_enabled=null`；`dpms=On`、`lcd_on=1`、`gesture=0`、屏幕已亮。
- AOD 开启场景回归（21:32，DozeFix 含 `PROX_1` 监听）：
  - 21:32:14 晃动显示，21:32:23 超时全黑；21:32:24 再次显示，21:32:26.243 遮挡 `AOD prox near -> DOZE_AOD_PAUSING` -> 21:32:36.260 `DOZE_AOD_PAUSED` 全黑；遮挡期间 21:32:27 运动 `prox near -> drop`；远距自动恢复被 `blocked automatic DOZE_AOD transition from DOZE_AOD_PAUSED` 拦截；21:32:44 再次晃动显示 8s 后全黑；21:33:05 双击亮屏 `FINISH` 并清理。
- 回退：经用户确认同意跳过“Vector 禁用/卸载模块回退”实测（禁用模块或 `adb uninstall` 即可回退，无需重刷分区；多次重启已确认模块重载与 `DozeTriggers destroyed; cleanup done`）。
- 最终设备安装：`pd2172f_udfps_fix` 1.2.0、DozeFix 0.1.0 APK（sha256 以最新构建为准）、Vector enabled / scope `com.android.systemui 0`；overlay `overlay.display/fod/power.pd2172f` 已启用。
- 收尾：README/模块文档已同步；`.agents/works/aod-udfps/` 归档为 `docs/notes/aod-udfps/notes.md` 并补 `docs/notes/README.md` 索引；清理 `tmp/`。

---

## 熄屏指纹图标亮度修复

日期：2026-12-27 23:33
状态：已完成（离线实现、离线验证、新 GSI 刷入与实机验证均通过，已提交并归档）

### 问题

用户反馈：熄屏状态下指纹图标亮度太低，在亮光环境几乎不可见；期望接近原厂：
AOD 关/开时，运动/抬起短暂显示指纹图标或 AOD，静默后全黑；保留口袋/距离门控、
双击亮屏、现有相机移除基线、显示颜色模式和 restore 触发器。

### 目标

在不破坏现有熄屏行为（运动/抬起短显、AOD 静默全黑、遮挡门控、双击亮屏）的前提下，
提高熄屏指纹图标 / AOD 在亮光环境下的可读性，尽量接近原厂。

### 约束

- 写设备/设置/安装新 APK 或模块前先征得用户同意；每次新 push 前再确认。
- 修复优先级：gsi-adapt overlay/静态属性 → 镜像内打包 → Xposed → KernelSU 模块。
- 不回退已有 overlay、daemon 1.2.0、DozeFix 0.1.0 行为。
- 汇报分清“已改 / 已验证 / 未验证 / 风险”；单测通过不等于实机可用。
- 复杂任务计划实时更新；所有验证完成前不提交，不留“待验证/尚未验证”字样。

### 已确认证据（只读调研）

#### 原厂资源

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

#### 当前 GSI / 设备路径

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

### 选定方案

最小改动：在 `gsi-adapt` 的 `display` overlay 中支持 float dimen 资源，并把 profile 的
`overlay/display.json` 增加：

- `dimens.config_screenBrightnessDozeFloat = 0.062992`（等效原厂整数 17）。

这样 `DisplayDeviceConfig.mDefaultDozeBrightness` 从 0.0 提升到约 0.062992，
`DozeScreenBrightness` 的默认 Doze 亮度随之提升；AOD/pulse 静默时仍由现有 Xposed
DozeFix 控制回到 `DOZE_AOD_PAUSED`/全黑，不新增 SystemUI overlay 或 Xposed 改动。
不修改 `config_screenBrightnessDoze` 整数，不修改 UDFPS HBM 资源，不动显示颜色模式、
相机属性和 restore 触发器。

### TODO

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

### 离线实现与验证记录（2026-12-27）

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

### 设备端 runtime overlay 验证结果与原因（2026-12-27）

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

### 用户确认的验证路线（2026-12-27）

- 用户选择：构建并刷入包含新静态 overlay 的 GSI 镜像后验证；先卸载临时 runtime overlay
  （已完成）。
- 正在执行 `./dev/build-device.sh` 全量构建，输出到
  `build/out/fastboot/PD2172F_EX_A_15.3.19.0.W30.V000L1-crdroid-13.1-gsi-gapps-fastboot/`，
  构建日志写到 `.agents/works/fod-brightness/tmp/build/build.log`。
- 构建完成后由用户手动刷入新包；刷入后只读检查 `dumpsys display` 与
  `cmd overlay lookup` 确认静态 overlay 生效，再实测亮度、AOD/运动触发/静默全黑、
  距离门控、双击亮屏回归。

### 新 GSI 刷入后只读验证结果（2026-12-27）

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

---

## 熄屏指纹图标 / AOD 亮度调整

日期：2026-12-28 18:42
状态：已完成（最终 0.2.2 亮度 0.6 实机验证通过并获用户确认，已归档）

### 背景

- 2026-12-27 已通过 `config_screenBrightnessDozeFloat=0.062992`（等效原厂整数 17）修复
  GSI 默认 Doze 亮度为 0；实机验证脉冲 `0.062992`、AOD 路径 `0.022992`，运动触发与
  静默全黑均正常。
- 用户反馈当前亮度仍太低，要求“直接拉到最高，反正已实现自动熄灭”。
- 2026-12-28 0.2.0 实机验证 1.0 可达且自动熄灭正常，但用户反馈“最高亮度又有点过亮，
  稍微降低点”；改为固定返回 `0.8f`（80%），版本 0.2.1 / versionCode 3。安装后确认
  staging `dozeScreenBrightness=0.8`；用户反馈“还是太亮，再降点”，改为 `0.6f`（60%），
  版本 0.2.2 / versionCode 4。

### 目标

在保留现有 DozeFix 自动熄灭、运动/抬起短显、遮挡门控、双击亮屏的前提下，把熄屏
指纹图标 / AOD 亮度提高到清晰可见且不过亮（当前取 `0.6`）。

### 约束

- 写设备/设置/安装模块或刷机前先征得用户同意。
- 修复优先级：gsi-adapt overlay/静态属性 → 镜像内打包 → Xposed → KernelSU。
- 不破坏已有 overlay、DozeFix 0.1.0、显示颜色模式、相机属性与 restore 触发器。
- 汇报分清“已改 / 已验证 / 未验证 / 风险”；完成验证前不提交。

### 已确认证据（只读调研）

#### 亮度链路与上限

- `DozeScreenBrightness.resetBrightnessToDefault()`：
  `setDozeScreenBrightness(clampToDimBrightnessForScreenOff(min(mDefaultDozeBrightness, DisplayManager.getBrightness(0))))`。
- `DisplayManager.getBrightness(0)` → `DisplayManagerService.getBrightnessInternal()` →
  `DisplayPowerController.getScreenBrightnessSetting()` →
  `DisplayBrightnessController.getScreenBrightnessSettingConstrained()`，返回用户当前
  亮度设置（设备当前 `screen_brightness=71`，换算约 `0.275`），不是 1.0。
- 因此只把 `config_screenBrightnessDozeFloat` 改为 1.0，脉冲最多也只能到当前用户亮度
  设置（约 `0.275`），仍不是最高。
- `clampToDimBrightnessForScreenOff()` 在 `INITIALIZED` + 熄屏原因 2 + 动画/DOZING 时取
  `max(0, min(brightness - mScreenBrightnessMinimumDimAmount, mScreenBrightnessDim))`；
  `mScreenBrightnessDim` 来自 `AlwaysOnDisplayPolicy.dimBrightness`
  （`config_screenBrightnessDimFloat=0.05`），`mScreenBrightnessMinimumDimAmount`
  来自 `config_screenBrightnessMinimumDimAmountFloat=0.04`。仅改这两个 dim 资源会把
  正常屏幕 Dim 行为一起拉到不暗，影响系统全局体验；且仍绕不过用户亮度设置上限。
- `DisplayDimModifier` 同样读取 `config_screenBrightnessDimFloat` 与
  `config_screenBrightnessMinimumDimAmountFloat`，故不应在 display overlay 中改大它们。
  注：复核 `DisplayDimModifier.shouldApply` 与 `DisplayPowerRequest` 常量后确认，
  `policy == 2` 是 `POLICY_DIM`（正常亮屏 Dim），`POLICY_DOZE` 是 `1`；设备当前
  `mPowerRequest.policy=DOZE`，因此 `DisplayDimModifier` 在 DOZE 下不生效，不会把
  SystemUI 请求的 `1.0` 钳到 `0.05`。先前把它当作 DOZE 钳制属于误读；SystemUI hook
  很可能已足够，待实机确认其他 clamper 是否生效。
- `config_screenBrightnessSettingMinimumFloat` 若抬高到 1.0 会破坏正常最低亮度；
  display overlay 的目标正是把最低亮度降到 4/255，因此不可行。
- SystemUI 资源中没有控制 `clampToBrightnessForScreenOff` / 用户亮度上限开关的配置项；
  系统属性 `debug.aod_brightness` 只控制是否启用调试亮度桶，不能强制 1.0。
- 设备当前 `DisplayDeviceConfig`：
  `mDefaultDozeBrightness=0.062992`、`mScreenBrightnessDozeConfig=0.062992`、
  `mScreenBrightnessDimConfig=0.05`、`mScreenBrightnessMinimumDimAmount=0.04`、
  `mDozeScaleFactor=1.0`；`DozeScreenBrightness` 的 `mDefaultDozeBrightness=0.062992`、
  `screenBrightnessDim=0.05`。
- 现有 `DozeFix`（0.1.0）仅 hook `DozeTriggers` / `DozeMachine`，不碰亮度；可直接增加
  SystemUI 侧 hook，保持自动熄灭、运动短显、遮挡门控、双击亮屏不变。

#### 选定方案

1. `gsi-adapt` 的 display overlay 保留 `config_screenBrightnessDozeFloat=0.062992` 作为
   无 Xposed 模块时的原厂基线；不修改 `config_screenBrightnessDimFloat` /
   `config_screenBrightnessMinimumDimAmountFloat` / 亮度下限，避免破坏正常 Dim 与最低亮度。
2. 更新 `modules/xposed/pd2172f/doze/hook/DozeFix.java`（0.2.2 / versionCode 4）：
   在 SystemUI 中 hook `DozeScreenBrightness.clampToDimBrightnessForScreenOff(float)`，
   固定返回 `0.6f`（0.2.0 的 `1.0f`、0.2.1 的 `0.8f` 均因体感过亮下调）。该 hook 同时覆盖
   `resetBrightnessToDefault()` 的
   `min(配置 Doze 默认亮度, 用户亮度设置)` 上限与 AOD 的 Dim 钳位，以及
   `updateBrightnessAndReady()` 的光感亮度路径（设备当前无 Doze 光感，实际主要走
   reset 路径）。DozeFix 原有的状态机与自动熄灭逻辑不变。
3. 不刷分区、不改 GSI：现有静态 overlay 已是 `.062992`；更新 Xposed 模块即可在设备上
   实机验证最高亮度。

### TODO

- [x] 确认 `DozeScreenBrightness` 实际亮度上限与 `config_screenBrightnessDozeFloat`、
  `config_screenBrightnessDimFloat`、用户亮度设置之间的关系。
- [x] 确定拉满方案（仅 DozeFloat=1.0 / 改 Dim 资源均不足或有害；采用 DozeFix
  SystemUI hook 返回 1.0f + 保留 overlay 基线）。
- [x] 修改 DozeFix hook 与版本号（0.2.0 / versionCode 2）。
- [x] 更新模块 README、模块/根 README 描述与 gsi-adapt 亮度说明。
- [x] 离线验证：构建新 APK、apksigner 校验、aapt2/dexdump 检查；确认未打包 libxposed API。
- [x] 0.2.0 实机验证：`dozeBrightnessHook`/旧日志 `maxBrightnessHook=true`，脉冲与 AOD
  显示期间 `dozeScreenBrightness=1.0`、`BrightnessEvent brt=1.0(100.0%)`，约 7–8 秒
  后自动熄灭；双击亮屏与正常亮屏自动/手动调光正常。但 1.0 体感过亮。
- [x] 按反馈将亮度改为 `0.8f`、版本升到 0.2.1 / versionCode 3，并同步 README；
  安装 0.2.1 后日志确认 `dozeBrightnessHook=0.8`、staging `dozeScreenBrightness=0.8`。
- [x] 用户反馈 0.8 仍过亮；改为 `0.6f`、版本升到 0.2.2 / versionCode 4，同步 README。
- [x] 离线构建 0.2.2、签名与 dex 检查；gsi-adapt 单测与 `git diff --check`。
- [x] 按用户要求清理注释、模块描述与 README 中的亮度数值，只保留代码中
  `DOZE_BRIGHTNESS` 作为唯一事实源；日志改为 `dozeBrightnessHook=true/false`，
  重建 0.2.2 并重装。
- [x] 实机验证 0.2.2：日志 `dozeBrightnessHook=true`，staging
  `dozeScreenBrightness=0.6`；AOD 与脉冲显示期间 `BrightnessEvent brt=0.6(91.0%)`、
  `strat=DozeBrightnessStrategy`、`policy=DOZE`；脉冲/AOD 随后均 `brt=0.0` 自动熄灭
  （脉冲约 6–12s，AOD 约 8s，均受框架现有计时控制）；遮挡传感器移动后请求 pulse
  但无 `brt=0.6` 亮度事件，未亮屏；AOD 遮挡进入 `DOZE_AOD_PAUSING` 并在约 10s 后
  `DOZE_AOD_PAUSED`；双击亮屏触发 `state FINISH` 与
  `DozeTriggers destroyed; cleanup done`；正常亮屏自动/手动调光正常。
- [x] 用户确认 0.6 亮度合适；AOD 遮挡期间出现口袋检测提示且约 10s 后熄灭，用户
  明确表示可接受、可忽略。
- [x] 验证完成后恢复 `doze_always_on=0`（已获用户同意）；`double_tap_to_wake=1`、
  `screen_brightness_mode=1` 保持原值。
- [x] 更新 tools/gsi-adapt README 中的亮度说明、开发记录归档并补索引。
- [x] 提交代码/文档/归档（全部验证完成后），清理任务工作目录。

### 实施记录

- `modules/xposed/pd2172f/doze/hook/DozeFix.java`
  - 新增 `DOZE_BRIGHTNESS` 常量作为最终亮度的唯一事实源（当前值 `0.6f`）。
  - 新增 `hookDozeBrightness(ClassLoader)`，在 `DozeScreenBrightness` 上 hook
    `clampToDimBrightnessForScreenOff(float)`，固定返回 `DOZE_BRIGHTNESS`。
  - 启动日志增加 `dozeBrightnessHook=true/false`；hook 失败仅记录日志并降级，
    不影响原有 Doze 状态机。
  - 调整 hook 安装顺序：在 DozeTriggers / DozeMachine hook 安装前登记亮度 hook，
    保持原有 `onTransition`、`destroy`、`requestState` 与自动熄灭逻辑不变。
- `modules/xposed/pd2172f/doze/module.prop`：版本更新为 `0.2.2`（`versionCode=4`），
  模块描述不再写死亮度数值。
- `modules/xposed/pd2172f/doze/build.sh`：更新 `module_desc`，不内置亮度数值。
- `modules/xposed/pd2172f/doze/README.md`：说明通过
  `DozeScreenBrightness.clampToDimBrightnessForScreenOff(float)` 固定 Doze 亮度、
  验证步骤、hook 失败降级与功耗/烧屏限制；亮度数值统一指向代码常量，不在文档复制。
- `tools/gsi-adapt/README.md`：保留 display overlay 的
  `config_screenBrightnessDozeFloat=0.062992` 作为无模块基线，说明安装 DozeFix 后
  由 SystemUI hook 请求模块设定的 Doze 亮度，不改共享 Dim 资源。
- `modules/README.md`、`README.md`、`README.en.md`：仅更新模块用途描述，不写亮度数值。
- 离线验证：`gsi-adapt` 单测 92 项全部通过；`git diff --check` 通过；
  `apksigner verify --verbose` 确认 v2/v3 签名有效；`aapt2`/`dex` 检查确认入口类、
  作用域 `com.android.systemui`、未打包 libxposed API，hook lambda 返回
  `0.6f`（`#3f19999a`），模块描述不含亮度数值。

### 实机验证（2026-12-28，0.2.2）

- 安装与重启：`adb install -r` 安装 `0.2.2`（`versionCode=4`）后仅重启 SystemUI；
  `adb logcat -d -s DozeFix` 出现
  `hooked DozeTriggers.transitionTo/destroy, DozeMachine.requestState/transitionTo, dozeBrightnessHook=true`，
  并正常注册 `raiseup`、`vivomotion`、`amd`、`sns_tilt`、`sns_smd` 传感器。
- Doze 亮度值：`dumpsys display` 的 `mPowerRequest` 为
  `dozeScreenBrightness=0.6`，`dumpsys activity service com.android.systemui/.doze.DozeService`
  为 `doze screen brightness: 0.6`。
- AOD 路径：抬手/移动触发的 `DOZE_AOD` 期间，`BrightnessEvent` 为
  `brt=0.6(91.0%), reason=doze, strat=DozeBrightnessStrategy, state=ON, policy=DOZE`；
  约 8s 后 `AOD timeout -> DOZE_AOD_PAUSED`，`brt=0.0` 回到黑屏。
- 关闭 AOD 路径：熄屏后抬手/移动触发 `requestPulse(13, false, null)` 进入
  `DOZE_PULSING_AUTH_UI`，`BrightnessEvent` 为 `brt=0.6(91.0%)`；脉冲结束后
  `DOZE_PULSE_DONE -> DOZE`，`brt=0.0`。用户确认当前亮度合适。
- 遮挡门控：AOD 显示期间近距离触发
  `AOD prox near -> DOZE_AOD_PAUSING`，随后约 10s 进入 `DOZE_AOD_PAUSED`；
  用户观察到显示口袋检测提示而非立即熄灭，移开遮挡后不立即熄灭、稍后熄灭，明确表示
  可接受并可忽略。关闭 AOD 后遮住顶部距离传感器移动，日志仍出现 `requestPulse`，
  但无 `brt=0.6` 的亮度事件，屏幕未亮。
- 双击亮屏：触发后日志出现 `state FINISH` 与
  `DozeTriggers destroyed; cleanup done`，双击亮屏正常。
- 正常亮屏路径：自动亮度事件继续由 `AutomaticBrightnessStrategy` 处理；
  手动/自动调光及 `policy=BRIGHT` 正常，`policy=DIM` 的 Dim 事件仍按原亮度工作，
  未受 Doze hook 影响。
- 设置检查与恢复：`doze_always_on` 验证 AOD 路径时临时置 1，完成后按用户授权恢复
  为 `0`；`double_tap_to_wake=1`、`screen_brightness_mode=1` 保持原值。
- 用户现场恢复确认：当前 `doze_always_on=0`、`double_tap_to_wake=1`，
  `mPowerRequest` 为 `policy=DOZE, dozeScreenBrightness=0.6, dozeScreenState=OFF`。

### 结论与限制

- 只靠 display overlay 无法突破 `DozeScreenBrightness.resetBrightnessToDefault()`
  的用户亮度设置上限；SystemUI-only hook 已实测足以将脉冲和 AOD 请求亮度设为模块
  常量，不需要修改共享 Dim 资源或 system_server。
- 后续调整亮度只需修改
  `modules/xposed/pd2172f/doze/hook/DozeFix.java` 中的 `DOZE_BRIGHTNESS`，注释、
  模块描述与 README 不再保存该数值。
- 亮度 hook 依赖 AOSP `DozeScreenBrightness.clampToDimBrightnessForScreenOff(float)`；
  GSI 更新后若方法签名变化，会记录 `dozeBrightnessHook=false` 并退回 overlay 的
  Doze 默认亮度。
- 熄屏显示期间亮度高于默认 Doze 亮度，功耗与烧屏风险仍高于原始基线；自动熄灭、
  遮挡门控与双击亮屏仍生效。
- AOD 可见期间近距遮挡会先进入 `DOZE_AOD_PAUSING` 并可能显示框架口袋检测提示，
  约 10s 后才进入 `DOZE_AOD_PAUSED`；这是现有 SystemUI 行为，用户已确认接受。
- 未刷分区、未改 GSI、未动 display overlay 的 Doze 基线与其他模块配置。
后续修复见续篇：[record-2.md](record-2.md)（2026-12-31，自然熄屏后立即晃动时 AOD 时钟与指纹图标同时出现）。
