# PD2172F 自动亮度修复（Xposed 模块）

修复 PD2172F 在 GSI 上的自动亮度缺陷：**手动拖动滑块后亮度被锁死在中间区段，
强光升不满、暗光降不到底**。方案是 Xposed hook `system_server` 的
`BrightnessMappingStrategy`，把用户调节变成全局增益而不是曲线控制点。

## 原理

GSI 的自动亮度曲线来自原厂固件，最大只有 10000 lux（见
`docs/notes/gsi-adapt/notes.md` 第 9 节）。AOSP 的
`BrightnessMappingStrategy.addUserDataPoint()` 会把用户调节插成曲线控制点：

- 锚点在曲线外（强光下拖低）时，`smoothCurve()` 把整条曲线压平，spline 外推
  成平段，环境再亮亮度也不升；
- 常亮期间短期模型不重置，只有熄屏才清掉。

本模块 hook 三个方法，把"插控制点"改成"记全局增益 factor"：

| 方法 | 原行为 | hook 后 |
| --- | --- | --- |
| `addUserDataPoint(lux, brightness)` | 插入控制点，压平曲线 | `factor = brightness / curve(lux)`，clamp 到 `[0.05, 3.0]` |
| `getBrightness(lux)` | 查曲线 | 返回 `clamp(curve(lux) × factor)` |
| `clearUserDataPoints()` | 清控制点 | 同时把 factor 重置为 1.0 |

效果：

- 曲线保形，强光仍能升到满亮、暗光能降到最低，不再徘徊在中间区段；
- 滑块调节变成整条曲线的全局调光（类似原厂"亮度偏好"）；
- 关闭→重开自动亮度、熄屏→亮屏都会走 `clearUserDataPoints()`，factor 归一；
- 重启、配置变化会重建 strategy 实例，factor 天然从 1.0 开始。

## 依赖

- KernelSU + **zygisksu** + **Vector**（设备上已装，Vector 2.2）。
- Vector 作用域：**Android System（system_server）**。

## 构建与安装

```sh
modules/xposed/pd2172f-brightness/build.sh
# 产物：.agents/resources/brightness-fix/pd2172f-brightness-<版本>.zip
```

离线构建：hook 用 `modules/common/xposed-api-stubs/` 里的编译期 stub（与运行时
framework 提供的 `de.robv.android.xposed` 同名同签名），不需要 Android SDK。

1. KernelSU Manager → Install from storage，安装上面的 zip；
2. 打开 Vector → 模块 → 启用 **PD2172F Auto Brightness Fix**；
3. 作用域勾选 **Android System (system_server)**；
4. Vector 里重启 system_server（或直接重启手机）。

## 验证

1. `adb logcat | grep BrightnessFix`：启动时应有 `hooked
   com.android.server.display.BrightnessMappingStrategy`；拖动滑块时应有
   `factor=... (lux=... user=... curve=...)`。
2. 强光（>10000 lux）下把滑块拖低，然后走进暗处/离开强光：亮度应能升回满亮。
3. 暗处把滑块拖高，再回到强光：亮度应能降到最低档。
4. 关闭再打开自动亮度、熄屏再亮屏：factor 应重置（日志 `factor reset` 或
   新实例）。

## 回滚

在 Vector 里禁用模块，或卸载本 KernelSU 模块；无需重刷任何分区。

## 已知限制

- hook 的是 AOSP `BrightnessMappingStrategy`；若 GSI 更新后类被重命名或签名
  变化，需同步修改 `hook/BrightnessFix.java`。
- `addUserDataPoint` 被整体替换，短期模型（short-term model）不再学习用户
  调节——这正是本修复的目标行为，但也意味着熄屏重置后不会保留偏好，每次
  想固定亮度都需要在自动亮度开着时拖一次滑块。
- system_server 内 hook 异常可能导致软循环；出问题时在 Vector 里禁用本模块
  后重启即可恢复。
- Vector 对 system_server 作用域的 legacy hook 支持需实机确认（首次验证项）。
