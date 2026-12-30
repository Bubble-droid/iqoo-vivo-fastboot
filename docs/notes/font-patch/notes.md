# tools/font-patch 字体修补附属工具与紧凑字体模块

日期：2026-12-01 15:08 ~ 2026-12-19 19:09
状态：主体、emoji/符号回退、GMS updatable fonts 修复与设备来源/紧凑模块均已实现并验证。

本文合并同任务线原记录 `font-patch`（2026-12-01 主体、2026-12-03 emoji/符号回退、2026-12-19 GMS 修复）与 `font-module`（2026-12-19 设备来源与紧凑模块），按原始时间线排列；正文保留原文，仅统一标题层级并更新交叉链接。

---

## tools/font-patch 字体修补附属工具

> 本文为本地开发记录，设备序列号与本机绝对路径不写入正文；实施中的产物放在
> `.agents/works/font-patch/`，一次性文件放 `.agents/works/font-patch/tmp/`。

日期：2026-12-01 15:08（主体）、2026-12-03 18:51（emoji / 符号回退）、2026-12-19 17:19（GMS updatable fonts）
状态：实现、构建与实机刷入验证完成；字体显示正常。2026-12-03 修复旗帜等
emoji 被自定义字体遮蔽的问题，单测、构建与实机验证通过。
目标目录：`tools/font-patch/`

### 1. 目标

新增一个**独立附属工具** `tools/font-patch/`：

- 输入一个自定义字体文件；
- 输入一个来源：已解出的目录树、GSI 镜像 / GSI 目录、或 `update-full` OTA 目录；
- 自动探测来源中的字体分区、字体文件与字体配置；
- 产出**可直接交给 `ota2fastboot --overrides DIR` 的 overrides 目录**，不直接改镜像；
- 保留 emoji、符号、时钟、其他文字体系的兜底，不粗暴全量替换；
- 处理静态 / 可变字体、TTC 合集、字体配置中的 `axis` / `supportedAxes` / `index` / `postScriptName`；
- 可选做 name 表改名（让字体对外自称目标字体），默认关闭；
- 不硬编码机型、序列号、分区大小或路径，全部先探测再处理。

### 2. 边界：不捆绑进 ota2fastboot

本工具：

- **不新增** `ota2fastboot` 子命令或 CLI 参数；
- **不修改** `ota2fastboot/`、`ota2fastboot.py`、`pyproject.toml` 的打包内容；
- **不进入** 转换流程，不参与 `super` / AVB / 刷机包生成；
- 入口为 `tools/font-patch/font-patch`，可按 `tools/ota-sync` 的方式独立运行；
- 仅只读复用仓库里已有的底层能力，避免重复实现：
  - `common/util.py`：`fmt_size`、`sha256_file`、`command_missing`；
  - `ota2fastboot/avb.py` 的 `Ext4Image` / `ErofsImage`：读取 ext4 / EROFS 镜像；
  - `ota2fastboot/gsi.py`、`ota2fastboot/stream.py`、`ota2fastboot/ota.py`：GSI 探测、sparse 展开、OTA 分区提取；
  - `ota2fastboot/overrides.py` 的现有行为作为输出格式契约，**不调用、不修改**。

如果后续希望工具完全不依赖转换器包，可把这几个只读读取类下沉到 `common/`，但这不是本次范围。

### 3. 已确认的现状与证据

#### 3.1 现有 overrides 契约

- `ota2fastboot/overrides.py` 只接受顶层分区目录：`system`、`system_ext`、`product`、`vendor`、`vendor_dlkm`、`odm`，外加 `remove.txt` / `replace.txt`；顶层出现其他文件会直接报错。
- 因此工具输出目录里**不能**放 `report.json`、`README.md` 等额外顶层文件；报告写到输出目录之外。
- system-as-root 布局会自动重映射：
  - `overrides/system/...` → 镜像 `/system/...`；
  - `/product -> /system/product` 时，`overrides/product/...` → 镜像 `/system/product/...`；
  - `/system_ext` 同理。
- overrides 会按源文件 inode 识别硬链接；输出里相同内容的字体应尽量使用硬链接，避免 63 MiB 字体按槽位数量膨胀。

#### 3.2 当前 GSI 实测（crDroid VANILLA，已提取到目录树）

- 字体配置共 3 个：
  - `system/etc/fonts.xml`：161 个 `<family>`，205 个字体引用，2 个文件缺失
    （`NotoColorEmojiLegacy.ttf`、`NotoSerifKhmer-Regular.otf`）；
  - `system/etc/font_fallback.xml`：197 个字体引用，无缺失；
  - `system/product/etc/fonts_customization.xml`：155 个字体引用，2 个缺失
    （`IBMPlexSans-Thin.ttf`、`IBMPlexSans-ThinItalic.ttf`）。
- 字体目录：`system/fonts`（208 个文件）、`system/product/fonts`（153 个文件）；
  GSI 内 `/product`、`/system_ext` 是指向 `/system/...` 的符号链接。
- `fonts.xml` 的 `sans-serif` 家族有 18 个 `<font>`，全部指向
  `Roboto-Regular.ttf`，并带 `axis tag="wdth"` / `ital` 等轴。
- `font_fallback.xml` 的 `sans-serif` / `sans-serif-condensed` / `roboto`
  使用 `Roboto-Regular.ttf` + `supportedAxes` + `<axis>`；`roboto-flex`
  使用 `RobotoFlex-Regular.ttf`。
- `fonts_customization.xml` 含 134 个 `new-named-family`，系统 UI 实际使用
  `GoogleSans-Regular.ttf` / `GoogleSans-Italic.ttf` / `GoogleSansFlex-Regular.ttf`，
  分别位于 `product/fonts`，带 `GRAD` / `opsz` / `wght` 轴。
- CJK：`NotoSansCJK-Regular.ttc`、`NotoSerifCJK-Regular.ttc` 存在；
  `fonts.xml` 的 CJK 家族用 `index="N"` + `postScriptName` + `wght` 轴。
- 目标字体 `porsche-none.ttf`：63,266,988 B，TrueType 轮廓（`glyf` + `gvar`），
  22 个表，是**可变字体**，但只有 `wght` 轴（150–700）；覆盖拉丁、CJK、
  假名、韩文、部分阿拉伯 / 天城文等。它没有 `wdth` / `ital` / `GRAD` / `opsz` 轴。
- 结论：不能照搬“静态字体就删所有轴”或“变量字体就保留所有轴”的二选一，
  必须按**目标字体实际拥有的轴**逐项过滤。

#### 3.3 参考模块的有效机制

- `slots.sh`：按设备真实存在的字体文件与配置引用发现槽位，不按固定清单硬铺；
  默认保护 emoji / 符号 / 时钟 / 日韩等高风险槽位；按字体覆盖范围决定范围。
- `ttcwrap.sh`：把单 face 字体包成多 face `.ttc`，多个 face 共用表数据，只多出表目录。
- `nameclone.sh`：复制目标的 `name` 表，让自定义字体对外自称目标字体；GMS
  会核对字体身份，这是可选的兼容手段。
- `FontLayers`：`font_fallback.xml` 与 `fonts_customization.xml` 要把静态字体的
  `axis` 声明剥掉，否则静态字体无法响应可变轴请求。
- 旧方案 `.agents/works/font/fontpatch.py`：只支持固定 11 个 vivo 文件名，且直接写
  ext4 镜像，不适合本次“产出 overrides”的目标；仅复用其按 `<font>` 元素改写的思路。

### 4. 关键决定

| 决定 | 选择 | 理由 |
| --- | --- | --- |
| 工具位置 | `tools/font-patch/` | 独立附属工具，不进入转换器 |
| 输出 | overrides 目录 | 由既有 `--overrides` 应用并重签 AVB，避免工具重复实现镜像写入 |
| 默认范围 | `main`：拉丁主字体 + CJK（中/日/韩） | 目标字体覆盖这些文字；默认不碰其他文字、emoji、符号、时钟 |
| 静态/可变 | 按自定义字体 `fvar` 轴过滤配置轴 | 目标字体是 VF 但只有 `wght`，不能保留全部轴 |
| TTC 槽位 | 默认 `wrap`：按被引用最大 `index` 包装成多 face TTC | 配置无需改文件名/index；表数据共享，体积开销很小 |
| TTC 备选 | `--ttc reference`：输出 `.ttf` 并改配置引用 | 个别 ROM/应用不认包装 TTC 时的退路 |
| name 克隆 | 默认关闭，`--name-clone` 开启 | 每个目标名生成一份不同字节，体积大；仅 GMS 身份识别需要 |
| 缺失字体 | 跳过并报告，不凭空创建 | 与参考模块“只替换真实存在槽位”一致 |
| 输出覆盖 | 非空目录必须 `--force` | 防止误覆盖现有的 `overrides/` |
| 源修改 | 永不修改源镜像/OTA | 只读探测；OTA 只解到 work 目录 |

### 5. 目录与模块

