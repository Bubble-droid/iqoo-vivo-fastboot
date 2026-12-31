# 修复 GSI 系统 NFC 功能

日期：2026-12-31 ~ 2027-01-01
状态：已完成；NFC feature 权限、vendor Mifare reader 配置与开机自动解冻均已构建、刷入并实机验证。

## 结论

PD2172F + crDroid 13.1 / Android 17 GSI 的 NFC 已通过 `tools/gsi-adapt` 修复：`files.nfc` 补齐原厂 NFC feature 权限 XML 并覆盖 `vendor/etc/libnfc-nxp.conf` 关闭 Mifare reader，规避 GSI `libnfc-nci` 在 Mifare Classic target 上 NDEF 检测丢失回调的问题；`props.nfc` 在开机完成后自动解冻 `com.android.nfc`、清理旧包解析缓存并启动进程。实机确认 7 个 NFC feature 出现、`com.android.nfc` 持久运行、NFC Tools 读取银行卡成功且不再出现 `MifareClassic` 与 `rw_mfc_conn_cback`。代价是系统不再暴露 `MifareClassic` 技术，依赖它的卡片/应用可能不可用。

## 目标与边界

- 修复 PD2172F + crDroid 13.1 / Android 17 GSI 上系统 NFC 不可用的问题。
- 优先用 `tools/gsi-adapt` 的 overlay / 静态属性；不可行再考虑 Xposed / KernelSU。
- 修改设备持久化状态前须征得用户明确同意；只读探测无需询问。

## 初始计划

1. 检查仓库现有 NFC 适配、任务记录与 profile 配置。
2. 只读探测设备 NFC 硬件、驱动节点、HAL 服务、NFC 开关与日志，确认故障表现与根因。
3. 选择最小可行修复方案并记录取舍。
4. 实现、构建并按同意后实机验证。
5. 更新文档、归档并提交。

## 进展

- 待排查。

### 2026-12-31 只读探测与根因确认

- 设备环境：PD2172F / I2022，crDroid 13.1 / Android 17 / SDK 37，已 root，adb 可用。
- `pm list features | grep -i nfc` 为空；`/system/etc/permissions`、`/vendor/etc/permissions` 均无 `android.hardware.nfc*.xml`。
- `cmd service check nfc` 失败；`dumpsys -l | grep -i nfc` 无结果；无 `com.android.nfc` 进程。
- `com.android.nfc` 来自 `/apex/com.android.nfcservices/priv-app/NfcNciApex@CP2A.260605.016/NfcNciApex.apk`，已安装；User 0 `enabled=3`（`COMPONENT_ENABLED_STATE_DISABLED_USER`），`pm list packages -d` 包含该包。
- APK manifest 声明 `android:persistentWhenFeatureAvailable="android.hardware.nfc.any"`；`NfcApplication.onCreate()` 与 `NfcBootCompletedReceiver.onReceive()` 均检查 `hasSystemFeature("android.hardware.nfc.any")`，feature 缺失时应用不创建 `NfcService`，boot receiver 还会调用 `setApplicationEnabledSetting(..., DISABLED)`。
- NFC HAL `android.hardware.nfc@1.2-service` 正在运行；`/sys/nfc/nfc_enable=1`、`vendor.vivo.nfc.boot=1`、`persist.vendor.vivo.nfc.chip.type=SN110`、`ro.hardware.nfc_nci=SN100x`；`vivo-nfc-sh` 为 `stopped`。
- 设备已有 `/system/etc/libnfc-nci.conf`、`/system/etc/permissions/com.android.nfc_extras.xml`、`/system/framework/com.android.nfc_extras.jar` 与 APEX 权限 XML；`pm list features` 已声明 `android.hardware.se.omapi.ese` 与 `android.hardware.se.omapi.uicc`。
- `/vendor/etc/libnfc-nxp.conf` 配置 `NXP_NFC_DEV_NODE="/dev/nq-nci"`、`MIFARE_READER_ENABLE=0x01`，芯片固件 `libsn100u_fw.so`。
- 原厂固件 `PD2172F_EX_A_15.3.19.0.W30.V000L1-update-full` 的 `system` 镜像 `/system/etc/permissions` 含以下 NFC 相关 XML：
  - `android.hardware.nfc.xml`：`android.hardware.nfc`、`android.hardware.nfc.any`
  - `android.hardware.nfc.hce.xml`：`android.hardware.nfc.hce`、`android.hardware.nfc.any`
  - `android.hardware.nfc.hcef.xml`：`android.hardware.nfc.hcef`、`android.hardware.nfc.any`
  - `android.hardware.nfc.ese.xml`：`android.hardware.nfc.ese`
  - `android.hardware.nfc.uicc.xml`：`android.hardware.nfc.uicc`
  - `android.software.nfc.beam.xml`：`android.sofware.nfc.beam`（AOSP 历史拼写）
  - `com.nxp.mifare.xml`：`com.nxp.mifare`
  - `com.nxp.nfc.xml`：声明库 `com.nxp.nfc` 指向 `/system/framework/com.nxp.nfc.jar`；GSI 无该 jar，暂不移植。
