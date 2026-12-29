# ota2fastboot 分区文件覆盖（overrides）

> 本文为本地开发记录，设备序列号与本机路径已脱敏；文中构建产物路径可能已清理。

日期：2026-11-30 17:35（主体）、2026-12-01 13:42（路径映射与扩容）
状态：实现完成，实机验证通过，文档已更新
任务目录：`.agents/works/overrides/`

## 1. 目标

给 `ota2fastboot` 增加“构建期文件覆盖”能力，类似 Magisk 模块的文件替换，但直接写入分区镜像，随 AVB 一起签名：

- 从 `--overrides DIR` 读取覆盖源；
- 按分区子目录组织：`overrides/system/...`、`overrides/product/...` 等；
- 目标目录不存在时自动创建；
- 目录内标记文件：
  - `.replace`：用覆盖目录完整替换目标目录；
  - `.remove`：删除目标目录；
- 顶层可选清单：
  - `remove.txt`：每行一个要删除的目录路径；
  - `replace.txt`：每行一个要整体替换的目录路径；
- 覆盖后显式修正目录/文件权限、属主，以及适用时的 SELinux 标签；
- 更新根 `README.md` / `README.en.md`，写清生效范围、目录结构、限制；
- 修改过的分区必须重算 hashtree、重建 `vbmeta_system`、重签上层 `vbmeta`；
- 默认不改原 OTA、不刷机；先用 `--dry-run` 验证。

基线构建命令：

```bash
python3 -m ota2fastboot \
  ./.android/firmwares/update-full/PD2172F_EX_A_15.3.19.0.W30.V000L1-update-full \
  --gsi ./.android/gsi/cr-droid/crDroid-12.12-GSI_treble_arm64-ab-GAPPS-20260922.img \
  --avb-key ~/.config/iqoo-vivo-fastboot/avb.pem \
  --output ./out/PD2172F_EX_A_15.3.19.0.W30.V000L1-crdroid-gsi-fastboot/
```

## 2. 已确认的现状

### 2.1 构建流程（`ota2fastboot/builder.py`）

当前顺序：

1. `extract_partitions()`：把动态分区解到 `out/.raw/<name>.img`；有 `--gsi` 时 `system` 用展开后的 GSI；
2. `extract_oem_variants()`；
3. `fsck_images()`：只检查 ext4；
4. `verify_chain()`：验证原始 AVB 链；
5. `patch_images()`：改 `boot` / `vendor_boot` / `vendor` 的 fstab；
6. `resign_chain()`：按 `modified` 重算 hashtree、重建 `vbmeta_system`、重签；
7. `assemble_super()`：`lpmake` 生成 `super.img`；
8. 报告 / 清单 / 脚本。

覆盖注入点：`extract_partitions()` 之后、`fsck_images()` 之前。覆盖修改的分区要并入 `modified`，并让 `assemble_super()` 禁止复用旧 `super.img`。

### 2.2 AVB 可改范围

内容可改并重签：

- `system`
- `system_ext`
- `product`
- `vendor`
- `vendor_dlkm`
- `odm`

`vgc` / `oem` 不在此次覆盖范围（`vbmeta_oem` 保持原厂签名；`vgc` 虽有 `vbmeta_vgc`，但先不开放，避免扩大范围）。

`boot` / `dtbo` / `vendor_boot` 不是本功能的覆盖目标；它们的内容修改由现有 fstab 逻辑处理。

### 2.3 文件系统类型（关键发现）

本机 A15 OTA（`PD2172F_EX_A_15.3.19.0.W30.V000L1`）：

| 分区 | 文件系统 | 说明 |
| --- | --- | --- |
| `system`（OTA 原始） | EROFS | `system.new.dat` 解出后为 EROFS |
| `odm` | EROFS | 已实测 |
| `vendor_dlkm` | EROFS | 已实测 |
| `product` / `system_ext` / `vendor` | EROFS（预期） | 同批 OTA，需逐个确认 |
| `system`（`--gsi` 后） | ext4 | crDroid GSI 实测 ext4 |

因此：

- `--gsi` 场景下，覆盖 `system` 是 ext4 写入；
- 其余动态分区是 EROFS，必须支持 EROFS，否则功能只能用于 GSI `system`，不满足“允许分区”的要求。

