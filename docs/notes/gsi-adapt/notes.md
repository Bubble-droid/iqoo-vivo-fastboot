# tools/gsi-adapt 机型适配层（power_profile + display）

> 本文为本地开发记录，设备序列号与本机绝对路径不写入正文；实施中的产物放在
> `.agents/works/gsi-adapt/`，一次性文件放 `.agents/works/gsi-adapt/tmp/`。

日期：2026-12-04
状态：power_profile 实现、单测、runtime overlay 与静态刷入验证完成；设备开机后
overlay 已启用并映射到 `xml/power_profile`，实际耗电统计效果尚未长期观察。
display domain 的最低亮度与斜坡已解决并刷入验证；自动亮度“自动模式下拖低滑块后
不升亮”未解决，已暂缓，等后续新方案再修（见第 9 节）。
目标目录：`tools/gsi-adapt/`

## 1. 目标

为 Doze-off 的 crDroid GSI 增加可复用的机型适配层：

- 输入设备 getprop 快照、GSI 的 `framework-res.apk`、机型 profile；
- 输出可直接交给 `ota2fastboot --overrides DIR` 的目录，不直接改镜像；
- 首项只做电池与充电相关的 `power_profile`；2026-12-04 追加显示 domain
  （最低亮度、自动亮度），后续音频、传感器等复用同一框架；
- 一个工具、一个 profile，内部按 domain 分模块，不为每个硬件项新建工具；
- 与 `tools/recovery-patch/profiles` 同构：`profiles/<设备>-<GSI>/`、设备与 GSI
  匹配、目标文件校验、`--dry-run`、report/json，不匹配直接拒绝。

对外形态学 `tools/font-patch`：只写 overrides，不参与 `super` / AVB / 刷机包生成。

## 2. 设备与 GSI 事实

- 设备：iQOO 9 Pro（PD2172F），SM8450 `taro`，`ro.product.device=2022`，
  `ro.product.model=I2022`。
- 指纹：`iQOO/2022i/2022:12/SP2A.220305.013/compiler250809163527:user/release-keys`。
- GSI：crDroid 12.12 A16 QPR2 vanilla，`ro.vndk.version=32`，
  `ro.crdroid.version=16.0`，SDK 36。
- 设备已 root（KernelSU，`context=u:r:ksu:s0`）。
- health HAL 正常，level / voltage / temp / charge_counter 与 sysfs 一致。

电池 sysfs 的现状：

- `charge_full=1966000`、`charge_full_design=4150000`，比值约 47.4%；
- `bq_bms` 单电芯 `soh=86`、`cycle_count=949`；
- `voltage_now=8372000`，双电芯串联。

这些值由内核 / 电量计上报，overlay 改不了；工具只报警告，不伪造数值。

## 3. GSI 的 power_profile 是占位值

GSI `framework-res.apk` 的 `res/xml/power_profile.xml`：

- `battery.capacity=1000`；
- 多数电流项为 `0.1`；
- CPU 用已过期的 `cpu.speeds.cluster0` / `cpu.active.cluster0`，
  `cpu.clusters.cores=[1]`。

A16 `PowerProfile`（`android16-qpr2-release` 源码确认）：

- 显示键是 `screen.on.display0` 等，完全没有 `*.display0` 才回退旧键
  `screen.on`；
- CPU 簇键是 `cpu.core_speeds.clusterN`、`cpu.core_power.clusterN`、
  `cpu.cluster_power.clusterN`，配合 `cpu.clusters.cores`；
- GSI 的旧 CPU 键不会被读取，CPU 功耗按 0 计算；
- `battery.capacity` 直接用于 mA 与电量百分比换算。

结论：GSI 的 power_profile 会低估耗电、拉长“预计可用时间”，必须按 A16 键名
重写，而不是原样套用原厂 XML。

## 4. 数据源对比

从三份原厂固件提取 `framework-res.apk` 并解析 `power_profile`：

