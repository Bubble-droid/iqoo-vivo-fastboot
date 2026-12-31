# recovery-patch — 按机型与固件修补第三方 recovery

把第三方 recovery（TWRP / OrangeFox 等）的 ramdisk 套到本机原厂 recovery 内核上，
再按 profile 写入分区表、机型识别、触摸模块、振动固件等适配项，产出可刷入的
recovery 镜像。工具默认只生成镜像、哈希和报告，**不刷机**。

> **只适用于 profile 对应的机型和固件组合。**
> 同一个机型换了固件版本，内核、vendor 模块、fstab 或 AVB 链都可能变化，产出的
> recovery 可能无法启动、触摸失效或无法解密。工具用镜像哈希与内核哈希做硬校验，
> 不匹配时直接拒绝；`--allow-mismatch` 只应在自行核对差异后使用。
> 刷 recovery 有风险，先 `--dry-run`，并保留原厂 recovery 备份。

## 依赖

- Python 3.8+（仅标准库）
- AOSP host 工具：`unpack_bootimg`、`mkbootimg`、`avbtool`
- `lz4`、`cpio`
- 可选：`adb`（只用于抓取设备属性快照）

入口脚本会自行设置 `PYTHONPATH`，可在仓库任意位置运行：

```bash
./tools/recovery-patch/recovery-patch --help
```

## 输入

| 参数 | 含义 |
| --- | --- |
| `--donor IMG` | 第三方 recovery 镜像，提供 ramdisk 与 TWRP 主体 |
| `--stock IMG` | 本机同固件原厂 recovery，提供内核、boot header 与分区大小 |
| `--device-props FILE` | 设备 `getprop` 快照，用于机型/平台校验 |
| `--profile NAME` | 内置 profile 名或目录，默认 `pd2172-a15-taro-qiqi` |
| `--avb-key PEM` | AVB 私钥；省略则只产出未签名镜像 |
| `--haptic-firmware BIN` | 原厂 `aw8697_haptic.bin`；省略时镜像可启动，但 UI 振动无声 |
| `--vendor-dir DIR` | 已解出的原厂 vendor 树，用来自动查找振动固件 |
| `--output IMG` | 输出镜像路径 |
| `--report FILE` | 报告路径，默认与输出同名 `.report.md` |
| `--work-dir DIR` | 临时目录；显式指定时默认保留 |
| `--keep-work` | 保留解包后的 ramdisk 树 |
| `--dry-run` | 只校验输入并打印计划，不写文件 |
| `--json` | stdout 输出机器可读摘要 |
| `--force` | 允许覆盖已存在的输出 |
| `--allow-mismatch` | 跳过镜像/内核哈希校验（危险） |
| `--verbose` | 打印逐文件细节 |
| `--list-profiles` | 列出内置 profile |

输入统一放在 `build/input/recovery-patch/`（git 忽略），由
`./dev/prepare-inputs.sh` 准备：

| 文件 | 来源 |
| --- | --- |
| `recovery-stock.img` | 软链接到 OTA 的 `firmware-update/recovery.img`，sha256 与 profile 一致 |
| `recovery-taro-20260906.img` | donor TWRP，优先从上游 release `v20260906` 获取，失败回退本地镜像与 release `build-inputs` |
| `props-pd2172-a15.txt` | 由 OTA `vendor` 分区合成；`--from-device` 改抓真机 |
| `aw8697_haptic.bin` | 从 OTA `vendor` 分区（EROFS）的 `/firmware/` 提取 |

属性快照默认只有 profile 校验所需的键，不需要进 recovery 抓取。要完整快照
（含 recovery 运行期属性）时，先启动到 recovery，再执行：

```bash
./dev/prepare-inputs.sh --from-device
```

脚本会清空序列号、`ro.build.uuid`、`vbmeta` 与 SIM 身份。

