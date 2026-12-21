# ota-sync — 在更新器下载时抢救完整 OTA 包

vivo / iQOO 的系统更新器下载完整包时，会把文件切成若干段并行写入；有的版本先建一个**预分配（稀疏）文件**，Android 14 / 更新器 3.1.13 起则先写 `<包名>.zip.temp`，并随着最后一段的推进逐步扩展文件。下载完成后更新器会校验、重启进 Recovery 并删除安装包——等它“下完再拷”往往就来不及了。

本工具利用这段窗口：

```text
手机开始下载 → 有进度后暂停 → 主机运行本工具
    → 自动探测路径 / 数据库 / 总大小 / 分段数 / 服务器摘要
    → 建立硬链接与断点文件 → 同步手机端已有进度 → 提示“就绪”
    → 手机继续下载 → 主机增量同步 → 完成瞬间冻结更新器
    → 设备 MD5 + 服务器 MD5/SHA-256 + ZIP CRC 校验
    → 输出到 ~/Downloads（自动去掉 .temp 后缀）
```

得到的 zip 可直接用仓库根目录的 [`ota2fastboot`](../../README.md) 转成线刷包。

## 依赖

- Python 3.8+（仅标准库）
- `adb` 在 `PATH` 中（USB 或无线调试均可）
- 手机已 root（KernelSU / Magisk），并已给 `adb shell` 授权
- 约 5–6 GiB 本机空闲空间（与 OTA 等大）

## 快速开始

```bash
# 1. 手机：设置 → 系统升级 → 开始下载，等进度出现后暂停
# 2. 主机：
./tools/ota-sync/ota-sync

# 看到“已就绪”后，在手机上点继续下载
```

多台设备时：

```bash
./tools/ota-sync/ota-sync --serial 343183322000105
# 或
ANDROID_SERIAL=343183322000105 ./tools/ota-sync/ota-sync
```

先看探测结果、不传输：

```bash
./tools/ota-sync/ota-sync --detect-only
./tools/ota-sync/ota-sync --dump-db      # 打印 downloads.db 表结构与最新一行
```

## 自动探测的内容

| 项目 | 来源（按优先级） |
| --- | --- |
| 下载数据库 | `--db` → 已知路径 → 在 `/data/user_de`、`/data/data` 下查找 `downloads.db` |
| OTA 文件 | `--path` → `downloads.actual_path` → `downloads._data` → `remote.xml` 的 `fullFilePath` → 扫描 `/data/vivo-updater/<包名>/OTAPackage`（含 `.zip.temp`）→ 保命硬链接 |
| 更新器包名 | `--package` → 从数据库路径或 OTA 路径反推 |
| 总大小 | `--total` → `downloads.total_bytes` → `remote.xml totalBytes` → `update_info.xml fileLength` → HTTP `Content-Length` |
| 分段数 | `--segments` → `downloads.download_type` → 下载库默认 5（小于 1 MiB 时为 1） |
| 服务器 MD5 | `--md5` → HTTP `x-kss-meta-md5` → `downloads.check_sum`（新版本可能为空） |
| 服务器 SHA-256 | `--sha256` → `update_info.xml` 的 `sha256`（新版本通常只有这一项） |
| 下载链接 | `--url` → `downloads.uri` → `remote.xml` 的 `downloadUrl` |

当前下载中升级包的下载链接记录在 `downloads.db` 最新一行的 `uri` 列，可直接从数据库取得；数据库没有记录时才回退到 `remote.xml` 的 `downloadUrl`。

分段边界复刻下载库 `com.vivo.ic.dm` 的算法（`download_type` 即并行线程数）：

```text
chunk = total // count + 1
第 k 段 = [k * chunk, (k + 1) * chunk)，最后一段以 total 收尾
```

所有值都从设备记录、文件本身或 HTTP 响应读取，没有写死机型、序列号、路径或大小。