| 来源 | 布局 | battery.capacity | screen.on / screen.full | cpu.idle |
| --- | --- | --- | --- | --- |
| PD2171_A_12.0.20.11（国行 OriginOS 13） | 三簇 | 4700 | 50 / 134 | 9.66 |
| PD2171_A_15.3.19.0（国行） | 单簇旧表 | 5000 | 60 / 295 | 5 |
| PD2172F_EX_A_15.3.19.0（出口） | 单簇旧表 | 5000 | 60 / 295 | 5 |

A15 两份几乎逐项相同，判断是通用模板。A12 这份是唯一按本机硬件标定的：

- CPU 三个簇的频率表与设备 `scaling_available_frequencies` 逐档一致
  （15 / 17 / 20 档，最高 1.7856 / 2.4192 / 2.8416 GHz）；
- `cpu.clusters.cores=[4,3,1]`；
- 带 `battery.capacityPD2172=4700`、`memc.*`、`superresolution` 等
  对应 iQOO 9 Pro 独立显示芯片的键；
- `battery.capacity=4700`，与官方典型容量（双电芯 2350mAh × 2，
  等效 3.87V 4700mAh）一致。

因此 profile 取 A12 这份，三簇表直接用原厂值。

`audio` / `video` 原厂没有同名键，用 `dsp.audio` / `dsp.video`（30 / 296）
近似映射，README 已注明。`ambient.on.display0`、`gps.signalqualitybased`、
`gps.voltage` 原厂没有对应值，保留 GSI 的占位值。原厂 `<modem>` 元素不写入
产物，A16 会用 `modem.controller.*` 回填默认 RAT。

## 5. 实现

工具位于 `tools/gsi-adapt/`：

- `gsi_adapt/profile.py`：加载 profile、解析 getprop（`[k]: [v]` 与 `k=v`
  两种）、机型与 GSI 匹配。机型看 `ro.board.platform`、`ro.vndk.version`、
  `ro.vendor.build.fingerprint` glob、`ro.product.*` 关键字；GSI 看
  `ro.build.version.release/sdk`、`ro.crdroid.version`、`ro.crdroid.build.version`。
- `gsi_adapt/power.py`：用 `aapt2 dump xmltree` 读
  `res/xml/power_profile.xml`，支持 `<item>` 与 `<array><value>`；合并后重新
  生成 XML。解析时按元素类型重置状态，`<modem>` 里的 `T:` 不会漏进上一个数组。
- `gsi_adapt/rro.py`：`aapt2 compile` / `aapt2 link` + `apksigner` 签名，
  自动生成自签名 keystore（密码写同目录 `.pass`，0600）。
- `gsi_adapt/patch.py`：写 `--overrides` 目录，默认拒绝覆盖已有文件，
  `--force` 才替换。
- `gsi_adapt/probe.py`：只读对比，输出变更表；顺带报告电池 uevent
  （温度按 0.1℃ 换算）与 `charge_full/design` 警告。
- `gsi_adapt/cli.py`：`probe` / `build` 两个子命令，`--dry-run`、`--report`、
  `--json`、`--runtime`、`--allow-mismatch`。

RRO 用 GSI 自己的 `framework-res.apk` 作为 `aapt2 link -I` 的 framework
资源，不需要额外安装 `android-platform`。本机用 Arch AUR
`android-sdk-build-tools r37.0.0-2` 提供 `aapt2` 2.20、`apksigner` 0.9、
`zipalign`。

踩坑：

- `apksigner --ks-pass file:` 与 `--key-pass file:` 不能指向同一个文件，
  apksigner 会按行依次消费，第二个读成 EOF；只传 `--ks-pass`，key 密码默认
  跟随 store 密码。
- `adb install` 一个 `targetPackage=android` 的静态 overlay 会被拒：
  `signed with different certificates, and the overlay lacks
  <overlay android:targetName>`。`--runtime` 会加
  `android:targetName="public"` 绕过证书检查，只用于测试，不要用于正式产物。

profile：`profiles/pd2172f-a16-crdroid/profile.json`，关键值：

- `battery.capacity=4700`；
- `screen.on.display0=50`、`screen.full.display0=134`；
- `cpu.idle=9.66`、`cpu.clusters.cores=[4,3,1]`；
- 三簇 `cpu.core_speeds.clusterN` / `cpu.core_power.clusterN` /
  `cpu.cluster_power.clusterN`；
