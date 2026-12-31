# 构建目录、开发脚本与仓库结构

## 目录说明

| 路径 | 说明 |
| --- | --- |
| `ota2fastboot.py` | 可执行入口，保留 `./ota2fastboot.py` 用法 |
| `ota2fastboot/` | 转换器源码包 |
| `common/` | 转换器与 tools 共享的纯函数（尺寸、哈希、命令检测、序列号脱敏） |
| `ota2fastboot/cli.py` | 命令行参数 |
| `ota2fastboot/builder.py` | 构建流程 |
| `ota2fastboot/avb.py` | 修改 fstab 强制加密标记、重签 AVB 链、重算 hashtree |
| `ota2fastboot/boot.py` | 替换 `boot` 分区、校验镜像与分区大小 |
| `ota2fastboot/device.py` | ADB 探测、必要时进 bootloader 补读、机型匹配 |
| `ota2fastboot/ota.py` | OTA 元数据、transfer list、op list |
| `ota2fastboot/stream.py` | `.new.dat` 解包 |
| `ota2fastboot/sparse.py` | 稀疏镜像读写 |
| `ota2fastboot/super_image.py` | `super.img` 生成与校验 |
| `ota2fastboot/verify.py` | ext4 / AVB 校验 |
| `ota2fastboot/variants.py` | OEM / VGC 变体选择 |
| `ota2fastboot/firmware.py` | 物理镜像映射 |
| `ota2fastboot/package.py` | 刷机脚本与 `package.env` |
| `ota2fastboot/report.py` | 清单与构建报告 |
| `scripts/bash/common.sh` | Linux / macOS 刷机脚本共用函数 |
| `scripts/bash/flash.sh` | 默认安全线刷模板 |
| `scripts/bash/flash-full.sh` | 完整线刷模板 |
| `scripts/bash/flash-safe.sh` | 旧名称兼容别名 |
| `scripts/bash/fix-oem.sh` | OEM 修复模板 |
| `scripts/bash/verify.sh` | 包完整性校验模板 |
| `scripts/bash/resign.sh` | 修改镜像后的 AVB 重签模板 |
| `scripts/windows/common.ps1` | Windows 刷机脚本共用函数 |
| `scripts/windows/flash.ps1` | 默认安全线刷模板 |
| `scripts/windows/flash-full.ps1` | 完整线刷模板 |
| `scripts/windows/flash-safe.ps1` | 旧名称兼容别名 |
| `scripts/windows/fix-oem.ps1` | OEM 修复模板 |
| `scripts/windows/verify.ps1` | 包完整性校验模板 |
| `scripts/windows/resign.ps1` | 修改镜像后的 AVB 重签模板 |
| `scripts/windows/*.cmd` | 绕过执行策略的启动器 |
| `dev/build-gsi.sh` | 通用构建封装：转发 `ota2fastboot` 参数，构建前可运行 tools 步骤；不带机型默认值 |
| `dev/build-device.sh` | 本机示例封装：备齐输入后串起 gsi-adapt → recovery-patch → boot-patch → `ota2fastboot` |
| `dev/build-modules.sh` | 模块构建封装：自动扫描 `modules/` 下的 KernelSU / Xposed 模块并逐个构建 |
| `dev/prepare-inputs.sh` | 备齐 `tools/` 各工具的构建输入：从 OTA/GSI 提取、下载 release 资源、脱敏设备快照 |
| `dev/generate-keys.sh` | 生成本地 AVB 密钥与 APK 签名 keystore（从 git 推导规范信息，旧密钥先备份） |
| `dev/clean.sh` | 清理可再生成的构建产物与缓存；`--resources` 额外清理 `build/input` 可再生输入（保留设备备份） |
| `tools/` | 独立辅助工具，清单与用法见 [`tools/README.md`](../../../tools/README.md) |
| `docs/records/` | 已归档的任务记录：目标、过程、结论与验证，索引见 [`docs/records/README.md`](../../records/README.md) |
| `build/` | 生成的输入、临时与输出文件（git 忽略） |

各脚本的选项、依赖与示例见 [`dev/README.md`](../../../dev/README.md)。

### `build/` 目录约定

| 目录 | 用途 |
| --- | --- |
| `build/input/<分类>/` | 构建输入：OTA/GSI（`android/`）、字体、属性快照、release 下载的资源。由 `dev/prepare-inputs.sh` 准备，git 忽略 |
| `build/tmp/<分类>/` | 构建临时目录：各工具解包/打包中间产物（`font-patch`、`recovery-patch`、`boot-patch`、`gsi-adapt`、`modules`、`ota2fastboot`），结束即清理 |
| `build/out/fastboot/` | `ota2fastboot` 默认生成的线刷包 |
| `build/out/patches/` | recovery-patch / boot-patch 生成的镜像；font-patch / gsi-adapt 的 overrides 写入 `build/input/overrides/` 作为打包输入 |
| `build/out/modules/` | 供用户手动安装的 KernelSU 模块 zip 与 Xposed APK |

