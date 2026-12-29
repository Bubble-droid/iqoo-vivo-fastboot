# prepare-inputs 内嵌 Python 拆分到子目录

日期：2026-12-29

## 目标

- 将 `dev/prepare-inputs.sh` 中所有内嵌 heredoc Python 脚本拆成独立文件，统一放在
  `dev/` 下的子目录 `dev/helper/prepare-inputs/` 中。
- 保持脚本行为、参数、输出、错误信息与退出码不变；不引入新的第三方依赖。

## 现状审计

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

## 方案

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

## TODO

- [x] 写 plan.md 并完成现状审计。
- [x] 创建 `dev/helper/prepare-inputs/` 下 6 个独立脚本并替换 shell 中内嵌 heredoc。
- [x] 更新 `dev/README.md`。
- [x] 验证：`bash -n`、`shellcheck`、`git diff --check`；确认 `prepare-inputs.sh`
      不再包含内嵌 Python heredoc；逐脚本单元测试（文件系统探测、属性合成/脱敏、
      release 下载精确/通配/错误路径、OTA zip 解压与拒绝不安全成员、vendor 组装参数）；
      复用隔离环境跑 `prepare-inputs.sh` 无 `gh` 归档下载与 `--check`；既有 33 项单元测试。
- [x] 归档开发记录到 `docs/notes/prepare-inputs-python/notes.md`，补索引，清理任务目录。
- [x] 所有验证完成后整理单一提交并推送。

## 实施与验证记录

### 实施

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

### 验证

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

## 结论

- `dev/prepare-inputs.sh` 已移除全部内嵌 Python，改为调用 `dev/helper/prepare-inputs/` 下的
  独立脚本；行为、参数与错误信息保持不变，原有测试与集成验证全部通过。