- `radio.active=155`、`radio.scanning=10`；
- `wifi.on=0.1`、`wifi.active=92`、`wifi.scan=10`、`wifi.controller.*`；
- `bluetooth.on=0.3`、`bluetooth.active=66`；
- `gps.on=2`、`camera.flashlight=77`、`camera.avg=826`；
- `modem.controller.idle/rx/tx/voltage=3/80/80/4000`；
- `audio=30`、`video=296`；
- `remove` 里清掉过期的 `cpu.speeds.cluster0`、`cpu.active.cluster0`、
  `cpu.active`。

## 6. 验证

离线：

- 19 个单测通过；
- 真实 GSI `framework-res.apk` + 真机 props 的 `probe`：36 项变更；
- 静态与 `--runtime` 两种 APK 均构建成功（12705 字节）；
- `apksigner verify` v1 / v2 / v3 通过；
- `aapt2 dump xmltree` 能看到 `xml/power_profile`，且没有 `name="Android"`
  杂项。

runtime overlay（不刷机）：

- `adb install` + `cmd overlay enable` 成功；
- `cmd overlay dump` 显示
  `Mapping: 0x01170016 -> 0x7f010000 (xml/power_profile -> xml/power_profile)`；
- 验证后 `disable` + `uninstall`，设备恢复原状。

静态 overlay（完整构建 + 线刷）：

- 用 `font-patch` + `gsi-adapt` 生成 overrides，`ota2fastboot` 构建完整包；
  `verify.sh` 通过，53 个文件。
- 解包 `super.img`（`simg2img` + `lpunpack -p system`），确认
  `system/product/overlay/dev.gsiadapt.pd2172f.power.apk` 已写入，12705 字节，
  与本地构建 sha256 一致。
- 包内 `vbmeta` 对 `boot` 使用 chain partition descriptor（只存公钥），
  所以替换为同密钥签名的 KernelSU boot 不会破坏 AVB 链。
- `flash.sh` 安全线刷 9 项（boot / dtbo / vbmeta / vbmeta_system /
  vendor_boot / recovery / vm-bootsys / vbmeta_vgc / super），全部 OKAY；
  未清数据。
- 之后刷入 KernelSU 修补的 boot，重启进入系统。
- 开机后 `cmd overlay list` 显示 `[x] dev.gsiadapt.pd2172f.power`，
  `STATE_ENABLED`、`mIsMutable=false`、priority 72；
  `cmd overlay dump` 的 Mapping 同上，overlay 路径为
  `/system/product/overlay/dev.gsiadapt.pd2172f.power.apk`。
- 设备端 APK sha256 与本地一致；`cmd overlay lookup --user 0 android
  android:xml/power_profile` 返回 `res/xml/power_profile.xml`；
  logcat 无 PowerProfile 解析错误。
- 根仍为 KernelSU（`context=u:r:ksu:s0`）。

`dumpsys batterystats` 的 "Estimated battery capacity" 是学习值，不读
`battery.capacity`，不能用来验证 4700；以 idmap 映射为准。

## 7. 风险与后续

- `charge_full_design=4150000` 与 `bq_bms=2290` 不一致，可能是双电芯串并联
  或内核上报问题；overlay 改不了。
- 显示功耗取 A12 的 `screen.on=50` / `screen.full=134`，比 A15 的 60 / 295 低；
  若实际面板更亮会低估，改一个值即可。
- `audio` / `video` 是从 `dsp.audio` / `dsp.video` 映射的近似值。
- 实际耗电统计效果尚未长期观察。
- 刷机时在 OEM 身份恢复提示处中断，未重刷 `vbmeta_oem` / `oem`；这两项与上次
  相同，设备正常启动。
- 后续可为其他机型复制 `profiles/`，同一框架内再加显示、音频、传感器等 domain。

## 8. 复现