### 2.4 ext4 写入可行性（已验证）

`debugfs` 1.47.4 已具备：

- `mkdir` / `rm` / `rmdir` / `unlink`
- `write`（任意大小，不能覆盖已存在文件，需先删除）
- `symlink <目标> <链接路径>`
- `ln <源> <目标>`（硬链接）
- `sif <路径> mode 0100644`、`uid 0`、`gid 0`
- `ea_set <路径> security.selinux <标签>`（无需 root）
- `ea_list` / `ea_get`

实测结论：

- `ea_set` 可写入 `security.selinux`；
- `mkdir` 默认 `0755`、uid/gid 0；
- `write` 后可用 `sif` 修正 mode/uid/gid；
- `ln` 不更新 inode link count，必须 `e2fsck -fy` 修正；
- `rm` 对多硬链接文件可能直接释放 inode（有风险）；覆盖已有文件时应先看 link count，必要时用 `unlink` 再让 `e2fsck -fy` 清理孤儿 inode；
- `debugfs -w -f cmdfile image` 可批量执行，但失败命令不一定让进程返回非零，需要写后校验或解析输出。

### 2.5 EROFS 写入难点

- 现有 `ErofsImage.write_data()` 只能做“同大小”文件内容替换，不能创建新文件/目录、不能改大小。
- `mkfs.erofs` 1.9.4 支持“重建模式”：SOURCE 为一个或多个 EROFS 镜像时，可 `--clean=data` 合并成新的自包含镜像。
- `mkfs.erofs --file-contexts=FILE` 在本机 man page 有写，但实际二进制未编译 SELinux 支持，直接报 `unrecognized option`。
- `fsck.erofs --extract --xattrs --preserve` 以普通用户运行会：
  - 无法 chown（警告后继续）；
  - 无法设置 `security.selinux`（提取后 `getfattr` 看不到标签）。
- 直接“整树解包 + `mkfs.erofs` 重建”会丢失 SELinux 标签和文件 capabilities，风险高。
- 用户命名空间 `unshare -Ur` 下：
  - `setcap` 可以成功；
  - `setfattr -n security.selinux` 仍然 `Operation not permitted`。

因此 EROFS 方案需要保留原镜像 xattr。已验证的可行路线（见 2.8、2.9）：

1. `avbtool erase_footer` 去掉 AVB footer；
2. `fsck.erofs --extract=DIR --preserve-perms --no-preserve-owner` 解出整棵树（内容、权限、符号链接由 C 工具处理）；
3. 用自写 EROFS xattr 读取器从原镜像取每个路径的 uid/gid、mode、xattr；
4. 用带 PAX `SCHILY.xattr.*` 的 tar 重新打包（二进制 capability 也支持）；
5. `mkfs.erofs -zlz4hc -C65536 --tar=f` 生成新镜像；
6. `fsck.erofs -p` + 抽查内容/xattr/体积；
7. 由现有 `resign_chain()` 按分区大小重算 hashtree、重签。

`mkfs.erofs` 的 rebuild 模式（`--clean=data 原镜像 层镜像`）虽然理论更省事，但本机 1.9.4 实测直接报 `compressed files not yet supported`，不能用于本 OTA 的压缩 EROFS，故放弃。

### 2.8 EROFS 重建原型（已验证）

`.agents/works/overrides/probe/erofs_rebuild.py` 已跑通 `odm`：

- 原镜像 839680 B（含 AVB footer），数据 741376 B；
- 重建后 593920 B，`fsck.erofs -p` 通过；
- 覆盖 `/etc/passwd` 内容生效；
- 新文件 `/etc/added.txt` 自动继承 `/etc` 的 `vendor_configs_file` 标签；
- 原 `/etc/build.prop` 的 mode `0600` 保留；
- `/etc/selinux/precompiled_sepolicy` 的压缩数据和 `sepolicy_file` 标签保留；
- 体积小于原数据区，可放回原分区并重签。

### 2.9 xattr / capability 保留（已验证）

自写 PAX tar writer（`.agents/works/overrides/probe/tar_writer.py`）可写二进制 xattr：