```
tools/font-patch/
├── font-patch                 # 启动脚本（设置 PYTHONPATH 后 python3 -m font_patch）
├── README.md                  # 工具用法、范围、限制、示例
├── font_patch/
│   ├── __init__.py
│   ├── __main__.py
│   ├── cli.py                 # 参数解析、总流程、报告
│   ├── errors.py              # FontPatchError
│   ├── log.py                 # 简洁 stdout / 可选日志
│   ├── sources.py             # 来源探测、分区树抽象、OTA/GSI 提取
│   ├── tree.py                # DirTree / Ext4Tree / ErofsTree，统一 read/list/symlink
│   ├── sfnt.py                # sfnt/TTC 解析、cmap/fvar/name、checksum、重建、TTC 包装
│   ├── config.py              # 扫描 XML、解析 family/font、文本级/ET 级读写
│   ├── plan.py                # 槽位发现、分类、范围、覆盖检测
│   ├── patch.py               # 生成字体字节、name 合并、写 overrides、硬链接
│   └── report.py              # 摘要、JSON、验证
└── tests/
    ├── test_sfnt.py
    ├── test_config.py
    ├── test_plan.py
    ├── test_sources.py
    ├── test_output.py
    └── helpers.py             # 合成最小 sfnt/XML/目录树
```

### 6. CLI 设计

```text
font-patch --font FILE --output DIR
           (--source PATH | (--ota DIR [--gsi IMG]))
           [--scope main|latin|cjk|all]
           [--face N]
           [--ttc wrap|reference]
           [--name-clone]
           [--include GLOB ...] [--exclude GLOB ...]
           [--partitions system,product,system_ext]
           [--work-dir DIR] [--keep-work]
           [--dry-run] [--json] [--report FILE]
           [--force] [--verbose]
```

- `--font`：必须存在，接受 TTF / OTF / TTC；TTC 用 `--face` 选 face（默认 0）。
- `--output`：必填。必须是空目录、不存在，或配合 `--force`。
- `--source`：
  - 自动识别 OTA 目录、GSI 镜像、GSI 目录、已解出的目录树、含 raw 分区镜像的目录；
  - 与 `--ota` / `--gsi` 互斥。
- `--ota DIR [--gsi IMG]`：镜像实际构建方式：
  - `--ota`：system/product/system_ext 全部来自 OTA；
  - `--ota + --gsi`：system 来自 GSI，product/system_ext 仍来自 OTA；
  - `--gsi` 单独：system 来自 GSI，product/system_ext 从 GSI 的 system-as-root 目录中找。
- `--scope`：
  - `main`（默认）：拉丁主字体 + CJK（zh/ja/ko）+ 无 lang 的 UI 家族；
  - `latin`：只替换拉丁主字体；
  - `cjk`：只替换 CJK；
  - `all`：所有文字体系，但仍排除 emoji / 符号 / 时钟等保护项，并做字形覆盖检查。
- `--ttc wrap|reference`：默认 `wrap`。
- `--theme-fonts`：同时替换 `fonts_customization.xml` 中的主题字体目录；默认关闭。
- `--name-clone`：默认关闭；开启时对每个目标字体名生成独立副本，报告提醒体积。
- `--include` / `--exclude`：对逻辑路径做 `fnmatch`，在自动计划之后应用；`--include` 可强制纳入被范围排除的普通槽位，但**不能**纳入保护槽位。
- `--dry-run`：只打印计划，不写文件。
- `--json`：stdout 输出机器可读摘要。
- `--report FILE`：把完整摘要写到 overrides 目录之外。
- `--work-dir`：默认 `.agents/works/font-patch/tmp/<时间戳>-<pid>/`，用完清理；`--keep-work` 保留。
- `--partitions`：从 OTA 提取哪些分区，默认 `system,product,system_ext`；只用于减少解包时间。

示例：

```bash
# 已解出的 GSI 目录树
tools/font-patch/font-patch \
  --font ./.references/porsche-font/font.ttf \
  --source ./.agents/works/gsi-vanilla \
  --output ./.agents/works/font-patch/overrides

# 与转换器一致：GSI 的 system + OTA 的 product/system_ext
tools/font-patch/font-patch \
  --font ./.references/porsche-font/font.ttf \
  --ota ./.android/firmwares/update-full/PD2172F_EX_A_15.3.19.0.W30.V000L1-update-full \
  --gsi ./.android/gsi/cr-droid/crDroid-12.12-GSI_treble_arm64-ab-VANILLA-20260922.img \
  --output ./.agents/works/font-patch/overrides \
  --dry-run

python3 -m ota2fastboot \
  ./.android/firmwares/update-full/PD2172F_EX_A_15.3.19.0.W30.V000L1-update-full \
  --gsi ./.android/gsi/cr-droid/crDroid-12.12-GSI_treble_arm64-ab-VANILLA-20260922.img \
  --overrides ./.agents/works/font-patch/overrides \
  --avb-key ~/.config/iqoo-vivo-fastboot/avb.pem \
  --output ./out/PD2172F_EX_A_15.3.19.0-crdroid-font
```

### 7. 来源适配

#### 7.1 来源类型探测

按以下顺序判断 `--source`：

1. 目录含 `META-INF/com/android/metadata` 或 `*.transfer.list`：`update-full` OTA；
2. 文件是 sparse / ext4 / EROFS 镜像：GSI 或 raw 分区镜像；
3. 目录含 `system.img`：GSI 目录；
4. 目录含 `system/etc/fonts.xml` 或 `system/fonts`：已解出的目录树；
5. 目录含 `system.img` + `product.img` 等：raw 分区镜像集合；
6. 其他：明确报错，列出期望的布局。

#### 7.2 统一分区树

```python
class Tree(Protocol):
    def listdir(self, path: str) -> dict[str, Entry]
    def stat(self, path: str) -> Entry          # kind, size, mode
    def read(self, path: str) -> bytes
    def readlink(self, path: str) -> str | None
```

实现：

- `DirTree`：根目录 + 跨根绝对符号链接（例如 `product -> /system/product`）；
- `Ext4Tree`：包装 `Ext4Image`，自行跟随符号链接并限制深度，防止逃出源根；
- `ErofsTree`：包装 `ErofsImage`，同上；
- 所有路径使用 POSIX 风格，禁止 `..` 逃逸。

#### 7.3 逻辑分区映射

工具内部只使用**逻辑分区 + 逻辑相对路径**：

- `system`：`system/fonts/...`、`system/etc/fonts.xml`；
- `product`：`product/fonts/...`、`product/etc/fonts_customization.xml`；
- `system_ext`：`system_ext/fonts/...`、`system_ext/etc/...`。

物理到逻辑：

- `--gsi` / GSI 目录树 / system-as-root 树：
  - system 根 = 镜像内 `/system`；
  - product 根 = `/system/product`（存在且为目录）；
  - system_ext 根 = `/system/system_ext`；
- `--ota` 独立分区镜像：
  - system 根 = system 镜像内 `/system`（若镜像根含 `system/build.prop`），否则镜像根；
  - product / system_ext 根 = 各自镜像根；
- `--ota + --gsi`：
  - system 根 = GSI 的 `/system`；
  - product / system_ext 根 = OTA 的对应镜像根；
  - 解析字体时若 product 配置引用 system 字体，按 product → system 顺序回退。
- 目录树：
  - 若含 `system/etc`：按 system-as-root 处理；
  - 若根含 `etc` 与 `fonts`：把根当作 system 分区根；
  - 根级 `product` / `system_ext` 符号链接按目标解析，避免重复。

输出时一律写 `overrides/<逻辑分区>/<逻辑相对路径>`，由 `ota2fastboot` 的
system-as-root 映射负责落到镜像实际路径。

#### 7.4 OTA 提取

- 复用 `ota.parse_op_list()` 读取 `dynamic_partitions_op_list` 的分区大小；
- 复用 `stream.extract_partition()` 解 `system` / `product` / `system_ext` 到
  `--work-dir`；
- 支持 `*.new.dat`、分段 `*.new.dat.N`、`*.new.dat.br`；
- 只解需要的分区；不带 `--keep-work` 时成功后删除；
- 源 OTA 目录只读，绝不写入。

#### 7.5 GSI 处理

- 复用 `gsi.inspect_gsi()` 判断 sparse / raw / 文件系统；
- sparse 用 `simg2img` 展开到 `--work-dir`（缺失时明确提示安装）；
- raw ext4 / EROFS 直接只读打开；
- 不复制、不修改原 GSI。

### 8. 槽位发现与范围

#### 8.1 配置扫描

- 对每个逻辑分区的 `etc/` 扫描 `*font*.xml`、`fonts*.xml`；
- 只解析同时含 `<familyset` 与 `<font>` 的文件；
- 兼容 `<familyset>` 无命名空间；遇到命名空间或非预期根元素时警告并跳过，
  不做破坏性改写；
- 记录：文件逻辑路径、family 属性（`name`、`lang`、`variant`、
  `customizationType`、`fallback`）、每个 `<font>` 的文本文件名、`weight`、
  `style`、`index`、`postScriptName`、`supportedAxes`、`<axis>` 列表。

#### 8.2 字体文件定位

对每个 `<font>` 的文件名，按以下顺序查找真实文件：

1. 配置文件所在分区的 `fonts/`；
2. system 的 `fonts/`；
3. product 的 `fonts/`；
4. system_ext 的 `fonts/`。

- 只接受实际存在的文件；
- 同一文件被多个配置引用时合并为一个槽位；
- 记录该文件实际所在分区，输出到对应分区；
- 缺失文件单独统计，不创建。

#### 8.3 分类

- **保护槽位**（永不替换）：
  - 文件名含 `emoji`、`color emoji`、`symbol`、`symbols`、`math`、`clock`、`digit`；
  - 典型：`NotoColorEmoji.ttf`、`NotoSansSymbols-*.ttf`、`AndroidClock.ttf`、
    `Roboto-Regular.ttf` 之外的时钟数字字体。
