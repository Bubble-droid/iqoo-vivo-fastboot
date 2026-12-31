# GSI 构建的 super 逻辑分区处理

> 本文为本地开发记录，设备序列号与本机路径已脱敏；文中构建产物路径可能已清理。

日期：2026-12-01 17:24 ~ 2026-12-02 23:30
状态：实现完成；真实 OTA + crDroid GSI 构建、AVB 校验与实机刷入通过。
合并来源：原 `gsi-drop-skipped-partitions` 与 `gsi-oem-retain` 两份记录。

## 1. 背景

crDroid GSI 内 `/system/system_ext/etc/init/config/skip_mount.cfg` 列出：

```
/oem
/product
/system_ext
/oem/*
/product/*
/system_ext/*
/system/*
/mnt/vendor/my_manifest
/my_manifest
```

AOSP first-stage init 在 `SwitchRoot` 后调用 `SkipMountingPartitions`，按该文件从
fstab 删除匹配项。实机确认 `product`、`system_ext`、`oem` 的 mapper 设备存在但未挂载，
运行时的 `/product`、`/system_ext` 来自 GSI 内嵌的 `/system/product`、
`/system/system_ext`。

OTA 仍把 `product`（约 1.4 GiB）、`system_ext`（约 285 MiB）、`oem`（约 0.9 MiB）
放进 `super`，这些空间不会被挂载，属于浪费。

## 2. 最终行为

- 从原始 GSI 镜像读取 `skip_mount.cfg`，按 AOSP glob 语义匹配逻辑分区挂载点。
- GSI 构建时从 `super` 计划中删除被跳过且 OTA 提供的逻辑分区，
  但始终保留 `system` 与 `oem`。
- 释放出的字节数全部分配给 `system` 逻辑分区。
- `vbmeta_system` 重建时不再引用已删除分区的 hashtree descriptor。
- `--overrides` 仍可写被删除分区的文件：`detect_layout` 会把它们重定向到 GSI 的
  `/system/<name>`（存在内嵌目录时）。
- 提供 `--keep-skipped-partitions` 保留旧布局。
- 不改变非 GSI 构建行为。

### 为什么保留 oem

`oem` 是 `super` 内的逻辑分区，不是独立物理分区。刷机脚本在写完 `vbmeta_oem`
后会执行 `repair_oem`，用 `fastboot flash oem` 写入 OEM 修复镜像。
如果构建时把 `oem` 从 `super` 删除，fastbootd 中不再存在该逻辑分区，
`fastboot flash oem` 会报 `No such file or directory`，设备停在 fastbootd。

保留 `oem`（约 900 KiB）不影响 GSI：`skip_mount.cfg` 仍让运行时跳过挂载它。
这是对早期“删除所有被跳过分区”行为的修正。

## 3. 实现

- `ota2fastboot/overrides.py`：`detect_gsi_skipped_partitions()` 与 glob 匹配。
- `ota2fastboot/builder.py`：
  - `SuperPlan.dropped`、`_drop_skipped()`；
  - raw / sparse 两阶段探测；
  - `--keep-skipped-partitions`；
  - overrides 允许集、日志与 JSON；
  - `oem` 始终保留。
- `ota2fastboot/avb.py`：`vbmeta_system` 只包含仍存在的分区 descriptor。
- `ota2fastboot/cli.py`：新增 `--keep-skipped-partitions`。
- `ota2fastboot/report.py`：BUILD.md / 包内 README 说明删除与空间去向。
- `README.md`、`README.en.md`：更新 GSI 行为、选项表与限制。

设计取舍：

- 只信任 GSI 镜像内的 `skip_mount.cfg`，不根据机型或 OTA 猜分区。
- raw GSI 在 `plan_super` 前探测；sparse GSI 在展开后探测
  （dry-run 下无法探测，保持所有分区并明确日志）。
- 被跳过的 `system` 永不删除；只删除计划中实际存在的非 `system` 分区。
- 释放空间 = 被删分区大小之和，直接加到 `system` 分区大小；不额外做 ext4 扩容。

## 4. 验证

### 4.1 dry-run

- 识别 `/oem`、`/product`、`/system_ext`。
- `super` 仅剩 `odm`、`system`、`vendor`、`vendor_dlkm`、`vgc`。
- `system` 从 3,393,077,248 增至 5,245,550,592 字节。
- `--keep-skipped-partitions` 恢复原始 8 个分区布局。

### 4.2 真实构建

- 带 `--overrides ./overrides` 构建通过。
- `vbmeta_system` 只剩 `odm`、`system`、`vendor`、`vendor_dlkm` 的 hashtree descriptor。
- AVB 自校验 `verified: true`。
- `super.img` 展开 14.0 GiB，5 个分区。

### 4.3 实机

- 早期“删除 oem”的包在 TWRP fastbootd 中刷入时：
  `super` 写入成功，`repair_oem` 写入 `vbmeta_oem` 后重启到 fastbootd，
  `fastboot flash oem` 失败，设备停在 fastbootd。
- 修复为保留 `oem` 后重建整包，从 TWRP fastbootd 进入 bootloader 执行 `flash.sh`：
  - `super` 写入成功；
  - `fastboot flash oem` 显示 `Resizing 'oem'` 后写入成功；
  - 未清数据，重启后 `sys.boot_completed=1`，Android 16 GSI 正常启动；
  - `ro.vivo.oem.name` 为空，符合 GSI 不挂载 `/oem` 的预期。

### 4.4 测试

- 新增 `tests/test_super_skip.py`：`oem` 不被删除，空间只从其他分区回收。
- 根测试 21 项通过。
- `python3 -m compileall -q ota2fastboot common` 通过。

## 5. 已知限制与风险

