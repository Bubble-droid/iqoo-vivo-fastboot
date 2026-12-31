# KernelSU / Xposed 模块

本目录的模块与 `ota2fastboot` 转换流程解耦，构建产物位于 `build/out/modules/`，
刷机后手动安装；模块代码、构建脚本与说明在各自目录。

| 模块 | 类型 | 用途 | 文档 |
| --- | --- | --- | --- |
| [udfps](kernelsu/pd2172f/udfps/README.md) | KernelSU | 修复屏下指纹录入与解锁，管理熄屏双击手势 | [README](kernelsu/pd2172f/udfps/README.md) |
| [display-color](kernelsu/pd2172f/display-color/README.md) | KernelSU | 修复显示颜色模式切换 | [README](kernelsu/pd2172f/display-color/README.md) |
| [flashlight-bridge](kernelsu/pd2172f/flashlight/README.md) | KernelSU | 桥接手电筒亮度档位到 torch sysfs | [README](kernelsu/pd2172f/flashlight/README.md) |
| [brightness](xposed/pd2172f/brightness/README.md) | Xposed | 修复自动亮度曲线、手动调节与极暗显示 | [README](xposed/pd2172f/brightness/README.md) |
| [flashlight](xposed/pd2172f/flashlight/README.md) | Xposed | 开放手电筒 10 档亮度并同步 QS/锁屏/熄屏电源长按 | [README](xposed/pd2172f/flashlight/README.md) |
| [battery](xposed/pd2172f/battery/README.md) | Xposed | 修复双电芯电池容量显示 | [README](xposed/pd2172f/battery/README.md) |
| [doze](xposed/pd2172f/doze/README.md) | Xposed | 熄屏短时显示指纹图标与 AOD | [README](xposed/pd2172f/doze/README.md) |
| [shade](xposed/pd2172f/shade/README.md) | Xposed | 缓存 SystemUI 状态栏设置读取并关闭 Launcher 全屏模糊 | [README](xposed/pd2172f/shade/README.md) |
| [freeform](xposed/pd2172f/freeform/README.md) | Xposed | 降低 GSI 小窗虚拟显示渲染分辨率以消除掉帧 | [README](xposed/pd2172f/freeform/README.md) |

共享构建实现位于 [`common/`](common/)：`build-lib.sh` 提供 Xposed APK 构建
（`build_xposed_module`）、KernelSU zip 打包（`package_kernelsu_module`）与底层
dex/zip 辅助；各模块目录的 `build.sh` 只声明模块特有参数与输入。
KernelSU 模块的 `service.sh` 由 [`common/templates/kernelsu-service.sh.in`](common/templates/kernelsu-service.sh.in)
在构建时按模块声明渲染，不再在模块目录单独维护；单实例、日志轮转、崩溃记录与
模块状态展示统一维护在模板中。
`./dev/build-modules.sh` 会自动扫描并构建所有模块。
各模块源码里的 `module.prop` 保留 `author=<owner>` 占位符，构建时由
`modules/common/build-lib.sh` 的 `render_module_prop` 替换为 `MODULE_AUTHOR`
（git remote owner 原名，可用 `NAMESPACE_OWNER` 覆盖）；只有包名里的
`MODULE_NAMESPACE_OWNER` 才做小写去符号规范化。`module.prop` 只写静态描述，
运行时状态由生成的 `service.sh` 在设备上写入。