- `security.selinux` 文本标签；
- `security.capability` 二进制值（system 内 `/system/bin/simpleperf_app_runner`、`/system/bin/run-as` 各一份）。

实测 `mkfs.erofs --tar=f` 能完整读回 `01000002c0000000000000000000000000000000`，未发生 UTF-8 损坏。整条“原 EROFS → 解包 → tar → mkfs.erofs”链路也验证了 capability 保留。

补充：

- `mkfs.erofs` 不支持从 stdin 读 tar（`-` 会当文件名），需要临时 tar 文件；
- `fsck.erofs --extract` 以普通用户运行时 owner 会变成当前用户，因此 tar 的 uid/gid 不能取自解包树，必须取自原镜像 inode；
- `system` / `vendor_dlkm` / `odm` 实测没有硬链接、没有特殊文件；仍会在实现中处理硬链接，特殊文件遇到则明确报错。


### 2.6 EROFS xattr 读取（原型）

已写 `.agents/works/overrides/probe/erofs_xattr.py`：

- 解析 superblock：`blocksize`、`meta_blkaddr`、`xattr_blkaddr`；
- 解析 compact/extended inode；
- 内联 xattr：header 12 字节，`h_shared_count`，shared id 数组，随后是 entry；
- shared xattr：`xattr_blkaddr * blocksize + id * 4`；
- entry：`e_name_len` / `e_name_index` / `e_value_size` + name + value，4 字节对齐；
- 前缀：1 `user.`、2/3 POSIX ACL、4 `trusted.`、5 `lustre.`、6 `security.`。

已在 `odm.img` 根目录读回 `security.selinux = u:object_r:vendor_file:s0`，说明 xattr 解析方向正确。还需要：

- 修复 `find()` 对 inline 目录数据的支持（改用 `ErofsImage.find`）；
- 验证 `/etc/passwd` 等普通文件的共享 xattr；
- 用真实 `plat_file_contexts` / `vendor_file_contexts` 计算期望标签并对比。

### 2.7 标签策略初步

已知实际标签示例：

- `/system` 默认：`u:object_r:system_file:s0`
- `/system/lib(64)?`：`u:object_r:system_lib_file:s0`
- `/system/fonts/*`（vivo A12 实践）：`u:object_r:system_font:s0`
- `/system/etc/font_fallback.xml`：`u:object_r:system_font_fallback_file:s0`
- `/system/etc/selinux/*`：`sepolicy_file` / `file_contexts_file` 等
- `/vendor`、`/odm` 默认：`u:object_r:vendor_file:s0`

策略：

1. **覆盖已有文件**：优先保留目标文件原有标签（从镜像读 xattr）；
2. **新建文件**：按分区路径规则解析；至少支持：
   - 分区默认标签；
   - `/system/fonts` → `system_font`；
   - `/system/lib`、`/system/lib64` → `system_lib_file`；
   - `/system/etc/selinux/*` 等常见特殊路径；
3. 可选：读取镜像内 `plat_file_contexts` / `vendor_file_contexts` 做正则匹配；
4. 读取失败或无法确定时明确报错，不静默写入错误标签。

## 3. 设计方案（待原型验证后定稿）

### 3.1 CLI

新增：

```text
--overrides DIR
```

约束：

- 必须是目录；
- 与 `--keep-avb` 互斥（覆盖后必须重签 AVB）；
- 与 `--no-super` 互斥（覆盖结果必须进入 `super`）；
- 不指定 `--avb-key` 时按现有逻辑报错；
- `--resume --reuse-raw` 时禁用 raw 复用，避免覆盖重复叠加；
- `--resume --reuse-super` 时禁用 super 复用；
- `--dry-run` 时只解析、校验、打印计划，不写镜像。

### 3.2 目录结构

```text
overrides/
├── remove.txt
├── replace.txt
├── system/
│   ├── etc/fonts.xml
│   └── fonts/
│       ├── .replace          # 整体替换 /fonts
│       └── Custom.ttf
├── product/
│   └── etc/permissions/foo.xml
├── vendor/
│   └── etc/.remove           # 删除 /etc
├── system_ext/...
├── vendor_dlkm/...
└── odm/...
```

