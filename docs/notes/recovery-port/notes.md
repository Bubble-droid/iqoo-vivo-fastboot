# 第三方 recovery 移植、recovery-patch 与 --recovery 支持

日期：2026-12-02 21:52 ~ 2026-12-03 18:02
状态：TWRP 已实机启动并完成主要修复；recovery-patch 已实现并完成离线与实机验证；ota2fastboot `--recovery` 已实现并通过离线测试（未用真实 OTA 完整构建或实机刷入）。

本文合并同任务线原记录 `twrp-port`（第三方 recovery 移植与修复）、`recovery-patch`（工具规格与实现）与 `recovery-arg`（ota2fastboot `--recovery`），按原始时间线排列；正文保留原文，仅统一标题层级并更新交叉链接。

---

## 第三方 recovery 移植与修复记录（iQOO 9 Pro / PD2172）

日期：2026-12-02 21:52 ~ 2026-12-03 18:02

本文合并原 `rec-recovery-eval/plan.md` 与 `twrp-port/plan.md`，记录从可行性评估、镜像改造到实机修复的全过程。目标读者是需要在其他机型或其他 Android 版本上复刻同样流程的人。

状态：TWRP 已实机启动并完成主要修复；触摸、电源键、未加密 data、亮度、电量、MTP、Wi-Fi、振动均已实机验证，`tools/recovery-patch` 已实现并完成离线比对。

---

### 1. 目标与范围

把 TWRP 移植到 iQOO 9 Pro（国行 PD2172MA / I2022，SM8450 "taro"），当前运行海外 `PD2172F_EX_A_15` + crDroid GSI。

优先级：

1. 触摸
2. 按键
3. data 解密
4. 亮度 / 电量 / 振动 / MTP / Wi-Fi（后续补齐）

约束：

- 不从头编译 TWRP 源码（源码树约 120 GiB，磁盘余量不足）。
- 内核基线不升：vendor `.ko` 全部绑定 5.10 ABI。
- 任何写分区操作先征得同意，保留原厂 recovery 备份。

---

### 2. 术语与关键概念

| 术语 | 含义 |
|---|---|
| boot image v4 | Android 启动镜像头格式，含 kernel + ramdisk + 可选签名；本机 recovery 也是这个格式 |
| ramdisk | 启动时挂到根目录的内存文件系统，TWRP 主体在这里 |
| AVB | Android Verified Boot，vbmeta 描述符 + 哈希/RSA 签名 |
| vbmeta chain | 主 vbmeta 通过 descriptors 链式校验 boot / dtbo / vendor_boot 等分区 |
| vendor freeze | 厂商升级 Android 大版本但保持旧 VNDK / HAL 接口版本 |
| FBE | 文件级加密，key 存 `/metadata/vold/metadata_encryption` |
| twrp.flags | TWRP 的分区/功能声明文件，决定哪些分区可挂载、可备份 |
| variant-script.sh | TWRP 运行时识别机型、设置设备名的脚本 |

---

### 3. 研究阶段：设备与固件事实

#### 3.1 机型归属

- 设备：`ro.product.device=2022`、`ro.board.platform=taro`、`ro.hardware=qcom`、`ro.product.vendor.model=I2022`、`ro.product.brand=iQOO`。
- 实际硬件是国行 9 Pro（PD2172MA），系统刷的是海外 `PD2172F_EX_A_15` + crDroid GSI。
- PD2171 与 PD2172 内核不同：
  - PD2172F A15 内核 `5.10.233-android12-9-00001-g3f8134695cb5`，46,854,116 B，sha256 `632dc74f…`。
  - PD2171 A15 内核 `5.10.233-gki-g8a8411f9ac93`，51,923,036 B，sha256 `0ec31a90…`。
- 结论：不能拿 PD2171 的 recovery/内核直接当本机原厂件。

#### 3.2 固件、分区与 AVB

- 当前系统包：`out/PD2172F_EX_A_15.3.19.0.W30.V000L1-crdroid-gsi-vanilla-fastboot`。
- 分区（单槽）：`recovery=sda17`（96 MiB）、`boot=sde13`、`vendor_boot=sde24`、`vbmeta=sde16`、`metadata=sda7`、`userdata=sda21`、`super=sda19`。
- 主 `vbmeta` 的 chain descriptor 只有 `boot` / `dtbo` / `vbmeta_system` / `vendor_boot`，**不含 recovery**。
- 本机 boot / dtbo / vbmeta / vbmeta_system / vendor_boot 已用 `path/to/avb.pem` 重签（公钥 sha1 `bc24fa46…`，`SHA256_RSA2048`）。
- 原厂 recovery 用 OEM key（sha1 `6de2f95b…`）签名；recovery 不在 vbmeta 链里，正常开机不读它。
- `ro.boot.flash.locked=1`、`verifiedbootstate=green`，但实际可刷（已解锁）。
- 硬砖风险评估：只改 recovery 分区，最坏是 recovery 不进，系统照常启动，fastboot 可刷回。

#### 3.3 vendor freeze

- A15 包的 vendor 是 erofs，`security_patch=2025-02-01`，但 `ro.vendor.build.version.release=12`、`ro.vndk.version=32`。
- `/vendor/etc/vintf/manifest.xml` 仍声明 HIDL：`keymaster@4.1`、`gatekeeper@1.0`，没有 KeyMint AIDL。
- 影响：TWRP 解密必须按 A12 接口走 HIDL keymaster 4.1 + gatekeeper 1.0。

#### 3.4 data 加密状态

- 当前 GSI 环境下 data **未启用 FBE**：`/metadata` 是 tmpfs，`ro.crypto.type` 为空，`/data/unencrypted` 不存在。
- 原厂 A15 fstab 的 userdata 参数：
  - `fileencryption=aes-256-xts:aes-256-cts:v2+inlinecrypt_optimized+wrappedkey_v0`
  - `keydirectory=/metadata/vold/metadata_encryption`
  - `metadata_encryption=aes-256-xts:wrappedkey_v0`
- 结论：当前 TWRP 直接挂载 data 即可；解密路径要在刷回国行原厂或手动开启 FBE 后再验证。

#### 3.5 硬件节点（实机只读）

