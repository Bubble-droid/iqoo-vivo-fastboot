# 最终构建产物与实机环境的异常进程 / 上报组件排查报告

> 本文为本地开发记录，设备序列号与本机绝对路径已脱敏；文中构建产物路径可能已清理。

日期：2026-12-30 22:40 ~ 23:43（UTC+8）
范围：当前 adb 连接的 Android 设备，以及最终刷入构建
`build/out/fastboot/PD2172F_EX_A_15.3.19.0.W30.V000L1-crdroid-13.1-gsi-gapps-fastboot`。
原始 OTA 固件不在排查范围。

## 1. 目标与边界

排查目标：确认刷入设备的最终构建产物中，是否存在原厂固件分区带来的监测、审查、上报类进程、
Linux 二进制、APK 或框架组件，并与设备真实运行环境交叉核对。

边界与原则：

- 全程只读查询；未执行任何写入、冻结、刷写、属性设置或启停服务的操作。
- 早期曾概览设备整体状态，用户随后明确要求“着重检查最终构建产物，只要刷入设备的最终构建
  产物没有，原始 OTA 固件存在也可忽略”“与设备上的真实系统环境交叉排查”，因此全面落实为
  **最终产物解包 + 设备运行态交叉比对**。
- 这里的“异常”指 vivo/iQOO 原厂在 GSI 下仍驻留或可被触发的用户行为采集、内容审查、数据
  回传组件；高通诊断、定位、DRM 与 GSI/GAPPS 自带服务单独归类说明。

## 2. 设备基线与只读采集

设备基线（`adb shell getprop` / `mount`）：

- `ro.build.version.release=17`，`ro.build.version.sdk=37`；fingerprint 为
  `google/generic_system/generic:17/CP2A.260605.016/eng.androi:user/release-keys`（crDroid GSI）。
- `ro.system.build.fingerprint`、`ro.vendor.build.fingerprint` 仍为
  `iQOO/2022i/2022:12/SP2A.220305.013/compiler250809163527:user/release-keys`。
- 挂载：`/` 为 ext4（`/dev/block/dm-5`），`/vendor` 为 erofs（`/dev/block/dm-6`），
  `/vendor/vgc`、`/vendor_dlkm`、`/odm` 均为 erofs。`/system`、`/product`、`/system_ext`
  无独立挂载，来自 GSI 内嵌目录（与 `skip_mount.cfg` 行为一致）。
- root 查询通过 `su -c` 只读执行，用于读取普通 shell 无权限访问的 `/vendor/bin`、`/vendor/lib64`
  与 `strings`。未修改任何文件或属性。

采集的原始清单（保存在任务临时目录 `tmp/raw/`）：

| 文件 | 内容 | 规模 |
| --- | --- | --- |
| `getprop.txt` | 全量属性 | 1250 项 |
| `mount.txt` | 挂载表 | 174 行 |
| `ps.txt` | `ps -A -o USER,PID,PPID,NAME,ARGS` | 826 行，其中非内核线程 278 项 |
| `rc-files.txt` / `rc-contents.txt` | `/vendor/etc/init`、`/vendor/etc/init/hw`、`/vendor/vgc` 下 157 个 `.rc` 及内容 | 11155 行 |
| `vendor-bin-list.txt` | `/vendor/bin`、`/vendor/xbin`、`/odm/bin` 文件列表 | 495 项（含 toybox 链接） |
| `apks.txt` | `/system /vendor /odm /product /system_ext /apex` 下 APK/JAR | 917 项 |
| `packages.txt` | `pm list packages -f --show-versioncode` | 478 项 |
| `system-framework.txt` | `/system/framework` 与 priv-app APK/JAR | 136 项 |
| `exe-map.txt` | 所有 `/proc/<pid>/exe` 符号链接 | 122 个 `/vendor/` 可执行文件在运行 |
| `vivo-props.txt` | vivo/bbk/defend/ntnlog/imi 相关属性 | 227 项 |
| `binary-strings.txt`、`bsc-strings.txt`、`vendor-hal-strings.txt`、`misc-strings.txt`、`vivo-hal-strings.txt` | 可疑二进制与 HAL 的 `strings` 提取 | — |

## 3. 最终构建产物解包与交叉比对

产物目录 `manifest.json` / `meta/build.json` 要点：

- `super_partitions`：`system` 3818741760、`vendor` 1664794624、`odm` 839680、
  `vendor_dlkm` 34009088、`vgc` 348160。
