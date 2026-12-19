# font-patch 设备来源与紧凑字体模块

日期：2026-12-19
状态：实现、单测与只读真机端到端验证完成。
目标目录：`tools/font-patch/`

## 目标

- 让 `font-patch` 支持 `--from-device [SERIAL]`，只读读取已连接 Android 设备的字体、
  字体配置与 updatable 字体信息，并复用既有 planner / patcher 生成 overrides。
- 通过 `--module-zip FILE` 在设备来源下额外生成 Magisk / KernelSU 通用字体替换模块
  zip；模块按设备真实物理分区布局排列 `system/...`（或顶层 `product/...`、
  `system_ext/...`），不触碰 `/data/fonts`，不包含 `service.sh` 或 Xposed。
- 模块 zip 不再为每个目标字体槽位重复打包字体，只打包：
  - 修补后的字体配置 `*.xml`；
  - 唯一一份修补后的字体文件；
  - 要替换的字体文件清单 `fonts.list`；
  - 共享脚本 `common.sh`、安装脚本 `customize.sh` 与开机脚本 `post-fs-data.sh`；
  - `module.prop` 与 `README.md`。
- 安装时按 `fonts.list` 为所有目标路径创建指向单一字体文件的硬链接。
- 支持简单更换字体：首次安装记录打包字体的 sha256，重启时在模块挂载前比较；
  不一致则按清单重新创建全部硬链接并更新记录。
- `--name-clone` 会为每个目标生成不同 name 表，无法共用单一字体，与
  `--module-zip` 互斥并在打开设备前报错。
- 不写死序列号、机型、路径、大小、分段、摘要或 PostScript 名清单；设备属性与 git
  配置只作探测来源，参数可覆盖。
- overrides 输出保持原有行为（仍生成所有目标字体文件并尽量硬链接）。

## 实现

### 设备来源与 ADB 只读层

- `font_patch/device.py`：
  - `list_adb_devices` / `select_adb_device` 解析 `adb devices -l`，支持显式
    `SERIAL`、`ANDROID_SERIAL` 和单设备自动选择；多设备、离线、未授权分别报错。
  - `AdbClient` 只执行只读命令：`getprop`、`cat`、`readlink`、目录 `stat`、
    `pm path`、`zipinfo -1`、`unzip -p`；不推送、不写设备。
  - 先探测 `id -u`，再尝试 `su -c 'id -u'`；只有非交互返回 0 才用 `su -c` 包装后续
    读取，超时或失败时回退普通 shell。设备没有 root 时仍可读取 shell 可读文件。
  - `DeviceTree` 缓存目录列表、stat 与 readlink，按符号链接解析路径并限制深度；
    `DeviceInfo` 只保存脱敏属性，不包含序列号。
- `sources.py` 的 `Source` 与 `open_device_source()`：要求 `system` 分区，按真实
  物理挂载探测 `/product`、`/system_ext`（顶层真实目录或指向 `/system/product`、
  `/system/system_ext` 的符号链接）；不存在的可选分区跳过。
- `updatable.py`：设备来源下先扫描 `etc/permissions` 找到声明 `UPDATE_FONTS` 的包，
  再通过 `pm path` 定位活动 APK，用设备侧 `zipinfo` / `unzip -p` 只读 `assets/`
  字体资源并收集 PostScript 名，避免整包拉取 APK。

### 已有隐藏映射的幂等处理

- `config.py` 将具名 `family-list` 下不带属性的 `<family>` 中带 `postScriptName` 的
  字体引用标记为 `hidden_mapping`；`plan.py` 在发现槽位和生成决策时跳过它们。
- `apply_patch()` 对已有隐藏映射保留 `postScriptName`、`weight`、`style`，仅在目标
  字体改名时同步文件名；全部 updatable 名已覆盖时不追加隐藏 family，出现新缺失名时
  才按既有逻辑追加带数字后缀的新隐藏 family。

### 模块 zip

