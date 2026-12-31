# gsi-adapt — 为 GSI 补齐机型相关的系统资源

把 GSI 里的通用占位资源替换成本机固件的真实值，产出一个可直接交给
[`ota2fastboot --overrides`](../../README.md) 的目录。工具只读分析 GSI 与设备快照、
只写 overrides，不直接修改镜像、GSI 或 OTA。

当前按组件类别组织：`overlay`、`props`、`apk`、`files`。同一个功能可以同时出现在不同
类别中，例如 `ims` 既有 `props` 组件（写 `gsi-adapt-ims.rc`），也有 `apk` 组件（把
IMS APK 释放到 `product/app`）。

- `overlay`：改 `framework-res` 资源，按功能各生成一个独立 overlay APK：
  - `power`：`res/xml/power_profile.xml`。GSI 的该文件基本是 AOSP 占位值，会让耗电
    统计、mAh 换算和“预计可用时间”严重失真。
  - `display`：自动亮度曲线、亮度→背光映射、熄屏 Doze 亮度与 AOD 开关可用性。
    GSI 的曲线为空导致自动亮度不可用；亮度映射为空会让亮度条最低时屏幕全黑；
    `config_screenBrightnessDozeFloat=0.0` 会让熄屏指纹/AOD 过暗，
    `config_dozeAlwaysOnDisplayAvailable=false` 会让系统设置隐藏 AOD 开关。
  - `fod`：`config_udfps_sensor_props` 及 `values` 里的熄屏 UDFPS 开关
    （`config_screen_off_udfps_enabled`、`config_screen_off_udfps_default_on`）。
    GSI 的该数组为空，framework 把 HIDL 指纹识别成后置传感器，SystemUI 因此不显示
    屏下指纹图标、不注册 UDFPS 触摸；两个布尔默认关闭熄屏指纹图标与 DozeService
    的默认启动条件。
  - `framework`：原厂 framework 设备配置（导航栏、5G 能力标志、蓝牙功耗参数、
    pinner 文件列表、屏幕圆角、状态栏高度与挖孔路径）。
  - `wifi`：原厂 Wi-Fi 资源（6GHz、SAE H2E、SoftAP 6GHz/11ax/beamformer、后台扫描、
    ACS、TCP buffers），目标包 `com.android.wifi.resources`、targetName
    `WifiCustomization`。
- `props`：在 `product/etc/init` 按分类各写一个 init 脚本，开机预设任意静态属性
  （如原厂 `ro.vivo.os.version=6.0`、IMS 的 `persist.dbg.*` 与 PHH 多摄开关），
  供 vendor HAL 在初始化时读取；可选 `boot_completed` 在开机完成后执行命令，可选
  `scripts` 把 profile 内的辅助脚本以 0755 发布到 overrides（例如预置 TrebleApp 偏好）。
- `apk`：把指定来源的 APK 释放到 overrides 的指定目录。当前 `ims` 组件把高通 IMS 栈
  （`org.codeaurora.ims`）装进 `product/app`，并用 `props.ims` 预设 `persist.dbg.*`，
  让“4G Calling / VoLTE”开关一开机就在。APK 来源路径写在 profile 里，默认指向
  `build/input/gsi-adapt/org.codeaurora.ims.apk`（随 `build-inputs` 存档分发，
  不提交进 git），可用 `--ims-apk` 覆盖。
- `files`：把 profile 内的静态文件按目标路径复制到 overrides（默认 0644）。当前 `nfc`
  组件把原厂 NFC feature 权限 XML 放到 `system/etc/permissions`，并用
  `vendor/etc/libnfc-nxp.conf` 关闭 Mifare reader（`MIFARE_READER_ENABLE=0x00`），
  避免带 Mifare Classic target 的卡片卡在 NDEF 检测。

除 `wifi` 外，各 overlay 改的都是 `framework-res` 资源（`wifi` 改
`com.android.wifi.resources`），按功能各生成一个 overlay APK，包名格式为
`io.github.<owner>.<project>.overlay.<feature>.<model>`。owner 与 project 从
git remote 动态推导（无 remote 时用通用回退值），model 从 profile 名动态推导，均可用
`--namespace-owner` / `--namespace-project` / `--model` 覆盖；profile 的 overlay
组件可写 `package` 显式固定包名，也可写 `target_package` / `target_name` 指定目标
包与 overlayable 名称（默认 `android`）。按功能分开后可以单独启用或禁用某一类覆盖。

## 依赖

- Python 3.8+（仅标准库）
- `aapt2`、`apksigner`：编译与签名 overlay APK，来自 Android SDK build-tools
  （Arch：`android-sdk-build-tools`）
- `keytool`：首次生成自签名签名密钥，来自 JDK
- 可选 `dump.erofs` / `debugfs`：从镜像里取出 `framework-res.apk` 时使用
- 可选 `gh`：`dev/prepare-inputs.sh` 下载 release 存档时优先使用

入口脚本会自行设置 `PYTHONPATH`，可在仓库任意位置运行：

```bash
./tools/gsi-adapt/gsi-adapt --help
./tools/gsi-adapt/gsi-adapt --list-profiles
```

## 构建输入从哪来

输入分三类，不要手工散放：

| 类别 | 文件 | 处理 |
| --- | --- | --- |
| 可从基线提取 | `framework-res.apk` | 脚本从 GSI 提取 |
| 与设备无关、不可提取 | `org.codeaurora.ims.apk` | 仅从 `build-inputs` 存档获取：优先本地 `releases/build-inputs/assets` 镜像，其次 release 包 |
| 设备属性快照 | `props-*.txt` | 默认由 OTA vendor 与 GSI 合成；`--from-device` 改抓真机 |

一条命令备齐：

```bash
./dev/prepare-inputs.sh                # 缺什么补什么
./dev/prepare-inputs.sh --from-device  # 属性快照改从 adb 抓取
./dev/prepare-inputs.sh --check        # 只检查，不写文件
./dev/prepare-inputs.sh --fetch-firmware --fetch-gsi GAPPS  # 可选：拉取固件与 GSI
./dev/prepare-inputs.sh --gsi-variant VANILLA                # 改用 VANILLA GSI
```

默认落在 `build/input/gsi-adapt/`（git 忽略）：

```
build/input/gsi-adapt/
├── framework-res.apk            # 从 GSI 的 /system/framework/ 提取
├── props-pd2172f-a17.txt        # 合成的属性快照，无需连手机
└── org.codeaurora.ims.apk       # build-inputs 存档
```

