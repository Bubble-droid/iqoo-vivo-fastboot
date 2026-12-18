# 原厂系统分区属性对比与 gsi-adapt 适配

日期：2026-12-19
状态：已完成；静态分析、单测、构建与实机验证均通过。

## 目标

对比国行 `PD2171_A_15.3.19.0.W10`、国际版 `PD2172F_EX_A_15.3.19.0.W30` 原厂固件与
crDroid 13.1 GSI（Android 17）的 `system` / `system_ext` / `product` 属性，找出原厂
存在而 GSI 缺失、补上后能实际生效并带来收益的属性，集成进 `gsi-adapt` profile，
并用 `ota2fastboot` 构建链路验证。

## 差异统计

- 原厂系统分区相对 GSI 多出 341 个 key，其中 317 个在运行时也不存在。
- 运行时对比使用 root `getprop`；普通 shell 缺少许多 vendor 属性的 SELinux 读取权限。
- 运行时已经存在的属性不重复添加，例如 `ro.sf.lcd_density=440`、
  `ro.opengles.version=196610`、`ro.com.google.gmsversion=17_202606`、
  `debug.sf.enable_hwc_vds=1`、`debug.sf.latch_unsignaled=1`、`audio.deep_buffer.media=true`、
  `ro.vendor.vivo.product.*` 别名、`persist.vendor.vivo.nfc.chip.type=SN110` 等。

## 采用的属性

三个属性国行与国际版原厂一致设置，均有明确读取路径：

| 属性 | 值 | 生效机制与收益 |
| --- | --- | --- |
| `persist.debug.wfd.enable` | `1` | GSI `framework-res` 的 `config_enableWifiDisplay=false`；`DisplayManagerService.registerWifiDisplayAdapterLocked()` 用 `getInt("persist.debug.wfd.enable", -1) == 1` 绕过资源值并注册 WifiDisplayAdapter。设备具备 WFD R2，运行 `wfdhdcphalservice`、`wifidisplayhalservice`、`wfdvndservice`，vendor 有 WFD 库。 |
| `persist.vendor.data.mode` | `concurrent` | vendor `init.class_main.sh` 在 `vold.decrypt=trigger_restart_framework` 时启动，晚于 `load_persist_props_action`；仅 `concurrent` / `tethered` 分支会启动 `vendor.dataqti`（`qti`）与 `vendor.dataadpl`（`adpl`）。`dataqti.rc` / `dataadpl.rc` 中两个服务默认 `disabled`。 |
| `ro.telephony.default_network` | `33,33` | GSI `RILConstants` 读取 `TelephonyProperties.default_network()` 首项，缺失时回退 0；原厂注释说明用于 8+8 DSDS 的 `NR_LTE_TDSCDMA_CDMA_EVDO_GSM_WCDMA`。GSI `vndk.rc` 已有 `persist.sys.phh.force_display_5g=1` 到 `33,33` 的映射，但该开关默认 0。 |

### 实现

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

## 未采用的候选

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

## 验证

### 静态与单测

- 62 项单测通过：`python3 -m unittest discover -s tools/gsi-adapt/tests -v`。
- `gsi-adapt build --domain props` 生成 `gsi-adapt-props.rc`，内容包含：
  `ro.vivo.os.version 6.0`、`persist.sys.phh.include_all_cameras true`、
  `persist.debug.wfd.enable 1`、`persist.vendor.data.mode concurrent`、
  `ro.telephony.default_network 33,33`，以及相机 restore 触发器。
- `dev/build-device.sh` 完整构建通过；`verify.sh --quiet` 输出 `Package OK (53 files)`。

### 实机（国际版 vendor + crDroid 13.1 GSI / Android 17）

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

## 相关配置与备注

- 修改文件：`tools/gsi-adapt/profiles/pd2172f-a16-crdroid/profile.json`、
  `tools/gsi-adapt/gsi_adapt/props.py`（未改，复用既有 `props` 域）、
  `tools/gsi-adapt/README.md`、`tools/gsi-adapt/tests/test_gsi_adapt.py`。
- 旧构建使用 `product/etc/init/gsi-adapt-camera.rc`；新构建只保留
  `gsi-adapt-props.rc`，相机属性与 restore 触发器已迁移。
- 回滚：从 profile 的 `props.properties` 删除对应属性并重新构建。
