# PD2172F 自动亮度修复（Xposed 模块）

修复 PD2172F 在 GSI 上的自动亮度缺陷：**最低亮度到不了、中间区段不动、拖滑块
之后亮度被锁死**。方案是 libxposed API（102）hook `system_server` 的亮度映射，
把用户调节从“插入曲线控制点”改成“按环境光距离衰减的局部偏移”。

## 原理

三个独立缺陷，都要修：

1. **曲线不覆盖可用范围**。首控制点是 `0.1036`，滑块只显示到约 55%，
   暗处再暗不下去。注意亮度 `0.0` 不是熄屏：`DisplayDeviceConfig` 把
   brightness `0.0` 映射到背光 `0.0118`（2 nits），屏幕仍然点亮，所以 `0.0`
   就是正确的下限。
2. **中间区段是平台**。曲线在 `180–1000 lux` 有 5 个等值控制点（恒 `0.3904`），
   环境光在这段变化时亮度完全不动。归一化消除不了平台——等值输入在任意线性
   映射下仍然等值，必须把平台本身摊开。
3. **拖滑块压平整条曲线**。`addUserDataPoint()` 把用户点追加成控制点，
   `smoothCurve()` 再把更亮的点全压平；本 build 的
   `config_autoBrightnessShortTermModelTimeout=0` 只在熄屏时让短期模型失效，
   亮屏期间一直卡着，于是“强光升不满”。

修法：

| 方法 | 原行为 | hook 后 |
| --- | --- | --- |
| `getBrightness(F,String,I)` | 查曲线 | 曲线归一化到 `[0,1]`、内部平台按对数 lux 展开，再叠加按距离衰减的用户偏移 |
| `addUserDataPoint(FF)` | 插入控制点，压平曲线 | 只记 `(userLux, userBrightness)`，不调用 proceed |
| `clearUserDataPoints()` | 清控制点 | 调用 proceed 后清掉用户偏移 |
| `setLightSensorEnabled(Z)` | 注册/注销光感监听 | 值变化时清掉用户偏移（熄屏、亮屏、关开自动都走这里） |

`curve(lux)` 通过反射读策略自身的 `mLux` / `mBrightness` 数组做线性插值，
不硬编码任何设备曲线，也不依赖 `XposedInterface.Invoker`（上游 `Invoker.Type`
是 `sealed` record，编译期 stub 无法复现）。

用户偏移的权重是 `1 - |log10(1+lux) - log10(1+userLux)| / 0.5`，超过 0.5 个
数量级（约 3.2 倍）即完全回到原曲线。所以在暗处拖高，走到亮处会自动降回；
在强光拖低，走进暗处会自动升回；`10000 lux` 始终是 `1.0`（满亮）。

### 为什么不用幂律

先试过 `curve ^ exponent`（AOSP `getAdjustedCurve()` 的做法）。它天然保持
`0→0`、`1→1`，但把调节施加到**整条**曲线：暗处拖高时，要满足极低的曲线基值
就需要极小的指数，中段会被一起推到接近满亮，滑块手感与目标严重不符。
按环境光距离加权的偏移只影响拖拽点附近，语义更接近 AOSP 的短期模型，
且不改动曲线本身。

### 为什么复位挂在 `setLightSensorEnabled`

AOSP 文档说 `clearUserDataPoints()` 在熄屏、关开自动亮度时被调用，实测并非
如此：本 build 里它只由 `resetShortTermModel()` 调用，后者经 `switchMode()`，
且有 `isInIdleMode()` 与策略表查找等前置条件，熄屏和开关自动都不触发
（实测偏移在熄屏/亮屏、关开自动两轮中都存活）。

`AutomaticBrightnessController.setLightSensorEnabled(boolean)` 在这些事件上
都会以**变化后的值**被调用（值不变时提前返回），因此用值变化作为复位信号。
实测熄屏、亮屏、关开自动三处均正确输出 `adjustment cleared`。

## 依赖

- KernelSU + **zygisksu** + **Vector 2.2+**（libxposed API 102，设备上已装）。
- Vector 作用域：**system（system_server）**，模块已声明为推荐且固定作用域。

## 构建与安装