```bash
./tools/gsi-adapt/gsi-adapt probe \
  --profile pd2172f-a16-crdroid \
  --device-props props.txt \
  --framework-res gsi-framework-res.apk \
  --battery-uevent battery-uevent.txt

./tools/gsi-adapt/gsi-adapt build \
  --profile pd2172f-a16-crdroid \
  --device-props props.txt \
  --framework-res gsi-framework-res.apk \
  --output overrides \
  --keystore gsi-adapt.p12

python3 -m ota2fastboot <update-full> \
  --gsi <gsi.img> \
  --recovery <recovery.img> \
  --overrides overrides \
  --avb-key avb.pem \
  --output out/<package>
```

单测：

```bash
python3 -m unittest discover -s tools/gsi-adapt/tests
```

## 9. 显示 domain：亮度与自动亮度

> 2026-12-04 追加。最低亮度与斜坡已解决并刷入验证；自动亮度在“自动模式下拖低
> 滑块”后不升亮的问题未解决，已暂缓，等后续新方案再修。原计划与临时产物已合并
> 到本节，`.agents/works/display-adapt/` 已清理。

### 9.1 目标

1. 用原厂固件的自动亮度曲线替换 GSI 的空曲线，恢复自动亮度；
2. 修掉亮度条拉到最低时完全黑屏的问题；
3. 复用现有 profile / probe / build / overrides 机制，输出静态 RRO；
4. 一个工具、一个 profile，内部按 domain 分模块：`...power.apk` 与
   `...display.apk` 各出一个 APK。
   （2026-12-08 已改为合并成一个 APK，见第 10 节。）

### 9.2 最低亮度黑屏的根因

- SystemUI 滑块的取值范围来自 `BrightnessInfo.brightnessMinimum/Maximum`；
  `ScreenBrightnessDisplayManagerRepository.getMinMaxLinearBrightness()` 直接用它。
- `DisplayPowerController.saveBrightnessInfo()` 里：
  `minBrightness = max(stateMin, min(mBrightnessRangeController.getCurrentBrightnessMin(), stateMax))`。
- `mBrightnessRangeController`（HBM 控制器）的 min 在 `createHbmControllerLocked()`
  里硬编码为 `PowerManager.BRIGHTNESS_MIN`（0.0），RRO 改不到。
- `stateMin` 来自 `BrightnessClamperController` 聚合状态，默认也是 0.0。
- 所以把 `config_screenBrightnessSettingMinimumFloat` 改成非零**不会**抬高滑块下限。
- GSI 的 `config_screenBrightnessBacklight` / `config_screenBrightnessNits` 为空，
  `DisplayDeviceConfig` 走 `setSimpleMappingStrategyValues()`：亮度 0 → 背光 0。
- 原厂下限 `config_screenBrightnessSettingMinimum=10`，
  `mBacklightMinimum=9/254≈0.0354`；设备背光节点 max 2047，
  setting 10 → 73，setting 102 → 814。

### 9.3 亮度映射方案

采用**亮度映射数组**，不用 even-dimmer / displayconfig：

- `config_screenBrightnessBacklight=[4,255]`
  （首项等于最终整型下限，不是原厂 10）；
- `config_screenBrightnessNits=[2.0,800.0]`（面板 HDR 峰值 800 nits，近似）；
- `DisplayDeviceConfig.createBacklightConversionSplines()` 会把 `mBacklight[0]`
  映射到亮度 0，因此滑块 0% → 背光 24/2047，不再是 0；
- 纯 values RRO，不需要 `/product/etc/displayconfig`，不引入 Extra dim；
- **必须同时降整型 `config_screenBrightnessSettingMinimum`**：只改数组首项会被
  `constrainNitsAndBacklightArrays()` 钳回 `mBacklightMinimum`（10 → 0.0354 →
  背光 73）。最终改成 4，对应 `(4-1)/254=0.011811024` → 背光 24；
- `constrainNitsAndBacklightArrays()` 要求首项 ≤ `mBacklightMinimum`、末项 ≥
  `mBacklightMaximum`，否则抛 `IllegalStateException`（可能开机循环）。
  构建时按 GSI 当前整型最小值校验。

### 9.4 自动亮度曲线