donor 是第三方镜像，原始项目是
[lingqiqi5211/twrp_device_xiaomi_taro](https://github.com/lingqiqi5211/twrp_device_xiaomi_taro)。
`dev/prepare-inputs.sh` 优先从该项目固定 release `v20260906` 下载
`recovery-taro-20260906.img`；下载失败或摘要不符时，依次回退本机可能存在的
`releases/build-inputs/assets` 镜像（git 忽略，新克隆没有）与 release
`build-inputs` 存档。各路径都按 profile 固定的 sha256 校验，也可用 `--donor`
指定自备镜像。

## 快速开始

```bash
# 备齐输入：stock recovery 与 donor 用软链接，props 与振动固件落成文件
./dev/prepare-inputs.sh

./tools/recovery-patch/recovery-patch \
  --donor build/input/recovery-patch/recovery-taro-20260906.img \
  --stock build/input/recovery-patch/recovery-stock.img \
  --device-props build/input/recovery-patch/props-pd2172-a15.txt \
  --haptic-firmware build/input/recovery-patch/aw8697_haptic.bin \
  --avb-key ~/.config/iqoo-vivo-fastboot/avb.pem \
  --output build/out/patches/recovery-patch/recovery-pd2172-twrp-3.7.1.img \
  --dry-run
```

确认计划后去掉 `--dry-run` 再运行。输出：

- `recovery-patched.img`：已签名镜像；
- `recovery-patched.sha256`：镜像哈希；
- `recovery-patched.report.md`：输入哈希、应用的补丁、警告与适用范围。

生成后可交给 `ota2fastboot --recovery recovery-patched.img --avb-key …`
打进完整刷机包；该参数会按 OTA 的 recovery 分区大小校验并重算 hash footer。

## 校验与拒绝条件

1. `--donor` 的 sha256 必须匹配 profile。
2. `--stock` 的 sha256 必须匹配 profile。
3. 从 stock 解出的内核 sha256 必须匹配 profile。
4. `--device-props` 的平台与硬件必须匹配；机型属性缺失只警告，因为 recovery
   启动前常显示 donor 的属性。
5. 二进制补丁的查找串必须**恰好出现一次**，替换串不得更长。
6. `avbtool verify_image` 必须通过。

任何一项失败都停止，不猜测兜底。哈希不匹配通常意味着换了固件、换了 donor，
或镜像被重新打包过。

## 内置 profile

`profiles/pd2172-a15-taro-qiqi/` 对应：

| 项 | 值 |
| --- | --- |
| 设备 | iQOO 9 Pro / iQOO 9（项目号 `PD2172` / `PD2171`），device `2022` |
| 平台 | SM8450 `taro` / `ukee` |
| 固件 | 国行 `PD2172F_EX_A_15.3.19.0.W30` |
| donor | `taro-by-qiqi` TWRP 3.7.1，sha256 `86b2db6b…` |
| stock | 原厂 recovery，sha256 `c58ed4ca…` |
| 内核 | sha256 `632dc74f…` |

profile 包含：

- `overlay/`：`init.recovery.qcom.rc`、`prop.default`、`recovery.fstab`、
  `twrp.flags`、`variant-script.sh`、`twrp-early-mounts.sh`、Wi-Fi 控制脚本、
  主题亮度上限等；
- `binary_patches`：把触摸模块串改成 `vivo_ts.ko`，把设置路径
  `/mnt/vendor/persist/TWRP` 改成 `/persist/TWRP`；
- `rename`：保留 donor 的 `wpa_cli` 为 `wpa_cli.real`，让 overlay 的包装脚本生效；
- `remove`：删除 donor 自带的其他机型内核模块目录；
- 可选振动固件：原厂 `aw8697_haptic.bin`。

新增机型时复制该目录，改 `profile.json` 与 `overlay/`，并把三个哈希固定下来。
不同固件请新建 profile，不要放宽旧 profile。

内置 profile 的离线比对与实机验证记录见
[任务记录](../../docs/records/recovery-port/record.md)。

## 测试

不依赖设备、镜像或网络：

```bash
python3 -m unittest discover -s tools/recovery-patch/tests -v
```

覆盖属性解析、机型校验、profile 加载、二进制补丁边界、overlay/重命名/删除、
cpio 打包解包与双层 LZ4 解压。

真实镜像验证建议先只做离线比对：用同一 donor、stock、profile 生成未签名镜像，
解包后与已验证的 ramdisk 树逐文件比较，再决定是否刷入。

## 参考项目

本工具的移植与适配修复主要参考了以下项目：

| 项目 | 参考内容 |
| --- | --- |
| [TeamWin Recovery Project (TWRP)](https://github.com/TeamWin/android_bootable_recovery) | recovery 主体、`twrp.flags` / `recovery.fstab` 语义、主题与设置文件格式、`KernelModuleLoader` 的模块加载行为。 |
| [lingqiqi5211/twrp_device_xiaomi_taro](https://github.com/lingqiqi5211/twrp_device_xiaomi_taro) | **首个移植产物基于该项目的 `taro-by-qiqi` TWRP 3.7.1 镜像制作**；复用其同代 SM8450 ramdisk、HAL 二进制、主题与 recovery 二进制。 |
| [AOSP android-12.1](https://android.googlesource.com/platform/bootable/recovery/+/refs/heads/android12-release) | 核对 recovery 的模块加载、fstab、AVB 与 `mkbootimg` 行为。 |
| 原厂 vivo A15 recovery / vendor | stock 内核、boot header、分区表基线、vendor 模块与 `aw8697_haptic.bin` 振动波形。 |

本工具不修改 donor 的 recovery 主体逻辑，只做镜像重打包、ramdisk 覆盖和少量
定长二进制字符串替换；所有适配都收敛在 profile 中。
