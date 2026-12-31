# PD2172F gsi-adapt 相机、原厂属性与 TrebleApp 偏好

日期：2026-12-18 15:59 ~ 2026-12-29 16:02
状态：后置三摄、原厂系统属性对比与分类、restore 移除、偏好预置脚本泛化及 Treble Settings UI 一致性均已实现并完成对应验证。

本文合并同任务线原记录 `camera-aux`（后置三摄与原厂属性适配，2026-12-18 及 2026-12-29 后续）、`system-props`（原厂系统分区属性对比与 gsi-adapt 适配四轮，2026-12-19 ~ 12-20）与 `pd2172f-ui-prefs`（Treble Settings UI 与属性一致性，2026-12-29），按原始时间线排列；`camera-aux` 的 2026-12-29 小节已按时间移至 `system-props` 之后。正文保留原文，仅统一标题层级并更新交叉链接。

---

## PD2172F GSI 后置三摄与原厂属性适配（gsi-adapt props）

日期：2026-12-18 15:59 ~ 17:23
状态：已完成；静态属性方案已构建、刷入并实机验证，restore 触发器实测通过。

### 目标

在 PD2172F 的 crDroid 13.1 GSI（Android 17）上，让原厂后置主摄、超广角、长焦三颗
摄像头都能被第三方相机应用（AGC，包名 `org.codeaurora.snapcam`）调用，并让系统侧
属性在重启后保持生效。

### 根因

1. **HAL 只暴露 2 个相机**：`libvivochihook.so` 的
   `VivoChiHook::VivoGetNumCameras` 读取 `ro.vivo.os.version`；GSI 替换 system 分区后
   该属性缺失，函数返回默认值并强制把相机数量输出为 2。
2. **逻辑相机被过滤**：`cameraserver` 的 `getCameraIdList` 每次调用都会读取
   `persist.sys.phh.include_all_cameras`（默认 `false`）；为 `false` 时执行
   `filterLogicalCameraIdsLocked`，每个朝向只保留一个逻辑/物理相机。属性为 `true`
   时跳过过滤，可看到全部 25 个 provider 设备（真实后摄/前摄/超广角/长焦及逻辑多摄、
   DummySensor）。
3. **TrebleApp 覆盖竞态**：开机后 `me.phh.treble.app` 启动并按 SharedPreferences
   重放 `getMultiCameras()` 偏好，可能把 `persist.sys.phh.include_all_cameras` 写回
   `false`，导致未启动或后启动的相机构建相机列表时只剩被过滤后的设备。

### 方案与实现

采用 `tools/gsi-adapt` 的静态 `props` 域，在 product 分区生成 init rc；不安装
KernelSU 相机模块。

- `tools/gsi-adapt/gsi_adapt/props.py`：
  - 新增通用 `props` 域，校验属性名/值并渲染 `product/etc/init/gsi-adapt-*.rc`。
  - 在 `on load_persist_props_action` 中设置静态属性，确保 `/data/property` 已加载。
  - 新增可选 `restore` 映射：为每个需要在运行时恢复的属性生成
    `on property:<key>=<unwanted>` 触发器并 `setprop` 回目标值；若目标值会命中
    触发器则报错，避免自循环。
- `tools/gsi-adapt/profiles/pd2172f-a16-crdroid/profile.json`：
  - `props.init_rc = product/etc/init/gsi-adapt-camera.rc`
  - 设置 `ro.vivo.os.version=6.0`、`persist.sys.phh.include_all_cameras=true`
  - `props.restore = {"persist.sys.phh.include_all_cameras": ["false"]}`
- `tools/gsi-adapt/README.md`：补充 `props`/`restore` schema、竞态说明与验证状态。
- 测试：`tools/gsi-adapt/tests/test_gsi_adapt.py` 增加 restore 渲染/校验/profile
  产物断言，共 60 项单测通过。
- 产物：`resources/overrides/product/etc/init/gsi-adapt-camera.rc`（421 字节，
  含 `on property:persist.sys.phh.include_all_cameras=false` 触发器），重新完整构建
  设备包（53 文件、6.1 GiB，`verify.sh --quiet` 输出 `Package OK (53 files)`）。

#### IMS 属性为何不依赖 restore

`persist.dbg.volte_avail_ovr`、`persist.dbg.wfc_avail_ovr`、
`persist.dbg.allow_ims_off` 由既有 `gsi-adapt-ims.rc` 在开机时写为 `1`。反汇编
TrebleApp 确认：

- `Ims.startup` 注册监听后只重放 `ImsSettings.getRequestNetwork()` 键，不重放
  `getForceEnableSettings()`；
- 三个属性只在 `Ims.spListener$lambda$0` 中、且变化的偏好键等于
  `getForceEnableSettings()` 时按开关写 `1/0`（用户手动切换时）。

因此开机不会被 TrebleApp 覆盖，无需 `restore`；加了反而会在用户关掉开关后立刻
把属性改回 `1`，与界面状态不一致，也不符合“静态强制”之外的场景。

#### restore 触发器行为

- TrebleApp 只在 SharedPreferences 偏好变化/开机重放时写一次属性并调用
  `ctl.restart`；它不监听 SystemProperties，不会因为 init 把值改回 `true` 而再次
  写回 `false`。
- init `on property:...=false` 只在值变为 `false` 时触发一次；写入 `true` 后条件
  不再匹配，不会重入。若开机时持久属性为 `false`，`load_persist_props_action`
  与触发器可能各写一次 `true`，幂等。
- `cameraserver` 的 `getCameraIdList` 每次调用都读取属性，不缓存。
- 注意 `restore` 是强制覆盖语义：用户在 TrebleApp 把 multi-camera 关掉时，偏好会
  显示关闭，但 init 会立即把属性恢复为 `true`，界面与实际不一致（单次，无抖动）。

### 实机验证

1. 刷入新构建并重启后：
   - `/system/product/etc/init/gsi-adapt-camera.rc` 为 421 字节，内容包含
     `load_persist_props_action` 两条 `setprop` 和 `on property:...=false` 触发器。
   - `ro.vivo.os.version=6.0`、`persist.sys.phh.include_all_cameras=true`，三个
     IMS `persist.dbg.*=1`，`/data/property/persistent_properties` 内容一致。
   - `dumpsys media.camera`：`Number of camera devices: 25`、normal 25、public API1
     可见 25，Device 0..24 全部映射到自身。
   - `org.codeaurora.snapcam` 进程运行中，相机服务事件显示其连接过 device 0/3/4
     （主摄/超广角/长焦）；前置/三摄切换与录像此前已实机验证。
   - 显示颜色未回退：`display_color_mode=0`、`irisConfig -get 516 1 0` 输出
     `get 4 4`（自然色，Iris mode 4）、首选显示模式 `1080 2400 120.0`。
2. restore 触发器实测：
   - 执行 `su -c 'setprop persist.sys.phh.include_all_cameras false'`，返回码 0；
   - 随后读取属性立即为 `true`，持久化文件仍为 `true`，无 SELinux AVC 拒绝；
   - `dumpsys media.camera` 仍为 25 台 / normal 25，确认触发器生效并把属性拉回
     `true`。

### 相关配置与备注

- 当前设备安装的 AGC 为用户自行更新的 `9.2.113.585804376.14`
  （versionCode 67152686，AGC 9.2）；此前已验证 8.8 V12.0（包名相同），两者不
  同时安装。AGC 9.2 的专用配置仍需后续按需单独评估。
- 相机有效设备映射：0=后置主摄，1=前置，2=后置逻辑多摄（physical IDs 3/0/4），
  3=后置超广角，4=后置长焦；5..24 为 DummySensor。AGC 默认镜头条可见
  `0.6x / 1.0x / 2.6x` 三后摄。
- 主要提交：`9379704`（新增 props 域与 profile）、`1a0f2dd`（运行时属性覆盖
  restore 触发器）、`fb96ae3`（JDK 24+ apksigner native-access 修复）。

---

## 原厂系统分区属性对比与 gsi-adapt 适配

日期：2026-12-19 00:39 ~ 2026-12-21 00:08
状态：已完成；静态分析、单测、构建与实机验证均通过。

### 目标