属性快照默认只含 profile 匹配所需的键（平台、VNDK、指纹、机型、GSI 版本），
由 OTA 的 `vendor` 分区与 GSI 的 `product/etc/build.prop` 合成，因此没有设备也能
构建。需要完整快照（报告里能看到 `persist.dbg.*` 等运行期属性）时加
`--from-device`，脚本会清空序列号与 SIM 身份后再落盘。

基线默认是 `PD2172F_EX_A_15.3.19.0.W30.V000L1` 与
`crDroid-13.1-GSI_treble_arm64-ab-GAPPS-20261202.img`，可用
`prepare-inputs.sh --gsi-variant GAPPS|VANILLA` 切换 GSI 变体，或用
`OTA_PACKAGE` / `GSI_IMAGE` 覆盖路径。IMS APK 用 `RELEASE_TAG` /
`IMS_APK_NAME` 覆盖。

`org.codeaurora.ims.apk` 只随 `build-inputs` 存档分发，不走上游直连：它由
TrebleApp 在运行时下载，无法从 OTA 或 GSI 里提取，而上游 `treble.phh.me/stable/`
是滚动目录；`prepare-inputs.sh` 优先复用本机可能存在的
`releases/build-inputs/assets` 镜像（git 忽略，新克隆没有），缺失时再下载 release
`build-inputs` 的 `build-inputs.tar.gz` 并按固定 sha256 校验。其余输入可由本地基线生成，或由
`prepare-inputs.sh` 从各自固定上游获取（基线本身可用 `--fetch-firmware` /
`--fetch-gsi` 可选拉取）。

## 快速开始

```bash
# 0. 备齐输入
./dev/prepare-inputs.sh

# 1. 只读对比：确认 profile 与设备匹配、看清会改哪些值
./tools/gsi-adapt/gsi-adapt probe \
  --profile pd2172f-a16-crdroid \
  --device-props build/input/gsi-adapt/props-pd2172f-a17.txt \
  --framework-res build/input/gsi-adapt/framework-res.apk

# 2. 预演构建
./tools/gsi-adapt/gsi-adapt build \
  --profile pd2172f-a16-crdroid \
  --device-props build/input/gsi-adapt/props-pd2172f-a17.txt \
  --framework-res build/input/gsi-adapt/framework-res.apk \
  --output ./overrides \
  --dry-run

# 3. 真正构建（IMS APK 来源已写在 profile 的 apk 组件里；--ims-apk 可覆盖）
./tools/gsi-adapt/gsi-adapt build \
  --profile pd2172f-a16-crdroid \
  --device-props build/input/gsi-adapt/props-pd2172f-a17.txt \
  --framework-res build/input/gsi-adapt/framework-res.apk \
  --output ./overrides \
  --report ./overrides-report.md

# 4. 交给转换器
python3 -m ota2fastboot path/to/PD2172F-...-update-full \
  --gsi path/to/gsi.img \
  --overrides ./overrides \
  --avb-key ~/.config/iqoo-vivo-fastboot/avb.pem \
  --output ./out/PD2172F-...-adapted
```

`probe` 与 `build` 都会先用 `--device-props` 校验机型与 GSI。不匹配时默认报错退出；
确认要强行继续时加 `--allow-mismatch`。

`--framework-res` 必须是**该 GSI** 的 `framework-res.apk`：它同时作为
`aapt2 link -I` 的 framework，用来保证 overlay 里的资源 ID 与目标一致。
只构建 `--domain props`、`--domain apk` 或 `--domain files`（或 `--domain ims` 这类
不含 overlay 的组件）时不需要它。

## 输出

```
overrides/
├── product/overlay/
│   ├── io.github.<owner>.<project>.overlay.power.<model>.apk
│   ├── io.github.<owner>.<project>.overlay.display.<model>.apk
│   ├── io.github.<owner>.<project>.overlay.fod.<model>.apk
│   ├── io.github.<owner>.<project>.overlay.framework.<model>.apk
│   └── io.github.<owner>.<project>.overlay.wifi.<model>.apk
├── product/app/org.codeaurora.ims/
│   └── org.codeaurora.ims.apk
├── product/bin/gsi-adapt-camera-prefs.sh
├── product/bin/gsi-adapt-blur-prefs.sh
├── product/bin/gsi-adapt-ims-prefs.sh
├── product/bin/gsi-adapt-nfc-unfreeze.sh
├── product/etc/init/gsi-adapt-ims.rc
├── product/etc/init/gsi-adapt-camera.rc
├── product/etc/init/gsi-adapt-blur.rc
├── product/etc/init/gsi-adapt-stock.rc
├── product/etc/init/gsi-adapt-nfc.rc
├── system/etc/permissions/
│   ├── android.hardware.nfc.xml
│   ├── android.hardware.nfc.hce.xml
│   ├── android.hardware.nfc.hcef.xml
│   ├── android.hardware.nfc.ese.xml
│   ├── android.hardware.nfc.uicc.xml
│   ├── android.software.nfc.beam.xml
│   └── com.nxp.mifare.xml
└── vendor/etc/libnfc-nxp.conf
```

`product/etc/init` 下的脚本跟随 profile 的 `props` 组件分类：内置 profile 的 IMS、
相机、模糊开关、NFC 与通用原厂属性各生成一个 rc 文件，互不混写。`props.ims`、
`props.camera`、`props.blur` 的 `scripts` 各发布一份
`product/bin/gsi-adapt-<name>-prefs.sh`，供对应 rc 在 `sys.boot_completed=1` 后
更新 TrebleApp 偏好；`props.nfc` 发布 `product/bin/gsi-adapt-nfc-unfreeze.sh`，
在开机完成后自动启用 `com.android.nfc` 并处理旧包解析缓存。

静态 overlay 随 `product` 分区开机自动启用，不需要 `cmd overlay`，也不占用户数据。
包名由 git 推导的 `<owner>.<project>` 与机型、功能段组成（可用
`--namespace-owner` / `--namespace-project` / `--model` 覆盖），优先级由对应
overlay 组件的 `priority` 决定。

`build --domain` 的语义：按组件类别或组件名筛选。`overlay` / `props` / `apk` / `files`
分别构建该类别全部组件；`power` / `display` / `fod` / `framework` / `wifi` 只构建对应
overlay；`nfc` 同时构建 NFC 静态文件与解冻脚本；`ims` 同时选中 `props.ims` 与
`apk.ims`；`all`（默认）构建 profile 里的全部组件。

