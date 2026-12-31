# OTA 转换兼容性与 AVB 自签策略

> 本文为本地开发记录，设备序列号与本机路径已脱敏；文中构建产物路径可能已清理。

日期：2026-11-24 20:16 ~ 2026-11-25 20:44
状态：A12 / A15 兼容性修复完成；AVB 自签、保留 verity、仅去强制加密旗的方案已实机验证。
合并来源：原 `avb-compat` 与 `fstab-only-test` 两份记录。

## 1. 结论摘要

### 1.1 OTA 兼容性

1. A12 构建中止是 `boot.img` v4 签名区判断过严，不是 OTA 损坏：
   A12 boot 有 `signature_size=4096`，签名从 ramdisk 按页上取整后开始；
   补丁后的 LZ4 帧只要仍在同一页数内即可增长。
2. A12 的 `vendor.img` 是 ext4，A15 主要是 EROFS；补丁工具必须同时支持两种后端。
3. A15 新增物理分区 `qweslicstore`、`rtice`，`devcfg` 还需按
   `ro.vivo.boot.devcfg_type` 二选一。
4. 从设备读取 `super` 大小在硬件层面准确，但会让产物依赖当前连接设备，
   不适合作为发布包默认策略；应显式传 `--device-size`。

### 1.2 AVB / vbmeta

在这台 iQOO 9 Pro（PD2172，A12/A15）上实测：

1. **自签 AVB 链可行**：解锁状态下 bootloader 接受自建 RSA 密钥，
   只要签名自洽；`boot` / `vendor_boot` 换钥也可。
2. **fstab 的 `avb=` 不可去**：去掉后 first-stage 挂载失败，26 秒回 fastboot。
3. **verity 不可关**：`flags=1`（HASHTREE_DISABLED）9 秒即被 ABL 拒绝，
   `flags=3`（VERIFICATION_DISABLED）黑屏 bootloop。
4. **强制加密可关**：只去 `/data` 行的 `fileencryption=`、`keydirectory=`、
   `metadata_encryption=` 并清数据后可正常开机，`avb=` 保留。
5. **改内容必须重算 hashtree**：verity 保留，修改过的动态分区要用自建密钥
   重算 hashtree 并重建、重签 `vbmeta_system`。

最终工具策略：`--avb-key` 自签整条链，保留 `avb=` 与 verity，只去强制加密旗；
不再尝试改 vbmeta flags 或删除 descriptor。

---

## 2. OTA 兼容性修复

### 2.1 boot.img v4 签名区

失败信息：

```
ABORT: boot.img: patched ramdisk needs 1601971 bytes but the signed ramdisk area is only 1601922
```

A12 `boot.img` 实测：

| 字段 | 值 |
| --- | --- |
| magic / header_version | `ANDROID!` / v4 |
| page size | 4096 |
| header_size | 1584 |
| kernel_size | 51655404 |
| ramdisk_size | 1601922 |
| signature_size | 4096 |
| ramdisk 起始偏移 | 51662848 |
| ramdisk 页容量 | 1605632（392 页） |

原逻辑要求 `len(new_frame) <= ramdisk_size`。实际签名从 ramdisk 按页上取整后开始，
只要新帧仍在同一页数内，签名位置不变。已改为允许增长到页容量并写回新的
`ramdisk_size`，跨页才拒绝。

注意：修改 ramdisk 后 boot v4 签名必然失效；本方案依赖解锁状态下的 AVB 策略，
详见第 4 节。

### 2.2 A12 vendor 是 ext4

A12 `vendor.img`：`block_size=4096`、ext4 magic `0xef53`、
`feature_incompat=0x42`（filetype + extents），无 64bit / bigalloc / inline_data。
原 `patch_erofs_image()` 遇到非 EROFS 直接跳过，导致 A12 vendor fstab 原样保留。

新增 `Ext4Image` / `patch_ext4_image()`：

- 解析 superblock、group descriptor、inode、extent tree；
- 只接受 extents，不支持 inline_data / bigalloc 等特性时显式报错；
- 按逻辑块映射到物理块，原位写入同长度内容；
- 不改 inode、xattr、时间戳，不写 superblock；
- 补丁后用 `e2fsck -fn` 与 `debugfs cat` 双重验证。

### 2.3 A15 新物理分区与 devcfg

- 固件映射改为“静态表 + `updater-script` 补充”：A15 的 `qweslicstore`、
  `rtice` 自动加入。
