# 固件分包发布与 GSI 可选获取

日期：2026-12-29

## 目标

- 为 PD2172F A15 原厂完整 OTA 固件 `PD2172F_EX_A_15.3.19.0.W30.V000L1-update-full.zip`
  单独新建 release，按 1024 MiB 切分为多个资产上传，不混入 `build-inputs`。
- 让 `dev/prepare-inputs.sh` 支持可选的固件拉取与 crDroid GSI 拉取，并在下载、
  合并、解压各阶段校验摘要。
- 所有引用默认 crDroid GSI 文件的脚本支持选择 GSI 变体（GAPPS / VANILLA），
  默认行为与既有环境变量覆盖保持兼容。

## 审计结论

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

## 方案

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

## 实施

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

## 验证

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

## 结论与回滚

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
