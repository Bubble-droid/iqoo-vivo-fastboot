# 原厂相机应用移植到 GSI 镜像

日期：2026-12-19 22:03 ~ 2026-12-23 20:37
状态：已放弃（2026-12-23）；原计划完整保留，放弃原因与清理见文末。

## 目标

尝试把 PD2172F 原厂相机（`com.android.camera`，`VivoCamera.apk`）集成进
crDroid 13.1 GSI（Android 17）的构建产物，并评估实际可用性。先做离线静态分析
与可回退的构建；任何安装/刷机/设备侧写入先征得用户同意。

## 工作区全貌（2026-12-19）

- 仓库：仓库根目录（本机绝对路径已脱敏），git 工作区干净，
  HEAD `476d059 chore: ignore .local directory`；近期提交集中在 font-patch、
  gsi-adapt props（WFD/数据/电话属性）与显示颜色模块。
- 已有未归档任务：`.agents/works/trebleapp-settings/`（不是本任务，未动）。
- 构建输入（`build/input/`）：
  - OTA 解包目录：`PD2172F_EX_A_15.3.19.0.W30.V000L1-update-full`；
  - GSI：`crDroid-13.1-GSI_treble_arm64-ab-GAPPS-20261202.img`；
  - overrides 当前在 `build/input/overrides/`（font-patch + gsi-adapt 产物）；
  - gsi-adapt profile：`pd2172f-a16-crdroid`，已有 `power`/`display`/`fod`
    overlay、IMS 栈、`props` 域（`product/etc/init/gsi-adapt-props.rc`）。
- 现有完整构建产物：
  `build/out/fastboot/PD2172F_EX_A_15.3.19.0.W30.V000L1-crdroid-13.1-gsi-gapps-fastboot/`
  （约 6.1 GiB，已刷入当前设备）。
- 设备（只读查询）：ADB 在线，PD2172F / `2022`，crDroid 13.1 GSI
  Android 17 SDK 37，KernelSU 可用；当前相机为 AGC `org.codeaurora.snapcam`
  9.2，另有 Aperture `org.lineageos.aperture`；`/system/app` 当前被
  KSU De-bloater overlay 挂载（lowerdir 仍含 `/system/app`）。
- 测试基线：`tools/gsi-adapt/tests` 62 项、`tests/` 33 项均通过。
- 原厂 OTA 已临时解出 `system`/`product`/`system_ext` 到
  `.agents/works/stock-camera/tmp/`（用完清理）。

## 原厂相机静态分析结论

- 包名 `com.android.camera`，versionName `12.1.81.0`，versionCode `120181000`，
  minSdk 31 / targetSdk 35，无 `sharedUserId`。
- 位置：原厂 `system/system/app/VivoCamera/`：
  - `VivoCamera.apk` 约 251 MB（15 个 dex，无内嵌 native lib）；
  - `lib/arm64/` 约 72 MB，含 3 个指向 `/system/lib64/lib*_n1.so` 的符号链接
    （`libpl_droidsonroids_gif.so`、`libvivolog.so`、`libvivosgmain.so`）。
- 原厂相机相关系统组件：
  - `system/bin/vivocameraserver`（14 KB）+ `libvivocameraservice.so`（740 KB）
    + `libVivoCameraServerJsonResourceManager.so`（56 KB）；
  - init：`system/etc/init/vivocameraserver.rc`，VINTF：
    `system/etc/vintf/manifest/manifest_android.frameworks.vivocameraservice.service@2.0.xml`；
  - `system/lib64` 缺少的一批 vivo/相机运行库（对 `vivocameraserver` 闭包约 19 个，
    对 App native libs 还需补 `libvivolog_n1.so`、`libvivosgmain_n1.so`、
    `libpl_droidsonroids_gif_n1.so` 等）；
  - 原厂 `hiddenapi-package-whitelist.xml` 含 `com.android.camera`。
- 设备侧现状：
  - `/vendor` 仍为原厂，`vendor.vivo.hardware.camera3rd.provider@1.0-service`
    已在运行，`/vendor/lib64` 有大量 vivo 相机库；
  - GSI 的 `/system`、`/system/system_ext` 没有 `vivocameraserver`、vivo 相机系统库
    与相关 VINTF；
  - App 大量使用标准 `android.hardware.camera2`，仅少量字符串引用
    `vivocameraserver` / `vendor.vivo.hardware.camera.*`，核心是否依赖该服务需实测。
- 风险/待验证：
  - App 原签名非 GSI 平台签名，`SYSTEM_CAMERA`、`WRITE_SECURE_SETTINGS` 等
    signature 权限无法自动授予；需评估是否放 `/system/priv-app` 并补
    privapp 权限白名单，或仅依赖普通相机权限；
  - 原厂自定义 framework 资源/隐藏 API、`com.vivo.*` 服务缺失可能启动崩溃或功能降级；
  - 系统库版本为 Android 15，GSI 为 Android 17，需验证 ABI/SELinux 兼容；
  - 原厂 APK + lib 约 312 MB，会显著增大 system 分区与构建包体积；
  - `system/app` 被 De-bloater overlay 覆盖，落点与隐藏关系需确认。

## 计划 / TODO

- [x] 查看仓库、构建输入、产物、设备与既有开发记录
- [x] 从原厂 OTA 解出 `system`/`product`/`system_ext`，定位 VivoCamera 及依赖
- [x] 整理最小可运行文件集（APK + lib/arm64 + 必要 system 库 + 权限/白名单）
- [x] 在 `.agents/works/stock-camera/tmp/overrides` 暂存候选 overrides，`ota2fastboot --dry-run` 校验通过
- [ ] 决定集成方式：优先在 `gsi-adapt` 增加通用静态文件/应用域，或先用临时
      overrides 做验证后再固化
- [x] 离线构建测试包（先 `--dry-run` / 校验产物路径与权限）
- [x] 已按用户要求把相机放入 `system/priv-app/VivoCamera` 并加 `privapp-permissions-com.android.camera.xml`，完整构建新 fastboot 包，`verify.sh --quiet` 通过（53 files）
- [ ] 征得用户同意后刷机并做实机验证
- [ ] 根据实机结果调整依赖/权限/SELinux/服务，记录结论
- [ ] 归档或清理 `.agents/works/stock-camera/`，提交原子化改动

## 最新静态分析（2026-12-19 晚）