- 已有旧包无法原地补回 `oem`；需要重建 `super` 后重刷。
- 若某 GSI 的 `skip_mount.cfg` 列了 `/vendor` 等关键分区，删除后是否仍可开机
  取决于 GSI 是否自带替代内容；这是 AOSP 语义，crDroid GSI 已实机验证，
  其他 GSI 仍需确认。
- OEM 修复镜像仍照常打包，`repair_oem` 逻辑不变；保留 `oem` 后该步骤继续可用。
- sparse GSI 在 dry-run 下无法探测，可能低估删除收益。
- 其他机型、其他 GSI 与长期运行稳定性未验证。
- 不修改 `repair_oem` 的顺序；不保留其他未挂载分区，只额外保留 `oem`。

## 6. 时间线

1. 2026-12-01：实现删除 `skip_mount.cfg` 跳过的逻辑分区，空间并入 `system`；
   dry-run、真实构建与实机刷入通过。
2. 2026-12-02：实机发现删除 `oem` 后 `repair_oem` 失败；改为始终保留 `oem`，
   重建整包并从 bootloader 实机刷入通过。

---

## 7. GSI 原厂分区自动清理（2026-12-29）

日期：2026-12-29
状态：实现、单元测试与真实 OTA + GSI 构建验证完成；未做实机刷入验证。

### 7.1 背景与目标

GSI 只替换 `system`，仍挂载的原厂 `vendor` / `odm` / `vendor_dlkm` 中保留着面向原厂
framework 预编译的 ART 产物、目标应用已不存在的 overlay APK，以及与 GSI 冲突或
无法加载的 APK。目标是让 `--gsi` 构建默认清理能由镜像内容证明在 GSI 上无效的文件，
并按清理后的实际内容重建、缩容受影响分区；普通原厂构建行为不变。

用户确认的决策：

- 仅在 `--gsi` 构建默认启用；新增 `--keep-stock-files` 关闭。
- 默认 R1–R3；R4 lib/bin 只扫描报告，不自动删除，不做 opt-in 自动删除。
- 清理后重建真实镜像大小：EROFS 按实际内容重建并缩容逻辑分区到 AVB 所需最小尺寸；
  ext4 用 `resize2fs -M` 缩容并截断到文件系统大小；新大小写入 `super` 计划、AVB
  hashtree 与报告。
- 自动清理并入 `OverridePlan` removals，经现有 `apply_overrides()` 统一处理；
  用户 `--overrides` 优先，冲突路径跳过自动清理。
- 清理导致分区变化时禁用 `--reuse-raw`；`--dry-run` 不提取 OTA 分区，只记录清理会在
  提取后执行，不预览结果。
- 实机刷入、解锁、清数据前必须另行询问。

### 7.2 最终行为

- **R1 ART 预编译产物**：删除仍挂载原厂分区 `<partition>/{app,priv-app}/**/oat`
  目录，保留 APK 本体。
- **R2 不可适用 overlay**：解析 AXML manifest 的 `targetPackage`、`isStatic`；
  目标包在 GSI 与保留原厂分区中均不存在时删除。目标为 `android` 且资源仍存在于
  GSI `framework-res` 的 overlay、目标包存在且部分资源有效的 overlay 保留；资源对比
  使用 `aapt2 dump resources`。无法解析或工具缺失时记录告警并保留。
- **R3 不可用原厂 APK**：删除 `minSdkVersion` 高于 GSI SDK、平台共享 UID 签名冲突、
  缺失 required `<uses-library>`、与 GSI 同包名且签名不同且版本不高于 GSI 的遮蔽 APK；
  签名比较使用 `apksigner`。同包名版本未知、工具缺失或证据不足时保守不删。
- **R4 lib/bin 只报告**：扫描 ELF `DT_INTERP` 目标缺失、未解析 `DT_NEEDED`、悬空内部
  符号链接，写入日志与 `meta/build.json` 的 `stock_cleanup.candidates.lib_bin`，不删除。
  静态依赖分析无法可靠覆盖 APEX、VNDK/LLNDK 命名空间、dlopen 与运行时配置。
- 不清理未挂载/已从 `super` 删除的分区、vendor HAL/固件、`vendor_dlkm` 模块、`etc`
  配置和仍可能生效的 overlay；不按 OEM 包名前缀或单次崩溃记录删除 APP。
- 清理分区按清理后的实际镜像重建并缩容；报告 `meta/build.json` 记录删除路径、分类、
  原因、字节数、分区大小变化与候选/告警；`meta/BUILD.md` 与包 README 给出摘要。
- 清理启用时禁用 `--reuse-raw` 并重新提取原厂分区；`--keep-skipped-partitions` 下仍
  静默探测 GSI `skip_mount.cfg` 的运行时跳过分区，用于过滤不清理的分区。

### 7.3 实现

- 新增 `ota2fastboot/stock_cleanup.py`：
  - 纯 Python AXML manifest 解析（package、versionCode、minSdk、sharedUserId、
    uses-library、overlay target/isStatic/priority）；
  - 只读 EROFS/ext4 镜像遍历与读取，EROFS 读取失败时回退 `dump.erofs --cat`，
    ext4 回退 `debugfs`；
  - GSI 包索引扫描 system APK 与 APEX 内 APK（APEX payload 经 `_ImageView` 支持
    ext4/erofs，APK 物化到临时文件避免内存膨胀）；
  - 实现 R1/R2/R3/R4；`aapt2` 资源对比与 `apksigner` 证书比较带缓存，失败/缺失时
    告警且不删除；
  - `merge_cleanup_plan()` 合并进 `OverridePlan` removals，用户 removals/replacements
    冲突时跳过自动清理。
