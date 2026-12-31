# font-patch — 用指定字体或字体 profile 生成 overrides

把一款自定义字体，或按角色分配的多款字体（字体 profile），铺进 Android 系统的
字体槽位，产出一个可直接交给 [`ota2fastboot --overrides`](../../README.md) 的目录。
工具只读分析来源、只写 overrides，不直接修改镜像、GSI 或 OTA。来源可以是本地
OTA / GSI / 目录树，也可以是已连接的 adb 设备；两种来源都可同时生成可直接安装的
Magisk / KernelSU 字体模块 zip，本地来源可在刷机前离线生成。

## 依赖

- Python 3.8+（仅标准库；sfnt / TTC 解析由工具自行实现）
- 无第三方字体工具依赖
- profile 中使用 `family` 角色的字体需要宿主机提供 `fc-match`（fontconfig）；
  使用 `faces` 显式字体文件路径的 profile 不依赖 fontconfig
- 从 `update-full` OTA 提取分区时，与转换器相同：`simg2img`、`brotli` 等按需提供
- `--from-device` 需要 `adb`，且目标设备已授权 USB 调试并在线；设备侧使用
  `getprop`、`pm`、`stat`、`readlink`、`zipinfo`、`unzip` 读取资源。读取受 SELinux
  保护的配置时，若设备上的 `su -c 'id -u'` 能非交互返回 0 会自动改用 `su -c`；
  否则只能读取 shell 可读的文件。

入口脚本会自行设置 `PYTHONPATH`，可在仓库任意位置运行：

```bash
./tools/font-patch/font-patch --help
```

## 默认字体