对比国行 `PD2171_A_15.3.19.0.W10`、国际版 `PD2172F_EX_A_15.3.19.0.W30` 原厂固件与
crDroid 13.1 GSI（Android 17）的 `system` / `system_ext` / `product` 属性，找出原厂
存在而 GSI 缺失、补上后能实际生效并带来收益的属性，集成进 `gsi-adapt` profile，
并用 `ota2fastboot` 构建链路验证。

### 差异统计

- 原厂系统分区相对 GSI 多出 341 个 key，其中 317 个在运行时也不存在。
- 运行时对比使用 root `getprop`；普通 shell 缺少许多 vendor 属性的 SELinux 读取权限。
- 运行时已经存在的属性不重复添加，例如 `ro.sf.lcd_density=440`、
  `ro.opengles.version=196610`、`ro.com.google.gmsversion=17_202606`、
  `debug.sf.enable_hwc_vds=1`、`debug.sf.latch_unsignaled=1`、`audio.deep_buffer.media=true`、
  `ro.vendor.vivo.product.*` 别名、`persist.vendor.vivo.nfc.chip.type=SN110` 等。

### 采用的属性

三个属性国行与国际版原厂一致设置，均有明确读取路径：

| 属性 | 值 | 生效机制与收益 |
| --- | --- | --- |
| `persist.debug.wfd.enable` | `1` | GSI `framework-res` 的 `config_enableWifiDisplay=false`；`DisplayManagerService.registerWifiDisplayAdapterLocked()` 用 `getInt("persist.debug.wfd.enable", -1) == 1` 绕过资源值并注册 WifiDisplayAdapter。设备具备 WFD R2，运行 `wfdhdcphalservice`、`wifidisplayhalservice`、`wfdvndservice`，vendor 有 WFD 库。 |
| `persist.vendor.data.mode` | `concurrent` | vendor `init.class_main.sh` 在 `vold.decrypt=trigger_restart_framework` 时启动，晚于 `load_persist_props_action`；仅 `concurrent` / `tethered` 分支会启动 `vendor.dataqti`（`qti`）与 `vendor.dataadpl`（`adpl`）。`dataqti.rc` / `dataadpl.rc` 中两个服务默认 `disabled`。 |
| `ro.telephony.default_network` | `33,33` | GSI `RILConstants` 读取 `TelephonyProperties.default_network()` 首项，缺失时回退 0；原厂注释说明用于 8+8 DSDS 的 `NR_LTE_TDSCDMA_CDMA_EVDO_GSM_WCDMA`。GSI `vndk.rc` 已有 `persist.sys.phh.force_display_5g=1` 到 `33,33` 的映射，但该开关默认 0。 |

#### 实现

- `tools/gsi-adapt/profiles/pd2172f-a16-crdroid/profile.json`：
  - `props.init_rc` 改为通用 `product/etc/init/gsi-adapt-props.rc`；
  - 新增上述 3 个属性；
  - 保留原有 `ro.vivo.os.version=6.0`、`persist.sys.phh.include_all_cameras=true` 与
    `restore` 触发器。
- 所有属性由 `on load_persist_props_action` 中的 `setprop` 设置，位于 `/data/property`
  读取后、`on boot` 的 `class_start hal` 前。SELinux 中
  `allow init property_type (property_service (set))` 覆盖 `persist_debug_prop`、
  `default_prop` 与 `telephony_config_prop`。
- 更新 `tools/gsi-adapt/README.md` 与 `tools/gsi-adapt/tests/test_gsi_adapt.py`。
- 产物：`resources/overrides/product/etc/init/gsi-adapt-props.rc`（555 字节，5 条
  `setprop` 与相机 restore 触发器）。

### 未采用的候选

- `persist.vendor.data.profile_update=true`：qcril 数据库默认 `false`，原厂改 `true`，
  `libril-db.so` / `libqcrilDataModule.so` 读取；只确认读取点，未建立实际收益。
- `persist.rmnet.data.enable`、`persist.data.wda.enable`、`persist.data.df.*`：在 GSI 与
  vendor 树中未找到读取点。
- `persist.vendor.cne.feature=1`、`persist.vendor.dpm.feature=11`：vendor CNE/DPM 库读取，
  `cnd`、`dpmd`、`dpmQmiMgr` 在运行；特性位含义与收益未证实。
- LE Audio 原厂 offload 属性：GSI `LeAudioService`、`LeAudioBroadcast`、`BassClientService`
  等读取 `bluetooth.profile.bap.*` / `bas.*` / `bass.*` 并以 `.orElse(false)` 判定；
  原厂与 GSI 都未设置这些 BAP profile 属性，仅补 offload 属性无法启用服务；补非原厂
  属性超出“原厂存在”范围。
- `persist.vivo.enable_equalizing_charge=1`：仅国行设置；vendor `init.at.rc` 会写
  `/sys/class/cms_class/switch_state` 与 `/sys/class/power_supply/cms/switch_state`，
  涉及充电策略且国际版未启用，收益与风险未证实。
- `ro.vendor.qti.va_aosp.support=1`：vendor `libqti_vndfwk_detect` 读取，可能影响
  vendor-enhanced framework 判定，未评估收益。
- `ro.audio.ihaladaptervendorextension_enabled=true`：GSI 音频 HAL 读取，vendor 树未找到
  `IHalAdapterVendorExtension` 实现，设置后可能查找缺失服务。
- `persist.vendor.radio.*`、`persist.vendor.ims.*`、`persist.radio.fiveg.*`：vendor
  RIL/IMS 库读取，具体收益未建立。
- 身份属性 `ro.vivo.product.*` / `ro.vivo.os.name`：地区与版本相关，且 `/oem` 为空导致
  运行时缺失；仅保留相机已验证的 `ro.vivo.os.version=6.0`。
- `media.settings.xml=/vendor/etc/media_profiles_vendor.xml`：vendor 树缺少对应文件。
- `persist.vendor.qcom.bluetooth.enable.swb`：国行 `true`、国际版 `false`，属地区差异。
- NFC 属性：GSI 缺少 `android.hardware.nfc*.xml` 与框架 NFC 服务，属性无法修复。
- `ro.vendor.use_data_netmgrd=true`：除非为 `disabled`，`netmgrd` 都会运行，无行为差异。
- `vendor.mm.enable.qcom_parser`：运行时已有值 `1040463`，不属缺失项。
- `ro.telephony.sim_slots.count=2`、`telephony.active_modems.max_count=2`：运行时缺失，
  GSI telephony 读取，但当前双卡与 `qcrild2` 已由 modem 探测正常建立，未证实额外收益。

### 验证

#### 静态与单测

- 62 项单测通过：`python3 -m unittest discover -s tools/gsi-adapt/tests -v`。
- `gsi-adapt build --domain props` 生成 `gsi-adapt-props.rc`，内容包含：
  `ro.vivo.os.version 6.0`、`persist.sys.phh.include_all_cameras true`、
  `persist.debug.wfd.enable 1`、`persist.vendor.data.mode concurrent`、
  `ro.telephony.default_network 33,33`，以及相机 restore 触发器。
- `dev/build-device.sh` 完整构建通过；`verify.sh --quiet` 输出 `Package OK (53 files)`。

#### 实机（国际版 vendor + crDroid 13.1 GSI / Android 17）

刷入新构建并重启后：

- 属性与文件：
  - `/system/product/etc/init/gsi-adapt-props.rc` 存在（555 字节）；
  - `persist.debug.wfd.enable=1`、`persist.vendor.data.mode=concurrent`、
    `ro.telephony.default_network=33,33`；
  - 原有 `ro.vivo.os.version=6.0`、`persist.sys.phh.include_all_cameras=true` 保持。
- 数据服务：`init.svc.vendor.dataqti=running`、`init.svc.vendor.dataadpl=running`，
  `ps` 中 `qti`（PID 3340，radio）与 `adpl`（PID 3384，radio）稳定运行，
  `vendor.netmgrd` 仍为 running。
- 无线显示：`dumpsys display` 出现 `WifiDisplayAdapter`，`mFeatureState=2`
  （`FEATURE_STATE_ON`）；`settings get global wifi_display_on` 仍为 0，即用户开关默认关闭，
  打开后即可使用。
- 电话：`dumpsys isub` 中现有 CMCC 订阅仍为
  `allowedNetworkTypesForReasons=user=130047`、`mAllowedNetworkTypeValue=130047`，
  与预期一致（已有订阅记录不会被新默认值自动改写，仅影响新订阅/重置后的记录）。