- App dex 中 `vivocameraserver` 只出现在 `SettingData.COMMONCAMERAPROCESS` 进程名列表，
  没有发现 `IVivoCameraService` / `android.frameworks.vivocameraservice` 服务引用；
  先按“不需要 vivocameraserver”验证，暂不移植该系统服务（其依赖 19 个 stock 系统库，
  且 GSI 无对应 SELinux 规则）。
- App native libs 共 71 项（68 个普通文件 + 3 个绝对路径符号链接）；除 3 个 symlink
  目标外，其余 NEEDED 库均能从设备 `/system/lib64`、`/vendor/lib64` 或 app 自带库
  解析。3 个 symlink 目标：`libpl_droidsonroids_gif_n1.so`、`libvivolog_n1.so`、
  `libvivosgmain_n1.so`，需从 stock `system/lib64` 补到 GSI `/system/lib64`。
- 原厂 OTA 及设备上都找不到 `libsscronet.so`、`libsticker_makeup.so`、
  `libvivo.doubleexpo.preview.so`，分别被 `libttmverify.so`、`libstmakeup_jni.so`、
  `libnti_double_exposure_jni.so` 依赖；推测是可选功能库，先缺省验证启动与拍照。
- `com.android.camera` 的 manifest 无 `sharedUserId`，请求 56 项权限；其中 11 项
  带 `privileged` 标志（`SYSTEM_CAMERA`、`WRITE_SECURE_SETTINGS`、`MANAGE_USERS`、
  `WRITE_MEDIA_STORAGE`、`REAL_GET_TASKS`、`READ_PRIVILEGED_PHONE_STATE`、
  `BIND_WALLPAPER`、`INTERACT_ACROSS_USERS`、`MODIFY_PHONE_STATE`、`STATUS_BAR`、
  `LOCAL_MAC_ADDRESS`），可放 `/system/priv-app/VivoCamera` 并配
  `privapp-permissions-com.android.camera.xml`；其余纯 signature 权限仍拿不到。
- GSI 的 `/system/etc/sysconfig/hiddenapi-package-whitelist.xml` 已包含
  `com.android.camera`，无需改 hidden API 白名单。
- 候选 overrides（临时）：`system/priv-app/VivoCamera/`（APK + `lib/arm64`）、
  `system/lib64/` 3 个补库、`system/etc/permissions/privapp-permissions-com.android.camera.xml`；
  `ota2fastboot --dry-run` 显示 system 95 files / 8 dirs / 3 symlinks，校验通过。
- 设备 `ro.control_privapp_permissions=log`，缺白名单不会 bootloop。

## 构建记录（2026-12-19 22:03）

- 命令：`./dev/build-device.sh --skip prepare-inputs,udfps-module,display-color-module,brightness-module,battery-module,font-patch`
- 输出：`build/out/fastboot/PD2172F_EX_A_15.3.19.0.W30.V000L1-crdroid-13.1-gsi-gapps-fastboot/`
- overrides 合并后 system 分区从 3.5 GiB 扩到 3.9 GiB；最终包 6.3 GiB / 53 files，
  `verify.sh --quiet` 输出 `Package OK (53 files)`。
- 尚未刷机；设备当前仍是旧构建。

## 实机验证记录（2026-12-19 22:16）

- 用户手动刷入首版相机包并开机成功，但打开相机闪退。
- crash log 根因：`java.lang.NoClassDefFoundError: Failed resolution of: Lcom/vivo/vcamera/mode/manager/VCameraManager;`
  发生在 `com.android.camera.VCamSDKBuild$VERSION.<init>` -> `CameraApp.attachBaseContext`。
- 静态分析：原厂 `VivoCamera.apk` 的 dex 引用了 83 个仅在原厂
  `/system/framework/vivo-framework.jar` 中定义的 `com.vivo.*` 类（VCameraManager 等）。
- 原厂 `bootclasspath.pb`（derive_classpath 的输入片段，type 1=BOOTCLASSPATH、type 3=DEX2OATBOOTCLASSPATH）
  包含 `vivo-framework.jar`；GSI 的 `bootclasspath.pb` 没有。
- 处置：overrides 增加 `system/framework/vivo-framework.jar`，并把 `vivo-framework.jar` 的两条 classpath
  记录合并进 `system/etc/classpaths/bootclasspath.pb`（保留 GSI 原有条目与顺序，插在 framework 条目之后、apex 之前）。
- 未移植原厂 `boot-vivo-framework.*` 预编译镜像，先让 ART 运行时加载 jar；需实机确认开机与相机启动。
- 仍缺 9 个可选/其他域类（`com/vivo/superRes/engine`、`com/vivo/v5/webkit/*`、
  `com/vivo/videoeditorsdk/R*`、`com/vivo/widget/hover/*`），暂未处理，观察是否触发。

## 国行 PD2171 固件排查（2026-12-19 22:25）

- 解包 `build/input/android/firmwares/update-full/PD2171_A_15.3.19.0.W10.V000L1-update-full`
  的 system/product/system_ext/vendor 到 `.agents/works/stock-camera/tmp/pd2171/`（仅临时）。
- PD2171（iQOO 9 国行 Android 15）相机：`com.android.camera` versionName `13.2.6.14`
  (versionCode 130206014)，17 个 dex；dex 中无 `com/vivo/vcamera/` 与 `VCameraManager` 引用，
  与 PD2172F 相机（12.1.81.0，15 dex，8 处 VCameraManager 引用）不是同一套实现。
- PD2171 `vivo-framework.jar`（5.6 MB）不含 `VCameraManager`，也不含 PD2172F 相机缺的
  9 个类；`bootclasspath.pb` 同样只登记其自身 `vivo-framework.jar`。
- PD2171 的 system/system_ext/product/vendor 均无 `libsscronet.so`、`libsticker_makeup.so`、
  `libvivo.doubleexpo.preview.so`。
- 结论：PD2171 固件不能补齐 PD2172F 相机缺失的 framework 类或可选 native 库；暂不替换相机 APK。

## 第二版构建（2026-12-19 22:21）

- overrides 新增 `system/framework/vivo-framework.jar` 与合并后的
  `system/etc/classpaths/bootclasspath.pb`，按用户指定命令重新完整构建成功。
- `verify.sh --quiet`：`Package OK (53 files)`，包仍为 6.3 GiB。
- 待用户手动刷入并验证开机与相机启动。

## 第三版构建（2026-12-19 23:00）

