# boot-patch — 给 GKI boot.img 注入 KernelSU 并重签 AVB

把 KernelSU 的 LKM 注入 `boot.img` 的 ramdisk，可选替换同 KMI 的内核，
再按原分区大小重算 AVB hash footer。输出可直接交给
`ota2fastboot --boot`，或单独 `fastboot flash boot`。工具**只生成镜像**，
不刷机。

> **只适用于 GKI boot 镜像。** 当前实现按 Android boot header v3/v4 处理，
> KernelSU 资源按 `aarch64` + KMI 选择；非 GKI 内核、非 arm64、Magisk 已修补
> 的 ramdisk 会被拒绝。刷机前先备份原厂 `boot.img`。

## 依赖

- Python 3.8+（仅标准库）
- AOSP host 工具：`unpack_bootimg`、`mkbootimg`、`avbtool`
- `lz4`、`cpio`

入口脚本会自行设置 `PYTHONPATH`，可在仓库任意位置运行：

```bash
./tools/boot-patch/boot-patch --help
```

## 输入

| 参数 | 含义 |
| --- | --- |
| `--boot IMG_OR_DIR` | 输入：`boot.img`，或包含 `boot.img` / `firmware-update/boot.img` 的 OTA 目录 |
| `--output IMG` | 输出的 `boot.img` |
| `--kernel IMAGE` | 可选：替换内核；必须与原镜像同 KMI、同架构 |
| `--avb-key PEM` | AVB 私钥；默认 `~/.config/iqoo-vivo-fastboot/avb.pem` |
| `--no-sign` | 跳过 AVB footer（仅用于查看产物结构） |
| `--partition-size SIZE` | AVB 分区大小；默认取输入 footer 的 `Image size` 或文件大小 |
| `--ksu-init FILE` | KernelSU init stub；默认用资源目录里的 `ksuinit-<arch>` |
| `--ksu-module FILE` | KernelSU LKM；默认用 `lkm-<arch>-<kmi>_kernelsu.ko` |
| `--resources DIR` | 资源目录，默认 `build/input/boot-patch`（旧 `resources/boot-patch` 兼容） |
| `--arch ARCH` | 覆盖 KernelSU 架构，默认从内核 Image 探测 |
| `--kmi KMI` | 覆盖 KMI（例如 `android12-5.10`），影响 LKM 资源选择 |
| `--allow-kmi-mismatch` | 允许 `--kernel` 跨 KMI 或跨架构（危险） |
| `--boot-signature FILE` | 用指定 boot v4 签名块，替代输入里的签名块 |
| `--no-boot-signature` | 丢掉 boot v4 签名块 |
| `--report FILE` | 报告路径，默认与输出同名 `.report.md` |
| `--work-dir DIR` / `--keep-work` | 临时目录与保留解包结果 |
| `--dry-run` | 只校验并打印计划，不写镜像 |
| `--json` | stdout 输出机器可读摘要 |
| `--force` | 覆盖已存在的输出 |

输入资源由 `./dev/prepare-inputs.sh` 准备，落在 git 忽略的
`build/input/boot-patch/`：

| 文件 | 来源 |
| --- | --- |
| `ksuinit-aarch64` | KernelSU release `v3.3.1` 的 `ksuinit-aarch64`（上游优先） |
| `lkm-aarch64-android12-5.10_kernelsu.ko` | 同一 release 的 `lkm-aarch64-android12-5.10_kernelsu.ko`（上游优先） |

两个文件都按固定 sha256 校验；上游下载失败、超时或摘要不符时，依次回退本机
可能存在的 `releases/build-inputs/assets` 镜像（git 忽略，新克隆没有）与 release
`build-inputs` 存档。换 KernelSU 版本时同时更新版本号和哈希。

## 快速开始

```bash
# 准备 KernelSU 资源
./dev/prepare-inputs.sh

# 先看计划
./tools/boot-patch/boot-patch \
  --boot build/input/android/firmwares/update-full/PD2172F_EX_A_15.3.19.0.W30.V000L1-update-full \
  --avb-key ~/.config/iqoo-vivo-fastboot/avb.pem \
  --output build/out/patches/boot-patch/boot-patched.img \
  --dry-run

# 生成镜像
./tools/boot-patch/boot-patch \
  --boot build/input/android/firmwares/update-full/PD2172F_EX_A_15.3.19.0.W30.V000L1-update-full \
  --avb-key ~/.config/iqoo-vivo-fastboot/avb.pem \
  --output build/out/patches/boot-patch/boot-patched.img
```

输出：

- `boot-patched.img`：已注入 KernelSU、已重签 AVB 的 boot 镜像；
- `boot-patched.sha256`：镜像哈希；
- `boot-patched.report.md`：输入/内核/资源哈希、应用步骤、警告。

把产物交给完整刷机包：

```bash
./ota2fastboot.py /path/to/<full-ota> \
  --boot build/out/patches/boot-patch/boot-patched.img \
  --avb-key ~/.config/iqoo-vivo-fastboot/avb.pem
```

`--boot` 会用 OTA 的 boot 分区大小校验，并再次重算 hash footer；因此
boot-patch 先签一次、打包时再签一次是预期行为。

## ramdisk 布局

