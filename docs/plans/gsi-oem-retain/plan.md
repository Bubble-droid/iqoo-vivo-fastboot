# GSI 构建保留 oem 逻辑分区

## 问题

使用 `--gsi` 构建的包在 TWRP 的 fastbootd 中刷入时：

1. `super` 写入成功。
2. `repair_oem` 写入 `vbmeta_oem` 后重启到 fastbootd。
3. `fastboot flash oem` 失败：`No such file or directory`。

设备停在 TWRP fastbootd。`fastboot getvar partition-size:oem` 返回
`Could not open partition`，`is-logical:oem` 返回 `Partition not found`。

## 根因

`oem` 是 `super` 内的逻辑分区，不是独立物理分区。crDroid GSI 的
`skip_mount.cfg` 声明不挂载 `/oem`，`_drop_skipped()` 把它从 `super` 删除，
空间并入 `system`。新 `super` 写入后，fastbootd 中不再存在 `oem` 逻辑分区，
`repair_oem` 的 `fastboot flash oem` 无法凭空创建它，因此失败。

`vbmeta_oem` 是独立分区，不在顶层 `vbmeta` 的 chain 中；写入它本身不会失败，
但它描述的 `oem` 分区已经不存在。

## 修复

在 `_drop_skipped()` 中保留 `oem`：

- `product`、`system_ext` 等仍按 `skip_mount.cfg` 删除。
- `oem` 始终留在 `super`，约 900 KiB；刷机脚本的 `repair_oem` 仍可写入。
- 运行时不挂载 `oem`，保留它不会影响 GSI。

同时更新中英文 README 中关于 GSI 删除分区的说明。

## 验证

- 新增 `tests/test_super_skip.py`：`oem` 不被删除，空间只从其他分区回收。
- 根测试 21 项通过。
- 真实 OTA + crDroid GSI 的 `--dry-run` 输出：
  - `keeping /oem in super: the OEM repair step flashes it`
  - `super partitions` 含 `oem=900.0 KiB`
  - 仍删除 `product`、`system_ext`
- 设备侧只读确认：旧包刷入后 `oem` 逻辑分区不存在。
- 用修复后的代码重新构建整包，并从 TWRP fastbootd 进入 bootloader 执行 `flash.sh`：
  - `super` 写入成功，`fastboot flash oem` 显示 `Resizing 'oem'` 后写入成功；
  - 未清数据，设备重启后 `sys.boot_completed=1`，Android 16 GSI 正常启动。
  - `ro.vivo.oem.name` 为空，符合 GSI 不挂载 `/oem` 的预期；分区本身仍保留在 `super` 中。

## 已知限制

- 已有旧包无法原地补回 `oem`；需要重建 `super` 后重刷。

## 约束

- 不修改 `repair_oem` 的顺序。
- 不保留其他未挂载分区，只保留 `oem`。