- 当前 `settings get secure nfc_on` 为 `null`。

### 方案决定

- 根因是 GSI 缺少 NFC feature 权限 XML，导致 `android.hardware.nfc.any` 不存在，NFC 应用不启动且 boot receiver 禁用自身；不是缺少 NFC 框架服务（APEX 已存在）。
- 采用 `tools/gsi-adapt` 新增静态 `files` 组件，把原厂 NFC 权限 XML 输出到 overrides 的 `system/etc/permissions/`；不改 GSI 镜像与 vendor，也不引入 Xposed / KernelSU。
- 首版移植 7 个纯 feature/权限文件：`android.hardware.nfc.xml`、`android.hardware.nfc.hce.xml`、`android.hardware.nfc.hcef.xml`、`android.hardware.nfc.ese.xml`、`android.hardware.nfc.uicc.xml`、`android.software.nfc.beam.xml`、`com.nxp.mifare.xml`。
- 不移植 `com.nxp.nfc.xml`：其引用的 `/system/framework/com.nxp.nfc.jar` 在 GSI 与设备均缺失；后续如确认需要 NXP 扩展再单独处理。
- 需在实机验证时确认 `com.android.nfc` 的 `enabled=3` 是否会被系统自动恢复；若仍为禁用，需在获得明确授权后用 `pm enable com.android.nfc` 等持久化操作恢复（不预先修改设备状态）。

### 2026-12-31 离线实现与构建

- `tools/gsi-adapt` 新增 `files` 组件类型：
  - `profile.py`：`COMPONENT_TYPES` 加入 `files`；抽取 `_read_file_map` 统一校验 `scripts` 与 `files` 的目标/源路径，`files` 输出权限固定 0644；跨组件输出路径冲突检测扩展到 `files`。
  - 新增 `gsi_adapt/files.py`：为 `files` 组件生成输出列表与变更记录。
  - `cli.py`：`--domain` 支持 `files` 与组件名 `nfc`；无 overlay 时不再要求 `--framework-res`；帮助文本同步。
- profile `pd2172f-a16-crdroid` 加入 `files.nfc`，7 个权限 XML 原样放在 `profiles/pd2172f-a16-crdroid/permissions/`，目标为 `system/etc/permissions/<file>`。
- 单测新增 `FilesTest`、`files` profile 解析/非法输入/输出冲突测试、`test_files_domain_builds_without_framework`；115 个单测全部通过。
- `tools/gsi-adapt/README.md` 同步组件类别、输出布局、profile 示例、校验规则与 NFC 取值依据。
- 离线 `--domain files` 构建产出 7 个权限文件，权限 0644，SHA256 与原厂一致。
- 完整 `./dev/build-device.sh` 构建成功：overrides 已注入 system（system-as-root，映射到 `/system/etc/permissions`），包内 `verify.sh` 通过（53 files OK）。产物位于 `build/out/fastboot/PD2172F_EX_A_15.3.19.0.W30.V000L1-crdroid-13.1-gsi-gapps-fastboot`。
- 尚未对设备做任何持久化修改。
- 已询问实机刷入授权，用户表示“我自己刷”；不执行刷机或设备修改，等待用户刷入后反馈结果再继续只读验证。

### 2026-12-31 实机验证

- 用户自行刷入完整包并开机：7 个 NFC 权限 XML 落到 `/system/etc/permissions`，`pm list features` 出现 `android.hardware.nfc`、`android.hardware.nfc.any`、`android.hardware.nfc.hce`、`android.hardware.nfc.hcef`、`android.hardware.nfc.ese`、`android.hardware.nfc.uicc`、`android.sofware.nfc.beam`、`com.nxp.mifare`。
- 首次开机后 `com.android.nfc` 仍为 `enabled=3`（`DISABLED_USER`），无 `nfc` 服务；经用户授权执行 `pm enable com.android.nfc` 并重启，变为 `enabled=1`，但进程仍未启动。
- 进一步检查发现 `com.android.nfc` 的 `ApplicationInfo.flags` 缺少 `PERSISTENT`（`com.android.phone`、`com.android.se` 均有）；`/data/system/package_cache` 中的旧解析缓存生成于 2026-12-21（当时无 NFC feature），使 `persistentWhenFeatureAvailable` 判定为 false 被缓存。经用户授权删除 `/data/system/package_cache/*` 并重启后，`flags` 含 `PERSISTENT`，`com.android.nfc` 进程启动。
- 最终只读验证：
  - `service check nfc` → `Service nfc: found`
  - `ps -A`：`com.android.nfc` 与 `android.hardware.nfc@1.2-service` 均在运行
  - `dumpsys nfc`：`mState=on`、`mScreenState=ON_UNLOCKED`、`listenTech=0xf`、`pollTech=0x2f`
  - 日志显示 `libnfc_nci` 完成 enable（`enable_cplt_flags=0x7c, enable_cplt_mask=0x7c`），`/dev/nq-nci` 存在