| 功能 | 节点 | 备注 |
|---|---|---|
| 触摸 | `/dev/input/event4` (`vivo_ts`) | X max 11058 / Y max 24575 |
| 指纹触摸 | `event5` (`vivo_ts_fp`) | 可忽略 |
| 电源键 | `event1` (`pmic_pwrkey`) | TWRP 默认绑定熄屏/亮屏 |
| 音量上 | `event0` (`gpio-keys`) | 只有 `KEY_VOLUMEUP` |
| 音量下 | `event2` (`pmic_resin`) | `KEY_VOLUMEDOWN` |
| 组合键 | `event3` (`qbt_key_input`) | 有 `KEY_VOLUMEDOWN` / `KEY_POWER` / `KEY_HOMEPAGE` |
| 背光 | `/sys/class/backlight/panel0-backlight` | `max_brightness=2047` |
| 屏幕 | 1080x2400 @440dpi | 面板原生 1440x3200 |

---

### 4. 方案取舍

| 方案 | 结论 | 原因 |
|---|---|---|
| skyward（PD2171 包） | 放弃 | 内核与 PD2172 不同，ABI/驱动不匹配 |
| 从源码构建 TWRP | 放弃 | 源码树约 120 GiB，磁盘不足 |
| 改造现成 taro TWRP | 采用 | 同 SM8450，ramdisk 结构、HAL 二进制接近 |

选用的容器：`recovery-taro-20260906.img`（TWRP 16，taro，Xiaomi 主题，含 KeyMint/Gatekeeper/FBE/EROFS）。

---

### 5. TWRP 镜像结构与改造

#### 5.1 组成

- 内核：本机 A15 原厂 recovery 内核，46,854,116 B，sha256 `632dc74f…`。
- ramdisk：taro TWRP 原 ramdisk，修改后 lz4 legacy 压缩。
- 镜像头：boot image v4，无 cmdline，`os_version` 为空。
- AVB：`SHA256_RSA2048`，分区名 `recovery`，`avb.pem` 重签。

#### 5.2 ramdisk 改动

1. `system/bin/recovery`：把编译进二进制的 `TW_LOAD_VENDOR_MODULES` 字符串替换为 `vivo_ts.ko`。TWRP 启动后挂载 `/vendor`、`/vendor_dlkm`，按 `modules.dep` 自动解析依赖并加载。
2. `system/etc/recovery.fstab`：单槽；去 `slotselect` / `mi_ext` / `system_dlkm` / `rescue` / `sdcard1`；加 `oem` / `vgc`；沿用原厂 A15 的 erofs / logical / avb / metadata / userdata 参数。
3. `system/etc/twrp.flags`：去所有 `slotselect`；`/cache` 从 `rescue` 改为 `cache`；补 `vbmeta_oem` / `vbmeta_vgc`；按本机分区名修正。
4. `system/bin/variant-script.sh`：本机 `ro.boot.hardware.sku` 为空，改用 `ro.boot.product.vendor.sku=taro` + `ro.product.vendor.model` 识别为 iQOO / 2022。
5. 删除 Xiaomi Wi-Fi 模块（`qca_cld3_qca6490.ko`、`cfg80211.ko`）与 `1.1` / `hos1` / `miui14` 目录，约省 15 MiB。

#### 5.3 模块加载机制

TWRP `KernelModuleLoader` 的行为（已对照 `android-12.1` 源码）：

1. 挂载 `/vendor`、`/vendor_dlkm`。
2. 复制模块到 `tmp/vendor/lib/modules`，写 `modules.load.twrp`。
3. 用 `Modprobe` 按 `modules.dep` 加载，已加载的模块（init 先加载的）会跳过。

本机 `vendor_boot` 的 `modules.load.recovery` 已列出 `vivo_ts.ko`、`vivo_bsp_engine.ko`、`msm_drm.ko`、`panel_event_notifier.ko`，init 会先加载它们。

#### 5.4 复现命令

```bash
# 1. 解包原镜像（boot image v4）
unpack_bootimg --boot_img recovery-taro.img --out tmp/taro
# 2. 解 ramdisk
lz4 -d tmp/taro/ramdisk tmp/rd.cpio
mkdir -p build/rd && cd build/rd && cpio -idm --quiet < ../../tmp/rd.cpio
# 3. 修改文件后按原顺序重打包（顺序影响字节，不影响启动）
cpio -it --quiet < ../../tmp/rd.cpio > tmp/rdlist.txt
cpio -o -H newc --owner=0:0 --quiet < tmp/rdlist.txt > ../ramdisk-new.cpio
lz4 -l -12 ../ramdisk-new.cpio ../ramdisk-new.lz4
# 4. 打包 boot image
mkbootimg --header_version 4 --kernel tmp/kernel --ramdisk build/ramdisk-new.lz4 --output build/base.img
# 5. 补齐到分区大小并重签 AVB
avbtool add_hash_footer --image build/base.img --partition_name recovery \
  --partition_size 100663296 --key path/to/avb.pem \
  --algorithm SHA256_RSA2048 \
  --prop com.android.build.recovery.fingerprint:iQOO/2022i/2022:12/SP2A.220305.013/compiler250809163527:user/release-keys
```

> 注：`avbtool add_hash_footer` 会按 `--partition_size` 自动补零；若镜像已含旧 footer，先去掉再签。

---

### 6. 实机验证时间线

| 步骤 | 结果 |
|---|---|
| `fastboot boot recovery-new.img` | 失败：`unknown command`，该 bootloader 不支持临时启动 |
| `fastboot flash recovery recovery-new.img` | 成功 |
| `fastboot reboot recovery` | 约 27 s 后 adb 出现 `recovery` |
| TWRP 版本 | `3.7.1_16-taro-by-qiqi` |
| 触摸 | 正常，页面可在 `main2 / settings / advanced / settings_language / settings_vibration` 间切换 |
| 电源键 | 事件正常，TWRP 能熄屏/亮屏（但见 7.1 亮度 bug） |
| 音量键 | 内核事件正常，TWRP 默认主题未绑定导航 |
| data | 未加密，f2fs rw 挂载成功 |
| keymaster/gatekeeper | `init.svc.vendor.keymaster-4-1=running`、`init.svc.gatekeeper-1-0=running` |
| 恢复默认设置 | 20/20/20、`tw_mount_system_ro=1`、亮度 60%、24 小时制、反转导航、UTC+8、中文均生效，重启后保持（7.14） |
| Wi-Fi 连接持久化 | 配置只在 `/tmp`，重启后清空；`/persist` 旧配置不再读取（7.10） |

