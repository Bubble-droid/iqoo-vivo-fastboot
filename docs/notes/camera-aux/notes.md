# PD2172F GSI 后置三摄与原厂属性适配（gsi-adapt props）

日期：2026-12-18
状态：已完成；静态属性方案已构建、刷入并实机验证，restore 触发器实测通过。

## 目标

在 PD2172F 的 crDroid 13.1 GSI（Android 17）上，让原厂后置主摄、超广角、长焦三颗
摄像头都能被第三方相机应用（AGC，包名 `org.codeaurora.snapcam`）调用，并让系统侧
属性在重启后保持生效。

## 根因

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

## 方案与实现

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

### IMS 属性为何不依赖 restore

`persist.dbg.volte_avail_ovr`、`persist.dbg.wfc_avail_ovr`、
`persist.dbg.allow_ims_off` 由既有 `gsi-adapt-ims.rc` 在开机时写为 `1`。反汇编
TrebleApp 确认：

- `Ims.startup` 注册监听后只重放 `ImsSettings.getRequestNetwork()` 键，不重放
  `getForceEnableSettings()`；
- 三个属性只在 `Ims.spListener$lambda$0` 中、且变化的偏好键等于
  `getForceEnableSettings()` 时按开关写 `1/0`（用户手动切换时）。

因此开机不会被 TrebleApp 覆盖，无需 `restore`；加了反而会在用户关掉开关后立刻
把属性改回 `1`，与界面状态不一致，也不符合“静态强制”之外的场景。

### restore 触发器行为

- TrebleApp 只在 SharedPreferences 偏好变化/开机重放时写一次属性并调用
  `ctl.restart`；它不监听 SystemProperties，不会因为 init 把值改回 `true` 而再次
  写回 `false`。
- init `on property:...=false` 只在值变为 `false` 时触发一次；写入 `true` 后条件
  不再匹配，不会重入。若开机时持久属性为 `false`，`load_persist_props_action`
  与触发器可能各写一次 `true`，幂等。
- `cameraserver` 的 `getCameraIdList` 每次调用都读取属性，不缓存。
- 注意 `restore` 是强制覆盖语义：用户在 TrebleApp 把 multi-camera 关掉时，偏好会
  显示关闭，但 init 会立即把属性恢复为 `true`，界面与实际不一致（单次，无抖动）。

## 实机验证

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

## 相关配置与备注

- 当前设备安装的 AGC 为用户自行更新的 `9.2.113.585804376.14`
  （versionCode 67152686，AGC 9.2）；此前已验证 8.8 V12.0（包名相同），两者不
  同时安装。AGC 9.2 的专用配置仍需后续按需单独评估。
- 相机有效设备映射：0=后置主摄，1=前置，2=后置逻辑多摄（physical IDs 3/0/4），
  3=后置超广角，4=后置长焦；5..24 为 DummySensor。AGC 默认镜头条可见
  `0.6x / 1.0x / 2.6x` 三后摄。
- 主要提交：`9379704`（新增 props 域与 profile）、`1a0f2dd`（运行时属性覆盖
  restore 触发器）、`fb96ae3`（JDK 24+ apksigner native-access 修复）。

## 2026-12-29：移除 restore，开机预置 TrebleApp 多摄偏好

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

- `scripts/camera-prefs.sh` 已泛化为 `scripts/treble-pref.sh`，并改为每次开机按 profile 覆盖 `key_misc_multi_camera`；同一脚本同时同步 blur 与 IMS 偏好，详见 [PD2172F Treble Settings UI 与属性一致性](../pd2172f-ui-prefs/notes.md)。