约定：

- `overrides/<partition>/<path>` 对应分区内 `/<path>`；
- `remove.txt` / `replace.txt` 每行是 `partition/path`，例如 `system/etc/preload`；
- 空行和 `#` 注释忽略；
- 拒绝 `..`、绝对路径、空路径、未知分区、分区根目录的整体删除/替换；
- 未知顶层项报错，避免拼写错误静默跳过；
- 源文件名/符号链接目标中的空白和控制字符先拒绝，避免 `debugfs` / tar 解析歧义。

### 3.3 应用顺序

每个分区内：

1. 先处理 `remove.txt`；
2. 再处理 `replace.txt` 和目录内 `.replace`；
3. 最后做普通合并；
4. 普通合并遇到目标已存在：
   - 目标目录、源目录：递归合并；
   - 目标文件/链接、源目录：删除目标后建目录；
   - 目标目录、源文件/链接：递归删除目标后写文件；
   - 目标文件、源文件：删除后写；
5. `.remove` 与 `.replace` 同时存在时报错。

### 3.4 权限 / 属主 / SELinux

统一规则：

- uid/gid = 0；
- 目录 mode = `0755`；
- 普通文件：源可执行 → `0755`，否则 `0644`；
- 符号链接 mode = `0777`；
- 不支持设备节点、FIFO、socket，遇到明确报错；
- 保留源硬链接关系（同一 inode 的多个覆盖文件只写一份，再 `ln`）；
- SELinux：
  - 覆盖已有文件保留原标签；
  - 新文件按路径规则；
  - 目录标签同样处理；
  - 无法确定时报错或使用分区默认并记录警告（最终定稿时选一种）。

### 3.5 ext4 实现

新模块 `ota2fastboot/overrides.py`：

- 解析覆盖计划（纯 Python，dry-run 可用）；
- `_apply_ext4(image, plan, partition)`：
  - 用只读 `Ext4Image` 枚举目标目录/文件、读取现有标签；
  - 生成 `debugfs` 命令文件；
  - 源文件先放到构建目录的 staging，使用安全短文件名，`debugfs` 进程 cwd 设为 staging；
  - 批量执行 `unlink` / `rmdir` / `mkdir` / `write` / `symlink` / `ln` / `sif` / `ea_set`；
  - 写后 `e2fsck -fy`，再 `e2fsck -fn` 校验；
  - 抽查 inode、mode、uid/gid、标签和内容哈希。

### 3.6 EROFS 实现（方案已确定）

采用“整树解包 + 带 xattr 的 tar 重建”：

- `avbtool erase_footer` 去掉原 AVB footer（直接操作本次构建的 raw 副本，不动 OTA）；
- `fsck.erofs --extract=DIR --preserve-perms --no-preserve-owner` 解出内容；
- 遍历原 EROFS 元数据，记录每个路径的：
  - mode、uid/gid；
  - `security.selinux`、`security.capability` 等全部 xattr；
  - 是否为目录/文件/符号链接/特殊文件；
  - 原 inode（用于硬链接去重）；
- 在解包树上应用覆盖（删除、替换、合并）；
- 生成 tar：
  - 原路径使用原镜像的 uid/gid/xattr；
  - 覆盖路径使用 uid/gid 0、固定权限策略；
  - 覆盖已有路径保留目标原 xattr；
  - 新路径继承最近存在父目录的 xattr；
  - 支持 PAX 长路径、长链接目标和二进制 xattr；
  - 用 tar 硬链接项保留原镜像硬链接；
- `mkfs.erofs -b4096 -zlz4hc,level=9 -C65536 --tar=f NEW.tar NEW.img`；
- 校验：
  - `fsck.erofs -p`；
  - 覆盖文件内容哈希；
  - 覆盖路径标签、原 capability 抽样；
  - 新镜像数据大小 + AVB hashtree/footer 不超过分区大小；
- 替换 raw 镜像，交给现有 `resign_chain()`。

说明：

- `mkfs.erofs` 的 rebuild 模式不支持压缩源，不采用；
- `--file-contexts` 本机不可用，不采用；
- 临时树 / tar / 新镜像放在 `out/.raw/`，完成后删除；
- 大分区重建需要额外磁盘和时间，日志要明确提示；
- 如果目标分区没有 AVB footer，跳过 `erase_footer`。

