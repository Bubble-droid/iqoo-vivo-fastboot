# iQOO 9 Pro（PD2172F）GSI 屏下指纹录入与解锁修复

目标读者：需要在其他 vivo/iQOO 机型或 GSI 上复刻 UDFPS 修复的人。
本文记录从根因定位到实机验证的完整链路，以及最终的交付形态。

状态：**录入与解锁均实机验证通过**（2026-12-09）；2026-12-10 刷入修正图标几何的
overlay 后，按图标中心即可正确触发传感器，全链闭环。

本文合并了早期两份工作记录（`fod-fix`：overlay 几何修复与 FOD 场景位排查；
`udfps-enroll`：cmd 32534 根因与交付）的最终结论。

---

## 1. 症状与目标

设备：iQOO 9 Pro（PD2172F，taro，vndk 32），crDroid 13.1 / Android 17 GSI，KernelSU root。

- 指纹录入必定卡住，59s 后 `ERROR_TIMEOUT`（code 3）。
- 无法用指纹解锁。
- `dumpsys fingerprint`：`Fps state` 正常，但 `prints count=0`；HAL 日志 `evSensor` 恒为 0。

目标：让录入能完成（count+1）、解锁成功，且不改 GSI system 分区、模块可装可卸。

---

## 2. 根因

问题由**两个独立缺陷**叠加，必须分别修复：

1. **framework/SystemUI 不识别屏下指纹**（图标不显示、不注册 UDFPS 触摸）——
   GSI 的 `config_udfps_sensor_props` 为空。修复见第 3 节（gsi-adapt overlay）。
2. **即使识别了也无法录入**——没人向 vivo HAL 发 cmd 32534，sensor 事件永远不产生。
   相关排查见第 4 节（FOD 场景位），修复见第 5 节（root daemon）。本节先讲 cmd 32534 的根因。

### 2.1 framework 为何把空数组判成后置传感器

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

### 2.2 cmd 32534：HAL sensor DOWN/UP 的唯一来源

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

### 关键判别：40000 不是主入口

早期误判 `40000 (CMD_ON_TOUCH)` 是触摸主入口。从运行中的 HAL 进程内存读虚表实测确认：

- `qfp_set_touch_info`（40000 调用）尾部走 `vptr+0x1e0` = `updateCoordsCache`，**不写 eventfd**。
- `qfp_screen_event`（32534 调用）走 `vptr+0x1d0` = `setFingerState`，**才写 eventfd**。

即 **32534 是唯一写 eventfd 的路径**，40000 只更新坐标缓存。

### 静态分析踩坑

`libqfs2630_hal.so` 的 `.rela.dyn` 是 APS2 打包格式，静态解析器反复失败。
改用 `dd if=/proc/<pid>/mem` 读运行中虚表才拿到真实槽位。教训：遇到厂商自定义重定位格式，
直接读进程内存比死磕静态解析可靠。

---

## 3. 修复一：gsi-adapt overlay 让 SystemUI 识别 UDFPS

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

### 已知但不必修的差异

- AOSP 把 UDFPS 识别为 `TYPE_UDFPS_OPTICAL`（3），本机 HAL 是超声波
  （`udfp_qcom_qfs2630`，QBT）。`isOptical()` 只影响 illuminate/HBM 与动画，
  录入/解锁本身不受影响。
- `config_udfps_touch_detection_options` 沿用 GSI 默认，实测触摸判定正常。

---

## 4. 插曲：FOD 场景位系统（确认不是录入主因）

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

## 5. 修复二：root daemon 转触摸事件

### 为什么不用 Xposed / 自包含 HIDL

- Xposed hook SystemUI 需重新验证 hook 点，且 SystemUI（system uid）读不了 `/dev/input`（0660 root:input）。
- 自包含复刻 HIDL proxy（`HwParcel` + `IHwBinder.transact`）在 Android 17 上反复踩坑：
  `HwRemoteBinder` 不实现 `android.os.IBinder`，4 参数 `HwParcel` transact 在 native 层抛
  `IllegalArgumentException`。放弃了去原厂 dex 依赖的尝试。

最可靠且唯一实测成功的路径：**root 下 `app_process` 读 input + 反射原厂 dex 的类**。

### daemon 逻辑（AutoEnroll.java）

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

### 触摸区域与状态门控（2026-12-18）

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

### 原厂命令语义（实测）

- `extras=0` → `setFingerState(0)` → `read sensor 1 DOWN` → `Finger event 3`
- `extras=1` → `setFingerState(1)` → `read sensor 0 UP` → `Finger event 4`
- `enroll result -2/-3` 是正常中间态；连续几次后 `enroll result 1` + `commit result 0` 完成。
- `asp_detect 24 / aiq_score` 非零 = 采到真实图像。

---

## 6. ⚠️ 关键事实：原厂图标位置偏低（已在 gsi-adapt 修正）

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

## 7. 验证证据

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

### 触摸门控实机验证（2026-12-18，1.1.0）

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

### Settings 指纹验证修复与验证（2026-12-18，1.1.1）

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

### 熄屏非口袋转发验证（2026-12-18，1.1.2）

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

## 8. 交付形态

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

## 9. 能否集成进 GSI system 分区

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

## 10. 约束与风险

- 依赖原厂 `fpui.dex` 内部混淆类名 `H1.c`，固件大版本更新后需重新提取并核对。
- daemon 需 root 读 input 设备；机型/内核不同需改 `AutoEnroll.java` 中的设备路径。
- daemon 由 supervisor 监管，异常退出会自动重启并写入 `crash.log`（上限 4 KiB）；
  描述里的 `restarted xN` 持续增长时应检查该日志。
- `daemon.pid` 跨重启保留，启动判断必须校验 `/proc/<pid>/cmdline` 而不是只看 PID，
  否则重启后 PID 被复用会让整次开机跳过 daemon。
- 门控依赖 `dumpsys power` / `window` / `biometric` / `fingerprint` 的输出格式；
  传感器几何读取失败时 daemon 会重试后退出，指纹会话解析失败按不放行处理。
- 不写任何分区、不改系统文件，仅运行时读 input + 调 HAL。
