# font-patch 设备来源与 Magisk / KernelSU 字体模块

> 后续任务已改为紧凑模块（单字体 + 安装时硬链接 + 开机校验换字体），见
> [font-patch 紧凑模块与开机字体更换](../font-module-slim/notes.md)。

日期：2026-12-19
状态：实现、单测与只读真机端到端验证完成。
目标目录：`tools/font-patch/`

## 目标

- 让 `font-patch` 支持 `--from-device [SERIAL]`，只读读取已连接 Android 设备的字体、
  字体配置与 updatable 字体信息，并复用既有 planner / patcher 生成 overrides。
- 通过 `--module-zip FILE` 在设备来源下额外生成 Magisk / KernelSU 通用字体替换模块
  zip；模块按设备真实物理分区布局排列 `system/...`（或顶层 `product/...`、
  `system_ext/...`），包含 `module.prop`、`README.md`，不包含 `service.sh`、Xposed
  或运行时 hook，不触碰 `/data/fonts`。
- 不写死序列号、机型、路径、大小、分段、摘要或 PostScript 名清单；设备属性与 git
  配置只作探测来源，参数可覆盖。

## 实现

### 设备来源与 ADB 只读层

- 新增 `font_patch/device.py`：
  - `list_adb_devices` / `select_adb_device` 解析 `adb devices -l`，支持显式
    `SERIAL`、`ANDROID_SERIAL` 和单设备自动选择；多设备、离线、未授权分别报错。
  - `AdbClient` 只执行只读命令：`getprop`、`cat`、`readlink`、目录 `stat`、
    `pm path`、`zipinfo -1`、`unzip -p`；不推送、不写设备。
  - 先探测 `id -u`，再尝试 `su -c 'id -u'`；只有非交互返回 0 才用 `su -c` 包装后续
    读取，超时或失败时回退普通 shell。设备没有 root 时仍可读取 shell 可读文件。
  - `DeviceTree` 缓存目录列表、stat 与 readlink，按符号链接解析路径并限制深度；
    `DeviceInfo` 只保存脱敏属性，不包含序列号。
- 扩展 `sources.py` 的 `Source` 与 `open_device_source()`：要求 `system` 分区，
  按真实物理挂载探测 `/product`、`/system_ext`（顶层真实目录或指向
  `/system/product`、`/system/system_ext` 的符号链接）；不存在的可选分区跳过。
- 扩展 `updatable.py`：设备来源下先扫描 `etc/permissions` 找到声明
  `UPDATE_FONTS` 的包，再通过 `pm path` 定位活动 APK，用设备侧 `zipinfo` /
  `unzip -p` 只读 `assets/` 字体资源并收集 PostScript 名，避免整包拉取 APK。

### 已有隐藏映射的幂等处理

- `config.py` 将具名 `family-list` 下不带属性的 `<family>` 中带 `postScriptName` 的
  字体引用标记为 `hidden_mapping`；`plan.py` 在发现槽位和生成决策时跳过它们。
- `apply_patch()` 对已有隐藏映射保留 `postScriptName`、`weight`、`style`，仅在目标
  字体改名时同步文件名；全部 updatable 名已覆盖时不追加隐藏 family，出现新缺失名时
  才按既有逻辑追加带数字后缀的新隐藏 family。

### 模块 zip

- 新增 `font_patch/module.py`：
  - `plan_module()` 校验 `--from-device` 来源、模块 id、author、目标路径和条目唯一
    性；id 由 `fontpatch_` 加规范化 `ro.product.device`（回退 model / name）生成，
    可用 `--module-id` 覆盖；author 取 git remote owner，回退 git `user.name`，可用
    `--module-author` 覆盖；禁止 `<owner>` 占位符；版本与 versionCode 取自工具版本。
  - 按设备分区前缀映射逻辑路径：`system/...` -> `system/...`，
    `product/...`（物理 `/system/product`）-> `system/product/...`，
    `system_ext/...` -> `system/system_ext/...`；物理顶层 `/product`、`/system_ext`
    映射为模块顶层 `product/...`、`system_ext/...`。
  - `check_module_target()` 要求 zip 路径在 `--output` 之外、非符号链接、非目录，
    已存在时只有 `--force` 才允许覆盖；`--dry-run` 不写 zip。
  - `write_module()` 校验 overrides 文件与写出报告一致，流式写入 zip（固定时间戳、
    0644 权限），写后核对条目集合、`module.prop` / `README.md` 字节、文件大小、CRC
    与摘要，并用同目录临时文件原子替换目标。
