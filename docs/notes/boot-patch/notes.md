# boot-patch 与 `ota2fastboot --boot`

日期：2026-12-10 16:23 ~ 16:58

## 目标

在现有 iQOO 9 Pro（PD2172F）GSI 工具链中：

- 新增 `tools/boot-patch`：由 `boot.img` 或 OTA 目录生成注入 KernelSU LKM、
  可选替换同 KMI 内核、并自动重签 AVB 的 `boot.img`。
- 新增 `ota2fastboot --boot IMG`：把准备好的 boot 镜像放进完整刷机包，
  按 OTA boot 分区大小校验并重新签 AVB。

## 设备与前提

- PD2172F，Android 15 底包，测试时系统为 Android 17 GSI。
- 内核 `5.10.233-android12-9`，KMI `android12-5.10`，aarch64，无 `init_boot`。
- 设备已有 KernelSU 3.3.1；boot 分区 96 MiB（`100663296` 字节）。
- boot header v4，kernel 为未压缩 `Image`，ramdisk 为 legacy LZ4。
- 原厂 boot 的 AVB footer 与 v4 内嵌签名都能用本机测试 key 验证；bootloader
  实际校验 AVB footer，不校验 v4 内嵌签名。

## ramdisk 修补布局

与 `ksud boot-patch` 的 LKM 模式一致：

| 路径 | 内容 |
| --- | --- |
| `init` | KernelSU 的 `ksuinit-<arch>` |
| `init.real` | 原厂 `init` |
| `kernelsu.ko` | 对应 KMI 的 KernelSU LKM |
| `ksu_config` | `bundled=1` |

- 已是 KernelSU 修补过的 ramdisk 时保留 `init.real`，只替换 `init`、
  `kernelsu.ko`，并合并 `ksu_config` 里其他标志。
- 检测到 Magisk 标记（`init.magisk.rc`、`overlay.d`、`.backup`）时拒绝。
- ramdisk 外层压缩格式从输入探测：legacy LZ4、LZ4 frame、gzip 或无压缩；
  重打包保持外层格式。cpio 使用 `newc`，属主 0:0。

## AVB 与 boot v4 签名

- boot header v4 内嵌签名块默认原样复制，只更新 header 的
  `signature_size`。AOSP `mkbootimg` 注释明确该签名只用于 VTS；
  bootloader 校验 AVB footer。设备上原有 KernelSU boot 也保留了旧签名并
  能正常启动。
- AVB footer 按新内容重算，沿用输入 footer 的分区名、算法、salt、分区大小、
  rollback 索引和 flags，可用 `--partition-name` / `--avb-algorithm` /
  `--salt` / `--partition-size` 覆盖。
- footer 里的 `Prop:` 属性原样复制。`com.android.build.boot.*`
  （fingerprint、os_version、security_patch）是 boot 的元数据；第一次实现漏掉
  这些属性后，设备能开机但解锁失败，见下文。
- 签名后立即 `avbtool verify_image`，失败返回非零且不留下成功产物。

## 可选 `--kernel`

- 只替换 kernel 字节、重打包与重签 AVB，不负责获取或构建内核。
- 从输入与替换内核的版本串解析 KMI（如 `android12-5.10`），校验同 KMI、
  同架构；不同 KMI 默认拒绝，`--allow-kmi-mismatch` 才能放行。
- 同 KMI 但补丁版本不同（如 `5.10.233` → `5.10.272`）只警告。
- 替换内核必须是未压缩的 aarch64 `Image`（偏移 `0x38` 为 `ARMd`）。
- 同 KMI 只保证符号 ABI，不保证跨 Android 大版本可启动。实测把 A12 的
  `5.10.66` 内核放进 A15 底包的 boot 会 bootloop；替换内核应与设备的
  `vendor` / `vendor_boot` / firmware 同版本。

## ota2fastboot `--boot`

- 接受 boot 镜像或包含 `boot.img` / `firmware-update/boot.img` 的目录。
- 只接受 raw 镜像；sparse 直接报错。
- 以 OTA `boot.img` 大小作为物理分区大小，数据部分不得超过。
- 需要 `--avb-key`，不能与 `--keep-avb` 同用；替换后重算 hash footer 并
  重签，`avbtool verify_image` 通过。
- 同时使用 `--gsi` 时，GSI 内核基线检查读取替换后的 boot 镜像。
- `dev/build-device.sh` 把 boot-patch 作为最后一个工具步骤，产物通过
  `--boot` 进入完整刷机包。

## 资源

`./dev/prepare-inputs.sh` 从 `build-inputs` release 下载并校验：

| 文件 | sha256 |
| --- | --- |
| `ksuinit-aarch64` | `365c66e5435a9ecdb3dbb23ceda2d9253568defeee3682af95220087094eff5d` |
| `lkm-aarch64-android12-5.10_kernelsu.ko` | `11373ebe84e2ff1848b0e075f6ad325b96f298f19c45db5c180a48119e476256` |

