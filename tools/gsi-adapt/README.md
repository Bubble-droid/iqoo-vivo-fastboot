# gsi-adapt — 为 GSI 补齐机型相关的系统资源

把 GSI 里的通用占位资源替换成本机固件的真实值，产出一个可直接交给
[`ota2fastboot --overrides`](../../README.md) 的目录。工具只读分析 GSI 与设备快照、
只写 overrides，不直接修改镜像、GSI 或 OTA。

当前有五类内容：前三类资源各生成一个独立的 overlay APK，后两类是文件与静态属性。

- `power_profile`：`framework-res` 的 `res/xml/power_profile.xml`。GSI 的该文件基本是
  AOSP 占位值，会让耗电统计、mAh 换算和“预计可用时间”严重失真。
- `display`：`framework-res` 的自动亮度曲线与亮度→背光映射。GSI 的曲线为空，
  自动亮度不可用；亮度映射为空，亮度条拉到最低时背光为 0，屏幕全黑。
- `fod`：`framework-res` 的 `config_udfps_sensor_props`。GSI 的该数组为空，framework
  把 HIDL 指纹识别成后置传感器，SystemUI 因此不显示屏下指纹图标、不注册 UDFPS 触摸。
- `ims`：把高通 IMS 栈（`org.codeaurora.ims`）装进 `product`，并用一个 init 脚本
  预设 `persist.dbg.*`，让“4G Calling / VoLTE”开关一开机就在。APK 由
  `--ims-apk` 提供；仓库只通过 release `resources-v1` 分发，不提交进 git。
- `props`：在 `product` 写一个 init 脚本，开机预设任意静态属性（如原厂
  `ro.vivo.os.version=6.0` 与 PHH 多摄开关），供 vendor HAL 在初始化时读取。

`power_profile`、`display` 与 `fod` 改的都是 `framework-res` 资源，按功能各生成一个 overlay APK，包名格式为
`io.github.<owner>.<project>.overlay.<feature>.<model>`。owner 与 project 从
git remote 动态推导（无 remote 时用通用回退值），model 从 profile 名动态推导，均可用
`--namespace-owner` / `--namespace-project` / `--model` 覆盖；profile 顶层的
`overlay.package` 仍可显式固定包名。按功能分开后可以单独启用或禁用某一类覆盖。

## 依赖

- Python 3.8+（仅标准库）
- `aapt2`、`apksigner`：编译与签名 overlay APK，来自 Android SDK build-tools
  （Arch：`android-sdk-build-tools`）
- `keytool`：首次生成自签名签名密钥，来自 JDK
- 可选 `dump.erofs` / `debugfs`：从镜像里取出 `framework-res.apk` 时使用
- 可选 `gh`：下载 release 里的 IMS APK 时使用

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
| 与设备无关、不可提取 | `org.codeaurora.ims.apk` | 从 release `resources-v1` 下载 |
| 设备属性快照 | `props-*.txt` | 默认由 OTA vendor 与 GSI 合成；`--from-device` 改抓真机 |

一条命令备齐：

```bash
./dev/prepare-inputs.sh                # 缺什么补什么
./dev/prepare-inputs.sh --from-device  # 属性快照改从 adb 抓取
./dev/prepare-inputs.sh --check        # 只检查，不写文件
```

默认落在 `build/input/gsi-adapt/`（git 忽略）：

```
build/input/gsi-adapt/
├── framework-res.apk            # 从 GSI 的 /system/framework/ 提取
├── props-pd2172f-a17.txt        # 合成的属性快照，无需连手机
└── org.codeaurora.ims.apk       # release resources-v1
```

属性快照默认只含 profile 匹配所需的键（平台、VNDK、指纹、机型、GSI 版本），
由 OTA 的 `vendor` 分区与 GSI 的 `product/etc/build.prop` 合成，因此没有设备也能
构建。需要完整快照（报告里能看到 `persist.dbg.*` 等运行期属性）时加
`--from-device`，脚本会清空序列号与 SIM 身份后再落盘。

基线默认是 `PD2172F_EX_A_15.3.19.0.W30.V000L1` 与
`crDroid-13.1-GSI_treble_arm64-ab-GAPPS-20261202.img`，用 `OTA_PACKAGE` /
`GSI_IMAGE` 覆盖。IMS APK 用 `RELEASE_TAG` / `IMS_APK_NAME` 覆盖。

`org.codeaurora.ims.apk` 是唯一需要联网的输入：它由 TrebleApp 在运行时下载，
无法从 OTA 或 GSI 里提取，所以单独发在 release 里。其余都能本地生成。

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