`--report FILE` 写一份 Markdown 报告（改了哪些键、当前值、目标值、警告）；
`--json` 让 `probe` / `build --dry-run` 输出机器可读结果。

## profile

内置 profile 在 `profiles/<名称>/` 下。`profile.json` 只保留元数据、校验规则和
`components` 列表，组件数据拆到独立文件：

```
profiles/pd2172f-a16-crdroid/
├── profile.json
├── overlay/
│   ├── power.json
│   ├── display.json
│   ├── fod.json
│   ├── framework.json
│   └── wifi.json
├── props/
│   ├── ims.json
│   ├── camera.json
│   ├── blur.json
│   ├── stock.json
│   └── nfc.json
├── configs/
│   └── libnfc-nxp.conf       # NFC vendor 配置
├── permissions/             # NFC feature 权限 XML
└── scripts/
    ├── treble-pref.sh
    └── nfc-unfreeze.sh
```

```jsonc
{
  "name": "pd2172f-a16-crdroid",
  "description": "...",
  "device": {                 // 机型校验
    "platforms": ["taro", "sm8450"],        // ro.board.platform
    "vndk": "32",                           // ro.vndk.version
    "fingerprints": ["iQOO/2022i/2022:12/*"], // ro.vendor.build.fingerprint
    "models": ["I2022", "2022"]             // ro.product.* 中出现任一即可
  },
  "gsi": {                    // GSI 校验
    "releases": ["16", "17"],
    "sdks": ["36", "37"],
    "crdroid_versions": ["16.", "17."],
    "crdroid_build_versions": ["12.", "13."]
  },
  "components": [             // 按顺序处理；每项用 type 分类、name 标识
    {
      "type": "overlay",      // overlay / props / apk / files
      "name": "power",        // 同名可出现在不同类别，例如 ims
      "format": "power",      // overlay 渲染格式：power / display / fod / resources
      "source": "overlay/power.json", // 相对 profile 目录的资源文件
      "priority": 500,        // 可选，默认 500
      "package": "...",       // 可选：显式固定包名（默认从 git + 机型 + 名称推导）
      "target_package": "android", // 可选：目标包，默认 android
      "target_name": "WifiCustomization" // 可选：overlayable 名称
    },
    {
      "type": "props",
      "name": "ims",          // 输出 product/etc/init/gsi-adapt-ims.rc
      "source": "props/ims.json" // 扁平 `键: 值` JSON 对象
    },
    {
      "type": "props",
      "name": "blur",
      "source": "props/blur.json",
      "restore": {            // 可选：属性被写成这些值时，用 on property 触发器改回目标值
        "persist.sys.phh.sf.background_blur": ["kawase"]
      },
      "boot_completed": [     // 可选：sys.boot_completed=1 后执行的 init exec 命令
        {
          "seclabel": "u:r:phhsu_daemon:s0", // 可选；写 user/group 时必填
          "user": "root",                    // 可选
          "args": [                          // 必填；首项为绝对路径
            "/system/bin/phh-prop-handler.sh",
            "persist.sys.phh.sf.background_blur"
          ]
        },
        {
          "seclabel": "u:r:phhsu_daemon:s0",
          "user": "root",
          "args": [
            "/product/bin/gsi-adapt-blur-prefs.sh",
            "string",
            "key_display_sf_blur_algorithm",
            "disabled"
          ]
        }
      ],
      "scripts": {            // 可选：overrides 内目标路径 -> profile 内脚本路径，输出 0755
        "product/bin/gsi-adapt-blur-prefs.sh": "scripts/treble-pref.sh"
      }
    },
    {
      "type": "apk",
      "name": "ims",
      "source": "build/input/gsi-adapt/org.codeaurora.ims.apk", // 相对仓库根或绝对路径
      "target": "product/app" // overrides 内释放目录；落到 target/<package>/<package>.apk
    },
    {
      "type": "files",
      "name": "nfc",
      "files": {              // overrides 内目标路径 -> profile 内源文件，输出 0644
        "system/etc/permissions/android.hardware.nfc.xml": "permissions/android.hardware.nfc.xml",
        "vendor/etc/libnfc-nxp.conf": "configs/libnfc-nxp.conf"
      }
    }
  ]
}
```

各 overlay 资源文件的字段：

- `overlay/power.json`：`values`（`<item>`，单位 mAh / mA）、`arrays`
  （`<array><value>`）、`remove`（从 GSI 基线删掉的过期键）。
- `overlay/display.json`：`values`（`<bool>` / `<integer>`）、`fractions`
  （`<fraction>`）、`dimens`（`<dimen>`，浮点值，例如
  `config_screenBrightnessDozeFloat`）、`arrays`（`<integer-array>` / `<array>`）。
- `overlay/fod.json`：`arrays.config_udfps_sensor_props` 为
  `[传感器中心 x, 中心 y, 半径]`，物理分辨率坐标，必须来自原厂固件。
- `overlay/framework.json` / `overlay/wifi.json`：通用 `resources` 格式，支持
  `values`（bool/int）、`strings`、`dimens`（带单位字符串，如 `32dp` / `81px`）、
  `arrays`（字符串或数字数组）。

路径与校验规则：

- `overlay` / `props` 的 `source` 必须相对 profile 目录且不能越出该目录，目标文件必须
  是 JSON 对象；`props` 的 `scripts` 与 `files` 组件的 `files` 源文件同样必须相对
  profile 目录且不能越出，目标路径必须留在 overrides 目录内；`scripts` 输出权限固定
  0755，`files` 固定 0644；`apk` 的 `source` 相对仓库根（绝对路径也可），`target`
  必须留在 overrides 目录内。
- `props` 组件名动态决定 init rc 落点：`product/etc/init/gsi-adapt-<name>.rc`，无需在
  profile 里硬编码；旧 profile 显式写的 `init_rc` 仍作为覆盖项兼容。
- 同一 `(type, name)` 重复、未知 `type`、空分类、分类内嵌套对象、跨分类重复属性、重复
  输出路径或 rc、属性值超过 91 字节（`init` 的 `setprop` 限制，含 NUL 共 92 字节）都会
  报错；同名不同类别允许（内置 profile 的 `props.ims` 与 `apk.ims` 即如此），
  `--domain ims` 会同时选中它们。

