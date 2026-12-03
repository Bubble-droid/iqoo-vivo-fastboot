# 开发计划与实验记录

本目录保存开发过程中的计划、实验和验证记录。每个任务一个目录，计划文件统一为
`<任务名>/plan.md`；文档已脱敏，设备序列号与本机绝对路径不再保留，文中引用的
构建产物可能已被清理。

| 任务 | 日期 | 状态 |
| --- | --- | --- |
| [AVB 兼容性与剥离](avb-compat/plan.md) | 2026-11-24 | Phase 1-5 完成 |
| [Fstab-only / stock-vbmeta 对照实验](fstab-only-test/plan.md) | 2026-11-25 | 实验完成，结论已合并 |
| [构建期文件覆盖](overrides/plan.md) | 2026-11-30 | 实现完成，实机验证通过 |
| [overrides 路径映射与自动扩容](overrides-path-grow/plan.md) | 2026-12-01 | 实现完成，实机验证通过 |
| [字体修补附属工具](font-patch/plan.md) | 2026-12-01 | 实现完成；构建、AVB 与实机刷入通过，字体显示正常 |
| [GSI 构建删除未挂载分区](gsi-drop-skipped-partitions/plan.md) | 2026-12-01 | 实现完成；真实构建、AVB 与实机刷入通过 |
| [可插拔 vendor（--vendor DIR）](pluggable-vendor/plan.md) | 2026-12-02 | 实现完成；离线构建、逐字节比对与实机刷入通过 |
| [替换 recovery 分区（--recovery IMG）](recovery-arg/plan.md) | 2026-12-02 | 实现完成；单元测试与离线重签验证通过，未用真实 OTA 完整构建 |
| [iQOO 9 Pro TWRP 移植与修复](twrp-port/plan.md) | 2026-12-03 | 移植完成；触摸、亮度、电量、MTP、Wi-Fi、振动、恢复默认设置与 Wi-Fi 易失化实机验证通过；`recovery-patch` 已实现 |
| [拆分 dev/build.sh 的个人默认值](build-wrapper/plan.md) | 2026-12-02 | 实现完成；通用封装、本地默认值与缺失输入已就绪，未跑完整构建 |
| [GSI 构建保留 oem 逻辑分区](gsi-oem-retain/plan.md) | 2026-12-02 | 修复完成；重建整包并从 bootloader 实机刷入通过，GSI 正常启动 |