- `ota2fastboot/overrides.py`：`_apply_erofs()` 重建后按 `_min_avb_partition_size()`
  缩容并写回 `sizes[partition]`；`_apply_ext4()` 支持 `resize2fs -M`、按文件系统大小
  截断、`e2fsck -fn` 校验；`apply_overrides(shrink=...)` 汇总 `shrunk`；
  `detect_gsi_skipped_partitions(quiet=...)` 支持静默探测。
- `ota2fastboot/builder.py`：`--gsi` 且未 `--keep-stock-files` 时在
  `extract_partitions()` 后调用检测并合并清理计划；清理分区集合传给
  `apply_overrides(shrink=...)` 并更新 `plan.sizes`；清理报告写入 `build.json`、
  `BUILD.md` 与包 README；启用清理时禁用 `--reuse-raw`；`--dry-run` 记录无法预览；
  `avb_patch["overrides"]` 仅在用户传入 `--overrides` 时写入。
- `ota2fastboot/cli.py`：新增 `--keep-stock-files`。
- `ota2fastboot/report.py`：BUILD.md 增加清理清单、精确字节数分区大小变化、lib/bin
  候选数与告警；包 README 增加清理摘要。
- 文档：同步 `README.md`、`README.en.md`、`docs/guide/zh/features.md`、
  `docs/guide/en/features.md`、`docs/guide/zh/usage.md`、`docs/guide/en/usage.md`、
  `docs/guide/zh/scope.md`、`docs/guide/en/scope.md`、`ota2fastboot/__init__.py`。

### 7.4 单元测试

新增 `tests/test_stock_cleanup.py`，覆盖：

- AXML manifest 解析字段与非法输入；
- R1 删除 `oat` 保留 APK；
- R2 目标包缺失删除、资源全部失效删除、部分有效保留、工具缺失保留并告警；
- R3 `minSdk` 过高、required uses-library 缺失、平台共享 UID 签名冲突、同包名遮蔽
  版本规则、已有 library 不误删；
- R4 lib/bin 只报告不删除；
- `merge_cleanup_plan()` 用户 removal/file 优先、无既有 plan 时创建；
- CLI `--keep-stock-files` 解析；
- 合成 ext4 镜像 `apply_overrides(shrink=...)` 缩容与 `e2fsck -fn`；
- BUILD.md 清理报告显示精确分区字节数。

`python3 -m compileall -q ota2fastboot common` 通过；`python3 -m unittest discover -s tests`
62 项全部通过。

### 7.5 真实样本只读检测

样本：`PD2172F_EX_A_15.3.19.0.W30.V000L1` + `crDroid-13.1-GSI_treble_arm64-ab-VANILLA-20261202.img`，
只读检测约 38 秒：

- `vendor` 检测到 13 项清理（6 个 `app/*/oat` 共约 528KB 和 7 个失效 overlay APK），
  保留 `VivoFrameworksResRRO.apk`、`FrameworksResTarget_Vendor.apk`、`WifiResTarget*.apk`。
- lib/bin 报告 91 个候选（90 个 ELF 未解析 `DT_NEEDED` + 1 个悬空符号链接），未删除。
- GSI APK 843 个，APEX 44 个；`com.android.wifi.resources` 通过 APEX 索引解析成功。
- 样本镜像：`vendor`、`odm`、`vendor_dlkm` 均为 EROFS；GSI 为 ext4 system-as-root。

### 7.6 真实构建验证

- 默认清理构建退出码 0；检测约 48 秒，删除 13 项、527048 字节（6 个 `oat` + 7 个
  失效 overlay）；`build.json` 中 `overrides` 为 `null`，`stock_cleanup` 记录完整路径、
  分类、原因、字节数、91 个 lib/bin 候选和告警。
- `vendor` EROFS 整树重建成功，实际文件系统大小 1652367360 字节；分区大小从
  1704067072 缩容到 1665556480 字节；`super_partitions` 与 `lpdump` 中 `vendor` 的
  extent（3253040 × 512 = 1665556480）一致。
- 从 `super.img` 解包复核：`fsck.erofs -p` 校验重建后的 `vendor`、`odm`、
  `vendor_dlkm` 全部通过；`e2fsck -fn` 校验 `system` 通过；包内 `verify.sh` 53 个文件
  通过；`avbtool verify_image` 校验 `vendor`、`system`、`odm`、`vendor_dlkm` 以及
  `vbmeta.img --follow_chain_partitions` 全链通过。
- 重建后的 `vendor` 中确认 `VivoFrameworksResRRO.apk`、`FrameworksResTarget_Vendor.apk`、
  `WifiResTarget*.apk` 保留；`VivoResRRO.apk`、`VivoOfficeOverlay.apk`、
  `BBKAccountOverlay.apk` 与 `app/CneApp/oat` 等已删除，`CneApp.apk` 保留。
- `--dry-run`（默认与 `--keep-stock-files`）退出码均 0，日志分别说明清理会在提取后
  执行/被关闭；非 GSI dry-run 不出现清理日志。
- `--keep-stock-files` 完整构建退出码 0，`stock_cleanup` 与 `overrides` 均为 `null`，
  `vendor` 保持原分区大小 1704067072 字节。
- 报告表格使用精确字节数列；`meta/BUILD.md`、包 README 与 `meta/build.json` 均包含
  清理与缩容信息。
- 未做：实机刷入验证（按约定需另行征得用户同意）。

### 7.7 风险与限制

- `vendor` 等 EROFS 分区只要发生删除就会整树解包、PAX tar 与 `mkfs.erofs` 重打包；
  本样本使用 LZ4HC level=9 重建约需数分钟，并占用临时磁盘空间。