- GSI：`config_automatic_brightness_available=false`，
  `config_autoBrightnessLevels` / `config_autoBrightnessLcdBacklightValues` 为空。
- 原厂 A12：15 个 lux 点
  `16 32 50 100 140 180 240 300 600 1000 2000 3000 4000 8000 10000`，
  对应 16 个背光
  `30 40 50 60 70 80 102 102 102 102 102 180 200 210 230 255`。
- 采用该曲线并打开 `config_automatic_brightness_available=true`。
- 设备 ALS：`tcs3707 Ambient Light Sensor Non-wakeup`，type
  `android.sensor.light`，有数据；`config_displayLightSensorType` 正常。
- 曲线最大 lux 只有 10000，这一点在 9.7 成为关键限制。

### 9.5 资源改动汇总

| 资源 | GSI 原值 | 最终值 | 作用 |
| --- | --- | --- | --- |
| `config_screenBrightnessSettingMinimum` | 10 | 4 | 降滑块下限 |
| `config_screenBrightnessBacklight` | 空 | `[4,255]` | 亮度 0 映射到背光 24 |
| `config_screenBrightnessNits` | 空 | `[2.0,800.0]` | 完成 nits/backlight 映射 |
| `config_autoBrightnessLevels` | 空 | 原厂 15 点 | 自动亮度曲线 |
| `config_autoBrightnessLcdBacklightValues` | 空 | 原厂 16 点 | 自动亮度曲线 |
| `config_automatic_brightness_available` | false | true | 打开自动亮度 |
| `config_brightness_ramp_rate_slow` | 60 | 150 | 缩短斜坡时间 |
| `config_autoBrightnessShortTermModelTimeout` | 300000 | 120000 → 0 | 熄屏后让短期模型失效 |
| `config_autoBrightnessAdjustmentMaxGamma` | 300% | 100% | 去掉滑块 gamma 压缩 |

- display domain 新增 `fractions` 映射（`<fraction>` 资源），profile 用它覆盖
  `config_autoBrightnessAdjustmentMaxGamma`；
- 单测最终 32 个通过（新增 fraction 渲染/校验、覆盖后下限校验、profile 下限一致性）。

### 9.6 实机验证（r1 / r2 / r3）

r1（映射数组 + 原厂曲线）：

- `dumpsys display`：`mBacklight=[0.035433073,1.0]`、`mNits=[2.0,800.0]`、
  `mBacklightMinimum=0.035433073`，亮度 0 仍有背光；
  `mDdcAutoBrightnessAvailable=true`、`mAppliedAutoBrightness=true`；
- 关闭自动亮度后实测：`0%/1% → 73`、`5% → 74`、`50% → 237`、
  `100% → 2047`（修复前 0% 为 0）；
- 自动亮度开着时 `cmd display set-brightness` 会被覆盖，测下限要先
  `settings put system screen_brightness_mode 0`。

r2（降下限 + 加快斜坡 + timeout=120000）：

- `mBacklight=[0.011811024,1.0]`、`mBacklightMinimum=0.011811024`，
  `mShortTermModelTimeout=120000`；
- 实测：`0%/1% → 24`、`5% → 26`、`100% → 2047`；最低档从 73 降到 24；
- 斜坡：`26 → 2047` 约 1.4 s，`2047 → 24` 约 1.1 s（原约 4.2 s）；
- 室内 30–45 lux、`adj=0`：lux 44.7 → 亮度 0.21345、背光 456。

r3（timeout=0 + maxGamma=100%）：

- 完整包 `verify.sh --quiet` → `Package OK (53 files)`；从 `super.img` 解出
  display APK 12634 字节，sha256 与源文件一致；
- 刷入后 `cmd overlay lookup`：
  `integer/config_autoBrightnessShortTermModelTimeout=0`、
  `fraction/config_autoBrightnessAdjustmentMaxGamma=100.0%`、
  `integer/config_screenBrightnessSettingMinimum=4`；
- `dumpsys display`：`mShortTermModelTimeout=0`、
  `mBacklight=[0.011811024,1.0]`、`mBacklightMinimum=0.011811024`；
