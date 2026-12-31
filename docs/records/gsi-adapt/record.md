# tools/gsi-adapt 机型适配层（power_profile + display + ims）

> 本文为本地开发记录，设备序列号与本机绝对路径不写入正文。

日期：2026-12-03 23:18（power_profile）、2026-12-04 13:01（display）、2026-12-08 22:57（ims、合并为单 overlay、
设备侧只读复核）
状态：power_profile 实现、单测、runtime overlay 与静态刷入验证完成；设备开机后
overlay 已启用并映射到 `xml/power_profile`，实际耗电统计效果尚未长期观察。
display domain 的最低亮度与斜坡已解决并刷入验证；自动亮度“自动模式下拖低滑块后
不升亮”未解决，已暂缓，等后续新方案再修（见第 9 节）。
ims domain 实现、单测、产物构建与刷入完成；设备侧确认 IMS 服务已注册、APN 已连、
`persist.dbg.*` 三项生效，见第 11 节。
2026-12-08 在 A17 GSI 上做了一次只读复核，逐条比对产物与运行时值，结论与偏差
记在第 10.2 节。
第 12 节记录设备侧电话 / 短信 / 4G 的排查结论，属诊断背景，不是工具产物。
目标目录：`tools/gsi-adapt/`

## 1. 目标

为 Doze-off 的 crDroid GSI 增加可复用的机型适配层：

- 输入设备 getprop 快照、GSI 的 `framework-res.apk`、机型 profile；
- 输出可直接交给 `ota2fastboot --overrides DIR` 的目录，不直接改镜像；
- 首项只做电池与充电相关的 `power_profile`；2026-12-04 追加显示 domain
  （最低亮度、自动亮度），2026-12-08 追加 `ims` domain（IMS APK 与属性预设），
  后续音频、传感器等复用同一框架；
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
- 2026-12-08 已换 crDroid 13.1 A17 GSI：`ro.crdroid.version=17.0`、
  `ro.crdroid.build.version=13.1`、SDK 37，`ro.vndk.version=32` 与内核
  `5.10.233` 不变；profile 的 `gsi` 段已补 17 / 37 / 13.。
- 设备已 root（KernelSU，`context=u:r:ksu:s0`）。
- health HAL 正常，level / voltage / temp / charge_counter 与 sysfs 一致。

电池 sysfs 的现状（2026-12-04 A16 / 2026-12-08 A17 两次读数）：

- `charge_full` 1966000 → 1961000，`charge_full_design=4150000`，
  比值约 47.4% → 47.3%，同一问题；
- `bq_bms` 单电芯 `cycle_count` 949 → 955；`soh` 节点在 A17 内核下已不存在，
  读不到旧值 86；
- `voltage_now` 8372000 → 8705000，双电芯串联。

这些值由内核 / 电量计上报，overlay 改不了；工具只报警告，不伪造数值。

## 3. GSI 的 power_profile 是占位值

GSI `framework-res.apk` 的 `res/xml/power_profile.xml`：

- `battery.capacity` 是占位值：A16 GSI 为 `1000`，A17 GSI（crDroid 13.1）为 `2`；
- 多数电流项为 `0.1`；
- CPU 用已过期的 `cpu.speeds.cluster0` / `cpu.active.cluster0`，
  `cpu.clusters.cores=[1]`。

A17 GSI 的其余占位值与 A16 一致，可作为跨版本参照：`config_brightness_ramp_rate_slow=60`、
`config_autoBrightnessShortTermModelTimeout=300000`、
`config_autoBrightnessAdjustmentMaxGamma=300%`、
`config_automatic_brightness_available=false`、
`config_screenBrightnessSettingMinimum=10`。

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
  （这里的 72 是运行时重新编的扫描序号，不是 manifest 的 `priority=500`，
  见 10.1。）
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
  --ims-apk org.codeaurora.ims.apk \
  --output overrides \
  --keystore gsi-adapt.p12

python3 -m ota2fastboot <update-full> \
  --gsi <gsi.img> \
  --recovery <recovery.img> \
  --overrides overrides \
  --avb-key avb.pem \
  --output out/<package>