- **CJK 槽位**：
  - family `lang` 以 `zh`、`ja`、`ko` 开头；
  - 或文件名含 `CJK`、`NotoSansSC/TC/JP/KR`、`Kana`、`Hangul`、`DroidSansFallback`。
- **拉丁槽位**：
  - family 无 `lang`、`lang` 为 `und-Latn` / `en`；
  - 或文件名属于 Roboto / GoogleSans / NotoSans / DroidSans 等主字体。
- **其他文字**：其余带 `lang` 的 family。
- 同一槽位被多个 family 引用时，按“最高风险优先”归类：保护 > 其他文字 > CJK > 拉丁；
  即只要被保护 family 引用，就保护；只要被其他文字引用且 scope 不含其他文字，就跳过。

#### 8.4 范围

- `main`：拉丁 + CJK；
- `latin`：拉丁；
- `cjk`：CJK；
- `all`：拉丁 + CJK + 其他文字；
- 保护槽位始终排除；
- 覆盖检查：对每个非拉丁槽位，用目标字体的 cmap 检查该语言的代表码点；
  缺字形则跳过并报告，除非 `--include` 明确指定；
- `--include` / `--exclude` 对逻辑路径做最后调整。

字形探针（示例）：

| 类别 | 码点 |
| --- | --- |
| 拉丁 | `A` `a` `0` |
| 简体中文 | 你 好 世 界 |
| 日文 | あ ア |
| 韩文 | 가 한 |
| 阿拉伯 | ا |
| 天城文 | अ |
| 泰文 | ก |
| 希伯来 | א |

### 9. 字体处理

#### 9.1 sfnt / TTC 解析

`sfnt.py` 自行解析，不引入第三方依赖：

- 支持 sfnt（`0x00010000`、`OTTO`、`true`）与 TTC（`ttcf`）；
- 读取表目录、`cmap`（format 4 / 12）、`fvar`（轴标签与范围）、`name`
  （family / full name / PostScript name）；
- 提供 `has_codepoint()`、`axes`、`face_count`；
- 对 TTC 输入按 `--face` 提取单 face：按表目录重建独立 sfnt，数据表原样复制，
  重算表校验和与 `head.checksumAdjustment`；
- 输出错误包含具体原因（截断、表越界、不支持的 cmap 格式等）。

#### 9.2 TTC 包装

- 目标槽位是 `.ttc` 时，默认包装：
  - face 数 = 该文件被引用的最大 `index + 1`（无 index 时为 1），上限 64；
  - 结构：`ttcf` + 版本 + face 数 + face 偏移 + 每 face 的表目录 + 原 sfnt 数据；
  - 所有 face 共享同一份表数据，偏移整体后移；
- 若包装失败，回退到 `reference` 模式并明确警告；
- `--ttc reference`：直接输出单 face 字体，文件名改为同 stem 的 `.ttf`，
  配置中 `.ttc` 引用同步改写、去掉 `index`，保留 `postScriptName` 之外的属性。

#### 9.3 轴处理

对每个被替换的 `<font>`：

- 自定义字体是静态（无 `fvar`）：
  - 删除 `supportedAxes`；
  - 删除全部 `<axis>` 子元素；
- 自定义字体是可变：
  - 只保留自定义字体实际拥有的轴；
  - 重建 `supportedAxes` 列表；
  - 删除不支持的 `<axis>`；
  - 若一个轴都不剩，删除 `supportedAxes` 与全部 `<axis>`；
- 始终删除 `postScriptName`（改名后不再匹配）；
- 目标不是 TTC 时删除 `index`；
- 目标 TTC 且已包装时，`index` 小于 face 数则保留，否则删除并警告。

#### 9.4 name 克隆（可选）

`--name-clone` 时，对每个目标槽位生成一份独立字体：

1. 读取目标字体的 `name` 表；
2. 读取自定义字体的 `name` 表；
3. 身份相关 nameID 以目标为准，其余（如 `fvar` 轴名）保留自定义；
4. 重建 `name` 表并追加到自定义字体末尾，4 字节对齐；
5. 更新表目录的 offset / length / checksum；
6. 重算 `head.checksumAdjustment`；
7. TTC 槽位先克隆再包装。

注意：

- 每个不同目标名生成不同字节，无法硬链接，overrides 体积会按目标名数量增长；
- 开启时报告实际唯一字节数；
- 默认关闭，文档明确说明。

#### 9.5 输出文件

- 字体文件权限 `0644`，目录 `0755`；
- 相同字节使用硬链接：先写内容缓存，再 `os.link()` 到各槽位；
- 硬链接失败时退回复制并报告；
- 写入前检查相对路径不逃逸、不覆盖非本次产物；
- 不写 SELinux xattr；由 `ota2fastboot` 的 overrides 按 file_contexts 统一设置，
  实施后用构建结果验证字体标签为 `u:object_r:system_font:s0`。

### 10. XML 修补

- 使用 `xml.etree.ElementTree` 解析，保留注释；不使用正则直接改整份文档。
- 只改写命中槽位的 `<font>` 元素，其他 family、语言、emoji、符号原样保留。
- 输出带 XML 声明；自行实现缩进（兼容 Python 3.8，不依赖 `ET.indent`）。
- 只在有实际改动时写出对应配置；未改动的配置文件不进入 overrides。
- 写后自检：
  - 重新解析成功；
  - `<family>` 总数与原始一致；
  - 每个 `<font>` 的文件名要么在源中存在，要么在输出中存在；
  - 被替换的文件在输出中存在；
  - 被保护槽位没有被改写。

### 11. 输出目录与报告

输出示例（默认 `--scope main`）：

```
<output>/
├── system/
│   ├── etc/fonts.xml
│   ├── etc/font_fallback.xml
│   └── fonts/Roboto-Regular.ttf
├── product/
│   ├── etc/fonts_customization.xml
│   └── fonts/GoogleSans-Regular.ttf
└── system_ext/
    └── fonts/...
```

不添加顶层元数据文件，原因见 3.1。

报告内容：

- 来源类型、文件系统、分区；
- 配置数量、字体引用数、缺失数；
- 选中 / 保护 / 范围外 / 覆盖不足的槽位；
- 替换的字体文件清单与逻辑路径；
- 唯一字体字节数、硬链接后的表观大小；
- TTC 包装的 face 数；
- name 克隆开启时的唯一副本数；
- 下一步构建命令示例；
- 自检结果。

`--json` 输出同一份数据的机器可读版本；`--report FILE` 写到输出目录之外。

### 12. 安全与失败处理

- 源只读；不写 OTA、GSI、已解出目录。
- 输出非空且无 `--force` 时拒绝；`--force` 只覆盖同名文件，不删除未知内容。
- 输出目录不得是符号链接（与 overrides 契约一致），也不得位于来源目录内部。
- 只自动清理本次创建的默认 `--work-dir`；显式指定的目录保留，避免误删。
- 写入前检查输出子目录不是符号链接，防止写到工作区外。
- `--dry-run` 不创建输出，不落地字体，只做读取与计划。
- 缺少 `simg2img` / `brotli` / `debugfs` 等外部工具时，给出明确安装提示。
- 任何分区路径、字体路径、大小都来自探测，不写死。

### 13. 测试

#### 13.1 单元测试（不依赖设备/网络）

- `sfnt.py`：
  - 合成最小 sfnt：解析表目录、cmap format 4/12、fvar 轴；
  - 合成 TTC：选 face、提取 face、校验表数据与 checksum；
  - TTC 包装：face 数、偏移、共享数据、`fc-query` 可选交叉验证；
  - name 合并：身份 nameID 覆盖、轴名保留、重建后可解析。
- `config.py`：
  - 解析带注释、轴、`index`、`postScriptName`、`supportedAxes` 的 XML；
  - 只改命中槽位；family 数不变；缺失字体不创建。
- `plan.py`：
  - 保护槽位（emoji / symbol / clock）不被选中；
  - `scope` 四档的选择结果；
  - 字形覆盖不足时跳过，`--include` 可强制普通槽位；
  - TTC `index` 推导 face 数。
- `sources.py`：
  - 目录树、system-as-root 树、raw ext4 / EROFS 探测；
  - OTA 目录识别（用假 transfer list + op list，不依赖真实数据）。
- `output.py`：
  - 输出结构只含允许的分区；
  - 相同字体硬链接共享 inode；
  - XML 自检与越界路径拒绝。

#### 13.2 真实样本验证（本机）

1. GSI 目录树 `.agents/works/gsi-vanilla` + `porsche-none.ttf`：

```bash
tools/font-patch/font-patch \
  --font overrides/system/fonts/porsche-none.ttf \
  --source .agents/works/gsi-vanilla \
  --output .agents/works/font-patch/overrides-gsi \
  --dry-run --json
```

2. 实际生成，检查：

- 配置文件数量与路径；
- `sans-serif` / `roboto` / CJK / GoogleSans 槽位是否命中；
- emoji / symbol / clock 是否保持；
- `axis` 只保留 `wght`；
- `.ttc` 的 face 数与 `index`；
- 硬链接 inode；
- 字体 SHA-256 与输入一致（未开 name 克隆时）。

3. GSI 镜像 + OTA 组合：

```bash
tools/font-patch/font-patch \
  --font <font> \
  --ota .android/firmwares/update-full/PD2172F_EX_A_15.3.19.0.W30.V000L1-update-full \
  --gsi .android/gsi/cr-droid/crDroid-12.12-GSI_treble_arm64-ab-VANILLA-20260922.img \
  --output .agents/works/font-patch/overrides-mixed
```