- 刷机脚本不再硬编码镜像表，改读 `firmware-update/flash-items-full.txt`、
  `flash-items-safe.txt`、`flash-items-modem.txt`。
- `devcfg` 按 `ro.vivo.boot.devcfg_type` 选择：
  `0` / `NULL` → `devcfg.mbn`，`1` → `devcfg_overlay1.mbn`，未知默认前者。
  `package.env` 记录 `DEVCFG_TYPE`。

### 2.4 设备探测与 super 尺寸

`--probe-device` 会读取 `super` 大小、型号、OEM/VGC 身份。影响产物的只有：

- `super_size` → `lpmake` 输出大小；
- OEM / VGC 身份 → 选择变体；
- 型号 → 追加 `MODEL_REGEX`。

问题：同一 OTA 在连机与不连机时可能产出不同的 `super.img`，不可复现；
OEM/VGC 身份还会随系统版本变化。处理：

- 默认关闭设备探测；`--require-device` 隐含探测；`--no-device` 兼容空操作。
- `package.env` 写入 `SUPER_SIZE`、`SUPER_SIZE_SOURCE`，产物自描述。
- 发布包应显式 `--device-size`，不依赖在线设备。
- 跨版本降级仍提示 anti-rollback 风险，不自动放行。

### 2.5 A12 与 A15 对比

| 项目 | A12.0.20.11 | A15.3.19.0 | 结果 |
| --- | --- | --- | --- |
| transfer.list | v4 | v4 | 兼容 |
| boot header | v4，signature 4096 | v4，signature 0 | 已修 |
| boot ramdisk | LZ4 legacy，1601922 B | LZ4 legacy，1479305 B | 兼容 |
| vendor_boot | v4，2128 header，1 个 ramdisk 表项 | 同结构 | 兼容 |
| fstab | 6391 B | 7234 B | 兼容 |
| 逻辑分区文件系统 | 全部 ext4 | 主要 EROFS | 已支持双后端 |
| vendor.img | ext4，3125415936 B | EROFS，1883803648 B | 已支持 |
| 动态分区总量 | 10.41 GiB | 9.5 GiB | 均小于 14 GiB |
| OEM / VGC 变体 | 52 / 3 | 48 / 1 | 按名称匹配 |
| 新物理分区 | 无 | `qweslicstore`、`rtice` | 已覆盖 |
| devcfg | 二选一 | 二选一 | 已按类型选择 |

核心解析路径（transfer list v4、LZ4 ramdisk、vendor_boot v4、op list、OEM/VGC）
两版通用；兼容缺口集中在 ext4 vendor、boot 签名、新物理分区与 devcfg。

---

## 3. fstab-only / vbmeta 实验

目标：判断解锁状态下 bootloader 是否只校验 vbmeta 链签名，而容忍
boot / vendor_boot / super 的内容变化；若成立，可用“stock vbmeta + 只改 fstab”
关闭 dm-verity 与强制加密。

### 3.1 实验矩阵

| 步骤 | 内容 | 结果 |
| --- | --- | --- |
| Step 2 | stock vbmeta/super，只刷 patched boot/vendor_boot | 失败，26 秒回 fastboot；内容 SHA256 与 descriptor 不符 |
| Step 2b | 自建密钥重签 stock vbmeta，flags=0 | 成功；解锁状态接受自洽自定义根密钥 |
| Step 2c | 自签 flags=3 + patched boot/vendor_boot | 失败；flags=3 被 ABL 拒绝，stock boot 对照黑屏 bootloop |
| Step 2d | 全链自签 + flags=0 + patched boot/vendor_boot | 失败，26 秒回 fastboot |
| mixedA | boot/vendor_boot 保持 OEM，链上 dtbo/vbmeta_system/vgc 换自建密钥 | 成功；链上自定义密钥被接受 |
| mixedB | boot/vendor_boot 自签但内容不变 | 成功；自签 boot 可行 |
| C1 | 只改 patched vendor_boot，boot 用 OEM 公钥 | 失败，26 秒回 fastboot |
| C1stock | boot OEM + vendor_boot 自建，但内容原样 | 成功；混合链无问题 |
| C1stockfstab | vendor_boot 重打包但 fstab 还原 stock | 成功；重打包无罪 |
| F1 | 只去 `avb=` / `verify`，保留加密旗 | 失败；去 `avb=` 即致败 |
| F4 | stock fstab，`vbmeta_system` / `vbmeta_vgc` 换成空 vbmeta | 失败，376 秒 bootloop；`avb=` 必须有 descriptor |
| F2 | 只去 `/data` 加密三旗，保留 `avb=` | 成功；清数据后正常开机 |
| G1 | `vbmeta_system` flags=1，保留 descriptors | 失败，9 秒回 fastboot；ABL 拒绝 HASHTREE_DISABLED |

