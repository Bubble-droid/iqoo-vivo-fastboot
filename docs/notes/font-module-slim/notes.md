# font-patch 紧凑模块与开机字体更换

日期：2026-12-19
状态：实现、单测与只读真机端到端验证完成。
目标目录：`tools/font-patch/`

## 目标

- 模块 zip 不再为每个目标字体槽位重复打包字体，只打包：
  - 修补后的字体配置 `*.xml`；
  - 唯一一份修补后的字体文件；
  - 要替换的字体文件清单 `fonts.list`；
  - 安装时创建硬链接的 `customize.sh`；
  - 开机校验的 `post-fs-data.sh`、`module.prop` 与 `README.md`。
- 安装时按 `fonts.list` 为所有目标路径创建指向单一字体文件的硬链接。
- 支持简单更换字体：首次安装记录打包字体的 sha256，重启时在模块挂载前比较；
  不一致则按清单重新创建全部硬链接并更新记录。
- `--name-clone` 会为每个目标生成不同 name 表，无法共用单一字体，与
  `--module-zip` 互斥并在打开设备前报错。
- overrides 输出保持原有行为（仍生成所有目标字体文件并尽量硬链接）。

## 可行性评估

- **启动脚本时机**：Magisk 在 `post-fs-data` 阶段先执行模块 `post-fs-data.sh`，再
  magic mount 模块文件；KernelSU 的 `post-fs-data` 顺序是常规模块
  `post-fs-data.sh` 在 `metamount.sh` 挂载所有模块之前。因此在该脚本中重建模块
  目录内的硬链接，后续挂载会使用新字体，且避免在模块已挂载后改文件。
- **哈希成本与可用性**：只读探测设备存在 `/system/bin/sha256sum`；对设备上约
  63 MB 的字体计算一次约几十毫秒。`post-fs-data.sh` 只在开机时哈希一份字体，
  sha256 与记录一致时直接退出；不一致才重建 23 个硬链接，开销可接受。
- **容错**：脚本找不到 `sha256sum`、字体或清单时直接退出 0，不阻塞开机；硬链接
  失败不更新记录，下次开机重试。安装脚本在 `sha256sum` 缺失时只警告并跳过记录，
  首次开机仍可补建记录。
- **边界**：`/data` 文件系统需支持硬链接；替换字体需与原字体格式 / TTC face 数
  兼容（配置中保留 `index` 时单 face 字体会导致多 face 槽位异常）；不提供运行期
  UI 或 `service.sh`；替换字体的实际开机挂载效果需用户安装模块后确认。

## 实现

- `font_patch/module.py`：
  - `plan_module()` 生成单一字体计划、`fonts.list`、`customize.sh`、
    `post-fs-data.sh`、模块 `README.md` 与 `module.prop`；按物理分区前缀映射配置
    路径与目标字体路径。
  - `customize.sh` 与 `post-fs-data.sh` 共享 shell helper：`sha256_file()` 优先
    使用 `sha256sum`，回退 `/system/bin/sha256sum`；`link_font_targets()` 校验
    目标路径（拒绝绝对路径、`..`、空段、反斜杠），创建目录，删除旧目标并
    `ln` 硬链接。
  - `customize.sh` 安装时创建全部硬链接，并把打包字体 sha256 原子写入
    `font.sha256`（不在 zip 内，安装时生成）。
  - `post-fs-data.sh` 用 `$0` 推导或 `MODDIR` 定位模块目录，比较打包字体与
    `font.sha256`；不一致或记录缺失时重建全部目标硬链接并更新记录。
  - 模块 zip 仍做条目集合、CRC、生成文件字节与摘要自检，脚本条目权限 `0755`，
    zip 文件 `0644` 且临时文件原子替换；`write_module()` 仍核对 overrides 报告。
- `font_patch/cli.py`：
  - `--module-zip` 与 `--name-clone` 在打开设备前互斥报错；dry-run 与计划文本输出
    单一字体、目标数与模块文件数。
  - `--json` 报告的 `module` 字段包含 `font`、`targets`、生成文件摘要等。
- 文档同步更新 `tools/font-patch/README.md` 与模块内 README；目录页只保留入口与
  用途，不展开模块细节。

## 验证

### 单测

- `tools/font-patch/tests/test_device_module.py` 新增 / 更新：
  - 模块计划与 zip 只含一份字体、`fonts.list`、`customize.sh`、
    `post-fs-data.sh` 与修补后的 XML；脚本权限与 CRC / 摘要自检。
  - 本地用 `sh` 模拟 `customize.sh` 创建全部目标硬链接并记录 `font.sha256`；
    模拟 `post-fs-data.sh` 在 sha256 一致时不动作、替换字体文件并删除一个目标后
    重建全部硬链接并更新记录。
  - `--ttc reference` 只打包一份普通 sfnt；`--name-clone` 与 `--module-zip`
    在设备打开前互斥报错。
- font-patch 测试共 93 项通过。
- 仓库其他测试：根 `tests/` 33 项、`tools/gsi-adapt/tests` 62 项、
  `tools/boot-patch/tests` 16 项、`tools/ota-sync/tests` 35 项、
  `tools/recovery-patch/tests` 17 项均通过。

### 真机只读端到端

- 对已连接设备执行只读 `--from-device` 完整本地生成（输出位于任务临时目录，验证
  后清理）：设备物理分区映射为 `system=system`、`product=system/product`、
  `system_ext=system/system_ext`；357 个槽位中选中 23 个、保护 6 个；13 个
  updatable 名已全部由现有隐藏映射覆盖，未重复追加。
- overrides 共 26 个文件（23 个字体 + 3 个 XML），唯一内容 120.8 MiB、表观
  1.4 GiB、21 个硬链接。
- 模块 zip 共 9 个条目（`module.prop`、`README.md`、`customize.sh`、
  `post-fs-data.sh`、`fonts.list`、`font-patch.ttc`、3 个 XML），
  27,439,509 字节；仅一份字体文件 `font-patch.ttc`（63,324,620 字节、4 faces、
  `head.fontRevision=0x7FFFFFFF`）；`fonts.list` 23 行；`module.prop` 为
  `id=fontpatch_2022`、`name=Font Patch: 保时捷 (I2022)`、`version=0.1.0`、
  `versionCode=100`、`author=Bubble-droid`；11 个已有隐藏映射完整保留。
- zip `testzip()` 通过，报告中的每个条目 sha256 与 zip 一致，脚本权限均为
  `0755`；报告与 zip 中均不含设备序列号，不含 `service.sh`。
- 本地解压模块并模拟安装：`customize.sh` 创建 23 个硬链接并写入正确
  `font.sha256`；`post-fs-data.sh` 在字体未变时保持硬链接不动；用新字体替换
  `font-patch.ttc` 并删除一个目标后，脚本重建全部 23 个目标硬链接到新 inode /
  新内容并更新 `font.sha256`。
- 设备侧仅执行只读命令；未安装模块、未重启、未刷机、未修改设备或
  `/data/fonts`。

## 结论与边界

- 模块 zip 从约 602 MiB 降至约 27 MiB，压缩体积主要由一份字体决定，不随槽位数
  线性增长；overrides 仍保留所有目标字体文件并尽量硬链接。
- 开机校验与换字体依赖 Magisk / KernelSU 的 `post-fs-data.sh` 执行时机、设备
  `sha256sum` 与 `/data` 硬链接支持；脚本失败时退出 0，不影响开机。
- 替换字体需保持与原生成字体兼容的格式和 face 数；换 ROM、重新分区或 GMS 字体
  更新后仍需重新连接设备生成模块。