- CLI 新增 `--from-device`、`--module-zip`、`--module-id`、`--module-author`，校验
  来源互斥、依赖关系、报告与模块路径冲突；JSON 报告增加 `source.device` 与
  `module` 字段；`--json` 模式下日志改走 stderr，保证 stdout 为纯 JSON。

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
  - CLI 互斥与依赖校验、dry-run 不写 overrides / zip、JSON 与报告不含序列号。
- `test_font_patch.py` 保持原有 65 项；font-patch 测试共 92 项通过。
- 仓库其他测试：根 `tests/` 33 项、`tools/gsi-adapt/tests` 62 项、
  `tools/boot-patch/tests` 16 项、`tools/ota-sync/tests` 35 项、
  `tools/recovery-patch/tests` 17 项均通过。

### 真机只读端到端

- 对已连接设备执行 `--dry-run --json --report`：设备识别为 I2022 (2022)，
  Android 17 (SDK 37)，物理分区映射为 `system=system`、
  `product=system/product`、`system_ext=system/system_ext`；357 个槽位中选中 23 个、
  保护 6 个；3 个字体配置解析正常；探测到 13 个 updatable PostScript 名。
- 设备已有隐藏映射被识别为 11 个引用，其余 updatable 名已在其他生效配置中出现，
  因此未追加新的隐藏 family；dry-run 未写 overrides 或 zip。
- 执行完整本地生成（输出位于任务临时目录，验证后清理）：
  - overrides 共 26 个文件（23 个字体 + 3 个 XML），唯一内容 120.8 MiB、表观
    1.4 GiB、21 个硬链接；顶层只有 `product/` 与 `system/`。
  - 模块 zip 共 28 个条目（`module.prop`、`README.md`、26 个覆盖文件），
    630,732,597 字节；`module.prop` 为 `id=fontpatch_2022`、
    `name=Font Patch: 保时捷 (I2022)`、`version=0.1.0`、`versionCode=100`、
    `author=Bubble-droid`；分区映射写入模块 README。
  - zip `testzip()` 通过，报告中的每个文件 sha256 与 zip 内条目一致，23 个字体
    的 `head.fontRevision` 均为 `0x7FFFFFFF`；已有 11 个隐藏映射引用全部保留，
    未重复追加 `font-patch-updatable`。
  - 报告与 zip 中均不含设备序列号，不含 `service.sh`；设备仅执行只读命令。
- 设备上 `fonts.xml` 原有两条缺失字体引用（`NotoSerifKhmer-Regular.otf`、
  `NotoColorEmojiLegacy.ttf`）按既有行为产生警告，不影响生成。

## 结论与边界

- 设备来源与模块 zip 已实现并完成单测与只读真机验证；模块内容按设备实际物理分区
  布局生成，无运行期脚本，不依赖 `/data/fonts`。
- 设备字体均为上一轮补丁后的约 63 MiB 字体并大量硬链接；overrides 通过硬链接保持
  较小唯一体积，模块 zip 不支持硬链接，因此相同字体按条目重复压缩，体积约 602 MiB。
- 范围边界：不安装模块、不重启、不刷机、不修改设备或 `/data/fonts`；模块挂载与
  字体生效由 Magisk / KernelSU 在用户安装后负责。换 ROM、重新分区或 GMS 更新字体后
  需重新连接设备生成。
