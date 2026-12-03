# recovery-patch 工具规格与实现

> 本文为本地开发记录，设备序列号与本机路径已脱敏；文中构建产物路径可能已清理。

日期：2026-12-02 ~ 2026-12-03
状态：实现完成；离线校验、实机刷入与 TWRP 功能验证通过。
从 `docs/notes/twrp-port/notes.md` 的“后续工具”章节分离。

## 1. 目标

把 TWRP 移植中可重复的步骤收敛成“一键出镜像”：用第三方 recovery 作 donor、
原厂 recovery 作 stock，重打包出可启动、已签名的镜像。默认只产出镜像与报告，
不刷机。

## 2. 命令形态

```bash
tools/recovery-patch/recovery-patch \
  --donor recovery-taro.img \
  --stock recovery-stock.img \
  --device-props props.txt \
  --avb-key path/to/avb.pem \
  --output out/recovery-patched.img \
  --dry-run
```

## 3. 输入

| 参数 | 含义 |
|---|---|
| `--donor IMG` | 第三方 recovery 镜像（TWRP/OrangeFox 等） |
| `--stock IMG` | 本机原厂 recovery 镜像，提供内核与 fstab 基线 |
| `--device-props FILE` | `getprop` 快照，用于机型、平台、ABI、分区识别 |
| `--device-fstab FILE` | 可选，原厂 fstab；缺省从 `--stock` 解出 |
| `--avb-key PEM` | AVB 私钥；缺省只产出未签名镜像并提示 |
| `--output IMG` | 输出路径 |
| `--dry-run` | 只打印计划，不写文件 |

首版实现中 `--device-fstab` 与自动生成 fstab / flags 尚未实现，
profile 直接携带已验证的结果文件；其余未实现项作为后续扩展。

## 4. 探测与自动处理

1. 解析两个镜像的 boot header 版本、kernel/ramdisk 偏移与压缩格式。
2. 校验 donor 与 stock 的 SoC / 平台是否一致；不一致直接拒绝。
3. 校验内核版本主次号与 vendor `.ko` ABI 是否一致；不一致拒绝。
4. 从 stock fstab 生成 TWRP fstab：分区名、文件系统、logical、avb、metadata、
   userdata 参数。
5. 从 stock `twrp.flags` 或模板生成 flags：去 `slotselect`、补 vbmeta 分区。
6. 识别触摸/显示模块：优先 `modules.load.recovery`，其次
   `vendor_dlkm/lib/modules/modules.dep`。
7. 替换二进制内 `TW_LOAD_VENDOR_MODULES` 字符串。
8. 读 `device-props` 里的机型属性，生成 `variant-script.sh` 识别规则。
9. 读面板 `max_brightness`（由 `--device-props` 或显式参数提供），
   生成主题亮度上限。
10. 重打包 ramdisk、`mkbootimg`、可选 `avbtool add_hash_footer`、`verify_image`。
11. 输出 `report.md`、`SHA256SUMS` 与逐项 diff。

## 5. 拒绝条件（不猜测兜底）

- donor 与 stock 平台不一致。
- 内核 ABI 与 vendor 模块不匹配。
- 找不到触摸模块或依赖链。
- 面板亮度上限缺失且未显式提供。
- `--avb-key` 缺失却要求签名。
- recovery 被主 vbmeta 链式校验且未提供重签方案。

## 6. 明确不自动化

- donor 选型（需要人判断同代 HAL/主题/功能）。
- 解密路径选择（keymaster 4.1 vs KeyMint AIDL）。
- Wi-Fi/振动/MTP 等外设的固件与 sysfs 适配。
- 实机刷入与验证。

## 7. 与 font-patch 的差异

| 项 | font-patch | recovery-patch |
|---|---|---|
| 输出 | overrides 目录 | 可启动、已签名的镜像 |
| 风险 | 低，转换器可回退 | 高，写 recovery 分区 |
| 默认 | 可直接产出 | 必须 `--dry-run` 先看计划 |
| 失败影响 | 字体不生效 | recovery 不进，需 fastboot 刷回 |

## 8. 实现状态

