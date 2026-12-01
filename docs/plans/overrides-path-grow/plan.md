# overrides 路径自动映射与动态分区自动扩容计划

> 本文为本地开发记录，设备序列号与本机路径已脱敏；文中构建产物路径可能已清理。

日期：2026-11-30
状态：实现完成，实机刷入并开机验证通过
任务目录：`.agents/works/overrides-path-grow/`（work 产物已清理）

## 1. 目标

1. system-as-root 构建（含 GSI）自动把直观的覆盖路径映射到镜像内的实际路径：
   - `overrides/system/fonts/...` -> 镜像 `system/fonts/...`
   - GSI 根目录 `/product` 指向 `/system/product` 时，`overrides/product/...` -> `system` 镜像的 `system/product/...`
   - `/system_ext` 同理。
   - 非 system-as-root、以及根目录是真实目录的分区保持原行为。
   - 已写成 `system/...` 的路径不再重复加前缀，兼容旧布局。
2. 覆盖目标在 `super` 剩余空间内自动扩容，避免 ext4 写满后静默产生零洞，也允许 EROFS 重建后超过原大小。
   - 默认开启。
   - 增加 `--no-grow-overrides` 拒绝扩容，空间不足时明确报错。
   - 扩容同时预留 AVB hashtree / footer 空间，避免签名阶段失败。

## 2. TODO

- [x] 探测 system 镜像布局：system-as-root、根目录符号链接重定向。
- [x] 实现覆盖计划重映射，覆盖文件、目录、`.replace`、`.remove`、`remove.txt`、`replace.txt`。
- [x] ext4 写前容量检查：按当前空闲块估算，必要时先扩到已有分区大小，再在 super 余量内扩大分区。
- [x] EROFS 重建后超过原大小时按需扩容。
- [x] 接入 builder、CLI、报告与构建日志。
- [x] 合成镜像测试路径映射、扩容、拒绝扩容。
- [x] 用真实 GSI / 覆盖源复测空间不足场景。
- [x] 更新中英文 README 与 `__init__` 文档。
- [x] 提交（`1efc121 feat(overrides): map system-as-root paths and grow partitions`）。
- [x] 实机刷入并开机验证：覆盖文件在目标路径生效。

## 3. 设计要点

- 路径映射在分区镜像提取之后执行，因为需要读取真实 system 镜像布局。
- 目标路径以镜像内路径为准；报告与 `meta/build.json` 记录映射后的分区和路径。
- ext4 扩容分两级：
  1. 文件小于已分配分区大小时，先扩到分区大小（GSI 常见），给文件系统增加可用块。
  2. 仍不足时，在 `device_size - 其它分区 - 元数据预留` 范围内扩大逻辑分区。
- 扩容后的分区大小写回 `plan.sizes`，后续 hashtree、`lpmake`、报告统一使用新值。
- AVB 预留按 avbtool 的实际规则计算：`MAX_VBMETA_SIZE` 64 KiB + `MAX_FOOTER_SIZE` 4 KiB + 按整个分区估算的 hashtree；新分区大小用 `_min_avb_partition_size()` 反推，避免 ext4 文件系统越过分区可用数据上限。

## 4. 验证

- 合成 ext4：小分区写大文件，默认扩容后哈希一致；`--no-grow-overrides` 明确失败。
- 合成 system-as-root 布局：根目录含 `system/build.prop`，验证 `fonts/...` 映射到 `system/fonts/...`。
- 合成 GSI 布局：根目录 `/product -> /system/product`、`/system_ext -> /system/system_ext`，验证分区覆盖被搬到 system。
- 合成 EROFS：重建后超过原分区时自动扩容；`--no-grow-overrides` 明确失败。
- 真实 GSI：`porsche-none.ttf`（63,266,988 B）写到 `overrides/system/fonts/`，映射到 `system/fonts/`，3.2 GiB system 分区成功；回读 SHA-256 一致，`/fonts` 不存在，`e2fsck -fn` 干净。
- AVB：`avbtool add_hashtree_footer` 接受扩容后的 ext4 / EROFS 测试镜像；最终包内 `system.img` 的 `avbtool verify_image` 通过。
- 真实构建：`bash .agents/scripts/build.sh` 完成，53 个文件、7.2 GiB；从 `super.img` 解出的 `system.img` 为 3,393,077,248 B，`e2fsck -fn` 干净，字体哈希一致，AVB hashtree 校验通过，`verify.sh` 通过。
- 实机：完整包刷入后正常开机，覆盖文件在目标路径生效。

## 5. 风险与待确认

- 自动重定向 product/system_ext 依赖 system 根目录符号链接；若某机型根目录是真实目录但实际分区未挂载，仍会写原分区。
- 扩容会改变 super 布局，跨版本刷机时需整套分区一起刷。
- EROFS 扩容只扩大声明分区大小，镜像本身仍按实际数据大小打包。
- 字体配置应放在 `overrides/system/etc/`；放进 `overrides/system/fonts/` 的 XML 只会落到 `/system/fonts/`，不会影响字体映射。
- 实机验证只覆盖本机 crDroid GSI 场景；其他机型或 ROM 的根目录布局与 super 余量仍需单独确认。
