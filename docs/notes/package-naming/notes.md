# 包名规范化、按功能拆 overlay 与本地密钥重建

日期：2026-12-18 19:52 ~ 20:20

## 目标

1. gsi-adapt 的 overlay APK 按功能分离，包名采用 `io.github.<owner>.<project>.overlay.<feature>.<model>`。
2. Xposed 模块包名采用类似方案 `io.github.<owner>.<project>.xposed.<feature>fix.<model>`。
3. 评估 KernelSU 模块是否同样改名。
4. 用规范信息重新生成 `~/.config/iqoo-vivo-fastboot/` 下的密钥，并提供一键生成脚本。
5. 重构 gsi-adapt profile.json，按 overlay 与静态属性分组。

## 命名来源（全部动态推导，带统一回退）

- owner：git remote origin URL 的 GitHub owner（规范化：首字母大写+连字符 → 全小写无分隔符，如 `Foo-Bar` → `foobar`），回退 `git user.name`，再回退通用默认值。
- project：remote URL basename（`iqoo-vivo-fastboot` → `iqoo_vivo_fastboot`），回退 `iqoo-vivo-fastboot`。
- model：profile `name` 或模块目录名首段（`pd2172f-a16-crdroid` / `pd2172f-brightness` → `pd2172f`），回退 `pd2172f`。
- 全部可用命令行覆盖；README 示例用 `<owner>/<project>/<model>` 占位符，不写死具体值。

## 实施

1. 新增 `common/naming.py`（`detect_namespace` / `detect_model` / `Namespace` / `valid_package`），从 git remote 推导命名空间；`common/__init__.py` 导出。
2. `tools/gsi-adapt/gsi_adapt/cli.py`：
   - `_plan_overlays()` 取代原合并 plan，`power` / `display` / `fod` 各生成一个 APK，包名 `...overlay.<feature>.<model>`；
   - display 与 fod 此前共用一份 `values.xml`，现按 feature 分别渲染；
   - `--namespace-owner` / `--namespace-project` / `--model` 覆盖；profile 顶层 `overlay.package` 仍可显式固定；
   - `_stale_overlays()` 改为提示旧的合并 APK（`dev.gsiadapt.*`）；
   - `--domain power|display|fod` 现在只构建对应功能的 APK，`overlay` 构建全部三个。
3. `modules/common/naming.sh`：shell 侧同样的动态推导，供模块构建脚本 source；`xposed_package <feature>` 输出包名。
4. Xposed 两个模块（`pd2172f-brightness`、`pd2172f-battery`）：
   - `build.sh` 用 `xposed_package` 生成包名与入口类，校验 Java `package` 声明一致；
   - 修改 `hook/*.java` 包声明与 brightness README；module id 不变。
5. KernelSU：**不改** module id。id 是 KernelSU 安装目录与 Manager key，改动会使老用户模块失效、需手动迁移；id 限长 2..64，完整前缀超限；两模块 Java 用默认包、无 zygisk，无真正包名可改。
6. `dev/generate-keys.sh`：一键生成 AVB 密钥（默认 RSA 2048，`avb.pem` / `avb.avbpubkey`）与 APK keystore（`gsi-adapt.p12` + `.pass`，规范 DN `CN=io.github.<owner>.<project>, O=<owner>, OU=<project>`），写 `identity.txt`（含 `avb_key_bits` 与公钥 sha256）；覆盖已有密钥前备份为 `*.bak.<时间戳>`，支持 `--dry-run` / `--force` / `--only avb|keystore|all` / 覆盖参数。
7. 实际重生成密钥：keystore DN 已核实为规范值；AVB 公钥 sha256 与位宽记录在 `identity.txt`。AVB 默认 2048 位，与全链路使用的 `SHA256_RSA2048` 一致（见下方复查修正）。
8. profile.json 重构：`overlay.resources` 放 `power_profile` / `display` / `fod`，`static` 放 `ims` / `props`；`load_profile` 的 `_normalize_layout()` 展开为扁平视图，旧扁平 profile 仍可用。
9. 文档：根 README / README.en.md、tools/gsi-adapt/README.md、brightness README 同步新包名格式与密钥脚本。

## 验证

- 单测：主 33（新增 `tests/test_naming.py`）、font 46、recovery 17、boot 16、gsi-adapt 62、ota-sync 35，全部通过。
- `prepare-inputs --check`、`build-device --dry-run`、`dev/*.sh` 与模块脚本语法检查通过。
- 实构建：两个 Xposed 模块 APK 成功生成，`java_init.list` 为动态包名入口类。
- gsi-adapt `--dry-run`：三个 overlay plan 包名分别为 `...overlay.power.pd2172f` / `.display.` / `.fod.`。
- 三处 owner/project/model 推导结果一致（`<owner>` / `<project>` 的规范化形式 / `<model>`，本机实现见 `common/naming.py`）。

## 风险与注意事项

- 换 AVB 密钥后公钥摘要变化，**新旧包不能混刷**，必须重刷 boot / dtbo / vendor_boot / vbmeta_system / vbmeta_vgc / vbmeta / super 整套；A15 GSI 去加密旗后旧加密 userdata 无法挂载，实机刷入应清数据，且必须用 `fastboot erase userdata` 而非 `fastboot -w`（后者在 A15 bootloader 上会 bootloop）。本次未做实机刷机验证。
- 换 APK keystore 后签名身份变化，已安装的 overlay / Xposed 模块升级会被系统拒绝，需卸载重装；`dev/generate-keys.sh --force` 会在覆盖前备份旧 keystore 与密码。
- Xposed Java 包声明是字面量，构建脚本会校验其与动态推导值一致；若改 git remote，需同步改 Java 源文件名与声明。
- 旧扁平 profile 与新分组 profile 均可用；`overlay.package` 显式值优先于动态推导。

## 复查修正（8e5f292..HEAD）

- **AVB 密钥位宽回归**：`dev/generate-keys.sh` 初版默认 4096 位，但 `recovery-patch` profile、`boot-patch`、`ota2fastboot` 全部固定 `SHA256_RSA2048`，`avbtool add_hash_footer` 报 `Key is wrong size for algorithm ... SHA256_RSA2048`。已把脚本默认改为 2048 位，并重新生成 AVB 密钥（旧 4096 试生成版备份为 `*.bak.20261218-201946`，keystore 未动）。`--avb-bits` 必须与签名算法一致。
- `identity.txt` 原先误把私钥文件哈希写成 `avb_public_key_sha256`，已改为哈希 `avb.avbpubkey`，并补 `avb_key_bits` 与 `avb_public_key`。
- `--model` 帮助文本原称进入 DN，实际只记录在 `identity.txt` 与包名里，已更正；profile 路径改为自动发现而非写死。
- `dev/build-device.sh` 缺密钥提示原建议生成 4096 位密钥，已改为指向 `dev/generate-keys.sh`；`SKIP_STEPS` 与 `--skip` 现在取并集而非二选一。
- 验证：重新生成的 2048 位密钥下，`recovery-patch` 与 `boot-patch` 实跑签名成功；单测与 dry-run 通过。
