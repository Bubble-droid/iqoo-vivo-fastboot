# iQOO / vivo 卡刷包转线刷包工具

**中文** | [English](README.en.md)

`ota2fastboot.py` 把 **已解包的 vivo / iQOO 全量卡刷包**（block OTA）转换成完整的
Fastboot 线刷包，自带 Linux / macOS bash 与 Windows PowerShell（`.cmd` 启动器）
刷机脚本。默认入口为安全线刷 `./flash.sh` / `.\flash.cmd`，完整线刷为
`./flash-full.sh` / `.\flash-full.cmd`。

> **免责声明**
>
> 本项目及生成的刷机包仅在 iQOO 9 Pro 上完成过实机刷入测试。测试通过不代表其他
> 机型可以安全刷入，也不代表同机型（其他批次、制式或系统版本）一定可以安全刷入。
> 刷机存在变砖、数据丢失等风险；是否刷入由你自行判断，风险与后果由你自行承担。

## 快速开始

```bash
git clone <repo>
cd <repo>
./ota2fastboot.py /path/to/<full-ota>
```

- 默认输出 `build/out/fastboot/<OTA 名称>-fastboot/`；名称取自 OTA 元数据
  `post-version`，不是来源目录名。
- 默认**不读取设备**；先看计划加 `--dry-run`，需要按手机探测时加 `--probe-device`。
- 默认保留 dm-verity 并重签 AVB 链，需要 `--avb-key` 指向 PEM 私钥；密钥生成见
  [AVB、密钥与基带](docs/guide/zh/avb.md)。只想保留原厂 AVB 时加 `--keep-avb`。
- Windows 目标加 `--target-platform windows`，脚本改为 `verify.cmd` / `flash.cmd`。

生成后：

```bash
cd build/out/fastboot/<OTA 名称>-fastboot
chmod +x ./*.sh
./verify.sh       # 校验 manifest.sha256
./flash.sh        # 默认：只刷 Android 分区，保留 bootloader 与 fastboot 退路
./flash-full.sh   # 完整线刷：包含 bootloader 与 UFS 固件
```

完整参数、输出结构和刷机脚本说明见 [使用指南](docs/guide/zh/usage.md)。

## 核心能力

- 重建 `super.img` 中的动态分区；支持完整、分段与 Brotli `new.dat`，以及
  ext4 / EROFS、boot v3/v4、vendor_boot v3/v4。
- 支持 `--gsi` 替换 `system`、`--recovery` / `--boot` 替换物理分区、`--overrides`
  构建期覆盖文件，并自动重算 hashtree / 重签 AVB；`--gsi` 构建默认清理仍挂载
  原厂分区中的 ART 预编译产物、原厂 overlay、不可用或仅辅助服务的原厂 APK，
  并按实际镜像大小重建分区，可用 `--keep-stock-files` 关闭。
- 可探测已连接的 ADB 设备，读取 `super` 大小、OEM/VGC 身份与机型；默认关闭以保证
  构建可复现。
- 生成安全/完整/含 modem 三类刷机清单，支持 Linux、macOS 与 Windows 目标平台。
- 详细范围、限制与环境要求见 [适用范围](docs/guide/zh/scope.md)；功能细节见
  [功能细节](docs/guide/zh/features.md)。

## 文档

| 文档 | 内容 |
| --- | --- |
| [文档索引](docs/README.md) | 全部文档与子目录入口 |
| [适用范围、功能与环境要求](docs/guide/zh/scope.md) | 支持的 OTA、机型/CPU、功能、构建与刷机端依赖 |
| [使用指南](docs/guide/zh/usage.md) | 快速开始、输出结构、刷机与校验脚本、常用选项与示例、机型检查 |
| [功能细节](docs/guide/zh/features.md) | GSI、`--recovery`、`--boot`、`--overrides`、设备探测、构建校验 |
| [AVB、密钥与基带](docs/guide/zh/avb.md) | dm-verity、自签 AVB 链、`dev/generate-keys.sh`、IMEI/基带说明 |
| [构建目录与开发脚本](docs/guide/zh/build.md) | 仓库目录、`build/` 约定、`dev/` 脚本与构建流程 |
| [安全说明与常见问题](docs/guide/zh/troubleshooting.md) | 刷机风险、数据清理、常见报错 |
| [辅助工具](tools/README.md) | `ota-sync`、`font-patch`、`gsi-adapt`、`recovery-patch`、`boot-patch` |
| [KernelSU / Xposed 模块](modules/README.md) | UDFPS 与双击手势、显示颜色、自动亮度、双电芯电池信息、熄屏指纹高亮度与 AOD、通知栏/桌面与小窗流畅度、手电筒亮度与状态同步 |
| [Release 输入镜像](releases/README.md) | `build-inputs`、固件分包 release 与本地镜像布局 |
| [开发记录](docs/notes/README.md) | 已归档任务的目标、方案、过程与验证结论 |

English: [English README](README.en.md) · [English guide index](docs/guide/en/README.md)

## 仓库速览

| 路径 | 说明 |
| --- | --- |
| `ota2fastboot.py` / `ota2fastboot/` | 转换器入口与源码 |
| `common/` | 转换器与 tools 共享的纯函数 |
| `scripts/` | 生成包内的 bash / PowerShell 刷机脚本模板 |
| `dev/` | 构建、输入准备、密钥生成、清理与 release 同步脚本，见 [dev/README.md](dev/README.md) |
| `tools/` | 独立辅助工具，见 [tools/README.md](tools/README.md) |
| `modules/` | KernelSU / Xposed 模块，见 [modules/README.md](modules/README.md) |
| `releases/` | release 输入镜像的本地副本，见 [releases/README.md](releases/README.md) |
| `docs/` | 使用文档与开发记录，见 [docs/README.md](docs/README.md) |
| `build/` | 生成的输入、临时与输出文件（git 忽略） |

更完整的目录与 `build/` 约定见 [构建目录与开发脚本](docs/guide/zh/build.md)。

## 安全提示

- 转换器只生成并校验线刷包，不会刷机、解锁或救砖；设备探测只读。
- 完整线刷会写 bootloader 链和 UFS 固件，没有 EDL 恢复手段时优先用安全线刷。
- 必须解锁 Bootloader；跨版本刷入可能触发 anti-rollback，清空数据会丢失全部文件。
- 请妥善保管 AVB 私钥；泄露后任何人都能为你的设备签系统镜像。

更多内容见 [安全说明与常见问题](docs/guide/zh/troubleshooting.md)。