`shared_prefs` 同时兼容两种写法：旧版的 `value="..."` 属性，以及 Android 14 起的 `<string name="...">...</string>` 元素文本。新版更新器把数据写进 `.zip.temp`、数据库却仍记 `.zip`，两者都会被识别；保命链接和最终文件统一使用去掉 `.temp` 的 `.zip` 名。

## 安全机制

1. **硬链接**：自动在源文件同文件系统的目录建链，优先 `<OTA 目录>/.ota-keep/ota-keep-<文件名>`，再逐级向上（如 `/data/vivo-updater/.ota-keep/`），最后才试 `/data/local/tmp`、`/data/local`。部分机型把 OTA 目录与 `/data/local` 放在不同 f2fs 加密域，跨目录 `link()` 会返回 `EXDEV`，因此不能写死 `/data/local/tmp`。OTA 流程不格式化 `/data`，即使更新器删掉原路径，inode 仍在。
2. **设备端看门狗**：`device/freeze_watch.sh` 轮询更新器的读取突发与文件分配量；判定下载完成/开始整包校验时，立即对所有更新器进程 `kill -STOP`，并写标记文件。看门狗监视的是保命硬链接，因此更新器把 `.temp` 改名或删除原路径也不影响判断。
3. **断点续传**：本机 `.part` 文件 + `.part.state.json` 记录每段已拷位置；中断后重跑会接着传。所有设备端读取都走保命硬链接，避免下载完成后原路径消失。
4. **三重校验**：本机 MD5 对比设备 MD5（设备端 `md5sum`），再对比服务器 MD5 / SHA-256（新版本没有 MD5 时自动改用 SHA-256），最后做 ZIP CRC 校验；不一致会自动全量重拷一次。
5. **块级探测**：每段只信任“已确认写完”的 64 KiB 块，正在写的边界块留给下一轮，避免把零填充当成数据。看门狗报告“已冻结”后，主机仍会复核文件尺寸、ZIP 尾部与每个分段的已写前缀，三者同时成立才算完成；看门狗的分配量容差为 1 MiB。
6. **善后清理**：校验通过后可立即恢复更新器并删除保命链接、看门狗文件、设备端脚本与断点临时文件；选择暂不升级时，看门狗在停止或更新器恢复时按清单自清理。
7. **中断清理**：按 Ctrl+C 或向进程发送 `SIGTERM` 时，先删除冻结标记、停止看门狗并恢复更新器，再退出。未完成的下载保留保命链接、`.part` 与断点状态，重跑即可续传；已校验完成的成品则连同保命链接与临时文件一起清理。

> `--no-keep` 可跳过上述硬链接，只保留看门狗与断点。此时若更新器删除原文件，数据将无法恢复；仅在排查链接问题时使用。

## 常用选项

| 选项 | 说明 |
| --- | --- |
| `--serial` | 指定 adb 设备；默认自动选择唯一在线设备 |
| `--path` | 手动指定设备上的 OTA 文件 |
| `--db` | 手动指定 `downloads.db` |
| `--package` | 手动指定更新器包名 |
| `--total` | 总字节数，支持 `5284163108`、`5GiB` |
| `--segments` | 并行分段数 |
| `--md5` / `--sha256` | 期望的服务器摘要 |
| `--url` | 下载 URL（用于读取服务器元数据） |
| `--dest` | 本机输出目录，默认 `~/Downloads` |
| `--keep` | 设备端保命硬链接路径 |
| `--no-keep` | 不建硬链接，仅依赖看门狗与原始文件（调试用，不推荐） |
| `--prepare-only` | 建立链接与断点文件，同步手机端当前进度后退出 |
| `--detect-only` | 只打印探测结果 |
| `--dump-db` | 打印数据库结构与最新一行 |
| `--no-watch` | 不启动设备端看门狗（仍在完成时尝试冻结） |
| `--no-freeze` | 完全不冻结更新器（调试用） |
| `--yes` | 不等待回车，立即开始同步；完成后自动继续升级并清理 |

## 完成之后