# 3. 真正构建
./tools/gsi-adapt/gsi-adapt build \
  --profile pd2172f-a16-crdroid \
  --device-props build/input/gsi-adapt/props-pd2172f-a17.txt \
  --framework-res build/input/gsi-adapt/framework-res.apk \
  --ims-apk build/input/gsi-adapt/org.codeaurora.ims.apk \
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
只构建 `--domain ims` 或 `--domain props` 时不需要它。

## 输出

```
overrides/
├── product/overlay/
│   ├── io.github.<owner>.<project>.overlay.power.<model>.apk
│   ├── io.github.<owner>.<project>.overlay.display.<model>.apk
│   └── io.github.<owner>.<project>.overlay.fod.<model>.apk
├── product/app/org.codeaurora.ims/
│   └── org.codeaurora.ims.apk
├── product/etc/init/gsi-adapt-ims.rc
└── product/etc/init/gsi-adapt-camera.rc
```

静态 overlay 随 `product` 分区开机自动启用，不需要 `cmd overlay`，也不占用户数据。
包名由 git 推导的 `<owner>.<project>` 与机型、功能段组成（可用
`--namespace-owner` / `--namespace-project` / `--model` 覆盖），优先级由 profile
顶层的 `overlay` 段决定。

`build --domain` 的语义：`power` / `display` / `fod` 只构建对应功能的 overlay APK，
`overlay` 构建全部三个，`ims` 只构建 IMS 文件，`props` 只构建静态属性 init 脚本；
`all`（默认）构建 profile 里存在的全部内容。

`--report FILE` 写一份 Markdown 报告（改了哪些键、当前值、目标值、警告）；
`--json` 让 `probe` / `build --dry-run` 输出机器可读结果。

## profile

内置 profile 在 `profiles/<名称>/profile.json`，结构与
[`recovery-patch`](../recovery-patch/profiles) 的 profile 同构：

```jsonc
{
  "name": "pd2172f-a16-crdroid",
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
  "overlay": {                // overlay APK：公共配置 + 按功能分组的资源
    "priority": 500,
    "package": "...",         // 可选：显式固定包名（默认从 git + 机型 + 功能推导）
    "resources": {
      "power_profile": {
        "values":  { "battery.capacity": 4700 },   // <item>，单位 mAh / mA
        "arrays":  { "radio.on": [5, 4.5] },        // <array><value>
        "remove":  ["cpu.speeds.cluster0"]          // 从 GSI 基线里删掉的过期键
      },
      "display": {
        "values":  { "config_automatic_brightness_available": true },  // <bool>/<integer>
        "arrays":  { "config_autoBrightnessLevels": [16, 32, 50] }     // <integer-array>/<array>
      },
      "fod": {
        // [传感器中心 x, 中心 y, 半径]，物理分辨率坐标；必须来自原厂固件
        "arrays": { "config_udfps_sensor_props": [720, 2500, 127] }
      }
    }
  },
  "static": {                 // 不生成 overlay，只有文件与静态属性
    "ims": {
      "apk_dir": "product/app",                                  // APK 落点
      "init_rc": "product/etc/init/gsi-adapt-ims.rc",            // 属性脚本落点
      "properties": { "persist.dbg.volte_avail_ovr": "1" }        // 开机 setprop
    },
    "props": {
      "init_rc": "product/etc/init/gsi-adapt-camera.rc",
      "properties": {
        "ro.vivo.os.version": "6.0",
        "persist.sys.phh.include_all_cameras": "true"
      },
      "restore": {               // 属性被写成这些值时，用 on property 触发器改回目标值
        "persist.sys.phh.include_all_cameras": ["false"]
      }
    }
  }
}
```

旧 profile 把 `package` / `priority` 写在 `power_profile` 与 `display` 里，工具仍兼容：
没有顶层 `overlay` 段时，取第一个资源段的 `priority`；`package` 仍优先用 profile 显式值，
否则全部由 git 命名空间 + 机型 + 功能段推导。

`probe` 把三类 overlay 资源合并成一组 change 打印，并另外列出 `ims` 与 `props`
的属性变化；`--json` 里保留 `power_profile` / `display` / `fod` / `ims` / `props` 键，
方便按来源筛选。

合并规则：以 `--framework-res` 里的 `power_profile.xml` 为基线，先 `remove`，
再写 `values` / `arrays`，最后整体重新生成 XML。GSI 独有的键会保留，不认识的
键不会丢。

新增机型时复制一个 profile 目录，改 `device` / `gsi` 与数据即可；`--profile`
也可以直接指向任意 profile 目录。

## power_profile 的取值依据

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

### 自动亮度的用户调整行为