- 无相关 SELinux AVC 拒绝；未出现服务崩溃重启。
- 回归检查：`dumpsys media.camera` 为 25 个设备、normal 25 个（provider 注册完成后），
  相机行为未回退。
- 未测试：实际 Miracast 投屏、5G SA 网络注册、双卡并发数据（需要外部设备/运营商条件）。

### 相关配置与备注

- 修改文件：`tools/gsi-adapt/profiles/pd2172f-a16-crdroid/profile.json`、
  `tools/gsi-adapt/gsi_adapt/props.py`（未改，复用既有 `props` 域）、
  `tools/gsi-adapt/README.md`、`tools/gsi-adapt/tests/test_gsi_adapt.py`。
- 旧构建使用 `product/etc/init/gsi-adapt-camera.rc`；新构建只保留
  `gsi-adapt-props.rc`，相机属性与 restore 触发器已迁移。
- 回滚：从 profile 的 `props.properties` 删除对应属性并重新构建。

---

## 第二轮：国行/海外原厂属性补齐与分类（2026-12-20）

状态：静态分析、单测与 `props` 域构建完成；组件化拆分后由用户完整构建并刷入设备，
第三轮做了实机只读检测。

### 目标与数据

沿用第一轮思路，本次不逐项验证属性收益，也不做全盘扫描；直接读取两份原厂固件已知
路径的 `.prop` 文件，与设备 root `getprop` 快照和 profile 现有属性求差集，尽量补齐
原厂属性。同名冲突以海外 `PD2172F_EX_A_15.3.19.0.W30` 为准（设备为 PD2172F_EX）。

- 海外 PD2172F：`system`、`system_ext`、`product`、`vendor`、`odm`、
  `odm_dlkm`、`system_dlkm` 的 `build.prop`，以及 `oem/oem.prop`、
  `oem/vendor.prop`。
- 国行 PD2171：`system`、`system_dlkm`、`system_ext`、`product`、`vendor`、
  `odm_dlkm` 的 `build.prop`。
- 仅用 `dump.erofs --cat` 定向读取上述已知路径；不扫描镜像内容、不反汇编。
- 运行时基线为 root `getprop`；两份固件合并后共 910 个 key，其中 394 个不在运行时
  与当时 profile 中。
- 合并规则：已存在运行时/profile 的 key 不覆盖；空值不写入；同名冲突使用海外值；
  单边存在的 key 直接采用该边值。

### 分类与结果

`profile.json` 用声明式 `components` 列表组织，静态属性归入三个 `props` 组件，分别
生成独立 init 脚本：

- `props.ims`（`props/ims.json`）：早期 IMS 属性 3 条，输出 `gsi-adapt-ims.rc`；
- `props.camera`（`props/camera.json`）：相机专用 33 条（原 23 条 + 本次 10 条），
  输出 `gsi-adapt-camera.rc`；
- `props.stock`（`props/stock.json`）：通用原厂补充 334 条（原 3 条 + 本次 331 条），
  输出 `gsi-adapt-stock.rc`。

IMS 功能同时有 `props.ims`（属性）与 `apk.ims`（APK 来源
`build/input/gsi-adapt/org.codeaurora.ims.apk`、释放目录 `product/app`）两个组件，
同名组件允许出现在不同类别中。

本次 394 条缺失属性中新增 341 条（相机 10、通用原厂 331），排除 40 条，空值 13 条
未写入。两份固件共有 93 个同名不同值属性；已存在运行时/profile 的忽略，新增项中
36 个冲突按海外值写入，见下。

#### 新增相机属性

`persist.camera.privapp.list`、`persist.vendor.camera.privapp.list`、
`persist.vendor.camera.vivop3.support`、`persist.vendor.engcam.dumpenable`、
`ro.vivo.camera.livephoto.support`、`ro.vivo.camera.support_third_app_beauty`、
`ro.vivo.ozo_camera_enable`、`vendor.camera.aux.packagelist`、
`vendor.camera.fullsize.extrapackagelist`、`vendor.camera.fullsize.packagelist`。

#### 排除项与原因

- GSI 身份/构建/分区冲突：`DEVICE_PROVISIONED`、`ro.product.property_source_order`、
  `ro.build.use_legacy_signer`。
- 强制软件渲染：`persist.sys.force_sw_gles=1`。
- 缺失依赖或与 GSI 栈冲突：`media.settings.xml`（`/vendor/etc/media_profiles_vendor.xml`
  不存在）、`ro.audio.ihaladaptervendorextension_enabled`（vendor 无对应扩展）、
  `rild.libpath`（与 GSI RIL 配置冲突）、`ro.bluetooth.library_name`
  （`libbluetooth_qti.so` 不存在）、`ro.vendor.qti.va_aosp.support`
  （vendor-enhanced framework 开关）。
- 指向 GSI 不存在的原厂音频资源：`ro.config.alarm_component_sound`、
  `ro.config.battery_sound2`、`ro.config.calendar_sound`、`ro.config.delete_sound`、
  `ro.config.message_sound`、`ro.config.musicplayer_close`、
  `ro.config.musicplayer_open`、`ro.config.superx_a_sound`、
  `ro.config.superx_b_sound`。
- Google/预装/追踪/渠道标识：`ro.com.google.clientidbase.*`、`ro.com.google.rlz*`、
  `ro.com.google.lens.oem_camera_package`、`ro.com.google.lens.oem_image_package`、
  `ro.facebook.partnerid`、`adjust.preinstall.path`、`ro.appsflyer.preinstall.path`、
  `io.branch.preinstall.apps.path`、`ro.mytracker.preinstall.path`、
  `ro.trackingId.com.lzd.appid`、`ro.preinstall.path`、`ro.com.baidu.searchbox`、
  `ro.channelid.ucbrowserintl`。
- 国行独有的显示/充电策略，避免覆盖海外机型行为：`persist.vivo.charging_power_max=120`、
  `persist.vivo.enable_equalizing_charge=1`、`persist.vivo.hdr.full_gamut=true`、
  `persist.vivo.panel.calibration=4`。

空值未写入 13 条：`persist.rild.nitz_*`（9 条）、`ro.boot.product.hardware.sku`、
`ro.vendor.vivo.internet.name`、`ro.vendor.vivo.market.name`、`ro.vivo.oem.model`。

#### 国行/海外冲突（采用海外值）

