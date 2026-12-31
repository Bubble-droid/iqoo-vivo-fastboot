# PD2172F Flashlight Brightness Bridge（KernelSU 模块）

PD2172F GSI 手电筒亮度调节的 root bridge：监听 SystemUI 写入的亮度档位，
映射到 PM8350C torch sysfs。需与同任务线的 Xposed 模块
`modules/xposed/pd2172f/flashlight/` 配合使用。

## 原理

vendor camera HAL 只上报 `FLASH_INFO_STRENGTH_MAXIMUM_LEVEL=1`，
`CameraManager.turnOnTorchWithStrengthLevel()` 会报 `Camera "0" has no flashlight`；
GSI 侧 `lights` HAL 不提供 torch 节点，因此必须由 root 直接写
`/sys/class/leds/led:torch_0/brightness`（max 500）。

Xposed 模块在 SystemUI 中开放 10 档滑块，并把开关与档位写入：

- `Settings.System flashlight_brightness`：归一化浮点 `level / 10`
- `Settings.Secure flashlight_enabled`：0 / 1

daemon 轮询 `/system/bin/cmd settings get` 读取两个设置，变化时把档位换算为
`round(level * 500 / 10)` 写入 `led:torch_0/brightness`，再把
`led:switch_0/brightness` 从 0 置为 1 触发 `leds-qti-flash` 的 strobe 点亮。

关闭时只清零 `torch_0` 与 `switch_0`，不写 `torch_1..5`。由于向 LED `brightness`
写 0 会让 LED 核心解绑 active trigger，bridge 在清零前读取 `trigger` 文件中的
`[active]` 名称，清零后写回同名 trigger，避免 `torch0_trigger` / `switch0_trigger`
解绑导致相机闪光、录像补光和 stock QS 手电筒失效。

## 构建与安装

```sh
D8=/path/to/d8 modules/kernelsu/pd2172f/flashlight/build.sh
# 产物：build/out/modules/kernelsu/pd2172f-flashlight-<版本>.zip
```

在 KernelSU Manager 中从存储安装该 zip 后重启；模块不修改系统分区。

`service.sh` 由构建脚本从共享模板生成，负责单实例启动、daemon 监管和状态展示。

## 模块状态

daemon 状态会写到 `module.prop` 的 `description` 开头，KernelSU Manager 的模块
列表可直接看到：

- `[starting]`：开机脚本已运行，daemon 正在拉起；
- `[running, PID N]`：daemon 在跑；
- `[stopped, ...]`：daemon 不在，方括号里是最近一次退出的时间与退出码；
- `, restarted xN`：本次开机以来异常退出并被自动拉起的次数。

daemon 由 supervisor 监管，异常退出后 5 秒自动重启。退出码和最后 20 行日志追加到
`crash.log`（上限 4 KiB）。`daemon.log` 开机时转存为 `daemon.log.1`，运行中每
5 分钟检查一次，超过 `LOG_MAX_KB`（默认 256 KiB）时复制到 `daemon.log.1` 并原地
清空。

实现过程、根因与验证记录见
[任务记录](../../../../docs/records/pd2172f-flashlight/record.md)。

## 验证

1. 重启后 `adb shell 'cat /data/adb/modules/pd2172f_flashlight_bridge/daemon.log'`
   显示 `starting`，并在切换手电筒时输出 `on level=N/10 -> V` / `off`。
2. 下拉 QS，长按手电筒磁贴，拖动滑块应有 10 档，`dumpsys media.camera` 与
   `cat /sys/class/leds/led:torch_0/brightness` 随档位变化。
3. 关闭手电筒后 `torch_0` / `switch_0` 为 0，且两者的 active trigger 仍为
   `torch0_trigger` / `switch0_trigger`；系统相机与 AGC 相机闪光灯、录像补光以及
   QS 手电筒均保持可用。

## 回滚

在 KernelSU Manager 禁用/删除模块后重启；同时禁用 Xposed 模块与清除
`settings put system flashlight_brightness` / `settings put secure flashlight_enabled`。

## 已知限制

- 仅适配 PD2172F 的 PM8350C torch_0 通道；换机型或面板需重新确认通道与曲线。
- 相机应用点亮闪光灯时不经过本 bridge；bridge 关闭时恢复 trigger 绑定以避免影响
  相机，但二者同时使用仍可能互相覆盖。