- 第二版实机：开机成功，相机进入 `CameraApp.attachBaseContext` 后继续启动，但 camera_task 与主线程分别崩溃：
  - `NoClassDefFoundError: Landroid/os/FtBuild;`（`ApiHelper.isFirstRom14Project`）
  - `NoClassDefFoundError: Landroid/media/AudioFeatures;`（`BlueToothUtils.setAudioFeature`）
- 静态补查：GSI framework.jar 缺 3 个原厂 framework 自定义类：
  `android.os.FtBuild`、`android.media.AudioFeatures`（含 `AudioFeatureCallback`、`TagParameters`）、
  `android.util.FtFeature`；其余缺失的 `android.*`/`com.android.*` 引用属于 apex/模块 jar。
- 处置：新增最小兼容 jar `system/framework/vivo-camera-compat.jar`，提供上述 3 个类的兼容实现
  （FtBuild 读取 `ro.vivo.*` 属性并按原厂逻辑返回；AudioFeatures 为 no-op；FtFeature 默认返回 false/default），
  并登记进 `system/etc/classpaths/bootclasspath.pb`（同样两条记录）。
- 第三版完整构建成功，`verify.sh --quiet` 通过（53 files）。待刷入验证。

## 第四版构建（2026-12-19 23:17）

- 第三版实机：开机成功，相机越过 `FtBuild`/`AudioFeatures` 缺失，继续进入 `SettingManager.onActivityCreate`
  后崩溃：`RuntimeException: Failed to get VAS Capability of AlgoService`
  （`VivoAlgoInterface.tryGetVasSupport` -> `isRemoteExist` 查询
  `content://com.vivo.vivoalgoservicecontentprovider/serviceVersion` 返回 null）。
- 根因：GSI 无原厂 `Vivo3rdAlgoService` 及其 ContentProvider；`tryGetVasSupport` 在 provider 不存在时直接抛异常，
  而 provider 存在但版本不满足时仅返回 false，相机走 `VivoAlgoPowerQuery3rd` 降级路径。
- 处置：新增最小兼容系统应用 `system/app/VivoCameraCompat/VivoCameraCompat.apk`
  （包名 `com.vivo.cameracompat`，仅含导出 ContentProvider
  `com.vivo.vivoalgoservicecontentprovider`，所有 query 返回空 MatrixCursor），
  让 VAS 探测安全返回 false；未移植 20MB 的 `Vivo3rdAlgoService`。
- 第四版完整构建成功，`verify.sh --quiet` 通过（53 files）。待刷入验证。

## 第五版构建（2026-12-20 12:32）

- 第四版实机：相机启动先因 VPN 回调竞态（`ConnectivityThread` 在 `mScheduler` 赋值前触发
  `CameraActivity$9.onAvailable`）空指针闪退；临时停掉 sing-box 后越过该点，仍在
  `VivoAlgoInterface.tryGetVasSupport` 抛 `Failed to get VAS Capability of AlgoService`。
- 日志：相机进程查询 `com.vivo.vivoalgoservicecontentprovider` 报
  `Failed to find provider info`，`cursor is null`，`isRemoteExist()` 返回 false 导致抛异常。
- 根因：GSI/Android 17 包可见性限制，第三方应用（`com.android.camera`）看不到
  `com.vivo.cameracompat` 的 Provider。
- 第五版错误地把 `android:forceQueryable="true"` 写在 `<provider>` 上；框架只有
  `AndroidManifestApplication_forceQueryable`（styleable 在 `<application>`），Provider 标签上的被忽略，
  所以 `dumpsys package` 仍显示 `forceQueryable=false`，第五版刷机后仍报 `Failed to find provider info`。
- 修正：把 `forceQueryable` 移到 `<application>`，重新打包签名并通过 `adb install -r` 覆盖安装
  （`/data/app/...`，`dumpsys package` 显示 `forceQueryable=true`）。
- 实机进展：VAS 探测不再抛异常，Provider 返回空 cursor 使 `isSupportVas=false`；相机流程进入
  `VivoAlgoPowerQuery3rd`，`camera_task` 线程在 `Vivo3rdAlgoServiceInterface.<clinit>` 加载
  `libGetScanline.so` 时抛 `UnsatisfiedLinkError`。
- 原厂 `system/system/lib64/libGetScanline.so` 存在（5.9KB，仅依赖 liblog/libm/libstdc++/libdl/libc），
  需补进 overrides `system/lib64/`；完整构建后才能随 system 分区刷入。
- 正在扫描相机 dex 与 vivo-framework 的全部 `System.loadLibrary`，确认还需补哪些原厂库。
- 原厂 `libGetScanline.so` 已放入 `build/input/overrides/system/lib64/`；修正后的 `VivoCameraCompat.apk`
  也已替换回 overrides。准备第六版完整构建。
- 扫描到的其它缺失库（语音/滤镜等）在原厂 system/product/system_ext 中均无对应文件，属可选功能，暂不补。

## 第六版实机验证与第七版准备（2026-12-20 18:19）

- 第六版实机确认 `libGetScanline.so` 与修正后的 `VivoCameraCompat.apk` 已进入系统；
  停掉自启的 sing-box 后启动相机，越过 `libGetScanline.so` 缺失。
- 新崩溃点：`FeatureConfig_common.getDistortionVersion` 抛
  `RuntimeException: FeatureConfig getDistortionVersion, error productBatchTime 0`。
- 根因：`FeatureConfig.generate` 读取 `ro.product.model.bbk` 与
  `ro.vivo.product.platform`，GSI 上均缺失（默认 `unknown`），导致
  `FeatureJsonDataMap_unknown` 类不存在、回退到 `FeatureConfig_common`，
  而 `FeatureConfig_PD2172F_EX` / `FeatureConfig_SM8450` 已内置于相机 dex。
- 原厂值来源：解包 super 的 `oem.img` 得到 `/oem.prop`，
  `ro.product.model.bbk=PD2172F_EX`、`ro.vivo.camera.watermark=iQOO 9 Pro`；
  stock `system/build.prop` 提供 `ro.vivo.product.platform=SM8450`、
  `ro.vivo.product.solution=QCOM`、`ro.vivo.product.overseas=yes` 等。
  GSI 的 system 分区替换 stock system 且未导入 OEM 属性，所以这些属性全部缺失。
