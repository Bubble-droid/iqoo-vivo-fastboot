# 功能细节：GSI、recovery、boot、overrides 与设备探测

## 使用 GSI

`--gsi` 把 GSI 的 `system` 放进 `super`；GSI 未跳过的动态分区仍来自 OTA：

```bash
./ota2fastboot.py /path/to/<full-ota> \
    --gsi /path/to/gsi-directory-or-system.img \
    --avb-key ~/.config/iqoo-vivo-fastboot/avb.pem \
    --output build/out/fastboot/<full-ota>-gsi-fastboot
```

- **输入形式**：目录（读取其中的 `system.img` 和 `build.prop`）或直接的 `system.img`。`system.img` 可以是 sparse 或 raw；sparse 会自动用 `simg2img` 展开，再复制进构建目录，不会改动原始 GSI。
- **分区大小**：`--gsi` 时 `system` 逻辑分区直接按 GSI 实际所需大小设置（数据 + hashtree + 4 MiB 余量，4 KiB 对齐），不再沿用 OTA 的原 `system` 大小，因此国行大 `system` 底包也不会留下数 GiB 的空分区。`--overrides` 放不下时仍会自动扩容，并重新检查 `super` 总容量。
- **AVB**：GSI 自带的 hashtree / footer 由别的密钥签名，构建会先 `erase_footer`，再按目标分区大小重算 hashtree，并用 `--avb-key` 重签 `system`、`vbmeta_system` 和顶层 `vbmeta`。因此 `--gsi` 不能和 `--keep-avb` 同用。
- **内核基线**：从 GSI 的 `build.prop` 读取 Android SDK，按 Android 15/16 → 5.10、Android 17+ → 5.15 的基线比较 OTA `boot.img` 的内核版本。设备内核偏低时只打印警告，不阻断出包。基线只是经验参考：Android 17 的 crDroid 13.1 GSI 已在 5.10.233 上实测启动，因此警告不代表一定失败，但仍可能出现依赖新内核的功能缺失。
- **删除未挂载分区**：构建读取 GSI 内的 `system_ext/etc/init/config/skip_mount.cfg`，按 AOSP 的 glob 语义匹配逻辑分区挂载点。crDroid GSI 声明跳过 `/product`、`/system_ext`、`/oem`，因此 `product`、`system_ext`、`oem` 都不再写入 `super`，空间留作 `super` 空闲。运行时的 `product` / `system_ext` 来自 GSI 内嵌副本。包内 `super` 不含 `oem` 分区时，刷机脚本与 `fix-oem` 会自动跳过 OEM 修复。没有该文件或未匹配时保持旧布局；`--keep-skipped-partitions` 可强制保留全部 OTA 分区。sparse GSI 在 `--dry-run` 下不展开，无法探测，会保留全部分区。
- **数据**：GSI 与厂商数据/加密状态不兼容时可能无法开机；首次启动前建议清空 `userdata`，刷机脚本会在重启前询问。

