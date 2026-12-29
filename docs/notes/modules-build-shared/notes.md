# 模块构建脚本公共化与去重

日期：2026-12-29 16:31

## 目标

- 消除各模块目录 `build.sh` 中重复的构建逻辑：4 个 Xposed 模块（battery、brightness、doze、shade）脚本几乎逐行相同；2 个 KernelSU 模块（display-color、udfps）在暂存、渲染 `module.prop`、版本解析、zip 打包与输出路径上重复。
- 保留现有用法与产物：`modules/<class>/<model>/<feature>/build.sh [--no-zip]` 可直接调用，`dev/build-modules.sh` 继续按 `build.sh` 扫描，产物路径与文件名不变。
- 保持产物内容与行为不变（APK 包名、入口类、label、description、scope、权限、签名机制；KernelSU zip 成员与路径）。

## 审计结论

- Xposed 4 个 `build.sh` 均约 145 行，重复执行：`module.prop` 渲染、版本读取、keystore / stubs / framework-res 检查、仅编译 hook（排除 libxposed stubs）、d8、Xposed metadata（`java_init.list` / `module.prop` / `scope.list`）、`aapt2` 生成带 description 的 manifest、拼包、`apksigner` 签名与复制到 `build/out/modules/xposed/`。
- 各 Xposed 模块差异：
  - battery：hook `BatteryFix`，APK label `PD2172F Battery Fix`，scope `system`。
  - brightness：hook `BrightnessFix`，APK label `PD2172F Brightness Fix`，scope `system`。
  - doze：hook `DozeFix`，APK label `PD2172F Doze Fix`，scope `com.android.systemui`，另有 `stubs/` 参与 javac 但不进 dex。
  - shade：hook `ShadeFix`，APK label `PD2172F Shade & Launcher Smoothness Fix`，scope `com.android.systemui` 与 `com.android.launcher3`。
  - 四者的 `module.prop` description 均与旧 `strings.xml` 中的 `module_desc` 一致，可由 `module.prop` 作为唯一来源；旧脚本中硬编码的 manifest label 与部分 `module.prop` 的 `name` 不同（battery、brightness），需显式保留原 label。
- KernelSU 2 个 `build.sh` 的重复部分：暂存目录与清理注册、`build_dex_jar`、`--no-zip` 解析、`render_module_prop`、版本读取、输出目录与 zip 命名、固定打包 `module.prop` / `service.sh` / `README.md` 与额外 dex、安装提示。各自独有部分：display-color 编译 `DisplayColor.java`；udfps 校验并暂存 `build/input/udfps-fix/fpui-dex-pd2172f-a15.dex` 并打包两份 dex。
- 工具链：本机具备 `javac`、`d8`、`aapt2`、`apksigner`，`build/input/gsi-adapt/framework-res.apk`、`build/input/udfps-fix/fpui-dex-pd2172f-a15.dex` 与签名 keystore 齐全，可完整构建 6 个模块做前后对照。

## 方案

- 在 `modules/common/build-lib.sh` 新增两个共享构建函数，沿用既有 helper（`module_cleanup_add`、`build_dex_jar`、`render_module_prop`、`pack_module_zip`、`apksigner_sign`、`module_die`）：
  - `build_xposed_module <module-dir> <entry-class> <label> <scope>...`：完成 Xposed APK 从编译到签名输出的全部流程；feature 取模块目录名，包名用 `xposed_package`，产物前缀用 `MODEL_SEGMENT`；自动把 `stubs/` 下 Java 源作为编译期 stub 加入 javac 但不 dex；manifest 的 label 用传入值，description 从渲染后的 `module.prop` 读取并做 XML 转义。
  - `package_kernelsu_module <module-dir> <stage-dir> <out-dir> [--no-zip] [rel=>src...]`：解析 `--no-zip`、渲染 `module.prop`、读取版本、按 `<model>-<feature>-<version>.zip` 打包固定文件与额外文件、输出安装提示。
- 各模块 `build.sh` 缩减为薄封装，只声明模块特有参数与输入：
  - Xposed：source 公共库后调用 `build_xposed_module "$HERE" <EntryClass> <label> <scope...>`。
  - KernelSU：保留各自独有的暂存逻辑，调用 `package_kernelsu_module` 完成打包。