---

### 7. 问题与修复

#### 7.1 熄屏后无法点亮（已修复并实机验证）

**现象**：电源键熄屏后再按无法点亮；自动熄屏后同样无法恢复。

**证据**：

- 内核背光 `max_brightness=2047`。
- TWRP 编译时 `TW_MAX_BRIGHTNESS=4095`，`tw_brightness` 默认/滑块上限都是 4095。
- 手动 `echo 4095 > brightness` 时 dmesg **没有新记录**，内核忽略；`echo 2047` 时出现 `CMD_SET_DISPLAY_ON`，屏幕点亮。
- `recovery.log` 里熄屏/亮屏成对出现 `Set_Brightness: 0` / `Set_Brightness: 4095`，说明 TWRP 恢复时写了 4095，被内核丢弃。

**根因**：TWRP 亮度上限 4095 大于面板上限 2047，写入 4095 被内核拒绝；熄屏恢复时写 4095 无效，屏幕保持黑。

**补充事实**：

- TWRP 的 `TW_DEFAULT_BRIGHTNESS` 是 420；没有持久化设置时启动亮度是 420，不会黑屏。
- 设置文件路径由编译期常量决定，本 donor 写成 `/mnt/vendor/persist/TWRP`。TWRP 用 `Get_Root_Path()` 把路径截到第一层 `/mnt` 再查分区，永远匹配不到，日志报
  `Is_Mounted: Unable to find partition for path '/mnt/vendor/persist/TWRP'`，设置因此从未真正落盘。
- 旧镜像里看到的 `tw_brightness=4095` 写在 ramdisk 的 tmpfs 目录，重启即消失，但同一会话内熄屏再亮屏会写 4095，导致黑屏。

**修复**：

- 主题 `twres/portrait.xml` 的亮度滑块上限改为面板实际值 2047。
- 二进制 `system/bin/recovery` 里唯一一处 `/mnt/vendor/persist/TWRP` 改为 `/persist/TWRP`（原地缩短、NUL 补齐），让 `Get_Root_Path()` 能解析到 `/persist`。
- `twrp.flags` 恢复 `/persist` 分区条目；`recovery.fstab` 保留 `/mnt/vendor/persist` 供内核时钟偏移读取。
- `twrp-early-mounts.sh` 在 `on init` 挂载 persist，bind 到 `/persist`，并把设置里的 `4095` 替换成面板 `max_brightness`。

**验证**（实机）：

- 预置一份 `tw_brightness=4095` 的 `.twrp_settings` 到 `/persist/TWRP/`，重启后文件被改成 `2047`。
- `recovery.log`：`InfoManager loading from '/persist/TWRP/.twrp_settings'`、`Set_Brightness: Setting brightness control to 2047`。
- 电源键熄屏亮度 `2047 → 0 → 2047`，屏幕正常点亮。

#### 7.2 音量键不能导航

- 内核事件正常（`event0` 音量上、`event2` 音量下）。
- TWRP 默认主题只绑定 `power`（熄屏）和 `power+voldown`（截图），没有音量键移动高亮。
- 触屏可用，优先级低；如需支持，改主题或给 `NotifyKey` 补 `KEY_VOLUMEUP/DOWN` 映射。

#### 7.3 super 逻辑分区无法挂载（已修）

**根因**：donor TWRP 是按 A/B 机型编译的（`AB_OTA_UPDATER`），
`TWPartitionManager::Get_Active_Slot_Suffix()` 永远返回 `_a` / `_b`，而本机
super 元数据里的逻辑分区名无后缀（`system`、`vendor`、`odm`、
`vendor_dlkm`、`vgc`）。于是 `fs_mgr_update_logical_partition()` 去找
`system_a` 之类的名字，全部失败，日志报 `unable to update logical partition`。
`fastboot getvar slot-count` 也证实本机是单槽。

**修复**：fstab 不再声明 `logical`，直接以 `/dev/block/mapper/<name>` 为块设备。
TWRP 启动时已按 super 元数据建好 `dm-0..dm-4`，这些节点能直接挂载。
`/system` 用 `auto` 类型，stock 的 erofs 与 GSI 的 ext4 都能识别。

**验证**：重启后 `/system_root` 挂载 `dm-1`（ext4 GSI，2917MB）、
`/vendor` 挂载 `mapper/vendor`（erofs，1594MB）、`/vendor_dlkm` 挂载
`mapper/vendor_dlkm`（erofs，31MB）、`/odm` 挂载 `dm-0`（erofs，724KB，
四舍五入显示 0MB，属正常）。日志不再出现 `unable to update logical partition`。
本机 super 里只有 `system`、`vendor`、`odm`、`vendor_dlkm`、`vgc` 五个逻辑分区，
没有 `product` / `system_ext`，fstab 也不再引用它们。

**system-as-root**：`/system` 的 GSI 是 ext4 且根目录含 `bin`、`etc`，TWRP
按 `Get_Android_Root_Path()` 挂到 `/system_root`，与 system-as-root 约定一致；
`/system_image` 仍指向 `mapper/system` 用于刷入 GSI 镜像。

**只读与挂载点层级（已修）**：

- GSI 的 ext4 带 `shared_blocks` 特性，内核拒绝 rw 挂载：
  `EXT4-fs (dm-1): couldn't mount RDWR because of unsupported optional features (4000)`；
  `vendor` 是 erofs，本身只读。TWRP 在 `tw_mount_system_ro=0` 时会先试 rw，故失败。
  `twrp-early-mounts.sh` 启动时把设置里的 `tw_mount_system_ro` 从 `0`/`2` 原地改成 `1`，
  TWRP 之后只以只读方式挂载。
- `TWFunc::Get_Root_Path()` 只保留路径到第二个 `/`，`/mnt/vendor/qmcs`、
  `/vendor/firmware_mnt`、`/vendor/dsp`、`/vendor/bt_firmware` 这类深层挂载点
  在 UI 里永远找不到分区。已改为顶层 `/qmcs`，并删除 init 已负责的
  `/firmware`、`/vendor/*` 子挂载条目。
- `twrp.flags` 里的 `/storage auto /data/media/0` 会让 TWRP 把目录当块设备探测，
  报 `Can't probe device /data/media/0`，导致 Internal Storage 挂载失败；
  删除该条目，由 `/data` 的 `datamedia` 自动提供 `/sdcard`。