4. 构建接入：

```bash
python3 -m ota2fastboot \
  .android/firmwares/update-full/PD2172F_EX_A_15.3.19.0.W30.V000L1-update-full \
  --gsi .android/gsi/cr-droid/crDroid-12.12-GSI_treble_arm64-ab-VANILLA-20260922.img \
  --overrides .agents/works/font-patch/overrides-mixed \
  --avb-key ~/.config/iqoo-vivo-fastboot/avb.pem \
  --output ./out/PD2172F_EX_A_15.3.19.0-crdroid-font
```

检查：

- `avbtool verify_image --follow_chain_partitions` 通过；
- 从 `super.img` 解出的 system/product 中字体哈希一致；
- XML 可解析、引用存在；
- 字体标签为 `system_font`；
- `verify.sh` 通过；
- 构建报告记录 overrides。

5. 实机刷入：**先征得同意**；只刷安全脚本；刷后验证默认字体、Settings、
   Chrome/WebView、通知栏、锁屏时钟、emoji、中文/日文/韩文显示。

### 14. 文档与提交

- 新增 `tools/font-patch/README.md`：用法、scope 表、输出结构、TTC / name 克隆说明、
  依赖、限制、示例。
- 根 `README.md` / `README.en.md`：
  - `tools/` 表格增加 `tools/font-patch/`；
  - tools 段落补一句用途；
  - 不改变转换器 CLI 文档。
- 计划完工后脱敏移入 `docs/notes/font-patch/notes.md`，补 `docs/notes/README.md` 索引。
- 提交拆分（每个只做一件事）：
  1. `feat(font-patch): add sfnt and font config parsing`
  2. `feat(font-patch): plan and emit font overrides`
  3. `feat(font-patch): support TTC wrapping and name cloning`
  4. `test(font-patch): cover planning, output and TTC`
  5. `docs(font-patch): document the standalone font tool`
  6. `docs: archive font patch plan`

### 15. 里程碑 / TODO

- [x] M1 骨架：`tools/font-patch/` 入口、错误、日志、参数解析、来源探测。
- [x] M2 sfnt：表目录、cmap、fvar、name、checksum、单 face 提取、TTC 包装。
- [x] M3 config：配置扫描、family/font 解析、轴/索引改写、自检。
- [x] M4 plan：槽位发现、保护分类、scope、覆盖检查、include/exclude。
- [x] M5 output：overrides 目录、硬链接、报告、dry-run、force。
- [x] M6 单测：全部通过，`python3 -m unittest discover -s tools/font-patch/tests -v`。
- [x] M7 真实 GSI 目录树验证；真实 GSI + OTA 组合验证。
- [x] M8 构建、AVB 与实机刷入验证。
- [x] M9 中英文 README、工具 README、计划归档与索引。
- [x] M10 清理临时解包与验证镜像。

### 16. 风险与未验证

- **XML 重序列化**：会丢注释格式（保留注释内容）、改变空白；功能不受影响，但需要
  自检 family 数与字体引用。若遇到命名空间或非标准结构，跳过并报告，不硬改。
- **轴语义**：只保留自定义字体实际拥有的轴；目标配置请求的字重超过 `wght` 上限
  （如 700 以上）时由系统合成或钳制，显示效果需实机确认。
- **TTC 包装兼容性**：参考模块在真机使用，但本机 GSI 尚未验证；保留
  `--ttc reference` 退路。
- **name 克隆**：会让 GMS 认为字体是目标字体，但也可能影响依赖内部 family 名的应用；
  默认关闭，且显著增加体积。
- **CJK 字形覆盖**：目标字体只覆盖部分 CJK 扩展区；缺字时系统会回退到其他字体，
  但默认主字体仍可能显示 tofu。需实机检查生僻字。
- **字体标签**：输出不写 SELinux xattr，依赖 overrides 的上下文推导；构建后必须
  回读验证。
- **分区空间**：63 MiB 字体 + TTC 包装 + name 克隆可能触发 system 扩容；构建时间
  与 `super` 布局会变化，跨版本刷机需整套分区一起刷。
- **多机型**：只在 iQOO 9 Pro + crDroid GSI 上验证；其他 ROM 的配置结构、路径和
  保护规则需单独确认。
- **未验证项**：GMS 身份识别、TTC 在所有应用中的兼容性、name 克隆影响。

### 17. 验收标准

- `--dry-run` 能准确列出将替换的槽位与跳过原因；
- 默认 `main` 不碰 emoji / 符号 / 时钟 / 其他文字；
- 输出结构直接符合 `--overrides` 契约，不需要手工搬文件；
- 生成配置 XML 可解析，字体引用全部存在；
- 静态字体槽位不保留轴，可变字体只保留实际轴；
- `.ttc` 槽位 face 数满足所有 `index` 引用；
- 相同字体使用硬链接，输出体积可控；
- 构建后 AVB 校验通过、字体在镜像中生效；
- 工具不修改源，不刷机，不进入 `ota2fastboot` 包。


### 18. 实施结果（2026-12-01）

#### 18.1 单元测试

```text
python3 -m unittest discover -s tools/font-patch/tests
Ran 36 tests ... OK
```

覆盖 sfnt / TTC、cmap format 4 / 12、`fvar`、name 合并、配置解析与轴改写、
保护槽位、四种 scope、字形覆盖、include / exclude、主题字体、overrides 结构、
硬链接、name 克隆、reference 模式、`--force`、符号链接防护、来源探测、CLI。

#### 18.2 真实 GSI 目录树

- 输入：已解出的 crDroid VANILLA GSI 目录树 + 63 MB 可变字体（仅 `wght` 150–700）；
- 3 个配置文件，357 个槽位，选中 23 个，保护 6 个；
- 跳过：180 个其他文字槽位、148 个主题字体目录；
- 输出 26 个文件，唯一字节 120.7 MiB，表观 1.4 GiB，21 个硬链接；
- 2 个 `.ttc` 槽位分别包装为 4 face，共享同一 inode；
- `fonts.xml` 中被替换槽位的 `wdth` 轴全部移除，静态槽位补 `wght`；
- 缺失的 2 个源字体（Khmer / 旧 emoji）只报告，不创建。

#### 18.3 GSI + OTA 混合来源

- system 取自 GSI，product / system_ext 取自官方 `update-full` OTA；
- 选中 20 个 system 槽位，输出 22 个文件，120.7 MiB 唯一字节；
- `ota2fastboot --dry-run` 成功加载 overrides：system 22 files / 2 dirs / 18 hardlinks。

#### 18.4 构建与 AVB

- 用 `--overrides` 生成完整线刷包成功（约 7.0 GiB，36 个刷机项）；
- 从 `super.img` 解出 `system.img` 后逐项比对：
  - `system/fonts/Roboto-Regular.ttf`、`NotoSansCJK-Regular.ttc`、
    `system/etc/fonts.xml` 与 overrides 字节一致；
  - 包装 TTC 为 4 face，family 为自定义字体，轴为 `wght`；
  - 未选中的 emoji 字体保持原样；
- `avbtool verify_image` 通过 hashtree 与 vbmeta 校验；
- SELinux 标签为 `u:object_r:system_file:s0`，与 GSI 源文件及未修改字体一致
  （该 GSI 的字体本身即 `system_file`，不是 `system_font`）。

#### 18.5 实机验证

- 后续混合来源构建（19.4）已实机刷入并进入系统；
- 18.4 的纯 GSI 构建未单独刷入；
- 字体显示已确认正常；GMS 身份识别、各应用 TTC 兼容性与 name 克隆的
  实机影响仍未逐项核对。

### 19. 后续修正：混合来源的 product / system_ext

#### 19.1 实机结论

在 crDroid GSI（Android 16）上确认：

- `product`、`system_ext`、`oem` 的 mapper 设备存在，但 `/proc/mounts`
  中没有对应挂载；
- `/product -> /system/product`、`/system_ext -> /system/system_ext`，
  两者是 GSI 镜像内的真实目录；
- GSI 内 `/system/system_ext/etc/init/config/skip_mount.cfg` 列出
  `/product`、`/system_ext`、`/oem`；
- AOSP `first_stage_mount` 在切换到 GSI 的 `/system` 后执行
  `SkipMountingPartitions`，按该文件把对应条目从 fstab 删除。

因此混合来源中，运行时可见的 `product` / `system_ext` 是 GSI 内嵌副本，
不是 OTA 分区。

#### 19.2 工具修正

`font-patch --ota ... --gsi ...` 现在：

- 先打开 GSI，读取 `system_ext/etc/init/config/skip_mount.cfg`；
- 按 AOSP 的 glob 语义匹配 `/product`、`/system_ext`；
- 被跳过且 GSI 内嵌对应目录的分区取自 GSI，其余仍取自 OTA；
- 没有 `skip_mount.cfg` 证据时保持原行为（OTA 优先）；
- 在 source note 中注明来源。

#### 19.3 验证

- 单测 43 项通过；
- 真实 GSI + OTA dry-run：OTA 未被解包，product 槽位改为 GSI 的
  `GoogleSans-Regular.ttf`、`GoogleSans-Italic.ttf`、
  `GoogleSansFlex-Regular.ttf`；
- 实际 overrides 26 个文件，120.7 MiB 唯一字节，21 个硬链接；
- 后续已重新构建完整线刷包并实机刷入，见 19.4。

