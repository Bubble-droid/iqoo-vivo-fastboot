# 模块构建脚本公共化与去重

日期：2026-12-29 16:31 ~ 2026-12-31 19:31

本文包含同任务线的两个阶段：2026-12-29 模块构建脚本公共化与 2026-12-31 KernelSU service.sh 模板化，按原始时间线排列。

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

---

## KernelSU service.sh 模板化与 flashlight 补齐

日期：2026-12-31 18:35 ~ 19:31

状态：已完成（开始 2026-12-31 18:35 UTC+8；本地实现与验证完成 18:42 UTC+8；实机验证 19:15 ~ 19:20 UTC+8 完成；用户于 19:31 UTC+8 文字确认完工）

### 目标与边界

- 将三个 KernelSU 模块（display-color、flashlight、udfps）的重复 `service.sh` 抽成 `modules/common/templates/kernelsu-service.sh.in`，构建时按模块配置渲染并打包进 zip。
- `flashlight` 补齐其余两个模块已有的日志轮转、`crash.log` 4 KiB 上限、`daemon.crashes` 重启计数和模块描述状态详情。
- 三个模块统一带 `flock` 单实例启动包装。
- 资产/模块 `module.prop` 不保留运行时状态；清理 `flashlight/module.prop` 的 `[starting]` 残留。
- 顺带修复 `FlashlightBridge` 写 sysfs 失败仍更新状态导致不重试的问题。
- 不修改转换器、不刷设备；改动完成后做本地构建与脚本/zip 检查，实机结果由用户确认。

### 初始发现

- `display-color/service.sh`（108 行）与 `udfps/service.sh`（158 行）具备完整 supervisor/status/log/crash 逻辑；`flashlight/service.sh`（81 行）只有基础 supervisor/status，且没有日志轮转、crash 计数、crash.log 截断和退出原因展示。
- 仅 `flashlight` 有 KernelSU busybox `flock` 单实例包装；另外两个没有。
- `udfps` 特有两处：等待 `/dev/input/event4`、启动/退出恢复 `/sys/class/vts/vivo_ts/status/lcd_on=1` 与 `gesture=0`。
- 三个模块都重复了 `MODDIR`/PID/LOG 变量、`DESC_BASE`/`set_description`、dex 检查、`daemon_running`、supervisor 重启、状态轮询和日志截断。
- `modules/kernelsu/pd2172f/flashlight/module.prop` 的描述当前为 `[starting] ...`，属于运行时状态残留。
- 构建入口：`modules/common/build-lib.sh` 的 `package_kernelsu_module` 目前直接打包模块目录下的 `service.sh`。`dev/build-modules.sh` 扫描并执行各模块 `build.sh`。

### 初始计划

1. 新增 `modules/common/templates/kernelsu-service.sh.in`，覆盖共同逻辑；用占位符注入 daemon 类、dex 文件列表、日志上限、可选等待节点/恢复节点。
2. 新增渲染实现（构建库/辅助脚本均可），在各 KernelSU 模块 `build.sh` 中按模块声明配置并生成 `$STAGE_DIR/service.sh`。
3. 修改 `package_kernelsu_module` 打包生成的 `service.sh`；删除三个模块源码目录下的 `service.sh`。
4. 清理 `flashlight/module.prop` 运行时状态；修复 `FlashlightBridge` 写失败不重试问题。
5. 更新模块 README、`modules/README.md`、构建说明中受影响的安装/模板描述。
6. 本地验证：渲染结果语法检查、三个模块构建、zip 成员与生成脚本核对、相关 Python 单元测试；必要时补充渲染测试。
7. 更新 worklog 并等待用户确认后再提交；大任务归档规则待完工时处理。

### 实施进展

