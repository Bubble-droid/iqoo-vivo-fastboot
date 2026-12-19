# KernelSU / Xposed 模块

本目录的模块与 `ota2fastboot` 转换流程解耦，构建产物位于 `build/out/modules/`，
刷机后手动安装；模块代码、构建脚本与说明在各自目录。

| 模块 | 类型 | 用途 | 文档 |
| --- | --- | --- | --- |
| [pd2172f-udfps](kernelsu/pd2172f-udfps/README.md) | KernelSU | 修复 PD2172F GSI 的屏下指纹录入与解锁 | [README](kernelsu/pd2172f-udfps/README.md) |
| [pd2172f-display-color](kernelsu/pd2172f-display-color/README.md) | KernelSU | 修复 PD2172F GSI 的显示颜色模式切换 | [README](kernelsu/pd2172f-display-color/README.md) |
| [pd2172f-brightness](xposed/pd2172f-brightness/README.md) | Xposed | 修复 PD2172F GSI 自动亮度曲线与滑块偏移 | [README](xposed/pd2172f-brightness/README.md) |
| [pd2172f-battery](xposed/pd2172f-battery/README.md) | Xposed | 修复 PD2172F GSI 双电芯电池容量显示 | [README](xposed/pd2172f-battery/README.md) |

共享构建辅助位于 [`common/`](common/)；各模块的构建脚本见对应目录的 `build.sh`。
各模块源码里的 `module.prop` 保留 `author=<owner>` 占位符，构建时由
`modules/common/build-lib.sh` 的 `render_module_prop` 替换为 `MODULE_AUTHOR`
（git remote owner 原名，可用 `NAMESPACE_OWNER` 覆盖）；只有包名里的
`MODULE_NAMESPACE_OWNER` 才做小写去符号规范化。

设备专用的字体替换模块不放在本目录：由
[`tools/font-patch`](../tools/font-patch/README.md) 的
`--from-device --module-zip` 按设备真实分区布局现场生成 Magisk / KernelSU 通用模块
zip，包含 `module.prop`、`README.md` 与 `system/...` 文件，不含 `service.sh` 或
Xposed 等运行期脚本，不触碰 `/data/fonts`。