`tools/recovery-patch/` 已实现，内置 profile `pd2172-a15-taro-qiqi`：

- 用 profile 固定 donor、stock 与内核 sha256；任一不匹配即拒绝，避免把不同固件
  组合的产物当成可用镜像。
- 覆盖文件、定长二进制替换（触摸模块串、`/persist/TWRP` 设置路径）、
  重命名 `wpa_cli`、删除 donor 其他机型模块、可选安装振动波形。
- 用 stock 的 boot header 与内核重打包 donor ramdisk，按 profile 补 AVB footer
  并校验。
- 输出镜像、`.sha256` 与报告；默认不刷机。

profile 的 overlay 还包含：

- `twrp-early-mounts.sh`：启动时挂载 `/persist/TWRP`、迁移振动默认值、
  钳制亮度、强制 `tw_mount_system_ro=1`。
- `taro-wifi-control`、`wpa_cli`、`taro-recovery-wifi.rc`：Wi-Fi 驱动、配置与
  supplicant 启停；配置只放 `/tmp/recovery`，连接不跨启动保留。
- `portrait.xml`：恢复默认设置后写回本移植的振动、只读挂载、24 小时制、
  反转导航栏、UTC+8、中文与 60% 亮度；并覆盖 `ui.xml` 的
  `tw_samsung_navbar` 默认值，避免主题重载把它重置。

## 9. 验证

### 9.1 离线

- `sh -n` 检查 overlay 脚本；XML / JSON 校验。
- `python3 -m unittest discover -s tools/recovery-patch/tests -v`：17 项通过。
- 用同一 donor、stock、profile 生成未签名镜像，解包后的 ramdisk 树与
  已实机验证的 `build/rd` 逐文件一致（1011 个条目），内核 sha256 一致；
  差异仅在目录 mtime 与 AVB salt。

### 9.2 实机

- 用工具生成 `out4/recovery-test.img`（sha256 `41605dcc…`，AVB 已签名）并刷入。
- 设备 `/twres/portrait.xml`、`/system/bin/taro-wifi-control` 与 overlay 一致。
- TWRP 默认主题、中文、反转导航栏正常；点“恢复默认设置”后各项默认值正确，
  重启保持。
- Wi-Fi 启动服务、扫描、连接正常；重启后网络不保留。
- 详细移植与功能验证见 `docs/notes/twrp-port/notes.md`。

## 10. 测试

```bash
python3 -m unittest discover -s tools/recovery-patch/tests -v
```

覆盖属性解析、机型校验、profile 加载、二进制补丁边界、overlay/重命名/删除、
cpio 打包解包与双层 LZ4 解压。

真实镜像验证建议先只做离线比对：用同一 donor、stock、profile 生成未签名镜像，
解包后与已验证的 ramdisk 树逐文件比较，再决定是否刷入。

## 11. 参考项目

| 项目 | 参考内容 |
| --- | --- |
| [TeamWin Recovery Project (TWRP)](https://github.com/TeamWin/android_bootable_recovery) | recovery 主体、`twrp.flags` / `recovery.fstab` 语义、主题与设置文件格式、`KernelModuleLoader` 的模块加载行为。 |
| [lingqiqi5211/twrp_device_xiaomi_taro](https://github.com/lingqiqi5211/twrp_device_xiaomi_taro) | 首个移植产物基于该项目的 `taro-by-qiqi` TWRP 3.7.1 镜像制作；复用其同代 SM8450 ramdisk、HAL 二进制、主题与 recovery 二进制。 |
| [AOSP android-12.1](https://android.googlesource.com/platform/bootable/recovery/+/refs/heads/android12-release) | 核对 recovery 的模块加载、fstab、AVB 与 `mkbootimg` 行为。 |
| 原厂 vivo A15 recovery / vendor | stock 内核、boot header、分区表基线、vendor 模块与 `aw8697_haptic.bin` 振动波形。 |

本工具不修改 donor 的 recovery 主体逻辑，只做镜像重打包、ramdisk 覆盖和少量
定长二进制字符串替换；所有适配都收敛在 profile 中。
