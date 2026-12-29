# 使用指南：快速开始、输出结构、刷机脚本与选项

## 快速开始

```bash
git clone <repo>
cd <repo>

./ota2fastboot.py /path/to/<full-ota>
```

默认输出到 `build/out/fastboot/<OTA 名称>-fastboot/`，其中 `<OTA 名称>` 取自 OTA 元数据的 `post-version`，而非来源目录名。例如 `.firmwares/PD2171_A_12.0.20.11.W10.V000L1-update-full` 对应 `build/out/fastboot/PD2171_A_12.0.20.11.W10.V000L1-fastboot/`。

默认**不读取**已连接设备，产物只由 OTA 与命令行参数决定，因此同一个 OTA 重复构建得到相同的 `super.img`。需要按当前手机读取 `super` 大小、OEM/VGC 身份或 `devcfg` 类型时，显式加 `--probe-device`：

```bash
./ota2fastboot.py /path/to/<full-ota> --probe-device
```

探测只接受 ADB 连接（已开启 USB 调试）。ADB 普通权限读不到 `super` 精确大小时，会自动重启到 bootloader 用 `fastboot getvar` 读完，再重启回 Android。整个过程不写入、不刷机、不解锁。多设备时用 `--serial` 指定。发布包建议固定 `--device-size`，不要依赖探测结果。

先看计划、不写镜像：

```bash
./ota2fastboot.py /path/to/<full-ota> --dry-run
```

制作完成后，按包的目标平台刷机。

Linux / macOS 包（默认跟随制作系统）：

```bash
cd build/out/fastboot/<OTA 名称>-fastboot
chmod +x ./*.sh

./verify.sh       # 校验 manifest.sha256
./flash.sh        # 默认：只刷 Android 分区，保留 bootloader 与 fastboot 退路
./flash-full.sh   # 完整线刷，包含 bootloader 与 UFS 固件
```

Windows 包（`--target-platform windows`）：

```powershell
cd build\<OTA 名称>-fastboot

.\verify.cmd      # 校验 manifest.sha256
.\flash.cmd       # 默认：只刷 Android 分区
.\flash-full.cmd  # 完整线刷，包含 bootloader 与 UFS 固件
```

`.cmd` 启动器会以 `-ExecutionPolicy Bypass` 调用同名 `.ps1`，无需修改系统执行策略。

全部分区写完、自动重启之前，脚本会询问是否清空数据（默认保留）。确认后只清理 `userdata`、`metadata`、`cache`、`frp`，已写入的系统分区不受影响。

## 输出结构

Linux / macOS 包：

```text
build/out/fastboot/<OTA 名称>-fastboot/
├── README.md                 # 包内使用说明（中文）
├── package.env               # 包标题、机型匹配、默认 OEM 身份
├── flash.sh                  # 默认安全线刷：不写 bootloader / storage / modem
├── flash-full.sh             # 完整线刷
├── flash-safe.sh             # flash.sh 的兼容别名
├── fix-oem.sh                # OEM 身份修复
├── verify.sh                 # 按 manifest.sha256 校验包
├── resign.sh                 # 修改镜像后重算并重签 AVB
├── common.sh                 # 上面脚本共用的函数
├── manifest.sha256           # 包完整性清单
├── manifest.json
├── meta/
│   ├── BUILD.md              # 构建报告：分区表、变体、校验结果
│   ├── build.json            # 机器可读的构建参数与结果（含设备探测）
│   └── build.log             # 完整日志；主机路径与序列号默认脱敏
└── firmware-update/
    ├── boot.img vendor_boot.img dtbo.img recovery.img vm-bootsys.img
    ├── vbmeta.img vbmeta_system.img vbmeta_vgc.img
    ├── super.img             # lpmake 生成的稀疏镜像
    ├── NON-HLOS.bin dspso.bin BTFM.bin abl.elf tz.mbn xbl_s.melf ...
    └── oem/
        ├── OEM_<选中制式>.img
        └── vbmeta_oem_<选中制式>.img
```

Windows 包：

