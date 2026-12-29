# dev 其余脚本 Python 拆分与 common 抽离

日期：2026-12-29

## 目标

- 对 `dev/` 下其他含内嵌 Python 的 shell 脚本做与 `prepare-inputs.sh` 相同的处理：
  把内嵌 Python 拆为 `dev/helper/<所属脚本>/` 下的独立脚本。
- 将已有独立 Python 文件 `dev/release-archive.py` 迁移到新目录结构。
- 遵循 DRY 原则，把多个 shell 脚本共用的 Python 逻辑抽到 `dev/helper/common/`。
- 保持现有命令、参数、输出与错误行为兼容；不推送远端。

## 现状审计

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

## 方案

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

## TODO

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

## 实施与验证记录

### 实施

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

### 验证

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

### 结论

`dev/` 下 shell 脚本的 Python 逻辑已统一迁入 `dev/helper/<所属脚本>/`，跨脚本共用
逻辑集中到 `dev/helper/common/`；脚本参数、输出与错误行为保持不变。本地提交完成，
未推送远端。
