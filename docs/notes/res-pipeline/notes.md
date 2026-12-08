# 构建资源收拢（gsi-adapt / recovery-patch）

## 结论

- 唯一同时满足“与设备无关”和“无法从基线提取”的输入是
  `org.codeaurora.ims.apk`，已发到 release `resources-v1`。
- 其余输入由新脚本 `dev/fetch-resources.sh` 现场生成或软链，落 `.agents/resources/`。
- donor TWRP 是 taro 平台专属，profile 已固定 sha256，不入库也不入 release。
- 端到端真实构建通过，产物与之前一致。

## 输入归类

| 输入 | 大小 | 类别 | 处理 |
| --- | --- | --- | --- |
| `framework-res.apk` | 37 MB | 无关 / 可提取 | `debugfs` 从 GSI 提取，0.4 s |
| stock `recovery.img` | 96 MB | 无关 / 可提取 | 软链到 OTA `firmware-update/` |
| `aw8697_haptic.bin` | 6 KB | 设备专属 | 软链到持久副本 |
| 设备 props 快照 | 75 KB | 设备专属 | `adb getprop` 后脱敏 |
| donor TWRP | 100 MB | 平台专属 | 软链；不随仓库分发 |
| `org.codeaurora.ims.apk` | 5.5 MB | 无关 / 不可提取 | release `resources-v1` |

## 已查明的坑

- `python3 - <<'PY'` 已占用 stdin，脚本里不能再 `| python3 -` 读管道；
  改由 Python 自己调 `adb`，或从文件读。
- 脱敏字段：`ro.boot.serialno`、`ro.serialno`、`ro.build.uuid` 系列、
  `ro.boot.vbmeta.device/digest`、`gsm.sim.*`。`ro.vendor.build.fingerprint`
  是机型级、非设备唯一，保留。
- `build-local.sh` 的 `--recovery` 指向 recovery-patch 的产物，首次 `--dry-run`
  时该文件还不存在，ota2fastboot 会直接 abort；已改成 dry-run 且文件缺失时省略。
- `debugfs` 读 ext4 GSI 直接 `dump` 即可；EROFS 才需要 `dump.erofs --cat`。

## 验证

- `./dev/fetch-resources.sh`：六项输入全部 `ok`。
- `gsi-adapt probe`：用 A17 新快照匹配 profile，45 项 change。
- `recovery-patch --dry-run`：donor/stock/kernel 三个 sha256 全部命中。
- `./.agents/scripts/build-local.sh --dry-run`：规划通过。
- 真实构建：产出 `overrides/` 三个 domain 与 recovery 镜像，打包 6.1 GiB。
- 单测：gsi-adapt 44、recovery-patch 17、根 17，全过。

## 未验证

- 新 release 在其他机器上的下载（本机已缓存）。
- A17 设备快照的电池 uevent 需 root 才能读，未纳入自动流程。