- 新增 `modules/common/templates/kernelsu-service.sh.in`：统一模板包含 `flock` 单实例包装、状态描述写入、dex/classpath 校验、可选等待节点、可选启动/退出恢复节点、supervisor 重启与崩溃记录（`crash.log` 保留最新 4096 字节、`daemon.crashes` 计数）、状态轮询和 `LOG_MAX_KB` 日志轮转。
- 新增 `modules/common/render_service.py` 与 `modules/common/build-lib.sh` 的 `render_kernelsu_service`：校验参数并渲染 `service.sh`（`0755`），校验模块内相对文件路径、等待节点和恢复路径，拒绝未替换占位符。
- `package_kernelsu_module` 改为从暂存目录打包 `service.sh`，未先渲染时明确报错；模块源码目录不再保存 `service.sh`。
- 三个模块 `build.sh` 声明各自差异：
  - display-color：`DisplayColor`，`dex/displaycolor.jar`，默认 256 KiB。
  - flashlight：`FlashlightBridge`，`dex/flashlight.jar`，默认 256 KiB。
  - udfps：`AutoEnroll`，`dex/autoenroll.jar` 与 `dex/fpui.dex`，1024 KiB，等待 `/dev/input/event4` 60 秒，启动/退出按顺序恢复 `lcd_on=1`、`gesture=0`。
- 删除三个模块目录下的旧 `service.sh`；生成结果统一获得单实例保护、日志轮转、崩溃记录与状态展示，flashlight 补齐原先缺少的日志/崩溃/状态能力，display-color 与 udfps 补齐 `flock` 保护。
- 清理 `flashlight/module.prop` 的 `[starting]` 运行时前缀；`module.prop` 源文件只保留静态描述。
- `FlashlightBridge` 的 `write()`/`clearNode()` 改为返回写入与恢复是否成功；只有所有节点写入成功才更新 `lastOn`/`lastLevel`，失败时下一轮轮询自动重试。
- 更新 `modules/README.md`、`flashlight/README.md`、`display-color/README.md`、`udfps/README.md`（移除已失效的“复制模块目录手动安装”，补充模板生成与 flashlight 状态/日志说明）。
- 新增 `tests/test_module_service.py`，覆盖通用渲染、udfps 选项顺序及非法路径/缺少等待节点的参数拒绝。

### 验证结果

- `python3 -m unittest discover -s tests -p 'test_*.py'`：69 项全部通过（含新增 `tests/test_module_service.py` 3 项）。
- `./dev/build-modules.sh`：全部模块构建成功；三个 KernelSU zip 均已重新生成，zip 内 `service.sh` 权限 `0755`，`module.prop` 无运行时前缀，成员与旧布局一致。
- 生成脚本通过 `sh -n`；`shellcheck -s sh -S warning` 仅有单文件 `for` 循环（SC2043）与等待计数变量未使用（SC2034）的良性提示。
- 本地模拟（临时副本替换设备路径并加速 sleep，非实机）：启动时旧 `daemon.log` 转存 `daemon.log.1`；首次 daemon 退出码 7 写入 `crash.log` 且 `daemon.crashes=1`，状态显示 `stopped, <时间> exit=7`；重复执行不增加 supervisor 实例；清理后无残留进程。
- `git diff --check` 通过。

### 结论与待确认

- 实现与本地构建/单测验证完成；未在真机安装运行，模块开机启动、busybox `flock`、状态刷新与 flashlight 实际 sysfs 重试均未实机验证。
- 设备行为需用户刷入新 zip 后确认；按约定在用户明确确认完工前不提交、不归档。
- 待用户确认后计划归档到 `docs/records/kernelsu-service-template/record.md`（或按任务线归并），补 `docs/records/README.md` 索引，再提交为一个原子提交。

### 实机验证进展

- 设备连接正常：`adb devices -l` 显示 `I2022`（PD2172F，Android 17 / SDK 37）。
- 刷入前只读基线：
  - KernelSU `ksud 3.3.1 (uapi: 5)`，`/data/adb/ksu/bin/busybox` 支持 `flock [-sxun] FD | { FILE [-c] PROG ARGS }`。
  - 三个旧模块均启用并在运行：DisplayColor PID 3282、AutoEnroll PID 3294、FlashlightBridge PID 3313（无 `0` 参数）。
  - 旧 `service.sh` 摘要：display-color `61b4688a...`（3045 B）、flashlight `c92f283d...`（2252 B）、udfps `ffe086f9...`（5854 B）。
  - 旧模块 `module.prop` 均已带 `[running, PID N]` 运行时前缀；旧日志分别为 232 B、4330 B、40277 B，flashlight 无 `daemon.log.1`/`daemon.crashes`/`crash.log`。
  - 待刷入新 zip 的生成 `service.sh` 摘要：display-color `cf7de6e2...`、flashlight `bf62cbb4...`、udfps `b6725f84...`。