- 处置：把这些原厂/ OEM 属性加入 `tools/gsi-adapt/profiles/pd2172f-a16-crdroid/profile.json`
  的 `static.props.properties`，并同步更新 `tools/gsi-adapt/tests/test_gsi_adapt.py`
  的期望；62 项 gsi-adapt 单测通过。
- 第七版使用用户指定完整构建命令构建成功（gsi-adapt 未跳过），
  `verify.sh --quiet` 通过（`Package OK (53 files)`）；overrides 中相机 APK、
  `VivoCameraCompat.apk`、`libGetScanline.so` 均在。
- 待用户手动刷入第七版后继续实机验证相机启动、预览、拍照、25 台设备枚举、
  显示颜色基线与权限。

## 第七版构建与引号修复、第八版重构（2026-12-20 18:27）

- 第七版构建输出后发现 `gsi-adapt` 生成的 `gsi-adapt-props.rc` 没有给含空格的值加引号：
  `setprop ro.vivo.product.release.name iQOO 9 Pro`。AOSP `init` 的 `setprop`
  严格要求 2 个参数，这类行会解析/执行失败；因此第七版未刷入，直接修复后重构。
- 排查确认 AOSP `init` tokenizer 支持双引号参数，双引号内反斜杠为字面量；
  引号外反斜杠可转义任意字符。`props.py` 新增 `_format_init_arg`：
  空值输出 `""`，纯空白/前导 `#` 用双引号包裹，含引号/反斜杠/制表符时退回
  反斜杠转义（空格、tab、引号、反斜杠、前导 `#`）。
- 新增 `PropsTest.test_render_rc_quotes_and_escapes_values`，并在 profile 构建测试中
  断言 `ro.vivo.product.release.name "iQOO 9 Pro"` 与
  `ro.vivo.camera.watermark "iQOO 9 Pro"`；63 项 gsi-adapt 单测通过。
- 已核对 profile 新增属性均来自 stock 属性文件：OEM `/oem.prop` 提供
  `ro.product.model.bbk`、`ro.vivo.camera.watermark`、`ro.vivo.product.release.name`
  等；stock `system/build.prop` 提供 `ro.vivo.product.platform`、`ro.vivo.os.name`
  等。`ro.vivo.product.release.name` 在 system 里是 `2022`、OEM 里是 `iQOO 9 Pro`，
  采用 OEM 值。
- 第八版使用用户指定完整构建命令构建成功；`verify.sh --quiet`：
  `Package OK (53 files)`。生成的 rc 中两个含空格属性均已正确加双引号。
- 待用户手动刷入第八版后继续实机验证相机启动、预览、拍照、25 台设备枚举、
  显示颜色基线与权限。

## 第九版准备（2026-12-22）

- 第八版实机：原厂静态属性已全部生效；相机启动仍在 `CameraActivity` 抛出
  `NoClassDefFoundError: Failed resolution of: Lcom/vivo/framework/touchscreen/TouchScreenManager;`。
- 根因：原厂 `vivo-framework.jar` 中 `TouchScreenManager` 的父类
  `vivo.app.touchscreen.AbsTouchScreenManager`、接口 `vivo.app.touchscreen.ITouchScreen`
  及 `$Stub`、日志类 `com.vivo.common.utils.VLog` 只存在于 stock `framework.jar`
  的 `classes5.dex`，GSI `framework.jar` 与现有 compat jar 均缺失。
- `TouchScreenManager` 类引用仅涉及 `android.os.ServiceManager`、`android.os.IBinder`、
  `android.os.RemoteException` 与上述缺失类；`CameraActivity` 只调用 `getInstance()`
  和反射 `touchScreenPhoneStateSet(String)`，服务 `bbk_touch_screen_service` 不存在，
  `getService()` 返回 null 后走 `VLog.d("service is NULL")` 安全分支。
- 处置：扩展 `vivo-camera-compat.jar`，新增最小兼容类：
  - `vivo.app.touchscreen.AbsTouchScreenManager`：匹配原厂全部 18 个抽象方法签名；
  - `vivo.app.touchscreen.ITouchScreen`：匹配原厂全部 60 个接口方法及 `DESCRIPTOR`；
  - `vivo.app.touchscreen.ITouchScreen$Stub`：`asInterface(IBinder)` 返回 null；
  - `com.vivo.common.utils.VLog`：no-op 日志方法，覆盖原厂 vivo-framework 引用的全部方法签名。
- 兼容 jar 已重新编译打包（9 个类，dex 10700 字节 / jar 4464 字节），替换 overrides 中旧版
  `system/framework/vivo-camera-compat.jar`；`bootclasspath.pb` 已包含该 jar，无需改动。
- 已执行用户指定完整构建命令构建第九版，`verify.sh --quiet` 通过（`Package OK (53 files)`），
  gsi-adapt 单测 83 项通过；解包新 `super.img` 的 system 分区确认其中
  `vivo-camera-compat.jar` SHA-256 与 overrides 一致（`42f28d98...6138c3`），
  `gsi-adapt-camera.rc` 含空格属性与 restore 触发器保持正常。
- 待用户手动刷入第九版后继续实机验证相机启动、预览、拍照、25 台设备枚举、
  显示颜色基线与权限。

## 第九版实机结果与第十版准备（2026-12-22 17:25）

- 用户刷入第九版并开机；设备确认 `sys.boot_completed=1`、新 compat jar 生效、原厂属性生效。
- 临时停掉 sing-box 后启动 `com.android.camera/.CameraActivity`，相机越过
  `TouchScreenManager` 类加载，进入 UI 布局阶段；新崩溃：
  `NoSuchMethodError: No virtual method setNightMode(I)V in class Landroid/graphics/Canvas;`，
  位于 `com.android.camera.ui.commonui.HollowTextView.onSizeChanged(HollowTextView.java:210)`。
  崩溃日志：`tmp/v9-run1-crash.log`、`tmp/v9-run1-main.log`。
- 修正缺失成员扫描：从设备拉取 GSI `core-oj.jar`、`core-libart.jar` 进 `tmp/core-jars/`，
  再扫描 `tmp/dex/classes*.dex` 与 `tmp/vivo-framework.dex`：
  - 相机 dex 仅剩 7 条“缺失”引用，其中 2 条 `DeviceStateManager$DeviceStateCallback`
    是相机 dex 自带的 framework 桩类定义（无实际 invoke 调用），其余 5 条全部是
    `setNightMode(I)V` 调用（Canvas/View/Button/FrameLayout/LinearLayout）。
  - vivo-framework dex 有 392 条缺失引用（多为仅在特定 OEM 功能触发的 framework 自定义方法），
    其中 15 条为同一组 `setNightMode(I)V` 调用，均在未捕获路径上，后续可能触发同类崩溃。
