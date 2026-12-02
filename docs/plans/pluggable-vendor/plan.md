# 可插拔 vendor（`--vendor DIR`）计划

> 本文为本地开发记录，设备序列号与本机绝对路径已脱敏；文中构建产物可能已清理。

日期：2026-12-01 至 2026-12-02
状态：实现完成；离线构建、逐字节比对与实机刷入验证通过
提交：`ad8077d`
任务目录：`.agents/works/pluggable-vendor/`（work 产物已清理）

## 1. 目标

在 `ota2fastboot` 中增加 `--vendor DIR`，与 `--gsi` 对称：用一个目录里的
`vendor.img` / `vendor_dlkm.img` / `odm.img` 整体替换 OTA 的对应逻辑分区，
其余分区保留 OTA 原样。

这样可以在不重打 OTA、不手工拼 `super` 的前提下，把一套配套的 vendor 层
（例如 A15 海外包的三件）换进目标构建。

## 2. 设计

### 2.1 CLI

```
--vendor DIR    DIR 下可含 vendor.img / vendor_dlkm.img / odm.img
                缺的保留 OTA 原样；镜像可为 sparse，按需展开
                需要 --avb-key，不能与 --keep-avb / --no-super 同用
```

### 2.2 语义

- 只替换 `DIR` 里实际存在的镜像，其余分区不动。
- 分区大小：按镜像 `data_size + hashtree + 余量` 计算，超出 OTA 计划值时增长。
- AVB：走现有 `resign_chain`，与 `--gsi` 共用同一条重签链。
- 与 `--overrides` 可叠加：先替换整体镜像，再应用 overlay。
- 不带 `--vendor` 时行为与改动前完全一致。

### 2.3 模块

- 新增 `ota2fastboot/blobs.py`：`BlobImage`、`inspect_blobs()`。
- 复用 `gsi.py` 的探测工具（`_is_sparse`、`_footer_data_size`、`_filesystem`）。
- `builder.py`：`SuperPlan` 增加 `blobs` 字段；`extract_partitions` 优先用 blob 镜像。
- `cli.py`：参数解析与互斥校验。
- 报告与 `meta/build.json` 记录 vendor 来源。

## 3. 实施

- [x] `cli.py` 增加 `--vendor`
- [x] 新增 `blobs.py`（探测 + 大小计算）
- [x] `builder.py` 集成（校验、plan、extract）
- [x] `--dry-run` 输出替换计划
- [x] 报告 / `meta/build.json` 记录 vendor 来源
- [x] 单元测试 `tests/test_blobs.py`（8 项）
- [x] 文档：`README.md` / `README.en.md` / 工具 README

## 4. 验收与结果

- `--dry-run` 能列出将替换的分区与大小：通过。
- 用 A15 海外 OTA 自己解出的三件回填：
  - `verify.sh` 通过；
  - `super` 内对应分区与源镜像逐字节一致。
- 不带 `--vendor` 的 dry-run 输出与改动前一致。
- 实机刷入验证通过。

## 5. 验证边界

- 实机验证使用配套的 vendor 三件套；混用不同来源的单件不在验证范围内。
- 三件来自同一个 `super`，版本配套，应一起替换；只换 `vendor` 不换
  `vendor_dlkm` 会导致触摸、振动等内核模块不匹配。

## 6. 产物

- 提交：`ad8077d`（`blobs.py`、`builder.py`、`cli.py`、`tests/test_blobs.py`、中英文 README）。
- 示例目录 `.agents/works/pluggable-vendor/vendor-a15-ex/` 保存从
  `PD2172F_EX_A_15.3.19.0.W30.V000L1` 提取的三件镜像及其校验值；
  归档后如不再需要可删除，OTA 原件不受影响。
