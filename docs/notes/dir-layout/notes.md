# build 目录分层与 release 单包整理

## 目标

统一全仓库的路径约定：

- 构建输入：`build/input/<分类>/`，由 `dev/prepare-inputs.sh` 下载、提取或手工放入，仓库不跟踪。
- 构建临时文件：`build/tmp/<分类>/`，生成过程使用，结束后清掉。
- 用户输出：`build/out/<分类>/`，可直接使用或刷入的产物。

旧 `resources/`、`build/<包名>/` 与 `.android/` 路径保持兼容回退，不删除原始 OTA、GSI、用户数据、固件或备份。`.android` 迁到 `build/input/android`，原位置可保留软链接。

`releases/build-inputs` 从分散的 release 资产改为单个压缩包。`assets/` 镜像保留基于项目根目录的可编辑输入树（`assets/build/input/...`），只在上传时由 `dev/release-archive.py` 确定性压缩成 `build-inputs.tar.gz`；手动下载后在项目根解压即可落入 `build/input/...`。

## 最终目录约定

### 输入 `build/input/`

| 目录 | 内容 |
| --- | --- |
| `build/input/android/` | 原 `.android/`（OTA、GSI、字体等本机输入） |
| `build/input/font-patch/` | `porsche-none.ttf`、字体输入 |
| `build/input/gsi-adapt/` | `framework-res.apk`、`org.codeaurora.ims.apk`、属性快照 |
| `build/input/recovery-patch/` | donor TWRP、原厂 recovery 软链接、属性快照、振动固件 |
| `build/input/boot-patch/` | `ksuinit-aarch64`、`lkm-...kernelsu.ko`、boot-patch 工具输入 |
| `build/input/udfps-fix/` | `fpui-dex-pd2172f-a15.dex`（模块构建输入） |
| `build/input/overrides/` | font-patch / gsi-adapt 生成的 overrides，作为 `ota2fastboot --overrides` 输入 |

### 临时 `build/tmp/`

`prepare-inputs`、`font-patch`、`recovery-patch`、`boot-patch`、`gsi-adapt`、`modules`、`ota2fastboot`、`release-sync` 各自一类。用完即清。

### 输出 `build/out/`

| 目录 | 产物 |
| --- | --- |
| `build/out/fastboot/` | `ota2fastboot` 默认输出目录（各机型 `*-fastboot/` 线刷包，原 `build/out/ota/`） |
| `build/out/patches/` | recovery-patch / boot-patch 生成的镜像 |
| `build/out/modules/kernelsu/` | KernelSU 模块 zip（用户手动安装） |
| `build/out/modules/xposed/` | Xposed APK（用户手动安装） |

## 实施过程

1. `releases/build-inputs/assets/` 从 6 个平铺文件改为项目根布局的 `build/input/...` 树；新增 `dev/release-archive.py`（`create`/`sha256`/`members`/`verify` 子命令），以固定 mtime/mode/uid/gid 确定性打单包。
2. `dev/release-sync.sh` 改为只上传单个 `<tag>.tar.gz`，自动校正 notes 中包摘要与成员表，删除线上其余分散资产；`notes.md` 与 `releases/README.md` 同步改为单包说明。
3. `dev/prepare-inputs.sh` 临时目录改到 `build/tmp/prepare-inputs`；下载单包并校验包 sha256 与每个成员摘要，解压到临时树后按需复制缺失输入，不覆盖已有文件。`RESOURCES_DIR`/`OTA_DIR`/`GSI_DIR` 等环境变量覆盖保留。
4. `dev/build-device.sh` 默认输入改 `build/input`、OTA/GSI 回退旧 `.android`，输出改 `build/out/fastboot/...`，recovery/boot 镜像到 `build/out/patches/...`，模块产物由各 build.sh 写 `build/out/modules/...`。
5. `dev/clean.sh` 默认清 `build/out`、`build/tmp` 与缓存；`--resources` 清 `build/input` 可再生内容，保留 android 软链接与 `.nobackup`、`boot-device-backup*`，并兼容旧 `resources/` 清理。
6. `ota2fastboot` 默认输出改为 `build/out/fastboot/<post-version>-fastboot`（见文末“后续改名”）；新增 `tmp_root()`，把 super-head、AVB 临时目录、verify 暂存、overrides 工作目录统一放入 `build/tmp/ota2fastboot`。包内 `.raw/`、`meta/`、`super.img.tmp` 旧布局与位置参数、`--output` 行为不变。
7. 各工具默认工作目录改到 `build/tmp/<tool>`；boot-patch 默认资源改 `build/input/boot-patch`（旧路径回退）；gsi-adapt overlay 临时目录改 `build/tmp/gsi-adapt`；测试断言同步更新。
8. 模块构建：公共 `build-lib.sh` 临时目录到 `build/tmp/modules`，`pack_module_zip` 支持 `zip路径=>源文件` 映射，使 dex 不必留在模块目录；KernelSU zip 与 Xposed APK 输出到 `build/out/modules/`，README 同步。
9. 清理 `.gitignore`：删除 `releases/` 与四个模块目录的子 `.gitignore`，根规则统一纳入 `/releases/*/assets/`；移除旧目录项 `/resources`、`/overrides`、`/firmware-update`、`/oem.txt`、`/device-info.txt`。
10. 本机已忽略文件迁移：先 dry-run 列清单，再把原 `resources/<分类>/` 迁入 `build/input/<分类>/`；`build/input/android` 新建为指向原外部 android 目录的软链接（未改动该目录内容），recovery 软链接改为绝对目标；模块目录内的历史中间产物移到 `build/tmp/modules/legacy/`。未删除任何备份或原始数据。