仓库自带的构建示例使用保时捷字体（`porsche-none.ttf`，即时钟不带冒号的 `none`
变体）。字体文件不进 git；`./dev/prepare-inputs.sh` 优先从
[ayss2188/porsche-font](https://github.com/ayss2188/porsche-font) 固定 release
`v4.6.0.1` 的 `porsche-font-718-v4.6.0.1.zip` 解出 `builtin/none.ttf` 到
`build/input/font-patch/`，同时校验 zip 与字体 sha256（只下载 718 包，不下载
multi/911/gt3）。上游失败时依次回退本机可能存在的 `releases/build-inputs/assets` 镜像（git 忽略，
新克隆没有）与 release `build-inputs` 存档，均按同一摘要校验。

来源：

- [ayss2188/porsche-font](https://github.com/ayss2188/porsche-font) —— 字体模块本体与
  release 打包；
- [ayss2188/custom-font-switcher](https://github.com/ayss2188/custom-font-switcher) ——
  导入并应用这些字体模块的切换器。

字体本身未随上游仓库声明许可，`name` 表为 `PorscheSans-Regular`，属于专有字体；
随 release 分发沿用上游项目的条件，不要假定可商用。换字体只需改 `--font`。

## 字体 profile

`--profile NAME|DIR` 使用 profile 按角色（无衬线、衬线、等宽、CJK 各语言等）
分配不同字体、字重、样式，并重写字体配置。`--profile` 与 `--font` 互斥；
`--list-profiles` 列出内置 profile。

- 内置 profile 位于 `tools/font-patch/profiles/<name>/profile.json`；
- 也可传一个包含 `profile.json` 的目录；
- `--profile` 不能与 `--name-clone`、`--face` 同用；`--ttc` 仅用于 `--font`
  单字体模式。

### 内置 `linux-fontconfig`

`linux-fontconfig` 把本机 Linux fontconfig / KDE 配方的核心字体选择移植到
Android：

| 角色 | 宿主字体 | 字重 / 样式 |
| --- | --- | --- |
| 拉丁 `sans-serif` | Roboto | Bold 700，含 Italic |
| 拉丁 `serif` | Noto Serif | Bold 700，含 Italic |
| 拉丁 `monospace` | DejaVu Sans Mono | Bold 700 + Bold Oblique |
| `system-ui` | Noto Sans CJK SC | Bold 700 |
| Android product 默认 UI（`google-sans*`、`variable-*`） | Roboto | Bold 700，含 Italic |
| CJK 无衬线（zh-Hans / zh-Hant / ja / ko） | Noto Sans CJK SC / TC / JP / KR | Bold 700 |
| CJK 衬线（同上语言） | Noto Serif CJK SC / TC / JP / KR | Bold 700 |
| CJK 等宽回退（`fallbackFor="monospace"`） | Noto Sans Mono CJK SC / TC / JP / KR | Bold 700 |

同时为 `system-ui` 补 named family，并添加 `ui-sans-serif`、`ui-serif`、
`ui-monospace`、`-apple-system` 等别名；在 product `fonts_customization.xml`
中把 `google-sans*` / `variable-*` 默认 UI 族替换为 Roboto，装饰主题字体仍默认
跳过，需要时加 `--theme-fonts`。字体通过 `fc-match` 从宿主机解析；宿主机缺少
对应字体或斜体时直接报错，不会静默替换成其他字体。

### 能力边界

Android 与 Linux fontconfig 的差异：

- 可复现：named family（`sans-serif` / `serif` / `monospace` / 自定义
  `system-ui`，以及 product `fonts_customization.xml` 中的 `google-sans*` /
  `variable-*` 默认 UI 族）、按语言标签的 CJK 回退家族、`fallbackFor`（包括
  `fallbackFor="monospace"`）、每个 `<font>` 的 weight / style / index、
  `<alias>` 名称别名、可变字体轴。
- 不能由字体 XML 复现：KDE 桌面字号（如 12pt / 10pt）、fontconfig 的
  hinting / antialias / rgba / 合成粗斜体策略，以及按请求动态匹配的桌面级
  规则；这些由 Android framework / Skia / 应用和系统设置决定。
- profile 替换 product 默认 UI 时按角色提供的字重 / 样式展开；原可变字体的
  100–900 字重会收敛到角色字重（`linux-fontconfig` 全部角色统一为 700）。不同
  OEM 的 product 默认 UI 族名可能不同，需在 profile 中配置匹配规则。

### profile.json

```json
{
  "name": "example",
  "description": "optional",
  "roles": {
    "sans": {
      "family": "Roboto",
      "weights": [500, 700],
      "styles": ["normal", "italic"]
    },
    "mono": {
      "faces": [
        {"path": "fonts/mono-bold.ttf", "face": 0, "weight": 700, "style": "normal"}
      ]
    }
  },
  "rules": [
    {"role": "sans", "family": "sans-serif", "fallback_for": "*"},
    {"role": "mono", "family": "monospace"}
  ],
  "fallbacks": [
    {
      "lang": "zh-Hans",
      "role": "mono",
      "fallback_for": "monospace",
      "match_filename": ["NotoSansCJK*"]
    }
  ],
  "add_families": [{"name": "system-ui", "role": "sans"}],
  "aliases": [{"name": "ui-sans-serif", "to": "system-ui"}]
}
```

- `roles`：`family` 通过 `fc-match` 解析 `weights`（默认 `[400, 700]`）与
  `styles`（默认 `["normal"]`）；`faces` 直接指定相对 profile 目录（或绝对）
  的字体文件、face index、weight、style。
- `rules`：按 `family`、`lang`（支持逗号分隔语言标签与 glob）、
  `fallback_for`（`*` 匹配任意值）与 `filename` 匹配 Android `<font>` 引用；
  `family` 匹配所属 `<family name>`，匿名 `<family>` 位于
  `<family-list name>` 下时匹配该 `family-list` 名；`filename` 也会匹配去掉
  `font-patch-` 前缀的输出名，便于重复修补。
- `fallbacks`：为指定语言补建 `fallbackFor` 字体项（例如 CJK 等宽回退）；
  仅在生效的 `font_fallback.xml`（没有时回退 `fonts.xml`）中添加。
- `add_families`：追加 named family（如 `system-ui`）；作用于
  `fonts_customization.xml` 时自动写入 `customizationType="new-named-family"`。
- `aliases`：追加 `<alias>`；`aliases` 与 `add_families` 都可用 `config` glob
  限定生效配置（例如 `product/etc/fonts_customization.xml`）。
- profile 输出字体统一以 `font-patch-` 前缀命名，不改写源字体；所有输出字体
  的 `head.fontRevision` 设为上限，TTC 会更新全部 face；单 face 字体按系统
  emoji / 符号回退字体过滤 cmap；XML 中替换项移除 `postScriptName` 并按角色
  展开为对应 weight / style。

## 快速开始

```bash
# 1. 已解出的 GSI / 系统目录树
./tools/font-patch/font-patch \
  --font ~/fonts/my-font.ttf \
  --source path/to/extracted-gsi \
  --output build/input/overrides \
  --dry-run

# 2. 与转换器一致：GSI 的 system + 官方 OTA 的 product/system_ext
./tools/font-patch/font-patch \
  --font ~/fonts/my-font.ttf \
  --ota path/to/PD2172F-...-update-full \
  --gsi path/to/gsi.img \
  --output build/input/overrides

# 3. 从已连接设备读取，并生成可安装的 Magisk / KernelSU 字体模块 zip
./tools/font-patch/font-patch \
  --font ~/fonts/my-font.ttf \
  --from-device \
  --output build/input/overrides-device \
  --module-zip build/out/modules/kernelsu/font-patch.zip \
  --dry-run --json

# 3b. 只生成模块 zip，不保留 overrides
./tools/font-patch/font-patch \
  --font ~/fonts/my-font.ttf \
  --from-device \
  --module-zip build/out/modules/kernelsu/font-patch.zip

# 3c. 用本地 OTA + GSI 离线生成模块 zip（刷机前，无需连接设备）
./tools/font-patch/font-patch \
  --profile linux-fontconfig \
  --ota path/to/PD2172F-...-update-full \
  --gsi path/to/gsi.img \
  --module-zip build/out/modules/kernelsu/font-patch.zip \
  --dry-run --json

# 4. 使用内置 profile（宿主机 fontconfig 配方）区分无衬线 / 衬线 / 等宽与 CJK
./tools/font-patch/font-patch --list-profiles
./tools/font-patch/font-patch \
  --profile linux-fontconfig \
  --gsi path/to/gsi.img \
  --output build/input/overrides-profile \
  --dry-run --json

# 5. 交给转换器
python3 -m ota2fastboot path/to/PD2172F-...-update-full \
  --gsi path/to/gsi.img \
  --overrides build/input/overrides \
  --avb-key ~/.config/iqoo-vivo-fastboot/avb.pem \
  --output ./out/PD2172F-...-with-font
```

第一次先加 `--dry-run`，确认选中的槽位和跳过原因符合预期。`--dry-run` 不写
overrides 目录，也不写模块 zip。

## 来源

`--source` 自动识别以下布局：

| 布局 | 识别方式 |
| --- | --- |
| `update-full` OTA 目录 | `META-INF/com/android/metadata` 或 `*.transfer.list` |
| GSI 镜像 | sparse / ext4 / EROFS 文件 |
| GSI 目录 | 目录内 `system.img` |
| 原始分区镜像 | 目录内 `system.img`、`product.img`、`system_ext.img` |
| 已解出目录树 | `system/etc`、`system/fonts`，或根下 `etc/` + `fonts/` |

也可以显式指定：

- `--ota DIR`：从 OTA 提取 `system`、`product`、`system_ext`；
- `--gsi IMG`：system 取自 GSI；
- `--ota DIR --gsi IMG`：system 取自 GSI。product / system_ext 默认取自 OTA；
  若 GSI 的 `skip_mount.cfg` 声明跳过这两个挂载点（并内嵌了
  `/system/product`、`/system/system_ext`），则改取 GSI 内嵌副本，因为运行时
  实际可见的就是它们。

OTA 分区只解到 `--work-dir`。默认目录由 `tempfile.mkdtemp` 在
`build/tmp/font-patch/` 下创建（`work-<随机串>`），结束后自动清理；
显式指定的 `--work-dir` 不会被自动删除，需要时自行清理。`--keep-work` 可保留默认目录。
源目录、GSI 和 OTA 始终只读。

GSI 内 `/product`、`/system_ext` 常是指向 `/system/...` 的符号链接。工具按逻辑
分区路径处理，输出仍写成 `product/`、`system_ext/`，由转换器负责映射回镜像。
混合来源时会读取 `system_ext/etc/init/config/skip_mount.cfg`，判断 GSI 是否在
first-stage 跳过挂载 OTA 的 `product` / `system_ext`；跳过时对应分区取自 GSI，
并在 plan 的 source note 中注明。

### 已连接设备

`--from-device [SERIAL]` 把一台在线的 adb 设备当作只读来源：

- 省略 `SERIAL` 时先看 `ANDROID_SERIAL`，否则要求恰好只有一台 `device` 状态的
  设备；多台设备需要显式传 `SERIAL`，离线或未授权设备会报告状态；
- 默认读取 `system`、`product`、`system_ext`，可用 `--partitions` 限制；设备上不
  存在的可选分区自动跳过，`system` 必须存在；
- 按真实物理路径探测分区：`/product`、`/system_ext` 是符号链接时沿
  `/system/product`、`/system/system_ext` 读取；若它们是独立挂载的顶层目录，则按
  顶层 `/product`、`/system_ext` 读取；
- 读取字体、配置与特权 APK 时只用只读命令：`getprop`、`cat`、目录 `stat`、
  `readlink`、`pm path`、`zipinfo -1`、`unzip -p`；不推送、不写设备、不修改
  `/data/fonts`，也不把设备字体整目录拉到本地；
- updatable 字体通过 `etc/permissions` 找到声明 `UPDATE_FONTS` 的包，再用
  `pm path` 定位活动 APK，在设备侧读取 `assets/` 字体资源并收集 PostScript 名；
- 设备属性（model、device、name、manufacturer、brand、release、sdk、build id）用于
  plan、报告和模块元数据；序列号只用于选择设备，不写入报告或模块。

## 替换范围

默认 `--scope main`：替换拉丁主字体与中文 / 日文 / 韩文字体。emoji、符号、
数学、时钟字体始终跳过。

| `--scope` | 替换 |
| --- | --- |
| `main`（默认） | 拉丁 + CJK（zh / ja / ko） |
| `latin` | 仅拉丁 |
| `cjk` | 仅 CJK |
| `all` | 拉丁 + CJK + 其他文字体系 |

其他规则：

- 文件名含 `emoji`、`symbol`、`math`、`clock`、`digit` 的槽位受保护，不替换；
- `fonts_customization.xml` 里的主题字体目录（如各种装饰字体）默认不替换，
  需要时加 `--theme-fonts`；
- 使用 `--include GLOB` / `--exclude GLOB` 做最后调整，可按逻辑路径或文件名匹配；
  `--include` 可强制加入普通槽位（含主题字体），但不会解除保护；
- 替换前用自定义字体的 `cmap` 检查该语言的代表码点，缺字形的槽位跳过并报告；
- 源中不存在的字体文件只记录、不凭空创建。

### emoji / 符号回退

保护槽位只是不替换对应文件；如果自定义字体自己覆盖了 emoji 或符号码点，
默认字体仍会优先用它，导致系统 emoji 字体被遮蔽。典型例子是地区旗帜：
自定义字体把 `U+1F1E6..U+1F1FF` 画成字母，旗帜就显示成 `T W`。

生成 overrides 时会从自定义字体的 `cmap` 删除“受保护 emoji / 符号字体实际
提供”的码点：

- 只处理 emoji / 符号 Unicode 范围，且只删除系统回退字体确实覆盖的码点；
- 不删除 ASCII，数字、空格、`#`、`*` 仍由自定义字体显示；
- `clock` / `digit` 字体不参与，避免锁屏时钟字体把普通数字抢走；
- 回退字体文件本身不改动。

报告里的 `fallback_codepoints` 是计划保留在系统字体上的码点数，
`dropped_codepoints` 是实际从自定义字体删除的数量。

## 字体与配置处理

### 轴

按自定义字体实际拥有的 `fvar` 轴过滤配置：

- 静态字体（无 `fvar`）：删除 `supportedAxes` 与所有 `<axis>`；
- 可变字体：只保留自定义字体存在的轴，重建 `supportedAxes`，删除其余轴。

例如目标字体只有 `wght 150–700` 时，配置里的 `wdth`、`ital`、`GRAD`、`opsz`
都会被移除。原先引用静态字体的槽位如果带 `weight`，会补一条对应的 `wght`
轴，避免只靠系统合成粗体。超出范围的轴值由系统钳制，效果需实机确认。

### TTC 槽位

默认 `--ttc wrap`：按配置引用的最大 `index` 把单 face 自定义字体包装成多 face
`.ttc`，所有 face 共享表数据，体积开销很小，配置无需改文件名。

`--ttc reference` 是备选：输出同名 `.ttf`，把配置里的 `.ttc` 引用改掉并删除
`index`。个别 ROM 或应用不认包装 TTC 时使用。

### name 克隆

默认关闭。开启 `--name-clone` 后，每个目标字体都会继承目标的身份 name 记录，
让 GMS 等按字体名核对的应用认为字体未变。代价是不同目标名产生不同字节，无法
硬链接，输出体积按槽位数量增长。

### 字体 revision 与 GMS updatable fonts

所有输出字体的 `head.fontRevision` 统一设为 `0x7FFFFFFF`（16.16 定点上限），
覆盖静态字体、cmap 过滤后的字体、TTC 包装与 `--name-clone`；独立 sfnt 会重算
表校验和与 `head.checkSumAdjustment`。

工具同时探测允许更新字体的应用：

- 扫描各分区 `etc/permissions` 中声明
  `android.permission.UPDATE_FONTS` 的包；
- 读取对应 `app/`、`priv-app/` APK 的 `assets/` 字体资源，收集 PostScript 名；
- 对当前生效的基础配置（system 的 `etc/font_fallback.xml`，没有该文件时回退
  `etc/fonts.xml`；product 的 `etc/fonts_customization.xml`）未覆盖的名字，在可
  承载 named family 的生效配置末尾追加一个唯一命名的隐藏
  `<family-list customizationType="new-named-family">`（默认
  `font-patch-updatable`，冲突时加数字后缀）；
- 每个缺失名字生成一个只含单个 `<font>` 的嵌套 `<family>`，用显式
  `postScriptName` 指向同分区已生成的替换字体；目标优先选非斜体、非 `.ttc`
  文件。这样基础配置中的预装 revision 高于 GMS 更新，已有更新会被拒绝，包含这
  些 PostScript 名的持久 family 也不再覆盖基础字体；
- 已有隐藏映射（具名 `family-list` 下不带属性的 `<family>` 中的
  `postScriptName` 字体）按隐藏映射处理，不作为普通字体槽位；重复以已修补设备为
  来源时保留其 `postScriptName` / `weight` / `style`，仅在目标字体改名时同步文件名，
  全部名字都已覆盖时不重复追加隐藏 family；出现新的缺失名字时才追加带数字后缀的
  新隐藏 family；
- profile 重写生效配置后，原本引用但已被改为 `font-patch-*` 输出的源字体名不再视为
  已覆盖，仍会进入隐藏映射，避免 GMS 用动态字体覆盖 profile 输出。

计划文本与 `--json` 报告包含 `updatable` 字段（探测与映射数量、所在配置、隐藏
family 名与目标字体）。`--dry-run` 不写输出，也会报告这些映射。`--json` 报告还包含
`source.device`（不含序列号）与可选的 `module` 字段，`--report` 写入同样的 JSON。

### 输出

```
<output>/
├── system/
│   ├── etc/fonts.xml
│   └── fonts/Roboto-Regular.ttf
├── product/
│   ├── etc/fonts_customization.xml
│   └── fonts/GoogleSans-Regular.ttf
└── system_ext/
    └── fonts/...
```

- 只含 `system`、`product`、`system_ext` 顶层目录，不写报告等额外顶层文件；
- 输出目录不能位于来源目录内部，避免写坏只读来源；
- 字节相同的字体尽量硬链接，避免 60 MiB 级字体按槽位膨胀；
- 只写出真正改过的 XML，未命中的配置不进入 overrides；
- 不写 SELinux xattr，由转换器按源文件的 `file_contexts` 统一处理。

### 模块 zip

`--module-zip FILE` 可与本地来源（`--source` / `--ota` / `--gsi`）或
`--from-device` 搭配：按来源的实际分区前缀打包成紧凑的通用 Magisk / KernelSU
模块 zip。本地来源可在刷机前离线生成，并与 `dev/build-device.sh` 使用的 OTA +
GSI 布局一致；设备来源保持原有行为。提供 `--output` 时同时写出 overrides；省略
`--output` 时只生成模块 zip，overrides 写入临时目录并在完成后删除，JSON 摘要不含
`output` 字段。模块 zip 路径必须在 `--output` 之外；已存在时需 `--force` 才会
覆盖，`--dry-run` 不写 overrides 或 zip。`--name-clone` 会为每个目标生成不同 name
表，无法共用一份字体，因此与 `--module-zip` 互斥并在打开来源前报错。

单字体模块（`--font`）：

```
font-module.zip
├── module.prop
├── README.md
├── common.sh             # 脚本共享的 sha256 与硬链接函数
├── customize.sh          # 安装时按 fonts.list 创建硬链接并记录字体 sha256
├── post-fs-data.sh       # 开机挂载前校验字体 sha256，变化时重建硬链接
├── fonts.list            # 要替换的模块内字体目标路径
├── font-patch.ttf        # 唯一打包的修补后字体（有 TTC 槽位时为 .ttc）
├── system/etc/fonts.xml
├── system/etc/font_fallback.xml
└── system/product/etc/fonts_customization.xml  # /product -> /system/product
```

profile 模块（`--profile`，每个输出字体单独打包）：

```
font-module.zip
├── module.prop
├── README.md
├── common.sh
├── customize.sh
├── post-fs-data.sh
├── fonts.list            # 每行：模块内目标路径<TAB>打包字体相对路径
├── fonts.files           # 打包字体相对路径清单
├── fonts/font-patch-...  # 每个输出字体一份，按目标路径硬链接
├── system/etc/font_fallback.xml
└── ...
```

若来源的 `/product`、`/system_ext` 是独立顶层分区，则配置对应模块顶层
`product/...`、`system_ext/...`。单字体模块只包含一份修补后的字体（已设置
`head.fontRevision`、过滤 cmap；有 `.ttc` wrap 槽位时为最大 face 数的 TTC 包装，
`--ttc reference` 时为普通 sfnt）；profile 模块按输出字体打包 `fonts/` 下的文件，
`fonts.list` 用制表符映射每个目标路径到对应打包字体，`fonts.files` 列出需要校验
的打包字体。两类模块都包含修补后的 `*.xml` 配置、`common.sh`、`customize.sh`、
`post-fs-data.sh`、`module.prop` 与 `README.md`；脚本由
`tools/font-patch/templates/` 下的模板渲染，共享函数在 `common.sh`；不含
`service.sh`、Xposed 或运行时 hook，也不使用 `/data/fonts`。

`customize.sh` 在 Magisk / KernelSU 安装模块时执行：读取 `fonts.list` 中的目标
路径，在 `$MODPATH` 下创建目录，然后为每个目标路径创建指向对应打包字体文件的硬链接，
并把打包字体的 sha256 记录到模块目录的 `font.sha256`（不在 zip 内，安装时生成）。
单字体模块的 `font.sha256` 为单行摘要；profile 模块为多行 `<sha256><TAB><字体路径>`。
因此必须在 Magisk Manager 或 KernelSU Manager 中安装 zip，不能只手工解压；`/data`
文件系统需支持硬链接。单字体 `fonts.list` 列出所有要替换的模块内字体路径；若单一
字体为 TTC 包装，普通 `.ttf` 目标路径也指向同一 TTC 内容（face 0），依赖 Android
按字体内容解析。profile 模块的 `fonts.list` 为 `目标路径<TAB>打包字体路径`，
`fonts.files` 列出每个打包字体。

### 简单更换字体

`post-fs-data.sh` 在 Magisk / KernelSU 的 `post-fs-data` 阶段、模块文件挂载之前
执行：比较模块目录中打包字体文件与 `font.sha256` 记录的 sha256；一致时直接退出，
不一致或记录缺失时按 `fonts.list` 重新创建全部目标硬链接并更新记录。设备侧使用
`sha256sum`（找不到时回退 `/system/bin/sha256sum`），没有该命令时安装阶段会警告，
开机校验跳过，模块仍按安装时的硬链接工作。

因此更换字体只需：

1. 在已安装模块目录中用新字体替换打包字体文件（单字体模块如 `font-patch.ttc`，
   profile 模块如 `fonts/font-patch-...`），保持文件名不变；
2. 重启设备，`post-fs-data.sh` 会在挂载前自动重建清单中所有目标字体的硬链接。

新字体需与原字体格式兼容：生成时使用 `.ttc` 包装的模块配置里可能含 `index`，
替换成单 face 字体可能导致多 face 槽位异常；此类情况应重新用 `font-patch` 生成
模块。此功能不修改 `/data/fonts`，也不提供运行期 UI 或 `service.sh`。

`module.prop` 由探测结果生成：

- `id`：设备来源为 `fontpatch_` 加 `ro.product.device` 规范化结果，缺失时回退
  model / name；离线来源从可读 build props 推导（OTA 元数据、GSI 或分区
  `build.prop`），无设备属性时回退字体 family / profile 名；必须至少两个字符且
  以字母开头，仅含字母、数字、`.`、`_`、`-`；
- `name` / `description`：包含字体 family 或 profile 名与推导出的设备 model /
  device；离线来源描述注明来自本地 OTA / GSI / 分区来源，不冒充已连接设备；
- `version` / `versionCode`：取工具版本号；
- `author`：优先取 git `remote.origin.url` 的仓库 owner，其次 git `user.name`；
- 所有字段不会写入序列号、本机路径，也不允许残留 `<owner>` 占位符；
- 可用 `--module-id ID`、`--module-author NAME` 覆盖 id / author，二者依赖
  `--module-zip`。

模块 README 列出 id、版本、来源设备或离线来源、分区路径映射、包含文件、替换目标
与安装/回滚步骤；来源无设备属性时明确标注未读取到设备属性。安装时在 Magisk
Manager 或 KernelSU Manager 中选择从存储安装 zip 并重启；卸载或禁用后重启即可
回滚。zip 内条目有 CRC、路径与生成文件字节自检，写入过程使用同目录临时文件后原子
替换。zip 压缩后大小主要来自一份字体，不随目标槽位数量线性增长。

## 参数

| 参数 | 说明 |
| --- | --- |
| `--font FILE` | 单字体模式；TTF / OTF / TTC；与 `--profile` 二选一 |
| `--profile NAME\|DIR` | 使用字体 profile；内置名称或含 `profile.json` 的目录；与 `--font` 互斥 |
| `--list-profiles` | 列出内置 profile 后退出 |
| `--output DIR` | overrides 输出目录；未使用 `--module-zip` 时必填，空目录或不存在，非空需 `--force` |
| `--source PATH` | 自动识别 OTA / GSI / 镜像目录 / 已解出目录树 |
| `--ota DIR` | 显式指定 `update-full` OTA |
| `--gsi IMG` | 显式指定 GSI；与 `--ota` 组合时只提供 system |
| `--from-device [SERIAL]` | 以已连接 adb 设备为只读来源；与 `--source` / `--ota` / `--gsi` 互斥 |
| `--module-zip FILE` | 写出紧凑的 Magisk / KernelSU 模块 zip（单字体或 profile 多字体 + 安装时硬链接 + 开机按 sha256 校验重建）；支持本地 `--source` / `--ota` / `--gsi` 与 `--from-device`，必须在 `--output` 之外，且与 `--name-clone` 互斥；可省略 `--output` |
| `--module-id ID` | 覆盖模块 `module.prop` 的 id；依赖 `--module-zip` |
| `--module-author NAME` | 覆盖模块 `module.prop` 的 author；依赖 `--module-zip` |
| `--scope main\|latin\|cjk\|all` | 替换范围，默认 `main` |
| `--face N` | `--font` 是 TTC 时选第几个 face，默认 0；不能与 `--profile` 同用 |
| `--ttc wrap\|reference` | `--font` 模式下 `.ttc` 槽位填法，默认 `wrap`；profile 自行管理 TTC 引用 |
| `--name-clone` | 复制目标字体的 name 表；默认关闭，与 `--module-zip`、`--profile` 互斥 |
| `--theme-fonts` | 同时替换 `fonts_customization.xml` 中的主题字体目录；profile 下仍受规则匹配限制 |
| `--include GLOB` | 额外纳入槽位，可重复 |
| `--exclude GLOB` | 排除槽位，可重复 |
| `--partitions LIST` | 处理哪些分区，默认 `system,product,system_ext` |
| `--work-dir DIR` | 解包临时目录；显式指定时不会自动删除 |
| `--keep-work` | 保留解包结果 |
| `--dry-run` | 只打印计划，不写 overrides 目录或模块 zip |
| `--json` | stdout 输出机器可读摘要 |
| `--report FILE` | 把摘要写到输出目录之外，且不能与 `--module-zip` 为同一文件；省略 `--output` 时仅需避免与 `--module-zip` 同文件 |
| `--force` | 允许写入非空输出目录，并覆盖已有模块 zip |
| `--verbose` | 列出逐文件细节 |

## 测试

不依赖设备、网络或大字体样本：

```bash
python3 -m unittest discover -s tools/font-patch/tests -v
```

测试使用合成的最小 sfnt / TTC、字体配置和目录树，覆盖：

- sfnt / TTC 解析、cmap format 4 / 12、`fvar` 轴、name 合并、校验和；
- `head.fontRevision` 读写、updatable 字体 APK 探测、隐藏映射生成与输出自检；
- 配置解析与轴 / `index` / `postScriptName` 改写；
- 保护槽位、四种 scope、字形覆盖、include / exclude、主题字体；
- overrides 结构、硬链接、name 克隆、`--force`、dry-run 与 JSON 报告；
- 混合来源的 `skip_mount.cfg` 解析与 GSI 内嵌 product / system_ext 选择；
- mock adb 的设备选择、root 探测回退、缓存树与符号链接解析、设备分区前缀映射、
  设备侧 updatable APK 字体探测；
- profile 加载校验、`fc-match` 解析与错误处理、角色规则匹配、family-list 匹配、
  product `fonts_customization.xml` 默认 UI 替换与主题字体跳过、`add_families`
  的 `customizationType`、CJK monospace fallback、`system-ui` 与别名添加、
  profile 重写后 updatable 隐藏映射、重复修补幂等性、多字体输出与 TTC revision；
- `--from-device` / 本地来源 / `--module-zip` / 模块元数据参数校验、单字体与
  profile 多字体模块 zip、离线 build props 元数据推导与无属性回退、
  省略 `--output` 的仅模块生成与 dry-run、临时 overrides 清理、
  `common.sh` / `customize.sh` / `post-fs-data.sh` 模板渲染、`fonts.list` 与
  `customize.sh` 安装时硬链接模拟、`font.sha256` 记录与 `post-fs-data.sh`
  开机校验/换字体重建硬链接模拟、模块路径/元数据/CRC/覆盖自检、
  已有隐藏映射重复修补幂等性。

真实样本验证需要本机已有解出的 GSI / OTA，或一台已连接的 adb 设备：

```bash
./tools/font-patch/font-patch \
  --font path/to/font.ttf \
  --source path/to/extracted-gsi \
  --output build/input/overrides-gsi \
  --dry-run --json

./tools/font-patch/font-patch \
  --font path/to/font.ttf \
  --from-device \
  --output build/input/overrides-device \
  --module-zip build/out/modules/kernelsu/font-patch.zip \
  --dry-run --json

./tools/font-patch/font-patch \
  --profile linux-fontconfig \
  --ota path/to/update-full \
  --gsi path/to/gsi.img \
  --module-zip build/out/modules/kernelsu/font-patch.zip \
  --dry-run --json
```

从设备生成时，`--dry-run` 只读取设备并报告计划与模块元数据，不安装模块，也不修改
设备；从本地来源离线生成时只读取 OTA / GSI / 目录树，不接触设备。

## 参考项目

本工具的设计参考了以下项目，但不直接复用其运行时代码：

| 项目 | 参考内容 |
| --- | --- |
| [PymStu/FontLayers](https://github.com/PymStu/FontLayers) | 区分 `font_fallback.xml` 与 `fonts_customization.xml`；静态字体要剥离 `axis` 声明；保留其他语言与 emoji 的回退家族，避免缺字变方块。 |
| [ayss2188/porsche-font](https://github.com/ayss2188/porsche-font) | 按设备真实存在的字体槽替换；`slots.sh` 的槽位发现、`ttcwrap.sh` 的多 face TTC 包装、`nameclone.sh` 的 name 表克隆思路；保时捷字体样本。 |
| [ayss2188/custom-font-switcher](https://github.com/ayss2188/custom-font-switcher) | 按字体实际字符覆盖范围决定替换范围；只替换真实存在的槽位；默认保护 emoji、符号、时钟等高风险槽位；区分可变字体与静态字体的处理。 |

这些项目是 Magisk / KernelSU 运行期模块；本工具只借鉴其字体配置与槽位处理思路：
产物通常是交给 [`ota2fastboot --overrides`](../../README.md) 的构建期目录，本地或
设备来源都可按来源分区布局打包成独立模块 zip：安装时运行 `customize.sh` 创建字体
硬链接，开机挂载前由 `post-fs-data.sh` 按需校验字体 sha256 并重建硬链接，不含
`service.sh` 或运行时 hook。

## 限制

- 不同 ROM 的字体配置结构可能不同；工具遇到非 `familyset` /
  `fonts-modification` 根元素、或含命名空间的文档会跳过并警告，不硬改。
- XML 会重新序列化：注释内容保留，空白与属性顺序可能变化，功能不受影响。
- 只检查代表码点，不保证生僻字、扩展区 CJK 或所有 emoji 变体都有字形；
  缺字时由系统回退链处理。
- 输出不处理字体缓存、应用内置字体；updatable 字体名仅从源内特权 APK 的字体资源
  探测，只读不修改 APK。
- GMS 后续升级若引入源 APK 中不存在的新 PostScript 名，构建期无法预映射，需要重新
  运行工具构建；已有的同名字体更新仍会因 revision 上限被拒绝。
- 隐藏 named family 会作为额外的系统 Typeface 名称存在，不被其他配置引用，也不
  影响标准回退链。
- `--from-device` 依赖 adb 与设备可读的 `/system`；没有可用 `su` 时，受 SELinux
  保护的配置可能读取失败并按警告跳过，特权 APK 的 updatable 字体名也可能探测不到。
- 设备侧 `pm path` 返回的是当前活动 APK（可能位于 `/data/app` 的更新版本），字体名
  集合以设备当时安装的包为准；缺失 `zipinfo` / `unzip` 的旧设备无法读取 APK 内部
  字体资源。
- 模块 zip 按生成时的来源分区布局与字体配置打包；换 ROM、重新分区或 GMS 更新
  字体后需要重新生成。模块挂载与字体生效由 Magisk / KernelSU 负责，模块内不提供
  `service.sh` 或运行时 hook；安装时依赖 `/data` 文件系统硬链接支持，必须通过
  Magisk / KernelSU Manager 安装，手工解压不会生成目标字体硬链接。
- 开机校验依赖设备 `sha256sum` 与 `post-fs-data` 脚本执行时机；不支持
  `post-fs-data.sh` 或缺少 `sha256sum` 的环境无法自动检测换字体。替换后的字体需
  与模块生成时的字体格式 / TTC face 数兼容，否则应重新生成模块。
- 单一模块字体为 TTC 包装时，普通 `.ttf` 目标路径会指向 TTC 内容（face 0），实际
  挂载效果需在目标设备确认；不接受该做法时可用 `--ttc reference` 生成普通 sfnt。
- profile 的 `fc-match` 解析依赖宿主机字体与 fontconfig 配置；换宿主机或缺少对应
  字体 / 斜体时会报错，需要在运行环境安装相应字体。
- profile 输出的 TTC 只更新全部 face 的 `fontRevision`，不重建 TTC 的 cmap；
  emoji / 符号 cmap 过滤只作用于单 face 输出字体。
- profile 无法复现 Linux fontconfig / KDE 的桌面字号、hinting / antialias / rgba
  与动态匹配策略；只能复现字体家族、字重、样式、语言回退与别名。
- TTC 包装、name 克隆和轴钳制效果需在目标设备上确认；实现与验证记录见
  [font-patch 任务记录](../../docs/records/font-patch/record.md)。