### 3.2 判读

- 失败位置可用回 fastboot 的耗时区分：9 秒 = ABL 在载入 kernel 前拒绝；
  26 秒 = first-stage init 挂载失败；数百秒 bootloop = 更晚的启动阶段失败。
- `vendor_boot` header v4 的 `signature_size=0`，C1 失败不能归因于 boot signature；
  C1stock 与 C1stockfstab 进一步把原因锁定在 fstab flags。
- `verify` 只出现在 stock fstab 的 `/oem` 行；system / vendor 等逻辑分区的 verity
  完全由 `avb=vbmeta_system` 触发。因此 F1 的失败实际是去掉 `avb=`。
- `avb=` 必须保留且 descriptor 必须存在；不能通过删 descriptor 或改 flags 关 verity。
- 唯一可行路线：保留 verity，用自建密钥重算 hashtree 并重建 `vbmeta_system`，
  让 dm-verity 校验我们自己的内容。

### 3.3 最终结论

1. 自签 AVB 链可行：全自建密钥、`flags=0`、digest 正确，改过内容的
   `dtbo` / `vbmeta_system` / `vbmeta_vgc` 也被接受。
2. fstab 的 `avb=` 不可去；verity 不可关（`flags=1` 与 `flags=3` 均被拒）。
3. 强制加密可关：去 `/data` 的加密三旗并清数据后可开机。
4. 改动态分区内容必须重算 hashtree 并重建 `vbmeta_system`。

---

## 4. 最终 AVB 策略与工具实现

工具由“去 AVB”改为“自签整链、保留 verity”：

- 新增 `--avb-key PATH`（PEM 私钥）。未给 key 且未 `--keep-avb` 时直接报错。
- fstab 只去强制加密旗（`fileencryption=`、`keydirectory=`、
  `metadata_encryption=` 等），保留 `avb=`、`avb_keys=`、`verify`。
- `boot`、`dtbo` 内容不动，仅 `avbtool resign_image` 重签，保留 boot header v4 signature。
- `vendor_boot`：去加密旗后 `erase_footer` + `add_hash_footer` 重算。
- `vendor`：去加密旗后 `erase_footer` + `add_hashtree_footer`
  （`--do_not_generate_fec`；verity 不依赖 FEC）。
- `vbmeta_system`：以各分区镜像的 descriptor 重建并自签。
- `vbmeta_vgc`：`resign_image`；未签名的 vbmeta（Algorithm NONE）跳过。
- 顶层 `vbmeta`：解析原 chain descriptors，把已重签分区的公钥换成自建，
  其余保留原公钥，`flags` 保持 0。

相关代码：

- `ota2fastboot/avb.py`：`strip_fstab_flags(remove_verity=)`、`resign_chain()`、
  `_vbmeta_descriptors()`。
- `ota2fastboot/builder.py`：AVB 段改为 key 重签流程。
- `ota2fastboot/cli.py`：新增 `--avb-key`。
- `ota2fastboot/report.py`：包内说明改写。

A15 特例：

- 顶层 `vbmeta` 只有 4 条 chain：`boot:1`、`dtbo:4`、`vbmeta_system:10`、
  `vendor_boot:11`；`vbmeta_vgc` 不参与顶层 chain。
- `vbmeta_vgc.img` 是未签名 vbmeta（Algorithm NONE、1600 B、只有 prop descriptor），
  不能 `resign_image`；工具跳过未签名 vbmeta，内容不变时保持原样。
- 解包改为先写 `<name>.img.part`，完整读完再 rename，避免中断后
  `--reuse-raw` 误用半成品。
- `_resign_image` 只对独立 vbmeta 检查签名；`boot` / `dtbo` 的 vbmeta 在 footer，
  交给 avbtool 处理。

---

## 5. 验证

### 5.1 A12 自签包

