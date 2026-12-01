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
| [字体修补附属工具](font-patch/plan.md) | 2026-12-01 | 实现完成，构建与 AVB 验证通过；混合来源 product/system_ext 修正完成；实机刷入待确认 |
| [GSI 构建删除未挂载分区](gsi-drop-skipped-partitions/plan.md) | 2026-12-01 | 实现完成，真实构建与 AVB 验证通过；实机刷入待确认 |
