# 任务记录

本目录按任务保存任务记录：每份文档包含目标、方案、实施过程、验证与结论，而不只是
最初的计划。每个任务一个目录，记录文件统一为 `<任务名>/record.md`。文档已脱敏，
设备序列号与本机绝对路径不再保留，文中引用的构建产物可能已被清理。

下表只作简单索引：每行只写一句话概括，已有条目不在后续改动时更新或追加细节，
只有新增任务线首篇 `record.md` 时才追加一行。

| 任务 | 日期 | 摘要 |
| --- | --- | --- |
| [AVB 兼容性与自签策略](avb-compat/record.md) | 2026-11-25 | 保留 verity 的自签 AVB 方案与 OTA 兼容性处理 |
| [构建期文件覆盖](overrides/record.md) | 2026-12-01 | overrides 路径映射与分区自动扩容 |
| [字体修补附属工具与紧凑字体模块](font-patch/record.md) | 2026-12-01 ~ 2026-12-19 | 字体 overrides、emoji/GMS 回退、设备只读来源与单字体模块 |
| [GSI 构建的 super 逻辑分区处理](gsi-partitions/record.md) | 2026-12-02 | 删除跳过 super 分区并保留 oem |
| [第三方 recovery 移植、recovery-patch 与 --recovery](recovery-port/record.md) | 2026-12-02 ~ 2026-12-03 | TWRP 移植修复、recovery 修补工具与 OTA recovery 替换 |
| [gsi-adapt 机型适配层（power_profile + display + ims）](gsi-adapt/record.md) | 2026-12-08 | GSI 机型资源、亮度与 IMS 适配 |
| [PD2172F GSI 自动亮度修复（Xposed）](pd2172f-brightness/record.md) | 2026-12-10 | 自动亮度曲线归一化与用户偏移修复 |
| [PD2172F GSI 双电芯电池信息修复（Xposed）](pd2172f-battery/record.md) | 2026-12-11 | 双电芯容量与剩余电量显示修复 |
| [构建输入、目录布局与 release 流水线](build-pipeline/record.md) | 2026-12-08 ~ 2026-12-29 | 构建资源、目录与单包 release、固件/GSI 拉取及 dev helper 拆分 |
| [PD2172F 屏下指纹、熄屏 AOD 与图标亮度](udfps-aod/record.md) | 2026-12-09 ~ 2026-12-28 | UDFPS 录入解锁、DozeFix AOD 行为与熄屏图标亮度修复 |
| [boot-patch 与 ota2fastboot --boot](boot-patch/record.md) | 2026-12-10 | GKI boot 注入 KernelSU 与 AVB 重签 |
| [PD2172F GSI 显示颜色模式修复（KernelSU）](display-color/record.md) | 2026-12-17 | 显示颜色模式与 Iris 直通修复 |
| [PD2172F gsi-adapt 相机、原厂属性与 TrebleApp 偏好](gsi-adapt-props/record.md) | 2026-12-18 ~ 2026-12-29 | 后置三摄与原厂属性适配、属性审计及 Treble Settings 偏好同步 |
| [包名规范化、按功能拆 overlay 与本地密钥重建](package-naming/record.md) | 2026-12-18 | 包名规范化、overlay 拆分与本地密钥 |
| [PD2172F GSI 原厂相机移植（放弃）](stock-camera/record.md) | 2026-12-23 | 多轮移植原厂相机后放弃，清理移植产物并保留 AGC 三摄基线 |
| [PD2172F GSI 通知栏/QS 与 Launcher 流畅度优化（禁用模糊 + ShadeFix）](pd2172f-smoothness/record.md) | 2026-12-28 | 定位 SystemUI 每帧 SettingsProvider binder 根因与 Launcher 模糊开销，新增 ShadeFix Xposed 模块并固化禁用模糊配置 |
| [模块构建脚本公共化与去重](modules-build-shared/record.md) | 2026-12-29 ~ 2026-12-31 | 抽取 Xposed APK 构建与 KernelSU zip 打包公共函数，模块 build.sh 仅保留特有参数 |
| [PD2172F GSI 手电筒亮度调节与状态同步（Xposed + KernelSU）](pd2172f-flashlight/record.md) | 2026-12-30 | 开放 10 档亮度、同步三处开关，并修复 LED trigger 解绑导致的相机/手电筒回归 |
| [最终构建产物与实机环境的异常进程排查](device-audit/record.md) | 2026-12-30 | 解包最终 fastboot 产物与设备运行态交叉比对，确认无原厂监测/上报类驻留组件 |