### 3.7 与 AVB / super 集成

- `apply_overrides()` 返回：
  ```python
  {
      "partitions": {name: {"files": n, "dirs": n, "removed": n, "replaced": n, "fs": "ext4|erofs"}},
      "modified": {...},
  }
  ```
- `modified` 并入 `resign_chain(modified=...)`；
- 有覆盖时 `verify_chain()` 跳过原 OTA 链验证（链已不匹配），日志说明；
- `assemble_super(allow_reuse=False)`；
- `build.json` / `meta/BUILD.md` 增加覆盖摘要；
- `manifest` 自动覆盖最终镜像。

### 3.8 报告 / 文档

- `README.md` / `README.en.md`：
  - 常用选项表增加 `--overrides`；
  - 新增“构建期文件覆盖”章节：目录结构、标记文件、清单格式、权限/SELinux 规则、支持的 AVB 分区、ext4/EROFS 范围、与 `--gsi` 的关系、与 `--keep-avb` 互斥；
  - “适用范围内/外”明确写清：
    - 可覆盖：`system`、`system_ext`、`product`、`vendor`、`vendor_dlkm`、`odm`；
    - 不可覆盖：`boot`、`dtbo`、`vendor_boot`、`oem`、`vgc` 以及 bootloader/固件分区；
    - EROFS 支持范围以最终验证结果为准；
  - 示例命令。
- `ota2fastboot/__init__.py` 的流程说明补充覆盖步骤；
- `meta/BUILD.md` / `build.json` 输出覆盖摘要。

## 4. TODO

### 4.1 调研与原型

- [x] 阅读 `builder.py` / `avb.py` / `gsi.py` / `fsck` / `report.py` / `cli.py`
- [x] 确认 AVB 可改分区
- [x] 确认 A15 OTA 动态分区为 EROFS
- [x] 确认 GSI system 为 ext4
- [x] 验证 `debugfs` ext4 写入、权限、SELinux、硬链接
- [x] 写 EROFS xattr 读取原型
- [x] 修复 xattr 原型 `find()`，验证普通文件共享 xattr
- [x] 确认 `system` / `vendor_dlkm` / `odm` 为 EROFS，无硬链接/特殊文件
- [x] 验证 `mkfs.erofs --tar=f` 保留 PAX `SCHILY.xattr.security.selinux`
- [x] 验证 PAX tar 保留二进制 `security.capability`
- [x] 验证 `mkfs.erofs` rebuild 模式不支持压缩源（放弃）
- [x] 验证整树解包 + tar 重建：内容、xattr、capability、体积（odm）
- [x] 确定 EROFS 最终方案：整树解包 + 带 xattr 的 tar 重建
- [x] 确认 `product` / `system_ext` / `vendor` 文件系统类型
- [x] 验证硬链接 tar 项（构造样例）
- [x] 验证特殊文件处理策略（构造样例或确认不存在）

### 4.2 实现

- [x] 新建 `ota2fastboot/overrides.py`
- [x] 解析 `--overrides`、标记文件、`remove.txt` / `replace.txt`
- [x] 路径安全校验（`..`、绝对路径、未知分区、分区根）
- [x] ext4 应用器（debugfs 批量命令、staging、硬链接、权限、xattr）
- [x] EROFS 应用器（按最终方案）
- [x] 写后校验（e2fsck / fsck.erofs / inode / xattr / 内容）
- [x] CLI 参数、互斥与 `--dry-run` 计划输出
- [x] `builder.py` 注入点、`modified` 合并、禁用 raw/super 复用
- [x] `verify_chain()` 跳过逻辑
- [x] `build.json` / `BUILD.md` 覆盖摘要

### 4.3 文档

- [x] `README.md` 选项表 + 新章节 + 示例
- [x] `README.en.md` 同步
- [x] `ota2fastboot/__init__.py` 流程说明
- [x] `.agents/overrides-plan.md` 更新最终结论与验证记录

### 4.4 验证