旧布局继续兼容：顶层 domain 段、`overlay.resources` / `static` 包装、扁平 `props` 段
（顶层 `init_rc` + `properties` + `restore`，只生成单个 rc）、内联属性映射以及
`properties` 内按分类嵌套的写法，加载时都会归一化成同一份 `components`。旧 profile
把 `package` / `priority` 写在 `power_profile` 与 `display` 里时，没有顶层 `overlay`
段就取第一个资源段的 `priority`；`package` 仍优先用 profile 显式值，否则由 git
命名空间 + 机型 + 功能段推导。

`probe` 把 overlay 资源合并成一组 change 打印，并另外列出 props 各类别的属性变化；
`--json` 里的 `overlays` / `props` 是按组件名索引的对象，方便按来源筛选。

合并规则：以 `--framework-res` 里的 `power_profile.xml` 为基线，先 `remove`，
再写 `values` / `arrays`，最后整体重新生成 XML。GSI 独有的键会保留，不认识的
键不会丢。

新增机型时复制一个 profile 目录，改 `device` / `gsi` 与 `components` 数据即可；
`--profile` 也可以直接指向任意 profile 目录。

## power 的取值依据

数据来自国行原厂固件 `PD2171_A_12.0.20.11`（OriginOS 13）的
`framework-res.apk`。同一机型的 A15 固件（`PD2171_A_15.3.19.0` 与
`PD2172F_EX_A_15.3.19.0`）的 `power_profile.xml` 几乎逐项相同，但退回了旧版
单簇布局、`battery.capacity` 写成 5000；A12 这份是唯一按本机硬件标定的：

- CPU 三个簇的频率表与设备 `scaling_available_frequencies` 完全一致
  （15 / 17 / 20 档，最高 1.7856 / 2.4192 / 2.8416 GHz）；
- 带 `battery.capacityPD2172=4700`、`memc.*`、`superresolution` 等
  对应 iQOO 9 Pro 独立显示芯片的键。

| 键 | 值 | 说明 |
| --- | --- | --- |
| `battery.capacity` | 4700 | 原厂 `battery.capacity` / `battery.capacityPD2172`，与官方典型容量（双电芯 2350mAh × 2，等效 3.87V 4700mAh）一致；内核 `charge_full_design` 报 4150 |
| `screen.on.display0` / `screen.full.display0` | 50 / 134 | 原厂 `screen.on` / `screen.full` |
| `cpu.idle` | 9.66 | 原厂 |
| `cpu.clusters.cores` | `4 3 1` | 原厂 |
| `cpu.core_speeds.clusterN` / `cpu.core_power.clusterN` | 三簇完整表 | 原厂同名键，A16 直接读取 |
| `cpu.cluster_power.clusterN` | 0.1 | 原厂 |
| `radio.on` / `radio.active` / `radio.scanning` | 原厂值 | |
| `wifi.on` / `wifi.active` / `wifi.scan` | 原厂值 | |
| `wifi.controller.*` | 原厂值 | A16 的 WiFi 功耗模型读这些键 |
| `bluetooth.on` / `bluetooth.active` | 原厂值 | |
| `gps.on` / `camera.flashlight` / `camera.avg` | 原厂值 | |
| `modem.controller.*` | 原厂值 | A16 用它们填充 `ModemPowerProfile` 的默认 RAT |
| `audio` / `video` | 30 / 296 | 原厂 `dsp.audio` / `dsp.video`；A16 的键名不同，属近似映射 |

`ambient.on.display0`、`gps.signalqualitybased`、`gps.voltage` 原厂没有对应值，
保留 GSI 的占位值。原厂 `<modem>` 元素不会写进产物，A16 会用
`modem.controller.*` 回填；GSI 里那个全 0 的 `<modem>` 反而会压制这些值。

## display 的取值依据

### 自动亮度

GSI 的 `config_automatic_brightness_available=false`，
`config_autoBrightnessLevels` / `config_autoBrightnessLcdBacklightValues` 为空，
所以系统里没有自动亮度曲线。profile 以国行 `PD2171_A_12.0.20.11` 的曲线为底，
只改两处：首点从 `30` 降到 `4`（贴合 `config_screenBrightnessSettingMinimum`，
否则自动亮度永远停在滑块约 55%），以及把 `180–1000 lux` 的 5 个等值 `102`
按对数插值展开（原曲线在这段完全不变化，环境光变化时亮度不动）。

| 资源 | 值 |
| --- | --- |
| `config_autoBrightnessLevels` | `16 32 50 100 140 180 240 300 600 1000 2000 3000 4000 8000 10000`（lux） |
| `config_autoBrightnessLcdBacklightValues` | `4 40 50 60 70 80 89 100 109 135 154 180 200 210 230 255` |

低端 `40–80` 与原厂一致，保留原厂手感；`180–1000 lux` 段由恒定的 `102`
变为 `89 100 109 135 154`。

去抖、采样率、`config_autoBrightnessAdjustmentMaxGamma` 等 GSI 与原厂已经一致，
不需要覆盖。设备的光感是 `tcs3707`，有 `android.sensor.light` 数据。

### 最低亮度黑屏

SystemUI 滑块的取值范围来自 `BrightnessInfo.brightnessMinimum`。A16 的
`DisplayPowerController.saveBrightnessInfo()` 把它算成

```
max(clamper 状态的最小亮度, HBM 控制器的最小亮度)
```

而 `DisplayPowerController.createHbmControllerLocked()` 把 HBM 控制器的最小亮度
硬编码为 `PowerManager.BRIGHTNESS_MIN`（0.0），`clamper` 默认也是 0.0。所以只改
`config_screenBrightnessSettingMinimumFloat` **不会**抬高滑块下限。

GSI 的 `config_screenBrightnessBacklight` / `config_screenBrightnessNits` 为空，
`DisplayDeviceConfig` 走恒等映射：亮度 0 → 背光 0。profile 改为：

