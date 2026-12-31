# PD2172F Flashlight Brightness Fix（Xposed 模块）

在 PD2172F GSI 上开放手电筒 10 档亮度调节，并让 QS 磁贴、锁屏快捷开关与熄屏电源
长按三处的开关状态和图标保持同步。实际 torch sysfs 写入由同任务线的 KernelSU
模块 `modules/kernelsu/pd2172f/flashlight/` 完成。

## 原理

vendor camera HAL 只上报 `FLASH_INFO_STRENGTH_MAXIMUM_LEVEL=1`，直接调用
`CameraManager.turnOnTorchWithStrengthLevel()` 会报 `Camera "0" has no flashlight`。
模块作用域为 `com.android.systemui` 与 `system`：

- SystemUI 侧：
  - 将 `CameraCharacteristics` 的强度上限/默认档位改为 10 / 5，使新架构
    `FlashlightRepositoryImpl` 与旧 `FlashlightControllerImpl` 都显示 10 档。
  - 拦截 `FlashlightRepositoryImpl` 的开关/档位协程及 `CameraManager` torch 调用，
    不再请求 vendor camera service，改为维护插件侧权威状态。
  - 写入 `Settings.System flashlight_brightness`（归一化 `level / 10`）与
    `Settings.Secure flashlight_enabled`（0 / 1）。
  - 拦截 torch 回调并始终派发权威 `Level` 状态，同时同步 legacy controller 与
    锁屏快捷开关；忽略真实 camera service 的 `onTorchModeUnavailable` 事件。
  - 注册 `ContentObserver` 监听上述两个设置，外部变化时同步 QS 与锁屏状态。
- system_server 侧：
  - 在 `PhoneWindowManager.toggleTorch()` 执行前按 `flashlight_enabled` 同步
    `mTorchEnabled`，保留原超时关闭逻辑。
  - 仅拦截来自 `PhoneWindowManager` 的 `CameraManager.setTorchMode()`，改写
    `flashlight_enabled` 设置而不调用 camera service，使熄屏电源长按与 QS 同步。

## 依赖

- KernelSU + **zygisksu** + **Vector 2.2+**（libxposed API 102）。
- Vector 作用域：**`com.android.systemui`**、**`system`**。
- 同任务线 KernelSU 模块 `modules/kernelsu/pd2172f/flashlight/`，负责读取设置并写
  `/sys/class/leds/led:torch_0/brightness`、`led:switch_0/brightness`。

## 构建与安装

```sh
modules/xposed/pd2172f/flashlight/build.sh
# 产物：build/out/modules/xposed/pd2172f-flashlight-<版本>.apk
adb install -r build/out/modules/xposed/pd2172f-flashlight-<版本>.apk
```

产物是标准 Xposed 模块 APK（libxposed API 102），用 `adb install` 安装为普通应用，
不是 KernelSU 模块。离线构建使用 `modules/common/libxposed-api-stubs/` 与模块
`stubs/` 下的最小 Android 编译期 stub；stub 只参与 javac，不进入 dex。签名复用
gsi-adapt 的 `~/.config/iqoo-vivo-fastboot/gsi-adapt.p12`（可用 `XPOSED_KEYSTORE`
覆盖）。

安装后用 Vector CLI 或管理器启用模块，并确认两个作用域：

```sh
/data/adb/modules/zygisk_vector/cli modules enable io.github.<owner>.<project>.xposed.flashlightfix.pd2172f
/data/adb/modules/zygisk_vector/cli scope set io.github.<owner>.<project>.xposed.flashlightfix.pd2172f com.android.systemui/0
/data/adb/modules/zygisk_vector/cli scope set io.github.<owner>.<project>.xposed.flashlightfix.pd2172f system/0
```

同时安装并启用 KernelSU bridge 模块，重启后生效。

## 验证

1. Vector 中模块为 enabled，作用域包含 `com.android.systemui/0` 与 `system/0`。
2. `adb shell 'su -c "dumpsys activity service com.android.systemui/.SystemUIService"'`
   中可见 `flashlightInfo=LoadedSuccessfully(cameraId=0, defaultLevel=5, maxLevel=10)`
   与 `state=Level(...)`。
3. 下拉 QS，长按手电筒磁贴出现 10 档滑块；拖动时实际亮度变化，设置
   `flashlight_brightness` 随档位变化。
4. QS、锁屏快捷开关、熄屏电源长按三处的开关状态与图标同步。
5. 系统相机与 AGC 相机拍照闪光灯、录像补光正常；使用后 QS 手电筒仍能点亮和关闭。
6. `adb shell 'su -c "cat /data/adb/modules/pd2172f_flashlight_bridge/daemon.log"'`
   可见 `on level=N/10 -> V` / `off`，且关闭后 `torch_0`、`switch_0` 的 trigger
   仍为 `torch0_trigger`、`switch0_trigger`。

实现过程、根因与验证记录见
[任务记录](../../../../docs/records/pd2172f-flashlight/record.md)。

## 回滚

在 Vector 中禁用或卸载本模块，并禁用/删除 KernelSU bridge 后重启；如需清理持久化
设置，删除 `flashlight_brightness` 与 `flashlight_enabled`。

## 已知限制

- hook 依赖当前 GSI 的 `FlashlightRepositoryImpl`、`FlashlightControllerImpl`、
  `CameraManager` 与 `PhoneWindowManager` 类/方法签名；GSI 更新后若签名变化需同步
  调整，安装失败时记录日志并退回原行为。
- 仅开放 10 档亮度，档位映射为 `level / 10` 与 sysfs `round(level * 500 / 10)`；
  仅适配 PD2172F 的 PM8350C `torch_0` 通道。
- 模块本身不能写 root sysfs，必须配合 KernelSU bridge；只启用 Xposed 时 UI 状态
  会变化但灯不会亮。
- 相机闪光灯与手电筒共用 LED 驱动；bridge 关闭时恢复 trigger 绑定以避免影响相机，
  但相机应用点亮闪光灯不经过本模块，二者同时使用仍可能互相覆盖。
