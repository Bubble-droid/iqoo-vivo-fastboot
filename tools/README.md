# tools — 独立辅助工具

本目录下的工具与 `ota2fastboot` 转换流程解耦，可单独运行；每个工具自带入口脚本、
README 和测试，不进入转换器的构建与刷机包。需要复用转换器的只读解析时，直接导入
`ota2fastboot/` 或 `common/`，不要修改转换器行为。

| 工具 | 用途 | 入口 |
| --- | --- | --- |
| [ota-sync](ota-sync/README.md) | 在手机更新器下载系统包时提前同步出完整 OTA | `./tools/ota-sync/ota-sync` |
| [font-patch](font-patch/README.md) | 用指定字体或字体 profile 生成 `--overrides` 目录，或从本地来源 / 已连接设备生成 Magisk / KernelSU 字体模块 zip | `./tools/font-patch/font-patch` |
| [gsi-adapt](gsi-adapt/README.md) | 把 GSI 的通用占位资源换成机型真实值、预置 IMS 栈与 init 属性，生成 `--overrides` 目录 | `./tools/gsi-adapt/gsi-adapt` |
| [recovery-patch](recovery-patch/README.md) | 按机型与固件把第三方 recovery 适配成可刷入镜像 | `./tools/recovery-patch/recovery-patch` |
| [boot-patch](boot-patch/README.md) | 给 GKI `boot.img` 注入 KernelSU LKM、可选替换同 KMI 内核，并重签 AVB | `./tools/boot-patch/boot-patch` |

使用方法、依赖、参数和测试命令见各工具自己的 README；转换器本身的用法见
[根 README](../README.md)。