```text
build/out/fastboot/<OTA 名称>-fastboot/
├── README.md
├── package.env
├── flash.ps1 / flash.cmd                  # 默认安全线刷
├── flash-full.ps1 / flash-full.cmd        # 完整线刷
├── flash-safe.ps1 / flash-safe.cmd        # flash 的兼容别名
├── fix-oem.ps1 / fix-oem.cmd              # OEM 身份修复
├── verify.ps1 / verify.cmd                # 按 manifest.sha256 校验包
├── resign.ps1 / resign.cmd                # 修改镜像后重算并重签 AVB
├── common.ps1                             # 上面脚本共用的函数
├── manifest.sha256
├── manifest.json
├── meta/
│   ├── BUILD.md
│   ├── build.json
│   └── build.log
├── platform-tools/           # 可选：指定 --platform-tools-dir 时附带
└── firmware-update/
    ├── ... 与 Linux 包相同 ...
    └── oem/
        ├── OEM_<选中制式>.img
        └── vbmeta_oem_<选中制式>.img
```

`manifest.sha256` 覆盖除 `meta/build.log` 和清单文件自身以外的全部文件。`device-info.txt` 在刷机时写入包目录，记录刷机前的机型、OEM、Android 版本和包版本。

## 刷机与校验脚本

| 功能 | Linux / macOS | Windows |
| --- | --- | --- |
| 默认安全线刷 | `flash.sh` | `flash.ps1` 或 `flash.cmd` |
| 完整线刷 | `flash-full.sh` | `flash-full.ps1` 或 `flash-full.cmd` |
| OEM 修复 | `fix-oem.sh` | `fix-oem.ps1` 或 `fix-oem.cmd` |
| 校验包 | `verify.sh` | `verify.ps1` 或 `verify.cmd` |
| 修改后重签 AVB | `resign.sh` | `resign.ps1` 或 `resign.cmd` |
| 旧名称别名 | `flash-safe.sh` | `flash-safe.ps1` / `flash-safe.cmd` |

修改过镜像（例如用 Magisk / KernelSU 修补 `boot.img`）后，先用重签脚本重算 AVB footer，再刷入：

```bash
./resign.sh boot
./resign.sh --all
```

```powershell
.\resign.cmd boot
.\resign.cmd --all
```

脚本从现有 footer 读取分区名、大小、salt、哈希算法和签名算法，重算 hash / dm-verity hashtree，再用你的私钥签名。私钥不在包内：用 `--key` 指定，或设置 `AVB_KEY`，或把 `avb.pem` 放在脚本旁。`boot`、`dtbo`、`vendor_boot` 是 hash footer；`vbmeta*` 原地重签；从 `super` 拆出的逻辑分区会重算 hashtree，之后需用 `ota2fastboot` 重建 `vbmeta_system`。顶层 `vbmeta` 的 chain 只存公钥，不存镜像摘要，同一把 key 重签无需重建。

安全线刷会写入 `boot`、`dtbo`、`vendor_boot`、`recovery`、`vm-bootsys`、`vbmeta*`、`super`，并在包内 `super` 包含 `oem` 分区时修复 OEM 身份（不含时自动跳过），风险低：失败后仍可进入 Fastboot。完整线刷额外写入 `xbl`、`abl`、`tz`、`hyp`、`storage` 等，风险高：bootloader 写入中断可能无法用 EDL 之外的方式恢复。

`flash-safe.sh` / `flash-safe.cmd` 为旧名称，保留为 `flash` 的兼容别名。

默认不写 modem 组。需要时：

```bash
FLASH_SAFE_WITH_MODEM=1 ./flash.sh
```

```powershell
$env:FLASH_SAFE_WITH_MODEM = "1"
.\flash.cmd
```

OEM 修复：

```bash
./fix-oem.sh --list
./fix-oem.sh --name PD2171_CN-ZH_FULL_SC_NULL
./fix-oem.sh --name BMW --yes
./fix-oem.sh --filter CT-BMW
```

```powershell
.\fix-oem.cmd --list
.\fix-oem.cmd --name PD2171_CN-ZH_FULL_SC_NULL
.\fix-oem.cmd --name BMW --yes
.\fix-oem.cmd --filter CT-BMW
```

默认只打包 `super` 使用的 OEM 变体。需要包内保留全部制式时，构建时加 `--all-oem`。