- 已知非阻塞日志：`NfcEventLog` 报 `Failed to create directory for /data/nfc/event_log.binpb.new`，`/data/nfc` SELinux 标签为 `system_data_file`；NFC 服务本身正常，未改动该目录。
- 已更新 `tools/gsi-adapt/README.md` 的 NFC 刷入后检查步骤（修正 `service check nfc`，补充旧数据设备需 `pm enable` 与清理 package_cache）。

### 2026-12-31 刷卡数据未送达应用

- 用户反馈：贴卡时状态栏有扫描显示、设备震动，但应用无法接收扫描数据。
- 需排查：NFC 标签发现后 dispatch 链路、NDEF 解析、默认处理应用、Intent 分发与权限，以及日志中 Tag/NDEF 相关错误。
- 下一步：只读抓取刷卡时 logcat 与 `dumpsys nfc`，确认卡类型、Tag 对象创建、NDEF 读取与派发结果。

### 2027-01-01 银行卡贴卡未派发根因

- 用户用银行卡测试 NFSee（`im.nfc.nfsee/.MainActivity`，manifest 注册 `TECH_DISCOVERED`，tech-list 含 IsoDep/NfcA/NfcB/NfcF/NfcV/Ndef/NdefFormatable/MifareClassic/MifareUltralight）。
- 清空日志后重新贴卡（`tmp/scan3.log`，贴住约 3 秒）：
  - `NfcService: Tag detected, notifying applications`，`NativeNfcTag.findAndReadNdef` 依次对 idx 0（T4T/ISO-DEP，status 0xE8）、idx 1（NfcA，status 0x3）检查 NDEF 失败，随后 idx 2（Mifare Classic）在 `nativeNfcTag_doCheckNdef` 中等待完成信号量。
  - `libnfc_nci` 在 Mifare Classic 读块时收到错误状态，命中 AOSP `rw_mfc.cc` 的 `rw_mfc_conn_cback: NULL pointer` 错误分支：该分支直接 `return`，没有回调 `RW_MFC_NDEF_DETECT_EVT`，导致 NDEF 检查不结束；直到卡片移开触发 `nativeNfcTag_abortWaits` 才解除等待，但此时标签已丢失，`NfcDispatcher` 从未执行，应用收不到 `TECH_DISCOVERED`。
  - 该银行卡同时暴露 ISO-DEP/T4T 与 Mifare Classic 两个 target；问题不是 GSI NFC feature 缺失，而是 GSI 的 libnfc-nci 对带 Mifare Classic target 的卡在 NDEF 检测错误分支的缺陷。
- 临时非持久化验证（仅内存 bind mount `/vendor/etc/libnfc-nxp.conf`，将 `MIFARE_READER_ENABLE` 从 `0x01` 改为 `0x00`，重启 `vendor.nfc_hal_service` 与 NFC 开关，未刷机/未写入持久分区）：
  - `tmp/scan4-nomifare.log`：贴同一张银行卡后，`NfcTag` 只发现 ISO-DEP/T4T 与 NFC-A(T2T) target，不再出现 Mifare Classic；NDEF 检查在两路都正常返回失败后，`NfcDispatcher: dispatchTag` 成功匹配 `im.nfc.nfsee` 并启动 `TECH_DISCOVERED` Intent（extras 含 `android.nfc.extra.TAG`，Tech `[IsoDep, NfcA, NfcA]`，message null）。
  - 结论：禁用 NXP HAL 的 Mifare reader 可绕过该 libnfc-nci 缺陷，让银行卡以 ISO-DEP/NfcA 形式正常派发到应用；代价是 Mifare Classic target 不再暴露给系统/应用。
- 待用户确认 NFSee 是否实际显示银行卡数据，并确认是否接受以 `gsi-adapt files` 覆盖 `vendor/etc/libnfc-nxp.conf`（`MIFARE_READER_ENABLE=0x00`）的方式持久化；若接受，再补 profile/文档/单测并构建刷入验证。