- R2/R3 依赖 `aapt2` / `apksigner`；工具缺失时对应检查跳过并告警，不删除无法判定的 APK。
- R4 静态依赖分析存在大量假阳性，只报告不删除。
- ext4 缩容依赖 `resize2fs`；缺失时保留原分区大小并记录日志。
- 仅验证本样本 OTA 与 crDroid GSI；其他机型、GSI 与长期运行稳定性未验证；清理规则
  可能随 GSI 实现差异出现漏报/保守保留。
- 实机启动、overlay 生效、ART 重新编译与 vendor HAL 行为仍需另行实机验证。

## 8. 原厂 overlay 与保守保留 APK 清理（2026-12-29）

日期：2026-12-29
状态：实现、单元测试与真实 OTA + GSI 构建验证完成；未做实机刷入验证。
说明：本节规则取代第 7 节中“按目标包/资源保留 overlay”和“lib/bin 扫描只报告”
的旧行为，其余清理与缩容机制沿用第 7 节。

### 8.1 实机只读审计

对已连接设备（Android 17 / SDK 37，刷入清理功能之前的旧构建）做只读排查，
未写入、未 remount、未删除、未重启。原厂 `vendor`、`odm`、`vendor_dlkm` 均为
EROFS 只读挂载；`/odm` 无 app/apk/bin，只有配置、权限 XML 与 SELinux 策略；
`/vendor_dlkm` 只有 `etc` 与 339 个内核模块。

设备仍包含旧规则会删除的 6 个 `app/*/oat` 目录和 7 个 `STATE_MISSING_TARGET`
overlay（BBKAccount、BBKCloud、VivoBrowser、VivoDaemonService、VivoOffice、
VivoShare、VivoResRRO，target `vivo`）。已注册 `/vendor` 包为 6 个 app + 11 个
overlay；`/vendor/overlay` 实际有 12 个 APK，其中 `WifiResTarget_cape.apk` 与
`WifiResTarget_spf.apk` 同包名但只注册了 `_spf`；`powermodule_java.apk` 未被
PackageManager 注册。

#### 已确认生效

- `CneApp.apk`（`com.qualcomm.qti.cne`）：共享 UID
  `com.qualcomm.qti.qtidataservices`，persistent 进程 `.qtidataservices` 正在运行；
  `ServiceRecord` 显示启动请求来自 `LOCKED_BOOT_COMPLETED`，负责 Qualcomm 网络
  连接引擎。
- `CACertService.apk`（`vendor.qti.hardware.cacert.server`）：同共享 UID/进程，
  `CACertService` 已启动（`startRequested=true`），提供 CA 证书服务。
- `FrameworksResTarget_Vendor.apk`（`android.overlay.target`）：`STATE_ENABLED`，
  13 条 idmap 映射到 `framework-res`（圆角、蓝牙电流、Doze、5G、导航栏等设备配置）。
- `VivoFrameworksResRRO.apk`（`android.overlay.vrro`）：`STATE_ENABLED`，27 条映射
  到 `framework-res`（cutout、状态栏高度、圆角、颜色等）；仅
  `config_secondaryHomeComponent` 一条找不到。
- `WifiResTarget.apk`（`com.android.wifi.resources.overlay.target`）：
  `STATE_ENABLED`，4 条映射到 APEX 内 `ServiceWifiResources`（SoftAP 桥接、
  MultiSta 并发等）。
- `WifiResTarget_spf.apk`（`com.android.wifi.resources.overlay.taro`）：
  `STATE_ENABLED`，11 条映射到 `ServiceWifiResources`（5/6GHz、SAE H2E、SoftAP
  6GHz/11ax 等）；5 条旧资源在 Android 17 缺失但仍启用。

#### 四个保留 overlay 的具体覆盖

- `FrameworksResTarget_Vendor.apk`：`config_defaultPinnerServiceFiles`（把 vendor
  QGL/GLNext 库和性能 oat 加入 pinner）、`config_dozeAlwaysOnDisplayAvailable=true`、
  `config_dozeAlwaysOnEnabled=false`、`config_showNavigationBar=true`、
  `config_telephony5gNonStandalone=true`、`config_telephony5gStandalone=true`、
  `config_useDevInputEventForAudioJack=true`、圆角 `20dp`、蓝牙电流/电压参数。
- `VivoFrameworksResRRO.apk`：`config_biometric_sensors=["0:2:15"]`、
  `config_fillMainBuiltInDisplayCutout=false`、`config_supportsCamToggle=false`、
  `config_supportsMicToggle=false`、`config_useRoundIcon=true`、6 个颜色
  （accent/background/primary 等）、`rounded_corner_radius=81px`、状态栏高度
  32dp、`config_icon_mask`、`config_mainBuiltInDisplayCutout`、
  `config_secondaryHomePackage/Component`、`xml/power_profile`。
- `WifiResTarget.apk`：4 个 Wi-Fi 开关全部设为 `false`
  （`config_wifiBridgedSoftApSupported`、
  `config_wifiMultiStaLocalOnlyConcurrencyEnabled`、
  `config_wifiMultiStaNetworkSwitchingMakeBeforeBreakEnabled`、
  `config_wifiMultiStaRestrictedConcurrencyEnabled`）。
- `WifiResTarget_spf.apk`：14 个 Wi-Fi bool 设为 `true`（5/6GHz、SAE H2E、SoftAP
  6GHz/11ax/beamformer、后台扫描等）、
  `config_wifi_partial_scan_results_fetching_period_ms=1000`、
  `config_wifi_tcp_buffers="524288,1048576,2097152,524288,1048576,4194304"`。

这些 overlay 虽在实机生效，但会覆盖 GSI 自带的系统资源与主题，因此改为全部删除。

#### 已注册但当前未见实际调用

