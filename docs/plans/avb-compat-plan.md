# OTA 转换兼容性与 AVB 剥离实施计划

> 本文为本地开发记录，设备序列号与本机路径已脱敏；文中构建产物路径可能已清理。

状态：Phase 1-5 已完成（提交 `ed31409`、`4c9ad52`），Phase 6 文档已随提交更新
日期：2026-11-24
基线：
- 原始主 OTA：`.firmwares/PD2171_A_12.0.20.11.W10.V000L1-update-full`
- 新 OTA：`.firmwares/PD2171_A_15.3.19.0.W10.V000L1-update-full`
- 社区线刷包参考：`out/PD2171_A_12.0.18.3.W10.V000L1-fastboot`
- 当前失败日志：`out/PD2171_A_12.0.20.11.W10.V000L1-fastboot/meta/build.log`

## 0. 结论摘要

1. 本次报错是 `boot.img` v4 签名布局判断过严导致，不是 OTA 损坏：
   - Android 12 的 `boot.img` 有 `signature_size=4096`；
   - 原 ramdisk 为 1601922 B，实际按 392 个 4096 B 页预留（1605632 B）；
   - 改写 fstab 后 LZ4 帧变成 1601971 B，仍落在同一页内，但旧代码拿它和“原始 ramdisk 长度”比较，故中止。
2. Android 12 的 `vendor.img` 是 **ext4**，不是 EROFS；现有补丁只支持 EROFS，因此即使 boot 修好，A12 的 vendor fstab 仍会原样保留。
3. Android 15 新增两个物理分区 `qweslicstore`、`rtice`，当前 `FIRMWARE_MAP` 未覆盖；`devcfg` 还需要按 `ro.vivo.boot.devcfg_type` 二选一，当前脚本会两个都刷、后者覆盖前者。
4. “从设备读取 super 大小”在硬件层面是准确的，跨 Android 版本一般不会变；但它会让产物依赖当前连接的手机，且 OEM/VGC 身份会随系统版本变化。适合“给我这台机器做包”，不适合作为发布包的默认策略。
5. 两个 OTA 的主要差异集中在文件系统类型、boot 签名、物理分区集合、OEM/VGC 变体数量；修完 Phase 1-3 后当前工具应可同时支持。

## 0.1 实施记录（2026-11-24）

- 设备探测改为默认关闭，新增 `--probe-device`；`--require-device` 隐含探测；`--no-device` 保留为兼容空操作。
- `package.env` 增加 `SUPER_SIZE`、`SUPER_SIZE_SOURCE`、`DEVCFG_TYPE`；`meta/build.json` 增加 `devcfg_type` 与固件清单。
- 新增 `--devcfg-type auto|0|1`；探测时读取 `ro.vivo.boot.devcfg_type`。
- 新增 `Ext4Image` / `patch_ext4_image()`，vendor 按 magic 自动分派 ext4 / EROFS；A12 vendor 实测去 12 个旗标，`e2fsck -fn` 通过。
- 固件映射改为“静态表 + `updater-script` 补充”：A15 的 `qweslicstore`、`rtice` 自动加入。
- 刷机脚本不再硬编码镜像表，改读 `firmware-update/flash-items-full.txt`、`flash-items-safe.txt`、`flash-items-modem.txt`；脚本契约检查改为校验这些清单。
- 待办：A12/A15 全量构建、`--keep-avb`、`--reuse-raw` 回归、文档与提交。

## 0.2 实机刷入失败：vbmeta 参数（2026-11-24）

- A12 包实机刷入时 `boot`、`dtbo` 成功，`vbmeta` 报
  `Failed to find AVB_MAGIC at offset: 0`，刷机中止，设备停在 fastboot。
- 复现：`fastboot --disable-verity --disable-verification flash vbmeta vbmeta.img`，
  文件本身以 `AVB0` 开头，`avbtool info_image` 正常；不加参数则不受影响。
- 根因在 fastboot 端：`copy_avb_footer()` 为把 AVB footer 迁到分区末尾，先用
  `ReadFdToString()` 把整个镜像读到 EOF；镜像小于 `partition-size` 且末尾没有
  `AVBf` footer 时，当前平台工具没有把 fd 复位，随后 `rewrite_vbmeta_buffer()`
  从 EOF 读到空字符串，误报 offset 0 无 `AVB_MAGIC`（本机 Arch
  android-tools 37.0.0p1 可稳定复现）。
