# gsi-adapt — 为 GSI 补齐机型相关的系统资源

把 GSI 里的通用占位资源替换成本机固件的真实值，产出一个可直接交给
[`ota2fastboot --overrides`](../../README.md) 的目录。工具只读分析 GSI 与设备快照、
只写 overrides，不直接修改镜像、GSI 或 OTA。

第一个 domain 是电池与充电统计：`framework-res` 的 `res/xml/power_profile.xml`。
GSI 的该文件基本是 AOSP 占位值，会让耗电统计、mAh 换算和“预计可用时间”严重失真。

## 依赖

- Python 3.8+（仅标准库）
- `aapt2`、`apksigner`：编译与签名 overlay APK，来自 Android SDK build-tools
  （Arch：`android-sdk-build-tools`）
- `keytool`：首次生成自签名签名密钥，来自 JDK
- 可选 `dump.erofs` / `debugfs`：从镜像里取出 `framework-res.apk` 时使用

入口脚本会自行设置 `PYTHONPATH`，可在仓库任意位置运行：

```bash
./tools/gsi-adapt/gsi-adapt --help
./tools/gsi-adapt/gsi-adapt --list-profiles
```

## 快速开始

```bash
# 0. 设备快照：属性、电池、CPU
adb shell getprop > props.txt
adb shell cat /sys/class/power_supply/battery/uevent > battery-uevent.txt

# 1. 从 GSI 取出 framework-res.apk（EROFS 示例）
dump.erofs --cat --path=/system/framework/framework-res.apk gsi.img > framework-res.apk

# 2. 只读对比：确认 profile 与设备匹配、看清会改哪些值
./tools/gsi-adapt/gsi-adapt probe \
  --profile pd2172f-a16-crdroid \
  --device-props props.txt \
  --framework-res framework-res.apk \
  --battery-uevent battery-uevent.txt

# 3. 预演构建
./tools/gsi-adapt/gsi-adapt build \
  --profile pd2172f-a16-crdroid \
  --device-props props.txt \
  --framework-res framework-res.apk \
  --output ./overrides \
  --dry-run

# 4. 真正构建
./tools/gsi-adapt/gsi-adapt build \
  --profile pd2172f-a16-crdroid \
  --device-props props.txt \
  --framework-res framework-res.apk \
  --output ./overrides \
  --report ./overrides-report.md

# 5. 交给转换器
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

## 输出

```
overrides/
└── product/overlay/dev.gsiadapt.pd2172f.power.apk
```

静态 overlay 随 `product` 分区开机自动启用，不需要 `cmd overlay`，也不占用户数据。
overlay 的包名、优先级由 profile 的 `power_profile.package` / `priority` 决定。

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
    "releases": ["16"],
    "sdks": ["36"],
    "crdroid_versions": ["16."],
    "crdroid_build_versions": ["12."]
  },
  "power_profile": {
    "package": "dev.gsiadapt.pd2172f.power",
    "priority": 500,
    "values":  { "battery.capacity": 4700 },   // <item>，单位 mAh / mA
    "arrays":  { "radio.on": [5, 4.5] },        // <array><value>
    "remove":  ["cpu.speeds.cluster0"]          // 从 GSI 基线里删掉的过期键
  }
}
```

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

## 不能修的部分

`/sys/class/power_supply/battery` 的 `charge_full` 与 `charge_full_design` 由内核 /
电量计上报，overlay 改不了。本机实测 `charge_full/charge_full_design ≈ 47%`，
`bq_bms` 里单电芯 `soh=86`，两者单位与串并联关系不同，工具只把它作为警告打印，
不会伪造数值。

## 实机验证

刷入静态 overlay 后：

```bash
adb shell cmd overlay list | grep gsiadapt
adb shell cmd overlay dump dev.gsiadapt.pd2172f.power | sed -n '/Mapping/,$p'
```

`Mapping` 里应出现 `0x01170016 -> 0x7f010000 (xml/power_profile -> xml/power_profile)`，
说明 framework 的 `power_profile` 已映射到 overlay。

不刷机时可以用 `--runtime` 临时验证（已在 crDroid 12.12 上验证通过）：

```bash
./tools/gsi-adapt/gsi-adapt build ... --runtime --output ./runtime
adb install -r ./runtime/dev.gsiadapt.pd2172f.power.runtime.apk
adb shell cmd overlay enable --user 0 dev.gsiadapt.pd2172f.power.runtime
# 停用并卸载
adb shell cmd overlay disable --user 0 dev.gsiadapt.pd2172f.power.runtime
adb uninstall dev.gsiadapt.pd2172f.power.runtime
```

注意：

- 直接 `adb install` 一个 `targetPackage=android` 的 overlay 会被拒
  （`signed with different certificates, and the overlay lacks
  <overlay android:targetName>`）。`--runtime` 会加 `android:targetName="public"`
  绕过证书检查，只用于测试，不要用于正式产物。
- `PowerProfile` 在进程内是静态缓存，已经跑着的 `system_server` 不会立刻换值；
  要观察真实效果，启用后重启一次。
- 正式产物仍是 `/product/overlay` 下的静态 overlay，开机自动启用。

## 测试

```bash
python3 -m unittest discover -s tools/gsi-adapt/tests -v
```

测试不读写设备、不需要真实 APK；构建链路的验证用 `build --dry-run` 加一次实际
构建完成。
