# gsi-adapt 的 IMS 预设（ims domain）

> 本文为本地开发记录，设备序列号与本机绝对路径不写入正文。

日期：2026-12-08
状态：实现、单测与产物构建完成；实机刷入验证未做（设备 `/system` 只读、内核不支持
overlay，无法在不刷机的前提下验证 init 通道）。

目标目录：`tools/gsi-adapt/`

## 1. 目标

让 `ota2fastboot --overrides` 的产物刷完就能打电话、发短信、用 4G，不必再进
TrebleApp 手动勾选。原始设想的三项：

1. 安装 Qualcomm IMS APK（`org.codeaurora.ims`）。
2. 开 TrebleApp 的 “Request IMS network”。
3. 开 TrebleApp 的 “Force the presence of 4G Calling setting”。

## 2. 设备事实（crDroid 13.1 / Android 17 / SDK 37）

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

## 3. 属性通道的选择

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

## 4. “Request IMS network” 不预设

它是 TrebleApp 的 SharedPreferences 布尔值（`key_ims_request_network`），不是属性，
构建期只能改 XML，而 `/data/data/.../shared_prefs` 属于用户数据，overrides 碰不到。

已实测：IMS PDN 由 telephony 自己建。`DataNetworkController` 的
`mImsDataNetworkState` 由带 IMS 能力的 `DataNetwork` 驱动，`ApnIms` 自行
`addCapability(4)`；`dumpsys connectivity` 里 `me.phh.treble.app` 的
REQUEST 212 只是额外监听者，不是 PDN 的前提。因此该开关非必需。

“Use the AOSP IMS stack” 与 CAF 栈二选一：打开后 `ImsStack`（
`/system/system_ext/priv-app/ImsStack`）接管，`--ims-apk` 装的 CAF 栈不再使用。

## 5. 实现

- 新模块 `gsi_adapt/ims.py`：读 APK 包名（`aapt2 dump badging`）、校验属性名与值、
  生成 rc、给出 changes 与警告。
- `patch.py` 增加 `write_bytes()`，`write_overrides()` 改为薄封装。
- `cli.py`：`--domain` 增加 `ims`；`--ims-apk`；`--framework-res` 改为按需
  （只构建 ims 时不需要）；构建循环支持一个 domain 多文件输出；report/json 增加
  `outputs` 列表。
- profile 增加 `ims` 段：`apk_dir`、`init_rc`、`properties`。
- profile 的 `gsi` 段补上 17 / 37 / 13.，因为 A17 已验证可用。

后续同一轮里又把 `power_profile` 与 `display` 合并成单个 overlay APK：两者改的都是
`framework-res` 资源，拆成两个静态 overlay 会在同一个 target 上叠优先级，启用/停用
也要分别处理。现在 profile 顶层只有一个 `overlay` 段（包名 + 优先级），两个资源段只
保留数据；`--domain power|display|overlay` 都构建同一个包，仅为兼容旧命令保留。
没有顶层 `overlay` 段的旧 profile 仍可用：取第一个资源段的包名。

产物：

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

## 6. 验证

已做：

- `python3 -m unittest discover -s tools/gsi-adapt/tests`：43 项通过。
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

## 7. 风险

- rc 落在 `product/etc/init`，由 `init` 解析。若某 GSI 不解析该目录，属性不会生效；
  此时 `getprop` 会显示缺失，属于易诊断的失败。
- 装到 `product/app` 依赖 GSI 的 `doesSignatureMatchPHH`。换到没有该补丁的 GSI 时，
  该包拿不到特权，需要把 profile 的 `apk_dir` 改成 `product/priv-app`。
- APK 由用户通过 `--ims-apk` 提供，不进仓库；来源与签名需自行确认。
- `persist.dbg.*` 是调试开关，覆盖了运营商对 VoLTE/WFC 能力的判断；IMS 注册失败时
  设置里仍可能显示开关，需以 `dumpsys telephony.registry` 的实际注册状态为准。