参考：AOSP [GSI 刷写要求](https://source.android.com/setup/build/gsi#flashing-gsis) 与 [crDroid GSI Treble README](https://github.com/Doze-off/crdroid_gsi_treble/blob/16.2/README.mkdn)。

### GSI 原厂分区自动清理

`--gsi` 默认在提取仍挂载的原厂分区后、应用 `--overrides` 与重签 AVB 前执行清理；`--keep-stock-files` 可关闭。规则依据镜像与 APK manifest 内容删除以下路径：

- 删除 `<partition>/{app,priv-app}/**/oat` 目录中的原厂 ART 预编译产物（保留 APK）。
- 删除原厂分区中的全部 overlay APK（manifest 含 `<overlay>` 或位于 `overlay/` 下）：GSI 自带系统资源与主题，原厂 overlay 会覆盖 GSI 的 framework / Wi-Fi 等资源。
- 删除不可用或无效的原厂 app APK：`minSdkVersion` 高于 GSI SDK、`minSdkVersion` 高于 `targetSdkVersion`、平台共享 UID 签名冲突、缺失 required `<uses-library>`、与 GSI 同包名且签名不同且版本不高于 GSI 版本而被遮蔽；签名比较使用 `apksigner`，缺失时跳过对应检查并记录警告。
- 删除非 persistent 且不含 Activity 的原厂 app APK（仅 service、receiver 或无组件，例如辅助服务与驱动元数据包）；带 Activity 或声明 `android:persistent` 的应用保留。
- lib/bin 文件不做扫描也不自动删除，全部保留。
- 未挂载或已从 `super` 删除的分区、vendor HAL/固件、`vendor_dlkm` 模块、`etc` 配置不会被清理；用户 `--overrides` 优先于自动清理，冲突路径跳过自动清理。
- 清理并入 overrides 的删除计划，修改过的分区按清理后的实际镜像大小重建并缩容到 AVB 所需最小分区大小：EROFS 走整树重建，ext4 在可用时执行 `resize2fs -M`。新大小写回 `super` 计划，用于 `lpmake`、AVB hashtree 与报告；`meta/BUILD.md` / `meta/build.json` 记录删除清单、字节数与分区大小变化。启用清理时会忽略 `--reuse-raw` 重新提取原厂分区。
- `--dry-run` 不提取 OTA 分区，无法预览清理结果，只记录清理会在提取后执行。
- 与 `--overrides` 同时使用时，用户新增/替换内容仍按 `--overrides` 规则处理；清理只追加删除项。需要保留全部原厂文件时使用 `--keep-stock-files`。

## 替换 recovery 分区（--recovery）

`--recovery IMG` 用整块镜像替换 OTA 的物理 `recovery` 分区，和 `--gsi` 对称：

```bash
./ota2fastboot.py /path/to/<full-ota> \
    --recovery /path/to/recovery-patched.img \
    --avb-key ~/.config/iqoo-vivo-fastboot/avb.pem \
    --output build/out/fastboot/<full-ota>-recovery-fastboot
```

- **输入形式**：`IMG` 可以是 recovery 镜像，也可以是包含 `recovery.img` 的目录。镜像可以是 sparse 或 raw；sparse 会自动用 `simg2img` 展开，不会改动原始文件。
- **分区大小**：以 OTA 的 `recovery.img` 大小作为物理分区大小；替换镜像展开后不得超过该值，否则构建直接报错。镜像偏小时由新的 AVB footer 补齐到分区大小。
- **AVB**：替换后的 `recovery.img` 会重算 hash footer，并用 `--avb-key` 重签；需要 `--avb-key`，不能和 `--keep-avb` 同用。若顶层 `vbmeta` 存在 recovery chain，会一并改用自建 key。
- **与 `--no-super`**：recovery 不在 `super` 内，因此可以单独替换，不受 `--no-super` 限制。
- **典型用法**：先用 `tools/recovery-patch` 生成已适配的 `recovery-patched.img`，再交给 `--recovery` 打进完整刷机包。

## 替换 boot 分区（--boot）

`--boot IMG` 用整块镜像替换 OTA 的物理 `boot` 分区，主要用于带 KernelSU 等
启动期补丁的 boot 镜像：

```bash
./ota2fastboot.py /path/to/<full-ota> \
    --boot build/out/patches/boot-patch/boot-patched.img \
    --avb-key ~/.config/iqoo-vivo-fastboot/avb.pem \
    --output build/out/fastboot/<full-ota>-ksu-fastboot
```

- **输入形式**：`IMG` 可以是 boot 镜像，也可以是包含 `boot.img` 或
  `firmware-update/boot.img` 的目录；必须是 raw 镜像，sparse 会直接报错。
- **分区大小**：以 OTA 的 `boot.img` 大小作为物理分区大小；替换镜像的数据部分
  不得超过该值。偏小时由新的 AVB footer 补齐到分区大小。
- **AVB**：替换后的 `boot.img` 会重算 hash footer，并用 `--avb-key` 重签；
  需要 `--avb-key`，不能和 `--keep-avb` 同用。boot header v4 的内嵌签名块保持
  输入原样，bootloader 实际校验的是 AVB footer。
- **与 `--gsi`**：同时使用时，GSI 的内核基线检查读取替换后的 boot 镜像，而不是
  OTA 原镜像。
- **典型用法**：先用 `tools/boot-patch` 生成已注入 KernelSU 的
  `boot-patched.img`，再交给 `--boot` 打进完整刷机包。boot-patch 已签过一次，
  打包时会按 OTA 分区大小再签一次，属于预期行为。

## 构建期文件覆盖（--overrides）

`--overrides DIR` 在动态分区镜像生成后、AVB 重签和 `super` 打包前，把 `DIR` 中的文件写入分区镜像。效果类似 Magisk 模块的文件替换，但直接写进镜像并随 AVB 一起签名。

可覆盖的分区：

| 分区 | 本机 A15 文件系统 | 说明 |
| --- | --- | --- |
| `system` | OTA 为 EROFS；`--gsi` 后为 ext4 | 两种文件系统都支持 |
| `system_ext` | EROFS | |
| `product` | EROFS | |
| `vendor` | EROFS | 同时会经过现有的 fstab 补丁 |
| `vendor_dlkm` | EROFS | |
| `odm` | EROFS | |

不可覆盖：`boot`、`dtbo`、`vendor_boot`、`oem`、`vgc`、bootloader 与其它物理固件分区。这些分区的内容修改仍由现有 fstab / OEM / VGC 逻辑处理，或需要原厂签名。

### 目录结构

```text
overrides/
├── remove.txt                 # 可选：要删除的目录，每行 partition/path
├── replace.txt                # 可选：要整体替换的目录，每行 partition/path
├── system/
│   ├── etc/fonts.xml
│   ├── bin/my-tool
│   └── fonts/
│       ├── .replace           # 用本目录整体替换 /system/fonts
│       └── Custom.ttf
├── product/
│   └── etc/permissions/foo.xml
├── vendor/
│   └── etc/.remove            # 删除 /vendor/etc
├── system_ext/
├── vendor_dlkm/
└── odm/
```

约定：

- `overrides/<partition>/<path>` 对应分区内 `/<path>`；目标目录不存在时自动创建。若 `system` 镜像是 system-as-root（镜像根目录有 `system/build.prop`），则按运行时视角处理：`overrides/system/fonts/...` 写入镜像的 `system/fonts/...`，即运行时 `/system/fonts/...`。已经在源目录中写成 `overrides/system/system/...` 的旧路径仍然有效，会得到相同结果。
- 若 system-as-root 镜像根目录的 `/product`、`/system_ext` 是指向 `/system/product`、`/system/system_ext` 的符号链接，且目标目录在 `system` 镜像内真实存在，则对应的独立逻辑分区不会挂载；此时 `overrides/product/...`、`overrides/system_ext/...` 会自动写入 `system/product/...`、`system/system_ext/...`，无需手动改路径。根目录是真实目录、分区正常挂载的机型保持原行为。
- `.replace` 放在目录内，表示删除目标目录后，用该目录的内容整体替换；目录内不能同时放 `.remove`。
- `.remove` 放在目录内，表示删除对应的目标目录；该目录内不能有其他文件。
- `remove.txt` / `replace.txt` 使用 `partition/path`，例如 `system/etc/preload`；空行和 `#` 注释忽略。
- 拒绝绝对路径、`..`、空路径、未知分区、分区根目录的整体删除/替换，以及源文件名中的空白和控制字符。
- 覆盖已有文件时，普通合并会替换文件内容；覆盖已有目录时递归合并。
- 同一 inode 的多个覆盖文件保留硬链接关系；符号链接按链接写入。
- 不支持设备节点、FIFO、socket；遇到会报错。
- `--resume` 时会禁用 `--reuse-raw`，避免覆盖被重复应用；`--reuse-super` 也会因分区内容变化而失效。

### 权限与 SELinux

- uid/gid 统一为 `0`。
- 目录 mode 统一为 `0755`；普通文件按源文件是否可执行设为 `0755` / `0644`；符号链接为 `0777`。
- 覆盖已有路径优先保留目标原 SELinux 标签；EROFS 还会保留原 `security.capability` 等 xattr。ext4 覆盖已有文件只保留原 SELinux 标签，capability / ACL 不保留。
- 新路径从镜像内的 `*_file_contexts` 解析标签；解析不到时继承最近父目录的标签，再回退到分区默认标签（`system_file` / `vendor_file`）。
- 新建可执行文件可能缺少专用 `*_exec` 标签；需要时请在 `file_contexts` 能匹配的路径下放置，或先确认目标策略。

### AVB 与构建

- 覆盖后的分区会并入 `modified`，由 `resign_chain()` 重算 hashtree、重建 `vbmeta_system` 并重签顶层 `vbmeta`。
- 覆盖前会跳过原 OTA AVB 链验证，因为链已不再匹配；随后按 `--avb-key` 重建。
- `--overrides` 需要 `--avb-key`，不能与 `--keep-avb` 或 `--no-super` 同用。
- EROFS 分区采用“解包整树 + 带 xattr 的 PAX tar + `mkfs.erofs` 重建”，需要额外磁盘和时间；重建后如果超过当前分区大小，会在 `super` 允许范围内自动扩容。
- 覆盖内容放不下时默认自动扩容目标逻辑分区：ext4 先利用分区已声明但镜像未使用的空间，仍不足再扩大分区；EROFS 按重建后的镜像大小扩容。新大小会写回构建计划，用于 `lpmake`、AVB hashtree 和最终报告，并为 AVB hashtree / footer 预留空间。
- 扩容上限为 `--device-size` 扣除 `super` 元数据预留和其它逻辑分区后的剩余空间；超过上限仍会报错。传 `--no-grow-overrides` 可禁止扩容，让空间不足直接失败。
- `meta/BUILD.md` 与 `meta/build.json` 会记录每个分区的文件、目录、符号链接、删除与替换数量，以及路径映射和分区扩容结果。

示例：

```bash
python3 -m ota2fastboot /path/to/<full-ota> \
    --overrides ./overrides \
    --avb-key ~/.config/iqoo-vivo-fastboot/avb.pem \
    --output build/out/fastboot/<full-ota>-override-fastboot
```

先加 `--dry-run` 检查覆盖计划和分区列表；写入、刷机前请自行确认目标路径和 SELinux 策略。

## 设备探测（可选）

默认不探测设备。只有传入 `--probe-device` 或 `--require-device` 时才读取。转换器只接受 **ADB 连接**。若手机只处于 Fastboot 模式，不会探测；请先启动 Android 并开启 USB 调试。探测不写入、不刷机、不解锁。

| 阶段 | 读取内容 | 用途 |
| --- | --- | --- |
| ADB | `getprop`（机型、OEM/VGC 身份、Android 版本、指纹、解锁状态、`ro.vivo.boot.devcfg_type`）、`/dev/block/mapper`、`df -k` | 选择 OEM/VGC、`devcfg` 类型、机型校验、`MODEL_REGEX`、构建报告 |
| 自动进 bootloader | `fastboot getvar all`（`partition-size:super`、`current-slot`、`unlocked` 等）、`fastboot oem product-model` | ADB 读不到的 `super` 大小、当前槽位等；读完自动 `fastboot reboot` 回 Android |

- 不传 `--probe-device` 时，`super` 大小取 `--device-size`，否则为 14 GiB；OEM/VGC 取 OTA 自动匹配结果；`devcfg` 默认按类型 `0`。
- 探测时 ADB 取不到 `super` 精确大小，才自动重启进 bootloader；若 ADB 已能读到，或显式传了 `--device-size`，则不会重启。
- 进 bootloader 后若在超时内未出现，或读取失败，则继续使用 ADB 数据与默认值，不中断构建。
- 设备报告的 `super` 大小或 bootloader 读取值优先于内置默认值；显式传入 `--device-size` 时仍以命令行为准。
- 设备报告的 OEM 身份存在于 OTA 中时，`--oem auto` 直接选它；VGC 同理。跨 Android 版本转换时，新版本身份可能不在旧 OTA 中，此时会回退到 OTA 机型匹配并记录日志。
- 设备机型与 OTA 的 `pre-device` / `hardware-device` 不匹配时，默认忽略设备数据，继续按 OTA 元数据构建；`--skip-device-check` 强制使用设备数据，`--require-device` 要求必须有兼容的 ADB 设备。
- 设备报告的 model / product 会追加到 `package.env` 的 `MODEL_REGEX`，让刷机时的机型检查接受真实设备。
- 探测结果写入 `meta/build.json` 的 `target_device` 字段，并出现在 `meta/BUILD.md` 中；序列号默认脱敏为后四位。
- 构建日志中的设备序列号同样默认脱敏；需要完整记录时加 `--keep-serial`。
- ADB 重启至 bootloader 再返回 Android 需要一定时间；期间请保持 USB 连接。
- 为了可复现产物，发布包建议 **不加** `--probe-device`，并显式指定 `--device-size`。

## 构建校验

1. `e2fsck -fn`：所有 ext4 镜像，包括 `oem`、`vgc`
2. `lpdump`：确认 `super.img` 中每个动态分区存在且不小于 op list 声明值
3. `avbtool verify_image --follow_chain_partitions`：
   - `vbmeta`（含 `boot`、`dtbo`、`vendor_boot`、`recovery`、`vm-bootsys`）
   - `vbmeta_system`（含全部动态分区）
   - `vbmeta_oem`
   - `vbmeta_vgc`

   默认的自签构建会先在打补丁之前对原始 OTA 镜像执行一次；构建末尾还会对自签结果再校验一次，失败仅告警。
4. 脚本引用检查：生成的 `firmware-update/flash-items-*.txt` 中每个必需镜像都存在
5. 稀疏镜像展开尺寸等于请求的 `super` 大小（`--device-size`、设备探测值或默认值）
6. SHA-256 清单可验证：

```bash
./verify.sh
```

```powershell
.\verify.cmd
```

清单覆盖除 `meta/build.log` 和清单文件自身以外的全部文件。