- `gsi_skipped_partitions`：`oem` 921600、`product` 1552547840、`system_ext` 299003904。
- `stock_cleanup`：从 `vendor` 删除 23 项、共 2231378 字节，分类为 `art` 6、`apk` 5、
  `overlay` 12。被删 APK 包括 `IWlanService`、`TimeService`、`TrustZoneAccessService`、
  `com.qualcomm.qti.gpudrivers.taro.api32`、`powermodule_java`；overlay 包括
  `BBKAccountOverlay`、`BBKCloudOverlay`、`VivoBrowserOverlay`、`VivoDaemonServiceOverlay`、
  `VivoOfficeOverlay`、`VivoResRRO`、`VivoShareOverlay`、`FrameworksResTarget_Vendor` 等。
- `overrides`：向 `system` 写入 24 个文件（字体与配置），未向 `vendor` 写入文件。
- `scripts`：`common.sh`、`fix-oem.sh`、`flash-*.sh`、`resign.sh`、`verify.sh`；
  关键字检索确认无 `curl`/`wget`/外链上报/回传逻辑。

解包与交叉验证步骤：

1. `simg2img` 将 `firmware-update/super.img` 转为 raw（14 GiB），`lpunpack -p` 提取
   `system`、`vendor`、`vendor_dlkm`、`odm`、`vgc`。
2. `fsck.erofs --extract` 解出 vendor/odm/vgc；`debugfs -R 'rdump / ...'` 解出 system ext4。
3. 设备运行态 `/proc/<pid>/exe` 中 `/vendor/` 可执行文件集合（122 项）与最终产物
   `vendor` 文件集合做 `comm` 比对：**运行态可执行文件全部存在于最终产物，无产物外新增**。
4. 最终产物 `/vendor/etc/init` 下 154 个 `.rc` 与设备 `/vendor/etc/init` 列表 `diff`：**完全一致**。
5. 关键文件 SHA256 逐项比对（设备 / 最终产物完全一致）：

| 文件 | SHA256 |
| --- | --- |
| `/vendor/bin/bsc` | `43de9314f1b5d0f42ad1ac596c1650772065b7ab1ce84c5956eee1c24756d019` |
| `/vendor/bin/qguard` | `545bdd1a4d2d1ce79b2ebc4a5b840259bfb0f2bff892f75b198fb6d7a19edc08` |
| `/vendor/bin/vota_client` | `9f39de05d9b1ae1622a823ef05af6a21012767410ad5ee85f178871de8b721e9` |
| `/vendor/bin/vivo_ntnlog` | `11b04eb98d96f8a1b5dd29c609cbfb79cf7bf0219f6c1a84bbf210b77cf38ee3` |
| `/vendor/bin/init.vivo.crashdata.sh` | `ab81fd95ce1196eb2eb71d6d4dbbe1a84fa59b24fc14a10b15f57399eea7b727` |
| `/vendor/lib64/libvdtf.so` | `72f54d5f375cabbf81a3db43228677811daf244b04ce4ad817c92432e78ecda8` |
| `vendor.vivo.hardware.bspservice@1.0-service` | `001547a90c25ffef4b58f27a4cafde6302e70a52afed90df6803b3eb8043224a` |
| `vendor.aftersale.hardware.vivoasem@1.0-service` | `66d1ed41d5c209add9ccd25ac7aca22184081eb203b1db6c7ae8ec2a2e826097` |
| `vendor.factory.hardware.vivoem@1.0-service` | `f9573c2ddf3f4628bdcba45c48bfde2f94a175bd9d85eca448356fe10cd5b4a7` |
| `vendor.vivo.hardware.omnipotentservice@1.0-service` | `7d2b28fdcc0c6eb1164e6ebd65c35e44ff7af4200cc6c87219903975bd94f016` |
| `/vendor/etc/qguard.json` | `f12a172288a093ebfc73078a4f8bcbdcd5a425f2eec04f639af20bb561f257bf` |

结论：设备 `/vendor` 与最终构建产物同源，无刷入后额外植入的 native 二进制或 init 服务。

## 4. 进程清单审查

278 个非内核进程按来源分类：

- **init / HAL / 底层守护**：`init`、`ueventd`、`vold`、`netd`、`logd`、`keystore2`、
  `servicemanager`、`zygote64`/`zygote`、`surfaceflinger`、`audioserver`、`cnd`、`netmgrd`、
  `qcrilNrd`、`wpa_supplicant` 等，绝大多数为 AOSP/高通标准进程。
