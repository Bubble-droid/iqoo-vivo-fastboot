# prepare-inputs 无 gh 环境支持

日期：2026-12-29

## 目标

- `dev/prepare-inputs.sh` 在未安装 `gh` 的环境下仍能完成 release 资产下载：
  `build-inputs` 归档、可选固件分包（`--fetch-firmware`）与可选 GSI（`--fetch-gsi`）。
- 保留已有行为：有 `gh` 时继续使用 `gh release download`；已有本地输入、本地 OTA zip
  等离线路径不受影响。

## 现状审计

- 当前 `gh` 依赖仅在三处下载分支：
  - `archive_ready` 下载 `build-inputs` release 的 `build-inputs.tar.gz`；
  - `fetch_firmware` 按 `FIRMWARE_PART_PREFIX*` 下载固件分包；
  - `fetch_gsi` 下载上游 GSI `.img.xz`。
- 所有输入已就绪时，脚本原本就不会调用 `gh`；`--check`、本地 OTA zip 解压也无需 `gh`。
- 缺资产且 PATH 中无 `gh` 时，现有脚本直接 `gh not found in PATH`。
- 项目 release 的仓库地址可从 `git remote.origin.url` 推导（当前为
  `git@github.com:Bubble-droid/iqoo-vivo-fastboot.git`）；GSI 已有显式
  `GSI_RELEASE_REPO` 默认值 `Doze-off/crdroid_gsi_treble`。
- 系统与脚本已依赖 `python3`；可用标准库 `urllib` 直接访问 GitHub release 下载地址与
  release API，无需新增第三方工具。当前环境未安装 `wget`，有 `curl`/`python3`。

## 方案

- 在 `dev/prepare-inputs.sh` 增加统一下载 helper `release_download <repo> <tag> <pattern> <dir> [gh_repo]`：
  - 有 `gh`：继续调用 `gh release download`；仅当 `gh_repo` 非空时传 `--repo`，
    保持原行为（项目 release 不传，GSI 传 `GSI_RELEASE_REPO`）。
  - 无 `gh`：用内联 Python 3 `urllib` 实现：
    - 精确资产名直接请求
      `<GITHUB_SERVER_URL>/<repo>/releases/download/<tag>/<asset>`；
    - 含通配符的 pattern（固件分包）先请求
      `<GITHUB_API_URL>/repos/<repo>/releases/tags/<tag>`，按 `fnmatch` 筛选资产后
      逐个下载 `browser_download_url`；
    - 支持标准环境变量 `GITHUB_SERVER_URL`（默认 `https://github.com`）与
      `GITHUB_API_URL`（默认 `https://api.github.com`），便于 GitHub Enterprise 与本地
      测试；支持 `GH_TOKEN` / `GITHUB_TOKEN`（优先 `GH_TOKEN`）作为 Bearer 认证；
      逐块写文件并校验 Content-Length（如有），拒绝不安全资产名；无匹配资产、
      HTTP/网络错误明确报错。
- 项目 release 仓库解析：
  - 新增 `project_release_repo`，优先 `RELEASE_REPO`、其次 `GITHUB_REPOSITORY`，否则从
    `git remote.origin.url` 解析 SSH/HTTPS 形式的 `owner/repo`；
  - 无 `gh` 且无法解析时给出明确提示（`set RELEASE_REPO=owner/repo`）；有 `gh` 且
    repo 为空时仍让 `gh` 自行按当前仓库解析，保持旧行为。
- 三处下载分支改用 `release_download`，移除无条件 `need gh`；无 `gh` 分支按需 `need python3`。
- 更新 `dev/prepare-inputs.sh` 头部说明、`dev/README.md` 与中英文构建指南（`gh` 可选，
  无 `gh` 时 Python HTTPS 下载，可用 `RELEASE_REPO` 等覆盖）。
- 不修改 `dev/release-sync.sh`（发布维护脚本仍依赖 `gh`）。

## TODO

- [x] 写 plan.md 并完成现状审计。
- [x] 实现 `project_release_repo` 与 `release_download`（gh 优先 + Python HTTPS 回退）。
- [x] 改造三处下载调用并移除无条件 `need gh`。
- [x] 更新脚本头部注释、`dev/README.md` 与中英文构建指南。
- [x] 验证：`bash -n`、`shellcheck`；无 `gh` PATH 下 `--check`；本地 HTTP 服务模拟 GitHub
  测试三条下载路径（build-inputs 归档、固件分包 wildcard + API、GSI 精确资产）与仓库解析/
  覆盖、Content-Length 校验、无匹配资产、404/网络错误；有假 `gh` 时仍走 `gh`；既有 33 项
  单元测试；`git diff --check`；真实 GitHub 无 `gh` 下载并校验 `build-inputs.tar.gz`。
