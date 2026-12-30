# PD2172F Freeform Window Smoothness Fix（Xposed 模块）

消除 PD2172F 在 GSI 小窗内滑动时的明显掉帧。

## 原理

模块作用域为 `system`（`system_server`）。

设备 GSI 的 `services.jar` 仍使用旧版基于 TextureView 的 LMOFreeform 实现：
`FreeformWindow.measureScale()` 按物理屏计算 `scale = min(1080/756, 2400/960) = 1.42857`，
把虚拟显示设为 1080x1371 @ 440dpi，再由 TextureView 每帧复制并缩放到宿主
756x960 视图。渲染像素约 2.04 倍，且经 BufferQueue / TextureView 额外反压，
在 120Hz 下造成生产者 dequeueBuffer 阻塞与小窗/宿主层 jank。

模块 hook `FreeformWindow.measureScale()`，在原始计算之后把虚拟显示改为与宿主
视图 1:1：`freeformWidth/Height = width/height`、`scale = 1`，
`densityDpi = round(物理屏 densityDpi / 原始 scale)`（初始 440 / 1.42857 = 308）。
dp 视口与视觉大小保持原样，触摸坐标映射随 `scale = 1` 保持正确，
2.04 倍超采样与缩放开销消除。

密度始终从 `context.resources.displayMetrics.densityDpi`（物理屏 440）和原始
`scale` 推导，不读取 `freeformConfig.densityDpi` 作为基准；`ScaleTouchListener`
每次调整尺寸都会重新调用 `measureScale()`，若拿已缩小的密度继续折算会使界面
比例指数级缩小。

## 依赖与系统配置

- KernelSU + **zygisksu** + **Vector 2.2+**（libxposed API 102）。
- Vector 作用域：**`system/0`**（模块已声明为推荐且固定作用域）。
- 与既有模糊禁用 + ShadeFix 无冲突；不修改 Settings、系统属性或用户数据。

## 构建与安装

```sh
modules/xposed/pd2172f/freeform/build.sh
# 产物：build/out/modules/xposed/pd2172f-freeform-<版本>.apk
adb install -r build/out/modules/xposed/pd2172f-freeform-<版本>.apk
```

安装后在 Vector 中启用模块，并确认 `system/0` 作用域已勾选，重启生效：

```sh
/data/adb/modules/zygisk_vector/cli modules enable io.github.bubbledroid.iqoo_vivo_fastboot.xposed.freeformfix.pd2172f
/data/adb/modules/zygisk_vector/cli scope set io.github.bubbledroid.iqoo_vivo_fastboot.xposed.freeformfix.pd2172f system/0
```

## 验证

1. Vector 日志中可见模块在 `system_server` 加载并输出
   `hooked FreeformWindow.measureScale`；启动小窗后输出 `freeform 756x960 @308dpi`。
2. `dumpsys display` 中小窗虚拟显示为 756x960 @308dpi；
   `dumpsys gfxinfo com.android.settings` 在相同 8 次滑动手势下 Janky 显著下降。
3. 多次拖动右下角缩放小窗，界面文字与控件比例随窗口等比变化，不出现持续缩小；
   缩放后点击小窗内列表项可正常进入下一级页面。

## 回滚

在 Vector 中禁用或卸载模块并重启即可恢复原版 1080x1371 @440dpi 虚拟显示。

## 已知限制

- hook 依赖 `FreeformWindow.measureScale()` 与 `FreeformConfig` 字段名；
  GSI 更新到上游 SurfaceView/BLAST 重构后不再需要本模块，签名变化时 fail-safe
  记录 `hook failed` 并退回原行为。
- 虚拟显示密度随小窗尺寸按比例变化（与原版视觉布局一致），所以小窗内
  以 px 为单位的视图可能出现轻微排版差异。