- **原厂 vendor HAL（运行中）**：`vendor.vivo.hardware.bspservice@1.0-service`（root）、
  `vendor.aftersale.hardware.vivoasem@1.0-service`（root）、
  `vendor.factory.hardware.vivoem@1.0-service`（root）、
  `vendor.vivo.hardware.omnipotentservice@1.0-service`、`vendor.vivo.hardware.vdtf@1.0-service`、
  `vendor.vivo.hardware.vperf@1.0-service`（root）、`vendor.vivo.hardware.sectee@1.0-service`、
  `vendor.vivo.hardware.bbkts@1.0-service` 等；以及 `qguard`（root）、`poweropt-service`（root）、
  `diag-router`、`qdcmss`、`vectord` 等。
- **GSI Java 层**：`system_server`、SystemUI、Launcher3、Telephony、GmsCore、GMS 相关服务、
  `com.android.federatedcompute.services`、`com.android.ondevicepersonalization.services` 等。
- **用户安装应用**：`com.google.android.gms`（经 microG 替换）、`org.mozilla.firefox`、
  `org.fcitx.fcitx5.android` 等一般第三方应用。
- **root / zygisk 注入**：`zygisk-ptrace64`、`zygiskd64`、`sui_supervisor`、`sui`、`sui_shell`、
  `zygiskd64-zygisk-sui`、`zygisk_vector` 的 `vectord`、`busybox` 与若干 `app_process`。
  `vectord` 的 `/proc/<pid>/cwd` 指向 `/data/adb/modules/zygisk_vector`，不属于最终构建产物。
- **无 vivo/iQOO 系统 APK 进程**：进程列表中未见 `com.vivo.*` / `com.bbk.*` 用户态应用，
  也未见原厂 `VivoDaemonService`、`Jovi` 一类服务。

## 5. 原厂可疑命名组件逐项分析

对名称含 `vivo`、`bbk`、`aftersale`、`report`、`monitor`、`log`、`diag`、`upload`、`guard`
的二进制与 HAL 做 `strings`、init rc 与运行态三重核对。

### 5.1 启动事件客户端 `bsc`

- `/vendor/etc/init/bsc.rc` 在 `post-fs-data`、`early-boot`、`boot`、`sys.boot_completed=1`、
  `sys.vivo.imi_complete=1`、`sys.vivo.fbelog_complete=1`、`ro.vendor.defend.bindids_status=*`
  等时机以 root 执行 `bsc bootevent <阶段>`，并在 `early-boot` 启动 `set_sec_prop`。
- `strings /vendor/bin/bsc` 仅见 `bootevent`、`IBSPService`、`vendor/vivo/external/security/BSPService/bsc.cpp`、
  `libjsoncpp.so`、`libvdtf.so` 等；**无 URL、HTTP、上传、socket 客户端或 `/data/` 写入路径**。
- 结论：向 `bspservice` Binder 传递启动阶段事件的本地客户端，不是上报器。

### 5.2 进程看门狗 `qguard`

- `/vendor/etc/init/qguard.rc`：`class late_start`、`user root`、`group system readproc`、
  `file /dev/kmsg w`、`capabilities KILL`；进程实际在运行。
- `strings` 显示 `parse scan failed`、`monitor_binder`、`ps -e`、`/wchan`、`/status`、
  `kill`、`android_reboot` 等；无网络符号。
- `/vendor/etc/qguard.json`：`switches.main=false`、`debug=true`、`use_shell=false`；
  `monitor_process.enable=true`，仅监控 `system_server(watchdog)`、`surfaceflinger`、`vold`；
  `monitor_binder.enable=false`、`black_white_list.enable=false`、`default_open_hw_list.enable=false`。
- 结论：高通/原厂卡死检测与 binder 线程回收看门狗，无上报行为；`main=false` 下仅告警/调试。

### 5.3 OTA 信息客户端 `vota_client`

- `strings` 包含 `VivoOta`、`SN_ID=`、`&version=`、`&hardware=`、`&androidVer=`、`&TYPE=2`、
  `persist.vendor.vivo.dota_info`、`/data/vendor/keep_dota_info`、`seedkeeper`、
  `QSEECom_send_cmd`、`vendor/vivo/external/VotaService/VotaService.cpp`。
- 未运行，init rc 中无对应 `service`；属性 `persist.vendor.vivo.dota_code` / `dota_info` 为空。
- 结论：携带查询串参数模板与 RPMB/密钥相关逻辑，但 GSI 下无触发路径、无外网连接。

### 5.4 日志服务 `vivo_ntnlog`

- `/vendor/etc/init/ntnlog.rc`：`service vivo_ntnlog /vendor/bin/vivo_ntnlog`，`user root`、
  `group root system shell`、`disabled`，仅当 `persist.sys.ntnlog.open=1` 启动，为 `0` 停止。