- [x] 归档开发记录到 `docs/notes/prepare-inputs-no-gh/notes.md`，补 `docs/notes/README.md`
  索引，清理任务目录。
- [x] 所有验证完成后整理单一提交并推送。

## 实施与验证记录

### 实施

- `dev/prepare-inputs.sh`：
  - 新增 `project_release_repo`：支持 `RELEASE_REPO`、`GITHUB_REPOSITORY` 覆盖，
    并从 `origin` 解析 `git@host:owner/repo.git`、`ssh://`、`https://`、`http://`、
    `git://` 形式；解析失败返回非零。
  - 新增 `release_download`：有 `gh` 走原命令；无 `gh` 调用内联 Python 3：
    - 精确资产名直接构造 `<GITHUB_SERVER_URL>/<repo>/releases/download/<tag>/<asset>`；
    - 通配符 pattern 先查询 `<GITHUB_API_URL>/repos/<repo>/releases/tags/<tag>`，
      用 `fnmatchcase` 筛选后按 `browser_download_url` 下载；
    - 请求带 `User-Agent: prepare-inputs`，若设置 `GH_TOKEN` / `GITHUB_TOKEN`
      则加 `Authorization: Bearer`；流式写入并校验 `Content-Length`；
      资产名含路径分隔符或 `.`/`..` 时拒绝；HTTP/网络/JSON 错误转成明确错误信息。
  - `archive_ready`、`fetch_firmware` 改为通过 `project_release_repo` 取仓库后调用
    `release_download`；`fetch_gsi` 传入 `GSI_RELEASE_REPO` 作为仓库与 `gh_repo`；
    移除三处 `need gh`。
  - 脚本头部补充无 `gh` 回退与 `RELEASE_REPO` 说明。
- 文档：
  - `dev/README.md` 依赖说明改为 `gh` 可选，补充回退行为、仓库覆盖、令牌与
    GitHub Enterprise / 镜像环境变量。
  - `docs/guide/zh/build.md`、`docs/guide/en/build.md` 同步无 `gh` 回退说明。

### 验证

- `bash -n dev/prepare-inputs.sh` 通过；`shellcheck -S warning dev/prepare-inputs.sh`
  仅剩改动前已存在的 `FONT_DIR`、`UDFPS_TOP_DIR` 未使用变量警告；`git diff --check`
  通过。
- 既有单元测试：`python3 -m unittest discover -s tests` 33 项通过。
- 无 `gh` 环境测试（隔离 PATH 不含 `gh`，本地 HTTP 服务模拟 GitHub API 与资产下载，
  共 14 项全部通过）：
  - `build-inputs` 归档：从 `origin` 推导仓库并下载、校验、按需暂存成员；
    `RELEASE_REPO` 优先于 `GITHUB_REPOSITORY`，`GITHUB_REPOSITORY` 可单独覆盖；
    `GH_TOKEN` 优先于 `GITHUB_TOKEN` 并发送 Bearer 头；
  - 固件分包：通配符 pattern 走 release API，携带 `Accept: application/vnd.github+json`，
    只下载匹配资产并合并/校验/解压，忽略无关资产；
  - GSI：按 `Doze-off/crdroid_gsi_treble` release 精确路径下载 `.img.xz`，
    校验压缩包与解压镜像摘要；
  - 错误处理：API 无匹配资产、API 404、资产下载 404、短下载（Content-Length 不符）
    均非零退出且不落盘；
  - 假 `gh`：有 `gh` 时仍走 `gh release download`；项目归档不传 `--repo`（保持旧行为），
    GSI 传 `--repo Doze-off/crdroid_gsi_treble`；本地 HTTP 服务无请求；
  - 无 `gh` 且无 `origin`/覆盖仓库时提示 `no GitHub repository configured`；
  - 已有输入时无 `gh` 不发起网络请求；`--check` 全量通过，缺失输入时在下载前报错且不访问网络。
- 真实 GitHub 验证：
  - 直接请求 `https://api.github.com/repos/Bubble-droid/iqoo-vivo-fastboot/releases/tags/build-inputs`
    返回 `build-inputs.tar.gz`（76,498,543 字节）；
  - 在隔离输入目录、PATH 移除 `gh` 后运行 `dev/prepare-inputs.sh`，通过直连 HTTPS
    下载 `build-inputs.tar.gz`，校验整包摘要与 6 个成员摘要后暂存全部输入，退出码 0。
- 说明：未修改 `dev/release-sync.sh`；`dev/build-device.sh` 的接口未变。

## 结论

- `dev/prepare-inputs.sh` 现在在无 `gh` 环境也能完成三类 release 资产下载；有 `gh`
  时保持原调用方式，输入校验、临时目录清理与 `--check` 语义不变。