### 实机验证结果

- 安装与重启：
  - 用 `ksud module install` 安装三个新 zip（进入 `/data/adb/modules_update/` 后重启生效），重启后 3 个 `service.sh` 的 sha256 与本地构建产物完全一致（`cf7de6e2...` / `bf62cbb4...` / `b6725f84...`）。
  - 模块列表与运行时 `module.prop` 均正常：`[running, PID 3330]`（display-color）、`[running, PID 3329]`（flashlight）、`[running, PID 3348]`（udfps）。
  - `app_process` 进程各 1 个：DisplayColor、FlashlightBridge（已带 `0` 参数）、AutoEnroll；`daemon.crashes` 均为 `0`。
- 单实例与日志：
  - 三个模块重启后均生成 `daemon.lock`，`busybox flock -n daemon.lock true` 返回 `rc=1`（锁被占用）。
  - 手动再次执行三个模块的 `service.sh` 均返回 0，随后 PID、`daemon.log` 字节数、`module.prop` 描述、进程数均未变化，未出现双 daemon。
  - 第二次重启后三个模块上一轮 `daemon.log` 均转存为 `daemon.log.1`，新 `daemon.log` 从启动日志重新开始；旧 `.1` 内容保留。
- 各模块功能：
  - display-color：日志显示 `initial display_color_mode=0 -> iris mode=4`，实读 `irisConfig -get 516 1 0` 为 `get 4 4 result: 0`，与设置值一致。
  - flashlight：
    - 设置 `flashlight_brightness=0.4`、`flashlight_enabled=1` 后 `torch_0=200`、`switch_0=1`，日志 `on level=4/10 -> 200`；关闭后两者归 `0`，active trigger 仍为 `torch0_trigger` / `switch0_trigger`；测试后已恢复原设置（enabled=0、brightness=1.0）。
    - 手动 kill daemon（PID 3297）触发崩溃处理：supervisor 记录 `crash.log`（`exit=143`）并重启为新 PID 12213，`daemon.crashes=1`；状态先显示 `[stopped, 2026-12-31 19:17:49 exit=143]`，轮询后显示 `[running, PID 12213, restarted x1]`。第二次重启后计数清零，`crash.log` 保留本次测试记录。
  - udfps：日志有 `GESTURE normal (startup): lcd_on=1 gesture=0`、`LISTENING forever...`，节点实读 `lcd_on=1`、`gesture=0`（dpms=On）；测试过程中有实际触摸事件成功转发 32534。
- 设备侧临时文件 `/data/local/tmp/pd2172f-*.zip` 已删除。

### 完工确认

- 此前“未实机验证”的状态已由后续实机验证结果取代；最终结论：本地构建、单元测试、三个模块实机刷入运行与关键行为验证全部通过。
- 2026-12-31 19:31 UTC+8 用户文字确认完工。
- 归档合并到 `docs/records/modules-build-shared/record.md`（同任务线续作，更新累计日期区间），更新 `docs/records/README.md` 中该任务累计日期；不新建任务线索引行。
- 改动、归档记录与索引合并为一个原子提交；提交后删除任务工作目录。

### TODO

- [x] 新增共享 service 模板与渲染逻辑
- [x] 修改三个 KernelSU 模块 build.sh 并移除源码 service.sh
- [x] 修复 flashlight 日志/崩溃/状态及 module.prop 残留
- [x] 修复 FlashlightBridge 写 sysfs 失败重试
- [x] 更新相关 README 与构建文档
- [x] 本地构建、语法与产物验证
- [x] 更新 worklog
- [x] 刷入三个模块并完成实机验证
- [x] 用户确认完工
- [x] 归档到任务记录并更新索引
- [x] 清理任务工作目录
- [x] 合并为单个提交