- 处置（第十版）：不替换 GSI `framework.jar`；离线对 `VivoCamera.apk` 与 `vivo-framework.jar`
  的 dex 做原地指令补丁，把调用缺失 `setNightMode(I)V` 的 invoke 指令（3 code units）
  替换为 nop：
  - `VivoCamera.apk`：`classes.dex` 4 处（`VBaseButton.setNightMode`、`VButton.setNightMode`、
    `VSeekbarUtil.drawable2Bitmap`、`VPrivacyComplianceView.setNightMode`），
    `classes5.dex` 4 处（3 个 `setViewNightMode` 与 `HollowTextView.onSizeChanged`）。
  - `vivo-framework.jar`：`classes.dex` 15 处（DrawableUtils/Ft 面板/VivoMoveSwitch/
    BbkSearchTitleView/SearchView/BootMessageFullDialog/BbkTitleView）。
  - 只修改指令字节和 dex header 的 SHA-1/checksum，dex 大小与 zip 内偏移不变；
    已核对补丁前后 diff 仅为指定指令区间与 header，`dexdump -f` 通过，补丁后目标调用点扫描为 0。
  - `VivoCamera.apk` 因内容变化需重签名：用临时 keystore `tmp/v10-patch/vivo-camera-patch.jks`
    以 `apksigner` 重签 v3（`CN=VivoCameraPatch`），`classes*.dex` 保持 stored 与原始偏移，
    `zipalign -c -p 4` 通过；仅移除了原 APK 中残留的 4 个旧 JAR 签名条目
    （`META-INF/MANIFEST.MF`、`OLD_PLAT.RSA/SF`、`SIG-vSigner.txt`），其余条目内容一致。
  - `vivo-framework.jar` 只原地替换 stored `classes.dex` 并更新 CRC；不改 manifest。
  - 新文件 SHA-256：
    - `VivoCamera.apk`：`7876bb54d5d24af069c62a83046341dbd8cec6cd384d15ba372d1b42e95fda7a`
    - `vivo-framework.jar`：`e8e5d2033667ffbc8ea3d37308573f5d71f57729c63f757b20fbce3169420db5`
- 已替换 `build/input/overrides/` 中上述两个文件；准备按用户指定命令构建第十版并运行 `verify.sh`。
- 风险：相机 APK 的签名由原厂证书变为本地临时证书；该 app 无 `sharedUserId`，纯 signature 权限本就
  无法授予，白名单覆盖的 privileged 权限不受影响；`setNightMode` 变为 no-op 只影响 OEM 夜间模式标记传播。

## 第十版构建与产物校验（2026-12-22 17:30）

- 使用用户指定完整构建命令构建第十版成功（日志 `tmp/build10.log`）；
  `build/out/fastboot/PD2172F_EX_A_15.3.19.0.W30.V000L1-crdroid-13.1-gsi-gapps-fastboot/`
  `verify.sh --quiet` 输出 `Package OK (53 files)`。
- 解包新包 `firmware-update/super.img` 的 system 分区，从 ext4 镜像导出文件核对：
  - `VivoCamera.apk` SHA-256 `7876bb54...5fda7a`，与补丁产物一致；
  - `vivo-framework.jar` SHA-256 `e8e5d203...420db5`，与补丁产物一致；
  - `vivo-camera-compat.jar` SHA-256 `42f28d98...6138c3` 未变；
  - `bootclasspath.pb` SHA-256 `234d1739...bff9624` 未变；
  - `gsi-adapt-camera.rc` 中带空格属性 `ro.vivo.camera.watermark`、
    `ro.vivo.product.release.name` 双引号形式及 restore 触发器仍在。
- 第十版已可刷入；待用户手动刷入后保持 sing-box 停止，启动相机继续验证。

## 第十版实机运行与 provider abort 调查（2026-12-22 18:05）

- 首次运行（17:42:11，provider pid 2066）：相机启动到完整预览 UI（截图 `tmp/v10-run1-screen.png`），
  provider 枚举并成功获取 Sensor[0] `s5kgn5`、Sensor[2] `s5kjn1`、Sensor[3] `s5k3p9sx`
  及 CSIPHY/LensActuator/Flash/IFE/ICP/OIS 等。CAMX 调试日志 24 秒写满 110MB 主日志；
  17:43:07 provider 收到 SIGPIPE，17:43:12 相机 disconnect 并 `finish()`。
- 第二次运行（17:48:11 启动 app，17:48:12 provider pid 9597 发生 native abort，`Process uptime: 0s`）：
  tombstone 显示 SIGABRT，pc `0x136afe4` = `CSLAcquireDeviceHW+1876`，调用链
  `CSLAcquireDevice(+292) -> CamX::SensorNode::AcquireDevice(+676) -> SensorThreadJobCallback`。
  从设备 OTA vendor 镜像取出精确 `camera.qcom.so`（BuildId `83f05f29d72a17f55c5c6d9641a4a4ad`），
  反汇编确认：设备 acquire 回调返回非 0 时进入 `0x136ae5c` 清理分支，最终在 `0x136afe4`
  调 `CamX::OsUtils::RaiseSignalAbortEv`；错误串格式为
  `[ERROR]Acquire Device failure: hCSL: 0x%x, deviceIndex: %d, phDevice: 0x%x, Name=%s, result=%u`，
  具体值需重跑并实时抓取（避免日志轮转丢失）。
- 17:48:32 相机 app 再次拉起，17:49:46 在 `VCameraMode.configSessionParameters`（`mCaptureRequestBuilder` 为 null）崩溃；
  17:48:13 cameraserver 记录 provider `legacy/1-2`/`internal/2-3` 死亡，17:48:18 重连并重新枚举 25 台设备，
  provider 重启为 pid 14447。