- [x] 单元级：解析器 / 路径校验 / 权限规则
- [x] `--dry-run` 基线命令，确认计划正确
- [x] ext4：GSI `system` 覆盖（新增、覆盖、`.replace`、`.remove`、硬链接、SELinux）
- [x] EROFS：小分区 `odm` 覆盖测试
- [x] EROFS：大分区 `vendor_dlkm` / `product` 覆盖测试
- [x] 完整构建：基线命令 + 覆盖目录
- [x] 交叉验证：EROFS 源写入 EROFS 镜像、ext4 源写入 ext4 镜像
- [x] 产物校验：六个分区 `fsck`、AVB 链、镜像内文件/标签/硬链接
- [ ] `avbtool verify_image --follow_chain_partitions` 全通过
- [ ] `fsck.erofs` / `e2fsck -fn` 全通过
- [ ] `super.img` 中分区内容与覆盖源一致
- [ ] 不刷机；实机验证需用户明确同意

### 4.5 风险与待确认

- [x] EROFS 重建后镜像体积是否仍在分区容量内
- [x] EROFS 整树重建是否丢失文件 capabilities / ACL / 其他 xattr
- [x] `mkfs.erofs` 重建模式的删除语义
- [ ] vivo 对非原厂 `system` / `vendor` 的额外校验
- [ ] 覆盖新建可执行文件时的 SELinux 专用标签（`*_exec`）无法自动推断
- [x] `debugfs` 批量命令失败检测
- [x] 大覆盖量下的构建时间与磁盘占用
- [ ] 与 `--resume` / `--reuse-raw` / `--reuse-super` 的交互

## 5. 进度日志

### 2026-11-30

- 完成仓库与现有实现阅读。
- 确认 OTA 动态分区为 EROFS，GSI `system` 为 ext4；此前“动态分区都是 ext4”的判断仅适用于 GSI `system`。
- 验证 `debugfs` 可写 ext4、可设 `security.selinux`、硬链接需 `e2fsck -fy`。
- 发现 `mkfs.erofs` 本机不支持 `--file-contexts`。
- 开始验证 EROFS 重建模式与 tar PAX xattr。
- 确认 `product` / `system_ext` / `vendor` 也是 EROFS。
- 已验证 PAX tar 可保留二进制 `security.capability`，整树重建方案可行。
- 已实现 `ota2fastboot/overrides.py` 首版：计划解析、标记/清单、路径校验、ext4 debugfs 写入、EROFS 整树重建、标签继承、内容/权限校验。
- 接入 `--overrides`、builder、AVB `modified`、super 复用禁用、build.json/BUILD.md。
- 首轮 EROFS 测试发现自写 tar 头因 `bytearray` 切片赋值缩短导致校验和错误；已修正为固定 100 字节名称字段。
- `debugfs symlink` 参数顺序修正为 `symlink <链接路径> <目标>`；`debugfs` 目标镜像路径改为绝对路径，避免 `cwd=staging` 时解析失败。
- ext4 合成镜像实测通过：新增目录/文件、覆盖已有文件、`.replace`、`.remove`、`remove.txt`、硬链接、符号链接、mode/uid/gid/SELinux、写后 `e2fsck -fn`。
- EROFS `odm` 合成镜像实测通过：覆盖/新增/删除/`.replace`/硬链接/符号链接、原 xattr 与标签、`fsck.erofs -p`。
- EROFS `product`（1.55 GiB 分区）实测重建成功：数据 1,523,654,656 B，原数据 1,523,388,416 B，分区 1,552,547,840 B，余量约 28.6 MiB。
- 覆盖摘要补充 `replaced` 计数；EROFS 覆盖已有路径保留原 xattr（含 `security.capability`）。
- 新路径标签解析增加 `system/etc/selinux/plat_file_contexts` 作为所有分区的通用回退。
- 完整构建通过（A15 全量 OTA + crDroid GSI + 六个分区覆盖）：
  - 命令见本文开头，附加 `--overrides .agents/works/overrides/build-case --keep-raw`；
  - 输出 `.agents/works/overrides/full-build/`，日志 `.agents/works/overrides/full-build/meta/build.log`；
  - `system` 为 ext4，其余五个分区为 EROFS；六个分区均按检测到的文件系统分派；
  - 包体 7.1 GiB，`super.img` 6.2 GiB sparse / 14.0 GiB expanded；
  - `avbtool verify_image --follow_chain_partitions` 验证 `boot`、`dtbo`、`vendor_boot`、五个 EROFS 分区、`system`、`vbmeta_system` 和上层 `vbmeta` 全部通过；
  - `.raw/` 内六个分区 `e2fsck -fn` / `fsck.erofs -p` 通过，覆盖文件内容、mode、uid/gid、SELinux 标签、硬链接与符号链接均回读正确；
  - 未覆盖文件的 `security.capability` 在 EROFS 重建后保留（`vendor` 抽样 10 个）。