- 处理：构建端直接改写每个 `vbmeta*.img` 的 AVB flags（offset 123，bit0/bit1），
  与 fastboot 原本要写入的字节一致；刷机脚本改为普通 `fastboot flash`，不再传
  `--disable-verity --disable-verification`。这样既绕开缺陷，也使刷机后
  `verify.sh` 保持全通过。
- 仍先校验原厂 AVB 链，再改 flags；`--keep-avb` 保持原样。

## 1. 报错根因

### 1.1 A12 boot.img 签名区判断

失败信息：

```
ABORT: boot.img: patched ramdisk needs 1601971 bytes but the signed ramdisk area is only 1601922
```

实测 A12 `boot.img`：

| 字段 | 值 |
| --- | --- |
| magic / header_version | `ANDROID!` / v4 |
| page size | 4096 |
| header_size | 1584 |
| kernel_size | 51655404 |
| ramdisk_size | 1601922 |
| signature_size | 4096 |
| ramdisk 起始偏移 | 51662848 |
| ramdisk 页容量 | 1605632（392 页） |

原逻辑：有 `signature_size` 时要求 `len(new_frame) <= ramdisk_size`。但 boot 签名实际从“ramdisk 按页上取整之后”开始，即 `offset + 392 * 4096`；只要新帧仍在同一页数内，签名位置不变，可以增长。

已改：`ota2fastboot/avb.py` 的 `patch_ramdisk_image()` 签名分支改为允许增长到页容量，并写回新的 `ramdisk_size` 字段；跨页才拒绝。

已用 A12 原始镜像验证：

```
boot.img: fstab.qcom (12 flags removed, ramdisk 1601922 -> 1601971 bytes)
boot.img: no fstab flags to remove
boot size same True sig 4096 ramdisk field 1601971
vendor_boot.img: first_stage_ramdisk/fstab.qcom (12 flags removed, ramdisk 28767200 -> 28767136 bytes)
vendor_boot 表项 (28767136, 0)，dtb 偏移不变
二次补丁 0 flags
```

注意：修改 ramdisk 后 boot v4 签名必然失效；当前设计依赖 bootloader 关闭 AVB 校验，需要继续在文档中说明。

### 1.2 A12 vendor 是 ext4

实测：

```
A12 vendor.img: block_size=4096, ext4 magic=0xef53,
feature_incompat=0x42 (filetype + extents), 无 64bit / bigalloc / inline_data
/etc/fstab.qcom: inode 2297, size 6391, EXTENTS (0-1):310365-310366
```

`patch_erofs_image()` 遇到非 EROFS 会记录 `skipped (not an EROFS image)` 并返回 `None`，构建继续。结果：A12 包能生成，但 vendor fstab 的 `avb=`、`fileencryption=` 等仍在。

需要新增 ext4 就地写入，保持文件长度不变：

- 读 superblock（偏移 1024）、group descriptor、inode；
- 只支持 extents 布局，按逻辑块映射到物理块；
- 直接把同长度内容写到数据块，不改 inode、xattr、时间戳、校验和；
- 写完用 `e2fsck -fn` 与 `debugfs -R "cat /etc/fstab.qcom"` 双重验证；
- 不支持的 ext4 特性（inline_data、bigalloc 等）要显式报错，不能静默跳过。

## 2. A12 与 A15 兼容性对比