- CPU 占用排查（18:02-18:05）：`ps -o %CPU` 与 `top -b -n 1` 显示的是进程启动以来的累计平均。
  实测 provider 14447 在 5 秒内 utime+stime 增量为 0（37 个线程全部 S 状态，实时日志 0 行/5s），
  当前 CPU 为 0%；历史累计 7:23 来自 17:48 重启后至相机崩溃期间的 CAMX 日志洪峰/初始化。
  logd 当前约 1% 单核（5s 增 6 ticks），全部来自 `logd.klogd` 读取内核日志（约 35 行/秒）；
  累计 10:41 大部分来自开机与 CAMX 日志洪峰。当前 main 日志约 8 行/秒，已无洪峰。
  后续观察实时 CPU 应看 `top -b -n 2 -d 1` 第二帧或 `/proc/<pid>/stat` 差值，不要看首帧 `%CPU`。

## 安全约束

- 不刷分区、不清数据、不重启 bootloader/Recovery；设备侧安装/推送/重启服务前先问。
- 不删除原厂 OTA、用户数据、固件；只清理本任务 `.agents/works/stock-camera/tmp/`。

## 第十一版准备：设置界面 LayoutDrawable / R 类 / vivo-animated-selector（2026-12-22 19:50）

- 实机 run3 设置界面崩溃链已确认：
  `vigour_btn_radio_light` (`res/1QQ.xml`, `res/yiF.xml`) -> `LayoutDrawable.<init>` ->
  `Resources.getSystem().getDimension(0x030c018b)`（原厂 `vivo-res.apk` 的
  `dimen/vigour_bool_btn_hand_maxwidth`=6dp，GSI 未加载 id=0x03 资源包）。
- 同路径后续风险：`LayoutDrawable.inflate`/`applyTheme` 引用
  `com.vivo.internal.R$styleable.LayoutDrawable`；GSI 无该 R 类（仅原厂 framework.jar
  classes5.dex 有）。`VivoThemeValues` 还以 `const-class` 引用 `R$dimen/R$color/R$drawable`，
  通过 `getIdentifier`/`Class.getField` 读取并对缺失字段捕获异常。
- 额外发现：`res/1QQ.xml`、`res/yiF.xml` 子标签为 `<vivo-animated-selector>`；
  原厂 `framework.jar` 的 `DrawableInflater` 打过补丁识别该标签及
  `vivo-listview-selector`，GSI `DrawableInflater` 不识别，会在 `LayoutDrawable.inflateChildElements`
  抛 `InflateException: Error inflating class vivo-animated-selector`。两个 XML 结构均为标准
  `item`/`transition`，可用标准 `animated-selector` 标签替代。
- 处置：
  1. `vivo-framework.jar` `classes.dex` 原地补丁 `LayoutDrawable.<init>` pc 0x41：
     `const v3, 0x030c018b` + `invoke-virtual getDimension` + `move-result v2`
     替换为 `const/high16 v2, 1.0f` + 5 nop（非零，保持 stock 6dp 时的 `mGlobalTheme=false` 路径），
     更新 dex SHA-1/checksum 与 ZIP stored 条目 CRC。
  2. 扩展 `vivo-camera-compat.jar`：加入 `com.vivo.internal.R$styleable`（vivo-framework 引用的
     22 个 `[I` 数组字段，取自原厂 `framework.jar classes5.dex`）及空 `R$dimen/R$color/R$drawable`。
     重新编译 18 个类、d8 生成 dex（13884 字节），jar 5891 字节。
  3. `VivoCamera.apk`：将 `res/1QQ.xml`、`res/yiF.xml` 的字符串池中 `vivo-animated-selector`
     原地改为 `animated-selector`（保留长度前缀偏移，其余字节不变）；用 Python 重建 ZIP，
     仅这两个条目内容变化，其余 10972 条内容一致；`zipalign -p 4` 通过，apksigner v3 重签
     （同一临时证书 `CN=VivoCameraPatch`）。
- 新文件 SHA-256 见构建前命令输出；准备按用户指定命令构建第十一版。

## 第十一版构建与校验（2026-12-22 19:53）

- 按用户指定命令完成完整构建（`BUILD_EXIT=0`）；`verify.sh --quiet` 通过（`-- Package OK (53 files)`）。
- 解包 `firmware-update/super.img` 的 system 分区核对：
  - `system/framework/vivo-framework.jar` SHA-256 `64c49d26…f0067`（与 overrides 一致）
  - `system/framework/vivo-camera-compat.jar` SHA-256 `f586039f…6d72`（一致）
  - `system/priv-app/VivoCamera/VivoCamera.apk` SHA-256 `93824d5e…13a3`（一致）
  - `privapp-permissions-com.android.camera.xml`、`product/etc/init/gsi-adapt-camera.rc` 已入包；
    rc 中 `persist.sys.phh.include_all_cameras` 与 `false -> true` 触发器保持；`bootclasspath.pb`
    仍含 `vivo-framework.jar`、`vivo-camera-compat.jar`。
- 待用户刷入第十一版并实机验证设置界面、拍照、录像、镜头/模式切换与反复开关相机。

## 拍照卡死根因定位：缺失 Vivo camera HIDL 的 framework VINTF manifest 条目（2026-12-22 20:20）

- 对比 run3/run4/run5 后确认：v11 的 run4 首次拍照时 provider（pid 2131）在
  `vcf::VIFControl::captureFrameDone(unsigned int)+576` 空指针崩溃（`fault addr 0x0`）；
  反汇编 `libvcf_session.so` 确认崩溃点：`VIFControl` 的 `m_pCameraVif`（偏移 0x88）为空时
  调用 `IPlatformFactory::getInstance()->getCameraVif()`，后者调用
  `PlatformFactory::getVivoCameraProvider()` -> `vendor.vivo.hardware.camera.provider@1.0::
  IVivoCameraProvider::tryGetService("default")`；返回值仍为空时直接解引用 `ldr x8, [x0]`。
- run4 日志中 `hwservicemanager: getTransport: Cannot find entry
  vendor.vivo.hardware.camera.provider@1.0::IVivoCameraProvider/default in either framework
  or device VINTF manifest.` 出现 177257 次；run5 出现 389726 次；另有
  `vendor.vivo.hardware.camera.cameralog@1.0::ICameraLogSystem/default` 108/106 次。
- 原因：原厂 `/system/etc/vintf/manifest.xml`（framework manifest）声明了
  `vendor.vivo.hardware.camera.provider`、`camera.cameralog`、`camera.vop` 等 Vivo HAL；
  crDroid GSI 的 framework manifest 没有这些条目，`hwservicemanager` 拒绝 `getTransport`，
  导致 provider 进程内 `IVivoCameraProvider`（由 `vendor.qti.camera.provider@2.7-service_64`
  自身注册）对任何客户端都不可见。拍照走 VCF 离线链路时 `getCameraVif()` 返回空并崩溃；
  provider 重启后离线链路无法完成，应用停在 `StateCaptureStarted`，后续 `Vcf2ThumbnailNode`
  因 `vcf.parameter.ImageEcho` 元数据缺失（`Vcf2VifImageEchoUtil.isImageEcho` 空指针）继续失败。