#### 19.4 完整构建与实机刷入

通过 `dev/build-gsi.sh` 先运行 font-patch 生成 overrides，再执行转换器：

```bash
exec "./dev/build-gsi.sh" \
  --tool 'font-patch --font .android/fonts/porsche-none.ttf \
    --ota {package} --gsi {gsi} --output {overrides} --force'
```

- 本次构建同时启用 `skip_mount.cfg` 分区删除：`product`、`system_ext`、
  `oem` 不再写入 `super`，空间并入 `system`；
- 完整线刷包构建、AVB 重签与校验通过；
- 实机刷入成功并进入系统，字体显示正常；
- `/proc/mounts` 下的 product / system_ext 来源尚未逐项复核。

### 20. 后续修正：旗帜 emoji 被自定义字体遮蔽（2026-12-03）

#### 20.1 现象与根因

- 现象：完全跟随系统字体的应用把旗帜显示成两个字母（如 `J P`）；
  输入法 emoji 面板缺少地区旗帜。
- 自定义字体 `.android/fonts/porsche-none.ttf` 覆盖
  `U+1F1E6..U+1F1FF`（26 个 Regional Indicator），字形是方框字母。
- 该设备的 emoji 字体拆分：
  - `NotoColorEmoji.ttf` 不覆盖 RI；
  - `NotoColorEmojiFlags.ttf` 覆盖 26 个 RI。
- 默认 `sans-serif` 家族被替换成自定义字体后，Android 的逐字符回退直接选中
  自定义字体，不再回退到 `NotoColorEmojiFlags.ttf`。
- 输入法 emoji 面板按系统主字体判断 emoji 可用性；RI 被主字体“支持”但只有
  文本字形，旗帜项被过滤或显示为字母。

#### 20.2 修复

生成 overrides 时，从自定义字体的 cmap 删除“受保护 emoji / 符号回退字体
实际提供”的码点：

- 受保护回退字体：文件名匹配 `emoji|symbols?|math` 的保护槽位；
- 不包含 `clock` / `digit`，避免锁屏时钟字体把普通数字、空格、冒号抢走；
- 只处理 emoji / 符号 Unicode 范围，ASCII 永不删除；
- 回退字体文件本身不改动；
- 计划新增 `fallback_codepoints`，报告新增 `dropped_codepoints`。

实现：

- `sfnt.py`：`iter_cmap_ranges()`、`iter_cmap_codepoints()`、
  `filter_cmap()`；重建 format 4 + format 12 cmap，保留其他表与校验和。
- `plan.py`：`_FALLBACK_RANGES`、`collect_fallback_codepoints()`、
  `Plan.fallback_codepoints`。
- `patch.py`：写入前过滤一次，所有 ttf / ttc 槽位复用过滤后的字体；
  name 克隆也使用过滤后的 face。
- `cli.py`：计划与 JSON 报告输出去除数量。

#### 20.3 验证

- 单测 46 项通过；新增合成用例确认 RI 被删除、ASCII 数字保留。
- 真实字体离线验证：用设备上的 `NotoColorEmoji.ttf`、
  `NotoColorEmojiFlags.ttf`、`NotoSansSymbols-Regular-Subsetted2.ttf`
  收集 1374 个回退码点，过滤自定义字体后删除 435 个；
  RI、`U+2764` 等不再覆盖，ASCII、CJK、`©`、`→` 保留，`fc-scan` 与校验和正常。
- 真实 OTA + GSI 构建：识别 6 个保护槽位，计划保留 2121 个回退码点，
  从自定义字体删除 1180 个；生成的 26 个 overrides 文件与旧布局一致。

#### 20.4 构建与实机验证

- [x] 重新生成 `./overrides`（26 个文件）。
- [x] 用 `.agents/scripts/build-device.sh` 重建完整线刷包，`verify.sh` 通过。
- [x] 从最终 `super.img` 提取 `system` 复核：包内 `Roboto-Regular.ttf`、
  `NotoSansCJK-Regular.ttc` 与 overrides 逐字节一致；RI、emoji、符号码点
  已移除，ASCII 与 CJK 保留。
- [x] 用包内安全流程刷入（未清数据），设备正常启动；`/system/fonts` 下
  字体哈希与 overrides 一致。
- [x] 通知栏文本与 Fcitx5 emoji 面板均显示彩色地区旗帜，其他 emoji 正常。

### 21. 后续修正：GMS updatable fonts 覆盖自定义字体（2026-12-19）

#### 21.1 现象与根因

- 现象：构建刷入后系统界面英文、数字和半角符号显示为原字体，中文仍为自定义字体；
  设备上 `/system/fonts`、`/system/product/fonts` 与两份字体配置均与 overrides 一致。
- 设备 userdata 保留了旧的 GMS updatable fonts：
  - `/data/fonts/files` 保存 6 个更新字体目录；
  - `/data/fonts/config/config.xml` 指向 7 个 updatable family。
- AOSP `UpdatableFontDir` 启动时按 PostScript 名在预装基础配置中查找预装 revision：
  - 生成字体原 `head.fontRevision` 为 0，低于 GMS 更新字体的 revision；
  - 基础配置缺少 `GoogleSans-Medium`、`GoogleSans-Bold`、`GoogleSansText-*` 等
    PostScript 名时，预装 revision 视为 -1，任何更新都会被接受；
  - `SystemFonts.getSystemFontConfig()` 把持久命名 family 追加到基础命名 family
    之后，后者覆盖前者，导致 `google-sans-flex`、`variable-*` 与持久 family 均指向
    `/data/fonts/files/...`。
- 预装配置来源只有 `/system/etc/font_fallback.xml`（缺该文件时回退
  `/system/etc/fonts.xml`）与 `/product/etc/fonts_customization.xml`。

#### 21.2 修复

- `sfnt.py`：新增 `head.fontRevision` 读取 / 写入，输出统一设为 `0x7FFFFFFF`
  （16.16 有符号上限），重算表校验和与 standalone sfnt 的 `checkSumAdjustment`；
  覆盖静态字体、cmap 过滤后字体、TTC 包装与 `--name-clone`。
- `updatable.py`：从 `etc/permissions` 的权限 XML 找出拥有
  `android.permission.UPDATE_FONTS` 的包，解析二进制 AndroidManifest 包名，再扫描
  源分区 `app/`、`priv-app/` APK 的 `assets/` 字体资源收集 PostScript 名；只读源
  文件，不改 APK。
- `config.py` / `plan.py`：在生效配置中追加唯一命名的隐藏
  `<family-list customizationType="new-named-family">`（默认
  `font-patch-updatable`，冲突加数字后缀），为每个缺失 PostScript 名生成只含一个
  `<font postScriptName="...">` 的嵌套 family，指向同分区已生成的替换字体（优先
  非斜体、非 `.ttc`）。现有名字判断只统计生效配置中实际存在字体的引用。
- `patch.py`：强制 revision、写出隐藏映射，并在输出自检中检查隐藏 family 唯一、
  映射集合与数量、引用字体存在于输出。
- `cli.py`：计划与 JSON 报告增加 `updatable` 探测、映射、配置、family 与目标字体
  信息。
- `tools/font-patch/README.md`：补充 revision 与 GMS updatable fonts 行为、测试
  覆盖与限制。

#### 21.3 验证

- 单测 65 项通过：覆盖 revision 读写、静态 / filter cmap / TTC / name clone、缺少
  head、非法输入、二进制 manifest 与 APK 探测、隐藏映射生成、family-list 与
  fonts-modification 追加、名字冲突、空名称、生效配置选择、斜体 / TTC 跳过、失败
  路径、CLI / JSON / 报告。
- 真实 OTA + GSI 运行：
  - 探测到 13 个 updatable PostScript 名，2 个已被生效配置覆盖，映射其余 11 个；
  - 隐藏 family 名为 `font-patch-updatable`，位于
    `product/etc/fonts_customization.xml`，目标 `GoogleSans-Regular.ttf`；
  - 输出 23 个字体全部为 `head.fontRevision=0x7FFFFFFF`，standalone 全文件校验和为
    `0xB1B0AFBA`，TTC 所有 face revision 为上限。
- 完整构建线刷包，`verify.sh --quiet` 通过（`Package OK (53 files)`）；
  `build/input/overrides` 字体与隐藏映射检查一致。
- 设备刷入（经用户同意；默认安全刷入，不清 userdata、不手动修改 `/data/fonts`）：
  - 启动后 `/data/fonts/files` 从 6 个更新目录变为空；`UpdatableFontDir` 日志对
    7 个持久 family 的 PostScript 名报 lookup 失败，持久 family 被跳过；
  - `dumpsys font` 中不再出现 `/data/fonts` 路径；`google-sans*`、
    `google-sans-flex`、`variable-*` 与 `font-patch-updatable` 均指向
    `/product/fonts/` 的替换字体；
  - 设备上 `/product/fonts/GoogleSans-Regular.ttf`、`GoogleSansFlex-Regular.ttf`、
    `GoogleSans-Italic.ttf` 与 `/system/fonts/Roboto-Regular.ttf` 的 SHA-256 与
    overrides 一致；
  - 锁屏界面英文 `CMCC`、时间数字与中文均显示自定义字体，英文 / 数字回归。

#### 21.4 边界

- GMS 后续升级若引入源 APK 中不存在的 PostScript 名，构建期无法预映射，需要重新
  运行工具生成 overrides 并构建。
