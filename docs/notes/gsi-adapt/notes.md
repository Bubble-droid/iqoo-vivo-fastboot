# tools/gsi-adapt 机型适配层（首项：power_profile）

> 本文为本地开发记录，设备序列号与本机绝对路径不写入正文；实施中的产物放在
> `.agents/works/gsi-adapt/`，一次性文件放 `.agents/works/gsi-adapt/tmp/`。

日期：2026-12-03
状态：实现、单测、runtime overlay 与静态刷入验证完成；设备开机后 overlay
已启用并映射到 `xml/power_profile`。实际耗电统计效果尚未长期观察。
目标目录：`tools/gsi-adapt/`

## 1. 目标

为 Doze-off 的 crDroid GSI 增加可复用的机型适配层：

- 输入设备 getprop 快照、GSI 的 `framework-res.apk`、机型 profile；
- 输出可直接交给 `ota2fastboot --overrides DIR` 的目录，不直接改镜像；
- 首项只做电池与充电相关的 `power_profile`，后续显示、音频、传感器等复用同一框架；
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