与 `ksud boot-patch` 的 LKM 模式一致：

| 路径 | 内容 |
| --- | --- |
| `init` | KernelSU 的 `ksuinit`（模式 0755） |
| `init.real` | 原厂 `init` |
| `kernelsu.ko` | 对应 KMI 的 KernelSU LKM（模式 0755） |
| `ksu_config` | `bundled=1`，表示 LKM 随 ramdisk 提供 |

再次对已修补镜像运行时，保留原 `init.real`，只替换 `init`、`kernelsu.ko`
并合并 `ksu_config` 里的其他标志。检测到 Magisk 标记（`init.magisk.rc`、
`overlay.d`、`.backup`）时拒绝处理。

ramdisk 的压缩格式从输入探测：legacy LZ4、LZ4 frame、gzip 或无压缩；重打包时
保持外层格式。cpio 用 `newc`，文件属主统一为 0:0。

## boot v4 签名与 AVB

- boot header v4 的内嵌签名块默认从输入原样复制，只更新 header 里的
  `signature_size`，**不重算签名**。AOSP `mkbootimg` 明确说明该签名只用于
  VTS，bootloader 校验的是 AVB footer；设备上已修补的 boot 也保留了旧签名。
- AVB footer 按新内容重算：默认沿用输入 footer 的分区名、算法、salt、分区
  大小、rollback 索引与 flags，可用 `--partition-name` / `--avb-algorithm` /
  `--salt` / `--partition-size` 覆盖。
- AVB footer 里的 `Prop:` 属性（`com.android.build.boot.fingerprint`、
  `os_version`、`security_patch` 等）原样复制。它们是 boot 的元数据，丢掉会
  让 KeyMint 认为 boot patchlevel 变化，可能导致解锁时 keyblob 升级失败。
- 签名后立即用 `avbtool verify_image` 校验；失败则工具返回非零，不留下
  “看起来成功”的产物。

## 可选替换内核（--kernel）

`--kernel` 只替换 kernel 字节、重打包并重签 AVB，不负责获取或构建内核。
替换前会：

1. 从输入内核与替换内核的版本串解析 KMI（如 `android12-5.10`）；
2. 校验两者 KMI 与架构一致，不一致时默认拒绝；
3. 同 KMI 但补丁版本不同（如 `5.10.233` → `5.10.272`）只警告，这是正常的
   GKI 小版本升级。

替换内核必须是未压缩的 arm64 `Image`（偏移 `0x38` 为 `ARMd`）。不同 KMI、
mainline 或非 ACK 内核不应使用该参数。

同 KMI 只保证符号 ABI，不保证能跨 Android 大版本启动。实测把 A12 的
`5.10.66` 内核放进 A15 底包的 boot 会 bootloop；替换内核应与设备的
`vendor` / `vendor_boot` / firmware 同版本，优先使用同一分支、更新的 ACK
GKI `Image`。

## Hybrid Mount / overlayfs

overlayfs 模块挂载由 KernelSU 的 **Hybrid Mount metamodule** 提供，不是本工具
写入 boot 的内容。部署顺序：

1. 刷入本工具生成的 `boot.img`，重启；
2. 在 KernelSU Manager 安装 Hybrid Mount metamodule，重启；
3. 再安装普通模块（Hybrid Mount 有 pending update 时 KernelSU 会阻止安装）。

Hybrid Mount 配置在 `/data/adb/hybrid-mount/config.toml`，设备实测使用
`overlay_mode=ext4`、`default_mode=overlay`；模块内容按目录做只读 overlay。

## 校验与拒绝条件

1. 输入必须是 Android boot 镜像，且能解出 kernel 与 ramdisk。
2. 内核必须能解析出 `androidN-M.m` KMI；否则要求 `--kmi`。
3. KernelSU init/LKM 必须是目标架构的 ELF；资源哈希由
   `dev/prepare-inputs.sh` 校验。
4. `--kernel` 的 KMI/架构必须与输入一致，除非显式
   `--allow-kmi-mismatch`。
5. 修补后内容不能超过 `--partition-size`；默认沿用输入分区大小。
6. 签名后 `avbtool verify_image` 必须通过。

## 测试

不依赖设备、镜像或网络：

```bash
python3 -m unittest discover -s tools/boot-patch/tests -v
```

覆盖 KMI/架构解析、同 KMI 校验、ramdisk 注入与幂等、Magisk 拒绝、cpio 与
LZ4 往返、boot v4 签名追加/替换、OTA 目录探测。

真实镜像建议先离线比对：用同一 OTA `boot.img` 生成产物，解包 ramdisk 后与
设备上已验证的 KernelSU 修补镜像逐文件比较，再决定是否刷入。

## 参考

| 项目 | 参考内容 |
| --- | --- |
| [KernelSU](https://github.com/tiann/KernelSU) | LKM 注入布局、`ksuinit`、`ksu_config`、KMI 解析与 `ksud boot-patch` 行为。 |
| [AOSP mkbootimg](https://android.googlesource.com/platform/system/tools/mkbootimg/) | boot header v3/v4、内嵌签名块与 AVB footer 语义。 |
| [Hybrid Mount](https://github.com/Hybrid-Mount/meta-hybrid_mount) | overlayfs metamodule 的挂载与配置方式。 |