- 已有同名更新会因预装 revision 为 `0x7FFFFFFF` 被拒绝；旧
  `/data/fonts/config/config.xml` 可留在 userdata 中，其 family 因字体文件被删除
  或 lookup 失败而被跳过，不影响显示。
- 隐藏 named family 仅用于按 PostScript 名提供预装 revision，不被其他配置引用。

---

## font-patch 设备来源与紧凑字体模块

日期：2026-12-19 18:14 ~ 19:09
状态：实现、单测与只读真机端到端验证完成。
目标目录：`tools/font-patch/`

### 目标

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

### 实现

#### 设备来源与 ADB 只读层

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

#### 已有隐藏映射的幂等处理

- `config.py` 将具名 `family-list` 下不带属性的 `<family>` 中带 `postScriptName` 的
  字体引用标记为 `hidden_mapping`；`plan.py` 在发现槽位和生成决策时跳过它们。
- `apply_patch()` 对已有隐藏映射保留 `postScriptName`、`weight`、`style`，仅在目标
  字体改名时同步文件名；全部 updatable 名已覆盖时不追加隐藏 family，出现新缺失名时
  才按既有逻辑追加带数字后缀的新隐藏 family。

#### 模块 zip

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

### 可行性评估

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

### 验证

#### 单测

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

#### 真机只读端到端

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

### 结论与边界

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

---

## font-patch 字体 profile 与 Linux fontconfig 移植

日期：2026-12-29
状态：已实现并验证；核心字体配置可移植，桌面字号与渲染策略不在字体 XML 能力范围内。

### 目标与评估

评估 Android 字体配置能否达到 Linux fontconfig + KDE 字体配置的定制程度，并为
`font-patch` 增加类似 `gsi-adapt` / `recovery-patch` 的 profile 方案：按拉丁 / CJK、
无衬线 / 衬线 / 等宽等角色分别指定字体、字重与样式，支持从宿主机获取字体，预设
本机 Linux fontconfig 配方。

调查本机 fontconfig 与 KDE 配置后确认：

- 本机 `~/.config/fontconfig/fonts.conf` 设置 hinting=hintslight / rgba=rgb /
  antialias=true 与合成粗斜体；`conf.d/60-font.conf` 把 Windows / macOS / CSS
  字体名映射到 generic 或具体 CJK 字体，并把 Noto Sans Mono CJK 的 medium 请求
  提升为 bold；`conf.d/65-cjk-prefer.conf` 按语言选择 SC / TC / HK / JP / KR。
- `sans-serif` -> Roboto；`serif` -> Noto Serif；`monospace` ->
  DejaVu Sans Mono；`system-ui` -> Noto Sans CJK SC。
- CJK 按语言选择 Noto Sans/Serif/Mono CJK 的 SC / TC / JP / KR；
  KDE `font` 等使用 Noto Sans CJK SC Medium 12，`smallestReadableFont` 为 10。
- 宿主机 Roboto / Noto Serif / DejaVu Sans Mono 为静态多字重 TTF；
  Noto Sans CJK / Noto Serif CJK 为静态多字重 TTC。NotoSansCJK 每份 10 face
  （0–4 sans JP/KR/SC/TC/HK，5–9 mono 同顺序），NotoSerifCJK 每份 5 face。
- Android `SystemFonts.java` 语义确认：`fallbackFor="<named family>"` 可指定任意
  named family；未指定 `fallbackFor` 的字体会作为所有 named family 的默认回退。
  因此可在 CJK 语言家族中追加 `fallbackFor="monospace"` 的 CJK 等宽回退。
- 能力边界：named family、语言回退家族、`fallbackFor`、weight / style / index /
  variable axes、`<alias>` 均可由字体 XML 配置；KDE 字号、hinting / antialias /
  rgba、合成粗斜体策略与 fontconfig 动态匹配属于桌面 / framework / 渲染层，
  Android 字体 XML 不能完整复现。

### 方案与实现

- `font_patch/profile.py`：
  - 加载并校验 `profiles/<name>/profile.json` 或指定目录；内置 profile 目录为
    `tools/font-patch/profiles/`。
  - 支持 `roles`：`family` 通过 `fc-match -f` 按 family / weight / slant 解析
    宿主字体，校验返回 family 与斜体 face，拒绝静默替换；`faces` 直接指定字体
    文件、face index、weight、style，相对路径相对 profile 目录。
  - 支持 `rules`（family / lang / fallback_for / filename 匹配 Android
    `<font>` 引用）、`fallbacks`、`add_families`、`aliases`。
  - `filename` 同时匹配去掉 `font-patch-` 前缀的输出名，重复修补时仍能命中角色。
- `font_patch/profile_plan.py`：
  - 按 `(family, fallbackFor)` 分组替换引用为角色 face 列表，保留原 weight /
    style 语义并移除 `postScriptName`；按 filename 区分 CJK 家族中的 sans / serif，
    避免误替换 `NotoSerifHentaigana` 等非目标引用。
  - 仅在生效的 `font_fallback.xml`（没有时回退 `fonts.xml`）中追加 `fallbackFor`
    项；为 `system-ui` 等追加 named family 与 `<alias>`；重复修补时跳过已存在的
    family / fallback / alias。
  - 输出字体以 `font-patch-` 前缀命名，写入对应分区 `fonts/`；XML 引用改指向新
    文件名；支持 updatable 隐藏 family 映射。
- `font_patch/patch.py`：
  - `write_overrides()` 识别 profile 计划，按角色写多字体输出；相同内容尽量硬链接；
    单 face 字体过滤系统 emoji / 符号回退码点；所有输出字体 revision 设为
    `0x7FFFFFFF`，TTC 更新全部 face 的 `head.fontRevision`。
  - 自检输出 XML 合法性、family 数量变化（含新增 family / updatable 映射）以及
    输出字体引用是否存在。
- `font_patch/config.py` 与 `font_patch/sfnt.py`：`FontRef` 解析 `fallbackFor`；
  新增 `set_ttc_font_revision()` 更新 TTC 所有 face revision 与 head 校验和。
- `font_patch/cli.py`：`--font` 改为非必填，新增 `--profile NAME|DIR` 与
  `--list-profiles`；`--font` / `--profile` 互斥；profile 拒绝 `--name-clone`、
  非零 `--face` 与 `--ttc reference`；新增 profile 计划文本与 JSON 输出。
- 内置 `tools/font-patch/profiles/linux-fontconfig/profile.json`：
  - 拉丁 sans-serif：Roboto Medium 500（默认）+ Bold 700，含 Italic；
  - 拉丁 serif：Noto Serif Medium 500（默认）+ Bold 700，含 Italic；
  - 拉丁 monospace：DejaVu Sans Mono Bold 700 + Bold Oblique；
  - `system-ui`：Noto Sans CJK SC Medium 500 + Bold 700；
  - CJK zh-Hans / zh-Hant,zh-Bopo / ja / ko 的 sans 与 serif：Noto Sans/Serif CJK
    对应语言 Medium 500 + Bold 700；
  - CJK monospace 回退：Noto Sans Mono CJK 对应语言 Bold 700，通过
    `fallbackFor="monospace"` 追加；
  - 追加 `system-ui` family 与 `ui-sans-serif` / `ui-serif` / `ui-monospace` /
    `-apple-system` 等别名。
- 模块 zip 多字体支持：
  - 单字体模块保持旧格式（单一 `font-patch.ttf/.ttc`、`fonts.list` 每行一个目标）。
  - profile 模块按输出字体打包 `fonts/<basename>`，`fonts.list` 每行为
    `目标路径<TAB>打包字体路径`，新增 `fonts.files` 列出打包字体；
    `font.sha256` 为多行 `<sha256><TAB><字体路径>`。
  - `templates/common.sh` 扩展 `link_font_targets()` 支持制表符映射；
    `customize-multi.sh.in` / `post-fs-data-multi.sh.in` 模板复用共享函数，
    安装时按映射建硬链接、开机按 `fonts.files` 校验并重建。
- 文档同步：`tools/font-patch/README.md` 与 `tools/README.md` 增加 profile 用法、
  内置配方、能力边界、schema、多字体模块格式与限制。

### 验证

- 单测：新增 `tools/font-patch/tests/test_profile.py`，覆盖 profile 加载校验、
  `fc-match` 解析与错误处理（替换 family、缺斜体、缺命令）、角色规则匹配、CJK
  monospace fallback、`system-ui` 与别名添加、scope / exclude 过滤、多字体输出、
  TTC revision、emoji cmap 过滤、重复修补幂等、CLI `--list-profiles` /
  `--profile` 校验与 dry-run / 写入、profile 多字体模块 zip 与
  `customize.sh` / `post-fs-data.sh` 本地 shell 模拟。
- 全部 font-patch 测试：`python3 -m unittest discover -s tools/font-patch/tests -v`
  共 112 项通过（含原有 95 项）。
