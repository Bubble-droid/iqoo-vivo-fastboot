# 本地 release 镜像

这里按 release tag 保存线上 release 的本地副本，用于一键修改并同步到 GitHub。
`notes.md` 与本文入库；`assets/` 下的二进制资产由本目录的 `.gitignore` 忽略。

## 结构

```
releases/
├── README.md                    本说明
└── <tag>/                       如 resources-v1
    ├── notes.md                 release 正文（直接编辑它改 release notes）
    └── assets/                  要发布为 release asset 的文件（增删改即同步，忽略入库）
```

## 同步脚本

`dev/release-sync.sh`：

```sh
# 预览改动（默认，不写 GitHub）
./dev/release-sync.sh resources-v1

# 真正执行：同步 notes + 资产，并把 tag 强制移动到当前 HEAD 后重打标
./dev/release-sync.sh resources-v1 --apply
```

脚本行为：

- 资产文件变更后，自动按 `assets/` 的真实字节校正 `notes.md` 中 Assets 表格的
  sha256（只改表格行，不动 provenance 文字），再把 notes 发布到 release
- `notes.md` → `gh release edit --notes-file`
- 遍历 `assets/`：按 sha256 对比，缺失或变化则上传（`--clobber`），线上多出的资产则删除
- 把本地 tag 带预设 message 签名（`git tag -s -m`，仓库用 SSH 签名，无需编辑器）后强制移到 HEAD、推送远端，并 `gh release edit --target` 对齐 release 的 target commitish
- 默认 dry-run，只打印将执行的命令；仅 `--apply` 时真正写入