AOSP 在用户于自动亮度模式下拖动亮度条时，会把“该 lux 下我要这个亮度”作为控制点插入
曲线（`BrightnessMappingStrategy.insertControlPoint()`），并对后续控制点做平滑限幅
（每步最多 `+0.004`）。拖到最底（亮度 0）时整条曲线会被压到接近 0，太阳直射也不会
回到高亮，直到 short-term model 失效。资源层改不了这个模型；profile 把 timeout 设为
0，熄屏后立即失效，再遇到 lux 变化超过锚点 ±60% 就恢复原厂曲线。日常使用仍建议不要
把手动拖动到绝对最低当作“夜间模式”，需要更暗请用最低档本身（已经是 24/2047）。

需要彻底解决这一条，只能绕开 `insertControlPoint()`：`modules/xposed/pd2172f-brightness`
用 Xposed 拦截 `addUserDataPoint()`，不插控制点，改记“该光照下用户要的亮度”，
再按环境光距离加权叠加到曲线上，离开该光照后自动回到原曲线。

除斜坡外，光感本身还有 10 秒长窗口平滑（`DisplayDeviceConfig` 的
`mAmbientHorizonLong`，来自 `/product` 或 `/vendor/etc/displayconfig`，GSI 没有该
目录，走默认值）。框架资源改不到，本次未动；需要更快只能在 display config XML 里
覆盖，风险是 XML 缺字段时的回退行为要逐项确认。

没有采用 even-dimmer：它需要额外往 `/product/etc/displayconfig` 放 XML，并会引入
“Extra dim” 功能，改动面比亮度映射数组大。

## ims 的取值依据

GSI 不自带高通 IMS 栈。TrebleApp 的做法是运行时从 `treble.phh.me` 下载
`ims-caf-s.apk`（Qualcomm S+ vendor）装成普通应用；`--ims-apk` 只是把这一步提前到
构建期，产物落在 `product/app/<包名>/<包名>.apk`，首开即已安装。

`org.codeaurora.ims.apk` 无法从 OTA 或 GSI 提取，也不适合提交进 git，所以发在
release `resources-v1` 里，由 `dev/prepare-inputs.sh` 下载并校验。它由 TrebleApp
分发，不属于本仓库。

能装进 `product/app` 而不是 `priv-app` 还能拿到特权权限，是因为 PHH 版 GSI 的
`services.jar` 里 `PackageManagerServiceUtils.doesSignatureMatchPHH()` 把
TrebleDroid / Langsdorff 签名当作平台签名，于是该包拿到
`PRIVATE_FLAG_PRIVILEGED`，并与 `android.uid.phone` 共享用户。换用没有这段补丁的
GSI 时，装到 `product/priv-app` 会更稳（改 profile 的 `apk_dir` 即可）。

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
能力的 `DataNetwork` 驱动，`ApnIms` 自动 `addCapability(IMS)`）。实测关掉该开关后
IMS APN 仍 `CONNECTED`、通话正常，它只是额外挂一个 `requestNetwork` 监听。刷完想
在 TrebleApp 里打开也不影响结果。

“Use the AOSP IMS stack” 与 CAF IMS 二选一：打开它会切到
`/system/system_ext/priv-app/ImsStack`，`--ims-apk` 装的 CAF 栈就不再被使用。两者
不要同时开。

## props 的取值依据

`props` 段用于 GSI 缺失、但原厂 system 或 vendor 属性中存在且 `init` 必须尽早设置的
静态属性。它复用 IMS 的 `product/etc/init/*.rc` 机制：在
`on load_persist_props_action` 执行 `setprop`，此时 `/data/property` 已读取完，
系统 init 尚未执行 `on boot` 的 `class_start hal`，因此相机 provider 等 HAL 启动时
已能读到目标值；`init` 直接写属性、不落回 `/data/property`，每次开机重新下发。

当前 profile 预设两项相机辅助摄像头修复所需属性：

| 属性 | 值 | 作用 |
| --- | --- | --- |
| `ro.vivo.os.version` | `6.0` | vendor `libvivochihook.so` 的 `VivoGetNumCameras` 在该属性缺失时会强制暴露 2 个相机；写入原厂值后按实际多摄配置枚举 |
| `persist.sys.phh.include_all_cameras` | `true` | PHH GSI `cameraserver` 跳过 `filterLogicalCameraIdsLocked`，暴露逻辑多摄与后置主摄/超广角/长焦 |

PHH TrebleApp 启动时会按自己的 SharedPreferences 把
`persist.sys.phh.include_all_cameras` 写成 `false`，而 `cameraserver` 的
`getCameraIdList` 每次都重新读取该属性：实测开机约 30 秒后属性变回 `false`，
`dumpsys media.camera` 显示 provider 有 25 个设备、但 normal/API1 可见只剩 22 个
（ID 2/3/4 被过滤）。因此 profile 额外用 `restore` 写一个
`on property:persist.sys.phh.include_all_cameras=false` 触发器，属性一被改写就立即
`setprop` 回 `true`；目标值本身不会触发，不构成循环。

