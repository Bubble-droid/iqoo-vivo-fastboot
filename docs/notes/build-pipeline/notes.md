# 构建输入、目录布局与 release 流水线

日期：2026-12-08 20:20 ~ 2026-12-29 20:53
状态：构建资源、目录分层与单包 release、固件/GSI 可选获取、无 gh 下载、dev helper 拆分及 build-inputs 原始来源优先与回退均已实现并通过对应验证。

本文合并同任务线原记录 `res-pipeline`（构建资源，2026-12-08）、`dir-layout`（build 目录分层与 release 单包整理，2026-12-18）、`firmware-gsi-fetch`（固件分包发布与 GSI 可选获取，2026-12-29）、`prepare-inputs-no-gh`（无 gh 环境支持，2026-12-29）、`prepare-inputs-python`（内嵌 Python 拆分到子目录，2026-12-29）、`dev-helper-migration`（其余 dev 脚本 Python 拆分与 common 抽离，2026-12-29）与 `build-inputs-upstream`（原始来源优先与回退，2026-12-29），按原始时间线排列；正文保留原文，仅统一标题层级并更新交叉链接。

---

## gsi-adapt / recovery-patch 的构建资源

> 本文为本地开发记录，设备序列号与本机绝对路径不写入正文。

日期：2026-12-08 20:20 ~ 20:55
状态：脚本、release 与端到端构建完成；未在其他机器上验证下载。

目标：让 `tools/gsi-adapt`、`tools/recovery-patch`、`tools/font-patch` 在新
checkout 上一键备齐输入，并能一键打包。

### 1. 结论

`dev/prepare-inputs.sh` 一键备齐，`dev/build-device.sh` 一键打包。

输入只分两类：

| 类别 | 文件 | 处理 |
| --- | --- | --- |
| 能从基线得到 | `framework-res.apk`、stock `recovery.img`、`aw8697_haptic.bin`、两个 `props` 快照 | 现场提取或合成 |
| 不能从基线得到 | `org.codeaurora.ims.apk`、donor TWRP、默认字体 | release `build-inputs` 下载并校验 sha256 |

### 2. 可推导的输入

- `framework-res.apk`：GSI 是 ext4，`debugfs -R "dump ..."` 直接取；EROFS 才用
  `dump.erofs --cat`。0.4 s。
- stock `recovery.img`：OTA 里就是普通文件，软链到 `firmware-update/recovery.img`。
- `aw8697_haptic.bin`：OTA 的 `vendor` 是 EROFS，先用转换器的
  `extract_partition` 把 16 段 `vendor.new.dat` 拼成 1.6 GiB 镜像，再
  `dump.erofs --cat --path=/firmware/aw8697_haptic.bin`。sha256 与设备上的副本
  一致。拼镜像约 8–18 s，用完即删。
- 两个 `props` 快照：OTA `vendor` 的 `/build.prop` 提供平台、VNDK、指纹、
  `ro.product.vendor.*`；GSI 的 `/system/product/etc/build.prop` 提供 release、
  SDK、`ro.crdroid.*`；`androidboot.hardware` 从
  `firmware-update/vendor_boot.img` 的 bootconfig 取。合成结果约 10–14 个键，
  正好覆盖两个 profile 的匹配条件。

### 3. 合成的验证

用合成 props 跑：

- `gsi-adapt probe`：`device: 2022 taro vndk=32`，
  `gsi: release=17 sdk=37 crdroid=13.1`，45 项 overlay change。
- `recovery-patch --dry-run`：donor / stock / kernel 三个 sha256 全部命中。

合成的代价是快照只有匹配所需的键，报告里 `persist.dbg.*` 之类的运行期属性显示
`(unset)`；不影响产物。需要完整快照时 `--from-device` 走 `adb shell getprop`，
脚本清空序列号、`ro.build.uuid` 系列、`ro.boot.vbmeta.device/digest` 与
`gsm.sim.*`。

### 4. release `build-inputs`

三个 asset，都带 sha256：