- 设备该属性未设为 `1`，进程未运行。
- `strings` 只有 `/data/vendor/bbklog/ntnlog`、`/data/vendor/bbklog/ntnlog/dump`、
  `/data/vendor/bbklog/ntnlog/readme`、`/proc/vivo_ntn_ctrl/reset`、`/proc/vivo_ntn_ctrl/state`；
  无网络地址。`/data/vendor/bbklog` 目录不存在。
- 结论：默认禁用的本地日志转储服务；若手工打开属性会写本地日志，仍无内置上报端点。

### 5.5 数据转发库 `libvdtf.so` 与 `vdtf` HAL

- `vendor.vivo.hardware.vdtf@1.0-service` 在运行；`libvdtf.so`（136816 字节）提供
  `send data to vdtf service by socket/hidl. pid: %d`、`send to vdtf by socket failed`、
  `unknow method %d. socket:0 binder:1`、`module: %d`、`attr`、`data`。
- 仅实现 JSON 经本地 socket/HIDL 转发到 `vdtf` HAL；无 URL、无网络库依赖。
- 结论：本地数据转发通道，GSI 下缺少原厂调用方，未见外发路径。

### 5.6 安全与售后 HAL

- `bspservice-hal-1-0`（root）：`strings` 以 `IBSPService` AIDL 方法为主，包括
  `queryDeviceInfo`、`deviceIDProvision`、`devicePropProvision`、`vivokpGenerateKey`、
  `widevineKeyProvision`、`authorizeConfirmation`、`clearRemountFlag`、
  `onBootEvent`、`/data/vendor/bspservice/keybox.xml`、`/data/vendor/security_bsp/packages.list`、
  `/vendor/bin/vivokp`、`/vendor/bin/seedkeeper_client`。属设备身份/密钥 provisioning 与
  启动事件接收；`/data/vendor/bspservice` 与 `/data/vendor/security_bsp` 均为空。
- `vivoasem-hal-1-0`（`vendor.aftersale.hardware.vivoasem`，root）与 `vivoem-hal-1-0`
  （`vendor.factory.hardware.vivoem`，root）：字符串只有对应 HIDL descriptor，实现位于
  `libvivoasem`/`libvivoem`；`/vendor/etc/init/hw/init.factory.rc` 中还有 `vivo_em_svr` 等
  工厂模式服务，均需 `persist.sys.bbkem=1` / `ro.bootmode=autotest` 等条件，当前未运行。
- `omnipotentservice-hal-1-0`：`IOmnipotentService` Binder 服务，无上报字符串。
- `vendor.vivo.hardware.vperf@1.0-service`（root）：`strings` 显示
  `perfHint`、`perfLockAcquire`、`/vendor/etc/vperf/vivocommondconfigs.xml`、
  `AddToEpmMonitor`、`/sys/rsc/svp/cpulimit`，为性能调度 HL；无网络。
- `vendor.vivo.hardware.biometrics.analysis@1.1-service`：`system_server crash???` 字符串，
  为指纹/生物识别分析辅助 HAL，无上报端点。

### 5.7 其他诊断/日志类二进制

`vivo_diag_buffering`、`diag-*`、`athdiag`、`sensor_logger`、`sensors.logger`、`qvrdatalogger`、
`init.vivo.crashdata.sh`、`vivo_em_svr`、`seedkeeper_client`、`vivokp`、`hal_proxy_daemon` 等
均存在于最终产物 vendor 分区；`strings` 未见 vivo 服务器地址或用户数据上传逻辑。
`init.vivo.crashdata.sh` 仅维护 `persist.vivo.crash.cnt` / `persist.vivo.crash.detect` /
`vendor.crash.crashed` 属性。

### 5.8 外链字符串扫描

对设备 `/vendor/app /vendor/bin /vendor/lib64 /vendor/etc /system/framework /system/priv-app`
做 `grep -rIaoE 'https?://...'` 扫描，过滤通用标准库/文档域名后，vendor 中出现的真实端点仅：

- `/vendor/etc/izat.conf`：`https://info.izatcloud.net/privacy/version.html`
- `/vendor/etc/xtwifi.conf`：`https://gtp1.izatcloud.net:443/uds/v2`、`/uds/v3`、
  `https://gtpma1.izatcloud.net:443/uds/v3`
- `/vendor/lib64/libwvdrmengine.so`、`/vendor/lib64/mediadrm/libwvdrmengine.so`：
  `https://www.googleapis.com/certificateprovisioning/v1/devicecertificates/create?key=...`
- `/vendor/bin/hw/wpa_supplicant`：Portal 检测模板 `http://%s:%d/%s`

