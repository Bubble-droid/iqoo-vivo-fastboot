# 适用范围、功能与环境要求

## 适用范围

### 支持的卡刷包

只支持 **官方完整（全量）卡刷包**，且必须是解包后的目录，不是 zip、不是增量包、不是 `payload.bin`。

| 项目 | 要求 |
| --- | --- |
| 包类型 | 官方完整卡刷包（full OTA），非增量 / 差异包 |
| OTA 类型 | `META-INF/com/android/metadata` 中 `ota-type=BLOCK`；`package-type` 通常为 `dota` |
| 分区布局 | **A-only / 单槽**，分区名不带 `_a` / `_b` 后缀 |
| 动态分区数据 | `*.transfer.list`（版本 4）+ 完整 `*.new.dat`、分段 `*.new.dat.1..N` 或 Brotli `*.new.dat.br` |
| 物理镜像 | `firmware-update/` 下的 `.img`、`.mbn`、`.elf`、`.bin`，按原文件名和内容复制 |
| 变体目录 | `oem/`、`vgc/` 可选，各自带 `dynamic_partitions_op_list_<变体名>` |
| 必需元数据 | `post-version`（输出目录名）、`pre-device`、`post-build` |

输入目录至少应包含：

```text
META-INF/com/android/metadata
META-INF/com/google/android/updater-script
dynamic_partitions_op_list
*.transfer.list
*.new.dat  或  *.new.dat.N  或  *.new.dat.br
firmware-update/
oem/        # 可选，OEM 制式
vgc/        # 可选，VGC 变体
```

如果拿到的是 zip：

```bash
unzip -q <full-ota>.zip -d <full-ota>
```

**快速判断能否转换：**

1. 解包目录里有 `dynamic_partitions_op_list`、`*.transfer.list`、`*.new.dat*`；
2. `metadata` 中 `ota-type=BLOCK`；
3. 有 `firmware-update/` 和 `updater-script`；
4. 动态分区名不带 `_a` / `_b`；
5. 固件是 `xbl`、`abl`、`tz`、`hyp`、`devcfg` 这类高通命名。

五项都满足才适合使用本工具。

### 镜像打包方式与输出格式

- 输入动态分区采用 Android block OTA 的 transfer list + `new.dat` 数据流，工具按块还原为 raw 分区镜像（ext4 或 EROFS，取决于原厂）。
- 所有动态分区加上 `oem/`、`vgc/` 选中的变体，由 `lpmake` 合并成一个 **稀疏 `super.img`**，大小等于目标设备的 `super` 分区。
- `boot`、`vendor_boot`、`dtbo`、`recovery`、`vm-bootsys` 等保持 raw 镜像；默认只在原 LZ4 ramdisk 帧内原地改写 fstab，不重建 cpio。
- `vbmeta*` 与 bootloader / modem / UFS 固件按原文件复制，不重新签名、不重新打包。
- 输出包同时包含刷机脚本、`package.env`、SHA-256 清单、构建报告和刷机镜像清单。

### 支持的机型和 CPU

| 项目 | 情况 |
| --- | --- |
| 实测机型 | iQOO 9 Pro（PD2171 系列），Android 12 与 Android 15 各一份全量包；同代 iQOO 9 共用布局，未单独实测 |
| CPU 平台 | 高通骁龙 8 Gen 1（SM8450） |
| 设计范围 | vivo / iQOO 高通平台、A-only、block OTA、vivo 动态分区布局 |
| 其他骁龙机型 | 未实测。OTA 结构、分区名与固件映射一致时可以尝试，但不保证可开机 |
| 其他 Android 版本 | 未实测。代码自适应 boot v3/v4、vendor_boot v3/v4、LZ4、ext4 / EROFS，但仅 A12 / A15 验证过 |
| 不支持 | 联发科（MTK）、三星 Exynos、Google Tensor；A/B 或 Virtual A/B 机型；`payload.bin` 通用 OTA |

### 欠缺的能力

- **不刷机、不解锁、不救砖。** 工具只生成并校验线刷包；解锁 Bootloader、进入 Fastboot、EDL 恢复都要自行处理。
- **不处理增量包 / 差异包。** 必须是完整全量包。
- **不支持 `payload.bin` 和整包 `.bin` 格式。** 只认 transfer list + `new.dat` 的解包目录。
- **不支持 A/B、Virtual A/B。** 没有槽位后缀、`super` 双槽或 `boot_a` / `boot_b` 的处理逻辑。
- **不支持联发科。** 固件映射、`devcfg` 与分区命名都按高通平台编写。
- **不自动确定 `super` 大小。** 默认 14 GiB（iQOO 9 / 9 Pro）；其他机型需显式 `--device-size`，或用 `--probe-device` 读取手机。
- **不保证跨机型、跨版本可开机。** 不同批次的 OEM / VGC 身份、bootloader 与 anti-rollback 状态都可能不同。
- **GSI 不保证可开机。** `--gsi` 只替换 `system`；`vendor`、`odm` 等仍来自 OTA。GSI 的 `skip_mount.cfg` 声明运行时不挂载的逻辑分区（如 `product`、`system_ext`）会从 `super` 删除，空间留作 `super` 空闲；`oem` 始终保留，因为刷机脚本的 OEM 修复步骤需要写入该逻辑分区。`--keep-skipped-partitions` 可保留旧布局。跨 Android 版本或内核基线不足时可能停在开机动画，或出现依赖新内核的功能缺失。
- **不规避 anti-rollback。** 跨版本降级可能被 bootloader 拒绝。
- **不自动清空数据。** 刷机脚本只在重启前询问，默认保留；清空会丢失全部应用和文件。
- **构建端只在 Linux 上验证。** macOS 未验证；Windows 只作为刷机端，不提供构建流程。
- **需要自备 AVB 私钥。** 默认构建用 `--avb-key` 指定的密钥重签整条校验链；没有密钥时只能 `--keep-avb`。私钥泄露等于任何人都能给你的设备签系统镜像。

