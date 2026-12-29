# 本地 release 镜像

这里按 release tag 保存线上 release 的本地副本，用于一键修改并同步到 GitHub。
`notes.md` 与本文入库；`assets/` 下的二进制输入由根 `.gitignore` 忽略。

`build-inputs` 的 `assets/` 内保留基于项目根目录的可编辑输入树
（`assets/build/input/...`），只在上传时由 `dev/release-sync.sh` 压缩成单个
`<tag>.tar.gz`。包内成员即 `build/input/...` 路径，手动下载后在项目根解压即可
落入正确位置。该目录被 git 忽略，新克隆的仓库不会包含它；`dev/prepare-inputs.sh`
在上游固定源不可用时会优先读取本机存在的本地镜像，若没有则直接回退到 GitHub
release 的 `build-inputs.tar.gz`。

大型原厂固件使用独立 release（如 `firmware-pd2172f-a15`）：只入库 `notes.md`
记录分包命名与摘要，不把数 GiB 分包放进 `assets/`，也不使用单包同步；分包从
原始 OTA zip 按 1024 MiB 切分上传，`dev/prepare-inputs.sh --fetch-firmware`
负责下载、合并、校验与解压。

## 结构

```
releases/
├── README.md                    本说明
├── build-inputs/                小型输入镜像
│   ├── notes.md                 release 正文（直接编辑它改 release notes）
│   └── assets/                  可编辑输入树，上传时打包为 <tag>.tar.gz（忽略入库）
│       └── build/
│           └── input/
│               ├── gsi-adapt/
│               ├── recovery-patch/
│               ├── font-patch/
│               ├── udfps-fix/
│               └── boot-patch/
└── firmware-pd2172f-a15/        固件分包 release，仅保存 notes.md
    └── notes.md
```

## 同步脚本

`dev/release-sync.sh` 仅用于 `build-inputs` 这类单包 `assets/` 镜像：

```sh
# 预览改动（默认，不写 GitHub）
./dev/release-sync.sh build-inputs

# 真正执行：生成单包 + 同步 notes + 资产，并把 tag 强制移动到当前 HEAD 后重打标
./dev/release-sync.sh build-inputs --apply
```

脚本行为：

- 用 `dev/helper/common/release-archive.py` 把 `assets/` 确定性打成 `<tag>.tar.gz`，成员为
  `build/input/...`，并打印包与每个成员的 sha256
- 资产文件变更后，自动按真实字节校正 `notes.md` 中 Assets 表格的包摘要与成员表
  摘要（只改表格行，不动 provenance 文字），再把 notes 发布到 release
- `notes.md` → `gh release edit --notes-file`
- 上传（或覆盖）单个 `<tag>.tar.gz`；线上其余分散资产全部删除
- 把本地 tag 带预设 message 签名（`git tag -s -m`，仓库用 SSH 签名，无需编辑器）后强制移到 HEAD、推送远端，并 `gh release edit --target` 对齐 release 的 target commitish
- 默认 dry-run，只打印将执行的命令；仅 `--apply` 时真正写入

本机手动校验单包：

```sh
python3 dev/helper/common/release-archive.py verify build/tmp/release-sync/build-inputs.tar.gz
python3 dev/helper/common/release-archive.py members build/tmp/release-sync/build-inputs.tar.gz
```