**验证**：手动挂载 system、vendor、odm、vendor_dlkm、vgc、qmcs 全部成功；
日志无 `couldn't mount RDWR`、`Can't probe device`、`Unable to mount '/storage'`。

#### 7.4 `/cache` 与 `/metadata`

- `/cache` 未格式化，挂载报 `Invalid argument`。
- `/metadata` 分区 0 MB / 未格式化，挂载失败。
- 当前 data 未加密，不影响；开启 FBE 前需先格式化 metadata。

#### 7.5 设备名仍显示 taro（已修）

- recovery 环境没有 `ro.boot.product.vendor.sku`，`variant-script.sh` 的识别条件未命中；
  build 里的 `ro.product.vendor.model` 等仍是 donor 的 `taro`，不能作为依据。
- 改从 `/proc/cmdline` 读：
  - `product.version=PD2172F_EX_A_15.3.19.0.W30`，项目号取开头的 `PD2172`
    （后面的 `F` 是市场后缀，不能直接拿整段匹配）；
  - `bbk_model_version=...hw_id-01011111` 只记录到日志，用于日后扩展。
- 项目号映射：`PD2172` → `iQOO 9 Pro`，`PD2171` → `iQOO 9`，未知则显示
  `vivo <项目号>`；device name 用机型代号（`PD2172` → `2022`），installer
  检查的 `ro.product.device` 等属性与 `/prop.default` 同步改写。
- 验证：`ro.product.brand=iQOO`、`ro.product.model=iQOO 9 Pro`、
  `ro.product.device=2022`、`ro.twrp.device_version=iQOO_9_Pro-by-qiqi`。
  `device` 用 `2022` 是 AnyKernel3 / OTA 包里该机型使用的代号。

#### 7.6 keymaster 版本为空（已修）

- 日志：`keymaster_ver=` 为空；`Keymaster_Ver::Using keymaster version ''`。
- vendor manifest 实际是 `android.hardware.keymaster@4.1`。
- 修复：`prop.default` 增加 `keymaster_ver=4.1`；新镜像里 `getprop keymaster_ver` 为 `4.1`。
- 未验证：FBE 解密路径。

#### 7.7 电量显示（已修）

**根因有两层**：

1. 电量计节点是 `/sys/class/power_supply/bq_bms`，不是 `battery`，而且 `type` 是 `Unknown`。healthd 只枚举 `type=Battery`，日志报 `No battery devices found`。
2. 把 `type` 临时改成 `Battery` 后，healthd 仍 SIGABRT：
   `Check failed: registerAsService(...) == android::OK`，`hwservicemanager` 报
   `Cannot find entry android.hardware.health@2.1::IHealth/default in either framework or device VINTF manifest`。
   A15 vendor manifest 只声明 AIDL health，TWRP 自带的是 HIDL 2.1 服务。

**修复**：

- `system/etc/vintf/manifest.xml` 增加 `android.hardware.health@2.1::IHealth/default`。
- `waitforbattery.sh` 在启动 health 前扫描 `power_supply`：优先用已有 `type=Battery` 的节点；否则找同时有
  `capacity`/`status` 且 `type=Unknown` 的节点，把 `/system/etc/twrp-battery-type` bind mount 到它的 `type` 上。

**验证**：`health-hal-2-1` 为 `running`；`logcat` 持续输出
`GetBatteryInfo() reporting charging 0, capacity 43`；healthd 输出 `battery l=43 ...`。

#### 7.8 振动（已修，UI 频率正常）

- `aw8697` / `vivo_haptic_core` 已加载，`/sys/class/leds/vibrator/` 有
  `duration`、`activate`、`brightness`、`max_brightness=255`。
- 根因：驱动启动时请求 `/vendor/firmware/aw8697_haptic.bin`。真实 vendor
  还没挂载时请求失败，RAM 波形全零，UI 振动无声；手动补一个全零文件后
  驱动能“加载成功”，但只是零波形，声音尖锐。
- 修复：把 stock vendor 的 `aw8697_haptic.bin`（6128 B）放进 ramdisk 的
  `vendor/firmware/`，作为 vendor 尚未挂载时的兜底；真实 vendor 挂载后仍用
  原厂文件。
- 验证：`check sum pass : 0x29d2`、`ram firmware update complete`，
  `/sys/class/leds/vibrator/ram` 首字节为 `0x85`（非全零）；实机 UI 振动
  频率正常。
- 默认强度：TWRP 的“振动强度”实际是时长（ms），三项默认值由
  `twrp-early-mounts.sh` 在设置文件缺失/缺键时写成 `20`；已有 `30` 的旧值
  迁移一次，`/persist/TWRP/.vibrate_defaults_v1` 作为标记，之后用户再改成
  30 不会被覆盖。硬件振幅由 stock 波形和 gain `0x80` 决定，单独不可调。

#### 7.9 MTP（已修）

- `sys.usb.config=mtp,adb`，`sys.usb.state=mtp,adb`，`sys.usb.ffs.mtp.ready=1`。
- 主机 `mtp-detect` 能识别：`Manufacturer: taro`、`Model: taro (Wi-Fi experimental)`，
  USB `2717:ff48`，MTP 接口描述正常。
- 设备名仍是 donor 的 taro，不影响 MTP。

#### 7.10 Wi-Fi（已修复并实机验证）

**根因有两层**：

1. donor ramdisk 没有 `wlan_mac.bin`，驱动回落到占位 MAC `00:0a:00:80:00:00`。
2. donor 自带的 `WCNSS_qcom_cfg.ini`（5859 B）与本机 stock 配置（7719 B）不同；用 donor 配置时
   扫描返回 `CTRL-EVENT-SCAN-FAILED ret=-22`，dmesg 反复 `Received firmware hang event`。

**修复**：

- `taro-wifi-control` 在加载驱动前挂载 persist，把 `/persist/qca6490/wlan_mac.bin` 复制到
  `/vendor/firmware/wlan/qca_cld/qca6490/`，MAC 变成真实值 `A8:13:06:…`。
- 同一函数从 stock vendor（`/mnt/vendor_stock`，按需挂载 `/dev/block/mapper/vendor`）读取
  `/etc/wifi/qca6490/WCNSS_qcom_cfg.ini`，覆盖到 `/vendor/etc/wifi` 与 `/vendor/firmware` 两处；
  若 TWRP 已挂载真实 `/vendor` 则直接跳过。