## 功能

- 重建全部动态分区：`system`、`vendor`、`product`、`system_ext`、`odm`、`vendor_dlkm`
- `--gsi`：用 GSI 的 `system.img` 替换 OTA 的 `system`，自动展开 sparse、按需放大逻辑分区、重算并重签 AVB；默认清理仍挂载原厂分区中失效的 ART 预编译产物、不可用 overlay/APK 并按实际大小重建分区（`--keep-stock-files` 可关闭）；构建时比较 GSI 与 OTA `boot.img` 的内核基线
- `--recovery IMG`：用 `IMG` 整体替换物理 `recovery` 分区，自动展开 sparse、按 OTA recovery 分区大小校验、重算 hash footer 并重签 AVB
- `--overrides DIR`：构建期把文件覆盖进动态分区镜像，支持 ext4 与 EROFS，覆盖后重算 hashtree 并重签 AVB
- 支持完整 `*.new.dat`、分段 `*.new.dat.1..N` 与 Brotli `*.new.dat.br`
- 重建 `vm-bootsys` 等 `super` 之外的块镜像（OTA 提供时）
- 用 `lpmake` 生成与设备 `super` 分区同尺寸的稀疏 `super.img`
- 构建时默认不读取设备；`--probe-device` 可读取实际 `super` 大小、OEM/VGC 身份、`devcfg` 类型和机型；ADB 读不到 `super` 大小时自动进 bootloader 补读
- 自适应 Android 12 / Android 15 两类固件：boot v3/v4、vendor_boot v3/v4、LZ4 ramdisk、ext4 或 EROFS vendor、不同物理分区集合与 OEM/VGC 变体数量
- 从 `updater-script` 自动补全静态表之外的物理分区（如 A15 的 `qweslicstore`、`rtice`），并生成刷机脚本读取的镜像清单
- `devcfg` 按 `ro.vivo.boot.devcfg_type` 只打包并刷写匹配的镜像（`--devcfg-type` 可覆盖）
- 提取选中 OEM 制式的修复镜像；`--all-oem` 时提取全部制式
- 提取 `vgc/` 变体并写入 `super`
- 复制完整线刷所需的 bootloader、modem、xbl、tz 等物理镜像
- 自动生成包内 `README.md`、`package.env`、平台对应的刷机脚本、校验脚本、构建报告和 SHA-256 清单
- 目标平台决定脚本类型：`linux` / `macos` 为 bash，`windows` 为原生 PowerShell + `.cmd`
- 可选 Windows 目标：`--target-platform windows` 配合 `--platform-tools-dir` 时把 Windows `adb.exe` / `fastboot.exe` 放入 `platform-tools/`
- 构建日志与报告默认脱敏设备序列号，只保留后四位；`--keep-serial` 可关闭
- 默认保留 dm-verity，用 `--avb-key` 指定的私钥重签 `boot`、`dtbo`、`vendor_boot`、`vbmeta_system`、`vbmeta_vgc` 与顶层 `vbmeta`，并只移除 fstab 中的强制加密标记；`--keep-avb` 可保留原厂校验
- 校验：`e2fsck`、`lpdump`、AVB 链、脚本引用完整性、稀疏镜像展开尺寸
- 生成文件中不包含构建机的绝对路径

## 环境要求

### 构建端

| 工具 | 用途 |
| --- | --- |
| Linux x86_64 | 构建主机；当前只在 Linux 验证，macOS / Windows 构建未验证 |
| `python3` 3.8+ | 运行转换器 |
| `brotli` | 解压 `*.new.dat.br` |
| `lpmake` / `lpdump` | 生成并校验 `super.img` |
| `e2fsck` | 校验 ext4 分区镜像 |
| `debugfs` / `resize2fs` | 修改 ext4 分区镜像，并在 GSI 清理后缩容 |
| `dump.erofs` / `fsck.erofs` / `mkfs.erofs` | 读取、校验并重建 EROFS 分区镜像 |
| `aapt2` / `apksigner` | 可选：GSI 清理时比较 overlay 资源与 APK 签名；缺失时跳过对应检查并告警 |
| `avbtool` | 校验并重签 AVB 链、重算 hashtree；`--skip-avb` 可跳过校验 |
| `liblz4` | 修改 vendor_boot ramdisk 与 EROFS fstab 时重压缩；`--keep-avb` 可跳过 |
| `adb` / `fastboot` | 仅在 `--probe-device` / `--require-device` 时探测；刷机时使用 |
| 约 25 GiB 空闲磁盘 | 峰值约为动态分区总和 × 2 + 固件大小 × 2 |

Debian / Ubuntu：

```bash
sudo apt install python3 brotli android-sdk-libsparse-utils e2fsprogs liblz4-1
```

`avbtool` 来自 AOSP `external/avb`；部分发行版需要自行放入 `PATH`。

### 刷机端

| 平台 | 要求 |
| --- | --- |
| Linux / macOS | `bash`、Android platform-tools（`adb` / `fastboot`）、USB 连接 |
| Windows | PowerShell 5.1+（Windows 10/11 自带）、Android platform-tools、USB 连接 |

刷机包默认跟随构建主机生成脚本；给 Windows 用户制作时加 `--target-platform windows`。