```sh
modules/xposed/pd2172f-brightness/build.sh
# 产物：build/out/modules/xposed/pd2172f-brightness-<版本>.apk
adb install -r build/out/modules/xposed/pd2172f-brightness-<版本>.apk
```

产物是**标准 Xposed 模块 APK**（libxposed API 102），用 `adb install` 安装为
普通应用即可——不是 KernelSU 模块。Vector 通过 `PackageManager` 扫描已安装
应用发现模块，塞进 `/data/adb/modules/` 它永远看不到。APK 结构遵循
[libxposed 官方示例](https://github.com/libxposed/example)：

- `META-INF/xposed/java_init.list`：入口类 `io.github.<owner>.<project>.xposed.brightnessfix.<model>.BrightnessFix`
  （继承 `io.github.libxposed.api.XposedModule`，无参构造）；
- `META-INF/xposed/module.prop`：`minApiVersion=101`、`targetApiVersion=102`、
  `staticScope=true`；
- `META-INF/xposed/scope.list`：`system`（Vector 词表中 system_server 的写法，
  即推荐作用域；`staticScope=true` 把它同时定为固定上限）；
- 二进制 `AndroidManifest.xml`（`aapt2 link` 生成）带 `android:description`，
  描述用 `@string/module_desc` 引用 `resources.arsc` 里的字符串，否则管理器显示
  “未知”；
- `classes.dex` 只含 hook 类，`io.github.libxposed.api` 由 framework 运行时
  提供，绝不打包进 APK（Vector 会拒绝自带 API 的模块）。

离线构建：hook 用 `modules/common/libxposed-api-stubs/` 里的编译期 stub（仅
javac classpath，不进 dex），`aapt2 link -I` 用
`build/input/gsi-adapt/framework-res.apk` 作 framework，无需 Android SDK。
签名复用 gsi-adapt 的 `~/.config/iqoo-vivo-fastboot/gsi-adapt.p12`（可用
`XPOSED_KEYSTORE` 覆盖）。

安装后用 Vector CLI 或管理器：

```sh
# CLI（设备上，root）
/data/adb/modules/zygisk_vector/cli modules enable io.github.<owner>.<project>.xposed.brightnessfix.<model>
/data/adb/modules/zygisk_vector/cli scope set io.github.<owner>.<project>.xposed.brightnessfix.<model> system/0
```

管理器里作用域会显示模块声明的推荐值 `system`，勾选即可。

## 验证

1. `adb logcat | grep BrightnessFix`：启动后应有 `hooked 7 methods`；拖动滑块时
   应有 `user point lux=... brightness=...`。
2. 拖到某档后，`dumpsys` 里的 `unclampedBrt` 应精确等于请求值
   （实测 `lux=1.8586` 拖到 `0.1929`，输出即 `0.1929`）。
3. 离开该光照（约 3 倍以外）：输出回到原曲线值；`10000 lux` 仍为 `1.0`。
4. 熄屏再亮屏、关开自动亮度：日志出现 `adjustment cleared ... sensor off`。

## 回滚

在 Vector 里禁用模块，或 `adb uninstall io.github.<owner>.<project>.xposed.brightnessfix.<model>`；无需重刷
任何分区。

## 已知限制

- hook 的是 AOSP `BrightnessMappingStrategy` 与 `AutomaticBrightnessController`；
  若 GSI 更新后类被重命名或签名变化，需同步修改 `hook/BrightnessFix.java`。
  读不到曲线数组时退化为直通（不崩溃），拿不到 `setLightSensorEnabled` 时只是
  失去自动复位。
- `addUserDataPoint` 被整体替换（不调用 proceed），短期模型不再学习用户调节——
  这正是本修复的目标行为，但也意味着熄屏重置后不保留偏好，每次想固定亮度都要
  在自动亮度开着时重新拖一次。
- 用户偏移的作用半径 `0.5` 个数量级是按手感定的，尚未在多种光照下长期验证。
- system_server 内 hook 异常可能导致软循环；模块已用 `PROTECTIVE` 异常模式，
  出问题时在 Vector 里禁用本模块后重启即可恢复。
- `targetApiVersion=102` 下 Vector 会封锁 legacy `de.robv.android.xposed` API；
  本模块全程使用 libxposed API，不依赖 legacy。