- `persist.operator.sv.number`：CN `98` → EX `80`
- `persist.sys.vivo.face.unlock.strong`：CN `1` → EX `0`
- `persist.sys.vivo.face.wallpaper.brightness.adjustment`：CN `1` → EX `0`
- `persist.sys.vivo.support.double.lra`：CN `1` → EX `0`
- `persist.vendor.qcom.bluetooth.enable.swb`：CN `true` → EX `false`
- `persist.vendor.qcom.bluetooth.enable.swbpm`：CN `true` → EX `false`
- `persist.vendor.vivo.nfc.function`：CN `11010100` → EX `11010000`
- `persist.vivo.charge.version`：CN `3` → EX `1`
- `ro.build.oem.projects`：CN `PD2171 PD2172 PD2171C PD2171D PD2172B PD2172C PD2171B PD2172E PD2172H PD2172D` → EX `PD2172F_EX PD2172BF_EX`
- `ro.build.representative.fingerprint`：CN `vivo/PD2171/PD2171:15/AP3A.240905.015.A2/compiler260112143406:user/release-keys` → EX `iQOO/2022i/2022:15/AP3A.240905.015.A2/compiler250809162743:user/release-keys`
- `ro.iqoo.os.build.display.id`：CN `OriginOS 5` → EX `Funtouch OS 15`
- `ro.odm_dlkm.build.date`：CN `Mon Jan 12 15:01:06 CST 2026` → EX `Sat Aug  9 16:35:27 CST 2025`
- `ro.odm_dlkm.build.date.utc`：CN `1768201266` → EX `1754728527`
- `ro.odm_dlkm.build.fingerprint`：CN `vivo/PD2171/PD2171:12/SP2A.220305.013/compiler260112150106:user/release-keys` → EX `iQOO/2022i/2022:12/SP2A.220305.013/compiler250809163527:user/release-keys`
- `ro.odm_dlkm.build.version.incremental`：CN `compiler260112150106` → EX `compiler250809163527`
- `ro.product.odm_dlkm.brand`：CN `vivo` → EX `iQOO`
- `ro.product.odm_dlkm.device`：CN `PD2171` → EX `2022`
- `ro.product.odm_dlkm.model`：CN `V2171A` → EX `I2022`
- `ro.product.odm_dlkm.name`：CN `PD2171` → EX `2022i`
- `ro.product.system_dlkm.brand`：CN `vivo` → EX `iQOO`
- `ro.product.system_dlkm.device`：CN `PD2171` → EX `2022`
- `ro.product.system_dlkm.model`：CN `V2171A` → EX `I2022`
- `ro.product.system_dlkm.name`：CN `PD2171` → EX `2022i`
- `ro.system.vivo.operator.sv.number`：CN `98` → EX `80`
- `ro.system_dlkm.build.date`：CN `Mon Jan 12 14:34:06 CST 2026` → EX `Sat Aug  9 16:27:43 CST 2025`
- `ro.system_dlkm.build.date.utc`：CN `1768199646` → EX `1754728063`
- `ro.system_dlkm.build.fingerprint`：CN `vivo/PD2171/PD2171:15/AP3A.240905.015.A2/compiler260112143406:user/release-keys` → EX `iQOO/2022i/2022:15/AP3A.240905.015.A2/compiler250809162743:user/release-keys`
- `ro.system_dlkm.build.version.incremental`：CN `compiler260112143406` → EX `compiler250809162743`
- `ro.vendor.vivo.hardware.version`：CN `PD2171MA` → EX `PD2172F_EXMA`
- `ro.vivo.build.version.incremental`：CN `15.3.19.0.W10` → EX `15.3.19.0.W30`
- `ro.vivo.default.version`：CN `PD2171_A_15.3.19.0.W10.V000L1` → EX `PD2172F_EX_A_15.3.19.0.W30.V000L1`
- `ro.vivo.disable.vusbd`：CN `0` → EX `1`
- `ro.vivo.fist.os.version`：CN `13.0` → EX `3.0`
- `ro.vivo.nfc.function`：CN `11010100` → EX `11010000`
- `ro.vivo.os.build.display.id`：CN `OriginOS 5` → EX `Funtouch OS 15`
- `ro.vivo.product.release.model`：CN 空 → EX `2022`

### 实现与验证

- `profile.py`：`profile.json` 的 `components` 列表每项显式声明 `type`（`overlay` /
  `props` / `apk`）与 `name`，并带 `source`；`apk` 另有 `target`。`overlay` / `props`
  的 `source` 相对 profile 目录并禁止越界，`apk` 的 `source` 相对仓库根（也可绝对
  路径），`target` 必须留在 overrides 目录内。旧布局（顶层 domain 段、
  `overlay.resources` / `static` 包装、扁平 `props`、`properties` 分类嵌套）在加载
  时归一化为同一份 `components`。同一 `(type, name)` 重复会报错；同名不同类别允许。
- `props.py`：新增 `plan_component()` / `diff_component()`，按组件名动态生成
  `product/etc/init/gsi-adapt-<name>.rc`，不再由 profile 硬编码 `init_rc`（旧
  `init_rc` 仍作为覆盖兼容）。保留旧 `read_sections()` 归一化兼容。
- `apk.py`：替代原 IMS 专用模块，按组件声明的 `source` 与 `target` 复制 APK；包名由
  `aapt2 dump badging` 读取，落点 `<target>/<package>/<package>.apk`。`--ims-apk` 仍可
  覆盖 `apk.ims` 的来源路径。
- `cli.py`：所有构建统一为「按 `--domain` 选择组件 → 按 `type` 分派计划 → 写出」；
  `--domain` 支持组件类别（`overlay` / `props` / `apk`）或组件名（如 `ims` 同时选中
  `props.ims` 与 `apk.ims`）。构建后扫描 `product/etc/init/gsi-adapt-*.rc`，提示 profile
  之外的旧脚本（例如旧的 `gsi-adapt-props.rc`），不自动删除。
- `probe.py`：按 `components` 遍历，`--json` 输出按组件名索引的 `overlays` / `props`。
- profile 数据拆分：`overlay/power.json`、`overlay/display.json`、`overlay/fod.json`、
  `props/ims.json`、`props/camera.json`、`props/stock.json`；删除了单独的 `ims/` 目录，
  相机 `restore` 触发器保留在 `props.camera` 组件上。
- `README.md`：更新输出树、组件 schema、路径规则、`--domain` 语义与兼容说明。
- 单测：`python3 -m unittest discover -s tools/gsi-adapt/tests -v`，83 项通过。
- 构建：`gsi-adapt build --domain props` 生成 `gsi-adapt-ims.rc`（347 字节，3 条
  `setprop`）、`gsi-adapt-camera.rc`（2105 字节，33 条主 `setprop` + 1 条 restore
  触发器）与 `gsi-adapt-stock.rc`（16292 字节，334 条主 `setprop`）；`--domain ims`
  同时生成 `gsi-adapt-ims.rc` 与 `product/app/org.codeaurora.ims/org.codeaurora.ims.apk`
  （5687489 字节）；全组件 `--dry-run` 正常。`ro.build.oem.projects`、
  `ro.vivo.camera.watermark`、`ro.vivo.product.release.name` 等含空格值已正确加引号，
  排除项未进入产物。
- 完整构建：拆分前旧布局曾通过 `./dev/build-device.sh`（53 files / 6.4 GiB，
  `verify.sh --quiet` 输出 `Package OK (53 files)`）；拆分后完整构建由用户执行。
- 实机：组件化拆分后的构建已刷入设备；shell 可读属性值符合预期，不可读的 vendor
  属性见第三轮说明。

---

## 第三轮：组件化后实机只读检测与 profile 条目审查（2026-12-20）

状态：组件化重构已由用户完整构建并刷入设备（crDroid 13.1 GSI / Android 17，
PD2172F）；本轮只做只读 adb 检测，未改 profile 数据。

### overlay 与冲突

- 三个 overlay 均启用并解析到我们的包（`cmd overlay lookup --verbose`）：
  - power：`xml/power_profile` 最终来自我们的 power overlay；
    `dumpsys batterystats --power-profile` 展开 45 个键，值与 profile 一致
    （如 `audio=30`、`camera.avg=826`、`wifi.controller.tx=60`）。
    `/vendor/overlay/VivoFrameworksResRRO.apk`（`android.overlay.vrro`，manifest
    priority 1000）也映射 `xml/power_profile`，但 product 侧 overlay 仍胜出；不要只看
    manifest priority 判断胜负。
  - display：`config_screenBrightnessSettingMinimum=4`、backlight `[4,255]` 等来自
    我们的 display overlay。
  - fod：`config_udfps_sensor_props=[720,2500,127]` 来自我们的 fod overlay。
- 全量扫描启用 overlay 的 framework-res 映射，与我们的组件重叠的只有两处：
  - display 与 `me.phh.treble.overlay.misc.minimal_brightness`（priority 8002）都写
    `config_screenBrightnessSettingMinimum`；后者受
    `requiredSystemPropertyName=persist.sys.overlay.minimal_brightness` /
    `requiredSystemPropertyValue=true` 条件约束，当前属性为 `false`，未参与覆盖。
    若打开该开关，其 min=1 会覆盖我们的 4，与 backlight 首项 4 失配。
  - power 与 `android.overlay.vrro` 都写 `xml/power_profile`（product overlay 胜出）。
- IMS TeleService 侧：`me.phh.treble.overlay.cafims_telephony`（启用）写
  `config_ims_mmtel_package=org.codeaurora.ims`，与我们的 IMS APK 一致；
  hwims/sprdims/flossims/slsiims/mtkims/langsdorff_telephony 均禁用。
  `config_use_voip_mode_for_ims=false` 仅由 `com.langsdorff.overlay.ims` 提供，
  `me.phh.treble.overlay.cafims` 提供 VoLTE/WFC available=true，均与当前 IMS 状态一致。

### props 审查

- 370 条（ims 3、camera 33、stock 334）中 310 条 shell 可读且当前值等于目标值；
  60 条 vendor/bluetooth 等属性因 SELinux 对 shell 不可读。日志未见
  `Failed to set property`，也未发现针对我们 setprop 的 AVC 拒绝（只有 vendor 原脚本对
  `persist.vendor.camera.vivop3.support`、`persist.vendor.dpm.feature` 的拒绝）。