- `IWlanService.apk`（`vendor.qti.iwlan`）：已注册，声明 `IWlanDataService`/
  `IWlanNetworkService`/`QualifiedNetworksServiceImpl`，但没有 `ServiceRecord`、
  没有进程；当前 GSI 的 `com.google.android.iwlan` 正被 `com.android.phone` 绑定运行。
- `TrustZoneAccessService.apk`（`com.qualcomm.qti.qms.service.trustzoneaccess`）：
  已注册，导出 `TZAccessService`，当前无绑定、无进程；面向 QMS/原厂框架的客户端在
  GSI 中不存在。
- `TimeService.apk`（`com.qualcomm.timeservice`）：已注册，仅 `TIME_SET` 广播接收器，
  当前无进程；原生 `time_daemon` 在运行。
- `com.qualcomm.qti.gpudrivers.taro.api32.apk`：已注册，`ro.gfx.driver.1` 指向它，
  `dumpsys gpu` 识别为 `Pre-release Game Driver`；APK 仅 8.5KB，含空
  whitelist/manifest，实际 GL/Vulkan 驱动在 `/vendor/lib64`，`driverPackageName=system`。

#### 确认无效 / 冗余

- `powermodule_java.apk`（`com.qti.powermodule`）：`pm list packages -u`、
  `dumpsys package` 均无此包，无进程/服务；清单 `minSdkVersion=S(31)`、
  `targetSdkVersion=30`。具体被 PackageManager 跳过的原因未从当前 logcat 确认。
- `WifiResTarget_cape.apk`：与 `WifiResTarget_spf.apk` 同包名
  `com.android.wifi.resources.overlay.taro`，但内容不同；PackageManager 只注册了
  `_spf`，`_cape` 未注册且无进程。

#### 待删 app manifest 特征

- `IWlanService.apk`：`minSdkVersion=32`、`targetSdkVersion=31`（min > target），
  非 persistent、无 Activity，仅有 3 个 telephony service。
- `powermodule_java.apk`：`minSdkVersion="S"`（31）、`targetSdkVersion=30`
  （min > target），persistent=true、无 Activity。
- `TrustZoneAccessService.apk`：min/target=31，非 persistent、无 Activity，仅 1 个
  导出 service。
- `TimeService.apk`：min=31、target=33，非 persistent、无 Activity，仅 1 个
  `TIME_SET` receiver。
- `com.qualcomm.qti.gpudrivers.taro.api32.apk`：min=32、target=34，非 persistent、
  无 Activity、无组件。
- 保留：`CneApp.apk`、`CACertService.apk` 均 persistent=true，是
  `.qtidataservices` 进程的实际启动者。

#### bin / lib

- `/vendor/bin` 407 个条目（含 181 个 toybox/toolbox 符号链接、脚本、测试/诊断
  工具），`/vendor/bin/hw` 83 个 HAL 二进制；`/vendor/lib` 1030 项、
  `/vendor/lib64` 1352 项、`/vendor/lib/modules` 339 项、`/vendor_dlkm/lib/modules`
  339 项。
- 实机约 120 个 vendor bin 进程在运行，`/vendor/bin/hw` 83 个中约 70 个在运行
  （含以进程名 `media.hwcodec` 运行的 `vendor.qti.media.c2@1.0-service`、
  `.qti.media.c2audio@1.0-service`）。运行中的 HAL/守护进程覆盖音频、蓝牙、相机、
  DRM/CAS、门禁、GNSS、健康、红外、Keymaster/Keymint、灯、NFC、电源、安全元件、
  传感器、热控、USB、WiFi、显示/媒体、vivo 专有 HAL 等，均为正常启动所需。
- `/vendor/bin/hw` 当前未运行的代表项：旧版 `android.hardware.keymaster@4.0-service-qti`
  （4.1 在跑）、`android.hardware.media.omx@1.0-service`（Codec2 在跑）、
  `android.hardware.secure_element@1.2-service`（`vendor.qti.secure_element@1.2-service`
  在跑）、`vendor.qti.hardware.alarm@1.0-service`、
  `vendor.qti.hardware.factory@1.0-service`、
  `vendor.qti.memory.pasrmanager@1.0-service`、`vendor.qti.psiclient@1.0-service`、
  `vendor.novatek.hardware.visdisplaysrv@1.0-service-dummy`、`hostapd`（热点时按需
  启动）、以及 `capabilityconfigstoretest`/`lcmctl_test`/`test_asan`。
- `/vendor/bin` 未直接出现在 init rc 的条目主要是 toybox 命令链接、测试/工厂/诊断
  工具（`diag_*`、`fm*`、`ftm*`、`qmi-framework-tests`、`qseecom_sample_client`、
  `teetest_client`、`qvrcameratest` 等）和按脚本/条件调用的辅助程序；正常运行时
  logcat 中 `CANNOT LINK EXECUTABLE`、`library not found`、`dlopen failed` 均为 0。
- 旧 R4 静态扫描报告 91 个候选（90 个 ELF 未解析 `DT_NEEDED` + 1 个悬空符号链接），
  实机运行正常说明静态依赖分析误报较多。按用户要求已完全移除 lib/bin 扫描、
  candidate 日志与 `stock_cleanup.candidates` 字段。

### 8.2 最终规则

- 删除仍挂载原厂分区中的全部 overlay APK（manifest 含 `<overlay>` 或位于
  `overlay/` 下），不再依赖 `aapt2` 做资源对比。
- 删除不可用或无效的原厂 app APK：`minSdkVersion` 高于 GSI SDK、
  `minSdkVersion` 高于 `targetSdkVersion`、平台共享 UID 签名冲突、缺失 required
  `<uses-library>`、与 GSI 同包名且签名不同且版本不高于 GSI 版本而被遮蔽；签名比较
  使用 `apksigner`，缺失时跳过并告警。