| 资源 | 值 | 说明 |
| --- | --- | --- |
| `config_screenBrightnessSettingMinimum` | `4` | 框架亮度下限。`DisplayDeviceConfig` 的 `mBacklightMinimum` 由它算出，下限必须一起降，否则映射数组首项会被钳回 10 |
| `config_screenBrightnessBacklight` | `4 255` | `DisplayDeviceConfig` 把亮度 0 映射到首项，背光约 24/2047（原厂下限是 73） |
| `config_screenBrightnessNits` | `2.0 800.0` | 面板 HDR 峰值 800 nits 的近似值；当前没有 HDR brightness data，只影响日志/潜在 HDR 映射 |
| `config_brightness_ramp_rate_slow` | `150` | 自动亮度用慢速斜坡；GSI 的 60（0-255 单位/秒）从最低到最亮要 4.2 秒，150 约 1.7 秒 |
| `config_autoBrightnessShortTermModelTimeout` | `0` | 用户拖动亮度条后，AOSP 会生成 short-term model 覆盖原厂曲线；熄屏后立即失效，换到不同光照（变化超过 60%）再亮屏即恢复原厂曲线 |
| `config_autoBrightnessAdjustmentMaxGamma` | `100%` | `getAdjustedCurve()` 的 `gamma=maxGamma^(-adjustment)`；设为 1 后，滑块调整不再把整条曲线持久压暗（仍然会写入当前 lux 的短期控制点） |

`DisplayDeviceConfig.constrainNitsAndBacklightArrays()` 要求首项不大于框架最小亮度、
末项不小于最大亮度，否则会抛 `IllegalStateException`（可能导致开机循环）。构建前
`probe` / `build` 会按 GSI 的 `config_screenBrightnessSettingMinimum*`（若 profile
覆盖了整型值，则用覆盖后的值）校验这两个数组。

### 熄屏指纹 / AOD 亮度

GSI 的 `config_screenBrightnessDozeFloat=0.0`。`DisplayDeviceConfig.loadDozeBrightness()`
只在 float 恰好等于 `-2.0` 时才回退读取整数 `config_screenBrightnessDoze`，因此原厂
overlay 的整数 `17` 在 GSI 上被忽略，`mDefaultDozeBrightness` 为 0，熄屏指纹图标和
AOD 在亮处几乎不可见。

原厂 SystemUI 把整数 17 按 `BrightnessSynchronizer.brightnessIntToFloat()` 换算成
`(17 - 1) / 254 ≈ 0.062992`；`DozeScreenBrightness` 在熄屏动画/初始化路径再减去
`config_screenBrightnessMinimumDimAmountFloat=0.04`，实际亮度约 `0.022992`（接近
整数路径下 `17 - floor(0.04 * 255) = 7` 换算出的 `0.023622`）。profile 在 `dimens`
里覆盖：

| 资源 | 值 | 说明 |
| --- | --- | --- |
| `config_screenBrightnessDozeFloat` | `0.062992` | 等效原厂整数 `config_screenBrightnessDoze=17`；只抬高 Doze 默认亮度，AOD 静默回黑仍由既有 DozeFix 控制 |
| `config_dozeAlwaysOnDisplayAvailable` | `true` | 补回原厂 `FrameworksResTarget_Vendor.apk` overlay 删除后缺失的 AOD 开关可用性；否则系统设置隐藏 AOD 开关 |

仅靠 overlay 时 `DozeScreenBrightness` 的上限仍是 `config_screenBrightnessDimFloat=0.05`，
实际亮度不会超过 Dim 档位；不要同时修改整数 `config_screenBrightnessDoze`。安装
DozeFix 后由 SystemUI hook 直接请求模块设定的 Doze 亮度，此处 `0.062992` 保留为无
模块时的基线，共享 Dim 资源仍保持原值。`dimens` 的值必须是有限数字，且不能与
`values` / `arrays` / `fractions` 中的同名键重复。

### 自动亮度的用户调整行为

AOSP 在用户于自动亮度模式下拖动亮度条时，会把“该 lux 下我要这个亮度”作为控制点插入
曲线（`BrightnessMappingStrategy.insertControlPoint()`），并对后续控制点做平滑限幅
（每步最多 `+0.004`）。拖到最底（亮度 0）时整条曲线会被压到接近 0，太阳直射也不会
回到高亮，直到 short-term model 失效。资源层改不了这个模型；profile 把 timeout 设为
0，熄屏后立即失效，再遇到 lux 变化超过锚点 ±60% 就恢复原厂曲线。日常使用仍建议不要
把手动拖动到绝对最低当作“夜间模式”，需要更暗请用最低档本身（已经是 24/2047）。

需要彻底解决这一条，只能绕开 `insertControlPoint()`：`modules/xposed/pd2172f/brightness`
用 Xposed 拦截 `addUserDataPoint()`，不插控制点，改记“用户请求的亮度”并在自动
亮度模式下保持该值，直到关开自动亮度、熄屏再亮屏或重启后恢复原曲线。

除斜坡外，光感本身还有 10 秒长窗口平滑（`DisplayDeviceConfig` 的
`mAmbientHorizonLong`，来自 `/product` 或 `/vendor/etc/displayconfig`，GSI 没有该
目录，走默认值）。框架资源改不到，本次未动；需要更快只能在 display config XML 里
覆盖，风险是 XML 缺字段时的回退行为要逐项确认。

没有采用 even-dimmer：它需要额外往 `/product/etc/displayconfig` 放 XML，并会引入
“Extra dim” 功能，改动面比亮度映射数组大。

## framework / wifi 的取值依据

`framework` 与 `wifi` 只移植原厂 overlay 中对本机有效且 Android 17 仍存在的资源：
原厂 `FrameworksResTarget_Vendor` / `VivoFrameworksResRRO` 的导航栏、5G 能力标志、
蓝牙功耗参数、pinner 文件列表（仅保留 GSI 上存在的 6 项，剔除不存在的
`boot-QPerformance.oat` / `boot-UxPerformance.oat`）、圆角 `81px`、状态栏高度
`32dp` 与挖孔路径；原厂 `WifiResTarget_spf` 的 10 个 bool 与 `config_wifi_tcp_buffers`。
不覆盖 GSI 主题颜色与对话框圆角，不启用原厂 `config_dozeAlwaysOnEnabled=false`、
`config_useDevInputEventForAudioJack`、`config_biometric_sensors`，也不移植 Android 17
已缺失的 Wi-Fi 资源（SoftAP beacon protection / OCV、频率增强、quick connect、
partial scan period）。

## ims 的取值依据

GSI 不自带高通 IMS 栈。TrebleApp 的做法是运行时从 `treble.phh.me` 下载
`ims-caf-s.apk`（Qualcomm S+ vendor）装成普通应用；profile 的 `apk.ims` 组件把这一步
提前到构建期，`source` 声明来源 APK、`target: product/app` 声明释放目录（产物落在
`product/app/<包名>/<包名>.apk`），首开即已安装；`--ims-apk` 可临时覆盖来源路径。

