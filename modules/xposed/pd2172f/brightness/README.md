# PD2172F 亮度修复（Xposed 模块）

修复 PD2172F 在 GSI 上的亮度缺陷：

- **自动亮度**：最低亮度到不了、中间区段不动、拖滑块之后亮度被锁死。方案是
  libxposed API（102）hook `system_server` 的亮度映射，把用户调节从“插入曲线
  控制点”改成“手动锁定为用户请求值”，直到关开自动亮度、熄屏再亮屏或重启才
  恢复自动曲线。
- **极暗显示（Extra dim / Reduce Bright Colors）**：本机 vendor STC/QDCM 颜色
  变换路径无面板校准模式，框架下发的 `colorTransformMatrix` 不会到达面板，开启
  极暗后屏幕不变暗。模块改为在最终背光目标上按极暗强度缩放亮度。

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
| `getBrightness(F,String,I)` | 查曲线 | 曲线归一化到 `[0,1]`、内部平台按对数 lux 展开；手动调节后直接返回锁定的请求值 |
| `addUserDataPoint(FF)` | 插入控制点，压平曲线 | 只记 `(userLux, userBrightness)`，不调用 proceed |
| `clearUserDataPoints()` | 清控制点 | 调用 proceed 后清掉手动锁定 |
| `setLightSensorEnabled(Z)` | 注册/注销光感监听 | 值变化时清掉手动锁定（熄屏、亮屏、关开自动都走这里） |

`curve(lux)` 通过反射读策略自身的 `mLux` / `mBrightness` 数组做线性插值，
不硬编码任何设备曲线，也不依赖 `XposedInterface.Invoker`（上游 `Invoker.Type`
是 `sealed` record，编译期 stub 无法复现）。

手动调节后，`getBrightness` 直接返回用户请求的亮度值，不再随环境光变化；
关开自动亮度、熄屏再亮屏时由 `setLightSensorEnabled` 的值变化清除锁定，恢复
自动曲线；重启后策略实例重建，天然恢复自动曲线。

### 极暗显示

hook `DisplayPowerController` 与背光映射链路：

| 方法 | 行为 |
| --- | --- |
| `DisplayPowerController.animateScreenBrightness(FFFZ)` | 仅在默认显示 `STATE_ON` 且极暗已激活时，把 `target` / `sdrTarget` 乘以 `mCdsi.getReduceBrightColorsAdjustedBrightnessNits(1f)`（强度 25→0.761，90→0.14）后再 proceed |
| `DisplayPowerController.handleRbcChanged()` | proceed 后用上次记录的**逻辑**亮度重新调用 `animateScreenBrightness`，使开关或强度变化立即生效 |
| `DisplayDeviceConfig.getBacklightFromBrightness(F)` | 在 `LocalDisplayDevice` 设置亮度期间把缩放后的亮度除回逻辑值，再把映射得到的背光乘以因子；结果不低于面板正常背光下限的 `0.5` 倍，避免低至肉眼全黑 |
| `LocalDisplayAdapter$LocalDisplayDevice$1.setDisplayBrightness(FF)` | 仅 `STATE_ON` 时为上述背光缩放设置线程因子 |

缩放只作用于最终背光；逻辑亮度、Settings 值与亮度事件保持原值，自动亮度
与滑块显示不受影响。`DOZE` / 熄屏状态不缩放，避免干扰 DozeFix 的 AOD 亮度。
亮度为 0 且极暗开启时使用极小非零目标（`1e-4 × 因子`）驱动刷新，否则强度变化
不会触发背光更新；该偏移在背光映射前被除回，影响可忽略。缩放因子直接读取框架
的 `ColorDisplayServiceInternal`，不硬编码强度曲线。

设计取舍与实测依据见 [任务记录](../../../../docs/records/pd2172f-brightness/record.md)。

## 依赖

- KernelSU + **zygisksu** + **Vector 2.2+**（libxposed API 102，设备上已装）。
- Vector 作用域：**system（system_server）**，模块已声明为推荐且固定作用域。

## 构建与安装

```sh
modules/xposed/pd2172f/brightness/build.sh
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

1. `adb logcat | grep BrightnessFix`：启动后应有 `hooked 11 methods`；拖动滑块时
   应有 `user point lux=... brightness=...`。
2. 拖到某档后，`dumpsys` 里的 `unclampedBrt` 应精确等于请求值；改变环境光后
   仍保持该值不变。
3. 熄屏再亮屏、关开自动亮度：日志出现 `adjustment cleared ... sensor off`，
   随后亮度恢复随环境光变化。
4. 重启后恢复正常自动亮度曲线。
5. 开启极暗并调高强度：`/sys/class/backlight/panel0-backlight/brightness` 应
   随强度下降，`settings get system screen_brightness` 不变；关闭极暗后恢复原
   背光。`dumpsys display` 的 `mScreenBrightness` 为缩放后的最终值。

## 回滚

在 Vector 里禁用模块，或 `adb uninstall io.github.<owner>.<project>.xposed.brightnessfix.<model>`；无需重刷
任何分区。

## 已知限制

- hook 的是 AOSP `BrightnessMappingStrategy` 与 `AutomaticBrightnessController`；
  若 GSI 更新后类被重命名或签名变化，需同步修改 `hook/BrightnessFix.java`。
  读不到曲线数组时退化为直通（不崩溃），拿不到 `setLightSensorEnabled` 时只是
  失去自动复位。
- `addUserDataPoint` 被整体替换（不调用 proceed），短期模型不再学习用户调节——
  这正是本修复的目标行为，但也意味着熄屏或关开自动后不保留偏好，每次想固定亮度
  都要在自动亮度开着时重新拖动一次。
- system_server 内 hook 异常可能导致软循环；模块已用 `PROTECTIVE` 异常模式，
  出问题时在 Vector 里禁用本模块后重启即可恢复。
- `targetApiVersion=102` 下 Vector 会封锁 legacy `de.robv.android.xposed` API；
  本模块全程使用 libxposed API，不依赖 legacy。
- 极暗显示通过缩放最终背光实现：亮度已在最低（`screen_brightness=0`）时背光会
  按因子缩放到面板正常下限以下，最低停在正常背光下限的 `0.5` 倍（本机约
  `12/2047`、1 nit），再低会接近肉眼全黑；极暗不会改变屏幕色彩，只降低背光。