前两组是高通定位服务（IZAT/XTRA），第三组是 Widevine 证书配置，均为标准功能端点，
**未见 vivo/bbk/iqoo 域名或上报端点**。system 侧 URL 均为 GSI/GAPPS 标准组件。

## 6. APK 与框架审查

- 最终产物与设备 `/vendor` 仅有两个 APK：`CACertService.apk`、`CneApp.apk`；其余原厂 APK
  与 12 个原厂 overlay 已被 `stock_cleanup` 删除或在 GSI 下不存在。
- 最终产物 system 侧与 vivo/bbk 相关的 APK 只有 `treble-overlay-vivo-*.apk` 资源 overlay、
  `DeviceDiagnostics.apk`（AOSP 诊断）及本仓库生成的 `io.github.bubbledroid.iqoo_vivo_fastboot.*`
  overlay；`pm list packages` 中无 `com.vivo.*` / `com.bbk.*` 包。
- `/system/framework` 下无 vivo 定制 JAR；`services.jar`、`framework.jar` 均来自 crDroid GSI。

## 7. 网络与属性审查

`netstat -anp` 中系统组件与 GSI/GAPPS 外部连接归属：
- `com.google.android.gms`（`21.0.0.3:5228`）、`com.google.android.rkpdapp`（`21.0.0.18:443`）
- `adbd`、`com.android.networkstack.process`、`system_server`（mDNS）等常规监听

**无任何 vendor/vivo 进程建立外部 TCP/UDP 连接**。Unix socket 中可见
`diag-router`、`ssgtzd`、`qvrservice`、`thermal-engine`、`zygiskd64` 等本地 IPC，
无外发通道。

属性侧关键项：

- `persist.sys.ntnlog.open` 未置 1；`persist.vendor.vivo.dota_code` / `dota_info` 为空；
  `persist.vivo.crash.detect` 相关属性无异常累积。
- `ro.vendor.defend.boot_completed=yes`、`sys.vivo.custverify_complete`、`sys.vivo.imi_complete`、
  `sys.vivo.fbelog_complete` 等为原厂 `bsc.rc` 事件条件；GSI 下未触发完整原厂校验链。
- `init.svc.*` 中 `vivo_ntnlog`、`vivo-fingerprint-sh`、`vivo-nfc-sh` 等为 `stopped`。

## 8. 结论

1. **最终构建产物没有 vivo/iQOO 专属的监测、审查、用户行为上报类 APK、框架服务或驻留进程**。
   `stock_cleanup` 已移除原厂系统 APK 与 overlay，vendor 侧仅保留 HAL 与底层驱动所需的
   native 二进制。
2. 设备 `/vendor` 与最终产物逐项一致（运行态 exe 集合、init rc 列表、关键文件 SHA256），
   不存在刷入后额外出现的异常组件。
3. 保留的原厂组件按性质分为：设备身份/密钥 provisioning（`bspservice`、`vota_client`、
   `seedkeeper_client`）、本地数据转发（`libvdtf.so`）、工厂/售后 HAL（`vivoem`、`vivoasem`）、
   性能调度（`vperf`、`poweropt-service`）、卡死看门狗（`qguard`）、诊断日志（`diag-*`、`ntnlog`）。
   它们的字符串与配置中未见 vivo 上报端点，且多数为 disabled 或无 GSI 调用方。
4. 网络中可见的外发均为 GSI/GAPPS 标准服务；高通 `izatcloud.net` 属定位功能，
   非 vivo 审查上报。

## 9. 风险与未验证项

- 分析基于只读进程/属性/网络快照、init rc、`strings` 与最终产物文件级交叉比对，
  **未做反汇编或动态行为追踪**；不能排除经过强混淆或仅在特定触发条件下出现的隐藏逻辑。
- 部分 HAL 实现位于 `libvivoem` / `libvivoasem` / `libomnipotentservice` 等共享库中，
  只检查了 service 可执行文件的字符串与 rc 条件，未逐库反编译。
- `vectord` 等 root/zygisk 模块进程位于 `/data/adb/modules/`，不在最终构建产物内，
  属用户自行安装环境，未审计其内部实现。
- 若需进一步收紧，可关注 `persist.sys.ntnlog.open`、disabled 的原厂服务与高通 IZAT
  定位端点；目前没有证据表明其执行用户数据回传。

## 10. 临时产物

排查中间产物位于 `.agents/works/device-audit/tmp/raw/`，保留只读采集文本供后续复核；
已清理解包出的 vendor/system/odm/vgc 文件系统与 super.raw.img（约 8 GiB），
仅留约 2.4 MiB 文本记录。