### 2027-01-01 NFSee 停在待扫描界面原因与 NFC Tools 验证

- 复查 `tmp/scan4-nomifare.log` 时间线：
  - 00:05:21.268 `NfcService: disable`（`com.android.systemui`），NFC 被关闭。
  - 00:05:22.446 用户启动 NFSee，此时 NFC 仍为关闭状态。
  - 00:05:24.932 NFC 被重新打开；00:05:28.757 贴卡，系统按 `TECH_DISCOVERED` 正常派发到 `im.nfc.nfsee/.MainActivity`（`START u0`，extras 含 `android.nfc.extra.TAG`）。
  - 日志中 NFSee 从未调用 `NfcService.setReaderMode`；其 Flutter 插件 `flutter_nfc_kit` 依赖 reader mode，且 `MainActivity` 只是 `FlutterActivity`，未处理 `TECH_DISCOVERED` Intent 里的 Tag extras。NFSee 在 NFC 关闭时启动后一直停留在“待扫描”界面，并非系统未派发。
- 用户改用 NFC Tools（`com.wakdev.wdnfc`）验证：
  - `dumpsys nfc`：`mState=on`、`mEnableReader=true`、`mTechMask=47`；日志显示 `setReaderMode: uid=10231, packageName: com.wakdev.wdnfc, flags: 31`。
  - 00:10:41 贴卡：`NfcTag` 只发现 T4T/ISO-DEP 与 T2T/NfcA 两个 target（`[IsoDep, NfcA, NfcA]`），NDEF 检查均正常返回失败，未出现 Mifare Classic 与 `rw_mfc_conn_cback`；`NfcService: onRemoteEndpointDiscovered` 后将 Tag 交给 reader mode。
  - 用户确认 NFC Tools 成功读到卡片信息，端到端链路验证通过（日志见 `tmp/nfctools-success.log`）。
- 通过只读挂载 `/dev/block/dm-6` 到临时目录核对原厂 `/vendor/etc/libnfc-nxp.conf`：`tmp/libnfc-nxp.conf` 与原文件仅差第 25 行 `MIFARE_READER_ENABLE=0x01` → `0x00`。
- 当前设备改动仍仅为内存 bind mount，重启即恢复；等待用户确认是否接受以 `gsi-adapt files` 覆盖 `vendor/etc/libnfc-nxp.conf` 持久化（代价：不再暴露 `MifareClassic` 技术，Mifare Classic 卡/应用可能不可用），或改用 Xposed 等保留 Mifare Classic 的方案。

### 2027-01-01 持久化 NFC 配置与自动解冻方案

- 用户确认采用持久化方案，并要求同时自动解冻 NFC 服务。
- 计划：
  - `files.nfc` 增加 `vendor/etc/libnfc-nxp.conf`（profile 源 `configs/libnfc-nxp.conf`），仅将 `MIFARE_READER_ENABLE` 从 `0x01` 改为 `0x00`。
  - 新增 `props.nfc`：承接原 `props.stock` 中 NFC 相关属性，配置 `boot_completed` 与 `scripts`，发布 `/product/bin/gsi-adapt-nfc-unfreeze.sh`。
  - 解冻脚本在 `sys.boot_completed=1` 后以 `u:r:phhsu_daemon:s0 root` 运行：若 `com.android.nfc` 处于禁用列表则 `pm enable --user 0`；若 `dumpsys package` 中 `flags` 缺 `PERSISTENT`（旧解析缓存），清理 `/data/system/package_cache/*`；随后向 `NfcBootCompletedReceiver` 发显式广播以启动进程/NfcService（下一次开机缓存重建后自动持久运行）。
  - 同步单测、`tools/gsi-adapt/README.md` 与工作记录；运行单测、`--domain nfc` 构建、完整 `./dev/build-device.sh` 与包内 `verify.sh`。
  - 刷机由用户执行，之后只读验证 `/vendor/etc/libnfc-nxp.conf`、NFC 服务状态与读卡。

### 2027-01-01 实现与离线验证