## 偏差与结论

- font-patch 与 gsi-adapt 的 overrides 是打包输入而非用户安装产物，仍放在 `build/input/overrides/`；`build/out/patches/` 只放最终镜像。
- `.agents/references/` 下的第三方仓库 `.gitignore` 不属于本项目，未改动。
- 旧 `resources/`、`.android/`、`build/<包名>/` 仅作为只读兼容回退，新流程不再写入。

## 验证

- `python3 -m unittest discover -s tests -v`：28 项通过。
- font-patch 46 项、recovery-patch 17 项、boot-patch 16 项、gsi-adapt 60 项、ota-sync 35 项单测全部通过。
- `dev/prepare-inputs.sh --check`：迁移后全部输入就位并通过摘要校验。
- `dev/clean.sh --dry-run`：只列出可再生成缓存与临时目录，未触及输入与备份。
- `dev/build-device.sh --dry-run`：完整跑到 ota2fastboot 计划校验通过，输出路径为 `build/out/fastboot/...`。
- `dev/release-archive.py verify`：单包摘要与 6 个成员摘要全部匹配。

## 后续改名：`build/out/ota` -> `build/out/fastboot`

上述改造完成后，发现 `build/out/ota/` 内实际是各机型的 `*-fastboot/` 线刷包（含 `flash.sh`、`manifest.json`），并非 OTA 包本身。`ota` 容易让人误以为里面是 OTA 产物，与内容不符，故改名：

- `build/out/fastboot/` 与 `build/out/modules/`、`build/out/patches/` 并列，子目录仍保持 `<OTA 名称>-fastboot` 命名。
- `ota2fastboot/builder.py` 的 `_output_dir()`、`dev/build-device.sh` 的 `OUTPUT_DIR`、`dev/build-gsi.sh`、`README.md`、`README.en.md` 中所有 `build/out/ota` 引用替换为 `build/out/fastboot`。
- README 中遗留的旧示例 `build/PD...-fastboot/`、`cd build/<...>-fastboot`、`build/<名>/.raw/` 一并修正为 `build/out/fastboot/...`。
- 实际产物目录仅 `mv` 改名，未改动包内文件；`meta/build.log` 记录的是构建当时路径，属历史日志，未改写。
- 改名不影响 release 资产（资产只含 `build/input/...`），`release-sync` dry-run 为 no-op。
- 验证：全仓库活动文件无 `build/out/ota` 残留；`prepare-inputs --check`、`build-device --dry-run`、全部单测（主 28 / font 46 / recovery 17 / boot 16 / gsi-adapt 60 / ota-sync 35）与 `dev/*.sh` 语法检查通过。未做实机刷机。

未做实机刷机、清数据或写入设备验证；以上结论只覆盖仓库内单测与 dry-run。