| 文件 | 来源 |
| --- | --- |
| `org.codeaurora.ims.apk` | TrebleApp 运行时下载的 PHH 签名高通 IMS |
| `recovery-taro-20260906.img` | `lingqiqi5211/twrp_device_xiaomi_taro` 的 TWRP 3.7.1 |
| `porsche-none.ttf` | [ayss2188/porsche-font](https://github.com/ayss2188/porsche-font)、[ayss2188/custom-font-switcher](https://github.com/ayss2188/custom-font-switcher) |

`porsche-none.ttf` 的 `name` 表是 `PorscheSans-Regular`，属专有字体；上游仓库
未声明字体许可。release 说明里已写明来源与这一点。

### 5. 踩过的坑

- `python3 - <<'PY'` 已占用 stdin，脚本里不能再 `| python3 -` 读管道；改由
  Python 自己调 `adb`，或从文件读。
- `scratch()` 用 `$(...)` 调用会进子 shell，`WORK_FILES` 或 `WORK_DIR` 的赋值
  传不回父 shell，临时目录残留。改为先 `make_work_dir`，`scratch` 只打印路径。
- 临时目录用 `mktemp -d` 随机名，`cleanup` 只删自己创建的那个目录，避免
  `rm -rf` 误伤。
- `build-device.sh` 的 `--recovery` 指向 recovery-patch 的产物，首次 `--dry-run`
  时该文件还不存在，`ota2fastboot` 会直接 abort；已在 dry-run 且文件缺失时省略。
- 镜像文件系统不能只看扩展名：GSI 是 ext4，OTA `vendor` 是 EROFS，同一个脚本
  要按 magic 分派。

### 6. 验证

- `./dev/prepare-inputs.sh`：8 项输入全部 `ok`，无临时目录残留。
- `./dev/prepare-inputs.sh --check`：缺文件时以明确路径失败。
- `./dev/prepare-inputs.sh --from-device`：952 行快照，序列号与 UUID 已清空。
- `./dev/build-device.sh --dry-run`：规划通过。
- `./dev/build-device.sh`：真实构建产出 6.1 GiB 刷机包。
- 单测：gsi-adapt 44、recovery-patch 17、font-patch 46、根 17，全过。

### 7. 未验证

- 在另一台机器上从零跑 `prepare-inputs.sh`（本机已有缓存，只验证了下载分支）。
- `--from-device` 在 recovery 环境下的 `getprop`（只在正常系统里试过）。
- 合成 props 的电池字段缺失，`gsi-adapt probe --battery-uevent` 仍需真机
  （读 `/sys/class/power_supply/battery/uevent` 要 root）。

---

## build 目录分层与 release 单包整理

日期：2026-12-18 18:04 ~ 19:24

### 目标

统一全仓库的路径约定：

- 构建输入：`build/input/<分类>/`，由 `dev/prepare-inputs.sh` 下载、提取或手工放入，仓库不跟踪。
- 构建临时文件：`build/tmp/<分类>/`，生成过程使用，结束后清掉。
- 用户输出：`build/out/<分类>/`，可直接使用或刷入的产物。

旧 `resources/`、`build/<包名>/` 与 `.android/` 路径保持兼容回退，不删除原始 OTA、GSI、用户数据、固件或备份。`.android` 迁到 `build/input/android`，原位置可保留软链接。

`releases/build-inputs` 从分散的 release 资产改为单个压缩包。`assets/` 镜像保留基于项目根目录的可编辑输入树（`assets/build/input/...`），只在上传时由 `dev/release-archive.py` 确定性压缩成 `build-inputs.tar.gz`；手动下载后在项目根解压即可落入 `build/input/...`。

### 最终目录约定

#### 输入 `build/input/`

| 目录 | 内容 |
| --- | --- |
| `build/input/android/` | 原 `.android/`（OTA、GSI、字体等本机输入） |
| `build/input/font-patch/` | `porsche-none.ttf`、字体输入 |
| `build/input/gsi-adapt/` | `framework-res.apk`、`org.codeaurora.ims.apk`、属性快照 |
| `build/input/recovery-patch/` | donor TWRP、原厂 recovery 软链接、属性快照、振动固件 |
| `build/input/boot-patch/` | `ksuinit-aarch64`、`lkm-...kernelsu.ko`、boot-patch 工具输入 |
| `build/input/udfps-fix/` | `fpui-dex-pd2172f-a15.dex`（模块构建输入） |
| `build/input/overrides/` | font-patch / gsi-adapt 生成的 overrides，作为 `ota2fastboot --overrides` 输入 |

#### 临时 `build/tmp/`

`prepare-inputs`、`font-patch`、`recovery-patch`、`boot-patch`、`gsi-adapt`、`modules`、`ota2fastboot`、`release-sync` 各自一类。用完即清。

#### 输出 `build/out/`

| 目录 | 产物 |
| --- | --- |
| `build/out/fastboot/` | `ota2fastboot` 默认输出目录（各机型 `*-fastboot/` 线刷包，原 `build/out/ota/`） |
| `build/out/patches/` | recovery-patch / boot-patch 生成的镜像 |
| `build/out/modules/kernelsu/` | KernelSU 模块 zip（用户手动安装） |
| `build/out/modules/xposed/` | Xposed APK（用户手动安装） |

### 实施过程

1. `releases/build-inputs/assets/` 从 6 个平铺文件改为项目根布局的 `build/input/...` 树；新增 `dev/release-archive.py`（`create`/`sha256`/`members`/`verify` 子命令），以固定 mtime/mode/uid/gid 确定性打单包。
2. `dev/release-sync.sh` 改为只上传单个 `<tag>.tar.gz`，自动校正 notes 中包摘要与成员表，删除线上其余分散资产；`notes.md` 与 `releases/README.md` 同步改为单包说明。
3. `dev/prepare-inputs.sh` 临时目录改到 `build/tmp/prepare-inputs`；下载单包并校验包 sha256 与每个成员摘要，解压到临时树后按需复制缺失输入，不覆盖已有文件。`RESOURCES_DIR`/`OTA_DIR`/`GSI_DIR` 等环境变量覆盖保留。
4. `dev/build-device.sh` 默认输入改 `build/input`、OTA/GSI 回退旧 `.android`，输出改 `build/out/fastboot/...`，recovery/boot 镜像到 `build/out/patches/...`，模块产物由各 build.sh 写 `build/out/modules/...`。
5. `dev/clean.sh` 默认清 `build/out`、`build/tmp` 与缓存；`--resources` 清 `build/input` 可再生内容，保留 android 软链接与 `.nobackup`、`boot-device-backup*`，并兼容旧 `resources/` 清理。
6. `ota2fastboot` 默认输出改为 `build/out/fastboot/<post-version>-fastboot`（见文末“后续改名”）；新增 `tmp_root()`，把 super-head、AVB 临时目录、verify 暂存、overrides 工作目录统一放入 `build/tmp/ota2fastboot`。包内 `.raw/`、`meta/`、`super.img.tmp` 旧布局与位置参数、`--output` 行为不变。
7. 各工具默认工作目录改到 `build/tmp/<tool>`；boot-patch 默认资源改 `build/input/boot-patch`（旧路径回退）；gsi-adapt overlay 临时目录改 `build/tmp/gsi-adapt`；测试断言同步更新。
8. 模块构建：公共 `build-lib.sh` 临时目录到 `build/tmp/modules`，`pack_module_zip` 支持 `zip路径=>源文件` 映射，使 dex 不必留在模块目录；KernelSU zip 与 Xposed APK 输出到 `build/out/modules/`，README 同步。
9. 清理 `.gitignore`：删除 `releases/` 与四个模块目录的子 `.gitignore`，根规则统一纳入 `/releases/*/assets/`；移除旧目录项 `/resources`、`/overrides`、`/firmware-update`、`/oem.txt`、`/device-info.txt`。
10. 本机已忽略文件迁移：先 dry-run 列清单，再把原 `resources/<分类>/` 迁入 `build/input/<分类>/`；`build/input/android` 新建为指向原外部 android 目录的软链接（未改动该目录内容），recovery 软链接改为绝对目标；模块目录内的历史中间产物移到 `build/tmp/modules/legacy/`。未删除任何备份或原始数据。

### 偏差与结论

- font-patch 与 gsi-adapt 的 overrides 是打包输入而非用户安装产物，仍放在 `build/input/overrides/`；`build/out/patches/` 只放最终镜像。
- `.agents/references/` 下的第三方仓库 `.gitignore` 不属于本项目，未改动。
- 旧 `resources/`、`.android/`、`build/<包名>/` 仅作为只读兼容回退，新流程不再写入。

### 验证

- `python3 -m unittest discover -s tests -v`：28 项通过。
- font-patch 46 项、recovery-patch 17 项、boot-patch 16 项、gsi-adapt 60 项、ota-sync 35 项单测全部通过。
- `dev/prepare-inputs.sh --check`：迁移后全部输入就位并通过摘要校验。
- `dev/clean.sh --dry-run`：只列出可再生成缓存与临时目录，未触及输入与备份。
- `dev/build-device.sh --dry-run`：完整跑到 ota2fastboot 计划校验通过，输出路径为 `build/out/fastboot/...`。
- `dev/release-archive.py verify`：单包摘要与 6 个成员摘要全部匹配。

### 后续改名：`build/out/ota` -> `build/out/fastboot`

上述改造完成后，发现 `build/out/ota/` 内实际是各机型的 `*-fastboot/` 线刷包（含 `flash.sh`、`manifest.json`），并非 OTA 包本身。`ota` 容易让人误以为里面是 OTA 产物，与内容不符，故改名：

- `build/out/fastboot/` 与 `build/out/modules/`、`build/out/patches/` 并列，子目录仍保持 `<OTA 名称>-fastboot` 命名。
- `ota2fastboot/builder.py` 的 `_output_dir()`、`dev/build-device.sh` 的 `OUTPUT_DIR`、`dev/build-gsi.sh`、`README.md`、`README.en.md` 中所有 `build/out/ota` 引用替换为 `build/out/fastboot`。
- README 中遗留的旧示例 `build/PD...-fastboot/`、`cd build/<...>-fastboot`、`build/<名>/.raw/` 一并修正为 `build/out/fastboot/...`。
- 实际产物目录仅 `mv` 改名，未改动包内文件；`meta/build.log` 记录的是构建当时路径，属历史日志，未改写。
- 改名不影响 release 资产（资产只含 `build/input/...`），`release-sync` dry-run 为 no-op。
- 验证：全仓库活动文件无 `build/out/ota` 残留；`prepare-inputs --check`、`build-device --dry-run`、全部单测（主 28 / font 46 / recovery 17 / boot 16 / gsi-adapt 60 / ota-sync 35）与 `dev/*.sh` 语法检查通过。未做实机刷机。

未做实机刷机、清数据或写入设备验证；以上结论只覆盖仓库内单测与 dry-run。

---

## 固件分包发布与 GSI 可选获取

日期：2026-12-29 18:28

### 目标

- 为 PD2172F A15 原厂完整 OTA 固件 `PD2172F_EX_A_15.3.19.0.W30.V000L1-update-full.zip`
  单独新建 release，按 1024 MiB 切分为多个资产上传，不混入 `build-inputs`。
- 让 `dev/prepare-inputs.sh` 支持可选的固件拉取与 crDroid GSI 拉取，并在下载、
  合并、解压各阶段校验摘要。
- 所有引用默认 crDroid GSI 文件的脚本支持选择 GSI 变体（GAPPS / VANILLA），
  默认行为与既有环境变量覆盖保持兼容。

### 审计结论

- 固件源：本地已有解包后的 OTA 目录，同目录原始压缩包
  `PD2172F_EX_A_15.3.19.0.W30.V000L1-update-full.zip` 为 6,822,936,280 字节，
  sha256 `9a6ed360aa11fc7df1aed5903178f2b2b738e3755f06959717c79466ce5dadb6`。
  zip 共 157 条目（155 文件 + 2 目录），无绝对路径或 `..`，文件权限包含
  `0644`、`0755`、`0775`；解压目录与 zip 内容一致。
- 按 1024 MiB（1,073,741,824 字节）切分得到 7 段：前 6 段各 1,073,741,824
  字节，末段 380,485,336 字节，均低于 GitHub 2 GiB 单资产上限。
- 上游 GSI 来源 `Doze-off/crdroid_gsi_treble` release `2026-12-02`：
  - GAPPS `.img.xz`：1,263,244,696 字节，sha256
    `308ca0628e80a731bda1f1528efe773c615f5b0ade14e3938a958f5262be9813`；
    解压镜像 sha256
    `d0f549633511134dea04ac02524c751739d75fdf4003100c85a8c6aed3c1e7af`。
  - VANILLA `.img.xz`：957,622,288 字节，sha256
    `3802ef2a6a56170e07afc0cd092d1492f81e5aa5e99c63c242ccfcae32267b7c`；
    解压镜像 sha256
    `23be13344446f854e20acd47e1bbae61f0043c4e01eff0d3519e6b2326f5bf6f`。
- 仓库内引用默认 GSI 文件名的脚本只有 `dev/prepare-inputs.sh` 与
  `dev/build-device.sh`；其余命中为历史开发记录。
- `dev/release-sync.sh` 针对 `releases/<tag>/assets/` 生成单个确定性 tar.gz
  并清理其余资产，不适合 6.4 GiB 固件分包；固件 release 单独维护 notes，
  不进入 `assets/` 镜像同步流程。
- 系统无 `unzip`；解压使用 Python `zipfile` 并保留压缩包内文件权限位。
- 本机 `gh` 已登录且有仓库权限，仓库已配置 SSH 签名 tag。

### 方案

- 新 release tag 命名 `firmware-pd2172f-a15`，独立于 `build-inputs`，只保存
  7 个简化命名的分包与 `releases/firmware-pd2172f-a15/notes.md`。
- 分包命名 `pd2172f-a15.part-000` … `pd2172f-a15.part-006`。
- `releases/firmware-pd2172f-a15/notes.md` 记录分包大小、逐段 sha256、整包
  sha256、手动合并命令与自动拉取说明；`releases/README.md` 说明大型固件
  release 的布局与仅保存 notes 的约定。
- `dev/prepare-inputs.sh`：
  - `--fetch-firmware`：OTA 解包目录缺失时，若同目录已有原始 zip 则校验整包
    sha256 后解压；否则通过 `gh release download` 按模式下载所有分包，按文件名
    排序拼接、校验整包 sha256，再解压到标准 OTA 目录。已有完整 OTA 目录跳过；
    目录存在但不完整时报错且不删除；校验失败时临时目录自动清理。
  - `--fetch-gsi GAPPS|VANILLA`：必须显式指定变体，从上游 release 下载对应
    `.img.xz`，校验压缩包 sha256，再解压到目标目录临时文件并校验镜像
    sha256，通过后原子替换；默认按变体固定两份摘要。
  - `--gsi-variant GAPPS|VANILLA`（环境变量 `GSI_VARIANT`，默认 `GAPPS`）：
    选择默认 GSI 文件名；`--fetch-gsi` 同时选中对应变体，与 `--gsi-variant`
    冲突时报错；显式 `GSI_IMAGE` 仍优先。大小写不敏感。
  - 新增环境变量覆盖：`OTA_ARCHIVE_NAME`、`OTA_ARCHIVE_SHA256`、
    `FIRMWARE_RELEASE_TAG`、`FIRMWARE_PART_PREFIX`、`GSI_BASENAME`、
    `GSI_RELEASE_REPO`、`GSI_RELEASE_TAG`、`GSI_RELEASE_DATE`、
    `GSI_ARCHIVE_NAME`、`GSI_ARCHIVE_SHA256`、`GSI_IMAGE_SHA256`、`GSI_VARIANT`。
  - 临时下载与解压放 `build/tmp/prepare-inputs/`；OTA 解压先写目标目录旁隐藏
    暂存目录，成功后再重命名；GSI 先写目标目录下隐藏临时文件并注册退出清理。
  - 保持不传新选项时的既有行为。
- `dev/build-device.sh`：
  - 新增 `--gsi-variant GAPPS|VANILLA`（支持 `=` 形式及环境变量
    `GSI_VARIANT`，默认 `GAPPS`），按变体生成默认 `GSI_IMAGE` 路径。
  - 将变体透传给 `dev/prepare-inputs.sh`（包括 `--dry-run` 下的 `--check`）。
  - 从转发给 `ota2fastboot` 的参数中剔除 `--gsi-variant`，并在其参数解析
    用的 `value_options` 中登记，避免把变体值误判为位置参数。
  - 未显式设置 `OUTPUT_DIR` 时，默认输出目录按变体使用 `gapps` 或 `vanilla`，
    GAPPS 保持旧名兼容。
- 同步更新 `dev/README.md`、`docs/guide/zh/build.md`、`docs/guide/en/build.md`、
  `tools/gsi-adapt/README.md`、`releases/README.md` 与根 `README.md` /
  `README.en.md` 索引。

### 实施

- 固件分包在任务临时目录生成，逐段命名 `pd2172f-a15.part-000` …
  `pd2172f-a15.part-006`，重新计算各段大小与 sha256 后写入 release notes。
- `releases/README.md` 调整为 `build-inputs/` 与 `firmware-pd2172f-a15/`
  两个目录的布局说明，明确 `dev/release-sync.sh` 仅用于 `build-inputs` 类
  单包镜像。
- `dev/prepare-inputs.sh` 增加参数解析与校验、`normalize_gsi_variant`、
  `ota_ready`、`extract_ota_zip`、`fetch_firmware`、`fetch_gsi`；解压 zip 时
  校验成员路径、拒绝符号链接、恢复普通文件权限；更新头部帮助与摘要输出。
- `dev/build-device.sh` 增加变体解析、默认路径/输出目录计算、参数剔除与
  `prepare-inputs.sh` 透传。
- 文档：`dev/README.md` 补充 `--fetch-firmware`、`--fetch-gsi`、
  `--gsi-variant` 与示例；中英文构建指南补充固件/GSI 来源与变体说明；
  `tools/gsi-adapt/README.md` 说明变体切换与可选拉取。

### 验证

- 语法与静态检查：`bash -n dev/prepare-inputs.sh dev/build-device.sh` 通过；
  `git diff --check` 通过；`shellcheck -S warning dev/build-device.sh` 通过；
  `shellcheck -S warning dev/prepare-inputs.sh` 仅剩改动前已存在的
  `FONT_DIR`、`UDFPS_TOP_DIR` 未使用变量警告。
- 既有测试：`python3 -m unittest discover -s tests` 共 33 项通过。
- 默认流程：`./dev/prepare-inputs.sh --check --gsi-variant GAPPS` 与
  `--gsi-variant VANILLA` 均通过；`./dev/build-device.sh --dry-run` 默认使用
  GAPPS 路径与 `...-gapps-fastboot` 输出目录，`--gsi-variant VANILLA`（含
  `=` 形式与环境变量 `GSI_VARIANT=vanilla`）使用 VANILLA 路径与
  `...-vanilla-fastboot` 输出目录；`--gsi-variant` 未转发给 `ota2fastboot`，
  位置 OTA 参数仍被正确识别。
- 假 `gh` 与合成 fixture 测试 87 项全部通过：
  - 固件：分包下载/拼接/解压与权限恢复、本地 zip 优先、已有完整 OTA 跳过、
    残缺目录报错且不删除、坏整包 digest 拒绝、无匹配资产报错、`--check` 不写
    文件、失败后临时目录清理。
  - GSI：GAPPS / VANILLA 下载（含 `=` 与小写输入）、默认路径、已有镜像跳过、
    空文件目标更新、坏 `.xz` 摘要与坏解压镜像摘要拒绝、临时文件清理、
    `--check` 不写文件。
  - 参数：冲突组合、空值、非法变体报错；`GSI_VARIANT`、`--gsi-variant` 与
    `GSI_IMAGE` 覆盖优先级。
- 真实摘要校验：本地两个上游 `.xz` 的 sha256 与上游 release asset digest
  一致；流式 `xz -dc` 解压结果 sha256 与脚本固定的两变体镜像摘要一致。
- 真实固件解压：在隔离测试目录用 6.4 GiB 原始 zip 运行
  `prepare-inputs.sh --fetch-firmware`，成功解压 155 个文件，逐项核对名称、
  大小、权限与 zip 元数据完全一致，退出后无暂存目录残留。
- 签名与发布：创建签名 tag `firmware-pd2172f-a15`，GitHub release 标题与正文
  来自 `releases/firmware-pd2172f-a15/notes.md`；上传 7 个分包并核对远端
  资产大小与 SHA-256 digest 全部一致。
- 远端拉取验证：在隔离测试目录以真实 `gh` 执行
  `./dev/prepare-inputs.sh --fetch-firmware`，从 `firmware-pd2172f-a15`
  下载 7 个分包、合并校验整包 sha256 并解压，耗时约 19 分钟；解压出的
  155 个文件逐项与原始 zip 的名称、大小、权限一致，退出后临时目录已清理。

### 结论与回滚

- 结论：固件 OTA 已拆为 7 个 1024 MiB 级分包发布在独立 release
  `firmware-pd2172f-a15`；`dev/prepare-inputs.sh` 可按需拉取并校验固件与
  crDroid GSI（GAPPS / VANILLA），`dev/build-device.sh` 及 `prepare-inputs.sh`
  支持切换 GSI 变体，默认仍为 GAPPS 且保持兼容。
- 提交内容：`dev/prepare-inputs.sh`、`dev/build-device.sh`、相关 README/指南、
  `releases/firmware-pd2172f-a15/notes.md`、本记录与 `docs/notes/README.md`
  索引合并为一个提交；release tag 指向该提交。
- 回滚：还原本次提交并把 `firmware-pd2172f-a15` tag 移回原提交即可恢复脚本
  与文档旧行为；已上传的固件 release 资产可单独保留或删除，本地原始 OTA
  与 GSI 输入未改动。

---

## prepare-inputs 无 gh 环境支持

日期：2026-12-29 19:43

### 目标

- `dev/prepare-inputs.sh` 在未安装 `gh` 的环境下仍能完成 release 资产下载：
  `build-inputs` 归档、可选固件分包（`--fetch-firmware`）与可选 GSI（`--fetch-gsi`）。
- 保留已有行为：有 `gh` 时继续使用 `gh release download`；已有本地输入、本地 OTA zip
  等离线路径不受影响。

### 现状审计

- 当前 `gh` 依赖仅在三处下载分支：
  - `archive_ready` 下载 `build-inputs` release 的 `build-inputs.tar.gz`；
  - `fetch_firmware` 按 `FIRMWARE_PART_PREFIX*` 下载固件分包；
  - `fetch_gsi` 下载上游 GSI `.img.xz`。
- 所有输入已就绪时，脚本原本就不会调用 `gh`；`--check`、本地 OTA zip 解压也无需 `gh`。
- 缺资产且 PATH 中无 `gh` 时，现有脚本直接 `gh not found in PATH`。
- 项目 release 的仓库地址可从 `git remote.origin.url` 推导（当前为
  `git@github.com:Bubble-droid/iqoo-vivo-fastboot.git`）；GSI 已有显式
  `GSI_RELEASE_REPO` 默认值 `Doze-off/crdroid_gsi_treble`。
- 系统与脚本已依赖 `python3`；可用标准库 `urllib` 直接访问 GitHub release 下载地址与
  release API，无需新增第三方工具。当前环境未安装 `wget`，有 `curl`/`python3`。

### 方案

- 在 `dev/prepare-inputs.sh` 增加统一下载 helper `release_download <repo> <tag> <pattern> <dir> [gh_repo]`：
  - 有 `gh`：继续调用 `gh release download`；仅当 `gh_repo` 非空时传 `--repo`，
    保持原行为（项目 release 不传，GSI 传 `GSI_RELEASE_REPO`）。
  - 无 `gh`：用内联 Python 3 `urllib` 实现：
    - 精确资产名直接请求
      `<GITHUB_SERVER_URL>/<repo>/releases/download/<tag>/<asset>`；
    - 含通配符的 pattern（固件分包）先请求
      `<GITHUB_API_URL>/repos/<repo>/releases/tags/<tag>`，按 `fnmatch` 筛选资产后
      逐个下载 `browser_download_url`；
    - 支持标准环境变量 `GITHUB_SERVER_URL`（默认 `https://github.com`）与
      `GITHUB_API_URL`（默认 `https://api.github.com`），便于 GitHub Enterprise 与本地
      测试；支持 `GH_TOKEN` / `GITHUB_TOKEN`（优先 `GH_TOKEN`）作为 Bearer 认证；
      逐块写文件并校验 Content-Length（如有），拒绝不安全资产名；无匹配资产、
      HTTP/网络错误明确报错。
- 项目 release 仓库解析：
  - 新增 `project_release_repo`，优先 `RELEASE_REPO`、其次 `GITHUB_REPOSITORY`，否则从
    `git remote.origin.url` 解析 SSH/HTTPS 形式的 `owner/repo`；
  - 无 `gh` 且无法解析时给出明确提示（`set RELEASE_REPO=owner/repo`）；有 `gh` 且
    repo 为空时仍让 `gh` 自行按当前仓库解析，保持旧行为。
- 三处下载分支改用 `release_download`，移除无条件 `need gh`；无 `gh` 分支按需 `need python3`。
- 更新 `dev/prepare-inputs.sh` 头部说明、`dev/README.md` 与中英文构建指南（`gh` 可选，
  无 `gh` 时 Python HTTPS 下载，可用 `RELEASE_REPO` 等覆盖）。
- 不修改 `dev/release-sync.sh`（发布维护脚本仍依赖 `gh`）。

### TODO

- [x] 写 plan.md 并完成现状审计。
- [x] 实现 `project_release_repo` 与 `release_download`（gh 优先 + Python HTTPS 回退）。
- [x] 改造三处下载调用并移除无条件 `need gh`。
- [x] 更新脚本头部注释、`dev/README.md` 与中英文构建指南。
- [x] 验证：`bash -n`、`shellcheck`；无 `gh` PATH 下 `--check`；本地 HTTP 服务模拟 GitHub
  测试三条下载路径（build-inputs 归档、固件分包 wildcard + API、GSI 精确资产）与仓库解析/
  覆盖、Content-Length 校验、无匹配资产、404/网络错误；有假 `gh` 时仍走 `gh`；既有 33 项
  单元测试；`git diff --check`；真实 GitHub 无 `gh` 下载并校验 `build-inputs.tar.gz`。
- [x] 归档开发记录到 `docs/notes/prepare-inputs-no-gh/notes.md`，补 `docs/notes/README.md`
  索引，清理任务目录。
- [x] 所有验证完成后整理单一提交并推送。

### 实施与验证记录

#### 实施

- `dev/prepare-inputs.sh`：
  - 新增 `project_release_repo`：支持 `RELEASE_REPO`、`GITHUB_REPOSITORY` 覆盖，
    并从 `origin` 解析 `git@host:owner/repo.git`、`ssh://`、`https://`、`http://`、
    `git://` 形式；解析失败返回非零。
  - 新增 `release_download`：有 `gh` 走原命令；无 `gh` 调用内联 Python 3：
    - 精确资产名直接构造 `<GITHUB_SERVER_URL>/<repo>/releases/download/<tag>/<asset>`；
    - 通配符 pattern 先查询 `<GITHUB_API_URL>/repos/<repo>/releases/tags/<tag>`，
      用 `fnmatchcase` 筛选后按 `browser_download_url` 下载；
    - 请求带 `User-Agent: prepare-inputs`，若设置 `GH_TOKEN` / `GITHUB_TOKEN`
      则加 `Authorization: Bearer`；流式写入并校验 `Content-Length`；
      资产名含路径分隔符或 `.`/`..` 时拒绝；HTTP/网络/JSON 错误转成明确错误信息。
  - `archive_ready`、`fetch_firmware` 改为通过 `project_release_repo` 取仓库后调用
    `release_download`；`fetch_gsi` 传入 `GSI_RELEASE_REPO` 作为仓库与 `gh_repo`；
    移除三处 `need gh`。
  - 脚本头部补充无 `gh` 回退与 `RELEASE_REPO` 说明。
- 文档：
  - `dev/README.md` 依赖说明改为 `gh` 可选，补充回退行为、仓库覆盖、令牌与
    GitHub Enterprise / 镜像环境变量。
  - `docs/guide/zh/build.md`、`docs/guide/en/build.md` 同步无 `gh` 回退说明。

#### 验证

- `bash -n dev/prepare-inputs.sh` 通过；`shellcheck -S warning dev/prepare-inputs.sh`
  仅剩改动前已存在的 `FONT_DIR`、`UDFPS_TOP_DIR` 未使用变量警告；`git diff --check`
  通过。
- 既有单元测试：`python3 -m unittest discover -s tests` 33 项通过。
- 无 `gh` 环境测试（隔离 PATH 不含 `gh`，本地 HTTP 服务模拟 GitHub API 与资产下载，
  共 14 项全部通过）：
  - `build-inputs` 归档：从 `origin` 推导仓库并下载、校验、按需暂存成员；
    `RELEASE_REPO` 优先于 `GITHUB_REPOSITORY`，`GITHUB_REPOSITORY` 可单独覆盖；
    `GH_TOKEN` 优先于 `GITHUB_TOKEN` 并发送 Bearer 头；
  - 固件分包：通配符 pattern 走 release API，携带 `Accept: application/vnd.github+json`，
    只下载匹配资产并合并/校验/解压，忽略无关资产；
  - GSI：按 `Doze-off/crdroid_gsi_treble` release 精确路径下载 `.img.xz`，
    校验压缩包与解压镜像摘要；
  - 错误处理：API 无匹配资产、API 404、资产下载 404、短下载（Content-Length 不符）
    均非零退出且不落盘；
  - 假 `gh`：有 `gh` 时仍走 `gh release download`；项目归档不传 `--repo`（保持旧行为），
    GSI 传 `--repo Doze-off/crdroid_gsi_treble`；本地 HTTP 服务无请求；
  - 无 `gh` 且无 `origin`/覆盖仓库时提示 `no GitHub repository configured`；
  - 已有输入时无 `gh` 不发起网络请求；`--check` 全量通过，缺失输入时在下载前报错且不访问网络。
- 真实 GitHub 验证：
  - 直接请求 `https://api.github.com/repos/Bubble-droid/iqoo-vivo-fastboot/releases/tags/build-inputs`
    返回 `build-inputs.tar.gz`（76,498,543 字节）；
  - 在隔离输入目录、PATH 移除 `gh` 后运行 `dev/prepare-inputs.sh`，通过直连 HTTPS
    下载 `build-inputs.tar.gz`，校验整包摘要与 6 个成员摘要后暂存全部输入，退出码 0。
- 说明：未修改 `dev/release-sync.sh`；`dev/build-device.sh` 的接口未变。

### 结论

- `dev/prepare-inputs.sh` 现在在无 `gh` 环境也能完成三类 release 资产下载；有 `gh`
  时保持原调用方式，输入校验、临时目录清理与 `--check` 语义不变。

---

## prepare-inputs 内嵌 Python 拆分到子目录

日期：2026-12-29 19:57

### 目标

- 将 `dev/prepare-inputs.sh` 中所有内嵌 heredoc Python 脚本拆成独立文件，统一放在
  `dev/` 下的子目录 `dev/helper/prepare-inputs/` 中。
- 保持脚本行为、参数、输出、错误信息与退出码不变；不引入新的第三方依赖。

### 现状审计

`dev/prepare-inputs.sh` 共有 6 处内嵌 Python 脚本：

1. `image_fs()`：读取镜像头部判断 `ext4` / `erofs` / `unknown`。
2. `ensure_vendor_image()`：通过 `ota2fastboot` 的 `extract_partition` 组装 vendor 镜像
   （调用时设置 `PYTHONPATH="$ROOT_DIR"`）。
3. `synth_props()`：合并 vendor build.prop、GSI build.prop 与 bootconfig hardware，
   生成属性快照。
4. `sanitize_props()`：读取 `adb shell getprop` 或属性文件，清空敏感字段并写出快照。
5. `release_download()`：无 `gh` 时通过 `urllib` 下载 GitHub release 资产（精确路径或
   API 通配筛选）。
6. `extract_ota_zip()`：安全解压 OTA zip，校验路径、拒绝符号链接并恢复权限位。

此外 `release-archive.py` 已是独立文件，无需处理。

### 方案

- 新建 `dev/helper/prepare-inputs/` 子目录，按功能拆成独立脚本：
  - `image_fs.py`
  - `extract_vendor.py`
  - `synth_props.py`
  - `sanitize_props.py`
  - `release_download.py`
  - `extract_ota_zip.py`
- 每个脚本保留原有位置参数约定与输出/错误文本，只增加简短模块 docstring；不改变
  核心逻辑。
- `dev/prepare-inputs.sh` 顶部定义 `HELPER_DIR="$ROOT_DIR/dev/helper/prepare-inputs"`，
  各处改为 `python3 "$HELPER_DIR/<脚本>" ...`；`extract_vendor.py` 调用继续设置
  `PYTHONPATH="$ROOT_DIR"`。
- 更新 `dev/README.md` 说明 `prepare-inputs.sh` 的 Python 辅助脚本位于
  `dev/helper/prepare-inputs/`。
- 不修改 `dev/build-device.sh`、`dev/release-sync.sh` 等无关脚本。

### TODO

- [x] 写 plan.md 并完成现状审计。
- [x] 创建 `dev/helper/prepare-inputs/` 下 6 个独立脚本并替换 shell 中内嵌 heredoc。
- [x] 更新 `dev/README.md`。
- [x] 验证：`bash -n`、`shellcheck`、`git diff --check`；确认 `prepare-inputs.sh`
      不再包含内嵌 Python heredoc；逐脚本单元测试（文件系统探测、属性合成/脱敏、
      release 下载精确/通配/错误路径、OTA zip 解压与拒绝不安全成员、vendor 组装参数）；
      复用隔离环境跑 `prepare-inputs.sh` 无 `gh` 归档下载与 `--check`；既有 33 项单元测试。
- [x] 归档开发记录到 `docs/notes/prepare-inputs-python/notes.md`，补索引，清理任务目录。
- [x] 所有验证完成后整理单一提交并推送。

### 实施与验证记录

#### 实施

- 新增 `dev/helper/prepare-inputs/` 目录，包含 6 个独立脚本：
  - `image_fs.py`：读取镜像前 4096 字节判断 ext4 / erofs / unknown；
  - `extract_vendor.py`：导入 `ota2fastboot.log.Log` 与
    `ota2fastboot.stream.extract_partition`，按原参数组装 vendor 镜像；
  - `synth_props.py`：解析 vendor / GSI build.prop 与 bootconfig hardware，
    按原逻辑输出排序后的属性快照；
  - `sanitize_props.py`：支持 `adb` 与文件输入，清空敏感字段并写出快照；
  - `release_download.py`：保留原无 `gh` 下载逻辑（精确资产 URL、API 通配筛选、
    `GH_TOKEN`/`GITHUB_TOKEN`、`GITHUB_SERVER_URL`/`GITHUB_API_URL`、
    Content-Length 校验与资产名校验）；
  - `extract_ota_zip.py`：保留原安全解压逻辑（拒绝绝对路径/`..`/符号链接、
    空包报错、恢复文件权限位）。
- `dev/prepare-inputs.sh` 增加 `HELPER_DIR="$ROOT_DIR/dev/helper/prepare-inputs"`，6 处调用
  全部改为 `python3 "$HELPER_DIR/<脚本>"`；`extract_vendor.py` 调用保持
  `PYTHONPATH="$ROOT_DIR"`；脚本中已无内嵌 Python heredoc。
- `dev/README.md` 在 `prepare-inputs.sh` 说明中补充 `dev/helper/prepare-inputs/` 辅助脚本
  目录的用途。

#### 验证

- `python3 -m py_compile dev/helper/prepare-inputs/*.py` 通过（编译缓存随后清理）；
  `bash -n dev/prepare-inputs.sh` 通过；`shellcheck -S warning dev/prepare-inputs.sh`
  仅剩改动前已存在的 `FONT_DIR`、`UDFPS_TOP_DIR` 未使用变量警告；
  `git diff --check` 通过；检查确认脚本中无 `<<'PY'` / `<<PY` 内嵌 Python。
- 既有单元测试：`python3 -m unittest discover -s tests` 33 项通过。
- 辅助脚本与集成测试共 14 项全部通过：
  - `image_fs.py`：ext4、erofs、unknown 三种结果；
  - `synth_props.py`：字段筛选、镜像映射、hardware 与 GSI 字段、缺失文件容错；
  - `sanitize_props.py`：文件输入敏感字段清空、普通行保留；`adb` 输入成功与失败码透传；
  - `release_download.py`：精确下载与令牌头、通配 API 下载仅取匹配资产、404、
    API 查询失败、无匹配资产、不安全资产名拒绝、短下载拒绝；
  - `extract_ota_zip.py`：普通文件与权限位恢复、目录项、拒绝 `..` / 绝对路径 /
    符号链接、拒绝空包；
  - `extract_vendor.py`：以模拟 `ota2fastboot` 模块验证传给 `extract_partition`
    的分区名、transfer list、输出路径、level 与 Log 路径；
  - `prepare-inputs.sh` 集成：隔离 PATH 无 `gh` 下通过 `release_download.py` 完成
    `build-inputs` 归档下载；通过 `release_download.py` + `extract_ota_zip.py` 完成
    固件分包下载与解压；`--from-device` 走 `sanitize_props.py`；缺失
    `framework-res.apk` 时走 `image_fs.py`（配合假 `debugfs`）；已有输入 `--check`
    不联网。

### 结论

- `dev/prepare-inputs.sh` 已移除全部内嵌 Python，改为调用 `dev/helper/prepare-inputs/` 下的
  独立脚本；行为、参数与错误信息保持不变，原有测试与集成验证全部通过。

---

## dev 其余脚本 Python 拆分与 common 抽离

日期：2026-12-29 20:06

### 目标

- 对 `dev/` 下其他含内嵌 Python 的 shell 脚本做与 `prepare-inputs.sh` 相同的处理：
  把内嵌 Python 拆为 `dev/helper/<所属脚本>/` 下的独立脚本。
- 将已有独立 Python 文件 `dev/release-archive.py` 迁移到新目录结构。
- 遵循 DRY 原则，把多个 shell 脚本共用的 Python 逻辑抽到 `dev/helper/common/`。
- 保持现有命令、参数、输出与错误行为兼容；不推送远端。

### 现状审计

`dev/` 下除已拆分的 `prepare-inputs.sh` 外，含 Python 的脚本：

- `dev/build-device.sh`：
  - `tool_string()`：`python3 -c` 调用 `shlex.join` 转义工具参数；
  - `find_positional()`：heredoc 读取 `ota2fastboot.cli.make_parser()` 的参数选项，
    跳过选项值后输出第一个位置参数。
- `dev/build-gsi.sh`：
  - 读取 `ota2fastboot` 会消费值的选项列表（heredoc）；
  - `--tool` 参数串拆分（`python3 -c`：`shlex.split` + `expanduser`，错误码 2）。
- `dev/release-sync.sh`：
  - `preview()`：`python3 -c` 调用 `shlex.join` 输出命令预览；
  - 从 `notes.md` 表格提取 `build/input/` 成员摘要（heredoc）；
  - 同步 `notes.md` 中的归档 sha256 行（heredoc）。
- `dev/release-archive.py`：已有独立 Python 归档工具，被 `release-sync.sh` 与
  `prepare-inputs.sh` 共用，也供手动调用。
- `clean.sh`、`generate-keys.sh`、`build-modules.sh` 无内嵌 Python。

重复逻辑：

- `shlex.join` 转义在 `build-device.sh` 与 `release-sync.sh` 重复。
- `ota2fastboot` 参数解析在 `build-device.sh` 与 `build-gsi.sh` 重复。
- `release-archive.py` 被多个 shell 脚本共用。

### 方案

- 目录结构：
  - `dev/helper/common/`：跨脚本共用脚本
    - `shell_join.py`：统一 `shlex.join` 参数转义；
    - `ota2fastboot_cli.py`：共用 `value_options()` 与 `find_positional()`；
    - `release-archive.py`：从 `dev/release-archive.py` 迁移。
  - `dev/helper/build-device/`：
    - `find_positional.py`：薄封装，调用 common 的 `find_positional()` 并附加
      `--tool` / `--skip` / `--gsi-variant` 值选项。
  - `dev/helper/build-gsi/`：
    - `value_options.py`：薄封装，调用 common 的 `value_options()` 逐行输出；
    - `split_tool.py`：拆分 `--tool` 字符串并按原格式输出 NUL 分隔 token。
  - `dev/helper/release-sync/`：
    - `notes_members.py`：从 notes 表格提取成员摘要对；
    - `sync_notes.py`：同步 notes 中归档摘要行（支持 `--write`）。
- shell 脚本：
  - 各脚本定义 `HELPER_DIR` 与 `COMMON_HELPER_DIR`，改为调用对应独立脚本；
  - `prepare-inputs.sh` 与 `release-sync.sh` 的归档工具路径改指
    `dev/helper/common/release-archive.py`；
  - 保持原有输出与错误前缀不变。
- 文档：
  - `dev/README.md` 说明 `dev/helper/<脚本名>/` 与 `dev/helper/common/` 布局，
    更新 `release-archive.py` 路径与示例；
  - `releases/README.md` 更新归档工具命令路径；
  - 新增开发记录并补 `docs/notes/README.md` 索引。
- 不修改历史 `docs/notes/*` 中当时路径记录；不推送。

### TODO

- [x] 写 plan.md 并完成现状审计。
- [x] 创建 `dev/helper/common/` 并迁移 `release-archive.py`。
- [x] 拆分 `build-device.sh`、`build-gsi.sh`、`release-sync.sh` 的内嵌 Python。
- [x] 更新 `prepare-inputs.sh` 的归档工具路径与相关文档。
- [x] 验证：`bash -n`、`shellcheck`、`py_compile`、`git diff --check`；确认 dev/*.sh
      无内嵌 Python；逐脚本单元测试（shell_join、ota2fastboot CLI 选项与位置参数、
      split_tool、notes_members、sync_notes、release-archive 迁移路径）；
      `prepare-inputs.sh --check` 与归档下载集成；`build-gsi.sh --help`；既有 33 项测试。
- [x] 归档开发记录并补索引，清理任务目录。
- [x] 全部验证完成后提交本地（不推送）。

### 实施与验证记录

#### 实施

- 新建 `dev/helper/common/`，迁入 `release-archive.py`，并新增共享的
  `shell_join.py` 与 `ota2fastboot_cli.py`。
- `ota2fastboot_cli.py` 将仓库根目录加入 `sys.path`，避免 `dev/helper/common/`
  与仓库根 `common` 包重名；子脚本通过 `importlib` 按文件路径加载它。
- 新增 `dev/helper/build-device/find_positional.py`、
  `dev/helper/build-gsi/value_options.py`、`dev/helper/build-gsi/split_tool.py`、
  `dev/helper/release-sync/notes_members.py`、`dev/helper/release-sync/sync_notes.py`。
- `dev/build-device.sh`、`dev/build-gsi.sh`、`dev/release-sync.sh` 移除全部内嵌 Python，
  改用对应辅助脚本；`dev/prepare-inputs.sh` 与 `dev/release-sync.sh` 的归档工具路径
  改指 `dev/helper/common/release-archive.py`。
- 同步更新 `dev/README.md` 与 `releases/README.md` 的目录说明与命令示例。
- `dev/` 下 shell 脚本已无 heredoc Python 与 `python3 -c` / `python3 -` 内联代码。

#### 验证

- `bash -n dev/*.sh` 通过。
- `python3 -m py_compile` 覆盖全部 `dev/helper/` 下 Python 文件通过（缓存随后清理）。
- `shellcheck -S warning dev/*.sh` 仅剩 `prepare-inputs.sh` 中与本次无关的既有
  `SC2034` 提示（`FONT_DIR`、`UDFPS_TOP_DIR` 未使用）。
- `git diff --check` 通过。
- 新增 10 项测试通过：`shell_join.py`、`value_options.py` 与 `ota2fastboot` 参数一致、
  `find_positional.py`、`split_tool.py`（含解析错误码 2 与错误前缀）、
  `notes_members.py`、`sync_notes.py`、`release-archive.py` 迁移路径、
  `build-gsi.sh --help` 与 `--tool` 拆分、`build-device.sh --help`、
  `prepare-inputs.sh` 无 `gh` 环境使用迁移后归档工具下载 `build-inputs.tar.gz`。
- `./dev/prepare-inputs.sh --check` 返回 0，现有输入全部 `ok`。
- `./dev/build-device.sh --help` 与 `./dev/build-gsi.sh --help` 返回 0。
- `./dev/release-sync.sh build-inputs` dry-run 正常完成，归档校验与 notes 摘要同步输出正常。
- 既有 `python3 -m unittest discover -s tests` 33 项测试全部通过。

#### 结论

`dev/` 下 shell 脚本的 Python 逻辑已统一迁入 `dev/helper/<所属脚本>/`，跨脚本共用
逻辑集中到 `dev/helper/common/`；脚本参数、输出与错误行为保持不变。本地提交完成，
未推送远端。

---

## build-inputs 原始来源优先与回退

日期：2026-12-29 20:30 ~ 20:53
状态：已实现并验证；未推送远端。

### 目标

将 `dev/prepare-inputs.sh` 的输入获取改为原始源优先、失败回退 `build-inputs` 存档；按评估结论：
- KernelSU、recovery-patch、font-patch 默认原始源优先；
- IMS APK、udfps-fix dex 继续仅从 `build-inputs` 存档获取；
- 字体只下载 `porsche-font-718-*` 包，固定到包含当前字体的版本；
- 本地已有且摘要匹配时不联网；`--force` 重新获取；`--check` 只校验本地；
- 回退顺序：原始源 -> 本地 `releases/build-inputs/assets` -> GitHub `build-inputs` release；
- 保留现有 release 与本地镜像，不删除。

### 固定来源与摘要

- KernelSU：`tiann/KernelSU` release `v3.3.1`
  - `ksuinit-aarch64` sha256 `365c66e5435a9ecdb3dbb23ceda2d9253568defeee3682af95220087094eff5d`
  - `lkm-aarch64-android12-5.10_kernelsu.ko` sha256 `11373ebe84e2ff1848b0e075f6ad325b96f298f19c45db5c180a48119e476256`
- donor TWRP：`lingqiqi5211/twrp_device_xiaomi_taro` release `v20260906`
  - `recovery-taro-20260906.img` sha256 `86b2db6bca32607505a0c60fdb24d00c9ff66fc1337954e4937ade8fc0e24c23`
- 字体：`ayss2188/porsche-font` release `v4.6.0.1`
  - `porsche-font-718-v4.6.0.1.zip` sha256 `35e8dae260c841164635a47ed6cc9a78e4ea7810717d2b6ddd5f9bd8cef89eee`
  - 包内成员 `builtin/none.ttf` 解出后为 `porsche-none.ttf`，63,266,988 B，
    sha256 `e2a3c093b8de331b4a6dd362a129553ab0843413451198f8c97b93d80dc73749`
  - 只下载 718 包，不下载 multi/911/gt3
- IMS APK：仅从 `build-inputs` 存档获取；上游 `https://treble.phh.me/stable/` 是滚动目录
  - `org.codeaurora.ims.apk` sha256 `09a72f205255a5d86b596373a4c85797decad9067beaaf7cee8df1a03d952fe8`
- FingerprintUI dex：仅从 `build-inputs` 存档获取，固件提取作为显式更新路径
  - `fpui-dex-pd2172f-a15.dex` sha256 `80e961cf62ee59ef76c9511db1079d3747bbd5f22302e529c0a678f6d229437a`
- `build-inputs.tar.gz` sha256 `274fc6dd8ea02b8c5ad48d194f907874dc0be62031fd154d37d39142e6a818d3`

### TODO

- [x] 核对 `porsche-font-718-v4.6.0.1.zip` 内 `builtin/none.ttf` 与当前存档一致
- [x] 审计 `prepare-inputs.sh` 与相关文档、测试
- [x] 实现原始源下载、校验、解包与回退逻辑
- [x] 更新 README、`releases/build-inputs/notes.md` 与工具说明
- [x] 增加测试（原始源成功、失败回退、摘要不符回退、超时回退、解包失败回退、--force/--check）
- [x] 运行单测、shell 语法检查、真实/模拟端到端验证
- [x] 本地提交，不推送

### 实施记录

- `dev/prepare-inputs.sh`
  - 新增固定上游变量：KernelSU repo/tag、donor repo/tag、字体 repo/tag/718 包名/zip sha256/成员路径。
  - 新增 `sha256_matches`、`install_verified`（临时文件 + 复核 + 原子替换）、
    `try_upstream_release_asset`、`try_upstream_font`、`local_mirror_member`、
    `stage_from_archive`、`ensure_asset`。
  - `ensure_asset`：已有文件且摘要匹配直接复用、不联网；`--check` 只校验本地；
    `--force` 才强制刷新；上游失败打印 warning 后依次回退本地镜像与
    `build-inputs` release 存档。
  - KernelSU init/LKM、donor TWRP、字体启用上游优先；IMS APK 与 FingerprintUI dex
    不传上游函数，只走存档路径。
  - `release_download` 透传 `gh` 退出码，并用 `timeout "${DOWNLOAD_TIMEOUT:-300}"`
    限制 `gh release download`，超时按上游失败处理并触发回退。
- 新增 `dev/helper/prepare-inputs/extract_zip_member.py`：只解出指定普通文件成员，
  拒绝绝对路径、`..`、空段与目录成员，供字体 718 包解出 `builtin/none.ttf`。
- 新增 `tests/test_prepare_inputs.py`：覆盖上游固定源成功且只下载 718 包、上游失败、
  摘要不符、超时、字体解包失败、本地镜像回退、release 存档回退、存档独占资产不访问
  上游、`--check` 不联网、损坏本地文件重建、`--force` 刷新与失败回退，以及
  `extract_zip_member.py` 正常/缺成员/非法路径。
- 文档同步：`dev/README.md`、`releases/build-inputs/notes.md`、`releases/README.md`、
  `docs/guide/zh/build.md`、`docs/guide/en/build.md`、`tools/font-patch/README.md`、
  `tools/gsi-adapt/README.md`、`tools/recovery-patch/README.md`、
  `tools/boot-patch/README.md`、`modules/kernelsu/pd2172f/udfps/README.md`。
  明确 `releases/build-inputs/assets` 被 git 忽略，新克隆没有该目录时直接回退
  GitHub release 存档。

### 验证记录

- `python3 -m unittest discover -s tests`：47 项全部通过（新增 14 项）。
- `bash -n dev/prepare-inputs.sh` 通过；`python3 -m py_compile
  dev/helper/prepare-inputs/extract_zip_member.py` 通过。
- `./dev/prepare-inputs.sh --force` 真实运行：字体从 `ayss2188/porsche-font@v4.6.0.1`
  的 718 包解出 `builtin/none.ttf`，KernelSU 两个资产与 donor TWRP 均从固定上游
  release 下载并通过固定 sha256；IMS APK 与 FingerprintUI dex 从本地镜像读取并校验。
- `./dev/prepare-inputs.sh --check` 返回 0，现有输入全部 `ok`。
- `git diff --check` 通过。

### 结论

`build-inputs` 相关输入已改为原始固定源优先，失败自动回退本地镜像与 release 存档；
字体只下载并解包 718 包；IMS 与 fpui 保持存档路径。本地提交完成，未推送远端。