**验证**：`taro-wifi-control start` 后 `wlan0` 使用真实 MAC，`scan_results` 返回 8 个 AP，
不再出现 `firmware hang`。

**Wi-Fi 连接只在本轮 recovery 有效（设计如此）**：

- TWRP 本身不会自动启动 Wi-Fi，需要用户点 WLAN 页，属正常行为。
- 配置放在 `/tmp/recovery/wpa_supplicant.conf`，每次 `start` 都从
  `/system/etc/taro_recovery_wpa_supplicant.conf` 重新复制；`wpa_cli` 包装脚本
  不再发送 `save_config`。连接信息只在本轮 recovery 有效，重启即清空。
- 旧版本曾把配置写到 `/persist/TWRP/wpa_supplicant.conf` 并补发 `save_config`，
  会跨启动保留网络；该行为已移除。`/persist` 下的旧文件不再读取，也不主动删除。
- `wpa_supplicant` 会降权到 `wifi` 用户再读配置，因此 `taro-wifi-control` 复制模板后
  执行 `chown wifi:wifi`，否则 supplicant 因权限失败。

**验证**：WLAN 页的启动服务、扫描、连接均正常；`wpa_cli scan` 连续三次返回 `OK`；
重启后 `/tmp/recovery` 为空、`wpa_supplicant` 未自启，
`/persist/TWRP/wpa_supplicant.conf` 的 md5 未变。

**Wi-Fi 二次启动 MHI 超时（已修）**：

- 根因：`waitforbattery.sh` 在电池就绪后卸载 `/firmware`，Wi-Fi 第二次 start 时
  驱动重新请求 `amss20.bin`，找不到 `/firmware/image/amss20.bin`，MHI 超时。
- 修复：不再卸载 `/firmware`，保持挂载。
- 验证：start → stop → start，第二次仍到 `MHI status cb ... MISSION_MODE(5)`，
  `wlan0` 正常，无 `amss20` 相关超时。

**已知限制**：驱动会过滤 `sendevent` 注入的合成触摸坐标，因此无法用脚本模拟点击来验证 UI 振动。

#### 7.11 启动早期 `/vendor`、`/vendor_dlkm` 挂载失败（无实际影响，忽略）

**现象**：每次启动日志开头有几行

```
Failed to mount '/vendor' (No such device)
Failed to mount '/vendor_dlkm' (No such device)
Unable to open module directory: /vendor/lib/modules/...
```

**根因**：TWRP 解析 fstab 前会按 super 元数据建好 `dm-0..dm-4`，但
`/dev/block/mapper/<name>` 符号链接由 ueventd 异步创建。模块加载紧跟 fstab
解析，只有几毫秒，此时 `/vendor`、`/vendor_dlkm` 的链接可能还没出现，
`Find_Actual_Block_Device()` 拿到空设备，报 `No such device`。启动完成后链接齐全，
手动挂载全部正常。

**影响评估**：

- 触摸正常，`vivo_ts` 实际是内核内建（`/proc/modules` 里没有），模块加载失败无影响。
- keymaster 走 `keymaster_ver=4.1` 属性，不依赖该次挂载；data 未加密。
- `external_storage.casefold.enabled` / `sdcardfs.enabled` 两条属性因此被删除，
  Internal Storage 与 MTP 实测正常，无可见影响。
- 之后任何按路径挂载 `/vendor` 的操作都会重新解析，成功。

**结论**：属启动竞态，无功能影响；不改动（要消除只能在二进制里加延时或提前建 dm 设备，
收益低、风险高）。

#### 7.12 `product` / `system_ext` 按固件是否存在注册（已修）

- 本机 super 元数据只有 `system`、`vendor`、`odm`、`vendor_dlkm`、`vgc`，
  没有 `product`、`system_ext`，所以挂载页不应出现它们。
- 但 fstab 是静态文件，不能写死“有”或“没有”：换一份固件后这两个分区可能
  又存在。`twrp-early-mounts.sh` 在 TWRP 启动前拉起 `lpdumpd`，用
  `/sbin/lpdump` 读 super 元数据，只有真的出现 `Name: product` /
  `Name: system_ext` 时才把对应行追加到 `/etc/recovery.fstab`；读不到就跳过，
  保持不显示。
- 验证：本机 `lpdump` 列表无这两项，fstab 也未追加；用同一个函数对
  `vendor` 测试能正常追加，说明存在时路径可用。
- 注意：`lpdump` 客户端依赖 `lpdumpd` binder 服务，必须由 init 先启动；
  服务已加在 `init.recovery.qcom.rc`。

#### 7.13 备份页大小与 Super 条目（已查，非全部可修）

- `ODM` 839680 B、`VBMeta*` 65536 B，TWRP 按 MB 向下取整显示 `0MB`，
  属正常；备份仍按实际字节写入。
- `Super (0) partitions` 的“0 个分区”是因为本移植的 fstab 不使用
  `logical` 标志（用了会再次触发 donor 的 `_a/_b` 槽位后缀问题），
  `Super_Partition_List` 为空，名字里的成员列表自然是空的。这是显示问题。
- `Super` 的 `Backup_Size` 在启动时也是 0：TWRP 在
  `Setup_Super_Partition()` 里创建该条目后没有调用 `Update_Size()`，属上游
  行为；点一次备份页的“刷新大小 / Refresh Sizes”会执行
  `Update_System_Details()`，大小变为 15 GB，随后备份才会写入完整镜像。
  未点刷新就直接备份会得到空文件。
- 结论：ODM/VBMeta 的 0MB 不用改；Super 的“0 个分区”和启动时 0MB 是 TWRP
  自身限制，不改二进制无法彻底消除。日常备份建议直接备份各逻辑分区
  （System、Vendor、ODM 等），不要依赖 Super 原始镜像。

#### 7.14 “恢复默认设置”回到移植默认值（已修并实机验证）

- 问题：TWRP 的 `restoredefaultsettings` 只调用 `DataManager::ResetDefaults()`，
  会把振动重置为编译期 80/40/160、`tw_mount_system_ro=2`、12 小时制、
  正常导航栏、UTC-6 和 donor 亮度。