- 交叉验证通过：EROFS 覆盖源写入 EROFS 目标、ext4 覆盖源写入 ext4 目标，分别走 `_apply_erofs` / `_apply_ext4`，新增、覆盖、删除、`.replace`、硬链接、符号链接均正确。
- 中文与英文 README、`__init__.py` 流程说明、`build.json` / `BUILD.md` 覆盖摘要已完成。
- 剩余风险：新建可执行文件的 `*_exec` 专用标签无法自动推断；`--resume` 与覆盖的组合未单独实测（代码会在有覆盖时禁用 raw/super 复用）。

### 2026-11-30 启动循环修复

- 现象：六分区覆盖包通过 OEM/AVB 校验，但卡在 crDroid 开机动画；未覆盖包正常启动。
- 根因：GSI `system`（ext4）根目录的 `/bin -> /system/bin`、`/etc -> /system/etc` 是符号链接。ext4 应用器把中间目录当普通目录处理，先删除链接再创建真实目录，导致覆盖文件落到错误位置，Android 运行时找不到 `/bin/sh` 与 `/etc/*`。
- 修复：
  - 解析 ext4 中间路径的符号链接；目录目标跟随最终符号链接，文件覆盖与删除仍保持“替换/删除链接本身”的文件系统语义；
  - 删除文件/链接改用 `debugfs rm`，避免 `unlink` 留下孤立 inode 被 `e2fsck -fy` 放进 `lost+found`；
  - 新增长符号链接读取回退（`debugfs dump`），短链接走 `Fast link dest`。
- 已验证：
  - 合成 ext4 镜像：`/bin`、`/etc` 链接保留；经链接写入、嵌套目录、`.replace`、`.remove`、最终链接替换、SELinux 标签、`lost+found` 为空、`e2fsck -fn` 通过。
  - 真实控制版 `system.img` 重放覆盖：根链接保留，整树 diff 仅新增四个覆盖文件；`/system/bin/sh` 哈希与对照一致。
  - 重建包 `.agents/works/overrides/full-build-fixed/`：六个分区 `e2fsck -fn` / `fsck.erofs -p` 通过；AVB 链验证通过；`verify.sh` 53 个文件通过。
- 待实机验证：新包尚未刷入。
- 附带安全修复：EROFS 提取树中的符号链接目录不再被 `pathlib` 隐式跟随；覆盖/删除若经过符号链接目录会明确报错，避免绝对链接把写入带到工作区外。本构建的五个 EROFS 覆盖路径均未命中该情况。

### 2026-11-30 实机验证

- 刷入 `.agents/works/overrides/full-build-fixed/` 后正常进入系统：`sys.boot_completed=1`、`init.svc.bootanim=stopped`，当前 logcat 无 `FATAL EXCEPTION`、无 `avc: denied`。
- 运行系统确认为 crDroid GSI A16：`ro.system.build.fingerprint=google/crdroid_gsi/tdgsi_arm64_ab:16/...`。
- 覆盖标记回读正确：
  - `/system/etc/overrides-test.txt`（硬链接数 2）、`/system/bin/overrides-tool`；
  - `/vendor`、`/vendor_dlkm`、`/odm` 的 `etc/overrides-test.txt` 内容与源一致。
- 发现 GSI 布局差异：`/product -> /system/product`、`/system_ext -> /system/system_ext`，逻辑 `product` / `system_ext` 分区未挂载。因此 `overrides/product`、`overrides/system_ext` 写入的镜像在该 GSI 上不会出现在 `/product`、`/system_ext`；需要覆盖这两个路径时应改用 `overrides/system/product`、`overrides/system/system_ext`。
- 已同步到中英文 README。