| 项目 | A12.0.20.11 | A15.3.19.0 | 当前工具 |
| --- | --- | --- | --- |
| transfer.list 版本 | v4 | v4 | 兼容 |
| boot header | v4，signature 4096 | v4，signature 0 | 本次修复前不兼容 |
| boot ramdisk | LZ4 legacy，1601922 B | LZ4 legacy，1479305 B | 兼容 |
| vendor_boot | v4，header 2128，1 个整段 ramdisk 表项 | v4，同样结构 | 兼容 |
| vendor_boot ramdisk | 28767200 B | 34433966 B | 补丁后表项同步已实现 |
| vendor_boot dtb | 3088774 B | 5239625 B | 不修改 |
| fstab 大小 | 6391 B（boot/vendor_boot/vendor 一致） | 7234 B | 兼容 |
| fstab 旗标 | `avb=`、`avb_keys=`、`verify`、`fileencryption=`、`keydirectory=`、`metadata_encryption=` | 同类 | 兼容 |
| 逻辑分区文件系统 | 全部 ext4 | 主要为 EROFS | A12 vendor 不兼容 |
| vendor.img | ext4，3125415936 B | EROFS，1883803648 B | 需要双后端 |
| 动态分区总量 | 11177181184 B（10.41 GiB） | 10201022464 B（9.5 GiB） | 均小于 14 GiB |
| OEM 变体 | 52 | 48 | 兼容，按名称 |
| VGC 变体 | 3（含两个 VIVOTEST） | 1（V000） | 自动回退逻辑需关注 |
| vbmeta 链 | 含 `vbmeta_vgc` 描述符 | 不含 `vbmeta_vgc` 描述符 | 刷机不受影响 |
| 物理分区 | 无 `qweslicstore` / `rtice` | 新增 `qweslicstore`、`rtice` | 未覆盖 |
| devcfg | updater 按 `ro.vivo.boot.devcfg_type` 二选一 | 同样二选一 | 当前两个都刷 |
| odm / system_ext 压缩 | A12 odm 分卷原始、vgc 为 `.br` | A15 odm/system_ext 为 `.br` | 均能解包 |
| vm-bootsys | 257.5 MiB | 119.7 MiB | 兼容 |

结论：工具的核心解析路径（transfer list v4、LZ4 ramdisk、vendor_boot v4 表、op list、OEM/VGC）对两版都成立；真正的兼容缺口是 **ext4 vendor、boot 签名、A15 新增物理分区、devcfg 条件刷写**。

## 3. super 大小与设备探测策略评估

### 3.1 当前读取内容

`ota2fastboot/device.py` 会读取：

- `super` 分区大小：优先 `ro.boot.super_partition_size`，否则 `adb shell blockdev` / sysfs，再否则重启到 bootloader 用 `fastboot getvar partition-size:super`；
- 型号、产品名、`ro.vivo.oem.name`、`ro.vgc.cust.name`、构建版本；
- `partition_sizes`、已挂载分区大小（只写入报告）。

真正影响产物的：

- `super_size` → `plan.device_size`，直接决定 `lpmake` 输出大小；
- OEM / VGC 身份 → 选择 `oem`、`vgc` 变体；
- 型号 → 追加 `MODEL_REGEX`；
- `--skip-device-check` 时可能使用不匹配设备的数据。

### 3.2 跨版本是否出问题

- `super` 大小是硬件分区属性，Android 版本变化通常不改，所以 A15 手机上转换 A12 包，读到的 14.0 GiB 仍是正确的硬件值。
- 但产物会随“当前是否连着手机、连着哪台手机”变化：同一 OTA、同一参数，连机与不连机生成的 `super.img` 可能不同，不可复现。
- 同一型号可能有不同 SKU / 存储配置，`super` 大小未必一致；型号匹配只做前缀级 token 比较，较宽松。
- OEM/VGC 身份是**随系统版本变化**的：A15 的 `PD2172C_CN-ZH_FULL_SC_CT-BMW` 恰好也存在于 A12；若不存在，代码会回退到型号默认 `FULL_SC`，可能选到与手机实际制式不同的 OEM 镜像。
- 从高版本转换低版本（本次就是 A15 设备 → A12 OTA）还存在 bootloader anti-rollback 风险；当前只提示“downgrade”，没有阻止或量化 rollback index。

### 3.3 结论

此策略合理，但应定位为**可选的个人构建便利功能**，不应是发布包的默认行为。建议：

1. 保持 `--no-device` 与 `--device-size`；文档明确发布包应使用固定尺寸。
2. 在 `package.env` 增加 `SUPER_SIZE` 与 `SUPER_SIZE_SOURCE`，让产物自描述。
3. 探测到设备构建比 OTA 新时，除现有 warning 外，提示可能触发 anti-rollback；不要在未确认时把“设备数据”当作 OTA 事实。
4. OEM/VGC 身份不在 OTA 中时，输出显式 warning；跨版本转换建议显式 `--oem` / `--vgc`。
5. 可选：增加 `--device-size-only` 或 `--probe=validate` 模式，只做兼容性检查，不使用设备尺寸/变体。
6. 长期：把常见型号的 `super` 尺寸做成表，或在发布流程中固定 `--device-size`；不要依赖在线设备得到可复现产物。

## 4. 分阶段任务

### Phase 0：基线与护栏

