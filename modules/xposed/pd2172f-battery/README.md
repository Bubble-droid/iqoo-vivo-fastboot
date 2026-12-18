# PD2172F 双电芯电池信息修复（Xposed 模块）

修复 iQOO 9 Pro（PD2172F）在 GSI 上把双电芯电池显示成
`设计 4150 mAh / 最大 1969 mAh (47%)`、主页剩余电量只有半包尺度的问题。

## 原理

health HAL 把满充 `charge_full` 按**单芯**尺度上报（约 1969 mAh），而设计容量
`charge_full_design` 是**整包**尺度（约 4150 mAh）。AOSP 直接相除得到 47%，
原厂 UI 走自己的 fuel-gauge 节点，所以原厂 ROM 不暴露。

模块 hook `com.android.server.BatteryService.update(HealthInfo)`（before，
libxposed API 102），在 HAL 对象存入 `mHealthInfo` 前改写三个字段：

| 字段 | 处理 |
| --- | --- |
| `batteryFullChargeUah` | ×2，改为整包尺度的当前最大容量 |
| `batteryChargeCounterUah` | ×2，让主页剩余 mAh 与最大容量同尺度 |
| `batteryFullChargeDesignCapacityUah` | 设为官方 4700 mAh，从 `PowerProfile(Context).getBatteryCapacity()` 动态读取；失败时回退 4700000 µAh |

`batteryLevel`（独立 SOC 字段）和 `batteryVoltageMillivolts`（HAL 已报单芯值）
保持不变。模块用 `WeakHashMap` 记录每个 `HealthInfo` 上次写入的值，重复回调
不会累积放大。

## 状态

实机验证通过（crDroid 13.1 GSI / Android 17）：设置页显示
`设计 4700 mAh / 最大 3958 mAh (84%)`，主页 `98% / 3474 mAh`，
`dumpsys battery` 的 Maximum / Design / Charge counter 均为整包尺度。

## 依赖

- KernelSU + zygisksu + Vector 2.2+（libxposed API 102）
- Vector 作用域：`system`（system_server）
- 构建输入：`build/input/gsi-adapt/framework-res.apk`（由
  `dev/prepare-inputs.sh` 从 GSI 提取）
- APK 签名密钥：`$XDG_CONFIG_HOME/iqoo-vivo-fastboot/gsi-adapt.p12` 及其
  `.pass`（由 `dev/generate-keys.sh` 生成，或用 `tools/gsi-adapt` 生成）
- 工具链：`javac`、`d8`、`aapt2`、`apksigner`

## 构建与安装

```sh
./dev/prepare-inputs.sh
modules/xposed/pd2172f-battery/build.sh
adb install -r build/out/modules/xposed/pd2172f-battery-<版本>.apk
```

版本号取自 `module.prop`。安装后在 Vector 中启用模块，确认作用域为
`system`（system_server）；新装模块若未自动填入，用 `vector-cli scope set`
设置后重启。`dev/build-device.sh` 也会在资源备齐后自动构建本模块。

## 验证

```sh
adb shell dumpsys battery | grep -E 'level|Charge counter|Maximum|Design'
adb logcat -s BatteryFix
```

预期：设计 4700 mAh，最大容量与剩余电量为整包尺度，百分比正常；日志出现
`hooked BatteryService.update` 与容量改写记录。

## 限制

- `batterystats` 的 `Estimated battery capacity` 是历史学习值，需一次完整充放电收敛。
- 快充档位、功率与温控属于 vendor/内核硬件层，本模块只修信息显示与耗电统计基准。
- 未在原厂 ROM 实机核对设置页数字。

## 文件

- `hook/BatteryFix.java`：hook 实现
- `build.sh`：离线构建与签名脚本
- `module.prop`：模块元数据（版本、描述）

实现过程、反编译依据与坑见
[开发记录](../../../docs/notes/pd2172f-battery/notes.md)。
