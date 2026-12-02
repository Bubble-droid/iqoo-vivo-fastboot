# 拆分 dev/build.sh 的个人默认值

## 目标

- `dev/build.sh` 只保留通用的构建封装与 `--tool` 编排，不再内置 OTA、GSI、密钥、输出目录等本机默认值。
- 本机默认值集中到未跟踪的 `.agents/scripts/build-local.sh`。
- 补齐 `build-local.sh` 默认值中缺失的本地文件，使默认流程可直接运行。

## 现状

- `dev/build.sh` 已被跟踪，但 `DEFAULTS` 写死本机路径；`.android/` 被忽略，其他克隆无法直接使用，修改时还容易冲突。
- `build-local.sh` 默认引用的 `recovery-taro-20260906.img`、`props-pd2172-a15.txt`、`aw8697_haptic.bin` 均不存在。

## 实现

1. `dev/build.sh`
   - 删除 `DEFAULT_PACKAGE` / `DEFAULTS` 与合并默认值的逻辑。
   - 保留参数拆分、占位符替换、从 `ota2fastboot.cli` 读取带值选项、`--tool` 顺序执行。
   - 头部示例改为显式传入 OTA 与选项。
2. `.agents/scripts/build-local.sh`
   - 保存本机 OTA、GSI、overrides、AVB key、输出目录与 recovery 相关路径，均可用环境变量覆盖。
   - 先运行 `font-patch`，再运行 `recovery-patch`，最后调用 `dev/build.sh ... --recovery`。
3. 根 README
   - 把 `dev/build.sh` 描述为无默认值的通用封装，个人默认值放到未跟踪的本地脚本。
4. 补齐缺失文件
   - donor：从 `lingqiqi5211/twrp_device_xiaomi_taro` 的 `v20260906` release 下载 `recovery-taro-20260906.img`，sha256 与 profile 一致。
   - props：`adb shell getprop` 快照。
   - haptic：从已验证 recovery 镜像的 ramdisk 提取 `vendor/firmware/aw8697_haptic.bin`。

## 验证

- `bash -n dev/build.sh`、`bash -n .agents/scripts/build-local.sh` 通过。
- 用临时假工具验证 `dev/build.sh` 的 `--tool` 占位符、带引号参数和位置参数传递。
- `recovery-patch --dry-run` 通过：donor、stock、kernel 哈希均匹配 profile。
- 用补好的输入实际重建到临时目录，`avbtool verify_image` 通过；与已有镜像相比内核与 ramdisk 内容完全一致，仅时间戳导致的压缩差异使整体 sha256 不同。
- `python3 -m unittest discover -s tests`：19 项通过。

## 约束

- 未修改 `--gsi` / `--vendor` / `--recovery` 的行为。
- `.android/` 与 `.agents/` 保持未跟踪，不提交镜像、props 或密钥。
