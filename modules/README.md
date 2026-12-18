# KernelSU / Xposed 模块

本目录的模块与 `ota2fastboot` 转换流程解耦，构建产物位于 `build/out/modules/`，
刷机后手动安装；模块代码、构建脚本与说明在各自目录。

| 模块 | 类型 | 用途 | 文档 |
| --- | --- | --- | --- |
| [pd2172f-udfps](kernelsu/pd2172f-udfps/README.md) | KernelSU | 修复 PD2172F GSI 的屏下指纹录入与解锁 | [README](kernelsu/pd2172f-udfps/README.md) |
| [pd2172f-display-color](kernelsu/pd2172f-display-color/README.md) | KernelSU | 修复 PD2172F GSI 的显示颜色模式切换 | [README](kernelsu/pd2172f-display-color/README.md) |
| [pd2172f-brightness](xposed/pd2172f-brightness/README.md) | Xposed | 修复 PD2172F GSI 自动亮度曲线与滑块偏移 | [README](xposed/pd2172f-brightness/README.md) |
| [pd2172f-battery](xposed/pd2172f-battery/README.md) | Xposed | 修复 PD2172F GSI 双电芯电池容量显示 | [README](xposed/pd2172f-battery/README.md) · [开发记录](../docs/notes/pd2172f-battery/notes.md) |

共享构建辅助位于 [`common/`](common/)；各模块的构建脚本见对应目录的 `build.sh`。
