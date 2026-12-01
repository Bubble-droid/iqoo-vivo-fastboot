# GSI 构建：删除 skip_mount 跳过的逻辑分区

状态：实现、真实构建与实机刷入完成。

## 验证结果

- `python3 -m compileall -q ota2fastboot common`：通过。
- 真实 OTA + crDroid GSI `--dry-run`：识别 `/oem`、`/product`、`/system_ext`，
  `super` 仅剩 `odm`、`system`、`vendor`、`vendor_dlkm`、`vgc`；
  `system` 从 3,393,077,248 增至 5,245,550,592 字节。
- `--keep-skipped-partitions` dry-run：恢复原始 8 个分区布局。
- 真实构建（带 `--overrides ./overrides`）：通过；`vbmeta_system` 只剩
  `odm`、`system`、`vendor`、`vendor_dlkm` 的 hashtree descriptor；
  AVB 自校验 `verified: true`；`super.img` 展开 14.0 GiB，5 个分区。
- 实机：用 `dev/build.sh` 先运行 font-patch 生成 Porsche 字体 overrides，
  再构建完整线刷包并刷入，成功进入系统。

## 背景

crDroid GSI 内 `/system/system_ext/etc/init/config/skip_mount.cfg` 列出：

```
/oem
/product
/system_ext
/oem/*
/product/*
/system_ext/*
/system/*
/mnt/vendor/my_manifest
/my_manifest
```

AOSP first-stage init 在 `SwitchRoot` 后调用 `SkipMountingPartitions`，按该文件从 fstab
删除匹配项。实机确认 `product`、`system_ext`、`oem` 的 mapper 设备存在但未挂载，
运行时的 `/product`、`/system_ext` 来自 GSI 内嵌的 `/system/product`、
`/system/system_ext`。

当前构建仍把 OTA 的 `product`（约 1.4 GiB）、`system_ext`（约 285 MiB）、
`oem`（约 0.9 MiB）放进 `super`，这些空间不会被挂载，属于浪费。

## 目标

- 从原始 GSI 镜像读取 `skip_mount.cfg`，按 AOSP glob 语义匹配逻辑分区挂载点。
- GSI 构建时从 `super` 计划中删除被跳过且 OTA 提供的逻辑分区。
- 把释放出的字节数全部分配给 `system` 逻辑分区。
- `vbmeta_system` 重建时不再引用已删除分区的 hashtree descriptor。
- `--overrides` 仍可写被删除分区的文件：`detect_layout` 会把它们重定向到 GSI 的
  `/system/<name>`（存在内嵌目录时）。
- 提供 `--keep-skipped-partitions` 保留旧行为。
- 更新 JSON、BUILD.md、包内 README、根 README 中英文。
- 不改变非 GSI 构建行为。

## 决定

- 只信任 GSI 镜像内的 `skip_mount.cfg`，不根据机型或 OTA 猜分区。
- raw GSI 在 `plan_super` 前探测；sparse GSI 在展开后探测（dry-run 下无法探测，
  保持所有分区并明确日志）。
- 被跳过的 `system` 永不删除；只删除计划中实际存在的非 `system` 分区。
- 释放空间 = 被删分区大小之和，直接加到 `system` 分区大小；不额外做 ext4 扩容。
- `oem` 从 `super` 删除后仍打包 OEM 修复镜像，`repair_oem` 逻辑不变。

## 实施清单

- [x] `ota2fastboot/overrides.py`：新增 `detect_gsi_skipped_partitions()` 与 glob 匹配。
- [x] `ota2fastboot/builder.py`：`SuperPlan.dropped`；`_drop_skipped()`；raw/sparse 两阶段探测；
      `--keep-skipped-partitions`；overrides 允许集；日志与 JSON。
- [x] `ota2fastboot/avb.py`：`vbmeta_system` 只包含仍存在的分区 descriptor。
- [x] `ota2fastboot/cli.py`：新增 `--keep-skipped-partitions`。
- [x] `ota2fastboot/report.py`：BUILD.md / 包内 README 说明删除与空间去向。
- [x] `README.md`、`README.en.md`：更新 GSI 行为、选项表与限制。
- [x] 验证：`python3 -m compileall`；真实 OTA + crDroid GSI `--dry-run`；真实构建通过；实机刷入并进入系统。

## 验证计划

```bash
python3 -m compileall -q ota2fastboot common
python3 ota2fastboot.py <OTA> --gsi <GSI> --avb-key ~/.config/iqoo-vivo-fastboot/avb.pem \
  --dry-run --output .agents/works/gsi-drop-skipped-partitions/tmp/dry-run
```

预期：

- 日志出现 `GSI skip_mount.cfg ... /oem, /product, /system_ext`；
- `super partitions` 不再含 `product`、`system_ext`、`oem`；
- `system` 增加约 1.72 GiB；
- `--keep-skipped-partitions` 时恢复旧布局。

## 风险

- 若某 GSI 的 `skip_mount.cfg` 列了 `/vendor` 等关键分区，删除后是否仍可开机取决于 GSI
  是否自带替代内容；这是 AOSP 语义，crDroid GSI 已实机验证，其他 GSI 仍需确认。
- `oem` 删除后 `vbmeta_oem` 仍单独打包，修复脚本行为未变。
- sparse GSI 在 dry-run 下无法探测，可能低估删除收益。
- 已实机刷入一次；其他机型、其他 GSI 与长期运行稳定性未验证。