```

`props.txt`、`framework-res.apk` 与 `org.codeaurora.ims.apk` 都由
`./dev/prepare-inputs.sh` 备齐，无需连手机。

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

### 9.8 后续：已由 Xposed 模块解决

- **RRO 扩展曲线到高 lux**（零风险）：把 `config_autoBrightnessLevels` 扩到
  100000 lux，可保证锚点不落在曲线外；但 `smoothCurve()` 的 `MAX_GRAD=1.0`
  仍按 lux 比例限幅，16435 lux 拖到 0.0557 后，50k lux 大约只能回到 0.17
  （背光约 380），到不了满亮。可作为低成本兜底，但不算“完美兼容”。
- **已实施：Xposed 模块 `modules/xposed/pd2172f-brightness`**（结论）
  - 环境：KernelSU + `zygisksu` + Vector 2.2（libxposed API 102），作用域 `system`。
  - 挂载点必须是**具体子类** `BrightnessMappingStrategy$SimpleMappingStrategy` /
    `$PhysicalMappingStrategy`；这三个方法在基类是 `PUBLIC ABSTRACT`，挂基类完全无效
    （早期实现失效的根因）。
  - `addUserDataPoint(lux, brightness)` 不再调用 `proceed()`，即不插控制点，
    只记录 `(userLux, userBrightness)`；
  - `getBrightness(lux, pkg, cat)` 把曲线归一化到 `[0, 1]`（原曲线首点 0.1036
    只对应滑块约 55%，归一化后才覆盖 2 nits–800 nits），并把内部平台段按对数 lux
    插值展开；随后叠加用户偏移，权重随 `|log10(1+lux) - log10(1+userLux)|` 衰减，
    超过 `0.5` 个数量级（约 3.2 倍）即完全回到原曲线；
  - 复位：实测本 build 的 `clearUserDataPoints()` 只由 `resetShortTermModel()`
    调用，而后者经 `switchMode()` 且有 `isInIdleMode()` 等前置条件，熄屏/关开自动
    都不触发。改挂 `AutomaticBrightnessController.setLightSensorEnabled(Z)Z`，
    该值变化即熄屏、亮屏、关开自动亮度，以此作为复位信号。
  - 效果：拖到哪就是哪（实测 `lux=1.8586` 拖到 `0.1929`，输出精确等于 `0.1929`），
    离开该光照后回到原曲线（10 lux 起权重为 0），10000 lux 仍为 `1.0`。
- **App 自管自动亮度**（无 root/hook）：关闭系统自动亮度，前台服务读光感并写
  `screen_brightness`；但耗电、锁屏/Doze、与系统 UI 冲突，不作为首选。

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

### 10.1 运行时 `mPriority` 是扫描序号，不是 manifest 的 `priority`

`dumpsys overlay` / `cmd overlay dump` 里的 `mPriority` 由 `OverlayManagerService`
按扫描顺序重新编号，与 manifest 的 `android:priority` 不是一回事。实测对照：

| overlay | manifest priority | 运行时 mPriority |
| --- | --- | --- |
| `android.overlay.lineage` | 300 | 9 |
| `android.overlay.vrro` | 1000 | 61 |
| `dev.gsiadapt.pd2172f` | 500 | 80 |
| `me.phh.treble.overlay.misc.minimal_brightness` | 8002 | 82 |
| `me.phh.treble.overlay.highpriomisc` | 8998 | 83 |

所以：

- 判断某个资源最终由谁提供，只能看 `cmd overlay lookup --verbose`；
  它打印 `Found initial` / `Overlaid` / `Best matching is from`，最后一行是值。
- 不能拿两个 overlay 的 `mPriority` 直接比大小，也不能拿它和 manifest 对照。
- 第 6 节记的 "priority 72"、本节旧记录的 "priority 500" 分别是序号与声明值，
  两者都对，只是语义不同。

同 target 上常有多个 overlay 写同一资源，例如 `string/config_clockFontFamily`
被 90 多个字体 overlay 同时定义，`integer/config_screenBrightnessSettingMinimum`
被 `dev.gsiadapt.pd2172f` 与 `me.phh.treble.overlay.misc.minimal_brightness`
同时定义。多个静态 overlay 并存时，运行时优先级高者胜出。

### 10.2 设备侧复核（2026-12-08，A17 GSI）

只读采集，未写入、未重启：

- 产物一致：`/system/product/overlay/dev.gsiadapt.pd2172f.apk` 12705 字节、
  sha256 与本机 `overrides` 产物逐字节相同；`product/etc/init/gsi-adapt-ims.rc`
  与 `product/app/org.codeaurora.ims/org.codeaurora.ims.apk` 的 sha256 也一致。
- power_profile：`dumpsys batterystats --power-profile` 展开 45 个键，profile 的
  27 个 `values` 全部命中且数值一致，9 个数组长度与内容一致，`remove` 的
  `cpu.speeds.cluster0` / `cpu.active.cluster0` / `cpu.active` 已消失。
- display：`cmd overlay lookup` 全部命中 gsi-adapt，
  `SettingMinimum=4`、`ramp_rate_slow=150`、`ShortTermModelTimeout=0`、
  `MaxGamma=100.0%`、`automatic_brightness_available=true`、
  `Backlight=[4,255]`、`Nits=[2.0,800.0]`、曲线 15 lux / 16 背光点。
- `dumpsys display`：`mBacklight=[0.011811024,1.0]`、`mBacklightMinimum=0.011811024`、
  `mShortTermModelTimeout=0`、`mMaxGamma=1.0`、`mAutoBrightnessAvailable=true`；
  `mBrightnessLevelsMap` 的 16 个点与 `(raw-4)/251` 逐点吻合。
- `dumpsys power`：`mScreenBrightnessMinimum=0.011811024` = `(4-1)/254`。
- 斜坡进到运行时（前文未记）：`mBrightnessRampSlowIncrease=0.5866142`≈150/255、
  `mBrightnessRampFastIncrease=0.70472443`≈180/255，与 `ramp_rate_slow=150` 对得上。
- ims：`cmd phone ims get-ims-service -d` 返回 `org.codeaurora.ims`，
  `privateFlags` 含 `PRIVILEGED` / `PRODUCT`；IMS APN `CONNECTED`（IPv4v6，
  P-CSCF 为 IPv6）；`persist.dbg.*` 三项均为 1 且已落
  `/data/property/persistent_properties`；`ro.com.google.gmsversion=17_202606`
  由 `/system/product/etc/init/gapps.rc` 写入，反证 product 侧 rc 会被 init 解析。
- idmap 健康：`/data/resource-cache` 的 231 个文件逐个 `idmap2 dump` 全部通过，
  开机日志里的 `idmap2 create-multiple failed` / `failed to parse idmap header`
  只是噪声，未影响实际映射。

一处容易误判的现场：设备侧还装着一个手工补的
`me.phh.treble.overlay.misc.minimal_brightness`（写
`config_screenBrightnessSettingMinimum=1`），它在 `cmd overlay list` 里显示 `[x]`、
`mState=STATE_ENABLED`、运行时 `mPriority=82` 高于 gsi-adapt 的 80，但
`cmd overlay lookup` 拿到的仍是 4。原因是它的 manifest 带

```
android:requiredSystemPropertyName="persist.sys.overlay.minimal_brightness"
android:requiredSystemPropertyValue="true"
```

而该属性当前是 `false`（`persist.sys.overlay.nightmode` 才是 `true`），
所以它被静态 overlay 的条件过滤掉，实际不参与覆盖。`dumpsys overlay` 里
`mConstraints` 显示 `None` 不代表条件已满足，判断生效与否要看属性值本身。

风险：若有人把 `persist.sys.overlay.minimal_brightness` 设成 `true`，
`min` 会变成 1，与 `config_screenBrightnessBacklight` 首项 4 失配，
`constrainNitsAndBacklightArrays()` 会把数组首项钳到 `mBacklightMinimum`
（`(1-1)/254=0`），最低亮度回到背光 0，即 9.2 的黑屏问题复现。要保留该
PHH overlay 时，应把两边的最小值对齐。

## 11. ims domain：让产物刷完就能打电话

> 2026-12-08 追加，原独立记录 `docs/notes/ims-preset/` 已并入本节。
> 设备侧的前置排查见第 12 节。

### 11.1 目标

让 `ota2fastboot --overrides` 的产物刷完就能打电话、发短信、用 4G，不必再进
TrebleApp 手动勾选。原始设想的三项：

1. 安装 Qualcomm IMS APK（`org.codeaurora.ims`）。
2. 开 TrebleApp 的 “Request IMS network”。
3. 开 TrebleApp 的 “Force the presence of 4G Calling setting”。

### 11.2 设备事实（crDroid 13.1 / Android 17 / SDK 37）

- 内核 5.10.233，LTE 46000 CMCC，voice/data `IN_SERVICE`，IMS APN `CONNECTED`，
  电话、短信、4G 数据均实测可用。
- `org.codeaurora.ims` 装在 `/data/app`，`privateFlags` 含 `PRIVILEGED`，
  `sharedUser=android.uid.phone`，SELinux 域 `radio`，进程 user `radio`。
- 该包未进 `priv-app` 却拿到特权，是因为 GSI 的 `services.jar` 里有
  `PackageManagerServiceUtils.doesSignatureMatchPHH()`：PHH TrebleDroid 签名
  （以及 Langsdorff 签名）被当作平台签名，`ScanPackageUtils` 据此
  `setSignedWithPlatformKey`，`SELinuxMMAC` 把 seinfo 置为 `platform`。
- `org.codeaurora.ims` 的签名确实是 `CN=TrebleDroid, O=TrebleDroid`，
  SHA-256 `9f6b1fac…`，与 `PHH_SIGNATURE` 常量一致。
- 当前属性：`persist.sys.phh.ims.caf=true`、`aosp=false`、`floss=false`、
  `sec=false`、`persist.vendor.vilte_support=0`、
  `persist.dbg.volte_avail_ovr=1`、`wfc_avail_ovr=1`、`allow_ims_off=1`。
- `/data/property/persistent_properties` 里确实存有这三个 `persist.dbg.*`。

### 11.3 属性通道的选择

`persist.dbg.volte_avail_ovr` / `wfc_avail_ovr` 在
`plat_property_contexts` 里是 `telephony_config_prop`；`persist.dbg.allow_ims_off`
没有精确条目，落 `default_prop`。

`plat_sepolicy.cil` 的授权情况：

| 域 | telephony_config_prop | default_prop | system_prop |
| --- | --- | --- | --- |
| `init` | 由 `allow init property_type (set)` 覆盖 | 同左 | 同左 |
| `vendor_init` | 有 | 无 | 无 |
| `system_app` | 无（在 system_ext 策略里才有） | 无 | 有 |

结论：想三项都写，只有 `init` 一个域能全包。

于是不碰 `build.prop`（需要整文件替换、余量与格式都不可靠），改用一个
`product/etc/init/*.rc`：

- `init` 会解析 `/product/etc/init`（`LoadBootScripts`），设备上的
  `/system/product/etc/init/gapps.rc` 就是现成例子：它 `setprop
  ro.com.google.gmsversion 17_202606`，`getprop` 读到的正是该值，说明 product 侧
  rc 确实被执行、`init` 域确实能写属性。
- 触发器用 `on load_persist_props_action`。`init.rc` 在 `post-fs-data` 里先
  `load_persist_props`，紧接着 `trigger load_persist_props_action`，所以脚本在
  `/data/property` 装载之后执行，能覆盖上一轮的持久值。
- `init` 的 `setprop` 走 `InitPropertySet` → `HandlePropertySetNoSocket`，不带
  socket，`PropertySet` 里 `socket && persistent_properties_loaded` 不成立，因此
  不会写回 `/data/property`；每次开机重新下发即可。

### 11.4 “Request IMS network” 不预设

它是 TrebleApp 的 SharedPreferences 布尔值（`key_ims_request_network`），不是属性，
构建期只能改 XML，而 `/data/data/.../shared_prefs` 属于用户数据，overrides 碰不到。

已实测：IMS PDN 由 telephony 自己建。`DataNetworkController` 的
`mImsDataNetworkState` 由带 IMS 能力的 `DataNetwork` 驱动，`ApnIms` 自行
`addCapability(4)`；`dumpsys connectivity` 里 `me.phh.treble.app` 的
REQUEST 212 只是额外监听者，不是 PDN 的前提。因此该开关非必需。

“Use the AOSP IMS stack” 与 CAF 栈二选一：打开后 `ImsStack`
（`/system/system_ext/priv-app/ImsStack`）接管，`--ims-apk` 装的 CAF 栈不再使用。
本工具按 CAF 栈预设，不动 AOSP 栈。

### 11.5 实现

- 新模块 `gsi_adapt/ims.py`：读 APK 包名（`aapt2 dump badging`）、校验属性名与值、
  生成 rc、给出 changes 与警告。
- `patch.py` 增加 `write_bytes()`，`write_overrides()` 改为薄封装。
- `cli.py`：`--domain` 增加 `ims`；`--ims-apk`；`--framework-res` 改为按需
  （只构建 ims 时不需要）；构建循环支持一个 domain 多文件输出；report/json 增加
  `outputs` 列表。
- profile 增加 `ims` 段：`apk_dir`、`init_rc`、`properties`。
- profile 的 `gsi` 段补上 17 / 37 / 13.，因为 A17 已验证可用。

产物（与第 10 节的合并 overlay 同一目录）：

```
overrides/
├── product/overlay/dev.gsiadapt.pd2172f.apk        # power_profile + display
├── product/app/org.codeaurora.ims/org.codeaurora.ims.apk
└── product/etc/init/gsi-adapt-ims.rc
```

rc 内容：

```
on load_persist_props_action
    setprop persist.dbg.volte_avail_ovr 1
    setprop persist.dbg.wfc_avail_ovr 1
    setprop persist.dbg.allow_ims_off 1
```

### 11.6 验证

已做：

- `python3 -m unittest discover -s tools/gsi-adapt/tests`：43 项通过（当轮；现在 44）。
- `python3 -m unittest discover -s tests`：17 项通过。
- 用真实 `org.codeaurora.ims.apk` 与设备 getprop 快照实际构建，产出合并后的
  `product/overlay/dev.gsiadapt.pd2172f.apk`、`product/app/org.codeaurora.ims/...` 与
  `product/etc/init/gsi-adapt-ims.rc`；`--domain ims` 时不需要 `--framework-res`；
  `--dry-run`、`--report`、`--json` 均正常。

未做（设备条件不允许）：

- 实机验证 rc 是否被 init 解析。设备 `/` 是只读 dm，`/system` 无法 remount；
  原厂内核不支持 overlay，KernelSU 模块也挂不上。故只能用
  `gapps.rc` 的同类证据间接支撑。
- 刷机验证 IMS 栈与三个属性在全新安装上的效果。

2026-12-08 设备侧只读复核（A17 GSI，产物已刷入）：

- `pm path org.codeaurora.ims` →
  `/system/product/app/org.codeaurora.ims/org.codeaurora.ims.apk`，
  与 `overrides` 产物 sha256 一致；`privateFlags` 含 `PRIVILEGED` / `PRODUCT`，
  说明 `doesSignatureMatchPHH` 路线在新 GSI 上依然成立。
- `cmd phone ims get-ims-service -d` 返回 `org.codeaurora.ims`，
  AIDL IMS 服务已注册（不再是第 12.4 节的空输出）。
- IMS APN `state: CONNECTED`，IPv4v6，P-CSCF 为 IPv6 地址。
- `persist.dbg.volte_avail_ovr` / `wfc_avail_ovr` / `allow_ims_off` 三项均为 1，
  且已写进 `/data/property/persistent_properties`。
- `/system/product/etc/init/gsi-adapt-ims.rc` 存在，sha256 与产物一致；
  `/system/product/etc/init/gapps.rc` 写入的 `ro.com.google.gmsversion=17_202606`
  能被 `getprop` 读到，反证 product 侧 rc 确实被执行。
- 仍未做：拨号实测（本次只读，未发起通话）。

### 11.7 风险

- rc 落在 `product/etc/init`，由 `init` 解析。若某 GSI 不解析该目录，属性不会生效；
  此时 `getprop` 会显示缺失，属于易诊断的失败。
- 装到 `product/app` 依赖 GSI 的 `doesSignatureMatchPHH`。换到没有该补丁的 GSI 时，
  该包拿不到特权，需要把 profile 的 `apk_dir` 改成 `product/priv-app`。
- APK 由用户通过 `--ims-apk` 提供，不进仓库；来源与签名需自行确认。默认从
  release `build-inputs` 下载，见 [构建资源](../build-pipeline/record.md)。
- `persist.dbg.*` 是调试开关，覆盖了运营商对 VoLTE/WFC 能力的判断；IMS 注册失败时
  设置里仍可能显示开关，需以 `dumpsys telephony.registry` 的实际注册状态为准。

## 12. 设备侧排查：CMCC 电话 / 短信 / 4G

> 2026-12-04 起，2026-12-08 收尾。原独立记录 `.agents/works/cmcc-telephony/`
> 已并入本节。这是诊断背景，解释第 11 节为什么要预设 IMS。

### 12.1 初始症状（crDroid 12.12 A16 GSI，干净数据）

- `gsm.sim.state=LOADED,ABSENT`：SIM1 已识别，SIM2 无卡。
- `persist.radio.multisim.config=dsds`，`ro.boot.opt_sim_count=2`。
- `mServiceState`：voice/data 均 `OUT_OF_SERVICE`，CS/PS WWAN `DENIED`，
  RAT 为 GSM/GPRS，MCC 460 MNC 20，`availableServices=[EMERGENCY]`。
- `mobile_data=0`，APN 查询为空（清数据后未 provisioning）。
- `persist.sys.phh.ims.caf=false`；`cafims_telephony` overlay 已启用。

### 12.2 根因一：allowed network types 不含 LTE

- `cmd phone get-allowed-network-types-for-users -s 0` 只返回
  `GPRS|EDGE|UMTS|HSDPA|HSUPA|HSPA|HSPA+|GSM`，没有 LTE。
- 因此 modem 只在 2G/3G 扫描，落在 GSM 46020 上，CS/PS 都被
  `REG_DENIED_EM`，`reasonForDenial=NONE`（RIL 缺失败原因）。
- 修正：`cmd phone set-allowed-network-types-for-users -s 0
  11001111101111111111`（NR|LTE|CDMA|EVDO|GSM|WCDMA，二进制格式）。
- 结果：立即注册 LTE 46000 CMCC，`IN_SERVICE`，
  `getRilVoiceRadioTechnology=14(LTE)`，`availableServices=[VOICE,SMS,VIDEO]`，
  带宽 20 MHz，Band 3，TAC 34566。

### 12.3 根因二：数据已连上，但被运营商侧拦截

- `rmnet_data1` 拿到 `10.34.227.140/29`，网关 `10.34.227.141`，
  DNS `218.202.3.3/218.202.4.4`，APN `cmnet`，state CONNECTED。
- DNS 可解析；`curl http://connectivitycheck.gstatic.com/generate_204`
  返回 302，`Location: http://wap.yn.10086.cn/charge2021/charge/offer-flowfree?...`。
- `https://www.baidu.com` 返回 000，TCP 443 不通。
- 判断：设备侧数据链路正常，是 SIM 侧流量/套餐被 CMCC 重定向，
  非 GSI 问题；需用户查 10086 或换有流量的卡验证。

### 12.4 根因三：没有 IMS APK，VoLTE 不可用

- `pm list packages` 无 `me.phh.ims`、无 `com.qti.ims` / `org.codeaurora.ims`。
- `cmd phone ims get-ims-service -c/-d` 输出为空。
- 拨 1008611 后 `GET_CURRENT_CALLS` 为 CS `DIALING`，30 秒不前进；
  日志 `ImsService not up yet - timeout waiting for connection`。
- 设备存在 AIDL 服务 `vendor.qti.hardware.radio.ims.IImsRadio/imsradio0`，
  TrebleApp 会选择 `ims-caf-s.apk`（Qualcomm S+ vendor）。
- 原厂固件 `system_ext/priv-app/ims/ims.apk` 也是 `org.codeaurora.ims`，
  但依赖 `qti-telephony-hidl-wrapper`、`qti-telephony-utils`、`ims-ext-common`
  三个 system_ext/product Java 库，GSI 上没有；暂不采用。
- phh `ims-caf-s.apk` 是自包含的，但 manifest 带
  `sharedUserId="android.uid.phone"`，与 crDroid release key 不匹配，
  `adb install` 报 `INSTALL_FAILED_SHARED_USER_INCOMPATIBLE`。

### 12.5 根因四：欠费/停机（当时高概率，后由用户确认）

- IMS 进程正常启动、AIDL HAL 连通后，`REQUEST_IMS_REGISTRATION_STATE`
  返回 `state: 2`（未注册），`radioTech: 2147483647`（无效），`errorCode: 0`。
- 数据链路正常但 HTTP 302 跳充值页，HTTPS 公网返回 000；`rmnet_data1` 有 IP。
  链路层未断，是运营商侧拦截。
- CS 呼叫卡 `DIALING`、IMS 注册不上、数据被充值页拦截，三者共同指向
  SIM 欠费/停机。欠费状态下无法区分 GSI 与运营商问题。

### 12.6 改造 phh IMS APK 的边界（已放弃）

- TrebleApp 的 `key_ims_install_apn` 下载的正是 `ims-caf-s.apk`，
  同样带 `sharedUserId="android.uid.phone"`，绕不开签名冲突。
- 去掉 `sharedUserId`/`persistent`/`coreApp`/`singleUser` 后用自签名安装，
  Android 会拒绝绑定（`not exported from uid`）；再去掉 `coreApp` 后才可绑定。
- 普通 app 域访问 vendor IMS HAL 需 permissive（SELinux `find` 被拒）。
- 还可运行的前提：`READ_PHONE_STATE` 手动授予；patch 两处跨用户广播
  （`ImsServiceStateReceiver.showHDIcon`、`ImsServiceSub.sendBroadcastForDisconnected`）。
- 即使跑到注册状态机，`MODIFY_PHONE_STATE` / `INTERACT_ACROSS_USERS_FULL`
  是 radio 域特权，普通 app 补不齐（Binder 抛 SecurityException）。
- 干净落地需 crDroid 平台私钥签成系统/radio 应用。本地只有 phh test key，
  无 crDroid 私钥，此路暂不可行。改走第 11 节的“用 PHH 签名 APK + 依赖
  `doesSignatureMatchPHH`”路线。

### 12.7 SMSC 强制设置（2026-12-07）

- 原值：`RILJ GET_SMSC_ADDRESS` → `"+8613800871500",145`（带引号与 TON/NPI 后缀，
  由 modem/NV 提供，不是 SIM 里读出来的空值）。
- Android 16 的写入接口已从 `IIccSmsInterfaceManager` 换成
  `ISms.setSmscAddressOnIccEfForSubscriber(String smsc, int subId, String callingPkg)`，
  实现走 `SmsController` → `IccSmsInterfaceManager.setSmscAddressOnIccEf`。
- 格式要求（实测）：裸 `8613800877500`、`+8613800877500` 都被 RIL 拒成
  error 56 `INVALID_SMS_FORMAT`；必须给 `"8613800877500",145` 这种带引号 +
  类型后缀的形式。
- 结果：`SET=true`，随后 `GET_SMSC_ADDRESS` 返回 `"+8613800877500",145`。
- `persist.sys.phh.patch_smsc` 保持 `false`。该 patch 只按逗号切第二段，
  对 `"号码",145` 会取到 `145`，开启反而破坏取值。
- 工具：`app_process` 跑的小 Java 类，需 KernelSU root，因为写 SMSC 要
  `MODIFY_PHONE_STATE`。
- 重启持久性已验证：写入后重启（uptime 归零），后续多次 `GET_SMSC_ADDRESS`
  仍是 `"+8613800877500",145`，说明 modem 确实写进了 SIM EF_SMSC，不需要
  每次开机重跑。
- 注意：框架侧 `getSmscAddressFromIccEfForSubscriber` 对这种带 `,145` 后缀的格式
  解析失败，返回空串；判断真实值只能看 `RILJ GET_SMSC_ADDRESS` 与
  `PHH: Got weird SMSC` 日志。

### 12.8 收尾：A17 GSI + PHH IMS（2026-12-08）

- 换用 crDroid 13.1 GSI（`crDroid-13.1-GSI_treble_arm64-ab-GAPPS-20261202.img`）。
- GSI：Android 17 / SDK 37；`system` 按 GSI 需求设为 3.5 GiB。
- 固件内核仍是 `5.10.233`。构建时按 Android 17 → 5.15 的规则给出警告，但设备
  实际正常启动，未停在 `bpfloader`；`check_kernel` 的提示已改为“可能仍能启动，
  但依赖新内核的功能可能缺失”，README 两语同步。
- 在 PHH Treble Settings 内安装 IMS（`org.codeaurora.ims`），启用请求 IMS、
  4G 优先等选项；`persist.sys.phh.ims.caf=true`。
- 网络：LTE 46000 CMCC，voice/data 均 `IN_SERVICE`，Band 3，20 MHz。
- IMS：中国移动 IMS APN `state: CONNECTED`，IPv4v6，P-CSCF 为 IPv6 地址。
- 结果：电话（1008611 呼出）、短信收发、4G 数据均已由用户实测可用。
- 已回退的临时改动：`setenforce 1`、卸载测试 APK、删 KernelSU 模块
  `cmcc_ims`、删测试用 `hidden_api_policy*`；未改 IMEI、未刷 modem、未清数据。

### 12.9 结论

设备侧的三个问题（网络类型、运营商拦截、缺 IMS APK）都排查清楚了；真正的修复
只有两条：让 telephony 允许 LTE，以及装上能被当作平台签名的 IMS APK。前者是
用户设置，后者已固化成第 11 节的 ims domain。

> 后续任务（AOD 开关恢复与补充原厂 overlay，2026-12-30 ~ 2026-12-31）见 [record-2.md](record-2.md)。