- 修复：在 `portrait.xml` 的按钮动作里，`restoredefaultsettings` 之后重新写入
  `20/20/20`、`tw_mount_system_ro=1`、`tw_military_time=1`、
  `tw_samsung_navbar=1`、`TAIST-8`（`tw_time_zone_guisel=TAIST-8;TAIDT`，
  DST/offset 置 0）、`tw_language=zh_CN`，并按 `2047*60/100=1228` 设置亮度，
  最后 `setguitimezone`、`setlanguage`。
- 主题重载的坑：`ui.xml` 把 `tw_samsung_navbar` 声明为 `persist="1" value="0"`，
  `setlanguage` 触发的异步重载会把它写回 0；`portrait.xml` 在 `ui.xml` 之后加载，
  用同名变量覆盖为 `1`。
- 验证：点“恢复默认设置”后 `/persist/TWRP/.twrp_settings` 为
  20/20/20、`tw_mount_system_ro=1`、`tw_brightness=1228`、`tw_brightness_pct=60`、
  `tw_military_time=1`、`tw_samsung_navbar=1`、`tw_language=zh_CN`、
  `tw_time_zone=TAIST-8`；重启 recovery 后保持不变。手动“重载主题”后设置文件
  不变，导航栏仍保持反转（实机确认）。

---

### 8. 通用移植指南（换机型 / 换 Android 版本）

#### 8.1 先确认三件事

1. **内核能否复用**：第三方 recovery 的内核必须与设备 vendor `.ko` 的 ABI 一致；跨 5.10/5.15/6.1 基本不可行。
2. **vbmeta 是否链式校验 recovery**：用 `avbtool info_image --image vbmeta.img` 看 descriptors；不含 recovery 时刷 recovery 风险最低。
3. **data 是否加密**：未加密先跑通挂载；加密再补 keymaster/gatekeeper。

#### 8.2 镜像拆解

```bash
unpack_bootimg --boot_img stock-recovery.img --out stock
lz4 -d stock/ramdisk stock/rd.cpio   # 或 gzip
mkdir stock/rd && cd stock/rd && cpio -idm --quiet < ../rd.cpio
```

#### 8.3 必改文件

| 文件 | 改什么 |
|---|---|
| `system/etc/recovery.fstab` | 分区名、文件系统、logical、avb、metadata、userdata 参数 |
| `system/etc/twrp.flags` | `slotselect`、分区名、备份列表、功能开关 |
| `system/bin/variant-script.sh` | 机型识别属性 |
| `system/bin/recovery` 的 `TW_LOAD_VENDOR_MODULES` | 触摸/显示等必需模块名 |
| 主题 `twres/portrait.xml` | 亮度上限、屏幕超时、按键绑定 |

#### 8.4 模块加载

- 确认 `/vendor_dlkm/lib/modules/modules.dep` 里触摸模块的依赖链。
- TWRP 会在挂载 `/vendor_dlkm` 后按依赖自动加载。
- 若 init 已加载，TWRP 会跳过，不会重复。

#### 8.5 亮度

- 读 `/sys/class/backlight/*/max_brightness`，把 TWRP 的 `TW_MAX_BRIGHTNESS` 或主题上限改成实际值。
- 大于 max 的写入会被内核静默丢弃，表现为“熄屏后点不亮”。

#### 8.6 AVB

- 只改 recovery 且主 vbmeta 不含 recovery 时，可只重签 recovery。
- 若 vbmeta 链式校验 recovery，需要同时重签 vbmeta，并确认 bootloader 接受自定义 key。

#### 8.7 验证顺序

1. `fastboot boot`（若支持）→ 不写分区。
2. `fastboot flash recovery` → 保留原厂备份。
3. 触摸 → 电源键 → 音量键 → adb → data → 解密 → 其他。

---

### 9. 验证清单

- [x] 镜像可启动，adb 可进
- [x] 触摸可用
- [x] 电源键事件正常
- [x] 熄屏后能点亮（7.1，实机验证）
- [ ] 音量键导航（用户明确跳过，不需要）
- [x] 未加密 data 可挂载
- [ ] 加密 data 解密
- [x] 电量显示（7.7，实机验证）
- [x] 振动（7.8，stock 波形加载，UI 频率正常；默认 20ms）
- [x] MTP（7.9，主机可识别）
- [x] Wi-Fi（7.10，实机启动服务、扫描、连接正常；重启后网络不保留）
- [x] 恢复默认设置回到移植默认值（7.14，实机验证并重启保持）
- [x] super 逻辑分区挂载（system / vendor / odm / vendor_dlkm / vgc / qmcs，7.3）
- [x] product / system_ext 按元数据存在时注册（7.12）
- [x] Internal Storage（7.3，去掉 `/storage` 伪块设备条目）
- [x] 设备名正确（7.5，iQOO 9 Pro / PD2172 / 2022）
- [x] 备份页 0MB / Super 条目已评估（7.13，非全部可修）

---

### 10. 风险与边界

- 只刷 recovery 分区硬砖概率低；最坏 recovery 不进，系统可正常启动。
- recovery 是否被 bootloader 独立校验仍未知。
- 修改 `/persist/TWRP/.twrp_settings` 只影响 TWRP 设置，不涉及用户数据；该路径现由 `twrp-early-mounts.sh` 在启动时挂载并钳制亮度。
- 格式化 `/metadata` 会清加密密钥，必须在用户明确同意后做。

---

### 11. 工具化