- `font_patch/module.py`：
  - `plan_module()` 校验 `--from-device` 来源、模块 id、author、目标路径和条目唯一
    性；id 由 `fontpatch_` 加规范化 `ro.product.device`（回退 model / name）生成，
    可用 `--module-id` 覆盖；author 取 git remote owner，回退 git `user.name`，可用
    `--module-author` 覆盖；禁止 `<owner>` 占位符；版本与 versionCode 取自工具版本。
  - 按设备分区前缀映射逻辑路径：`system/...` -> `system/...`，
    `product/...`（物理 `/system/product`）-> `system/product/...`，
    `system_ext/...` -> `system/system_ext/...`；物理顶层 `/product`、`/system_ext`
    映射为模块顶层 `product/...`、`system_ext/...`。
  - `plan_module()` 生成单一字体计划、`fonts.list`、`common.sh`、`customize.sh`、
    `post-fs-data.sh`、模块 `README.md` 与 `module.prop`；有 `.ttc` wrap 槽位时选择
    face 数最大的 TTC 槽位打包为 `font-patch.ttc`，`--ttc reference` 时打包普通
    sfnt `font-patch.ttf`。
  - 模块脚本不再内嵌于 Python 字符串，模板位于 `tools/font-patch/templates/`：
    `common.sh`、`customize.sh.in`、`post-fs-data.sh.in`；`module.py` 读取模板并替换
    字体文件名、清单名、sha 记录名与共享脚本名。
  - `common.sh` 提供共享函数：`sha256_file()` 优先使用 `sha256sum`，回退
    `/system/bin/sha256sum`；`link_font_targets()` 校验目标路径（拒绝绝对路径、
    `..`、空段、反斜杠），创建目录，删除旧目标并 `ln` 硬链接；`write_sha_record()`
    原子写入 `font.sha256`；`read_sha_record()` 读取基线。
  - `customize.sh` 安装时创建全部硬链接，并把打包字体 sha256 原子写入
    `font.sha256`（不在 zip 内，安装时生成）；`sha256sum` 缺失时只警告并跳过记录。
  - `post-fs-data.sh` 用 `$0` 推导或 `MODDIR` 定位模块目录，比较打包字体与
    `font.sha256`；不一致或记录缺失时重建全部目标硬链接并更新记录；字体、清单或
    共享脚本缺失、哈希不可用时直接退出 0，不阻塞开机。
  - `check_module_target()` 要求 zip 路径在 `--output` 之外、非符号链接、非目录，
    已存在时只有 `--force` 才允许覆盖；`--dry-run` 不写 zip。
  - `write_module()` 校验 overrides 文件与写出报告一致，流式写入 zip（固定时间戳、
    脚本权限 0755、其余 0644），写后核对条目集合、`module.prop` / `README.md` /
    `common.sh` / `customize.sh` / `post-fs-data.sh` / `fonts.list` 字节、文件大小、
    CRC 与摘要，并用同目录临时文件原子替换目标。
- `font_patch/cli.py`：
  - 新增 `--from-device`、`--module-zip`、`--module-id`、`--module-author`，校验
    来源互斥、依赖关系、报告与模块路径冲突；`--module-zip` 与 `--name-clone` 在打开
    设备前互斥报错；dry-run 与计划文本输出单一字体、目标数与模块文件数。
  - JSON 报告增加 `source.device` 与 `module` 字段；`--json` 模式下日志改走 stderr，
    保证 stdout 为纯 JSON。
- 文档同步更新 `tools/font-patch/README.md` 与模块内 README；目录页只保留入口与
  用途，不展开模块细节。

## 可行性评估

- **启动脚本时机**：Magisk 在 `post-fs-data` 阶段先执行模块 `post-fs-data.sh`，再
  magic mount 模块文件；KernelSU 的 `post-fs-data` 顺序是常规模块
  `post-fs-data.sh` 在 `metamount.sh` 挂载所有模块之前。因此在该脚本中重建模块
  目录内的硬链接，后续挂载会使用新字体，且避免在模块已挂载后改文件。
- **哈希成本与可用性**：只读探测设备存在 `/system/bin/sha256sum`；对设备上约
  63 MB 的字体计算一次约几十毫秒。`post-fs-data.sh` 只在开机时哈希一份字体，
  sha256 与记录一致时直接退出；不一致才重建 23 个硬链接，开销可接受。
- **容错**：脚本找不到 `sha256sum`、字体、清单或共享脚本时直接退出 0，不阻塞
  开机；硬链接失败不更新记录，下次开机重试。安装脚本在 `sha256sum` 缺失时只警告
  并跳过记录，首次开机仍可补建记录。
- **边界**：`/data` 文件系统需支持硬链接；替换字体需与原字体格式 / TTC face 数
  兼容（配置中保留 `index` 时单 face 字体会导致多 face 槽位异常）；不提供运行期
  UI 或 `service.sh`；替换字体的实际开机挂载效果需用户安装模块后确认。

## 验证

### 单测

