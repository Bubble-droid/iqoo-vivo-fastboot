# gsi-adapt / recovery-patch 的构建资源

> 本文为本地开发记录，设备序列号与本机绝对路径不写入正文。

日期：2026-12-08
状态：脚本、release 与端到端构建完成；未在其他机器上验证下载。

目标：让 `tools/gsi-adapt`、`tools/recovery-patch`、`tools/font-patch` 在新
checkout 上一键备齐输入，并能一键打包。

## 1. 结论

`dev/fetch-resources.sh` 一键备齐，`dev/build-local.sh` 一键打包。

输入只分两类：

| 类别 | 文件 | 处理 |
| --- | --- | --- |
| 能从基线得到 | `framework-res.apk`、stock `recovery.img`、`aw8697_haptic.bin`、两个 `props` 快照 | 现场提取或合成 |
| 不能从基线得到 | `org.codeaurora.ims.apk`、donor TWRP、默认字体 | release `resources-v1` 下载并校验 sha256 |

## 2. 可推导的输入

- `framework-res.apk`：GSI 是 ext4，`debugfs -R "dump ..."` 直接取；EROFS 才用
  `dump.erofs --cat`。0.4 s。
- stock `recovery.img`：OTA 里就是普通文件，软链到 `firmware-update/recovery.img`。
- `aw8697_haptic.bin`：OTA 的 `vendor` 是 EROFS，先用转换器的
  `extract_partition` 把 16 段 `vendor.new.dat` 拼成 1.6 GiB 镜像，再
  `dump.erofs --cat --path=/firmware/aw8697_haptic.bin`。sha256 与设备上的副本
  一致。拼镜像约 8–18 s，用完即删。
- 两个 `props` 快照：OTA `vendor` 的 `/build.prop` 提供平台、VNDK、指纹、
  `ro.product.vendor.*`；GSI 的 `/system/product/etc/build.prop` 提供 release、
  SDK、`ro.crdroid.*`；`androidboot.hardware` 从
  `firmware-update/vendor_boot.img` 的 bootconfig 取。合成结果约 10–14 个键，
  正好覆盖两个 profile 的匹配条件。

## 3. 合成的验证

用合成 props 跑：

- `gsi-adapt probe`：`device: 2022 taro vndk=32`，
  `gsi: release=17 sdk=37 crdroid=13.1`，45 项 overlay change。
- `recovery-patch --dry-run`：donor / stock / kernel 三个 sha256 全部命中。

合成的代价是快照只有匹配所需的键，报告里 `persist.dbg.*` 之类的运行期属性显示
`(unset)`；不影响产物。需要完整快照时 `--from-device` 走 `adb shell getprop`，
脚本清空序列号、`ro.build.uuid` 系列、`ro.boot.vbmeta.device/digest` 与
`gsm.sim.*`。

## 4. release `resources-v1`

三个 asset，都带 sha256：

| 文件 | 来源 |
| --- | --- |
| `org.codeaurora.ims.apk` | TrebleApp 运行时下载的 PHH 签名高通 IMS |
| `recovery-taro-20260906.img` | `lingqiqi5211/twrp_device_xiaomi_taro` 的 TWRP 3.7.1 |
| `porsche-none.ttf` | [ayss2188/porsche-font](https://github.com/ayss2188/porsche-font)、[ayss2188/custom-font-switcher](https://github.com/ayss2188/custom-font-switcher) |

`porsche-none.ttf` 的 `name` 表是 `PorscheSans-Regular`，属专有字体；上游仓库
未声明字体许可。release 说明里已写明来源与这一点。

## 5. 踩过的坑

- `python3 - <<'PY'` 已占用 stdin，脚本里不能再 `| python3 -` 读管道；改由
  Python 自己调 `adb`，或从文件读。
- `scratch()` 用 `$(...)` 调用会进子 shell，`WORK_FILES` 或 `WORK_DIR` 的赋值
  传不回父 shell，临时目录残留。改为先 `make_work_dir`，`scratch` 只打印路径。
- 临时目录用 `mktemp -d` 随机名，`cleanup` 只删自己创建的那个目录，避免
  `rm -rf` 误伤。
- `build-local.sh` 的 `--recovery` 指向 recovery-patch 的产物，首次 `--dry-run`
  时该文件还不存在，`ota2fastboot` 会直接 abort；已在 dry-run 且文件缺失时省略。
- 镜像文件系统不能只看扩展名：GSI 是 ext4，OTA `vendor` 是 EROFS，同一个脚本
  要按 magic 分派。

## 6. 验证

- `./dev/fetch-resources.sh`：8 项输入全部 `ok`，无临时目录残留。
- `./dev/fetch-resources.sh --check`：缺文件时以明确路径失败。
- `./dev/fetch-resources.sh --from-device`：952 行快照，序列号与 UUID 已清空。
- `./dev/build-local.sh --dry-run`：规划通过。
- `./dev/build-local.sh`：真实构建产出 6.1 GiB 刷机包。
- 单测：gsi-adapt 44、recovery-patch 17、font-patch 46、根 17，全过。

## 7. 未验证

- 在另一台机器上从零跑 `fetch-resources.sh`（本机已有缓存，只验证了下载分支）。
- `--from-device` 在 recovery 环境下的 `getprop`（只在正常系统里试过）。
- 合成 props 的电池字段缺失，`gsi-adapt probe --battery-uevent` 仍需真机
  （读 `/sys/class/power_supply/battery/uevent` 要 root）。