- Android 17 Bluetooth APEX（`/system/apex/com.android.bt.apex`）读取、且被 profile
  改为关闭的属性：
  - `bluetooth.profile.avrcp.controller.enabled=false`：关闭 AVRCP controller。
  - `bluetooth.profile.pbap.sim.enabled=false`：关闭 PBAP SIM。
  设备上其余 `bluetooth.profile.*` 为 true；建议删除这两条或改为 true 后做蓝牙实机验证。
- 调试/日志/测试类（GSI 上无收益，建议删除）：
  `persist.vendor.vivo.ssr.enable_ramdumps=2`、`persist.vendor.vivo.qmi.fw.log=1`、
  `persist.vendor.sensors.logger.enabled=1`、`persist.debug.coresight.config=stm-events`、
  `persist.vendor.bluetooth.haltest=true`、`persist.vivo.usbdbgd=1`、
  `ro.product.dmtklog=true`、`perist.vivo.gamecube.kpl.support=2`（key 拼写错误）。
- 潜在风险/待确认：
  - `persist.vendor.cne.feature=1`：CNE 进程（`/vendor/app/CneApp`，进程
    `.qtidataservices`）开机后崩溃一次（`IllegalArgumentException: NetworkCallback was
    not registered`），随后自动重启并稳定运行；疑似 Android 17 兼容问题，与本属性因果
    未证实。
  - `persist.cellbroadcast.roaming_plmn_supported=XXX`：占位/非法值；未见相关错误日志。
  - `ro.vivo.lte.voice.type=CSFB`：可能影响语音回落；IMS 已注册（VoLTE=true）但本轮未
    实际拨号。
  - `ro.media.recorder-max-base-layer-fps=60`：限制录屏 60fps，需要 120fps 录屏时应删除。
  - `arm64.memtag.process.system_server=off`：关闭 system_server MTE 加固，除非有稳定性
    需要否则建议删除。
  - `persist.vivo.phone.panel_max_nit=500` 与 display overlay 的 nits 上限 800 不同，
    但未发现 GSI 读取方（vivo framework 不在 GSI），暂按惰性处理。
  - `ro.hwui.*`、`ro.lmk.*`、`dalvik.vm.*`、`ro.build.artpp.*` 等原厂性能/内存/ART
    调优可能偏离 GSI 默认，当前无异常证据。
- 已确认有效、保留：相机 25 设备（`ro.vivo.os.version=6.0`、
  `persist.sys.phh.include_all_cameras=true` 及 restore；provider 完成注册后
  `dumpsys media.camera` 为 25/25/25，legacy/1-2 25 devices）；IMS 3 属性 + APK
  （ImsResolver 选中 `org.codeaurora.ims`，IMS APN CONNECTED）；WFD/data/telephony
  属性；display/fod/power overlay。
- 惰性/无害：NFC 相关属性（GSI 缺 NFC 服务与 feature XML，仅 HAL 运行）；大量
  vivo/OriginOS 前缀属性、占位 `unknow`、地区/构建身份属性、日志级别属性等。
- 注意：`dumpsys media.camera | head` 会因管道关闭触发相机 provider 的 SIGPIPE，
  init 会重启 provider，期间短暂只看到 5 个设备；避免这样截断，重启后恢复 25 个。

---

## 第四轮：profile 数据调整与属性归类（2026-12-20）

状态：已修改并完成构建、刷机与只读实机验证；`notes.md` 改动未提交。

### 调整内容

- 采纳国行独有的 4 个属性（写入 `props/stock.json`）：
  `persist.vivo.charging_power_max=120`、`persist.vivo.enable_equalizing_charge=1`、
  `persist.vivo.hdr.full_gamut=true`、`persist.vivo.panel.calibration=4`。
  其中 `persist.vivo.enable_equalizing_charge` 被 vendor `init.at.rc` 监听，会写
  `/sys/class/cms_class/switch_state` 与 `/sys/class/power_supply/cms/switch_state`。
- 删除 25 个调试/日志/占位属性：
  - 上轮已确认的 8 个：`persist.vendor.vivo.ssr.enable_ramdumps`、
    `persist.vendor.vivo.qmi.fw.log`、`persist.vendor.sensors.logger.enabled`、
    `persist.debug.coresight.config`、`persist.vendor.bluetooth.haltest`、
    `persist.vivo.usbdbgd`、`ro.product.dmtklog`、`perist.vivo.gamecube.kpl.support`。
  - 日志类：`log.tag.ModernMediaScanner`、`log.tag.SQLiteQueryBuilder`、
    `persist.log.ratelimit`、`persist.log.tag.QMI_FW`、`ro.logd.size.main`、
    `ro.logd.size.radio`、`ro.logd.size.system`、`debug.hwui.skia_atrace_enabled`、
    `debug.stability.layerLeak`、`debug.stability.offScreenLayerLeak`。
  - 占位/非法值：`persist.bluetooth.hwerr.code/occur/state`、`persist.bluetooth.name`、
    `persist.vivo.bluetooth.turnon_by/package`（`unknow`）、
    `persist.cellbroadcast.roaming_plmn_supported`（`XXX`）。
- `bluetooth.profile.avrcp.controller.enabled` 与
  `bluetooth.profile.pbap.sim.enabled` 改为 `true`。
- `ro.media.recorder-max-base-layer-fps` 由 `60` 改为 `120`。
- 相机包名：`persist.camera.privapp.list`、`persist.vendor.camera.privapp.list`、
  `vendor.camera.aux.packagelist` 加入 `org.lineageos.aperture`（并补齐
  `com.android.camera` 到 vendor privapp 列表）；`vendor.camera.fullsize.packagelist`
  与 `vendor.camera.fullsize.extrapackagelist` 加入 `org.lineageos.aperture`、
  `org.codeaurora.snapcam`、`com.android.camera`。
- CN/EX 冲突复核后改 4 项为 CN 值：`persist.vendor.qcom.bluetooth.enable.swb`、
  `persist.vendor.qcom.bluetooth.enable.swbpm`、`persist.vivo.charge.version`（`1`→`3`）、
  `persist.sys.vivo.support.double.lra`（`0`→`1`）；其余 41 条保留 EX，其中
  `ro.vivo.fist.os.version=3.0` 由 vendor `init.kernel.post_boot.sh` 的 zram 分支读取，
  `ro.vivo.os.version=6.0` 为相机 HAL 必需。
- 保留 `arm64.memtag.process.system_server=off`；不添加
  `ro.com.google.lens.oem_camera_package`。
- 属性归类：将 `props/stock.json` 中 9 条 IMS 相关属性迁入 `props/ims.json`：
  `persist.vendor.ims.disableADBLogs`、`persist.vendor.ims.disableDebugLogs`、
  `persist.vendor.ims.disableIMSLogs`、`persist.vendor.ims.disableQXDMLogs`、
  `persist.vendor.ims.dropset_feature`、`persist.vendor.ims.playout_delay`、
  `persist.radio.vivo.support.ims_expire`、`persist.vendor.vivo.wfc.delay_wifi`、
  `ro.vivo.lte.voice.type`。`stock.json` 中无相机相关属性。
- 归类后数量：`ims` 12、`camera` 33（含 1 条 restore 触发器）、`stock` 304，总计 349。
- 未添加原厂属性复核：剩余 36 条排除项与 13 条空值均无需补入；36 条为 GSI 身份 3、
  强制软渲染 1、缺失依赖/栈冲突 5、缺失音频资源 9、Google/预装/追踪 18。
- CNE 进程：`/vendor/app/CneApp`（`com.qualcomm.qti.cne`）运行在
  `com.qualcomm.qti.qtidataservices` 共享进程，配合 vendor `libcne.so`、`cnd`、
  `libwqe.so`、DPM 做网络连接管理；`persist.vendor.cne.feature=1` 暂保留。

### 实机验证（2026-12-20）

- 构建产物：`PD2172F_EX_A_15.3.19.0.W30.V000L1-crdroid-13.1-gsi-gapps-fastboot`
  （53 文件，6.3 GiB）；overrides 生成 `gsi-adapt-ims.rc`（783 字节）、
  `gsi-adapt-camera.rc`（2323 字节，33 条主 setprop + 1 条 restore）、
  `gsi-adapt-stock.rc`（14900 字节）。设备 `/system/product/etc/init/` 下三个文件均存在。