- 真实样本验证：用 crDroid GSI 镜像 + 宿主机字体执行
  `--profile linux-fontconfig --dry-run --json` 与实际写入临时 overrides：
  - 解析 3 个字体配置（`system/etc/font_fallback.xml`、`system/etc/fonts.xml`、
    `product/etc/fonts_customization.xml`）；
  - 生成 14 个字体输出（Roboto Medium/MediumItalic/Bold/BoldItalic、Noto Serif
    Medium/MediumItalic/Bold/BoldItalic、DejaVu Sans Mono Bold/BoldOblique、
    NotoSansCJK Medium/Bold TTC、NotoSerifCJK Medium/Bold TTC）；
  - `font_fallback.xml` 与 `fonts.xml` 中 sans-serif / serif / monospace / CJK
    sans / CJK serif 引用按角色改写，CJK 家族追加 `fallbackFor="monospace"` 的
    Bold CJK mono 回退，新增 `system-ui` family 与别名；`NotoSerifHentaigana`
    保持原样；
  - 所有输出字体 revision 为 `0x7FFFFFFF`，单 face 字体过滤了系统 emoji / 符号
    回退码点；实际输出 16 个文件、约 93.6 MiB，自检通过；
  - 源中原本缺失的 `NotoSerifKhmer-Regular.otf`、`NotoColorEmojiLegacy.ttf`
    按既有行为产生警告。
- 未在实机安装模块或刷机；模块多字体逻辑由合成设备来源、zip 自检与本地 shell
  模拟覆盖。

### 结论与边界

- Android 可实现按角色、语言、字重、样式区分的系统字体替换与 CJK 等宽回退，
  并可从宿主机 fontconfig 解析字体；profile 方案与内置 `linux-fontconfig` 已实现。
- KDE 字号（12pt / 10pt）、hinting / antialias / rgba 与动态字体匹配不能由字体
  XML 复现，需要 framework RRO、系统设置或渲染层修改，不在 font-patch 范围。
- profile 输出 TTC 只更新全部 face 的 `fontRevision`，不重建 TTC cmap；
  emoji / 符号 cmap 过滤仅作用于单 face 字体。
- `fc-match` 依赖宿主机字体与 fontconfig；缺少字体或斜体时直接报错。替换效果与
  模块挂载仍需在目标设备确认。

---

## font-patch 离线字体模块构建

日期：2026-12-29 23:54
状态：实现、单测与真实 OTA + GSI 离线验证完成。
目标目录：`tools/font-patch/`

### 目标

- 允许 `font-patch --module-zip` 使用本地离线来源（`--source` / `--ota` / `--gsi`）
  生成 Magisk / KernelSU 字体模块 zip，不再强制要求 `--from-device`。
- 离线模块与 `dev/build-device.sh` 使用的 OTA + GSI 输入一致，可在刷机前生成；
  设备来源 `--from-device` 行为保持兼容。
- 离线模块元数据（id / name / description / README）不写死机型、路径或序列号；
  优先从来源可读属性推导，支持 `--module-id` / `--module-author` 覆盖。
- 单字体 `--font` 与 profile 多字体模块保持两种格式，离线与设备来源共用同一套
  zip、脚本与校验逻辑。

### 实现

- `font_patch/sources.py`：
  - `Source` 新增脱敏的 `build_info`（`DeviceInfo`），与设备来源的 `device` 区分；
    离线来源的 `device` 仍为 `None`。
  - 新增本地来源属性读取 helper：从分区树读取 `build.prop` / `etc/build.prop` /
    `system/build.prop`，从 OTA `META-INF/com/android/metadata` 读取 `pre-device`
    等属性，从 GSI `inspect_gsi()` 属性读取构建信息；只保留既有 `DeviceInfo` 字段。
  - 混合 `--ota` + `--gsi` 来源合并时，设备身份字段（model / device / name /
    manufacturer / brand）优先取 OTA 元数据与 OTA 分区属性，构建字段（release /
    sdk / build id / fingerprint）优先取 GSI；即使 GSI 的 `skip_mount.cfg` 使
    OTA 分区未参与字体规划，仍可从 OTA 元数据推导目标设备身份。
  - 目录树、raw 分区镜像、OTA、GSI 来源都填充 `build_info`；无任何可读属性时为
    `None`，不编造设备信息。
- `font_patch/module.py`：
  - `plan_module()` 不再要求 `plan.source.device`；设备来源继续使用 `device`，
    离线来源使用 `device or build_info`。
  - `derive_module_id()` 支持 `info=None` 与 fallback：优先 `--module-id`，其次
    来源的 device / name / model，离线来源没有设备属性时回退字体 family 或
    profile 名，最终回退 `offline`。
  - 设备来源的 name / description / README 文案保持原行为；离线来源 name 与
    description 标明离线生成，description 不声称来自已连接设备，也不写入本机路径。
  - 模块 README 区分“来源设备”与“来源：…（离线来源）”；无属性时写“离线来源
    （本地 OTA / GSI / 分区树，未读取到设备属性）”；重新生成提示按来源区分设备命令
    与本地 `--ota ... --gsi ...` / `--profile ...` 命令。
  - 单字体与 profile 多字体继续共用既有 `module.prop`、`fonts.list` /
    `fonts.files`、`common.sh`、`customize.sh`、`post-fs-data.sh`、zip 写入与自检。
- `font_patch/cli.py`：
  - 移除 `--module-zip requires --from-device` 校验；保留 `--module-zip` 与
    `--name-clone` 互斥、`--module-id` / `--module-author` 依赖校验、路径与报告冲突
    校验。
  - 更新 `--module-zip` 帮助文本，说明支持本地来源与设备来源。
  - 本地来源省略 `--output` 时继续使用临时 overrides 目录，完成后删除。
- 文档同步 `tools/font-patch/README.md` 与 `tools/README.md`：补充离线模块用法、
  元数据推导规则、README / module.prop 行为与限制。

### 验证

- 单测：`python3 -m unittest discover -s tools/font-patch/tests -v` 共 119 项通过。
  - `test_device_module.py`：新增离线目录树 build props 推导、无属性回退、
    `--module-id` / `--module-author` 覆盖、离线单字体模块 zip 与 `customize.sh`
    硬链接模拟、离线 CLI dry-run / 实际写出与临时 overrides 清理；更新原
    `--module-zip` 参数校验测试。
  - `test_profile.py`：新增离线 profile 多字体模块 zip、`fonts.list` /
    `fonts.files`、`customize.sh` 硬链接与 `font.sha256` 模拟、离线 profile 无属性
    id 回退、CLI 离线 profile 模块 dry-run。
  - `test_font_patch.py`：新增混合 OTA + GSI 来源合并 OTA 身份与 GSI 构建信息测试。
- 真实 OTA + GSI 离线验证：使用 crDroid GSI 与本地 update-full OTA 输入，执行
  `--profile linux-fontconfig --ota ... --gsi ... --module-zip ... --dry-run --json`
  与实际写出：
  - dry-run：`source.device` 为 `None`，模块 id 为 `fontpatch_2022`，名称为
    `Font Patch: linux-fontconfig (2022)`，描述标明离线生成，14 个打包字体、23 个
    模块文件，未写 overrides 或 zip；
  - 实际写出：生成 14 个字体与 2 个修补后的 XML（`system/etc/font_fallback.xml`、
    `system/etc/fonts.xml`），模块 zip 23 个条目、78,095,232 字节，`testzip()`
    通过，条目 sha256 与报告一致，脚本权限均为 `0755`；
  - `module.prop` 含离线描述，README 含“离线来源”和离线重新生成命令、不含
    `--from-device`；`fonts.list` 为 14 行目标路径与打包字体映射，`fonts.files`
    为 14 个打包字体；
  - 解压到临时目录模拟安装：`customize.sh` 创建 14 个目标硬链接并写出 14 行
    `font.sha256`，`post-fs-data.sh` 在字体未变时正常退出且目标均存在。
- 未在实机安装模块、未刷机、未修改设备或用户数据。

### 结论与边界

- 本地 OTA / GSI / 目录树现在可以直接生成与设备来源同格式的字体模块 zip，
  刷机前即可产出；设备来源命令与元数据行为保持兼容。
- 离线元数据只使用来源中可读的脱敏属性；GSI 缺少机型字段时按可读字段回退，
  仍无属性时使用字体 / profile 名作为 id 基础并在 README 明示未读取到设备属性。
- 离线模块只反映生成时来源的分区布局与字体配置；刷入其他 ROM、分区布局或字体
  配置不同的设备前仍需重新生成。实际模块挂载与字体效果需在目标设备确认。

---

## font-patch profile 支持 product fonts_customization.xml 默认 UI

日期：2026-12-30 00:21
状态：实现、单测与真实 OTA + GSI 离线验证完成。

### 目标

- 让 font profile 规则可以命中 product `fonts_customization.xml` 中的默认 UI
  命名族，尤其是 `google-sans*` 与 `variable-*`。
- 支持规则匹配 `<family-list name="...">` 内部的匿名 `<family>`。
- 保持装饰主题字体默认不替换，继续由 `--theme-fonts` 显式开启。
- 修正 profile `add_families` 作用于 `fonts-modification` 根时缺少
  `customizationType="new-named-family"` 的问题。
- 更新内置 `linux-fontconfig` 配方、README、测试与开发记录。

### 实现

- `font_patch/profile.py`：
  - `Rule.matches()` 的 `family` 匹配在 `ref.family_name` 为空时回退到
    `ref.family_list_name`；直接 `<family name>` 保持原有匹配语义。
  - 这样 `google-sans-flex` 等 `<family-list>` 下无 name 的内层 `<family>`
    可以通过 family-list 名命中规则。
- `font_patch/profile_plan.py`：
  - 替换报告中的 `family` 在 `family_name` 为空时记录 `family_list_name`，
    便于识别 family-list 替换。
  - `add_families` 作用于 `fonts-modification` 根时写入
    `customizationType="new-named-family"`；`aliases` / `add_families` 仍可通过
    `config` glob 限定到 product 配置。