`org.codeaurora.ims.apk` 无法从 OTA 或 GSI 提取，也不适合提交进 git，所以随
`build-inputs` 存档分发（本机若存在 `releases/build-inputs/assets` 镜像则优先，否则下载
release 包），由 `dev/prepare-inputs.sh` 校验摘要后放入 `build/input/`。它由 TrebleApp
分发，不属于本仓库。

能装进 `product/app` 而不是 `priv-app` 还能拿到特权权限，是因为 PHH 版 GSI 的
`services.jar` 里 `PackageManagerServiceUtils.doesSignatureMatchPHH()` 把
TrebleDroid / Langsdorff 签名当作平台签名，于是该包拿到
`PRIVATE_FLAG_PRIVILEGED`，并与 `android.uid.phone` 共享用户。换用没有这段补丁的
GSI 时，装到 `product/priv-app` 会更稳（改 profile `apk.ims` 的 `target` 即可）。

三个 `persist.dbg.*` 就是 TrebleApp “Force the presence of 4G Calling setting”
写的那三个：

| 属性 | 作用 |
| --- | --- |
| `persist.dbg.volte_avail_ovr` | `ImsManager.isVolteEnabledByPlatform()` 直接返回 true |
| `persist.dbg.wfc_avail_ovr` | 同上，WiFi Calling 能力 |
| `persist.dbg.allow_ims_off` | `ImsManager.isImsTurnOffAllowed()` 允许关闭 IMS |

写法与理由：

- 落点是 `product/etc/init/gsi-adapt-ims.rc`。`init` 会解析 `/product/etc/init`
  （GSI 的 `gapps.rc` 就在这里，`ro.com.google.gmsversion` 由此生效），且
  `allow init property_type (property_service (set))` 让 `init` 域能写任意属性类型；
  `persist.dbg.*` 属于 `telephony_config_prop`，`vendor_init` 写不了。
- 触发器用 `on load_persist_props_action`，在 `/data/property` 读完、apexd 启动前
  执行，因此开机时一定覆盖上一轮持久化的旧值。
- `init` 走的是无 socket 的 `setprop`，这些值不会被写回 `/data/property`，每次开机
  重新下发；`getprop` 能看到，`persist` 前缀不会造成残留。

TrebleApp 的 “Request IMS network” **没有预设**：它是 SharedPreferences 布尔值，
不是属性，且 telephony 自己就会拉起 IMS PDN（`DataNetworkController` 由带 IMS
能力的 `DataNetwork` 驱动，`ApnIms` 自动 `addCapability(IMS)`）。该开关只是额外
挂一个 `requestNetwork` 监听，刷完想在 TrebleApp 里打开也不影响结果。

“Use the AOSP IMS stack” 与 CAF IMS 二选一：打开它会切到
`/system/system_ext/priv-app/ImsStack`，`--ims-apk` 装的 CAF 栈就不再被使用。两者
不要同时开。

## props 的取值依据

`props` 段用于 GSI 缺失的原厂静态属性，以及需要在构建期固化的 PHH 行为开关。
它复用 IMS 的 `product/etc/init/*.rc` 机制：在
`on load_persist_props_action` 执行 `setprop`，此时 `/data/property` 已读取完，
系统 init 尚未执行 `on boot` 的 `class_start hal`，因此相机 provider 等 HAL 启动时
已能读到目标值；`init` 直接写属性、不落回 `/data/property`，每次开机重新下发。

当前 profile 将属性按用途分类：早期 IMS 属性是 `props.ims`，相机专用属性是
`props.camera`，全局模糊开关是 `props.blur`，其余通用原厂补充属性是 `props.stock`；
属性对象分别存放在 profile 目录下的 `props/ims.json`、`props/camera.json`、
`props/blur.json` 与 `props/stock.json`，由对应组件的 `source` 引用。构建时按分类
分别生成 `product/etc/init/gsi-adapt-ims.rc`、`gsi-adapt-camera.rc`、
`gsi-adapt-blur.rc` 与 `gsi-adapt-stock.rc`。下表列出关键属性及其作用，完整列表见
属性文件与 [gsi-adapt 属性任务记录](../../docs/records/gsi-adapt-props/record.md)。

| 属性 | 值 | 作用 |
| --- | --- | --- |
| `ro.vivo.os.version` | `6.0` | vendor `libvivochihook.so` 的 `VivoGetNumCameras` 在该属性缺失时会强制暴露 2 个相机；写入原厂值后按实际多摄配置枚举 |
| `persist.sys.phh.include_all_cameras` | `true` | PHH GSI `cameraserver` 跳过 `filterLogicalCameraIdsLocked`，暴露逻辑多摄与后置主摄/超广角/长焦 |
| `persist.debug.wfd.enable` | `1` | `DisplayManagerService.registerWifiDisplayAdapterLocked()` 用 `getInt(..., -1) == 1` 绕过 GSI `config_enableWifiDisplay=false`，注册 WifiDisplayAdapter |
| `persist.vendor.data.mode` | `concurrent` | vendor `init.class_main.sh` 据此启动 `vendor.dataqti` 与 `vendor.dataadpl` |
| `ro.telephony.default_network` | `33,33` | GSI `RILConstants` 读取默认网络模式（8+8 DSDS 的 NR+LTE 等全制式）；缺失时回退 0，已有订阅记录不会被自动改写 |
| `persist.sys.phh.sf.background_blur` | `disabled` | 由 PHH `phh-prop-handler.sh` 应用为关闭全局窗口模糊（`supports_background_blur=0`、`disable_window_blurs=1`），避免 SurfaceFlinger 模糊合成拖慢 120Hz 动画 |

TrebleApp 的偏好存在
`/data/data/me.phh.treble.app/shared_prefs/me.phh.treble.app_preferences.xml`，
init 只写属性无法改变 UI。profile 属性与偏好项对应如下：

| 属性 | TrebleApp 偏好 | 设置项 |
| --- | --- | --- |
| `persist.sys.phh.include_all_cameras=true` | `key_misc_multi_camera=true` | Expose Aux cameras |
| `persist.sys.phh.sf.background_blur=disabled` | `key_display_sf_blur_algorithm=disabled` | Blur Mecanism |
| `persist.dbg.volte_avail_ovr` / `persist.dbg.wfc_avail_ovr` / `persist.dbg.allow_ims_off`=`1` | `key_ims_force_enable_setting=true` | Force the presence of 4G Calling setting |

