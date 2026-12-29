# 开发记录

本目录按任务保存开发记录：每份文档包含目标、方案、实施过程、验证与结论，而不只是
最初的计划。每个任务一个目录，记录文件统一为 `<任务名>/notes.md`。文档已脱敏，
设备序列号与本机绝对路径不再保留，文中引用的构建产物可能已被清理。

下表只作简单索引：每行只写一句话概括，已有条目不在后续改动时更新或追加细节，
只有新增 `notes.md` 时才追加一行。

| 任务 | 日期 | 摘要 |
| --- | --- | --- |
| [AVB 兼容性与自签策略](avb-compat/notes.md) | 2026-11-25 | 保留 verity 的自签 AVB 方案与 OTA 兼容性处理 |
| [构建期文件覆盖](overrides/notes.md) | 2026-12-01 | overrides 路径映射与分区自动扩容 |
| [字体修补附属工具](font-patch/notes.md) | 2026-12-03 | 字体 overrides 生成与 emoji 回退处理 |
| [GSI 构建的 super 逻辑分区处理](gsi-partitions/notes.md) | 2026-12-02 | 删除跳过 super 分区并保留 oem |
| [替换 recovery 分区（--recovery IMG）](recovery-arg/notes.md) | 2026-12-02 | 用 recovery 镜像替换 OTA 中的 recovery 分区 |
| [iQOO 9 Pro TWRP 移植与修复](twrp-port/notes.md) | 2026-12-03 | TWRP 移植及触摸、亮度、MTP 等修复 |
| [recovery-patch 工具规格与实现](recovery-patch/notes.md) | 2026-12-03 | 按机型与固件修补第三方 recovery 镜像 |
| [gsi-adapt 机型适配层（power_profile + display + ims）](gsi-adapt/notes.md) | 2026-12-08 | GSI 机型资源、亮度与 IMS 适配 |
| [PD2172F GSI 自动亮度修复（Xposed）](pd2172f-brightness/notes.md) | 2026-12-10 | 自动亮度曲线归一化与用户偏移修复 |
| [PD2172F GSI 双电芯电池信息修复（Xposed）](pd2172f-battery/notes.md) | 2026-12-11 | 双电芯容量与剩余电量显示修复 |
| [gsi-adapt / recovery-patch 的构建资源](res-pipeline/notes.md) | 2026-12-08 | 构建输入提取、合成与 release 发布 |
| [PD2172F GSI 屏下指纹录入与解锁修复](udfps-enroll/notes.md) | 2026-12-18 | 屏下指纹录入、解锁与触摸门控修复 |
| [boot-patch 与 ota2fastboot --boot](boot-patch/notes.md) | 2026-12-10 | GKI boot 注入 KernelSU 与 AVB 重签 |
| [PD2172F GSI 显示颜色模式修复（KernelSU）](display-color/notes.md) | 2026-12-17 | 显示颜色模式与 Iris 直通修复 |
| [PD2172F GSI 后置三摄与原厂属性适配（gsi-adapt props）](camera-aux/notes.md) | 2026-12-18 | 后置三摄枚举与原厂属性适配 |
| [build 目录分层与 release 单包整理](dir-layout/notes.md) | 2026-12-18 | build 目录分层与单包 release 布局 |
| [包名规范化、按功能拆 overlay 与本地密钥重建](package-naming/notes.md) | 2026-12-18 | 包名规范化、overlay 拆分与本地密钥 |
| [原厂系统分区属性对比与 gsi-adapt 适配](system-props/notes.md) | 2026-12-19 | 原厂属性差异筛选与 WFD、数据模式、默认网络模式适配 |
| [font-patch 设备来源、紧凑模块与字体更换](font-module/notes.md) | 2026-12-19 | 设备只读生成 overrides 与单字体模块，安装硬链接，开机按 sha256 校验重建 |
| [PD2172F GSI 原厂相机移植（放弃）](stock-camera/notes.md) | 2026-12-23 | 多轮移植原厂相机后放弃，清理移植产物并保留 AGC 三摄基线 |
| [PD2172F GSI 熄屏指纹图标、双击亮屏与 AOD 行为修复](aod-udfps/notes.md) | 2026-12-27 | overlay + DozeFix Xposed 模块 + udfps daemon 手势模式实现熄屏运动触发短显与 AOD 静默全黑 |
| [PD2172F GSI 熄屏指纹图标/AOD 亮度修复](fod-brightness/notes.md) | 2026-12-27 | display overlay 支持 float dimen 并抬高 config_screenBrightnessDozeFloat，修复熄屏指纹/AOD 亮度过低 |
| [PD2172F GSI 通知栏/QS 与 Launcher 流畅度优化（禁用模糊 + ShadeFix）](pd2172f-smoothness/notes.md) | 2026-12-28 | 定位 SystemUI 每帧 SettingsProvider binder 根因与 Launcher 模糊开销，新增 ShadeFix Xposed 模块并固化禁用模糊配置 |
| [PD2172F Treble Settings UI 与属性一致性（blur / IMS / camera）](pd2172f-ui-prefs/notes.md) | 2026-12-29 | 泛化偏好预置脚本，开机覆盖同步 blur、IMS 与相机偏好使 UI 与 profile 属性一致 |
| [模块构建脚本公共化与去重](modules-build-shared/notes.md) | 2026-12-29 | 抽取 Xposed APK 构建与 KernelSU zip 打包公共函数，模块 build.sh 仅保留特有参数 |
| [固件分包发布与 GSI 可选获取](firmware-gsi-fetch/notes.md) | 2026-12-29 | 独立 release 发布 1024 MiB 固件分包，新增可选固件/GSI 拉取与 GSI 变体选择 |
| [prepare-inputs 无 gh 环境支持](prepare-inputs-no-gh/notes.md) | 2026-12-29 | 无 gh 时改用 Python 直连 HTTPS 下载 release 资产，保留 gh 优先与仓库/令牌覆盖 |
| [prepare-inputs 内嵌 Python 拆分到子目录](prepare-inputs-python/notes.md) | 2026-12-29 | 将 prepare-inputs.sh 的 6 段内嵌 Python 拆为 dev/helper/prepare-inputs/ 独立脚本 |
| [dev 脚本 Python 拆分与 common 抽离](dev-helper-migration/notes.md) | 2026-12-29 | 迁移 release-archive.py，拆分 build-device/build-gsi/release-sync 内嵌 Python 并抽离 common 辅助 |