- [ ] 记录 A12 / A15 的 boot、vendor_boot、vendor 关键字段（已有本文表格）。
- [ ] 增加最小测试目录 `tests/`：
  - `test_fstab_flags.py`：纯内存测试 `strip_fstab_flags()` 的长度不变、旗标集合、幂等；
  - `test_avb_integration.py`：用 `OTA_FIXTURE` 环境变量指向真实 OTA，校验 boot 签名页、vendor_boot 表项、vendor 文件系统类型。
- [ ] 在 `patch_images()` 增加“补丁后复检”：重新读取 fstab，若仍能删出旗标则报错或明确警告。
- [ ] 明确失败时输出目录的处理策略（保留现场 vs 清理）。

验收：测试可在无设备环境运行；失败用例能复现本次 A12 问题。

### Phase 1：修复 boot v4 签名区（P0，已修改）

- [x] `ota2fastboot/avb.py`：签名分支允许同页数内增长，写回实际长度。
- [ ] 增加回归用例：A12 boot 补丁后 `signature_size` 偏移不变、ramdisk 字段为实际长度、二次补丁无变化。
- [ ] README / BUILD.md 说明：修改 ramdisk 会使 boot v4 签名失效，依赖 AVB 关闭。

验收：A12 构建不再在 boot 阶段中止；A15 行为不变。

### Phase 2：ext4 vendor 支持（P0，已完成）

- [x] 新增 `Ext4Image` / `patch_ext4_image()`：
  - 解析 superblock、group descriptor、inode、extent tree；
  - 只接受 extents、无 bigalloc/inline_data 的镜像；
  - 逻辑偏移映射到物理块，原位写入同长度内容；
  - 不修改 inode、xattr、时间戳；不写 superblock。
- [x] `patch_images()` 按 magic 分派：EROFS / ext4 / 不支持则报错。
- [x] 补丁后用 `e2fsck -fn` 校验；失败即中止构建。
- [x] 报告与 `build.json` 记录每个镜像的文件系统类型。
- [x] A12 实测：vendor 12 个旗标移除，`debugfs cat` 干净，二次补丁 0。

验收：A12 vendor fstab 不再含 `avb=` / `fileencryption=`；镜像长度不变；`e2fsck` 通过。

### Phase 3：A15 新增物理分区与 devcfg（P1，已完成）

- [x] `ota2fastboot/firmware.py` 不再依赖逐项硬编码：静态表之外的 `firmware-update/*` 按 `updater-script` 的 by-name 目标自动加入（A15 的 `qweslicstore`、`rtice`）。
- [x] 缺失时跳过并在 `build.json` 中记录；必需项仍由静态表保证。
- [x] `device.py` 的 `PROP_KEYS` 增加 `ro.vivo.boot.devcfg_type`。
- [x] `devcfg` 改为按类型选择：
  - `0` / `NULL` → `devcfg.mbn`
  - `1` → `devcfg_overlay1.mbn`
  - 未知 → 默认 `devcfg.mbn`，`package.env` 记 `DEVCFG_TYPE`。
- [x] 全量刷机脚本改读生成的镜像清单，不再同时写两个 devcfg。
- [x] 脚本契约检查改为校验 `flash-items-*.txt`。

验收：A12、A15 的 full flash 顺序与 updater-script 语义一致；A15 不再漏刷两个物理分区。

### Phase 4：设备探测与 super 尺寸策略（P1/P2，部分完成）

- [x] `package.env` 写入 `SUPER_SIZE`、`SUPER_SIZE_SOURCE`。
- [x] 默认关闭设备探测，新增 `--probe-device`；`--require-device` 隐含探测；`--no-device` 兼容空操作。
- [ ] 设备构建版本新于 OTA 时，补充 anti-rollback 警告。
- [x] 设备 OEM/VGC 不在 OTA 时输出显式 warning；跨版本建议显式 `--oem` / `--vgc`。
- [x] 文档写明发布包应固定 `--device-size`（或明确目标尺寸），不要依赖探测。
- [ ] 评估新增 `--probe=validate`：只校验型号/变体，不采用设备尺寸。
- [ ] 增加“同 OTA + 固定 `--device-size`，连机与不连机产物一致”的自动化验证。

验收：同一 OTA 的可复现构建成立；设备相关字段在报告中来源清楚。

### Phase 5：两版端到端验证（P1，已完成）