---

## 6. 路径自动映射与分区自动扩容（2026-12-01）

> 本节合并自原 `overrides-path-grow` 记录。它把上一节发现的手工路径调整
> （`overrides/product` → `overrides/system/product`）改为自动映射。

### 6.1 目标

1. system-as-root 构建（含 GSI）自动把直观的覆盖路径映射到镜像内实际路径：
   - `overrides/system/fonts/...` → 镜像 `system/fonts/...`
   - `/product` 指向 `/system/product` 时，`overrides/product/...` →
     `system` 镜像的 `system/product/...`
   - `/system_ext` 同理；
   - 非 system-as-root、根目录是真实目录的分区保持原行为；
   - 已写成 `system/...` 的路径不再重复加前缀，兼容旧布局。
2. 覆盖目标在 `super` 剩余空间内自动扩容，避免 ext4 写满后静默产生零洞，
   也允许 EROFS 重建后超过原大小：
   - 默认开启；
   - `--no-grow-overrides` 拒绝扩容，空间不足时明确报错；
   - 扩容同时预留 AVB hashtree / footer 空间，避免签名阶段失败。

### 6.2 设计要点

- 路径映射在分区镜像提取之后执行，因为需要读取真实 system 镜像布局。
- 目标路径以镜像内路径为准；报告与 `meta/build.json` 记录映射后的分区和路径。
- ext4 扩容分两级：
  1. 文件小于已分配分区大小时，先扩到分区大小（GSI 常见）；
  2. 仍不足时，在 `device_size - 其它分区 - 元数据预留` 范围内扩大逻辑分区。
- 扩容后的分区大小写回 `plan.sizes`，后续 hashtree、`lpmake`、报告统一使用新值。
- AVB 预留按 avbtool 规则计算：`MAX_VBMETA_SIZE` 64 KiB + `MAX_FOOTER_SIZE` 4 KiB
  + 按整个分区估算的 hashtree；用 `_min_avb_partition_size()` 反推新分区大小。

### 6.3 验证

- 合成 ext4：小分区写大文件，默认扩容后哈希一致；`--no-grow-overrides` 明确失败。
- 合成 system-as-root：验证 `fonts/...` 映射到 `system/fonts/...`。
- 合成 GSI：根目录 `/product -> /system/product`、`/system_ext -> /system/system_ext`，
  验证分区覆盖被搬到 system。
- 合成 EROFS：重建后超过原分区时自动扩容；`--no-grow-overrides` 明确失败。
- 真实 GSI：`porsche-none.ttf`（63,266,988 B）写入 `overrides/system/fonts/`，
  映射到 `system/fonts/`，3.2 GiB system 分区成功；回读 SHA-256 一致，
  `/fonts` 不存在，`e2fsck -fn` 干净。
- AVB：扩容后的 ext4 / EROFS 测试镜像通过 `add_hashtree_footer`；
  包内 `system.img` 的 `avbtool verify_image` 通过。
- 真实构建：53 个文件、7.2 GiB；`super.img` 解出的 `system.img` 为
  3,393,077,248 B，`e2fsck -fn` 干净，字体哈希一致，`verify.sh` 通过。
- 实机：完整包刷入后正常开机，覆盖文件在目标路径生效。

### 6.4 风险与待确认

- 自动重定向 product/system_ext 依赖 system 根目录符号链接；若某机型根目录是
  真实目录但实际分区未挂载，仍会写原分区。
- 扩容会改变 super 布局，跨版本刷机时需整套分区一起刷。
- EROFS 扩容只扩大声明分区大小，镜像本身仍按实际数据大小打包。
- 字体配置应放在 `overrides/system/etc/`；放进 `overrides/system/fonts/` 的 XML
  只会落到 `/system/fonts/`，不会影响字体映射。
- 实机验证只覆盖本机 crDroid GSI 场景；其他机型或 ROM 的根目录布局与
  super 余量仍需单独确认。

提交：`1efc121 feat(overrides): map system-as-root paths and grow partitions`。