校验通过后，工具会询问：

```text
更新器仍处于冻结状态；是否继续升级？ [y/N]
```

- `y`：恢复更新器（`kill -CONT`），立即清理本次任务的保命链接、看门狗文件、断点临时文件与设备端脚本；`~/Downloads` 中的 zip 保留。
- `n`：保持冻结。设备端看门狗继续驻留；当你恢复更新器或手动停止看门狗时，它按清单自动清理保命链接与临时文件。工具会同时打印手动恢复与触发清理的命令。
- `--yes` 等同回答 `y`。

OTA 原始文件不会被删除；是否升级、何时升级仍由你决定。紧急情况下仍可手动恢复或清理：

```bash
# 恢复更新器
adb shell 'for p in $(pidof com.bbk.updater) $(pidof com.bbk.updater:remote); do kill -CONT $p; done'

# 手动清理本工具留下的链接
adb shell 'rm -f /data/vivo-updater/.ota-keep/ota-keep-*.zip /data/vivo-updater/*/.ota-keep/ota-keep-*.zip /data/vivo-updater/*/OTAPackage/.ota-keep/ota-keep-*.zip /data/local/tmp/ota-keep-*.zip /data/local/ota-keep-*.zip'
```

> 不要删除正在下载的原始文件，除非确认已不再需要。

## 中断与退出

- 同步过程中按 Ctrl+C（或发送 `SIGTERM`）：删除冻结标记、停止设备端看门狗、`kill -CONT` 恢复更新器，然后退出，不会把更新器留在冻结状态。
- 未完成的下载会保留保命链接、本机 `.part` 与 `.part.state.json`；重新运行即可从断点续传。
- 若成品已经校验通过，中断时会直接清理本次任务的保命链接、看门狗文件、设备端脚本与断点临时文件。
- 校验失败后工具会等待更新器替换或截断源文件，不再重复拷贝同一份坏数据；等待期间同样可以安全中断。

## 兼容性

| 环境 | OTA 文件 | `shared_prefs` | 处理 |
| --- | --- | --- | --- |
| 旧版（Android 12 等） | `<名>.zip`，一次性预分配 | `value="…"` 属性 | 原有逻辑不变 |
| 新版（Android 14 / 更新器 3.1.13+） | `<名>.zip.temp`，随末段增长 | `<string name="…">…</string>` 元素文本 | 自动识别并去 `.temp` |

无法建立硬链接时（如跨加密域 `EXDEV`），自动回退到原始文件路径，只依赖看门狗与断点文件；`--no-keep` 亦走此路径。

## 实现说明

- `ota_sync/adb.py`：只用 `adb` 命令行，USB / 无线一致；自动探测 `su`（KernelSU、Magisk、常见路径）。
- `ota_sync/detect.py`：数据库、`shared_prefs`、HTTP HEAD、分段数学。
- `ota_sync/session.py`：同步主循环、看门狗、收尾、校验。
- `ota_sync/state.py`：断点状态。
- `device/probe_bounds.sh`：设备端块级前缀探测。
- `device/freeze_watch.sh`：设备端冻结看门狗。
- 尺寸格式化、`parse_size`、MD5/SHA-256 复用顶层 `common.util`，避免重复实现。

设备 `mksh` 的 `$(( ))` 与 `[ ]` 是 32 位有符号，5 GB 级字节数会溢出，所以设备脚本一律用 64 KiB 块号或 `awk` 处理大数；`dd iflag=skip_bytes` 负责大于 4 GiB 的偏移。

## 测试

```bash
python3 tools/ota-sync/tests/test_ota_sync.py
```

覆盖分段布局、探测优先级、数据库解析、断点状态、块边界与 ZIP 校验，不需要连接设备。

实机流程（探测、增量同步、冻结、校验）已在 iQOO 9 Pro（PD2172）上验证，涵盖 Android 12 旧版更新器与 Android 14 / 更新器 3.1.13（`.zip.temp` + SHA-256）两套行为。
