# PD2172F UDFPS 录入 / 解锁修复（KernelSU 模块）

修复 iQOO 9 Pro（PD2172F）在 crDroid 13.1 / Android 17 GSI 上的屏下指纹**录入与解锁**。

## 原理

GSI 没有原厂 `FingerprintUI`，没人向 vivo 指纹 HAL 发送 HIDL 命令 `32534`。
HAL 的 `readEvent()` 因此永远等不到 sensor DOWN/UP，录入必定 59s `ERROR_TIMEOUT`。

实测发现：

- 专用指纹输入设备 `vivo_ts_fp` / `vivo_fp` 在这套固件/内核上**无事件**（qbt 通道未上报）。
- 但主触摸屏 `vivo_ts`（`/dev/input/event4`）有精确的 DOWN/UP 和坐标。
- 原厂 `FingerprintUI` 的 `H1.c.b()` 就是发 32534 的代理。

模块启动一个 root daemon，读 `/dev/input/event4`，检测到真实手指 DOWN/UP 时，
立即反射调用原厂 dex 的 `H1.c.b(32534, state, 0, "x y")`，把真实触摸转成 HAL 能懂的事件。
录入与解锁共用这条链。

## 触摸门控

daemon 只转发同时满足以下条件的触摸，其余触摸静默忽略：不调用 HAL，也不写逐次日志。

- 落点在运行时 `config_udfps_sensor_props` 定义的传感器圆内（物理像素）。
  启动时用 `cmd overlay lookup android android:array/config_udfps_sensor_props` 读取；
  可用环境变量 `UDFPS_SENSOR_PROPS=x,y,r` 覆盖。
- 亮屏：`dumpsys power` 的 `mWakefulness=Awake`。
- 且处于以下任一界面：
  - 锁屏显示中（`dumpsys window` 的 `isKeyguardShowing=true`）；
  - Settings 指纹录入界面在前台（`mFocusedApp` 为 `com.android.settings`，类名包含
    `FingerprintEnroll`）；
  - 指纹验证会话进行中：`dumpsys biometric` 的 `CurrentSession` 非 null、未取消，
    且 `Eligible` 含 `modality 2` 的指纹传感器 ID；或 `dumpsys fingerprint` 的
    `Current operation` 是运行中（`State: 2`）的 `FingerprintAuthenticationClient`
    （Settings 指纹验证界面走这条路径，此时 `CurrentSession` 可能为 null）。

录入在 Settings 中本来就不在锁屏状态，因此判断条件是“亮屏 &&（锁屏 || 录入界面 ||
指纹验证会话）”。每个触摸在首帧有效坐标时只判定一次；圆外按压不产生 DOWN，也不会
产生孤立的 UP；已转发 DOWN 的触摸即使随后滑出区域，仍会补发 UP 以闭合 HAL 序列。

## ⚠️ 原厂指纹图标位置偏低

原厂 `vivo-res.apk` 的图标画在物理 y≈2684，但真实传感器有效区在 y≈2461~2616，
图标**偏低**约 150 物理像素。按图标中心 coverage 只有 35~43（采不到图像）；
按图标上方 y≈2500 时 coverage 91~99（录入成功）。

`tools/gsi-adapt` 已把 `config_udfps_sensor_props` y 改为 **2500**，让 SystemUI 图标
画到真实传感器位置；刷入该 overlay 后按图标中心即可录入。模块本身不改图标，
只按真实触摸坐标触发，任何复刻方案都要按实体传感器位置，不能假设图标中心。

## 状态

**录入与解锁实机验证通过**（2026-12-09，旧版全屏转发）：

- 录入：`count` 0 → 1，`onEnrollResult(fid=..., gid=0, rem=0)`，`BiometricLogger: Enrolled!`
- 解锁：`keyguard unlocked`、`keyguardShowing=false`

**触摸门控实机验证通过**（2026-12-18，1.1.0）：

- 模块经 `ksud module install` 安装并重启后，daemon 正常启动，读取传感器几何
  `(720,2500) r=127`。
- 亮屏锁屏：传感器内物理触摸被转发并解锁；锁屏下区域外注入坐标不产生日志。
- 亮屏普通应用：传感器内注入坐标不产生日志。
- Settings 指纹录入界面（`FingerprintEnrollEnrolling`）：区域外注入不产生日志，
  传感器内注入产生 DOWN/UP（`720 2500`）；退出后指纹数量保持 2，未完成新录入。
- 休眠熄屏：传感器内注入不产生日志。

**Settings 指纹验证修复与验证通过**（2026-12-18，1.1.1）：

- 现象：1.1.0 在 Settings 已录入指纹的验证界面按传感器无反应。此时
  `dumpsys biometric` 的 `CurrentSession: null`，但 `dumpsys fingerprint` 显示
  `Current operation: ...FingerprintAuthenticationClient..., State: 2`。
- 修复：门控增加上述 `Current operation` 运行中判定，版本升至 `1.1.1 / versionCode 3`。
- 安装 1.1.1 并重启后进入 Settings 指纹验证界面，确认验证会话运行中；用户按压传感器
  完成验证（`authEndedFor ... requestId=3, wasSuccessful=true`），daemon 日志记录
  转发 #6~#10。验证结束后 `Fps state: 0`，在 Settings 页面注入传感器内坐标不再产生
  日志。