TrebleApp 开机启动会重放 `key_misc_multi_camera`，但不会重放 blur 与 IMS
force-enable 偏好；且偏好只在其自身变化时写属性。因此 `props.ims`、`props.camera`、
`props.blur` 各配一个 `boot_completed` 命令，在 `sys.boot_completed=1`（早于
`BOOT_COMPLETED` 广播拉起的 TrebleApp Starter）执行
`product/bin/gsi-adapt-<name>-prefs.sh`，把对应偏好写成 profile 值；脚本会替换已有
旧值，并修正属主、权限与 SELinux 标签。profile 的 init rc 每次开机都会重设属性，
UI 手动修改在当次会话可能生效，但重启后回到 profile 值（blur 另有 `restore`
触发器把属性拉回 `disabled`）；要长期改变需同时修改 profile 属性并重新构建
overrides。

`props.camera` 不使用 `restore` 强拉 `include_all_cameras`：偏好为 `true` 时
TrebleApp 会自行写回 `true`，并把 `vendor.camera.aux.packagelist` /
`camera.aux.packagelist` 设为 `nothing`，系统相机走逻辑多摄；偏好为 `false` 时则写
`false` 并清空辅助相机列表，但 init 写入的原厂 `vendor.camera.aux.packagelist` 仍在，
把辅助摄像头逐个暴露成重复镜头。开机预置 `true` 后 TrebleApp 启动读到正确状态并
自己完成上述属性与重启操作。

TrebleApp 也可能按 `key_display_sf_blur_algorithm` 偏好把
`persist.sys.phh.sf.background_blur` 写成启用算法，因此 `props.blur` 对
`gaussian` / `kawase` / `kawase2` / `kawase2_fix_aliasing` 各生成一个 `restore`
触发器，写回 `disabled`。`phh-prop-handler.sh` 在开机早期会被属性触发器调用，
此时 SettingsProvider 可能尚未就绪，导致 `settings put global
disable_window_blurs 1` 失败；因此 `props.blur` 另配 `boot_completed`，在
`sys.boot_completed=1` 后以 `u:r:phhsu_daemon:s0 root` 重新执行同一 handler，
并把偏好写成 `disabled`，确保全局窗口模糊开关与 UI 最终生效。如需在设备上重新启用
全局模糊，应从 profile 删除 `props.blur` 组件后重新构建 overrides。

回滚：从 profile 删除对应 `props` 组件或属性，重新构建 overrides。
详细调研与验证记录见
[gsi-adapt 属性任务记录](../../docs/records/gsi-adapt-props/record.md)。

## NFC 的取值依据

GSI 缺少 NFC feature 权限 XML，`android.hardware.nfc.any` 不存在。`com.android.nfc`
的 `NfcApplication.onCreate()` 与 `NfcBootCompletedReceiver.onReceive()` 都会检查该
feature；缺失时应用不创建 `NfcService`，boot receiver 还会禁用自身。NFC HAL 与
`com.android.nfcservices` APEX 本身已在设备和 GSI 中，问题只在 feature 声明。

`files.nfc` 从原厂 `PD2172F_EX_A_15.3.19.0.W30.V000L1` 的 `system` 镜像移植 7 个
权限 XML 到 `system/etc/permissions`：`android.hardware.nfc.xml`（`nfc` 与
`nfc.any`）、`android.hardware.nfc.hce.xml`、`android.hardware.nfc.hcef.xml`、
`android.hardware.nfc.ese.xml`、`android.hardware.nfc.uicc.xml`、
`android.software.nfc.beam.xml`（AOSP 历史拼写 `android.sofware.nfc.beam`）与
`com.nxp.mifare.xml`。原厂另有 `com.nxp.nfc.xml` 声明
`/system/framework/com.nxp.nfc.jar`，但 GSI 和设备均无该 jar，暂不移植。

GSI 的 `libnfc-nci` 对同时暴露 ISO-DEP/T4T 与 Mifare Classic 的卡片做 NDEF 检测时，
会在 `rw_mfc_conn_cback` 错误分支丢失回调，导致 `NfcService` 一直等待、Tag 不派发。
`files.nfc` 因此用原厂 `vendor/etc/libnfc-nxp.conf` 覆盖并仅改
`MIFARE_READER_ENABLE=0x00`，让控制器不再发现 Mifare Classic target；代价是系统
不再暴露 `MifareClassic` 技术，依赖它的 Mifare Classic 卡/应用可能不可用，ISO-DEP
与 NfcA 不受影响。

`props.nfc` 在 `sys.boot_completed=1` 后运行 `/product/bin/gsi-adapt-nfc-unfreeze.sh`：
若 `com.android.nfc` 处于禁用列表则 `pm enable --user 0`；若 `dumpsys package`
的 `flags` 缺 `PERSISTENT`（旧 `/data/system/package_cache` 解析缓存），清理该缓存
让下次开机重新解析；最后向 `NfcBootCompletedReceiver` 发显式广播以启动进程和
`NfcService`。首次开机即可用，无需手动 `pm enable` 或重启。

刷入后检查：

```bash
adb shell pm list features | grep -i -E "nfc|mifare"
adb shell service check nfc
adb shell dumpsys package com.android.nfc | grep -E "flags=\\[|User 0:|enabled="
adb shell cmd package list packages -d | grep -i nfc
adb shell su -c 'grep MIFARE_READER_ENABLE /vendor/etc/libnfc-nxp.conf'
```

`service check nfc` 应能找到服务、`com.android.nfc` 进程存在、`flags` 含
`PERSISTENT`、禁用列表无 NFC，且 vendor 配置为 `MIFARE_READER_ENABLE=0x00`。

## 不能修的部分

`/sys/class/power_supply/battery` 的 `charge_full` 与 `charge_full_design` 由内核 /
电量计上报，overlay 改不了。两者单位与串并联关系不同，工具只把它作为警告打印，
不会伪造数值。`bq_bms` 的 `cycle_count` 可读则打印，`soh` 节点缺失时跳过，不作为
失败。

## 实机验证

刷入静态 overlay 后（`<owner>`/`<project>`/`<model>` 为 git 与 profile 推导值）：

```bash
adb shell cmd overlay list | grep io.github
adb shell cmd overlay dump io.github.<owner>.<project>.overlay.power.<model> | sed -n '/Mapping/,$p'
```

