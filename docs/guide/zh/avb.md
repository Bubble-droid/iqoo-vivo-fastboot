# AVB、dm-verity、密钥与基带

## AVB、dm-verity 与强制加密

默认构建**保留 dm-verity**，并用 `--avb-key` 指定的私钥重签整条校验链：

- `boot.img`、`dtbo.img`：内容不动，仅用 `avbtool resign_image` 重签尾部 vbmeta，避免破坏 boot header v4 自带的 4096 字节签名；
- `vendor_boot.img`：改写 ramdisk 中 `fstab.qcom`，移除 `fileencryption=...`、`keydirectory=...`、`metadata_encryption=...` 等强制加密标记，然后用 `erase_footer` + `add_hash_footer` 重算 hash footer；
- `vendor.img`：改写 `/etc/fstab.qcom`（ext4 / EROFS 自动识别），移除同样三类标记，再重算 dm-verity hashtree；bootloader 为 `vbmeta_system` 里的每个逻辑分区计算新的 descriptor；
- `vbmeta_system`：用各分区镜像的最新 descriptor 重建并自签；`vbmeta_vgc` 直接 `resign_image`；
- 顶层 `vbmeta`：解析原 chain descriptors，已重签的分区换成自建公钥，其余保留原公钥；`flags` 保持 `0`。

之所以不是“去掉 AVB”，是因为 iQOO 9 Pro 的 bootloader 拒绝 AVB disable 标记：`flags=1` 与 `flags=3` 都会在几秒内退回 fastboot，且 fstab 里的 `avb=` 一旦删除，first-stage 挂载直接失败。保留 `avb=`、`verify`、`vverify` 与 `flags=0`、改用自签密钥，是唯一验证可行的路径。刷机脚本按普通镜像直接写入 `vbmeta*`，不再附加 `--disable-verity` / `--disable-verification`，因此也不会触发部分 platform-tools 的 `Failed to find AVB_MAGIC at offset: 0` 缺陷。

补丁保持每个文件大小不变（删除的标记用空格补齐），不需要重建 cpio，也不改动 ext4 inode / EROFS 元数据。AVB 链校验在打补丁之前对原始 OTA 镜像完成，构建末尾再对重签结果做一次本地 `avbtool verify_image --follow_chain_partitions`（失败只告警，不阻断出包）。

`add_hashtree_footer` 在本机走 `--do_not_generate_fec`：`avbtool` 生成 FEC 需要外部 `fec` 工具，而 dm-verity 校验不依赖 FEC。若需要与原厂一致的 FEC 布局，自行安装 `fec` 后去掉该参数。

若希望保留原厂校验与强制加密，构建时加 `--keep-avb`；包内 `package.env` 的 `AVB_STRIPPED` 仅用于记录最终状态，镜像内容本身才是依据。

### 生成本地密钥

AVB 私钥与 APK 签名 keystore 都由 `dev/generate-keys.sh` 一次生成，放在 `$XDG_CONFIG_HOME/iqoo-vivo-fastboot/`（默认 `~/.config/iqoo-vivo-fastboot/`）：

```bash
./dev/generate-keys.sh                # 只生成尚不存在的密钥
./dev/generate-keys.sh --force        # 重新生成，旧密钥备份为 *.bak.<时间戳>
./dev/generate-keys.sh --only avb     # 只重新生成 AVB 密钥（不动 keystore）
./dev/generate-keys.sh --dry-run      # 预览
```

规范信息（owner、project、model、DN）从 git `remote.origin.url`（`user.name` 回退）与 profile 名推导，也写进同目录的 `identity.txt`。AVB 默认用 RSA 2048 位，与工具使用的 `SHA256_RSA2048` 匹配；APK keystore 用规范 DN（`CN=io.github.<owner>.<project>, O=<owner>, OU=<project>`）。可用 `--owner` / `--project` / `--model` / `--avb-bits` / `--only` 覆盖；`--avb-bits` 必须与签名算法一致（`SHA256_RSA2048` 对应 2048 位，`SHA256_RSA4096` 对应 4096 位），否则 `avbtool` 会报 key size 不匹配。需要本机装有 `openssl`、`avbtool`、`keytool`。

密钥只需生成一次，之后所有构建都用同一把，否则新旧包不能混刷。私钥不要提交进仓库、不要外传；丢失后无法再给已刷入的自签系统追加签名，泄露则任何人都能给你的设备签系统镜像。换钥匙后必须把 `boot`、`dtbo`、`vendor_boot`、`vbmeta_system`、`vbmeta_vgc`、`vbmeta` 和 `super` 整套一起重刷。

移除强制加密后，已加密的 `userdata` 可能需要清空才能启动。刷机脚本在全部写入完成、自动重启之前会询问是否清空数据（默认保留）：确认后改用 `fastboot erase userdata`，再补擦 `metadata`、`cache`、`frp`，Android 首次开机会自行建立文件系统。`fastboot -w` 不再默认使用：它会让主机生成与整个 userdata 等大的 f2fs 镜像再以 sparse 写入，部分 A15 bootloader 会在传输中卡死并留下半格式化的 userdata，导致 bootloop；确需时设 `WIPE_WITH_FASTBOOT_W=1`。只清理数据分区，系统、boot、vendor、super、modem 与 OEM 分区保持已刷入状态。

### 基带、IMEI 与 AVB

AVB 重签只改动系统校验链，不涉及基带校准与 IMEI / MEID 存储。改写 fstab、重算 hashtree、替换签名密钥都不会改变 NV 分区。

- AVB 链覆盖 `boot`、`dtbo`、`vendor_boot`、`vendor`、`vbmeta_system` 与顶层 `vbmeta`。`vbmeta_vgc` 在部分版本中本身未签名，构建时保持原样。
- IMEI / MEID 存放于 `persist`、`modemst1`、`modemst2`、`fsg`，部分平台还包括 `devinfo`。这些分区不在 OTA 包内，也不在 `flash-items-*.txt` 中；构建不生成，刷机脚本不写、不擦。
- 清空数据只处理 `userdata`、`metadata`、`cache`、`frp`，`persist` 保持挂载。`fastboot -w` 同样不操作 NV 分区。
- 基带固件为 `modem`（`NON-HLOS.bin`）及 `dsp`、`bluetooth`、`qupfw`，由高通 PIL 独立校验，与 AVB 链无关。解锁与 `verifiedbootstate=orange` 只改变信任链，不影响 NV。

可能影响基带或 IMEI 的操作：

1. **跨大版本只刷 Android 分区。** `flash.sh` 不写 bootloader 与 modem。A12 系统搭配 A15 的 abl / modem（或反之）时，RIL 可能读不到基带或 IMEI。A12 与 A15 之间切换应使用 `flash-full.sh`，同步写入 xbl、abl、tz、hyp 与 modem。
2. **手动擦除 NV 分区。** 不要执行 `fastboot erase persist`、`modemst1`、`modemst2`、`fsg` 或 `devinfo`。擦除后 OTA 包无法恢复 IMEI，只能依赖完整字库或 NV 备份。
3. **降级触发的修复流程。** vivo 可能在跨版本回退时进入额外修复或清数据流程。跨版本实验前应备份完整字库。

诊断时注意：vivo 零售版对普通 `adb shell` 隐藏 IMEI，`getprop persist.radio.imei` 与 `ro.ril.oem.imei` 返回空并不表示 IMEI 丢失。应以系统设置中的“关于手机”或拨号 `*#06#` 为准。