- 这些 overlay 确实生效，但**没有解决**“拖低后不升亮”，见 9.7。

runtime overlay 试验：

- `--runtime` 构建的 overlay 安装启用后，`cmd overlay lookup` 能读到 0 / 100%，
  但 `dumpsys display` 仍是 `mShortTermModelTimeout=120000`，软重启 system_server
  也无效；
- 结论：runtime overlay 不能可靠影响 system_server 启动时读取的 framework-res
  配置，必须用 `/product/overlay` 静态 RRO；
- 试验后已卸载 runtime overlay。

### 9.7 r3 仍未解决：拖低后不升亮

用设备端脚本每 1–2 秒记录 `mode / auto_brightness / backlight / lux /
short-term model / user data point / adjustment / wakefulness`，复现过程的关键片段：

| 相对时刻 | lux | 动作 | 结果 |
| --- | --- | --- | --- |
| 0–54 s | 104 | 熄屏，旧控制点 22307 lux / 0.1137 | 背光 0 |
| 54–56 s | 608 | 亮屏，lux 大幅变化，控制点被清 | 亮度 0.390，背光 814 |
| 63–67 s | 763 → 35275 | 进入强光 | 亮度 1.0，背光 2047（HBM） |
| 68 s | 16435 | **在曲线外拖低**，控制点 0.0557 | 背光 137 |
| 70–94 s | 1066 → 50762 | 强光继续变化 | **始终 0.0557 / 137，不升亮** |
| 119 s | 19646 | 再次拖低，控制点 0.141 | 背光 310 |
| 130 s | 5659 | **在曲线内拖低**，控制点 0.349 | 背光 731 |
| 146–155 s | 10664 → 35115 | 强光 | 能升到 0.617 / 0.565，背光 1273 / 1168 |
| 165 s | 13870 | 再次拖低，控制点 0.0578 | 背光 141 |
| 179 s | 655 | 拖到顶，控制点 1.0 | 背光 2047 |
| 186 s | 49 | 回到暗处 | 亮度 0.2097，背光 448 |

结论：

1. **锚点在曲线最大 lux（10000）之外时最严重**：`insertControlPoint()` 把用户点
   追加到曲线末尾；`smoothCurve()` 以该低亮度为上限，把 10000 lux 以下所有点
   钳到同一低值，而锚点以上没有控制点，spline 外推为平段。于是在 16435 lux
   拖低后，即使环境到 50762 lux 仍停在 0.0557 / 背光 137。
2. **锚点在曲线内时**：下方仍被压平，上方按 `permissibleRatio()` 的比例缓升，
   所以 5659 lux 拖低后到 10664 lux 还能升到 0.617，但回不到满亮。
3. `config_autoBrightnessShortTermModelTimeout=0` 只在**熄屏**时让模型失效；
   屏幕常亮期间 `mShortTermModel.mIsValid=true`，`maybeReset()` 不会触发，
   所以环境 lux 从 1066 变到 50762 也不会清掉这个控制点。
4. `maybeReset()` 的重置门槛是 **±60%**（`SHORT_TERM_MODEL_THRESHOLD_RATIO=0.6`），
   不是之前记录的 ±50%；而“在 ±60% 内”会重新验证并保留控制点。
5. `maxGamma=100%` 只让 `gamma=1.0`，去掉了 gamma 对控制点的二次压缩；
   控制点本身仍会压平曲线，所以单独改 gamma 不够。
6. 临时恢复手段：`settings put system screen_auto_brightness_adj 0` +
   `cmd display reset-brightness-configuration`，可立即清掉控制点。
   复位后 spline 在 50 lux 为 0.223（复位前同段被压到 0.0564）。

### 9.8 未采用的方案与后续

- **RRO 扩展曲线到高 lux**（零风险）：把 `config_autoBrightnessLevels` 扩到
  100000 lux，可保证锚点不落在曲线外；但 `smoothCurve()` 的 `MAX_GRAD=1.0`
  仍按 lux 比例限幅，16435 lux 拖到 0.0557 后，50k lux 大约只能回到 0.17
  （背光约 380），到不了满亮。可作为低成本兜底，但不算“完美兼容”。
