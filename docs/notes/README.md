# 开发记录

本目录按任务保存开发记录：每份文档包含目标、方案、实施过程、验证与结论，而不只是
最初的计划。每个任务一个目录，记录文件统一为 `<任务名>/notes.md`。文档已脱敏，
设备序列号与本机绝对路径不再保留，文中引用的构建产物可能已被清理。

| 任务 | 日期 | 状态 |
| --- | --- | --- |
| [AVB 兼容性与自签策略](avb-compat/notes.md) | 2026-11-25 | OTA 兼容性修复与 fstab-only 实验完成；自签全链、保留 verity 的方案实机验证通过 |
| [构建期文件覆盖](overrides/notes.md) | 2026-12-01 | 实现完成；路径自动映射与分区自动扩容已合并，实机验证通过 |
| [字体修补附属工具](font-patch/notes.md) | 2026-12-03 | 实现完成；补充 emoji / 符号回退，避免旗帜等 emoji 被自定义字体遮蔽；单测、构建与实机验证通过 |
| [GSI 构建的 super 逻辑分区处理](gsi-partitions/notes.md) | 2026-12-02 | 删除跳过分区并保留 oem；真实构建、AVB 与实机刷入通过 |
| [可插拔 vendor（--vendor DIR）](pluggable-vendor/notes.md) | 2026-12-02 | 实现完成；离线构建、逐字节比对与实机刷入通过 |
| [替换 recovery 分区（--recovery IMG）](recovery-arg/notes.md) | 2026-12-02 | 实现完成；单元测试与离线重签验证通过，未用真实 OTA 完整构建 |
| [iQOO 9 Pro TWRP 移植与修复](twrp-port/notes.md) | 2026-12-03 | 移植完成；触摸、亮度、电量、MTP、Wi-Fi、振动、恢复默认设置与 Wi-Fi 易失化实机验证通过 |
| [recovery-patch 工具规格与实现](recovery-patch/notes.md) | 2026-12-03 | 实现完成；离线校验、实机刷入与 TWRP 功能验证通过 |
| [gsi-adapt 机型适配层（power_profile + display）](gsi-adapt/notes.md) | 2026-12-04 | power_profile 验证通过；display 最低亮度与斜坡已解决，自动亮度拖低后不升亮暂缓 |
| [crDroid GSI 上游 README 与发布记录](crdroid-gsi/notes.md) | 2026-12-04 | 本地镜像；含 README 与 8 个 release 的更新日志与作者注意事项 |
