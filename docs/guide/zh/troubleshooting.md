# 安全说明与常见问题

## 安全说明

- 转换器 **不会刷机**，只生成包并校验。
- 设备探测只读：不写入、不刷机、不解锁；必要时会自动重启进 bootloader 读取数据，然后重启回 Android。
- 完整线刷脚本（`flash-full.sh` / `flash-full.cmd`）会写 bootloader 链和 UFS 固件。没有 EDL 恢复手段时，优先使用安全线刷脚本（`flash.sh` / `flash.cmd`）。
- 安全线刷脚本不写 `storage`、`xbl`、`xbl_config`、`abl`、`tz`、`hyp`、`aop`、`devcfg`、`keymaster`、`uefisecapp`、`uefi`、`shrm`、`cpucp`、`imagefv`、`multiimg*`、`storsec`、`featenabler`、`toolsfv`、`xbl_ramdump`。
- 跨版本刷入可能抬高 anti-rollback 计数；降级 bootloader 可能被设备拒绝。
- 默认生成的包保留 dm-verity，但整条 AVB 链由自建密钥签名；请妥善保管 `--avb-key` 私钥并只在自己的设备上使用。
- 刷机完成后可选择清空数据；清空会丢失全部应用与文件，请先备份。
- 必须解锁 Bootloader。

## 常见问题

**提示 `brotli not found`**：安装 `brotli`，或确认它在 `PATH`。

**提示 `lpmake not found`**：安装 `android-sdk-libsparse-utils`。

**提示磁盘不足**：峰值约为动态分区总和 × 2 + 固件大小 × 2。大包需要约 25 GiB 空闲空间。

**提示 `dynamic_partitions_op_list not found`**：输入不是完整解包目录，或拿到的不是 block OTA。重新解包官方全量包。

**提示 `unsupported ota-type`**：`metadata` 中不是 `BLOCK`，例如 `payload.bin` 的 A/B OTA，本工具不支持。

**刷完卡在开机 logo**：用 `./flash.sh`（Windows 用 `.\flash.cmd`）回刷旧包；或确认是否需要同步更新 bootloader。

**系统提示“系统破损”或 OEM 不对**：运行 `./fix-oem.sh`（Windows 用 `.\fix-oem.cmd`），选择与手机一致的制式；包内没有该制式时，重新构建并加 `--all-oem`。

**生成的 `super.img` 尺寸不对**：用 `--device-size` 显式指定；或加 `--probe-device` 让转换器读取目标手机。默认 14 GiB。转换器不会读取本机已安装的包来猜测尺寸。