实机临时验证（`resetprop -n` + `setprop`）已确认：`dumpsys media.camera` 从 2 个
相机变为 25 个（0 主摄、1 前置、2 后置逻辑多摄、3 超广角、4 长焦，5–24 为 dummy），
BigKaka AGC 8.8 可切换 `0.6x / 1.0x / 2.6x` 三颗后摄并录制视频，手动测试所有摄像头
调用正常。静态 `product` init 脚本与 `restore` 触发器需随 GSI 重新构建/刷入后验证。
回滚：从 profile 删除 `props` 段或对应属性，重新构建 overrides。

## 不能修的部分

`/sys/class/power_supply/battery` 的 `charge_full` 与 `charge_full_design` 由内核 /
电量计上报，overlay 改不了。本机实测 `charge_full/charge_full_design ≈ 47%`，
两者单位与串并联关系不同，工具只把它作为警告打印，不会伪造数值。
`bq_bms` 的 `cycle_count` 可以读到（本机 955），`soh` 节点在部分内核上不存在，
读不到就跳过，不作为失败。

## 实机验证

刷入静态 overlay 后（`<owner>`/`<project>`/`<model>` 为 git 与 profile 推导值）：

```bash
adb shell cmd overlay list | grep io.github
adb shell cmd overlay dump io.github.<owner>.<project>.overlay.power.<model> | sed -n '/Mapping/,$p'
```

`Mapping` 里应出现 `xml/power_profile` 映射，说明 power overlay 生效；display 与 fod
分别在自己的包里生效。

`display` 刷入后检查：

```bash
# 亮度映射应为 [0.0118, 1.0]，而不是恒等映射
adb shell dumpsys display | grep -E "mBacklight=|mBrightness=|mAutoBrightnessAvailable|mBrightnessLevelsMap"

# 0% 不应再把背光写成 0；背光节点应约为 24/2047
adb shell settings put system screen_brightness_mode 0
adb shell cmd display set-brightness 0 --unit percentage
adb shell cat /sys/class/backlight/panel0-backlight/brightness

# 自动亮度开关应出现，打开后光感有响应
adb shell settings put system screen_brightness_mode 1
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
  <overlay android:targetName>`）。`--runtime` 会加 `android:targetName="public"`
  绕过证书检查，只用于测试，不要用于正式产物。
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
（本机 gsi-adapt 为 80，manifest 声明的 500 不会出现在这里），不是
`android:priority`，不能用来比较两个 overlay 的胜负。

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

原厂 `vivo-res.apk`（A12、A15 固件一致）的图标几何：

| 资源 | 值 |
| --- | --- |
| `dimen/fingerprint_view_x` | 445 px |
| `dimen/fingerprint_view_y` | 1918 px |
| `dimen/fingerprint_view_width` | 190 px |
| `dimen/fingerprint_view_height` | 190 px |

以 1080×2400 逻辑屏计，`x/y` 是图标左上角：中心 `(540, 2013)`，半径 `95`；
物理最大分辨率 1440×3200，`mScaleFactor=0.75`。这些值只决定原厂图标画在哪，
**不等于传感器实际位置**。

实测发现原厂图标画得比传感器偏低：照图标中心（物理 y≈2684）按压时 HAL 采集
`coverage≈35~43`，无法录入；往上按到物理 y≈2461~2616 时 `coverage≈76~99`，
连续成功录入。触控 AOI（`/sys/class/vts/vivo_ts/touch_aoi/aoi_set`）为
`414 2209 1026 2599` @1440×3200，中心 `y=2404`，与实测高覆盖区吻合。

因此 `config_udfps_sensor_props` 的 y **按实测传感器位置**填 `2500`（AOI 中心
2404 与高覆盖区 2461~2540 的折中，留出半径余量），半径仍 `127`：
写入 `[720, 2500, 127]`。这样 SystemUI 图标会画到真实传感器上方，按图标即可录入。

| 落点物理 y | HAL coverage | 结果 |
| --- | --- | --- |
| 2461 | 99 | 成功 |
| 2533 / 2540 | 96 / 91 | 成功 |
| 2616 | 76 | 成功 |
| 2656 / 2682 / 2699 | 35~43 | 失败 |

注意：`config_udfps_sensor_props` 只影响 framework/SystemUI 的识别与绘图；指纹 HAL
（`vendor.vivo.hardware.biometrics.fingerprint@3.0-service-qfs`）与触控 AOI 在
`/vendor` 分区，刷 GSI 时保留。该数组的 y 来自实机 coverage 测定，不要照抄原厂
图标坐标或其他机型。

## 测试

```bash
python3 -m unittest discover -s tools/gsi-adapt/tests -v
```

测试不读写设备、不需要真实 APK；构建链路的验证用 `build --dry-run` 加一次实际
构建完成。