- 应用内 BiometricPrompt（Authenticator `PrivacyScreenLockActivity`）：确认
  `dumpsys biometric` 的 `CurrentSession` 非 null、`Eligible:{0}`；区域外注入日志
  不增长，用户按压传感器完成验证（`authEndedFor ... requestId=6, wasSuccessful=true`，
  日志 #62），弹框关闭后 `CurrentSession: null`；普通页面注入传感器内坐标日志保持
  252 行不增长，指纹数量仍为 `count=2`。
- 主机侧解析/判定测试 30 项与离线构建通过。

## 依赖

- KernelSU（模块以 root 运行 `app_process` 读取 input 设备）
- 原厂 `FingerprintUI` 的 `classes.dex`（`dex/fpui.dex`）
  - 固件派生文件，**不入库**；由仓库统一的 `dev/prepare-inputs.sh` 从 release
    下载资产 `fpui-dex-pd2172f-a15.dex`。
  - 来源底包 `PD2172F_EX_A_15.3.19.0.W30.V000L1`（见 release notes）；换固件后需更新资产。
- 主触摸屏必须是 `/dev/input/event4`。若机型/内核不同，需改 `AutoEnroll.java` 里的设备路径。

## 构建与安装

`fpui.dex` 由 `dev/prepare-inputs.sh` 下载到 `build/input/udfps-fix/`，
构建全程离线、不接设备。模块刷机后手动安装：

```sh
# 仓库根目录：拉起资源（首次或换机器后）
./dev/prepare-inputs.sh

# 构建模块 dex
D8=/path/to/android-sdk/build-tools/37.0.0/d8 modules/kernelsu/pd2172f-udfps/build.sh

# 安装：
# 用 KernelSU Manager -> Install from storage 安装 build/out/modules/kernelsu/ 下的 zip
```

底包升级后需重新提取 `fpui.dex`、替换 release 资产 `fpui-dex-pd2172f-a15.dex`，
并更新 `dev/prepare-inputs.sh` 里的 `FPUI_BASE`（来源标注）与 `FPUI_SHA256`。

重启后检查 daemon：

```sh
adb shell 'cat /data/adb/modules/pd2172f_udfps_fix/daemon.log'
# 应看到 LISTENING forever... 及 proxy=... 
```

`service.sh` 用 `/proc/<pid>/cmdline` 里的 `AutoEnroll` 判断 daemon 是否已在运行，
不只看 PID 是否存在。`daemon.pid` 会跨重启保留，若只做 `kill -0`，重启后旧 PID
可能已被别的进程复用，脚本会误以为 daemon 在跑而整次开机都不启动。

## 模块状态

daemon 状态会写到 `module.prop` 的 `description` 开头，KernelSU Manager 的模块
列表可直接看到：

- `[starting]`：开机脚本已运行，daemon 正在拉起；
- `[running, PID N]`：daemon 在跑；
- `[stopped, ...]`：daemon 不在，方括号里是最近一次退出的时间与退出码；
- `, restarted xN`：本次开机以来异常退出并被自动拉起的次数。

daemon 由 `service.sh` 里的 supervisor 监管，异常退出后 5 秒自动重启，不需要
手动重启手机。退出码和最后 20 行日志追加到 `crash.log`（上限 4 KiB）。

## 日志

daemon 输出写到模块目录的 `daemon.log`，只记录已转发的 DOWN/UP；被门控忽略的触摸
不写日志。日志会自动轮转，不会无限增长：

- 开机时上一份日志转存为 `daemon.log.1`，新日志从空开始。
- 运行中每 5 分钟检查一次，超过 `LOG_MAX_KB`（默认 1024，即 1 MiB）就把当前日志
  复制为 `daemon.log.1` 并原地清空；模块最多占用约 2 MiB。
- 异常退出的记录追加到 `crash.log`（时间、退出码、最后 20 行日志），超过 4 KiB
  只保留最新部分。
- 查看：`adb shell 'tail -n 50 /data/adb/modules/pd2172f_udfps_fix/daemon.log'`
- 手动清空（daemon 运行中也可安全执行，不打断日志写入）：
  `adb shell 'su -c ": > /data/adb/modules/pd2172f_udfps_fix/daemon.log"'`

不要用 `rm` 删运行中的日志文件：daemon 持有打开的描述符，删除后不会自动重建，
日志会丢失到下次重启。

## 验证

1. 设置 → 指纹录入，按**图标中心区域**多次，应能完成录入。
2. `dumpsys fingerprint | grep count`，录入后应为 1。
3. 锁屏亮屏后按同一区域，应解锁。
4. 在普通应用界面或传感器区域外按压，`daemon.log` 不应新增 DOWN/UP。

## 回滚

在 KernelSU Manager 禁用/删除模块，或删除 `/data/adb/modules/pd2172f_udfps_fix/` 后重启。
模块不写任何分区、不改系统文件，仅运行时读 input + 调 HAL。

## 已知限制

- 依赖原厂 `fpui.dex` 的内部类名 `H1.c`（混淆名），固件大版本更新后可能失效，需重新提取并核对。
- 首帧 `(0,0)` 误触发已过滤；传感器圆外与未处于录入/验证界面的触摸也会被静默忽略。
  若门控后仍误触，检查 `daemon.log` 的 DOWN/UP 坐标与当时的 `dumpsys` 状态。
- 门控依赖 `dumpsys power` / `window` / `biometric` / `fingerprint` 的输出格式和运行时
  overlay；传感器几何读取失败时 daemon 会重试后退出，指纹会话解析失败按不放行处理。
  按压传感器区域时状态查询会带来约 0.2s 延迟。
- daemon 异常退出会自动重启并记录到 `crash.log`；若反复重启，模块描述会显示
  `restarted xN`，请检查该日志。
