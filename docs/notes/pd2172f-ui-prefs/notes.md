# PD2172F Treble Settings UI 与属性一致性（blur / IMS / camera）

日期：2026-12-29

## 目标

- 让 gsi-adapt profile 中设置的属性在 TrebleApp（me.phh.treble.app）设置 UI 中体现为对应设置项状态。
- 覆盖 blur（`persist.sys.phh.sf.background_blur=disabled` -> `key_display_sf_blur_algorithm`）与 IMS（`persist.dbg.*=1` -> `key_ims_force_enable_setting`）。
- 排查仓库中其他模块/profile 属性是否存在类似“属性已设但 Treble Settings UI 状态不一致”的现象，记录结论并处理可合理纳入的项。
- 保留既有行为；按需构建/单测/实机验证（写设备前需用户同意）。

## 已知事实

- 设备：iQOO 9 Pro（PD2172F），crDroid 13.1 / Android 17 GSI；TrebleApp 安装于 `/system/priv-app/TrebleApp/TrebleApp.apk`，versionCode `1795155009`。
- 设备 `/product` 指向 `/system/product`（只读 EROFS），临时验证需 KernelSU 模块挂载；模块挂载晚于 init 解析 rc，开机新 rc 触发器无法通过临时模块触发，但手动执行脚本/handler 可验证。
- TrebleApp 偏好：`/data/data/me.phh.treble.app/shared_prefs/me.phh.treble.app_preferences.xml`，owner `1000:1000`（system:system）、mode `0660`、selinux `u:object_r:system_app_data_file:s0`；`shared_prefs` 目录 owner `1000:1000`、mode `0771`、同一标签。
- camera 方案（前一阶段）：`sys.boot_completed=1` 早于 `BOOT_COMPLETED` 触发的 TrebleApp Starter；`props.camera` 挂 `scripts/camera-prefs.sh`，仅缺失时补 `key_misc_multi_camera=true`；页面已有 `false` 时不会纠正。
- blur：TrebleApp `Misc.startup` 不重放 blur 偏好；`Misc.spListener` 仅在偏好变化时写 `persist.sys.phh.sf.background_blur`（缺省 `kawase`）。当前设备偏好 `key_display_sf_blur_algorithm=kawase`，属性 `persist.sys.phh.sf.background_blur=disabled`。
- IMS：TrebleApp `Ims.startup` 只重放 `key_ims_request_network`，不重放 `key_ims_force_enable_setting`；后者变化时写三个 `persist.dbg.*`（`1`/`0`）。当前设备偏好 `key_ims_force_enable_setting=false`，属性三个 `persist.dbg.*=1`。
- 当前设备偏好 `key_ims_request_network=false`、`key_misc_multi_camera=false`。
- 工具：设备 TrebleApp APK、`dexdump` 反汇编产物与导出偏好存放在任务临时目录；参考源码克隆在 `.agents/references/treble_app`（旧版本，仅辅助，以设备 dex 为准）。
- KernelSU `su` 支持 `-Z` 指定 SELinux context；`u:r:phhsu_daemon:s0` 为 permissive 域，可执行 `sh` 并写入 app 私有目录，配合 `chown`/`chmod`/`chcon` 保持文件元数据。

## 全量审计结论（profile 属性 vs TrebleApp 偏好，2026-12-29）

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

## 方案决定

- 三个偏好均由 profile 对应 props 组件在 `sys.boot_completed=1` 时同步为 profile 值；不再“仅缺失时补”：profile 的 init rc 每次开机都会重设属性，若偏好保留旧值，UI 就会长期与生效属性矛盾。
- 预置语义为 profile 权威覆盖：每次开机把三个键写成 profile 值（已有值如 `kawase`/`false` 也会被改正）。用户在 TrebleApp UI 手动修改当次会话可能生效，但下次开机会被 profile 属性与偏好同步重置；要长期改需改 profile。
- 复用 `scripts` + `boot_completed` 机制：新增一个通用脚本源 `scripts/treble-pref.sh`（`<boolean|string> <key> <value>`），三个 props 组件各自安装一份（`product/bin/gsi-adapt-{camera,blur,ims}-prefs.sh`）并传自己的键值，组件可单独 `--domain` 构建、互不依赖。
- blur 保留 `restore`（防 TrebleApp 把属性写回启用算法）与 `phh-prop-handler.sh` 的 `boot_completed`；IMS 仍不配 `restore`；camera 仍不使用 `restore`。

## 实现内容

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

## 验证记录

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

## 限制与注意

- 临时 KernelSU 模块挂载晚于 init 解析 rc，无法用临时模块触发新 rc 的 `boot_completed` exec；开机触发链路由生成的 rc 内容、init `exec` 调用格式以及以 `u:r:phhsu_daemon:s0` 手动执行脚本验证，刷入包含新 overrides 的镜像后生效。
- 设备当前仍运行旧 overrides，`disable_window_blurs=0`；新 overrides 中 `props.blur` 的 `boot_completed` handler 会在开机后设置 `disable_window_blurs=1`。
- `props.blur` 的 `restore` 会把用户通过 UI 选择的启用算法立即拉回 `disabled`；IMS/相机没有 `restore`，但下次开机偏好与属性仍会被 profile 覆盖。
- `props` 组件独立构建：`--domain props` 会写出全部三份偏好脚本；`--domain camera`/`--domain blur` 等按组件构建时只写对应组件脚本与 rc。

## 结论与回滚

- 结论：profile 中与 Treble Settings UI 相关的属性只有 blur、IMS force-enable、multi-camera 三组；通过 `boot_completed` 同步偏好后，UI 三项状态与 profile 属性一致。其余 profile 属性与模块不涉及 TrebleApp 偏好。
- 提交内容：`profile.json`、`scripts/treble-pref.sh`（替代 `camera-prefs.sh`）、`tools/gsi-adapt/README.md`、`tests/test_gsi_adapt.py`、本记录与开发记录索引；同一任务合并为一个提交。
- 回滚：从 profile 删除对应组件的 `scripts`/`boot_completed` 条目（或整个组件）后重新构建 overrides；设备侧可用验证前备份的偏好文件恢复，重启后回到旧的初始状态。