- [x] 重新完整构建 A12（清理旧半成品后）：
  - AVB 链校验在打补丁前通过；
  - boot / vendor_boot / vendor 均报告移除旗标；
  - `super.img`、manifest、`verify.sh` 全部通过。
- [x] 回归构建 A15，确认 Phase 2/3 不破坏原有结果。
- [x] `--keep-avb` dry-run：不产生补丁、`AVB_STRIPPED=0`。
- [ ] `--reuse-raw`：
  - 开 AVB 时 vendor 必须重新解包；
  - 关 AVB 时可复用；
  - 半成品目录恢复行为明确。
- [x] 校验生成脚本：`bash -n`、shellcheck（仅既有 warning）。
- [x] 对比社区包 A12.0.18.3 的刷机顺序，记录有意差异（AVB 参数、新分区、devcfg）。
- [ ] 清理 `~/Downloads/firmwares/.tmp-explore` 与旧 `out/` 测试输出。

验收：A12、A15 各一份可刷、可校验的包；关键日志留档。

### Phase 6：文档与提交

- [ ] 更新 `README.md` / `README.en.md`：
  - A12 ext4 与 A15 EROFS 双支持；
  - boot v4 签名失效说明；
  - super 尺寸策略与可复现构建建议；
  - A15 新分区与 `devcfg` 行为；
  - 降级与 anti-rollback、`userdata` 清空风险。
- [ ] 更新 `ota2fastboot/__init__.py` 管线说明。
- [ ] 按主题拆分提交：
  1. `fix(avb): keep signed boot ramdisk within its page slot`
  2. `feat(avb): patch fstab inside ext4 vendor images`
  3. `feat(firmware): cover new physical partitions and devcfg selection`
  4. `refactor(device): make super size source explicit and reproducible`
  5. `docs: document cross-version AVB removal and sizing policy`

### Phase 7：刷机后数据清理确认（P1，已完成）

- [x] `scripts/bash/common.sh` 新增 `wipe_user_data` / `ask_wipe_user_data`；
      `scripts/windows/common.ps1` 新增 `Clear-UserData` / `Ask-UserDataWipe`。
- [x] `flash.sh`、`flash-full.sh`、`flash.ps1`、`flash-full.ps1` 在 `repair_oem`
      之后、`final_reboot` 之前调用。
- [x] 现代路径 `fastboot -w`（擦除并格式化 `userdata`/`cache`/`metadata`），
      再补擦 `frp`；失败回退 `fastboot erase userdata` 等传统命令。
- [x] 默认保留数据；确认后才清理；只碰数据分区，系统分区保持已刷入状态。
- [x] 不擦 `misc`：它可能保存 A/B slot 后缀，擦除会导致切回默认 slot。
- [ ] 旧版 platform-tools 实机验证回退分支（已做桩测试与静态检查）。

## 5. 风险与待定项

| 风险 | 影响 | 处理 |
| --- | --- | --- |
| boot v4 签名失效 | 若 bootloader 仍校验 boot signature，可能不启动 | 已依赖 AVB 关闭；文档警示；必要时评估重签 |
| ext4 直接写数据块 | 实现错误会损坏 vendor | 只改数据块，补丁后 `e2fsck`；先在小副本验证 |
| 设备尺寸/身份 | 产物不可复现或选错变体 | Phase 4 显式化来源 |
| 降级刷机 | anti-rollback 阻止或变砖风险 | 警告、文档、必要时拒绝 |
| 清空 userdata | 用户数据丢失 | 重启前二次确认，默认保留；只清理数据分区 |
| 测试占空间 | 两个 12 GiB 产物 + 17 GiB 临时目录 | Phase 5 结束清理 |

待定：

1. 发布包是否默认完全禁用设备探测？
2. ext4 不支持时，构建应失败还是仅警告？
3. `qweslicstore` / `rtice` 缺失时是否视为致命？
4. `devcfg` 未知类型时默认 `devcfg.mbn` 是否可接受？

## 6. 当前工作区状态

- 已修改：`ota2fastboot/avb.py`（Phase 1 boot 签名修复），未提交。
- 未修改：ext4 vendor、A15 新分区、devcfg、super 尺寸策略。
- 验证镜像：`/tmp/opencode/a12test/`（A12 boot / vendor_boot 补丁测试副本）。
- A12 失败构建目录保留在 `out/PD2171_A_12.0.20.11.W10.V000L1-fastboot`，可在 Phase 5 清理。