- 删除非 persistent 且不含 Activity 的原厂 app APK（仅 service、receiver 或无组件，
  例如辅助服务与驱动元数据包）；带 Activity 或声明 `android:persistent` 的应用保留。
- 保留原有 `oat` 清理、用户 `--overrides` 优先、`--keep-stock-files` 关闭、清理后
  重建并缩容等行为；lib/bin 不扫描、不删除。
- AXML 解析新增 `application.persistent`、`activity`/`activity-alias` 与
  `<overlay>` 标记，`minSdkVersion`/`targetSdkVersion` 支持 Android 代号
  （Q=29、R=30、S=31、T=33、U=34、V=35、B=36、C=37）。

### 8.3 实现

- `ota2fastboot/stock_cleanup.py`：移除 `aapt2` 资源对比与全部 lib/bin ELF/符号链接
  扫描代码；`_collect_overlays()` 直接删除全部 overlay；`_collect_unusable_apks()`
  新增 `minSdkVersion > targetSdkVersion` 与“非 persistent 且无 Activity”规则；
  删除 `candidates` 字段及 `to_dict()` 中的 `candidates` 输出。
- `ota2fastboot/builder.py`：不再打印 candidate 日志。
- `ota2fastboot/report.py`：移除 lib/bin 候选报告，清理文案改为“原厂文件”。
- `ota2fastboot/cli.py`、`ota2fastboot/__init__.py` 与 `README.md`、
  `README.en.md`、`docs/guide/{zh,en}/{features,scope,usage}.md` 同步新规则；
  `apksigner` 仍为可选依赖，`aapt2` 不再用于清理。

### 8.4 单元测试

`python3 -m compileall -q ota2fastboot tests` 通过；
`python3 -m unittest discover -s tests` 63 项全部通过。覆盖：

- AXML 解析 `overlay`、`persistent`、`activity`、SDK 代号；
- 全部 overlay（含 `overlay/` 与 `app/` 路径）删除；
- `minSdkVersion > targetSdkVersion` 与非 persistent 无 Activity 规则，persistent
  与带 Activity 应用保留；
- 原有不可用 APK 规则、lib/bin 忽略且无 `candidates` 输出；
- `merge_cleanup_plan()`、`--keep-stock-files`、ext4 缩容与报告。

### 8.5 真实构建验证

样本：`PD2172F_EX_A_15.3.19.0.W30.V000L1` +
`crDroid-13.1-GSI_treble_arm64-ab-VANILLA-20261202.img`。

- 默认清理构建退出码 0；共删除 23 项、2231378 字节：6 个 `oat`、5 个 app APK
  （`IWlanService`、`TimeService`、`TrustZoneAccessService`、`gpudrivers.taro.api32`、
  `powermodule_java`）和 12 个 overlay APK；保留 `CneApp.apk`、`CACertService.apk`。
- `vendor` EROFS 重建并缩容：1704067072 -> 1664794624 字节（文件系统
  1651609600 字节）；`meta/build.json` 无 `candidates` 字段，`scanned` 仅含
  `stock_apks: 19`、`gsi_apks: 843`；构建日志无 candidate/DT_NEEDED 输出。
- 包内 `verify.sh` 通过（53 个文件）；移除 lib/bin 扫描前后的两次构建删除项、
  字节数与 `vendor` 缩容结果完全一致。
- 未做：实机刷入清理后构建的验证（按约定需另行征得用户同意）。

### 8.6 风险与限制

- “非 persistent 且无 Activity”会删除其他机型上仅提供绑定服务或广播接收器的原厂
  helper APK；这是按当前需求采用的激进规则，需要时可用 `--keep-stock-files` 关闭。
- 全部 overlay 删除后，原厂针对显示、圆角、Wi-Fi 能力的设备配置不再生效，改由
  GSI 默认值与 `system` 内配置决定。
- `apksigner` 缺失时签名相关检查跳过并告警。
- 未验证清理后实机的显示、Wi-Fi、网络连接与长期稳定性。

## 9. GSI 构建删除未挂载的 OEM 分区并自动跳过修复（2026-12-29）

日期：2026-12-29
状态：实现、单元测试、脚本静态/函数检查与真实 OTA + GSI 构建验证完成；
实机刷入不在本次范围，未操作设备。
说明：本节修正第 2 节“始终保留 `oem`”的行为，其余清理与缩容机制沿用第 7、8 节。

### 9.1 目标与 TODO

- `--gsi` 构建按 `skip_mount.cfg` 删除未挂载的 `oem` 逻辑分区，不再为
  `repair_oem` 单独保留。
- 构建时在 `package.env` 记录 `OEM_IN_SUPER`，刷机脚本在 OEM 分区不存在时
  自动跳过 OEM 修复；同时在 fastbootd 中检查 `oem` 分区是否存在作为兜底。
- 兼容旧包（无 `OEM_IN_SUPER` 字段时按存在处理）与非 GSI /
  `--keep-skipped-partitions`。

TODO：

- [x] 修改 `_drop_skipped` 删除 oem 特例并更新单测
- [x] `package.env` 增加 `OEM_IN_SUPER` 并更新 `package.py` / `builder.py`
- [x] 更新 bash / PowerShell 刷机与 fix-oem 脚本自动跳过
- [x] 更新报告、包 README、用户文档
- [x] 单元测试、脚本语法检查、真实构建验证
- [x] 归档开发记录并本地提交

### 9.2 背景与问题

第 2 节曾因为 `repair_oem` 要执行 `fastboot flash oem` 而始终保留 `oem`。
实际上 OTA 的 `oem/dynamic_partitions_op_list_<variant>` 把 `oem` 作为
`super` 内的逻辑分区创建（本样本 `921600` 字节），`skip_mount.cfg` 又声明
运行时不挂载 `/oem`；保留它只是为了刷机脚本写入，白白占用 `super` 空间。