`build-inputs` release 只提供一个 `build-inputs.tar.gz`：包内路径以项目根为基准，下载后在仓库根目录解压即落入 `build/input/...`。`dev/prepare-inputs.sh` 会按固定 sha256 校验包及成员摘要并按需放入输入目录。无法从基线推导的输入中，KernelSU、donor TWRP 与默认字体优先从各自固定上游 release 获取（字体取 `ayss2188/porsche-font` 的 `porsche-font-718-v4.6.0.1.zip` 内 `builtin/none.ttf`），任一上游源失败时打印警告并依次回退本机可能存在的 `releases/build-inputs/assets` 镜像（git 忽略，新克隆没有）与 `build-inputs.tar.gz`；IMS APK 与 FingerprintUI dex 仅从存档获取。原厂完整固件放在独立 release `firmware-pd2172f-a15`，按 1024 MiB 分包上传，摘要与合并方式见 `releases/firmware-pd2172f-a15/notes.md`；GSI 来源为 `Doze-off/crdroid_gsi_treble` release `2026-12-02`。旧的 `resources/`、`.android/` 与 `build/<包名>/` 路径仍作兼容回退，但新流程不再写入它们。

`tools/` 下的工具不属于转换流程，清单与用途见 [`tools/README.md`](../../../tools/README.md)。

`dev/build-gsi.sh` 是一个不带机型默认值的通用封装：参数原样转给 `ota2fastboot`；`--tool '工具名 参数…'` 在构建前按命令行顺序运行 `tools/<工具名>/<工具名>`，参数串里的 `{package}`、`{gsi}`、`{overrides}`、`{output}` 替换成本次构建的值。完整示例见脚本头部注释。

`dev/build-device.sh` 是针对本机机型的示例封装：先调 `dev/prepare-inputs.sh` 备齐输入，再按 gsi-adapt → recovery-patch → boot-patch 的顺序运行工具，最后交给 `ota2fastboot` 打包。`font-patch` 不在此流程中，需要时单独运行 `tools/font-patch/font-patch`；KernelSU / Xposed 模块由 `dev/build-modules.sh` 单独构建（刷机后手工安装，不进 OTA）。`--gsi-variant GAPPS|VANILLA`（默认 `GAPPS`，也可用 `GSI_VARIANT`）选择默认 GSI 文件名并传给 `prepare-inputs.sh`；`GSI_IMAGE` 显式覆盖仍优先。换成自己的机型、OTA、GSI 或字体时复制它改默认值即可，所有值都能用环境变量覆盖。

本次只想跑部分步骤时用 `--skip`（可重复或逗号分隔，也可用环境变量 `SKIP_STEPS`）。可跳过的名字：`prepare-inputs`、`gsi-adapt`、`recovery-patch`、`boot-patch`。跳过某工具时它本应产出的镜像也不会传给 `ota2fastboot`（例如跳过 `recovery-patch` 就不加 `--recovery`）：

```bash
./dev/build-device.sh --skip gsi-adapt,recovery-patch
./dev/build-device.sh --skip prepare-inputs --skip recovery-patch
```

`dev/build-modules.sh` 自动扫描 `modules/kernelsu/` 与 `modules/xposed/` 下任意层级的 `build.sh`，新增或移动模块无需修改脚本；`--skip` 支持模块目录名或相对路径，也可用 `SKIP_MODULES`。产物写入 `build/out/modules/`，缺少 `javac` / `d8` / `aapt2` / `apksigner` 时警告并跳过对应模块：

```bash
./dev/build-modules.sh --dry-run
./dev/build-modules.sh --skip brightness --skip udfps
```

`dev/prepare-inputs.sh` 备齐 `tools/` 各工具的输入：能从 OTA/GSI 提取或合成的现场生成，无法提取的按固定上游源优先获取，结果落到 git 忽略的 `build/input/`。已有文件且摘要匹配时直接复用、不联网；`--check` 只校验本地；`--force` 才强制刷新。KernelSU、donor TWRP 与默认字体优先从各自固定上游 release 下载，任一上游源失效（网络、404、超时、摘要不符、解包失败）时打印警告并依次回退本机可能存在的 `releases/build-inputs/assets` 镜像（git 忽略，新克隆没有）与 release `build-inputs` 存档；IMS APK 与 FingerprintUI dex 仅从存档获取。release 资产优先用 `gh` 下载（默认 `DOWNLOAD_TIMEOUT=300` 秒），未安装 `gh` 时自动改用 Python 直连 HTTPS（仓库默认从 `origin` 推导，可用 `RELEASE_REPO` 覆盖）。属性快照默认由 OTA `vendor` 与 GSI 合成，无需连接手机；`--from-device` 改为抓取真机。固件与 GSI 拉取是可选步骤：`--fetch-firmware` 在 OTA 缺失时从 `firmware-pd2172f-a15` 下载分包、合并校验并解压；`--fetch-gsi GAPPS|VANILLA` 从上游 release `2026-12-02` 拉取指定变体（必须显式指定）；`--gsi-variant GAPPS|VANILLA` 选择默认 GSI 文件名，默认 `GAPPS`。

`dev/clean.sh` 清理可再生成的东西：默认删除 `build/out`、`build/tmp`、旧布局产物与 Python 缓存；`--resources` 额外清理 `build/input` 下由 `prepare-inputs.sh` 生成或下载的输入，保留 `build/input/android` 以及 `.nobackup` 与 `boot-device-backup*`。必须先 `--dry-run` 看清单再执行，清除的输入用 `./dev/prepare-inputs.sh` 重新下载。

也可用模块方式运行：

```bash
python3 -m ota2fastboot /path/to/<full-ota>
```

`pyproject.toml` 提供可选的 `pip install .` 安装方式。生成包中的 `package.env` 由转换器写入，刷机脚本启动时自动加载。