## 常用选项

| 选项 | 说明 |
| --- | --- |
| `--output DIR` | 指定输出目录 |
| `--oem NAME\|auto\|none` | 放进 `super` 的 OEM 制式。默认 `auto`：使用 `--probe-device` 报告的 OEM 身份，否则匹配 OTA 机型的 `FULL_SC` 变体 |
| `--vgc NAME\|auto\|none` | 放进 `super` 的 VGC 变体。默认 `auto`：使用 `--probe-device` 报告的 VGC 身份，否则优先 `V000` |
| `--device-size SIZE` | 设备 `super` 分区大小。默认 `15032385536`（14 GiB，iQOO 9 / 9 Pro）；`--probe-device` 时改用手机报告值 |
| `--gsi PATH` | 用 GSI 替换 `system`：`PATH` 可以是 `system.img`，也可以是包含 `system.img` 的目录。自动展开 sparse、按需放大 `system` 逻辑分区、重算 hashtree 并重签 AVB；需要 `--avb-key`，不能与 `--keep-avb` 同用 |
| `--keep-skipped-partitions` | 配合 `--gsi`：保留 `skip_mount.cfg` 声明不挂载的 OTA 逻辑分区（含 `oem`），不删除 |
| `--keep-stock-files` | 配合 `--gsi`：关闭仍挂载原厂分区的自动清理（ART 预编译产物、原厂 overlay、不可用或仅辅助服务的原厂 APK 等）；默认启用 |
| `--recovery IMG` | 用 `IMG` 整体替换物理 `recovery` 分区：`IMG` 可以是 recovery 镜像，也可以是包含 `recovery.img` 的目录。自动展开 sparse、按 OTA recovery 分区大小校验、重算 hash footer 并重签 AVB；需要 `--avb-key`，不能与 `--keep-avb` 同用 |
| `--boot IMG` | 用 `IMG` 整体替换物理 `boot` 分区：`IMG` 可以是 boot 镜像，也可以是包含 `boot.img` 的目录。按 OTA boot 分区大小校验，重算 hash footer 并重签 AVB；需要 `--avb-key`，不能与 `--keep-avb` 同用 |
| `--overrides DIR` | 构建期文件覆盖目录：`DIR` 下按 `system/`、`system_ext/`、`product/`、`vendor/`、`vendor_dlkm/`、`odm/` 组织文件；支持 `.replace` / `.remove` 标记和 `remove.txt` / `replace.txt` 清单。修改后的分区会重算 hashtree 并重签 AVB；需要 `--avb-key`，不能与 `--keep-avb`、`--no-super` 同用 |
| `--no-grow-overrides` | 配合 `--overrides`：不要为容纳覆盖内容而扩大逻辑分区；空间不足时直接报错 |
| `--devcfg-type auto\|0\|1` | 选择 `devcfg` 镜像：`0` 用 `devcfg.mbn`，`1` 用 `devcfg_overlay1.mbn`；`auto` 在探测时读取 `ro.vivo.boot.devcfg_type`，否则按 `0` |
| `--serial SERIAL` | 配合 `--probe-device` 指定 ADB 设备；默认使用第一个 ADB 设备 |
| `--keep-serial` | 在报告与日志中保留完整设备序列号；默认只保留后四位 |
| `--all-oem` | 打包 OTA 内全部 OEM 修复变体；默认只保留写入 `super` 的变体 |
| `--target-platform PLATFORM` | 包目标平台：`linux`、`windows`、`macos`；默认跟随制作系统。`linux` / `macos` 生成 bash 脚本，`windows` 生成 PowerShell + `.cmd` |
| `--platform-tools-dir DIR` | 仅 Windows 目标：把该目录的 `adb.exe` / `fastboot.exe` 复制到包内 `platform-tools/`；省略则跳过 |
| `--probe-device` | 读取已连接手机（ADB，必要时进 bootloader），使用其 `super` 大小、OEM/VGC 身份、`devcfg` 类型与机型；默认关闭 |
| `--require-device` | 等同于 `--probe-device`，且没有兼容设备时直接失败 |
| `--no-device` | 旧参数，保留兼容；现在默认就不探测 |
| `--skip-device-check` | 配合 `--probe-device`，设备与 OTA 机型不匹配时仍使用设备数据 |
| `--scripts-dir DIR` | 脚本模板根目录，需包含 `bash/` 与 `windows/`，默认仓库内 `scripts/` |
| `--dry-run` | 只解析、校验并打印计划 |
| `--resume` | 保留已有输出目录继续执行 |
| `--reuse-raw` | 配合 `--resume`：分区镜像尺寸匹配时跳过解包 |
| `--reuse-super` | 配合 `--resume`：`super.img` 匹配时跳过 `lpmake` |
| `--keep-raw` | 保留 `build/out/fastboot/<名>/.raw/` 下的中间镜像 |
| `--avb-key FILE` | PEM 私钥，用于重签 AVB 链并重算修改分区的 hashtree；未加 `--keep-avb` 时必填 |
| `--keep-avb` | 保留 OTA 原始的 AVB / dm-verity / 强制加密设置 |
| `--skip-fsck` / `--skip-avb` | 跳过对应校验，不建议 |
| `--no-super` / `--no-scripts` | 只生成部分内容，调试用 |
| `--force` | 删除非空输出目录后重建 |