- 更新 `modules/common/build-lib.sh` 头部说明与 `modules/README.md`，说明共享构建职责与模块脚本的定位；不改各模块 README 中的调用方式。
- 不引入新的构建入口或 per-module 配置格式，不改变目录布局，不碰模块运行时逻辑与设备。

## 待办

- [x] 重构前用当前脚本完整构建一次 6 个模块，并快照产物到任务临时目录 `tmp/before/`，记录校验基线。
- [x] 在 `modules/common/build-lib.sh` 实现 `build_xposed_module` 与 `package_kernelsu_module`。
- [x] 将 4 个 Xposed 模块 `build.sh` 改为薄封装，保留各自 entry class、label、scope 与 doze 的 `stubs/` 行为。
- [x] 将 2 个 KernelSU 模块 `build.sh` 改为使用 `package_kernelsu_module`，保留 `--no-zip`、环境变量覆盖与 fpui 输入校验。
- [x] 更新 `modules/README.md` 与 `modules/common/build-lib.sh` 注释。
- [x] 验证：`bash -n` 全部脚本；`./dev/build-modules.sh --dry-run`；`./dev/build-modules.sh` 完整构建；对比重构前后 6 个产物的成员、内容摘要、APK badging / manifest / 签名校验 / dex 类；验证 `--no-zip` 行为；运行 `python3 -m unittest discover -s tests` 等相关测试。
- [x] 归档开发记录到 `docs/notes/modules-build-shared/notes.md` 并追加 `docs/notes/README.md` 索引；清理任务工作目录。
- [x] 所有验证项完成后整理并提交改动（代码、文档、归档记录合并为一个提交）。

## 实施

- `modules/common/build-lib.sh`：
  - 更新顶部说明，列出 `build_xposed_module` / `package_kernelsu_module` 用法与既有底层 helper。
  - 新增 `build_xposed_module`：
    - 参数校验至少一个 scope；要求调用方先 source `naming.sh`（依赖 `xposed_package`、`MODEL_SEGMENT`、`MODULE_AUTHOR`）。
    - 校验 hook 源文件存在且 Java `package` 与 `xposed_package <feature>` 一致；校验 libxposed stubs、`framework-res.apk`、签名 keystore 与 `.pass` 存在。
    - 渲染 `module.prop` 并读取 `version` / `versionCode`；暂存目录为 `$MODULE_TMP_ROOT/$MODEL_SEGMENT-$feature`。
    - javac 编译 hook 与 libxposed stubs，若模块目录有 `stubs/` 则一并作为编译期源加入；dex 仅包含 `${entry_name}*.class`，不打包 stubs。
    - 用 Python 生成 `java_init.list`、`META-INF/xposed/module.prop`（去掉 `versionCode` 后追加 API 元数据）、`scope.list`、`strings.xml`（description 来自 `module.prop` 并做 XML 转义）与 `AndroidManifest.xml.src`（label 为显式参数并做属性转义）。
    - 沿用 `aapt2 compile/link`、Python 拼入 dex 与 metadata、`apksigner_sign` v2/v3 签名与复制到 `build/out/modules/xposed/<model>-<feature>-<version>.apk`。
  - 新增 `package_kernelsu_module`：
    - 解析 `--no-zip` 与 `rel=>src` 额外文件项，未知选项报错；`--no-zip` 直接返回（不渲染 `module.prop`、不打包）。
    - 从 `module.prop` 读取版本并校验非空，调用 `render_module_prop` 生成带 `MODULE_AUTHOR` 的配置。
    - 按 `<out-dir>/<model>-<feature>-<version>.zip` 打包 `module.prop`、`service.sh`、`README.md` 与额外项，输出 KernelSU 安装提示。
- 4 个 Xposed 模块 `build.sh` 缩减为十余行薄封装，只保留 usage 注释、source 公共库与一行 `build_xposed_module` 调用：
  - battery：`BatteryFix "PD2172F Battery Fix" system`
  - brightness：`BrightnessFix "PD2172F Brightness Fix" system`
  - doze：`DozeFix "PD2172F Doze Fix" com.android.systemui`
  - shade：`ShadeFix "PD2172F Shade & Launcher Smoothness Fix" com.android.systemui com.android.launcher3`
