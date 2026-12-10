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

## ⚠️ 原厂指纹图标位置偏低

原厂 `vivo-res.apk` 的图标画在物理 y≈2684，但真实传感器有效区在 y≈2461~2616，
图标**偏低**约 150 物理像素。按图标中心 coverage 只有 35~43（采不到图像）；
按图标上方 y≈2500 时 coverage 91~99（录入成功）。

`tools/gsi-adapt` 已把 `config_udfps_sensor_props` y 改为 **2500**，让 SystemUI 图标
画到真实传感器位置；刷入该 overlay 后按图标中心即可录入。模块本身不改图标，
只按真实触摸坐标触发，任何复刻方案都要按实体传感器位置，不能假设图标中心。

## 状态

**实机验证通过**（2026-12-09）：

- 录入：`count` 0 → 1，`onEnrollResult(fid=..., gid=0, rem=0)`，`BiometricLogger: Enrolled!`
- 解锁：`keyguard unlocked`、`keyguardShowing=false`

## 依赖

- KernelSU（模块以 root 运行 `app_process` 读取 input 设备）
- 原厂 `FingerprintUI` 的 `classes.dex`（`dex/fpui.dex`）
  - 固件派生文件，**不入库**；由仓库统一的 `dev/prepare-inputs.sh` 从 release
    下载资产 `fpui-dex-pd2172f-a15.dex`。
  - 来源底包 `PD2172F_EX_A_15.3.19.0.W30.V000L1`（见 release notes）；换固件后需更新资产。
- 主触摸屏必须是 `/dev/input/event4`。若机型/内核不同，需改 `AutoEnroll.java` 里的设备路径。

## 构建与安装

`fpui.dex` 由 `dev/prepare-inputs.sh` 下载到 `.agents/resources/udfps-fix/`，
构建全程离线、不接设备。模块刷机后手动安装：

```sh
# 仓库根目录：拉起资源（首次或换机器后）
./dev/prepare-inputs.sh

# 构建模块 dex
D8=/path/to/android-sdk/build-tools/37.0.0/d8 modules/kernelsu/pd2172f-fix/build.sh

# 安装方式（二选一）：
# 1) KernelSU Manager: 从本地安装本目录为模块
# 2) 手动复制到模块目录后重启（adb push 需先落到 shell 可写目录再 su cp）：
adb push . /data/local/tmp/pd2172f-mod/
adb shell 'su -c "cp -r /data/local/tmp/pd2172f-mod/* /data/adb/modules/pd2172f_fix_udfps/ && chmod 755 /data/adb/modules/pd2172f_fix_udfps/service.sh"'
adb reboot
```

底包升级后需重新提取 `fpui.dex`、替换 release 资产 `fpui-dex-pd2172f-a15.dex`，
并更新 `dev/prepare-inputs.sh` 里的 `FPUI_BASE`（来源标注）与 `FPUI_SHA256`。

重启后检查 daemon：

```sh
adb shell 'cat /data/adb/modules/pd2172f_fix_udfps/daemon.log'
# 应看到 LISTENING forever... 及 proxy=... 
```

## 日志

daemon 输出写到模块目录的 `daemon.log`，每次触摸一行 DOWN/UP。日志会自动轮转，
不会无限增长：

- 开机时上一份日志转存为 `daemon.log.1`，新日志从空开始。
- 运行中每 5 分钟检查一次，超过 `LOG_MAX_KB`（默认 1024，即 1 MiB）就把当前日志
  复制为 `daemon.log.1` 并原地清空；模块最多占用约 2 MiB。
- 查看：`adb shell 'tail -n 50 /data/adb/modules/pd2172f_fix_udfps/daemon.log'`
- 手动清空（daemon 运行中也可安全执行，不打断日志写入）：
  `adb shell 'su -c ": > /data/adb/modules/pd2172f_fix_udfps/daemon.log"'`

不要用 `rm` 删运行中的日志文件：daemon 持有打开的描述符，删除后不会自动重建，
日志会丢失到下次重启。

## 验证

1. 设置 → 指纹录入，按**图标中心区域**多次，应能完成录入。
2. `dumpsys fingerprint | grep count`，录入后应为 1。
3. 锁屏亮屏后按同一区域，应解锁。

## 回滚

在 KernelSU Manager 禁用/删除模块，或删除 `/data/adb/modules/pd2172f_fix_udfps/` 后重启。
模块不写任何分区、不改系统文件，仅运行时读 input + 调 HAL。

## 已知限制

- 依赖原厂 `fpui.dex` 的内部类名 `H1.c`（混淆名），固件大版本更新后可能失效，需重新提取并核对。
- 首帧 `(0,0)` 误触发已过滤；若出现误触，可检查 daemon.log 的 DOWN/UP 坐标。
- 解锁依赖 daemon 常驻；进程被杀后需重启（service.sh 仅开机启动一次）。