- 已实现：
  - `files.nfc` 增加 `vendor/etc/libnfc-nxp.conf`（源 `configs/libnfc-nxp.conf`），与原厂文件仅差第 25 行 `MIFARE_READER_ENABLE=0x01` → `0x00`。
  - 新增 `props.nfc`（`props/nfc.json`）：从 `props.stock` 拆出 12 个 NFC 相关属性，配置 `boot_completed` 与 `scripts`，发布 `product/bin/gsi-adapt-nfc-unfreeze.sh`（源 `scripts/nfc-unfreeze.sh`）。
  - 解冻脚本逻辑：若 `pm list packages -d` 含 `package:com.android.nfc` 则 `pm enable --user 0`；若 `dumpsys package com.android.nfc` 的 `flags` 行缺 `PERSISTENT` 则清理 `/data/system/package_cache/*`；最后向 `com.android.nfc/.NfcBootCompletedReceiver` 发显式自定义 action 广播启动进程/NfcService。
  - 同步更新 `tools/gsi-adapt/README.md` 与 `tools/gsi-adapt/tests/test_gsi_adapt.py`。
- 离线验证：
  - 单测 115 项全部通过（`python3 -m unittest discover -s tools/gsi-adapt/tests`）。
  - `--domain nfc` 构建产出 8 个静态文件（含 `vendor/etc/libnfc-nxp.conf`，0644）、`product/etc/init/gsi-adapt-nfc.rc`、`product/bin/gsi-adapt-nfc-unfreeze.sh`（0755）。
  - 在设备上以 `runcon u:r:phhsu_daemon:s0` 临时执行构建产物脚本：`PERSISTENT` 已存在，未清理 `package_cache`，显式广播返回 `result=0`；临时文件已删除。
  - 完整 `./dev/build-device.sh` 构建成功（system/vendor overrides 应用，vendor EROFS 重建并重签），包内 `verify.sh` 通过（53 files OK）。
- 待用户自行刷入新包后只读验证：vendor 配置生效、NFC 服务自动可用、NFC Tools 读卡正常。
- 设备当前 `/vendor/etc/libnfc-nxp.conf` 仍是旧的内存 bind mount；刷机/重启会恢复为原厂，之后由新包覆盖。

### 2027-01-01 刷入新包后只读验证

- 用户自行刷入新包并重启，`sys.boot_completed=1`。
- `/vendor` 为 erofs 只读挂载（非 bind mount），`/vendor/etc/libnfc-nxp.conf` 第 25 行为 `MIFARE_READER_ENABLE=0x00`。
- 7 个 NFC feature 均在；`com.android.nfc` 为 `enabled=1`、`flags` 含 `PERSISTENT`，禁用列表无 NFC。
- `service check nfc` 返回 found；`com.android.nfc` 与 `android.hardware.nfc@1.2-service` 均运行。
- 开机日志确认 `gsi-adapt-nfc.rc` 在 `sys.boot_completed=1` 执行 `/product/bin/gsi-adapt-nfc-unfreeze.sh`（`u:r:phhsu_daemon:s0`，exit 0），并成功发出 `com.android.nfc.GSI_ADAPT_UNFREEZE` 广播。
- 已清理旧的设备临时文件 `/data/local/tmp/libnfc-nxp.conf`。
- 当前 `dumpsys nfc` 为 `mState=off`，NFC 设置未开启；等待用户手动开启 NFC 并用 NFC Tools 贴卡验证读卡与无 Mifare Classic target。

### 2027-01-01 实机读卡验证

- 用户手动开启 NFC 并用 NFC Tools 贴卡扫描（`tmp/scan5-postflash.log`）：
  - `dumpsys nfc`：`mState=on`、`mScreenState=ON_UNLOCKED`、`mTechMask=47`、`mEnableReader=true`；`setReaderMode` 日志确认 `com.wakdev.wdnfc` 已注册 reader mode。
  - 00:37:17 贴卡：`NfcTag` 发现 `T4T/ISO_DEP` 与 `T2T/NfcA` 两个 target，无 `MifareClassic`；两路 `nativeNfcTag_doCheckNdef` 正常返回失败（status `0x3`），未出现 `rw_mfc_conn_cback`。
  - 随后 `NfcService: onRemoteEndpointDiscovered`、`Tag detected, notifying applications` 正常触发，Tag 送达应用。
- 用户确认已扫描成功；持久化 vendor 配置、自动解冻脚本与端到端读卡链路均在实机生效。

## TODO 清单

- [x] 检查仓库现有 NFC 配置与记录。
- [x] 只读探测设备 NFC 状态与日志，定位根因。
- [x] 确定并实现最小修复方案（新增 `files` 组件与 NFC profile）。
- [x] 离线构建验证。
- [x] 征得同意后实机验证。
- [x] 排查刷卡数据未送达应用。
- [x] 持久化 vendor NFC 配置并实现 NFC 服务自动解冻。
- [x] 更新文档并完成离线构建验证。
- [x] 用户刷入新包后实机只读验证（NFC 配置、自动解冻、NFC Tools 读卡）。
- [x] 用户确认完工后归档并提交。