- `profiles/linux-fontconfig/profile.json`：
  - 新增 `google-sans*`、`variable-*` 到 `sans` 角色的规则；不映射到 `ui`
    （Noto Sans CJK SC），避免拉丁 UI 使用 CJK 字体和模块体积膨胀。
  - 时钟类 `google-sans-clock` / `google-sans-flex-clock` 仍受文件名 `clock`
    保护，不会替换。
- 文档同步 `tools/font-patch/README.md`：补充默认 UI 规则、family-list 匹配、
  `add_families` 的 `customizationType`、`config` 限定与字重收敛边界。

### 验证

- 单测：`python3 -m unittest discover -s tools/font-patch/tests -v` 共 123 项通过。
  - `test_profile.py`：新增 product `fonts_customization.xml` 合成 fixture；
    验证规则替换 `google-sans`、`google-sans-flex`（family-list）、
    `variable-body-large`，默认跳过装饰主题族与受保护时钟族；验证
    `--theme-fonts` 显式开启后主题族被替换；验证 `add_families` 在
    `fonts-modification` 下写入 `customizationType="new-named-family"` 且
    `aliases` 可按 `config` 作用于 product；验证 profile 模块 zip 包含
    `system/product/etc/fonts_customization.xml` 与 product 字体目标；验证内置
    `linux-fontconfig` 包含 `google-sans*` / `variable-*` 规则。
- 真实 OTA + GSI 离线验证：使用本地 update-full OTA 与 crDroid GSI 执行
  `--profile linux-fontconfig --ota ... --gsi ... --module-zip ... --dry-run --json`
  与实际写出：
  - dry-run：`source.device` 为 `None`，模块 id 为 `fontpatch_2022`，名称为
    `Font Patch: linux-fontconfig (2022)`；product `fonts_customization.xml` 有
    38 个默认 UI 族替换，2 个时钟族受保护跳过；共 18 个字体输出（14 个 system
    字体 + 4 个 product Roboto 字体）。
  - 实际写出：模块 zip 24 个条目、78,099,667 字节，`testzip()` 通过，sha256 与
    报告一致，脚本权限均为 `0755`；`fonts.list` 18 行、其中 4 个
    `system/product/fonts/font-patch-Roboto-*.ttf` 目标，`fonts.files` 14 行；
    模块打包字体 14 个，system 与 product 目标共享同一份打包字体。
  - product XML 含 152 处 `font-patch-` 引用；`GoogleSans-Regular.ttf` /
    `GoogleSansFlex-Regular.ttf` 不再被默认 UI 族引用，
    `GoogleSansClock-Regular.ttf`、`ios.ttf`、`ELRIOTT2.ttf` 等时钟 / 主题字体
    保持不变。
  - 解压到临时目录模拟安装：`customize.sh` 创建 18 个目标硬链接并写出 14 行
    `font.sha256`；`post-fs-data.sh` 返回 0，全部目标存在，其中 4 个 product
    目标存在。
- 未在实机安装新模块、未刷机、未修改设备或用户数据；设备当前仍运行此前安装的
  旧版 `fontpatch_2022` 模块。

### 结论与边界

- 现有 `fonts_customization.xml` 解析、规划与修补能力已可复用；本次仅补 profile
  规则匹配 family-list、`add_families` 的 `fonts-modification` 属性与内置配方
  规则，没有新增独立解析器。
- 默认 UI 映射到 Roboto 后，原可变字体 100–900 字重会按角色收敛为 500 / 700；
  装饰主题字体仍需 `--theme-fonts` 显式开启，且受规则匹配限制。
- 不同 OEM 的 product 默认 UI 族名可能不同，需要在 profile 中配置对应规则；
  新模块的实际挂载与字体显示效果仍需在目标设备安装并重启后确认。

---

## font-patch Bold profile 与 updatable 动态字体覆盖修复

日期：2026-12-30 14:05 ~ 14:50
状态：实现、单测、离线构建与实机验证完成。

### 目标

- 将内置 `linux-fontconfig` profile 从 Medium / Bold 改为全角色统一 Bold 700。
- 排查安装 Bold 模块后设置界面英文、数字仍为细体而中文为粗体导致的字重 /
  颜色深度不一致。
- 保持 profile 模式与单字体模式一致的 GMS updatable 字体保护行为。

### 排查与根因

- 现象：设置「关于设备」中纯中文标题为粗体，`Android 版本 17`、`crDroid 版本
  13.1`、IP、运行时间、百分比与状态栏数字仍为细体，同屏字重与墨色不一致。
- 第一版 Bold 模块用 VANILLA GSI 离线生成，`updatable.detected` 为空，没有生成
  `font-patch-updatable` 隐藏映射；设备实际运行 GAPPS GSI。
- 设备 `/data/fonts/config/config.xml` 保存 GMS updatable font 配置，其中
  `google-sans-flex` 指向 `/data/fonts/files/.../GoogleSansFlex-Regular.ttf`
  （weight 400）。框架默认 body / headline family 与 Settings 英文、数字均使用
  `google-sans-flex`；中文缺字回退到已替换的 Noto Sans CJK Bold，导致粗细混用。
- 改用 GAPPS GSI dry-run 后探测到 13 个 updatable PostScript 名，但只映射 11 个，
  `GoogleSans-Regular` 与 `GoogleSansFlex-Regular` 被误判为已覆盖。
- 根因在 `font_patch/profile_plan.py`：`_build_profile_updatable_family()` 调用
  `_existing_postscript_names()` 检查修补前的生效配置。`google-sans` /
  `google-sans-flex` 原本引用 `GoogleSans-Regular.ttf` /
  `GoogleSansFlex-Regular.ttf`；profile 重写后引用已改为
  `font-patch-Roboto-Bold.ttf`，但旧判断仍从源引用文件名推导出这两个名字并视为
  已覆盖，漏生成隐藏映射。
- 单字体模式此前已通过 revision 上限与隐藏映射处理同类问题；本次遗漏的是 profile
  重写后按修补前配置判断 updatable 覆盖。

### 实现

- `profiles/linux-fontconfig/profile.json`：11 个角色权重统一改为 `[700]`，描述
  更新为 Bold 默认；`test_profile.py` 同步内置 profile 权重断言。
- `font_patch/profile_plan.py`：
  - 新增 `_existing_profile_postscript_names()`，解析 `plan.patched_texts` 中修补后
    的活跃配置，并识别 `plan.outputs` 生成的字体文件；
  - 输出 `font-patch-*` 引用不再以源文件名推导 PostScript 名，仅保留显式
    `postScriptName` 或修补后仍指向存在源字体的未改写引用；
  - `_build_profile_updatable_family()` 改用该函数计算缺失名字。
- `tests/test_profile.py`：
  - `ProfileFixture` 增加合成 updatable provider；
  - 新增 `test_profile_updatable_mapping_covers_rewritten_source_names`，确认被重写
    的 `GoogleSans-Regular` / `GoogleSansFlex-Regular` 进入隐藏映射，未改写的
    `GoogleSansClock-Regular` 不重复映射，隐藏 family 写入 product 配置。
- `tools/font-patch/README.md`：同步 Bold 默认表、字重收敛边界、profile 重写后的
  updatable 覆盖说明与测试覆盖。

### 验证

- 单测：`python3 -m unittest discover -s tools/font-patch/tests -v` 共 124 项通过。
- 真实 OTA + GAPPS GSI 离线验证：
  - dry-run 探测 13 个 updatable PostScript 名并全部映射至
    `product/etc/fonts_customization.xml` 的 `font-patch-updatable`，目标字体
    `font-patch-Roboto-Bold.ttf`；
  - 生成模块 zip 18 个条目、40,153,851 字节，`testzip()` 通过，sha256
    `c3bf905d7ddfef58c52904a7480e457ec645c5469a8c9e479f787b11f5223e76`；
  - product XML 中 `font-patch-updatable` 包含全部 13 个显式 `postScriptName`，
    均指向 `font-patch-Roboto-Bold.ttf`，且该目标存在于模块 product 字体目录。
- 实机（经用户授权）：推送新 zip，用 `ksud module install` 覆盖
  `/data/adb/modules/fontpatch_2022` 并重启；未修改 `/data/fonts`，未执行
  `cmd font clear`。
  - `/data/fonts/files` 为空，`cmd font status` 显示 `Number of updated font
    files: 0`，`config.xml` 保留但未再加载动态字体文件；
  - `dumpsys font` 中无 `/data/fonts` 路径；`google-sans-flex` 仅剩一个命名族，
    指向 `/product/fonts/font-patch-Roboto-Bold.ttf`（weight / italic 700，
    `rev=32768.500`）；`font-patch-updatable` 隐藏族存在；
  - 设置「关于设备」截图确认 `Android 版本 17`、`crDroid 版本 13.1`、IP、运行
    时间、`0%`、Build 号与中文均为 Bold，字重与颜色深度一致。

### 结论与边界

- profile 重写源字体引用后，必须按修补后的生效配置判断 updatable 覆盖；按源配置
  会把已被替换掉的原文件名误判为仍存在，导致漏生成隐藏映射，被 GMS 动态字体覆盖。
- 隐藏映射依赖源内 updater APK 字体资源探测；用不含 GMS 的 VANILLA GSI 离线构建
  无法预知 GMS 独有 PostScript 名，应使用与设备一致的 GAPPS GSI 或设备来源。
- Bold 方案保留为 `linux-fontconfig` 正式默认，全部角色统一为 700。