- profile 349 条中 shell 可读 295 条，0 条值不符；其余 54 条为 vendor/bluetooth 等
  shell 不可读。日志无 `Failed to set property`，无 `avc:.*setprop`。
- 关键值确认：4 个国行属性分别为 `120` / `1` / `true` / `4`；
  `bluetooth.profile.avrcp.controller.enabled=true`、`pbap.sim.enabled=true`；
  `ro.media.recorder-max-base-layer-fps=120`；`persist.vivo.charge.version=3`；
  `persist.sys.vivo.support.double.lra=1`；相机包名列表与预期一致。
- `persist.vivo.enable_equalizing_charge=1` 下 vendor `init.at.rc` 监听并写
  `/sys/class/cms_class/switch_state` 与 `/sys/class/power_supply/cms/switch_state`。
- power overlay 仍生效（`battery.capacity=4700`、`cpu.idle=9.66`）。
- 相机：本轮开机后 `dumpsys media.camera` 为 5/5/5（Device 0..4，全部为真实相机：
  0=主摄、1=前摄、2=逻辑多摄、3=超广角、4=长焦），`org.lineageos.aperture` 与
  `org.codeaurora.snapcam` 可正常连接 device 0/3/4；`legacy/1-1` 报 0 devices。
  provider 自身 `internal/2-0 (v2.5)` 只报 5 devices，5..24 的 DummySensor 本轮未出现。
  静态分析：`libvivochihook.so::VivoGetNumCameras` 仅在 `ro.vivo.os.version` 缺省
  （`default`）时强制返回 2，否则透传实际数量；`com.qti.chi.override.so` 内置
  `DummySensor0..19` 静态表，未发现本轮 profile 改动与 5/25 差异的直接关联。
  所有真实相机均可用，DummySensor 无实际功能，未继续深挖；如需恢复 25 台显示，
  可另行排查 provider 启动时序/CHI 配置加载。
- 用 `su -c getprop` 复查全部 349 条（此前 54 条 shell 不可读属性已全部可读）：
  347 条存在且 0 条值不符；2 条缺失：
  `vendor.camera.aux.packagelist`（目标值 103 字节）与
  `vendor.camera.fullsize.packagelist`（目标值 152 字节）。
  原因：`init` 的 `setprop` 限制属性值不超过 91 字节（含 NUL 共 92 字节，
  反汇编 `/system/bin/init` 确认 `cmp x9, #0x5c` 后 `b.lo` 放行），超长时静默失败。
  已缩短两条列表以满足上限并保留三个目标相机包：
  - `vendor.camera.aux.packagelist`（81 字节）：
    `org.codeaurora.snapcam,com.android.camera,org.lineageos.aperture,com.vivo.bsptest`
    （去掉 `com.iqoo.engineermode`）。
  - `vendor.camera.fullsize.packagelist`（86 字节）：
    `com.antutu.ABenchMark,org.lineageos.aperture,org.codeaurora.snapcam,com.android.camera`
    （仅保留 `com.antutu.ABenchMark`，去掉另外三个跑分应用）。
  - `vendor.camera.fullsize.extrapackagelist` 保持 85 字节不变。
  `gsi_adapt/props.py` 新增 91 字节值长度校验与单测，`gsi-adapt/README.md` 同步说明。
- 重新构建并刷入后，用 `su -c getprop` 复验：349 条全部存在、0 条值不符；设备上
  `gsi-adapt-camera.rc` 中两条 packagelist 已是缩短后的值，日志无 setprop 失败或 AVC。

---

## 2026-12-29：移除 restore，开机预置 TrebleApp 多摄偏好

日期：2026-12-29 00:39

### 现象与根因

- 现象：Treble Settings UI 的 “Expose Aux cameras” 未默认勾选；关闭时系统相机出现大量重复后置镜头（0.7/1/2.4 重复），开启后只有正常 3 个。
- UI 勾选状态来自 TrebleApp SharedPreferences 的 `key_misc_multi_camera`，init 只写属性无法改变 UI；偏好文件为 `/data/data/me.phh.treble.app/shared_prefs/me.phh.treble.app_preferences.xml`。
- 关闭时 `include_all_cameras=false`，但 init 写入的 `vendor.camera.aux.packagelist` 仍在，辅助摄像头被逐个暴露；开启时 `include_all_cameras=true`，TrebleApp 尝试把 aux packagelist 设为 `nothing`，系统相机走逻辑多摄。
- TrebleApp `EntryService` 由 `BOOT_COMPLETED` 广播启动（`Starter` 进程在广播后约 5–7s 启动）；`Misc.startup` 重放 `key_misc_multi_camera`，`spListener` 写 `persist.sys.phh.include_all_cameras`，value=true 时尝试把 `vendor.camera.aux.packagelist` / `camera.aux.packagelist` 设为 `nothing` 并 `ctl.restart` cameraserver/provider。`system_app` 写 vendor 属性会被 SELinux 拒绝，但 `camera.aux.packagelist=nothing` 生效。

### 方案与实现

- 去掉 `props.camera` 的 `restore` 触发器（不再强拉属性）。
- 在 `sys.boot_completed=1`（早于 `BOOT_COMPLETED` 广播触发的 TrebleApp Starter）由 init exec 执行脚本预置偏好：仅当偏好文件缺失或缺少 `key_misc_multi_camera` 时写入 `true`，已有值保持不变（尊重用户手动关闭）；owner/mode/SELinux 标签对齐 `1000:1000`、`0660`、`system_app_data_file`。
- TrebleApp 启动后读到 `true`，自己设置属性并保持 UI 勾选，系统相机走逻辑多摄。
- 脚本随 `props.camera` 组件通过新增的可选 `scripts` 映射发布到 overrides（`product/bin/gsi-adapt-camera-prefs.sh`，0755），随 `--domain props`/`--domain camera` 一起构建。
- 代码：
  - `tools/gsi-adapt/gsi_adapt/props.py`：`plan_component()` 支持 `scripts` 输出（路径、0755 mode）。
  - `tools/gsi-adapt/gsi_adapt/profile.py`：`props` 组件支持可选 `scripts` 映射（overrides 内目标路径 -> profile 内脚本路径），校验路径不越出 profile/overrides，拒绝重复输出路径；兼容旧布局。
  - `tools/gsi-adapt/gsi_adapt/patch.py`、`gsi_adapt/cli.py`：写入文件时支持指定权限位（脚本 0755）。
  - `tools/gsi-adapt/profiles/pd2172f-a16-crdroid/profile.json`：`props.camera` 移除 `restore`，新增 `boot_completed` 调用 `/product/bin/gsi-adapt-camera-prefs.sh` 与 `scripts` 映射。
  - 新增 `tools/gsi-adapt/profiles/pd2172f-a16-crdroid/scripts/camera-prefs.sh`；更新 `tools/gsi-adapt/README.md` 与 `tools/gsi-adapt/tests/test_gsi_adapt.py`。
- 设备事实：`/product` 是指向 `/system/product` 的符号链接，system 分区为只读 EROFS，不能直接 remount 写入；偏好文件 owner `1000:1000`（system:system）、mode 0660、SELinux `u:object_r:system_app_data_file:s0`，`shared_prefs` 目录 owner `1000:1000`、mode 0771、同一标签；`phhsu_daemon` 为 permissive 域（dmesg 中 `permissive=1`），可读/写 app 私有目录，可执行 `system_file` 与 `shell_exec`，`chown`/`chmod`/`chcon` 可用；`/product/bin` 为 `system_file` 0751。

### 验证记录

- 单测：`python3 -m unittest discover -s tools/gsi-adapt/tests` 98 项通过。
- 构建：`build --domain props` 生成：
  - `product/etc/init/gsi-adapt-camera.rc`：2237 字节，sha256 `14f1b62d7160b9a38a29b113c3997d6f7a90bd37953dc14c90ca16bb66759726`。
  - `product/bin/gsi-adapt-camera-prefs.sh`：1129 字节，mode 0755，sha256 `0d40c490889599eeaf811808f0522b15edd2a7d4ed63f91863095a903ba719a1`。