`vbmeta_oem` 是独立物理分区，不是 `super` 内的逻辑分区；构建不改写其内容，
顶层 `vbmeta` 的 chain 仍保留原厂公钥，因此跳过 `vbmeta_oem` 刷写不会破坏
AVB 链。

### 9.3 最终行为

- `--gsi` 构建按 `skip_mount.cfg` 删除 `oem`，与 `product`、`system_ext`
  一致；释放的空间留作 `super` 空闲。
- 非 GSI 构建、`--keep-skipped-partitions`、`--oem none` 行为保持：
  前两者保留 `oem`，后者本来就不创建 `oem`。
- `package.env` 新增 `OEM_IN_SUPER=0/1`，由构建时 `plan.sizes` 是否包含
  `oem` 决定。旧包没有该字段时脚本默认按 `1` 处理。
- bash `repair_oem` 与 PowerShell `Repair-Oem`：
  - `OEM_IN_SUPER != 1` 时在确认与刷写前直接提示并返回 0；
  - 旧包（默认 `1`）在刷完 `vbmeta_oem` 并 `reboot fastboot` 进入 fastbootd
    后，用 `fastboot getvar partition-size:oem` 检测逻辑分区；不存在则提示并
    跳过 `oem` 镜像刷写，避免 `fastboot flash oem` 失败停在 fastbootd。
- `fix-oem` 手动工具：包内 `super` 不含 `oem` 时入口直接提示并退出 0；
  旧包进入 fastbootd 后同样检测 `oem` 分区是否存在。
- `partition_exists` / `Test-PartitionExists` 只把非零的十六进制或十进制
  `partition-size:<name>:` 输出视为存在；`FAILED` 或 `0x0` 视为不存在。

### 9.4 实现

- `ota2fastboot/builder.py`：`_drop_skipped()` 移除 `oem` 特例；
  `install_scripts()` 传入 `oem_in_super = plan.oem_name != "none" and
  "oem" in plan.sizes`。
- `ota2fastboot/package.py`：`write_package_env()` 增加 `oem_in_super` 参数，
  写出 `OEM_IN_SUPER`。
- `ota2fastboot/report.py`：
  - 包 README 与 BUILD.md 在 `oem` 被删除时说明自动跳过 OEM 修复，
    不再展示 `fix-oem` 更换制式命令；
  - 顺带修正中文包 README 中“释放空间分配给 system”的旧文案为“留作 super
    空闲空间”，与 `_drop_skipped` 和 BUILD.md 一致。
- `scripts/bash/common.sh`：默认 `OEM_IN_SUPER=1`，新增 `partition_exists()`，
  `repair_oem()` 增加包元数据判断与运行时检测。
- `scripts/bash/fix-oem.sh`：入口按 `OEM_IN_SUPER` 跳过；刷写 `oem` 前检测
  分区存在性。
- `scripts/windows/common.ps1`、`scripts/windows/fix-oem.ps1`：对应的
  `$script:OemInSuper`、`Test-PartitionExists` 与跳过逻辑。
- `tests/test_super_skip.py`：`oem` 删除断言、`OEM_IN_SUPER` 写出测试、
  README 在 `oem` 保留/删除两种情况的文案测试。
- `docs/guide/{zh,en}/{features,scope,usage}.md`：更新 `oem` 删除与自动跳过
  说明；`--keep-skipped-partitions` 明确包含 `oem`。

### 9.5 验证

#### 9.5.1 单元测试与静态检查

- `python3 -m compileall -q ota2fastboot common tests` 通过。
- `python3 -m unittest discover -s tests`：66 项全部通过。
- `bash -n` 检查全部 bash 脚本通过；`shellcheck -x` 仅剩既有告警，新增代码
  无告警。
- 临时下载便携 PowerShell 7.7.1 到 `.agents/references/powershell/`，用
  `[System.Management.Automation.Language.Parser]::ParseFile` 解析全部 7 个
  `scripts/windows/*.ps1`，全部通过。
- 用 mock 的 `fb` / fake `fastboot` 测试 bash 与 PowerShell 的
  `partition_exists` / `Test-PartitionExists`：存在（十六进制/十进制）为真，
  `FAILED` 与 `0x0` 为假。
- mock `repair_oem` 验证：`OEM_IN_SUPER=0` 不刷写直接返回；旧包模式在
  `oem` 不存在时只刷 `vbmeta_oem`、重启 fastbootd 后跳过 `oem`；存在时刷写
  两个镜像。
- PowerShell `Read-PackageEnv` 读取 `OEM_IN_SUPER=0` 为假，`Repair-Oem`
  输出跳过提示且不调用 fastboot。
- `git diff --check` 通过。

#### 9.5.2 真实 OTA + GSI 构建

样本：`PD2172F_EX_A_15.3.19.0.W30.V000L1` +
`crDroid-13.1-GSI_treble_arm64-ab-VANILLA-20261202.img`，默认清理开启，
`--avb-key` 使用本机密钥。

- 构建退出码 0；日志记录 `skip_mount.cfg: /oem, /product, /system_ext` 与
  `dropping partitions ... /oem (900.0 KiB), /product (1.4 GiB), /system_ext
  (285.2 MiB)`，不再出现 `keeping /oem in super`。
- `meta/build.json`：`super_partitions` 为 `odm`、`system`、`vendor`、
  `vendor_dlkm`、`vgc`；`gsi_skipped_partitions` 包含 `oem: 921600`。
- 包内 `package.env`：`OEM_IN_SUPER=0`。
- `meta/BUILD.md` 写明 `in super: no` 与自动跳过；包内 `README.md` 写明
  `oem` 未写入 `super`、不提供 OEM 制式更换，不再展示 `fix-oem` 命令。