- 首次完整出包：`PD2171_A_12.0.20.11.W10.V000L1-custom`（11.3 GiB）。
- `vendor_boot` / `vendor` 各去 3 个加密旗并重算 footer / hashtree；
  `vbmeta_system` 重建 6 个 descriptor；`vbmeta_vgc` 重签；
  顶层 5 条 chain 全部换自建公钥，`flags=0`。
- `avbtool verify_image --follow_chain_partitions` 通过。
- 实机刷入后首次卡 logo，清数据后进入系统：
  - `ro.boot.veritymode=enforcing`、`ro.boot.verifiedbootstate=orange`
  - `ro.crypto.state=unsupported`，`/data` 为 f2fs
  - `/vendor/etc/fstab.qcom` 保留 `avb=`，已无加密旗
- 结论：自签全链 + 重算 hashtree 可开机，修改过的 vendor 通过 dm-verity。

### 5.2 A15 自签包

- 新密钥：`~/.config/iqoo-vivo-fastboot/avb.pem`（RSA 2048，公钥 sha1 `bc24fa46…`）。
- 全量刷入后 `fastboot -w` 造成 bootloop；改用 `fastboot erase userdata`
  或 recovery 清数据后进入系统。
- 进系统确认：`release=15`、`veritymode=enforcing`、`verifiedbootstate=orange`、
  `/vendor` 由 `dm-11` 挂载为 erofs；fstab 保留 `avb=`，加密旗已去；
  基带与 SIM 正常。
- 结论：A12 与 A15 都可“自签全链 + 保留 verity + 改 fstab”正常开机。

### 5.3 `fastboot -w` 问题

A15 全量刷入后手动 `fastboot -w`：主机 `mkfs.f2fs` 后把 userdata 以 89 KB 的
sparse 映像写入，回 OKAY 后主机进入 D 状态，重启 bootloop。
推测 A15 bootloader 的 sparse userdata 写入有缺陷。

对策：刷机脚本默认改为 `fastboot erase userdata`，再擦 `metadata`、`cache`、
`frp`，Android 首次开机自行 mkfs；旧行为用 `WIPE_WITH_FASTBOOT_W=1` 开启。

### 5.4 基带 / IMEI

A12 降级并清数据后 IMEI 读空，但发生在刷 stock A12（`--keep-avb`）之后，
早于任何自签实验；A15 整套刷入后基带恢复，`ro.imei_match.status=check_ok`。

自签链只覆盖 boot、dtbo、vendor_boot、vendor、vbmeta_system、顶层 vbmeta；
`persist`、`modemst1/2`、`fsg`、`devinfo` 不在 OTA 包与刷机清单中。
结论：与 `--avb-key` 不相关；风险在跨大版本 safe flash、手动擦 NV、降级修复流程。

---

## 6. 风险与待办

| 风险 | 影响 | 处理 |
| --- | --- | --- |
| boot v4 签名失效 | 若 bootloader 仍校验 boot signature，可能不启动 | 依赖解锁 AVB 策略；文档警示 |
| ext4 直接写数据块 | 实现错误会损坏 vendor | 只改数据块，补丁后 `e2fsck` |
| 设备尺寸 / 身份 | 产物不可复现或选错变体 | 显式 `--device-size`、`--oem`、`--vgc` |
| 降级刷机 | anti-rollback 阻止或变砖 | 提示风险，不自动放行 |
| 清空 userdata | 用户数据丢失 | 重启前二次确认，默认保留 |
| A15 `fastboot -w` | bootloop | 改用 `fastboot erase` |

待办：

- [ ] 设备构建版本新于 OTA 时补充 anti-rollback 警告。
- [ ] 评估 `--probe=validate`：只校验型号/变体，不采用设备尺寸。
- [ ] 增加“同 OTA + 固定 `--device-size`，连机与不连机产物一致”的自动化验证。
- [ ] `--reuse-raw` 在开 AVB 时的 vendor 重解包回归。
- [ ] 旧版 platform-tools 下 `fastboot -w` 回退分支实机验证。

## 7. 关键提交与产物

- `22de15f feat(avb): re-sign the chain with a custom key`
- 兼容性阶段提交：`ed31409`、`4c9ad52`
- A12 自签包：`PD2171_A_12.0.20.11.W10.V000L1-custom`（11.3 GiB）
- A15 自签包：`PD2171_A_15.3.19.0.W10.V000L1-custom`
- 密钥：`~/.config/iqoo-vivo-fastboot/avb.pem`，公钥 sha1 `bc24fa46…`