- 本地脚本测试：缺键插入、已有 false 保留、文件缺失新建三种情况输出均正确。
- 设备侧临时 KernelSU 模块验证：
  - 模块挂载新 rc/脚本后重启，发现 KernelSU 临时模块挂载发生在 init 解析 rc 之后，开机仍执行旧 rc（日志触发旧 `camera.rc:40` 的 restore），新 `boot_completed` exec 未在开机触发；已向用户说明并取得同意接受当前验证、跳过设备侧开机触发复现。
  - 手动以 `u:r:phhsu_daemon:s0` 执行新脚本：缺失键被补为 `true`，owner 1000:1000、0660、`system_app_data_file` 正确。
  - 重启后 TrebleApp 读到偏好 `true`，日志显示设置 `include_all_cameras=true` 与 `camera.aux.packagelist=nothing`，`dumpsys media.camera` 为 5 个设备；`vendor.camera.aux.packagelist` 仍为原厂列表（`system_app` 写入被 SELinux 拒绝）。
  - 清理：删除临时模块与暂存目录，恢复偏好备份（`key_misc_multi_camera=false`），重启后确认旧 rc（2235 字节）、偏好 false，设备回到验证前状态（25 个设备）。

### 结论与回滚

- 下次刷入包含新 overrides 的镜像后，开机 `sys.boot_completed=1` 会执行 `props.camera` 的 exec；可通过 Treble Settings “Expose Aux cameras” 勾选状态、`persist.sys.phh.include_all_cameras=true`、`camera.aux.packagelist=nothing` 与 `dumpsys media.camera` 设备数确认。
- 回滚：从 profile 删除 `props.camera` 的 `scripts`/`boot_completed` 或整个组件后重新构建 overrides。

## 2026-12-29 后续：偏好预置脚本泛化

日期：2026-12-29 16:02