- 处置（第十二版）：在 system overrides 增加 framework VINTF manifest fragment
  `system/etc/vintf/manifest/vendor.vivo.hardware.camera.xml`，声明
  `vendor.vivo.hardware.camera.provider@1.0::IVivoCameraProvider/default`（hwbinder）与
  `vendor.vivo.hardware.camera.cameralog`（HIDL + AIDL）。重新完整构建后刷入验证。
- 第十二版构建完成（`BUILD_EXIT=0`，日志 `tmp/build12.log`）；`verify.sh --quiet` 输出
  `-- Package OK (53 files)`。解包新 `super.img` 的 system 分区确认
  `/system/etc/vintf/manifest/vendor.vivo.hardware.camera.xml` 已入包；待用户刷入验证拍照。

## 第十二版实机 run1：ImageEcho NPE 与 provider VIF callback 分析（2026-12-22 21:10）

- 用户刷入第十二版后，`lshal` 显示 framework manifest 生效，`getTransport` 报错降为 0；
  provider（pid 9512）拍照期间未崩溃，CAMX 完成 `ZSLSnapshotYUV_0_cam_1`、`InternalZSLYuv2Jpeg_0_cam_1`，
  生成 JPEG，应用收到 `onCaptureBufferReceived captureId : 1797943192047`。
- 拍照仍卡在 `StateCapturing`：`Vcf2SnapNonCoreHandler.onCaptureProgressed` 调
  `Vcf2VifImageEchoUtil.isImageEcho_CR`，`CaptureResult.get(VIVO_VCF_VIF_IMAGEECHO)` 为 null，
  `Integer.intValue()` 抛 NPE；`Vcf2ThumbnailNode.process` 同样在 `isImageEcho` NPE，
  Node 链 `setException` 中止。
- 根因：provider 返回的标准 capture result 缺少 Vivo vendor tag（`vcf.parameter.ImageEcho`、
  `vivo.capability.capture.id` 等）；provider 侧 `libvcf_core.so` 的 `FeatureHandler` 仅在 VIF 回调
  partial result 中写 `ImageEcho`，标准 `CaptureResult` 没有。应用 VCF2 回调依赖缺失的
  `media.vivocamera`（`vivocameraserver`）：`VivoCameraManager.open` 无服务时返回 null，
  `Vcf2ImageCallbackProxy` 无法注册。
- 第十二版较早会话（20:34:01）provider 曾在 `vcf::SessionControllerImp::olRequestExecutor` ->
  `VIFControl::captureFrameDone` -> `CameraVIF::captureFrameDone` 空指针崩溃：`PlatformFactory::getCameraVif()`
  通过 `getVifInterface_V1_X(null)` 取到 `mCameraVIF` 但未设置 `ICameraVIFCallback`（偏移 0x8 为 null），
  只有 `vivocameraserver` 的 `registVivoVif` 会以非空 callback 初始化。20:39:52 拍照未崩溃与 VIF 路径
  实际未进入一致（provider 日志无 VCF session 业务日志，仅 `get VIF3AInfoCallback` 与 `vif3ainfoutils NULL`）。
- `vendor.camera.appVifEnable` 在设备上为空，应用读取被 SELinux 拒绝（`Access denied finding property`），
  代码仍按默认 `"1"` 视为 true，于是拍照请求加入 `vcamsdk.control.VcfVifSwitch=true`。
  `Vcf2SnapController.prepare` 从 `VIVO_VCF_VIF` 读取 `mVifEnable`，开启 VIF 分支和 `Vcf2ThumbnailNode`。
- 方案 B+（第十三版）：
  1. 离线修补 `vivo-framework.jar` 的 `Vcf2VifImageEchoUtil` 5 个方法为 null-safe（缺失 tag 返回
     `Boolean.FALSE`，tag 为 1/正 captureId 仍返回 true），保持 dex 布局与 SHA-1/checksum。
  2. 修补 `VivoCamera.apk` 的 `classes12.dex` `PhotoBaseContext.createCaptureParam` pc `0x010e`
     与 `classes15.dex` `BurstCaptureController.createBurstCaptureParam` pc `0x0103`，
     将 `if-eqz` 改为 `goto/16` 跳过设置 `VIVO_CONTROL_VCF_VIF_SWITCH`，避免进入 provider VIF 路径。
  3. 预期 `mVifEnable=false`，走 `Vcf2SpecialImageNode` 标准 buffer 路径，Node 链不再 NPE，
     `onCaptureCompleted` 触发缩略图更新并保存已到达的 JPEG。
- 新产物 SHA-256：
  - `vivo-framework.jar`：`367ac2805a56f7c83500dfb4e6611f7e302ca3d37608f5244fe51b636ad51795`
  - `VivoCamera.apk`：`23765eabb8e6e2ac4d0ed9a60fc98bbbf32436659f176f7cb3ee8aa0c442636a`
  - APK 仍为 stored dex、`zipalign -c -p 4` 通过、apksigner v3 有效（临时证书 `CN=VivoCameraPatch`）。
- 若仍失败再转方案 A（移植 `vivocameraserver` + 24 个缺失原厂库 + init rc + VINTF manifest +
  SELinux 规则），需先确认 GSI Android 17 策略叠加与缺失 `vop` 服务的影响。

## 第十三版实机 run1：拍照链路打通（2026-12-22 21:47）

- 用户刷入第十三版（已按约定不再解包验证，仅 `verify.sh` 通过）。
- 测试流程：强停 `com.android.camera` → monkey 启动（前置人像）→ 切后置拍照模式 → 点快门。
- 结果：
  - 请求参数中 `VcfVifSwitch` 已消失（`grep -c VcfVifSwitch` 为 0），未进入 VIF switch 路径。
  - 拍照完整走通：`onCapturePrepared` → `onCaptureStarted` → 缩略图先落盘 → `onCaptureCompleted` →
    `onVifImageCallback VBufferInfoBundle` → `VifImageSaveTask` 写 4608x3456 JPEG →
    `onCaptureBufferReceived` → `StateCaptureStarted -> StatePreviewing`。
  - 文件 `/sdcard/DCIM/Camera/IMG_20261222_214739.jpg`，1137098 字节，EXIF `iQOO 9 Pro`、3060x4080，
    MediaStore `content://media/external_primary/images/media/742` 已入库。
  - provider pid 2161 全程未变，raw log 无 `CameraVIF::captureFrameDone`、无 `isImageEcho`/`isImageEcho_CR` NPE、无 `Fatal signal`。
  - UI 5 秒后回到预览，未卡 `StateCapturing`。