示例：

```bash
# 默认：自签 AVB 链并取消强制加密，需要提供 PEM 私钥
./ota2fastboot.py /path/to/<full-ota> --avb-key ~/avb/testkey.pem

# 指定 OEM 制式
./ota2fastboot.py /path/to/<full-ota> --avb-key ~/avb/testkey.pem \
    --oem PD2172C_CN-ZH_FULL_SC_CT-BMW

# 保留原厂 AVB 与强制加密（不需要私钥）
./ota2fastboot.py /path/to/<full-ota> --keep-avb

# 中断后继续
./ota2fastboot.py /path/to/<full-ota> --avb-key ~/avb/testkey.pem \
    --resume --reuse-raw --reuse-super

# 其他机型，指定 super 大小（字节或 14GiB 这类写法）
./ota2fastboot.py /path/to/<full-ota> --avb-key ~/avb/testkey.pem \
    --device-size 8GiB

# 只探测指定 ADB 设备，并要求它必须存在且与 OTA 匹配
./ota2fastboot.py /path/to/<full-ota> --avb-key ~/avb/testkey.pem \
    --probe-device --serial <serial> --require-device

# Windows 目标，并附带 platform-tools
./ota2fastboot.py /path/to/<full-ota> \
    --target-platform windows \
    --platform-tools-dir /path/to/platform-tools

# 用 GSI 替换 system（目录或 system.img 均可）
./ota2fastboot.py /path/to/<full-ota> \
    --gsi /path/to/aosp_arm64-exp-...-59a822d9 \
    --avb-key ~/.config/iqoo-vivo-fastboot/avb.pem

# 构建期覆盖文件，再重签 AVB 和重建 super
./ota2fastboot.py /path/to/<full-ota> \
    --overrides ./overrides \
    --avb-key ~/.config/iqoo-vivo-fastboot/avb.pem

# 用第三方 recovery（例如 tools/recovery-patch 的产物）替换原厂 recovery
./ota2fastboot.py /path/to/<full-ota> \
    --recovery /path/to/recovery-patched.img \
    --avb-key ~/.config/iqoo-vivo-fastboot/avb.pem

# 替换 boot（例如 tools/boot-patch 注入 KernelSU 的产物）
./ota2fastboot.py /path/to/<full-ota> \
    --boot /path/to/boot-patched.img \
    --avb-key ~/.config/iqoo-vivo-fastboot/avb.pem

# 包内保留全部 OEM 修复变体
./ota2fastboot.py /path/to/<full-ota> --all-oem
```

## 机型检查

转换器从 OTA 元数据的 `pre-device` 与 `hardware-device` 推导机型列表，写入 `package.env` 的 `MODEL_REGEX`。若构建时探测到兼容设备，还会把设备报告的 model / product 追加进去。刷机脚本读取手机 `fastboot oem product-model` 并比对。

确需跳过：

```bash
SKIP_MODEL_CHECK=1 ./flash.sh
```

```powershell
$env:SKIP_MODEL_CHECK = "1"
.\flash.cmd
```