- `scripts/camera-prefs.sh` 已泛化为 `scripts/treble-pref.sh`，并改为每次开机按 profile 覆盖 `key_misc_multi_camera`；同一脚本同时同步 blur 与 IMS 偏好，详见 [PD2172F Treble Settings UI 与属性一致性](#pd2172f-treble-settings-ui-与属性一致性blur--ims--camera)。

---

## PD2172F Treble Settings UI 与属性一致性（blur / IMS / camera）

日期：2026-12-29 16:02

### 目标

- 让 gsi-adapt profile 中设置的属性在 TrebleApp（me.phh.treble.app）设置 UI 中体现为对应设置项状态。
- 覆盖 blur（`persist.sys.phh.sf.background_blur=disabled` -> `key_display_sf_blur_algorithm`）与 IMS（`persist.dbg.*=1` -> `key_ims_force_enable_setting`）。
- 排查仓库中其他模块/profile 属性是否存在类似“属性已设但 Treble Settings UI 状态不一致”的现象，记录结论并处理可合理纳入的项。
- 保留既有行为；按需构建/单测/实机验证（写设备前需用户同意）。

### 已知事实

- 设备：iQOO 9 Pro（PD2172F），crDroid 13.1 / Android 17 GSI；TrebleApp 安装于 `/system/priv-app/TrebleApp/TrebleApp.apk`，versionCode `1795155009`。
- 设备 `/product` 指向 `/system/product`（只读 EROFS），临时验证需 KernelSU 模块挂载；模块挂载晚于 init 解析 rc，开机新 rc 触发器无法通过临时模块触发，但手动执行脚本/handler 可验证。
- TrebleApp 偏好：`/data/data/me.phh.treble.app/shared_prefs/me.phh.treble.app_preferences.xml`，owner `1000:1000`（system:system）、mode `0660`、selinux `u:object_r:system_app_data_file:s0`；`shared_prefs` 目录 owner `1000:1000`、mode `0771`、同一标签。
- camera 方案（前一阶段）：`sys.boot_completed=1` 早于 `BOOT_COMPLETED` 触发的 TrebleApp Starter；`props.camera` 挂 `scripts/camera-prefs.sh`，仅缺失时补 `key_misc_multi_camera=true`；页面已有 `false` 时不会纠正。
- blur：TrebleApp `Misc.startup` 不重放 blur 偏好；`Misc.spListener` 仅在偏好变化时写 `persist.sys.phh.sf.background_blur`（缺省 `kawase`）。当前设备偏好 `key_display_sf_blur_algorithm=kawase`，属性 `persist.sys.phh.sf.background_blur=disabled`。
- IMS：TrebleApp `Ims.startup` 只重放 `key_ims_request_network`，不重放 `key_ims_force_enable_setting`；后者变化时写三个 `persist.dbg.*`（`1`/`0`）。当前设备偏好 `key_ims_force_enable_setting=false`，属性三个 `persist.dbg.*=1`。
- 当前设备偏好 `key_ims_request_network=false`、`key_misc_multi_camera=false`。
- 工具：设备 TrebleApp APK、`dexdump` 反汇编产物与导出偏好存放在任务临时目录；参考源码克隆在 `.agents/references/treble_app`（旧版本，仅辅助，以设备 dex 为准）。
- KernelSU `su` 支持 `-Z` 指定 SELinux context；`u:r:phhsu_daemon:s0` 为 permissive 域，可执行 `sh` 并写入 app 私有目录，配合 `chown`/`chmod`/`chcon` 保持文件元数据。

### 全量审计结论（profile 属性 vs TrebleApp 偏好，2026-12-29）

方法：从设备版本 TrebleApp `dexdump` 输出提取全部 `const-string` 字符串，与 profile 四个 props 文件的键交集；并核对 TrebleApp 偏好/启动重放与模块侧写入的属性、Settings 键。

- profile 属性中出现在安装版 TrebleApp 代码字符串里的只有：
  - `persist.dbg.allow_ims_off` / `persist.dbg.volte_avail_ovr` / `persist.dbg.wfc_avail_ovr` -> `key_ims_force_enable_setting`（`Ims.spListener` 写 `1`/`0`；`Ims.startup` 不重放）。
  - `persist.sys.phh.include_all_cameras` -> `key_misc_multi_camera`（`Misc.spListener` 写 `true`/`false`；`Misc.startup` 会重放；value=true 时还会写 `vendor.camera.aux.packagelist` / `camera.aux.packagelist` 并重启相机服务）。
  - `persist.sys.phh.sf.background_blur` -> `key_display_sf_blur_algorithm`（`Misc.spListener` 缺省 `kawase`；`Misc.startup` 不重放）。blur ListPreference 可选值：`disabled/gaussian/kawase/kawase2/kawase2_fix_aliasing`。
  - `vendor.camera.aux.packagelist` 仅被 TrebleApp 写入，不是由偏好映射的 profile 属性；profile 提供原厂列表供关闭 multi-camera 时回填。
- `persist.sys.phh.ims.caf/aosp/...` 由 `QtiAudio.startup` 按已安装 IMS 包探测写入，不是 profile 属性，也无对应偏好项；当前值 `caf=true`/`aosp=false` 与设备安装的 CAF IMS 一致。
- profile `stock.json` 其余属性、overlay 资源、Xposed/KernelSU 模块（ShadeFix 用自有 `persist.sys.shadefix.max_blur_px`，display-color/udfps 用 Settings/内核节点，battery/brightness/doze 为 Xposed hook）未发现其他 TrebleApp 偏好映射。
- 当前设备偏好/属性不一致项共 3 个：blur（`kawase` vs `disabled`）、IMS force-enable（`false` vs `1`）、multi-camera（`false` vs `true`）。其余已有偏好与对应属性一致或未由 profile 设置。
- TrebleApp 资源混淆对应：`res/a8.xml`=pref_ims，`res/wy.xml`=pref_misc（含 “Blur Mecanism”）；对应 UI 文案：`Expose Aux cameras`、`Blur Mecanism`、`Force the presence of 4G Calling setting`。

### 方案决定

- 三个偏好均由 profile 对应 props 组件在 `sys.boot_completed=1` 时同步为 profile 值；不再“仅缺失时补”：profile 的 init rc 每次开机都会重设属性，若偏好保留旧值，UI 就会长期与生效属性矛盾。
- 预置语义为 profile 权威覆盖：每次开机把三个键写成 profile 值（已有值如 `kawase`/`false` 也会被改正）。用户在 TrebleApp UI 手动修改当次会话可能生效，但下次开机会被 profile 属性与偏好同步重置；要长期改需改 profile。
- 复用 `scripts` + `boot_completed` 机制：新增一个通用脚本源 `scripts/treble-pref.sh`（`<boolean|string> <key> <value>`），三个 props 组件各自安装一份（`product/bin/gsi-adapt-{camera,blur,ims}-prefs.sh`）并传自己的键值，组件可单独 `--domain` 构建、互不依赖。
- blur 保留 `restore`（防 TrebleApp 把属性写回启用算法）与 `phh-prop-handler.sh` 的 `boot_completed`；IMS 仍不配 `restore`；camera 仍不使用 `restore`。

### 实现内容

- `tools/gsi-adapt/profiles/pd2172f-a16-crdroid/scripts/treble-pref.sh`（由 `camera-prefs.sh` 泛化改名）：
  - 参数校验：`$1` 必须是 `boolean` 或 `string`，`$2`/`$3` 非空；非法参数返回 1。
  - 已有偏好文件且包含 `</map>` 时：用 `grep -v` 删除同名旧节点，追加新节点到 `</map>` 前；保留其他所有偏好键与原始文件头。
  - 偏好文件不存在时创建 `shared_prefs` 目录与标准 XML 骨架；文件存在但缺少 `</map>` 时不改动并返回 0。
  - 写入临时文件后设置 owner `1000:1000`、目录 `0771`、文件 `0660`、SELinux `u:object_r:system_app_data_file:s0`，最后 `mv` 原子替换；重复执行幂等。
- `tools/gsi-adapt/profiles/pd2172f-a16-crdroid/profile.json`：
  - `props.ims`：`boot_completed` 调用 `/product/bin/gsi-adapt-ims-prefs.sh boolean key_ims_force_enable_setting true`，`scripts` 映射 `product/bin/gsi-adapt-ims-prefs.sh` -> `scripts/treble-pref.sh`。
  - `props.camera`：`boot_completed` 参数补充为 `boolean key_misc_multi_camera true`，`scripts` 映射同源脚本到 `product/bin/gsi-adapt-camera-prefs.sh`。
  - `props.blur`：原有 `phh-prop-handler.sh` 之后追加 `boot_completed` 调用 `/product/bin/gsi-adapt-blur-prefs.sh string key_display_sf_blur_algorithm disabled`；新增 `scripts` 映射到 `product/bin/gsi-adapt-blur-prefs.sh`；保留 `restore` 4 个启用算法值。
- `tools/gsi-adapt/README.md`：更新产物树、profile 示例与 `scripts` 说明；新增属性-TrebleApp 偏好-UI 设置项对照表，说明覆盖语义、blur/IMS 启动不重放、camera 偏好为 true 时 TrebleApp 的行为与回滚方式。
- `tools/gsi-adapt/tests/test_gsi_adapt.py`：更新 profile 组件断言（三个组件的 `boot_completed` 参数与 `scripts` 映射）与 `build --domain props` 产物断言（三份脚本存在、可执行、含通用用法，rc 的 boot_completed 调用参数完整）。
- 其他已归档开发记录：`docs/notes/camera-aux/notes.md` 末尾追加一行指向本文，说明 `scripts/camera-prefs.sh` 已泛化并改为覆盖语义。

### 验证记录

- 单测：`python3 -m unittest discover -s tools/gsi-adapt/tests`，98 项全部通过。
- 本地构建：`build --profile pd2172f-a16-crdroid --device-props build/input/gsi-adapt/props-pd2172f-a17.txt --domain props`：
  - `product/bin/gsi-adapt-{ims,camera,blur}-prefs.sh`：各 1420 字节，mode 0755，sha256 `011f5d0d23e993a7fe67b8c4192c32e7436d603e1ee8a90d4bb1096ef2b56d2c`。
  - `product/etc/init/gsi-adapt-ims.rc`：932 字节，sha256 `eba0ee488231c344e06b0ebd1163b79f4d136de807a3d34958c8677a43b4708d`。
  - `product/etc/init/gsi-adapt-camera.rc`：2272 字节，sha256 `afc1af90bbcc842515e0058818357a5e9186b7468b9afeff3a789e3e4f120fe8`。
  - `product/etc/init/gsi-adapt-blur.rc`：1000 字节，sha256 `bd21a74fe8169fe8393ca635c578e3c01b517cdee315191526900afae2254caa`。
  - `product/etc/init/gsi-adapt-stock.rc`：14900 字节，sha256 `a95d0cc05ffc68fb23ae7ad6d749f4f1ba578271e644e465e60a536b1ff10ab1`。
- 本地脚本模拟（`sh`）：
  - 已有旧值（`kawase`/`false`）被替换为目标值，`key_other`/`key_keep` 等其他键保留且无重复节点；输出为合法 XML。
  - 整个偏好文件缺失时创建 `shared_prefs` 与合法 XML；非法参数（未知类型、缺少参数）返回非零。
- 设备侧验证（用户同意后执行，临时文件用毕清理）：
  - 验证前备份偏好文件，sha256 `3deaa4172c241c2ab0cd23578f3c9a587dac563d4cfb4bb4ad26b13799a4475c`；三个键为 `key_display_sf_blur_algorithm=kawase`、`key_ims_force_enable_setting=false`、`key_misc_multi_camera=false`；属性为 `background_blur=disabled`、三个 `persist.dbg.*=1`、`include_all_cameras=true`。
  - 将构建产物脚本复制到设备临时目录，以 `su -Z u:r:phhsu_daemon:s0` 依次执行三次（blur string disabled、IMS boolean true、multi-camera boolean true）：偏好文件保持有效 XML、72 个键，仅目标三键值变化；文件 owner `1000:1000`、mode `0660`、标签 `system_app_data_file` 保持不变。再次执行同一键后仍为 72 个唯一键，幂等。
  - `am force-stop` 后启动 `me.phh.treble.app/.SettingsActivity`，`uiautomator dump` 结果：
    - Misc features：“Expose Aux cameras” 的 `android:id/switch_widget` 为 `checked=true`。
    - Misc features：“Blur Mecanism” 弹窗中 “Disabled” 选中（`CheckedTextView checked=true`），其余四项未选中。
    - IMS features：“Force the presence of 4G Calling setting” 的 `android:id/switch_widget` 为 `checked=true`。
  - 启动后属性保持 `include_all_cameras=true`、`background_blur=disabled`、三个 `persist.dbg.*=1`；`camera.aux.packagelist=nothing`，`vendor.camera.aux.packagelist` 仍为原厂列表。
  - 清理与恢复：停止 TrebleApp，写回偏好备份（sha256 与备份一致、元数据正确），删除设备临时目录；重启设备后确认偏好三键恢复为 `kawase`/`false`/`false`、sha256 与备份一致，属性与 Settings 回到验证前状态（`include_all_cameras=true`、`background_blur=disabled`、三个 `persist.dbg.*=1`、`vendor.camera.aux.packagelist` 原厂列表、`camera.aux.packagelist` 为空、`disable_window_blurs=0`）。

### 限制与注意

- 临时 KernelSU 模块挂载晚于 init 解析 rc，无法用临时模块触发新 rc 的 `boot_completed` exec；开机触发链路由生成的 rc 内容、init `exec` 调用格式以及以 `u:r:phhsu_daemon:s0` 手动执行脚本验证，刷入包含新 overrides 的镜像后生效。
- 设备当前仍运行旧 overrides，`disable_window_blurs=0`；新 overrides 中 `props.blur` 的 `boot_completed` handler 会在开机后设置 `disable_window_blurs=1`。
- `props.blur` 的 `restore` 会把用户通过 UI 选择的启用算法立即拉回 `disabled`；IMS/相机没有 `restore`，但下次开机偏好与属性仍会被 profile 覆盖。
- `props` 组件独立构建：`--domain props` 会写出全部三份偏好脚本；`--domain camera`/`--domain blur` 等按组件构建时只写对应组件脚本与 rc。

### 结论与回滚

- 结论：profile 中与 Treble Settings UI 相关的属性只有 blur、IMS force-enable、multi-camera 三组；通过 `boot_completed` 同步偏好后，UI 三项状态与 profile 属性一致。其余 profile 属性与模块不涉及 TrebleApp 偏好。
- 提交内容：`profile.json`、`scripts/treble-pref.sh`（替代 `camera-prefs.sh`）、`tools/gsi-adapt/README.md`、`tests/test_gsi_adapt.py`、本记录与开发记录索引；同一任务合并为一个提交。
- 回滚：从 profile 删除对应组件的 `scripts`/`boot_completed` 条目（或整个组件）后重新构建 overrides；设备侧可用验证前备份的偏好文件恢复，重启后回到旧的初始状态。