- 包内 `verify.sh` 通过（53 个文件）；包内全部 `.sh` 通过 `bash -n`。
- 包内 `./fix-oem.sh --list` 输出包不含 `oem`、OEM 修复不可用并退出 0，
  未访问设备。

### 9.6 风险与限制

- 实机刷入与首次开机未在本次执行；实机刷入前仍需按约定先征得用户同意。
- 旧包（无 `OEM_IN_SUPER`）在设备缺少 `oem` 时仍会先刷 `vbmeta_oem` 并重启
  fastbootd，再检测并跳过 `oem`；新包会提前跳过，不产生这次额外重启。
- `fix-oem` 在包不含 `oem` 时直接退出，包内仍保留构建时打包的 OEM 镜像文件。
- Windows 脚本通过 PowerShell 解析器与函数级 mock 验证，未在 Windows 主机上
  实机执行。

## 10. 原厂清理改为仅删除 ART 与 overlay（2026-12-31）

日期：2026-12-31
状态：已实现、离线验证并提交；工作区原有改动已恢复。
说明：本节规则取代第 8 节中“不可用或无效的原厂 app APK”与“非 persistent 且无
Activity 的原厂 app APK”的清理规则，其余清理与缩容机制沿用第 7、8 节。

### 目标与边界

- 将 `--gsi` 的仍挂载原厂分区清理改为只删除 6 个 `app/*/oat` 目录与全部 overlay APK。
- 保留原厂 app APK（含 Qualcomm 平台组件：`IWlanService`、`TrustZoneAccessService`、
  `TimeService`、`gpudrivers.taro.api32`、`powermodule_java` 等），不再按不可用
  APK / 非 persistent 无 Activity 规则删除。
- `FrameworksResTarget_Vendor.apk`、`WifiResTarget.apk`、`WifiResTarget_cape.apk`、
  `WifiResTarget_spf.apk` 仍作为 overlay APK 删除，其有益覆盖项由 `gsi-adapt`
  profile 的 `framework` / `wifi` overlay 提供。
- 先贮藏当前 AOD 与补充 overlay 的未提交改动；本任务测试通过后仅提交清理变更，
  再恢复贮藏。
- 不做设备侧持久化操作。

### 初始计划

1. 贮藏当前工作区已跟踪与未跟踪改动，确认工作区干净。
2. 检查 `ota2fastboot/stock_cleanup.py`、`tests/test_stock_cleanup.py`、相关文档。
3. 移除不可用 / 仅辅助服务 APK 清理逻辑与无用 GSI/APEX/签名扫描代码，只保留
   `oat` 与 overlay APK 检测；保留 manifest overlay 解析与用户 overrides 优先。
4. 更新单测、CLI 帮助、README 与指南文档。
5. 运行仓库测试与静态检查；通过后提交本次清理变更，再恢复贮藏。

### 进展

- 已贮藏现有工作区改动（含未跟踪文件）：
  `stash@{0}: wip: aod and stock overlay resources`，工作区已干净。
- 已确认当前规则在 `ota2fastboot/stock_cleanup.py`：`_collect_oat()` 删除
  `app` / `priv-app` 下 `oat` 目录；`_collect_overlays()` 删除全部 overlay APK；
  `_collect_unusable_apks()` 还会删除不可用 APK 与非 persistent 无 Activity APK。

### 实现与验证

- `ota2fastboot/stock_cleanup.py`：移除 `_collect_unusable_apks()`、GSI APK / APEX
  扫描、签名比较与 permissions library 扫描；仅保留 `_collect_oat()` 与
  `_collect_overlays()`。`detect_stock_cleanup()` 与 `_Detector` 不再依赖 GSI 镜像、
  GSI SDK 与临时工作目录；`builder.py` 同步调用参数。
- `tests/test_stock_cleanup.py`：删除不可用 APK / helper / 签名遮蔽测试，新增
  `test_stock_app_apks_are_kept` 覆盖 minSdk、min>target、共享 UID、缺库、非 persistent
  无 Activity、GSI 遮蔽包以及 Qualcomm 平台组件全部保留；oat 与 overlay 删除测试
  保持通过。
- 同步 `cli.py` 帮助、`README.md`、`README.en.md`、`docs/guide/{zh,en}/features.md`、
  `scope.md`、`usage.md`，移除 `apksigner` 清理依赖说明，注明原厂硬件/平台 overlay
  由 `tools/gsi-adapt` profile 组件替代。
- 验证：`python3 -m compileall -q ota2fastboot tests` 通过；
  `python3 -m unittest discover -s tests -v` 66 项全部通过；`git diff --check` 通过。
- 提交：`5f38187 fix(gsi): preserve stock app APKs during cleanup`。
- 已执行 `git stash pop` 恢复贮藏；原 AOD 与补充 overlay 的 8 个修改文件与 4 个
  未跟踪文件已回到工作区，无冲突；恢复后 `tools/gsi-adapt/tests` 110 项通过。
- 未做设备侧持久化操作；本次清理变更未做真实 OTA + GSI 重建验证。

### TODO

- [x] 贮藏现有 AOD 与补充 overlay 改动。
- [x] 修改 `stock_cleanup.py`，只保留 `oat` 与 overlay APK 清理。
- [x] 更新 `tests/test_stock_cleanup.py` 覆盖新规则。
- [x] 同步 CLI 帮助、README 与指南文档。
- [x] 运行测试与静态检查。
- [x] 提交本次清理变更。
- [x] 恢复贮藏并确认原有改动回到工作区。

归档说明：本记录与清理改动合并为同一提交 `fix(gsi): preserve stock app APKs during cleanup`；上文中的短哈希 `5f38187` 为合并前提交。
