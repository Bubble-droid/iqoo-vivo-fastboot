# 为 ota2fastboot 增加 --recovery

## 目标

增加 `--recovery IMG`，与 `--gsi` / `--vendor` 对等：用给定镜像替换 OTA 的物理
`recovery` 分区，自动展开 sparse、按 OTA recovery 分区大小校验、用 `--avb-key`
重算 hash footer，并让产物中的刷机脚本写入该镜像。

## 现状

- `firmware.py` 的 `FIRMWARE_MAP` 已把 `recovery.img` 复制到 `firmware-update/`，
  `SAFE_PARTITIONS` 已包含 `recovery`，刷机脚本已经会写 recovery。
- `resign_chain()` 只重签 `boot`、`dtbo`、`vendor_boot`，不处理 recovery。
- 实测本机产物的顶层 `vbmeta` chain 只有 `boot`、`dtbo`、`vbmeta_system`、
  `vendor_boot`，recovery 不在 chain 内；实现仍按“可能被 chain”处理，替换后重签，
  若存在 recovery chain 会自动换用自建公钥。

## 实现

1. 新模块 `ota2fastboot/recovery.py`
   - `RecoveryImage(source, image, sparse, data_size, partition_size, signed)`。
   - `inspect_recovery(path, stock, log)`：接受文件或含 `recovery.img` 的目录；
     识别 sparse；raw 优先读 AVB footer 的 original_image_size；校验展开后数据不
     超过 OTA recovery 分区大小。
   - `prepare_recovery(info, target, log)`：复制或 `simg2img` 展开到 `.raw/`，
     不修改输入。
2. CLI：新增 `--recovery IMG`，帮助文本与 `--vendor` 对齐。
3. builder：
   - 参数脱敏。
   - 校验：需要 `--avb-key`，不能与 `--keep-avb` 同用；不限制 `--no-super`，
     因为 recovery 不在 `super` 内。
   - 复制物理镜像后、AVB 校验前保持 OTA recovery；校验通过后再替换
     `firmware-update/recovery.img`，并更新 `firmware_copied` 的 recovery 记录。
   - `resign_chain(..., recovery=..., recovery_size=...)` 重算 recovery hash footer。
   - `build.json` / `BUILD.md` 增加 recovery 信息。
4. `resign_chain`：新增可选参数；若顶层 `vbmeta` 有 recovery chain，沿用现有
   `report["signed"]` 机制改用自建 key。
5. 文档：根 `README.md` / `README.en.md` 功能、选项表、示例、构建校验；
   `ota2fastboot/__init__.py`；`tools/recovery-patch/README.md` 增加衔接说明。
6. 测试：`tests/test_recovery.py` 覆盖 inspect / 目录 / sparse / AVB footer /
   超大镜像 / 缺失路径 / prepare 复制与自覆盖保护。

## 验证

- `python3 -m unittest discover -s tests`：19 项通过（含新增 11 项）。
- `python3 -m py_compile ota2fastboot/*.py`：通过。
- 用现有 96 MiB recovery 镜像与临时 2048 位 key 实测：
  `inspect_recovery` → `prepare_recovery` → `_resign_hash_image` 后
  `avbtool verify_image` 通过，输出仍为 100663296 字节。
- 用最小伪 OTA 验证拒绝路径：
  `--recovery --keep-avb` 与 `--recovery` 无 `--avb-key` 均按预期报错。
- 未用真实 OTA 完整构建，也未实机刷入；完整构建需重新提供 OTA 目录。

## 约束

- 未改动 `--gsi` / `--vendor` / `--overrides` 现有行为。
- 分区大小来自 OTA 的 `recovery.img`，不写死机型或大小。
- 输入镜像不被修改。
