# dev — 构建与维护脚本

本目录放构建、输入准备、密钥、清理与 release 同步脚本。详细构建流程与
`build/` 目录约定见 [构建目录与开发脚本](../docs/guide/zh/build.md)，
release 镜像布局见 [releases/README.md](../releases/README.md)。

| 脚本 | 用途 |
| --- | --- |
| [build-device.sh](#devbuild-devicesh) | 本机 PD2172F 示例封装：备齐输入，串起工具链与 `ota2fastboot` |
| [build-modules.sh](#devbuild-modulessh) | 自动扫描并构建 `modules/` 下的 KernelSU / Xposed 模块 |
| [build-gsi.sh](#devbuild-gsish) | 通用构建封装：转发 `ota2fastboot` 参数，构建前可运行 `tools/` 步骤 |
| [prepare-inputs.sh](#devprepare-inputssh) | 备齐 `build/input/` 输入：从 OTA/GSI 提取或合成，优先获取固定上游资源并在失败时回退本地镜像与 `build-inputs` release；可选拉取固件与 GSI |
| [generate-keys.sh](#devgenerate-keyssh) | 生成本地 AVB 密钥、APK 签名 keystore 与 `identity.txt` |
| [clean.sh](#devcleansh) | 清理可再生成的构建产物、临时目录与缓存 |
| [release-sync.sh](#devrelease-syncsh) | 将 `releases/<tag>/` 镜像同步到 GitHub release，并签名移动 tag |
| [helper/common/release-archive.py](#devhelpercommonrelease-archivepy) | 创建、校验确定性 release 归档 |

## 通用约定

- 脚本从任意目录调用都会切到仓库根目录，也可在仓库根目录直接 `./dev/<脚本>` 运行。
- 构建输入写入 `build/input/`，临时文件写入 `build/tmp/`，产物写入
  `build/out/`；前两者 git 忽略，临时目录退出时清理。
- 旧的 `.android/`、`resources/` 与 `build/<包名>/` 路径在输入目录不存在时
  仍作兼容回退，新流程只写新布局。
- 所有路径、机型和参数都可用环境变量覆盖；脚本不写死序列号或本机路径。
- 密钥放在 `$XDG_CONFIG_HOME/iqoo-vivo-fastboot/`（默认
  `~/.config/iqoo-vivo-fastboot/`），不进仓库。
- 涉及写入或删除的脚本默认只预览或要求显式参数：`build-device.sh --dry-run`、
  `clean.sh --dry-run`、`release-sync.sh` 默认 dry-run。设备侧操作只有
  `prepare-inputs.sh --from-device` 的只读 `adb shell getprop`；脚本本身不刷机。
- Python 辅助脚本统一放在 `dev/helper/`：`dev/helper/<所属脚本>/` 放该 shell 脚本
  专用的拆分脚本，`dev/helper/common/` 放跨脚本共用工具（`shell_join.py`、
  `ota2fastboot_cli.py`、`release-archive.py`）。

## dev/build-device.sh

针对 PD2172F 的示例封装，默认值可直接改或复制成自己的封装。流程：

1. `dev/prepare-inputs.sh` 备齐输入（`--dry-run` 时改为 `--check`）
2. 依次运行 `gsi-adapt` → `recovery-patch` → `boot-patch`
3. 交给 `dev/build-gsi.sh` 调用 `ota2fastboot`

`font-patch` 不再由本脚本自动执行；需要字体修补时单独运行
`tools/font-patch/font-patch` 并写入 `build/input/overrides/`。模块由
`dev/build-modules.sh` 单独构建，不进入本脚本或 OTA。

```sh
./dev/build-device.sh
./dev/build-device.sh --dry-run
./dev/build-device.sh --skip gsi-adapt,recovery-patch
./dev/build-device.sh --skip prepare-inputs --skip recovery-patch
./dev/build-device.sh --gsi-variant VANILLA
```

`--skip` 可重复或逗号分隔，也可用环境变量 `SKIP_STEPS`。可跳过的步骤：
`prepare-inputs`、`gsi-adapt`、`recovery-patch`、`boot-patch`。
跳过某工具时，它本应产出的镜像也不会传给 `ota2fastboot`。

`--gsi-variant GAPPS|VANILLA`（默认 `GAPPS`，也可用环境变量 `GSI_VARIANT`）
选择默认 GSI 文件名；它同时传给 `dev/prepare-inputs.sh`，并从转发给
`ota2fastboot` 的参数中剔除。显式设置 `GSI_IMAGE` 时以 `GSI_IMAGE` 为准。
未设置 `OUTPUT_DIR` 时，默认输出目录按 GSI 变体使用 `gapps` 或 `vanilla`。

主要环境变量：`PACKAGE_NAME`、`OTA_PACKAGE`、`GSI_IMAGE`、`GSI_VARIANT`、`AVB_KEY`、
`OUTPUT_DIR`、`RECOVERY_*`、`BOOT_IMAGE`、`GSI_ADAPT_*`、
`INPUT_DIR`、`OVERRIDES_DIR`。命令行参数原样转发给 `ota2fastboot`，
同名选项以命令行为准；`--help` 转发其帮助。完整默认值与说明见脚本头部注释。

## dev/build-modules.sh

自动扫描 `modules/kernelsu/` 与 `modules/xposed/` 下任意层级的 `build.sh`，
逐个执行；新增或移动模块无需修改脚本。产物在 `build/out/modules/`，需刷机后
手动安装，不进 OTA。缺少 `javac` / `d8` / `aapt2` / `apksigner` 时警告并跳过
对应模块，不阻断其它模块。

```sh
./dev/build-modules.sh
./dev/build-modules.sh --dry-run
./dev/build-modules.sh --skip brightness --skip udfps
./dev/build-modules.sh --skip xposed/pd2172f/brightness
```

`--skip` 可重复或逗号分隔，支持模块目录名、相对类别目录的路径或相对
`modules/` 的路径；也可用环境变量 `SKIP_MODULES`。工具路径可用 `JAVAC` /
`D8` / `AAPT2` / `APKSIGNER` 覆盖。

## dev/build-gsi.sh

不带机型默认值的通用封装。参数原样传给 `python3 -m ota2fastboot`，并可用
`--tool '工具名 参数…'` 在构建前按命令行顺序运行 `tools/<工具名>/<工具名>`。

参数串按 shell 规则分词，支持引号与 `~` 展开，不做 glob 或 `$VAR` 展开。
占位符 `{package}`、`{gsi}`、`{overrides}`、`{output}` 替换为本次构建的值，
缺失时直接报错。工具失败则停止构建。

```sh
./dev/build-gsi.sh /path/to/ota \
  --gsi /path/to/system.img \
  --avb-key ~/.config/iqoo-vivo-fastboot/avb.pem \
  --tool 'font-patch --font ~/fonts/my-font.ttf --ota {package} --gsi {gsi} --output {overrides}' \
  --output ./build/out/fastboot/my-build
```

## dev/prepare-inputs.sh

把 `tools/` 和模块需要的输入准备到 `build/input/`：

- 从 GSI 提取 `gsi-adapt/framework-res.apk`
- 将 OTA 的 `recovery.img` 软链为 `recovery-patch/recovery-stock.img`
- 从 OTA `vendor` 分区提取 `recovery-patch/aw8697_haptic.bin`
- 准备无法从基线推导的输入，并按需放入 `gsi-adapt/`、`recovery-patch/`、
  `font-patch/`、`udfps-fix/`、`boot-patch/`：
  - KernelSU（`ksuinit`、LKM）与 donor TWRP 优先从各自固定的上游 GitHub
    release 下载并校验 sha256；
  - 默认字体从 `ayss2188/porsche-font` 固定 release `v4.6.0.1` 的
    `porsche-font-718-v4.6.0.1.zip` 解出 `builtin/none.ttf`，同时校验 zip 与
    字体 sha256（不会下载 multi/911/gt3 包）；
  - IMS APK 与 FingerprintUI dex 只从 `build-inputs` 存档获取（前者位于滚动
    上游目录，后者从固件提取）；
  - 任一上游源失效（网络、404、超时、摘要不符、解包失败）时打印警告，依次
    回退本地 `releases/build-inputs/assets` 镜像（若存在；该目录被 git 忽略，
    新克隆通常没有）与 GitHub `build-inputs` release 的
    `build-inputs.tar.gz`；后两者均按固定 sha256 校验
- 生成设备属性快照：默认由 OTA `vendor` 与 GSI 合成，无需连接手机；
  `--from-device` 改为读取 `adb shell getprop` 并清除序列号与 SIM 标识

基线 OTA 与 GSI 的拉取是可选步骤，不指定时仍要求本地已有：

- `--fetch-firmware`：OTA 解包目录缺失时，优先用同目录原始 zip（校验整包
  sha256），否则从 `firmware-pd2172f-a15` release 下载全部分包、合并校验后
  解压到标准 OTA 目录；已有完整 OTA 目录时跳过，残缺目录直接报错。
- `--fetch-gsi GAPPS|VANILLA`：从 `Doze-off/crdroid_gsi_treble` release
  `2026-12-02` 下载指定变体的 `.img.xz`，校验压缩包与解压镜像 sha256 后落到
  默认 GSI 路径；必须显式给 `GAPPS` 或 `VANILLA`。
- `--gsi-variant GAPPS|VANILLA`（或环境变量 `GSI_VARIANT`，默认 `GAPPS`）
  选择基线 GSI 文件名；`--fetch-gsi` 会同时选中对应变体，两者冲突时报错，
  显式设置 `GSI_IMAGE` 仍以 `GSI_IMAGE` 为准。

```sh
./dev/prepare-inputs.sh                # 只补齐缺失输入；已有且摘要匹配时不联网
./dev/prepare-inputs.sh --check        # 只校验本地，不联网、不写入
./dev/prepare-inputs.sh --force        # 忽略已有文件，重新生成/获取全部输入
./dev/prepare-inputs.sh --from-device  # 用已连接手机的 getprop
./dev/prepare-inputs.sh --fetch-firmware --fetch-gsi GAPPS
./dev/prepare-inputs.sh --gsi-variant VANILLA
```

依赖 `python3`、`debugfs` / `dump.erofs`、`tar`，可选拉取还会用到
`xz`；需要合成 vendor 时还会用到转换器的解包代码。release 资产优先用
`gh` 下载，未安装 `gh` 时自动改用 Python 3 直连 GitHub HTTPS 下载：仓库默认
从 `origin` 推导，可用 `RELEASE_REPO=owner/repo`（或 `GITHUB_REPOSITORY`）
覆盖；需要认证时读取 `GH_TOKEN` 或 `GITHUB_TOKEN`，`GITHUB_SERVER_URL` /
`GITHUB_API_URL` 可指向 GitHub Enterprise 或镜像。`gh` 下载默认限制
`DOWNLOAD_TIMEOUT=300` 秒，超时按上游失败处理并触发回退。上游固定 tag、资产名、
zip 成员与摘要均可用同名环境变量覆盖。临时文件在
`build/tmp/prepare-inputs/`，退出即删。资产摘要与来源见
`releases/build-inputs/notes.md` 与 `releases/firmware-pd2172f-a15/notes.md`。
内嵌的 Python 步骤拆为 `dev/helper/prepare-inputs/` 下的独立脚本（镜像文件系统探测、
vendor 组装、属性合成与脱敏、release 下载、OTA zip 解压、字体 zip 单成员解包），由
`prepare-inputs.sh` 通过 `python3` 调用。

## dev/generate-keys.sh

在 `$XDG_CONFIG_HOME/iqoo-vivo-fastboot/` 生成：

- `avb.pem` / `avb.avbpubkey`：AVB 签名密钥（默认 RSA 2048，匹配
  `SHA256_RSA2048`）
- `gsi-adapt.p12` / `gsi-adapt.p12.pass`：APK 签名 keystore
- `identity.txt`：从 git remote 推导的 owner / project / model 与公钥摘要

已有密钥默认保留；`--force` 重新生成前先备份为 `*.bak.<时间戳>`。

```sh
./dev/generate-keys.sh                # 只生成尚不存在的密钥
./dev/generate-keys.sh --dry-run
./dev/generate-keys.sh --force
./dev/generate-keys.sh --only avb     # 只生成 AVB 密钥（avb/keystore/all）
./dev/generate-keys.sh --owner NAME --project NAME --model NAME
```

`--avb-bits` 仅在所有签名方都改为匹配算法时使用。更换 AVB 密钥后所有已签
分区必须一起重打包并刷入，旧加密 userdata 需按 [AVB 文档](../docs/guide/zh/avb.md)
处理。

## dev/clean.sh

默认清理 `build/out/`、`build/tmp/`、旧布局产物与 Python 缓存；`--resources`
额外清理 `build/input/` 下由 `prepare-inputs.sh` 生成或下载的输入。

```sh
./dev/clean.sh --dry-run
./dev/clean.sh
./dev/clean.sh --resources --dry-run
```

始终保留：`build/input/android/`、`.android/`、`.firmwares/`、`releases/`、
`.agents/` 的计划与记录、`boot-device-backup*` 与 `.nobackup` 文件。删除前先
`--dry-run` 查看清单；被清掉的输入可用 `./dev/prepare-inputs.sh` 重建。

## dev/release-sync.sh

同步 `releases/<tag>/` 到 GitHub release，默认只做 dry-run：

```sh
./dev/release-sync.sh build-inputs           # 预览
./dev/release-sync.sh build-inputs --apply   # 写入 GitHub
```

`--apply` 会：用 `release-archive.py` 打包确定性 `<tag>.tar.gz`，校正
`notes.md` 中的包摘要，上传归档并删除其余分散资产，更新 release notes，
把签名 tag 强制移到当前 `HEAD` 并推送，最后更新 release target commitish。
需要 `gh`、`git`、`sha256sum`、`python3`，以及已配置的签名 key。

## dev/helper/common/release-archive.py

`release-sync.sh` 与 `prepare-inputs.sh` 共用的归档工具，也可单独校验：

```sh
python3 dev/helper/common/release-archive.py create releases/build-inputs/assets build/tmp/release-sync/build-inputs.tar.gz
python3 dev/helper/common/release-archive.py sha256 build/tmp/release-sync/build-inputs.tar.gz
python3 dev/helper/common/release-archive.py members build/tmp/release-sync/build-inputs.tar.gz
python3 dev/helper/common/release-archive.py verify <archive> <sha256> "<member-sha>  <member>"
```

归档固定 mtime / 权限 / 属主 / 压缩参数，成员按路径排序，因此同一输入树
得到相同字节。`verify` 同时校验归档摘要、每个成员摘要，并拒绝多余成员。

## 相关文档

- [构建目录与开发脚本](../docs/guide/zh/build.md)
- [AVB、密钥与基带](../docs/guide/zh/avb.md)
- [辅助工具](../tools/README.md)
- [KernelSU / Xposed 模块](../modules/README.md)
- [Release 输入镜像](../releases/README.md)