两者来自 KernelSU v3.3.1，与设备原有 ramdisk 内的文件哈希一致。LKM 名称
编码 KMI；换 KMI 需换资源并更新 `KSU_LKM_NAME`。

## 验证

### 单测

```bash
python3 -m unittest discover -s tests
python3 -m unittest discover -s tools/boot-patch/tests
```

覆盖 KMI/架构解析、同 KMI 校验、ramdisk 注入与幂等、Magisk 拒绝、cpio 与
LZ4 往返、boot v4 签名追加/替换、OTA 目录探测、boot 镜像校验与复制。

### 离线比对

用同版本 OTA `boot.img` 生成产物，解包 ramdisk 后与设备原有 KernelSU boot
比对：

- `init`、`init.real`、`kernelsu.ko`、`ksu_config` 四个文件 sha256 全部一致。
- 文件集合与设备现有 ramdisk 无差异。

### 离线完整构建

`ota2fastboot --boot ... --no-super --no-scripts` 跑通：

- `firmware-update/boot.img` 被替换，刷机项指向该文件；
- 重算 hash footer 后 `avbtool verify_image` 通过；
- 报告写入 Boot 段。

### 实机

1. 从设备回读 boot 备份，校验大小 96 MiB、AVB footer 通过。
2. `fastboot flash boot` 写入 boot-patch 产物并重启。
3. 开机完成，回读 boot 分区 sha256 与产物完全一致。
4. KernelSU：
   - `ksud 3.3.1 (uapi: 5)`；
   - dmesg 出现 `KernelSU: ksu fd installed`；
   - `ro.boot.verifiedbootstate=green`、`ro.boot.flash.locked=1`。
5. Hybrid Mount：
   - metamodule 与 `hybrid-mount status` 正常；
   - `degraded=false`，`operation_errors=[]`、`partition_errors=[]`；
   - 当前无模块请求 overlay，`storage_mode=none`、挂载数为 0 属正常。

### 漏掉 AVB footer 属性的回归

第一次实机刷入的产物只重算了 hash footer，没有复制 footer 里的
`com.android.build.boot.*` 属性；开机、KernelSU 和 AVB 校验都正常，但解锁时
`SyntheticPasswordCrypto.decryptBlob` 失败，`keystore2` 报
`upgrade_keyblob_if_required_with`、KeyMint `-38`，界面黑屏后退回锁屏。

- 原厂 boot 与 `scripts/bash/resign.sh` 重签后的 boot 都保留了这些属性；
  `resign.sh` 的 `info_props` 就是做这件事。
- 修复：`boot-patch` 与 `ota2fastboot` 重签 hash footer 时复制全部 `Prop:`
  属性，并保留 rollback 索引与 flags；新增属性解析单测。
- 用设备备份重新产出后刷入，解锁成功；KernelSU、AVB、Hybrid Mount 均正常。
- `ro.boot.boot_patchlevel` 在修复前后都为空，因此 KeyMint 具体走哪条属性
  路径尚未完全证实；但“属性必须保留”与原厂行为一致，且实测修复有效。

### `--kernel` 替换内核

用 PD2172F 的两个内核做了对比，输入都是补好 AVB 属性的 `boot-patched.img`：

- 同版本 A15 内核 `5.10.233-android12-9`：
  - 产物中 kernel 的 sha256 与输入 `Image` 完全一致，AVB 校验通过；
  - 刷入后正常开机，`uname -r` 不变；
  - `camera`、`vivo_ts` 等 vendor 模块正常加载（`/proc/modules` 454 项）；
  - KernelSU 正常，KeyMint 无 keyblob 错误，Hybrid Mount `degraded=false`；
  - 回读 boot 与产物 sha256 一致。
- A12 内核 `5.10.66-android12-9`（KMI 同为 `android12-5.10`）：
  - 工具正确解析 KMI、只警告补丁版本不同；产物 AVB 校验通过；
  - 刷入后 bootloop；bootloader 接受镜像，说明重打包与签名链路有效；
  - 手动进 fastboot 刷回 `boot-patched.img` 后恢复；
  - 判断为 A12 内核与 A15 `vendor` / `vendor_boot` / firmware 不匹配，
    不是 `--kernel` 的打包问题。
- 结论：`--kernel` 的替换、重打包、重签链路已实机验证可启动；跨 Android
  大版本替换不可取，应使用同分支、与 vendor 同版本的 ACK GKI `Image`。

## 未验证与风险

- `--kernel` 的同版本替换已实机验证可启动；跨 Android 大版本的 A12
  `5.10.66` 内核在 A15 vendor 上 bootloop，说明同 KMI 不足以保证可启动。
- v4 内嵌签名未重算，依赖 bootloader 不校验它；AOSP 注释与设备既有行为支持
  这一结论，但不同厂商 bootloader 可能不同。
- AVB 自签依赖设备接受自定义 key；本机已验证，其他机器需要自行确认。
- 回读分区用 `adb exec-out dd` 时，部分 `dd` 会把统计信息追加到 stdout，需按
  分区大小 `truncate` 后再校验。