- **Xposed / KernelSU hook**（效果最好，暂缓）：KernelSU 无内置 Zygisk，需要
  NeoZygisk 或 ReZygisk，再装 Vector（LSPosed 分支，A16 QPR2 需 2.x），作用域选
  `system_server`，hook `com.android.server.display.BrightnessMappingStrategy`：
  - 拦截 `addUserDataPoint(lux, brightness)`：不插入控制点，记录全局增益
    `factor = clamp(brightness / OEM曲线(lux), 0.25, 1.0)`；
  - 拦截 `getBrightness(lux)`：返回 `clamp(OEM曲线(lux) * factor)`；
  - `clearUserDataPoints()` 时重置 factor；
  - 效果：滑块变成全局调光，曲线保形，强光仍能升到接近满亮，低光不被压死；
  - 风险：system_server hook 异常可能开机循环；影响 Play Integrity；
    GSI 更新后类名/签名可能变；与 crDroid 自带亮度功能可能冲突；需要新增一套
    运行时依赖，和本工具“只出 RRO”的定位冲突。
- **App 自管自动亮度**（无 root/hook）：关闭系统自动亮度，前台服务读光感并写
  `screen_brightness`；但耗电、锁屏/Doze、与系统 UI 冲突，不作为首选。
- 当前决定：显示适配到此为止，保留已解决的最低亮度/斜坡/曲线改动；自动亮度
  滑块问题等后续有新的突破再修。

### 9.9 风险

- 最低亮度 4 对应背光 24/2047，夜间很暗；需实机确认可读性与面板低亮表现。
- `config_screenBrightnessNits` 是估算值；当前无 HDR brightness data，
  只影响日志/潜在 HDR 映射，不影响本次修复。
- 静态 RRO 覆盖 framework 的 `values` 资源，需确认 overlayable 策略。
- 自动亮度曲线来自 OriginOS 13，A16 行为可能略有差异。
- `maxGamma=100%` 去掉滑块对整条曲线的 gamma 缩放，滑块手感与原生不同。
- `ShortTermModelTimeout=0` 意味着熄屏后短期模型立即失效；若再次亮屏时 lux
  仍在锚点 ±60% 内，会重新验证并保留控制点。
- runtime overlay 对 system_server 启动时读取的 framework-res 配置不可靠，
  必须走 `/product/overlay` 静态 RRO。

## 10. 合并为单个 overlay APK（2026-12-08）

原先 `power_profile` 与 `display` 各自出一个 APK（`dev.gsiadapt.pd2172f.power` /
`dev.gsiadapt.pd2172f.display`）。两者改的都是 `framework-res` 资源，拆成两个静态
overlay 后同一 target 上叠了两层优先级，启用、停用与排查都要分别处理，实际没有收益。

现在：

- profile 顶层新增 `overlay` 段，只放 `package` 与 `priority`；`power_profile` 与
  `display` 只保留数据（`values` / `arrays` / `fractions` / `remove`）。
- 构建时把 `xml/power_profile.xml` 与 `values.xml` 写进同一个 `res/` 目录，只
  `aapt2 link` 一次，产物是 `product/overlay/dev.gsiadapt.pd2172f.apk`。
- `--domain power`、`--domain display`、`--domain overlay` 三者等价，都构建这个合并包，
  只为兼容旧命令保留；`--domain ims` 仍只出 IMS 文件。
- 没有顶层 `overlay` 段的旧 profile 仍能构建：取第一个存在的资源段的包名。
- 若 `--output` 里还留着旧的 `<package>.power.apk` / `<package>.display.apk`，
  构建后会打印警告，提示删除，避免两层 overlay 同时启用。

实测：合并后的 APK 里同时有 `xml/power_profile`、`array/config_autoBrightnessLevels`、
`integer/config_brightness_ramp_rate_slow` 等条目，manifest 的
`overlay targetPackage='android' priority='500' isStatic='true'` 不变，大小仍为
12705 字节（与原 power 包相同，display 资源只增加了几百字节的 arsc）。