`Mapping` 里出现 `xml/power_profile` 只说明 idmap 存在；同 target 可能有其他 overlay
也映射同一资源（例如 vendor 的 `android.overlay.vrro` 也映射 `xml/power_profile`）。
实际生效以 `cmd overlay lookup --verbose` 的最终来源和
`dumpsys batterystats --power-profile` 的值为准。display 与 fod 同理。

`display` 刷入后检查：

```bash
# 亮度映射应为 [0.0118, 1.0]，而不是恒等映射
adb shell dumpsys display | grep -E "mBacklight=|mBrightness=|mAutoBrightnessAvailable|mBrightnessLevelsMap"

# 熄屏 Doze 默认亮度应约为 0.063，而不是 0
adb shell dumpsys display | grep -E "mDefaultDozeBrightness|mScreenBrightnessDozeConfig"

# 0% 不应再把背光写成 0；背光节点应约为 24/2047
adb shell settings put system screen_brightness_mode 0
adb shell cmd display set-brightness 0 --unit percentage
adb shell cat /sys/class/backlight/panel0-backlight/brightness

# 自动亮度开关应出现，打开后光感有响应
adb shell settings put system screen_brightness_mode 1
```

`framework` / `wifi` 刷入后检查：

```bash
adb shell cmd overlay lookup --user 0 android android:bool/config_telephony5gStandalone
adb shell cmd overlay lookup --user 0 android android:dimen/status_bar_height
adb shell cmd overlay lookup --user 0 com.android.wifi.resources \
  com.android.wifi.resources:bool/config_wifi6ghzSupport
```

不刷机时可以用 `--runtime` 临时验证某个 overlay（以 power 为例，包名占位符同上）：

```bash
./tools/gsi-adapt/gsi-adapt build ... --domain power --runtime --output ./runtime
adb install -r ./runtime/io.github.<owner>.<project>.overlay.power.<model>.runtime.apk
adb shell cmd overlay enable --user 0 io.github.<owner>.<project>.overlay.power.<model>.runtime
# 停用并卸载
adb shell cmd overlay disable --user 0 io.github.<owner>.<project>.overlay.power.<model>.runtime
adb uninstall io.github.<owner>.<project>.overlay.power.<model>.runtime
```

注意：

- 直接 `adb install` 一个 `targetPackage=android` 的 overlay 会被拒
  （`signed with different certificates, and the overlay lacks
  <overlay android:targetName>`）。`--runtime` 对未显式指定 `target_name` 的 overlay
  加 `android:targetName="public"` 绕过证书检查；显式指定时（如 `wifi` 的
  `WifiCustomization`）保留原值。runtime 产物只用于测试，不要用于正式产物。
- `PowerProfile` 在进程内是静态缓存，已经跑着的 `system_server` 不会立刻换值；
  要观察真实效果，启用后重启一次。
- 正式产物仍是 `/product/overlay` 下的静态 overlay，开机自动启用。

`ims` 刷入后检查：

```bash
# APK 应已安装，且是特权应用、与 phone 共享用户
adb shell pm path org.codeaurora.ims
adb shell dumpsys package org.codeaurora.ims | grep -E "sharedUser=|privateFlags="

# IMS 服务应已注册（空输出说明没连上）
adb shell cmd phone ims get-ims-service -c
adb shell cmd phone ims get-ims-service -d

# 三个属性应由 init 写好（即使 /data/property 里没有）
adb shell getprop persist.dbg.volte_avail_ovr
adb shell getprop persist.dbg.wfc_avail_ovr
adb shell getprop persist.dbg.allow_ims_off

# 属性脚本被解析的痕迹：无 "Do not have permissions to set"
adb logcat -d -b all | grep -iE "gsi-adapt-ims|Do not have permissions"

# 设置里应出现 VoLTE / WiFi Calling 开关，IMS APN 应 CONNECTED
adb shell dumpsys telephony.registry | grep -i "ims"
```

判断哪个 overlay 真正生效：

```bash
# 只能看 lookup 的最后一行，不要拿 mPriority 比大小
adb shell cmd overlay lookup --verbose --user 0 android \
  android:integer/config_screenBrightnessSettingMinimum
```

`cmd overlay dump` / `dumpsys overlay` 里的 `mPriority` 是按扫描顺序重新编的序号
（manifest 声明的 500 不会出现在这里），不是 `android:priority`，不能用来比较两个
overlay 的胜负。

设备上若另装了 PHH 的 `me.phh.treble.overlay.misc.minimal_brightness`，
它的 manifest 带 `android:requiredSystemPropertyName` /
`requiredSystemPropertyValue`，属性不满足时即使 `overlay list` 显示 `[x]`、
`mState=STATE_ENABLED` 也不参与覆盖。此时 `minimal_brightness` 的属性为
`persist.sys.overlay.minimal_brightness`，需要显式设为 `true` 才会生效；
一旦生效它会写 `config_screenBrightnessSettingMinimum=1`，与
`config_screenBrightnessBacklight` 首项 4 失配，最低亮度会退回背光 0。
两者共存时先把最小值对齐，或保持该属性为 `false`。

`ims` 不能像 overlay 那样用 `--runtime` 预演：属性脚本要重启才生效，APK 也只能靠
`pm install` 后手动 `reboot` 才走特权路径，所以以静态产物 + 刷机验证为准。

## fod 的取值依据

GSI 的 `config_udfps_sensor_props` 为空，framework 在
`HidlFingerprintSensorConfig.mapHidlToAidlSensorConfiguration()` 里据此把 HIDL
指纹判定为 `TYPE_REAR`，SystemUI 的 `isAnyUdfpsType()` 为 false，于是不显示屏下
指纹图标、不注册 UDFPS 触摸。数组格式为 `[x, y, radius]`（3 个整数，物理分辨率坐标），
非空即走 UDFPS 分支。

原厂图标画得比实际传感器偏低；profile 将 y 设为 `2500`（半径 `127`），写入
`[720, 2500, 127]`，让 SystemUI 图标对齐真实传感器，按图标即可录入。

注意：`config_udfps_sensor_props` 只影响 framework/SystemUI 的识别与绘图；指纹 HAL
与触控 AOI 在 `/vendor` 分区，刷 GSI 时保留。详细测定见
[UDFPS 任务记录](../../docs/records/udfps-aod/record.md)。

## 测试

```bash
python3 -m unittest discover -s tools/gsi-adapt/tests -v
```

测试不读写设备、不需要真实 APK；构建链路的验证用 `build --dry-run` 加一次实际
构建完成。