本记录中可重复的步骤已收敛到 `tools/recovery-patch`，默认只产出镜像与报告，
不刷机。命令形态、输入、探测规则、拒绝条件、实现状态与测试见
[recovery-patch 工具规格与实现](#recovery-patch-工具规格与实现)。

---

### 12. 参考项目

| 项目 | 参考内容 |
|---|---|
| [TeamWin Recovery Project](https://github.com/TeamWin/android_bootable_recovery) | recovery 主体、fstab / flags 语义、主题与设置文件格式、`KernelModuleLoader` 行为。 |
| [lingqiqi5211/twrp_device_xiaomi_taro](https://github.com/lingqiqi5211/twrp_device_xiaomi_taro) | 首个移植产物基于该项目的 `taro-by-qiqi` TWRP 3.7.1 镜像；复用同代 SM8450 ramdisk、HAL 二进制与主题。 |
| [AOSP android-12.1](https://android.googlesource.com/platform/bootable/recovery/+/refs/heads/android12-release) | 核对模块加载、fstab、AVB 与 `mkbootimg` 行为。 |
| 原厂 vivo A15 recovery / vendor | stock 内核、boot header、分区表基线、vendor 模块与 `aw8697_haptic.bin`。 |

---

### 13. 附录：关键哈希与产物

| 产物 | 说明 |
|---|---|
| `build/recovery-new.img` | 测试镜像，100,663,296 B，sha256 `90c9925c…`（含振动波形、机型识别、可选分区注册、振动默认值） |
| `build/ramdisk-new.lz4` | 修改后的 ramdisk |
| `tmp/recovery-cur.img` | 原厂 recovery 备份 |
| `tmp/recovery-taro.img` | taro TWRP 原始镜像 |
| 内核 | 46,854,116 B，sha256 `632dc74f…` |
| AVB 公钥 | sha1 `bc24fa46…` |

---

## recovery-patch 工具规格与实现

> 本文为本地开发记录，设备序列号与本机路径已脱敏；文中构建产物路径可能已清理。

日期：2026-12-02 21:52 ~ 2026-12-03 18:02
状态：实现完成；离线校验、实机刷入与 TWRP 功能验证通过。
从 `docs/notes/twrp-port/notes.md` 的“后续工具”章节分离。

### 1. 目标

把 TWRP 移植中可重复的步骤收敛成“一键出镜像”：用第三方 recovery 作 donor、
原厂 recovery 作 stock，重打包出可启动、已签名的镜像。默认只产出镜像与报告，
不刷机。

### 2. 命令形态

```bash
tools/recovery-patch/recovery-patch \
  --donor recovery-taro.img \
  --stock recovery-stock.img \
  --device-props props.txt \
  --avb-key path/to/avb.pem \
  --output out/recovery-patched.img \
  --dry-run
```

### 3. 输入

| 参数 | 含义 |
|---|---|
| `--donor IMG` | 第三方 recovery 镜像（TWRP/OrangeFox 等） |
| `--stock IMG` | 本机原厂 recovery 镜像，提供内核与 fstab 基线 |
| `--device-props FILE` | `getprop` 快照，用于机型、平台、ABI、分区识别 |
| `--device-fstab FILE` | 可选，原厂 fstab；缺省从 `--stock` 解出 |
| `--avb-key PEM` | AVB 私钥；缺省只产出未签名镜像并提示 |
| `--output IMG` | 输出路径 |
| `--dry-run` | 只打印计划，不写文件 |

首版实现中 `--device-fstab` 与自动生成 fstab / flags 尚未实现，
profile 直接携带已验证的结果文件；其余未实现项作为后续扩展。

### 4. 探测与自动处理

1. 解析两个镜像的 boot header 版本、kernel/ramdisk 偏移与压缩格式。
2. 校验 donor 与 stock 的 SoC / 平台是否一致；不一致直接拒绝。
3. 校验内核版本主次号与 vendor `.ko` ABI 是否一致；不一致拒绝。
4. 从 stock fstab 生成 TWRP fstab：分区名、文件系统、logical、avb、metadata、
   userdata 参数。
5. 从 stock `twrp.flags` 或模板生成 flags：去 `slotselect`、补 vbmeta 分区。
6. 识别触摸/显示模块：优先 `modules.load.recovery`，其次
   `vendor_dlkm/lib/modules/modules.dep`。
7. 替换二进制内 `TW_LOAD_VENDOR_MODULES` 字符串。
8. 读 `device-props` 里的机型属性，生成 `variant-script.sh` 识别规则。
9. 读面板 `max_brightness`（由 `--device-props` 或显式参数提供），
   生成主题亮度上限。
10. 重打包 ramdisk、`mkbootimg`、可选 `avbtool add_hash_footer`、`verify_image`。
11. 输出 `report.md`、`SHA256SUMS` 与逐项 diff。

### 5. 拒绝条件（不猜测兜底）

- donor 与 stock 平台不一致。
- 内核 ABI 与 vendor 模块不匹配。
- 找不到触摸模块或依赖链。
- 面板亮度上限缺失且未显式提供。
- `--avb-key` 缺失却要求签名。
- recovery 被主 vbmeta 链式校验且未提供重签方案。

### 6. 明确不自动化

- donor 选型（需要人判断同代 HAL/主题/功能）。
- 解密路径选择（keymaster 4.1 vs KeyMint AIDL）。
- Wi-Fi/振动/MTP 等外设的固件与 sysfs 适配。
- 实机刷入与验证。

### 7. 与 font-patch 的差异

| 项 | font-patch | recovery-patch |
|---|---|---|
| 输出 | overrides 目录 | 可启动、已签名的镜像 |
| 风险 | 低，转换器可回退 | 高，写 recovery 分区 |
| 默认 | 可直接产出 | 必须 `--dry-run` 先看计划 |
| 失败影响 | 字体不生效 | recovery 不进，需 fastboot 刷回 |

### 8. 实现状态

`tools/recovery-patch/` 已实现，内置 profile `pd2172-a15-taro-qiqi`：

- 用 profile 固定 donor、stock 与内核 sha256；任一不匹配即拒绝，避免把不同固件
  组合的产物当成可用镜像。
- 覆盖文件、定长二进制替换（触摸模块串、`/persist/TWRP` 设置路径）、
  重命名 `wpa_cli`、删除 donor 其他机型模块、可选安装振动波形。
- 用 stock 的 boot header 与内核重打包 donor ramdisk，按 profile 补 AVB footer
  并校验。
- 输出镜像、`.sha256` 与报告；默认不刷机。

profile 的 overlay 还包含：

- `twrp-early-mounts.sh`：启动时挂载 `/persist/TWRP`、迁移振动默认值、
  钳制亮度、强制 `tw_mount_system_ro=1`。
- `taro-wifi-control`、`wpa_cli`、`taro-recovery-wifi.rc`：Wi-Fi 驱动、配置与
  supplicant 启停；配置只放 `/tmp/recovery`，连接不跨启动保留。
- `portrait.xml`：恢复默认设置后写回本移植的振动、只读挂载、24 小时制、
  反转导航栏、UTC+8、中文与 60% 亮度；并覆盖 `ui.xml` 的
  `tw_samsung_navbar` 默认值，避免主题重载把它重置。

### 9. 验证

#### 9.1 离线

- `sh -n` 检查 overlay 脚本；XML / JSON 校验。
- `python3 -m unittest discover -s tools/recovery-patch/tests -v`：17 项通过。
- 用同一 donor、stock、profile 生成未签名镜像，解包后的 ramdisk 树与
  已实机验证的 `build/rd` 逐文件一致（1011 个条目），内核 sha256 一致；
  差异仅在目录 mtime 与 AVB salt。

#### 9.2 实机

- 用工具生成 `out4/recovery-test.img`（sha256 `41605dcc…`，AVB 已签名）并刷入。
- 设备 `/twres/portrait.xml`、`/system/bin/taro-wifi-control` 与 overlay 一致。
- TWRP 默认主题、中文、反转导航栏正常；点“恢复默认设置”后各项默认值正确，
  重启保持。
- Wi-Fi 启动服务、扫描、连接正常；重启后网络不保留。
- 详细移植与功能验证见 `docs/notes/twrp-port/notes.md`。

### 10. 测试

```bash
python3 -m unittest discover -s tools/recovery-patch/tests -v
```

覆盖属性解析、机型校验、profile 加载、二进制补丁边界、overlay/重命名/删除、
cpio 打包解包与双层 LZ4 解压。

真实镜像验证建议先只做离线比对：用同一 donor、stock、profile 生成未签名镜像，
解包后与已验证的 ramdisk 树逐文件比较，再决定是否刷入。

### 11. 参考项目

| 项目 | 参考内容 |
| --- | --- |
| [TeamWin Recovery Project (TWRP)](https://github.com/TeamWin/android_bootable_recovery) | recovery 主体、`twrp.flags` / `recovery.fstab` 语义、主题与设置文件格式、`KernelModuleLoader` 的模块加载行为。 |
| [lingqiqi5211/twrp_device_xiaomi_taro](https://github.com/lingqiqi5211/twrp_device_xiaomi_taro) | 首个移植产物基于该项目的 `taro-by-qiqi` TWRP 3.7.1 镜像制作；复用其同代 SM8450 ramdisk、HAL 二进制、主题与 recovery 二进制。 |
| [AOSP android-12.1](https://android.googlesource.com/platform/bootable/recovery/+/refs/heads/android12-release) | 核对 recovery 的模块加载、fstab、AVB 与 `mkbootimg` 行为。 |
| 原厂 vivo A15 recovery / vendor | stock 内核、boot header、分区表基线、vendor 模块与 `aw8697_haptic.bin` 振动波形。 |

本工具不修改 donor 的 recovery 主体逻辑，只做镜像重打包、ramdisk 覆盖和少量
定长二进制字符串替换；所有适配都收敛在 profile 中。

---

## 为 ota2fastboot 增加 --recovery

日期：2026-12-02 22:16

### 目标

增加 `--recovery IMG`，与 `--gsi` / `--vendor` 对等：用给定镜像替换 OTA 的物理
`recovery` 分区，自动展开 sparse、按 OTA recovery 分区大小校验、用 `--avb-key`
重算 hash footer，并让产物中的刷机脚本写入该镜像。

### 现状

- `firmware.py` 的 `FIRMWARE_MAP` 已把 `recovery.img` 复制到 `firmware-update/`，
  `SAFE_PARTITIONS` 已包含 `recovery`，刷机脚本已经会写 recovery。
- `resign_chain()` 只重签 `boot`、`dtbo`、`vendor_boot`，不处理 recovery。
- 实测本机产物的顶层 `vbmeta` chain 只有 `boot`、`dtbo`、`vbmeta_system`、
  `vendor_boot`，recovery 不在 chain 内；实现仍按“可能被 chain”处理，替换后重签，
  若存在 recovery chain 会自动换用自建公钥。

### 实现

1. 新模块 `ota2fastboot/recovery.py`
   - `RecoveryImage(source, image, sparse, data_size, partition_size, signed)`。
   - `inspect_recovery(path, stock, log)`：接受文件或含 `recovery.img` 的目录；
     识别 sparse；raw 优先读 AVB footer 的 original_image_size；校验展开后数据不
     超过 OTA recovery 分区大小。
   - `prepare_recovery(info, target, log)`：复制或 `simg2img` 展开到 `.raw/`，
     不修改输入。
2. CLI：新增 `--recovery IMG`，帮助文本与 `--vendor` 对齐。
3. builder：
   - 参数脱敏。
   - 校验：需要 `--avb-key`，不能与 `--keep-avb` 同用；不限制 `--no-super`，
     因为 recovery 不在 `super` 内。
   - 复制物理镜像后、AVB 校验前保持 OTA recovery；校验通过后再替换
     `firmware-update/recovery.img`，并更新 `firmware_copied` 的 recovery 记录。
   - `resign_chain(..., recovery=..., recovery_size=...)` 重算 recovery hash footer。
   - `build.json` / `BUILD.md` 增加 recovery 信息。
4. `resign_chain`：新增可选参数；若顶层 `vbmeta` 有 recovery chain，沿用现有
   `report["signed"]` 机制改用自建 key。
5. 文档：根 `README.md` / `README.en.md` 功能、选项表、示例、构建校验；
   `ota2fastboot/__init__.py`；`tools/recovery-patch/README.md` 增加衔接说明。
6. 测试：`tests/test_recovery.py` 覆盖 inspect / 目录 / sparse / AVB footer /
   超大镜像 / 缺失路径 / prepare 复制与自覆盖保护。

### 验证

- `python3 -m unittest discover -s tests`：19 项通过（含新增 11 项）。
- `python3 -m py_compile ota2fastboot/*.py`：通过。
- 用现有 96 MiB recovery 镜像与临时 2048 位 key 实测：
  `inspect_recovery` → `prepare_recovery` → `_resign_hash_image` 后
  `avbtool verify_image` 通过，输出仍为 100663296 字节。
- 用最小伪 OTA 验证拒绝路径：
  `--recovery --keep-avb` 与 `--recovery` 无 `--avb-key` 均按预期报错。
- 未用真实 OTA 完整构建，也未实机刷入；完整构建需重新提供 OTA 目录。

### 约束

- 未改动 `--gsi` / `--vendor` / `--overrides` 现有行为。
- 分区大小来自 OTA 的 `recovery.img`，不写死机型或大小。
- 输入镜像不被修改。