- 新发现（非阻塞）：`ModuleController$CameraCallback.onVifImageCallback` 调
  `VBufferInfoBundle.getAlgoRAWHDRSceneType`（`VBufferInfoBundle.java:450`）因缺失 tag 抛 NPE，
  被 `System.err` 捕获，不影响保存和状态机。
- 未验证/风险：本次照片与预览画面接近全黑（JPEG 均值约 3.7/255），疑似环境暗或镜头遮挡，
  需在明亮场景复测成像质量；前摄/录像/模式切换/设置界面尚未在第十三版复测。
- 日志：`tmp/v13-run1-raw.log.gz`、`tmp/v13-run1-app.log`、截图 `tmp/v13-run1-0*.png`、照片 `tmp/v13-run1-photo.jpg`。

## 第十四版：解除 SnapshotJpegStreamMap 的 SAT 门控（2026-12-22 23:45）

- 根因确认：VCF provider 在 `configure_streams` 前按 `vcf.parameter.SnapshotJpegStreamMap`
  计算各物理摄 RAW10 尺寸；普通拍照（SAT）下发 `[4080,3060,0,4080,3060,3,4608,3456,4]`，
  HAL 接受；人像/录像/延时摄影未下发该 key，VCF 自行推导 `4080x2296` / `2560x1920`
  / `4608x2592` 等非法 RAW10 尺寸，HAL `CheckValidStreamConfig` 拒绝后 UI 静默回退。
- 静态定位：全 jar 仅两处 `VIVO_SNAPSHOT_JPEGSTREAM_MAP` 引用，均在
  `configSessionParameters` 内受 `VModeInfo.isSATMode()` 门控：
  - `VcfBackNormalMainMode.configSessionParameters` code_off `0x3F337C`，pc `0x0006`
    `if-eqz v0, 003e`（`38 00 38 00`）
  - `VcfFastVideoMode.configSessionParameters` code_off `0x3F6E48`，pc `0x0006`
    `if-eqz v0, 003e`（`38 00 38 00`）
- 方案：原地将该 2 字节条件分支改为两条 `nop`（`00 00 00 00`），
  使所有 VCF 模式都下发从 `mCameraSize.getStreamState()` 实时取得的 map，
  不硬编码任何尺寸/相机 ID、不改变 dex 长度与偏移，ZIP 原位替换并保留对齐。
- 工具脚本：`.agents/works/stock-camera/tmp/patch_v14.py`（仅原地修补两处 gate，
  复用 `patch_v13.patch_zip_entries`；已通过 `dexdump -f/-d` 与 `testzip`）。
- 放弃的方案：追加 `ModeConfigure.getSessionParameter` code_item 注入固定 map
  （map 表/uleb128/Dex 校验复杂且违背“不写死尺寸”，改为复用原厂 streamState 派生）。
- 待验证：第十四版完整构建、刷入后顺序复测普通拍照/人像/录像/延时摄影/前摄/切换稳定性。


---

## 放弃与清理（2026-12-23）

状态：已放弃；原厂相机移植产物已从构建 overrides 移除，重新构建干净基线包并通过校验。
以上为 2026-12-19 至 2026-12-22 的完整原始计划记录，保留作为过程档案。

### 放弃原因

- 用户决定彻底放弃原厂相机移植，后续摄像问题直接从基本功能正常的 AGC
  （`org.codeaurora.snapcam`）入手。
- 第 13 版普通拍照链路打通（生成 JPEG、EXIF 为 `iQOO 9 Pro`、MediaStore 入库），
  第 14 版普通拍照仍正常，但人像、录像、延时摄影持续失败：
  `VcfBackPortraitBokehMode` / `VcfVideoSatMode` 等报 `Invalid streamStype: 0,
  format: 37`，随后 `onConfigureFailure` 并触发 `open camera time out`。
- 根因链横跨 VCF/VIF 回调、HAL stream config、缺失的 `vivocameraserver` 与算法/
  水印服务，单点修补无法闭环，每推进一项都要重编 framework/APK 并刷整包验证。
- 原厂 framework jar、APK dex 与签名均被离线修补，版本脆弱，GSI 或系统更新后极易
  失效，维护成本与收益不成比例。
- AGC 三摄已可日常使用，继续移植原厂相机的边际收益低。

### 清理与保留

- 从 `build/input/overrides` 移除仅原厂相机移植所需内容：
  - `system/priv-app/VivoCamera/`（APK 与 arm64 库）
  - `system/app/VivoCameraCompat/`
  - `system/framework/vivo-framework.jar`、`system/framework/vivo-camera-compat.jar`
  - `system/etc/classpaths/bootclasspath.pb`
  - `system/etc/permissions/privapp-permissions-com.android.camera.xml`
  - `system/etc/vintf/manifest/vendor.vivo.hardware.camera.xml`
  - `system/lib64/libGetScanline.so`、`libpl_droidsonroids_gif_n1.so`、
    `libvivolog_n1.so`、`libvivosgmain_n1.so`
- 删除本任务的临时解包、日志与脚本目录；未删除原厂 OTA、固件、用户数据或设备上的
  测试照片。
- 保留 system-props 任务已完成的 `props/camera.json` 与 `gsi-adapt-camera.rc`（含
  原厂身份属性、相机包 allowlist、25 台设备可见所需属性与 restore 触发器），以及
  `power` / `display` / `fod` overlay、IMS 与通用 stock 属性配置。`camera.json` 中
  残留的 `com.android.camera` allowlist 条目不影响无该 APK 的镜像，属无需彻底清理
  的历史痕迹。
- 完整重建基线 fastboot 包；`verify.sh --quiet` 输出 `Package OK (53 files)`，包体
  6.0 GiB；`gsi-adapt` 83 项单测通过。
- 设备当前仍运行包含原厂相机移植产物的旧镜像；清理后的包由用户手动刷入，构建过程
  未操作设备。