- 新增 `tools/font-patch/tests/test_device_module.py`，覆盖：
  - 设备属性解析、设备选择（显式 serial / `ANDROID_SERIAL` / 多设备 / 离线 / 无设备）；
  - root 探测成功、失败与超时回退；只读错误映射与符号链接循环拒绝；
  - `DeviceTree` 缓存与符号链接解析；设备分区物理前缀探测；
  - 设备侧 `pm path` + APK 字体资源探测与缺失 APK 警告；
  - 已有隐藏映射识别、改名跟随、重复修补幂等与后缀新 family；
  - 模块元数据 / 路径映射 / id 与 author 派生、非法输入、zip 结构 / CRC / 哈希 /
    覆盖策略、overrides 被篡改检测；
  - 单字体模块 zip、`common.sh` / `customize.sh` / `post-fs-data.sh` 模板渲染与
    脚本权限、`fonts.list` 与安装时硬链接模拟、`font.sha256` 记录与
    `post-fs-data.sh` 开机校验/换字体重建硬链接模拟；
  - `--ttc reference` 只打包一份普通 sfnt；`--name-clone` 与 `--module-zip` 在设备
    打开前互斥报错；
  - CLI 互斥与依赖校验、dry-run 不写 overrides / zip、JSON 与报告不含序列号。
- `test_font_patch.py` 保持原有测试；font-patch 测试共 93 项通过。
- 仓库其他测试：根 `tests/` 33 项、`tools/gsi-adapt/tests` 62 项、
  `tools/boot-patch/tests` 16 项、`tools/ota-sync/tests` 35 项、
  `tools/recovery-patch/tests` 17 项均通过。

### 真机只读端到端

- 对已连接设备执行只读 `--dry-run --json --report`：设备识别为 I2022 (2022)，
  Android 17 (SDK 37)，物理分区映射为 `system=system`、
  `product=system/product`、`system_ext=system/system_ext`；357 个槽位中选中 23 个、
  保护 6 个；3 个字体配置解析正常；探测到 13 个 updatable PostScript 名。
- 设备已有隐藏映射被识别为 11 个引用，其余 updatable 名已在其他生效配置中出现，
  因此未追加新的隐藏 family；dry-run 未写 overrides 或 zip。
- 执行完整本地生成（输出位于任务临时目录，验证后清理）：
  - overrides 共 26 个文件（23 个字体 + 3 个 XML），唯一内容 120.8 MiB、表观
    1.4 GiB、21 个硬链接；顶层只有 `product/` 与 `system/`。
  - 模块 zip 共 10 个条目（`module.prop`、`README.md`、`common.sh`、
    `customize.sh`、`post-fs-data.sh`、`fonts.list`、`font-patch.ttc`、3 个 XML），
    27,439,538 字节；仅一份字体文件 `font-patch.ttc`（63,324,620 字节、4 faces、
    `head.fontRevision=0x7FFFFFFF`）；`fonts.list` 23 行；`module.prop` 为
    `id=fontpatch_2022`、`name=Font Patch: 保时捷 (I2022)`、`version=0.1.0`、
    `versionCode=100`、`author=Bubble-droid`；11 个已有隐藏映射完整保留。
  - zip `testzip()` 通过，报告中的每个条目 sha256 与 zip 一致，脚本权限均为
    `0755`；报告与 zip 中均不含设备序列号，不含 `service.sh`。
  - 本地解压模块并模拟安装：`customize.sh` 加载 `common.sh`，创建 23 个硬链接并
    写入正确 `font.sha256`；`post-fs-data.sh` 在字体未变时保持硬链接不动；用新字体
    替换 `font-patch.ttc` 并删除一个目标后，脚本重建全部 23 个目标硬链接到新
    inode / 新内容并更新 `font.sha256`。
  - 设备侧仅执行只读命令；未安装模块、未重启、未刷机、未修改设备或
    `/data/fonts`。
- 设备上 `fonts.xml` 原有两条缺失字体引用（`NotoSerifKhmer-Regular.otf`、
  `NotoColorEmojiLegacy.ttf`）按既有行为产生警告，不影响生成。

## 结论与边界

- 设备来源与模块 zip 已实现并完成单测与只读真机验证；早期按槽位打包的模块约
  602 MiB，紧凑模块降至约 27 MiB，压缩体积主要由一份字体决定，不随槽位数线性
  增长；overrides 仍保留所有目标字体文件并尽量硬链接。
- 模块脚本模板位于 `tools/font-patch/templates/`，共享逻辑集中在 `common.sh`，
  模块 zip 内的两个入口脚本只负责安装时硬链接/记录与开机校验/重建。
- 开机校验与换字体依赖 Magisk / KernelSU 的 `post-fs-data.sh` 执行时机、设备
  `sha256sum` 与 `/data` 硬链接支持；脚本失败时退出 0，不影响开机。
- 替换字体需保持与原生成字体兼容的格式和 face 数；换 ROM、重新分区或 GMS 字体
  更新后仍需重新连接设备生成模块。
- 范围边界：不安装模块、不重启、不刷机、不修改设备或 `/data/fonts`；模块挂载与
  字体生效由 Magisk / KernelSU 在用户安装后负责。
