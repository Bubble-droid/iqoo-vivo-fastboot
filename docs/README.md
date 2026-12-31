# 文档

仓库文档按用途放在 `docs/` 下；各工具、模块和 release 的详细说明仍在各自目录。

## 使用指南

| 文档 | 内容 |
| --- | --- |
| [适用范围、功能与环境要求](guide/zh/scope.md) | 支持的 OTA、机型/CPU、功能列表、构建与刷机端依赖 |
| [使用指南](guide/zh/usage.md) | 快速开始、输出结构、刷机与校验脚本、常用选项与示例、机型检查 |
| [功能细节](guide/zh/features.md) | GSI、`--recovery`、`--boot`、`--overrides`、设备探测、构建校验 |
| [AVB、密钥与基带](guide/zh/avb.md) | dm-verity、自签 AVB 链、`dev/generate-keys.sh`、IMEI/基带说明 |
| [构建目录与开发脚本](guide/zh/build.md) | 仓库目录、`build/` 约定、`dev/` 脚本与构建流程 |
| [安全说明与常见问题](guide/zh/troubleshooting.md) | 刷机风险、数据清理、常见报错 |

English: [English documentation](../README.en.md) · [English guide index](guide/en/README.md)

## 其他目录

- [辅助工具](../tools/README.md)：`ota-sync`、`font-patch`、`gsi-adapt`、`recovery-patch`、`boot-patch`
- [KernelSU / Xposed 模块](../modules/README.md)：UDFPS、显示颜色、自动亮度、双电芯电池信息
- [Release 输入镜像](../releases/README.md)：`build-inputs` release 与本地镜像布局
- [任务记录](records/README.md)：已归档任务的目标、方案、过程与验证结论