- 2 个 KernelSU 模块 `build.sh` 保留各自输入/暂存逻辑，改为调用 `package_kernelsu_module`；保留 `DISPLAY_COLOR_OUT_DIR` / `UDFPS_OUT_DIR` / `FPUI_NAME` / `FPUI_SRC` 覆盖与 `--no-zip` 用法；修正 udfps 注释中的 `--no-zip` 调用路径。
- `modules/README.md` 说明共享构建实现位于 `common/build-lib.sh`，各模块 `build.sh` 只声明模块特有参数与输入。

## 验证

- 重构前基线：`./dev/build-modules.sh` 完整构建 6 个模块成功，产物快照到任务临时目录 `tmp/before/`。
- 语法与发现：`bash -n` 检查 `modules/common/build-lib.sh`、`modules/common/naming.sh`、`dev/build-modules.sh` 与全部 6 个模块 `build.sh` 通过；`./dev/build-modules.sh --dry-run` 列出与重构前相同的 6 个模块。
- 重构后完整构建：`./dev/build-modules.sh` 6 个模块全部成功，产物路径、文件名与重构前一致：
  - `kernelsu/pd2172f-display-color-1.0.0.zip`
  - `kernelsu/pd2172f-udfps-1.2.0.zip`
  - `xposed/pd2172f-battery-0.1.0.apk`
  - `xposed/pd2172f-brightness-0.7.2.apk`
  - `xposed/pd2172f-doze-0.2.2.apk`
  - `xposed/pd2172f-shade-0.1.0.apk`
- 前后产物语义对比：
  - 4 个 Xposed APK：归档成员列表一致；所有归档成员字节完全一致（含 `classes.dex`、`resources.arsc`、`AndroidManifest.xml`、`META-INF/xposed/*`、`META-INF/*.SF/.RSA/.MF`）；APK 整文件摘要变化仅来自打包/签名元数据差异。`aapt2 dump badging`、`aapt2 dump xmltree --file AndroidManifest.xml`、`aapt2 dump resources` 中资源/字符串对比均无差异；`apksigner verify` 均通过 v2/v3 校验。
  - 2 个 KernelSU zip：成员列表与顺序一致（display-color：`module.prop`、`service.sh`、`README.md`、`dex/displaycolor.jar`；udfps：再加 `dex/fpui.dex`）；`module.prop`、`service.sh`、`README.md`、`dex/fpui.dex` 字节一致；两个 jar 的 zip 元数据时间戳变化，但内部 `classes.dex` 字节完全一致。
  - 对比脚本输出：`semantic comparison vs pre-refactor artifacts: OK`。
- `--no-zip` 验证：分别执行 `modules/kernelsu/pd2172f/display-color/build.sh --no-zip` 与 `modules/kernelsu/pd2172f/udfps/build.sh --no-zip`，均完成 dex 编译与 udfps `fpui.dex` 暂存；`build/out/modules` 前后摘要不变；`build/tmp/modules` 被清理。
- 环境变量覆盖验证：分别用 `DISPLAY_COLOR_OUT_DIR`、`UDFPS_OUT_DIR` 指向任务临时目录构建，两个 zip 按预期生成在自定义目录。
- 顶层单元测试：`python3 -m unittest discover -s tests` 共 33 项通过。
- 格式检查：`git diff --check` 通过；改动保持脚本可执行权限 `0755`。

## 结论与回滚

- 结论：模块公共构建流程统一收敛到 `modules/common/build-lib.sh` 的 `build_xposed_module` 与 `package_kernelsu_module`，模块目录 `build.sh` 仅保留模块特有的 entry class、manifest label、scope 与 KernelSU 输入暂存；调用方式、产物路径、APK 元数据与 KernelSU zip 成员均保持不变。
- 提交内容：`modules/common/build-lib.sh`、6 个模块 `build.sh`、`modules/README.md`、本记录与 `docs/notes/README.md` 索引，合并为一个提交。
- 回滚：还原本次提交即可恢复各模块自包含的 `build.sh` 与旧公共库；模块运行时行为未改，无需设备侧操作。
