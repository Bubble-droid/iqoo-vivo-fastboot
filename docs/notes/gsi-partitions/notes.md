# GSI 构建的 super 逻辑分区处理

> 本文为本地开发记录，设备序列号与本机路径已脱敏；文中构建产物路径可能已清理。

日期：2026-12-01 17:24 ~ 2026-12-02 23:30
状态：实现完成；真实 OTA + crDroid GSI 构建、AVB 校验与实机刷入通过。
合并来源：原 `gsi-drop-skipped-partitions` 与 `gsi-oem-retain` 两份记录。

## 1. 背景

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

AOSP first-stage init 在 `SwitchRoot` 后调用 `SkipMountingPartitions`，按该文件从
fstab 删除匹配项。实机确认 `product`、`system_ext`、`oem` 的 mapper 设备存在但未挂载，
运行时的 `/product`、`/system_ext` 来自 GSI 内嵌的 `/system/product`、
`/system/system_ext`。

OTA 仍把 `product`（约 1.4 GiB）、`system_ext`（约 285 MiB）、`oem`（约 0.9 MiB）
放进 `super`，这些空间不会被挂载，属于浪费。

## 2. 最终行为

- 从原始 GSI 镜像读取 `skip_mount.cfg`，按 AOSP glob 语义匹配逻辑分区挂载点。
- GSI 构建时从 `super` 计划中删除被跳过且 OTA 提供的逻辑分区，
  但始终保留 `system` 与 `oem`。
- 释放出的字节数全部分配给 `system` 逻辑分区。
- `vbmeta_system` 重建时不再引用已删除分区的 hashtree descriptor。
- `--overrides` 仍可写被删除分区的文件：`detect_layout` 会把它们重定向到 GSI 的
  `/system/<name>`（存在内嵌目录时）。
- 提供 `--keep-skipped-partitions` 保留旧布局。
- 不改变非 GSI 构建行为。

### 为什么保留 oem

`oem` 是 `super` 内的逻辑分区，不是独立物理分区。刷机脚本在写完 `vbmeta_oem`
后会执行 `repair_oem`，用 `fastboot flash oem` 写入 OEM 修复镜像。
如果构建时把 `oem` 从 `super` 删除，fastbootd 中不再存在该逻辑分区，
`fastboot flash oem` 会报 `No such file or directory`，设备停在 fastbootd。

保留 `oem`（约 900 KiB）不影响 GSI：`skip_mount.cfg` 仍让运行时跳过挂载它。
这是对早期“删除所有被跳过分区”行为的修正。

## 3. 实现

- `ota2fastboot/overrides.py`：`detect_gsi_skipped_partitions()` 与 glob 匹配。
- `ota2fastboot/builder.py`：
  - `SuperPlan.dropped`、`_drop_skipped()`；
  - raw / sparse 两阶段探测；
  - `--keep-skipped-partitions`；
  - overrides 允许集、日志与 JSON；
  - `oem` 始终保留。
- `ota2fastboot/avb.py`：`vbmeta_system` 只包含仍存在的分区 descriptor。
- `ota2fastboot/cli.py`：新增 `--keep-skipped-partitions`。
- `ota2fastboot/report.py`：BUILD.md / 包内 README 说明删除与空间去向。
- `README.md`、`README.en.md`：更新 GSI 行为、选项表与限制。

设计取舍：

- 只信任 GSI 镜像内的 `skip_mount.cfg`，不根据机型或 OTA 猜分区。
- raw GSI 在 `plan_super` 前探测；sparse GSI 在展开后探测
  （dry-run 下无法探测，保持所有分区并明确日志）。
- 被跳过的 `system` 永不删除；只删除计划中实际存在的非 `system` 分区。
- 释放空间 = 被删分区大小之和，直接加到 `system` 分区大小；不额外做 ext4 扩容。

## 4. 验证

### 4.1 dry-run

- 识别 `/oem`、`/product`、`/system_ext`。
- `super` 仅剩 `odm`、`system`、`vendor`、`vendor_dlkm`、`vgc`。
- `system` 从 3,393,077,248 增至 5,245,550,592 字节。
- `--keep-skipped-partitions` 恢复原始 8 个分区布局。

### 4.2 真实构建

- 带 `--overrides ./overrides` 构建通过。
- `vbmeta_system` 只剩 `odm`、`system`、`vendor`、`vendor_dlkm` 的 hashtree descriptor。
- AVB 自校验 `verified: true`。
- `super.img` 展开 14.0 GiB，5 个分区。

### 4.3 实机

- 早期“删除 oem”的包在 TWRP fastbootd 中刷入时：
  `super` 写入成功，`repair_oem` 写入 `vbmeta_oem` 后重启到 fastbootd，
  `fastboot flash oem` 失败，设备停在 fastbootd。
- 修复为保留 `oem` 后重建整包，从 TWRP fastbootd 进入 bootloader 执行 `flash.sh`：
  - `super` 写入成功；
  - `fastboot flash oem` 显示 `Resizing 'oem'` 后写入成功；
  - 未清数据，重启后 `sys.boot_completed=1`，Android 16 GSI 正常启动；
  - `ro.vivo.oem.name` 为空，符合 GSI 不挂载 `/oem` 的预期。

### 4.4 测试

- 新增 `tests/test_super_skip.py`：`oem` 不被删除，空间只从其他分区回收。
- 根测试 21 项通过。
- `python3 -m compileall -q ota2fastboot common` 通过。

## 5. 已知限制与风险

- 已有旧包无法原地补回 `oem`；需要重建 `super` 后重刷。
- 若某 GSI 的 `skip_mount.cfg` 列了 `/vendor` 等关键分区，删除后是否仍可开机
  取决于 GSI 是否自带替代内容；这是 AOSP 语义，crDroid GSI 已实机验证，
  其他 GSI 仍需确认。
- OEM 修复镜像仍照常打包，`repair_oem` 逻辑不变；保留 `oem` 后该步骤继续可用。
- sparse GSI 在 dry-run 下无法探测，可能低估删除收益。
- 其他机型、其他 GSI 与长期运行稳定性未验证。
- 不修改 `repair_oem` 的顺序；不保留其他未挂载分区，只额外保留 `oem`。

## 6. 时间线

1. 2026-12-01：实现删除 `skip_mount.cfg` 跳过的逻辑分区，空间并入 `system`；
   dry-run、真实构建与实机刷入通过。
2. 2026-12-02：实机发现删除 `oem` 后 `repair_oem` 失败；改为始终保留 `oem`，
   重建整包并从 bootloader 实机刷入通过。
