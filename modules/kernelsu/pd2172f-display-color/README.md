# PD2172F 显示颜色模式修复（KernelSU 模块）

让「设置 → 显示 → 颜色」里的 **自然色 / 增强色 / 饱和色** 在 crDroid GSI 上真正生效。

## 原理

AOSP 的 `ColorDisplayManager.setColorMode()` 会把选择写入
`Settings.System.display_color_mode`：

| 设置值 | 设置页文案 | Iris mode | 色域 |
| --- | --- | --- | --- |
| 0 | 自然色 | 4 | sRGB / Rec.709 |
| 1 | 增强色 | 13 | P3 |
| 2 | 饱和色 | 28 | BT.2020 |
| 3 | 自动调节 | 4 | 暂按自然色兜底 |

本机 SF 只上报 `NATIVE`，`ColorDisplayService` 的 SF 路径改不到面板；
Pixelworks Iris 的 `irisConfig -configure 516 1 <mode>` 才能切面板色域。

模块的 root daemon 轮询 `/data/system/users/0/settings_system.xml` 的修改时间，
发现 `display_color_mode` 变化时调用
`/vendor/bin/irisConfig -configure 516 1 <mode>`；开机时等待 settings 服务就绪后
按当前设置应用（读取失败不会冒充 0），并每 15 秒重读设置、校验一次 Iris 当前 mode，
被 vendor 重置时自动补回。

## 构建与安装

```sh
D8=/path/to/android-sdk/build-tools/37.0.0/d8 \
  modules/kernelsu/pd2172f-display-color/build.sh
# 产物：resources/display-color-fix/pd2172f-display-color-<版本>.zip
```

在 KernelSU Manager 中从存储安装该 zip，然后重启。模块不写分区、不改系统文件。
手动安装可把模块目录复制到 `/data/adb/modules/pd2172f_display_color_fix/` 并重启。

## 验证

1. 重启后查看 daemon 日志：
   `adb shell 'cat /data/adb/modules/pd2172f_display_color_fix/daemon.log'`
2. `adb shell "su -c 'irisConfig -get 516 1 0'"` 应显示与
   `settings get system display_color_mode` 对应的 mode（0→4、1→13、2→28）。
3. 在「设置 → 显示 → 颜色」切换三档，物理屏色域应立即变化
   （实测 `settings put system display_color_mode 0/1/2` → `get 4/13/28`）。
4. 模块描述会显示 `[running, PID N]` 及异常重启次数，日志自动轮转。

## 回滚

在 KernelSU Manager 禁用/删除模块后重启；或在 KernelSU 中删除
`/data/adb/modules/pd2172f_display_color_fix/` 后重启。

## 已知限制

- Iris mode 数值与面板 inParm 绑定，仅适用于 PD2172F（`inParm` 4/13/28）；
  换机型或面板后需重新确认映射。
- 「自动调节」没有对应原厂逻辑，按自然色（mode 4）兜底。
- daemon 每 15 秒校验一次，若 vendor 服务在两次校验之间改了 Iris mode，
  最多约 15 秒恢复。
- 开机时 settings 服务晚于 daemon 启动，就绪前面板保持 vendor 默认 Iris mode
  （实测约 6 秒），就绪后立即切到用户档位。
