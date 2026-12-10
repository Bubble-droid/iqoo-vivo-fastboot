# PD2172F GSI 自动亮度修复（Xposed / libxposed API 102）

## 结论

四个缺陷，三个在系统侧、一个在早期实现本身：

1. **曲线不覆盖可用范围**：首控制点 `0.10358565`，滑块只到约 55%，暗处再暗不下去。
   亮度 `0.0` 不是熄屏——`DisplayDeviceConfig` 把 brightness `0.0` 映射到背光
   `0.011811024`（2 nits），屏幕仍然点亮，所以 `0.0` 就是正确下限。
2. **中间区段是平台**：曲线在 `180–1000 lux` 有 5 个等值控制点（恒 `0.39043826`），
   环境光在这段变化时亮度完全不动。归一化消除不了平台：等值输入在任意线性映射下
   仍然等值，必须把平台本身摊开。
3. **拖滑块压平整条曲线**（`docs/notes/gsi-adapt/notes.md` §9.7 已实证）：
   `addUserDataPoint()` 把用户点追加成控制点，`smoothCurve()` 再把更亮的点全压平；
   `config_autoBrightnessShortTermModelTimeout=0` 只在熄屏时让短期模型失效，
   亮屏期间一直卡着。
4. **早期 hook 挂错位置**：挂在 `BrightnessMappingStrategy` 基类的
   `addUserDataPoint` / `clearUserDataPoints` / `getBrightness(F,String,I)` 上，
   这三个在基类是 `PUBLIC ABSTRACT`，没有方法体，hook 必然无效。

## 规范来源（权威）

- `libxposed/example`（官方示例仓库）：
  - `module.prop`：`minApiVersion=101`、`targetApiVersion=102`、`staticScope=true`
  - `java_init.list`：全包名入口类；`scope.list`：`system` 表示 system_server
  - 入口 `extends XposedModule`，hook 用 `hook(m).intercept(chain -> ...)`
- Vector 源码：
  - `FileSystem.loadModule`：`targetApi >= 101` → MODERN，读 `java_init.list`
  - `VectorModuleManager`：`targetApiVersion >= 102` 封锁 legacy API，
    并拒绝自带 API 类的模块
  - `VectorLifecycleManager.dispatchSystemServerStarting`：modern 入口在
    system_server 启动时收到 `onSystemServerStarting(param)`
  - `VectorContext.log` → `XposedInterface.log`，会进 logcat

## 关键坑

1. `aapt2 link -o` 输出的是**基底 APK**（二进制 manifest + resources.arsc），
   必须在其上追加 `classes.dex` 与 `META-INF/xposed/*`。
2. APK 必须签名，否则 `INSTALL_PARSE_FAILED_NO_CERTIFICATES`。复用 gsi-adapt 的
   `~/.config/iqoo-vivo-fastboot/gsi-adapt.p12`（不进仓库）。
3. `android:description` 必须是资源引用，不能写字面量。`@android:string/unknownName`
   的字面就是"未知"，不能用；要用 `aapt2 compile` 把自己的 `module_desc` 编进
   `resources.arsc`，manifest 写 `@string/module_desc`。
4. **`Invoker.Type.ORIGIN` 不可用**：上游 `Invoker.Type` 是 `sealed interface`，
   `ORIGIN` 是 `record Origin`；编译期 stub 只能用匿名类顶替，运行时类型不匹配。
   取原始曲线值改为直接读策略自身的 `mLux` / `mBrightness` 数组并线性插值。
5. 本机无 `android.jar`，stub 不能引用 `android.*`；日志优先级用 int 常量。
6. **诊断落点**：system_server 是 uid 1000（system），
   `/data/local/tmp` 是 `shell:shell 0771` 写不进去；要用 `/data/system`。
7. **诊断文件名要短**：把异常消息拼进文件名会超 255 字节，
   `FileWriter` 抛异常后被 `catch` 吞掉，诊断反而丢失。名字用固定 slug，明细写正文。
8. logcat 主缓冲默认 256 KiB，开机日志很快滚掉；判断 hook 是否装上要靠行为验证，
   不能只看日志。
9. **`clearUserDataPoints()` 不是复位入口**：AOSP 文档说熄屏、关开自动亮度会调用，
   实测本 build 里它只由 `resetShortTermModel()` 调用，后者经 `switchMode()`，
   且有 `isInIdleMode()` 与策略表查找等前置条件，两条路径都不触发。实测偏移在
   熄屏/亮屏、关开自动两轮中都存活。
10. `AutomaticBrightnessController.setLightSensorEnabled(boolean)` 在熄屏、亮屏、
    关开自动时都会以**变化后的值**被调用（值不变时提前返回），是可靠的会话边界。

## 亮度语义（已量化）

`DisplayDeviceConfig` 三段映射：

| 数组 | 值 | 含义 |
| --- | --- | --- |
| `mBrightness` | `[0.0, 1.0]` | 归一化亮度域 |
| `mBacklight` | `[0.011811024, 1.0]` | 背光域 |
| `mNits` | `[2.0, 800.0]` | 物理亮度 |

滑块百分比非线性：`pct ≈ 100 × b^(1/2.2)`。

| 归一化亮度 | 滑块 | 备注 |
| --- | --- | --- |
| `0.0` | `0.0%` | 最低点亮档，非熄屏 |
| `0.011811024` | `18.8%` | `mBacklight` 下限 |
| `0.10358565` | `55.2%` | 出厂曲线首点，旧方案实际下限 |
| `1.0` | `100%` | 面板最大 |

`cmd display set-brightness` 实测：`0.0→0%`、`0.011811024→18.82%`、
`0.10358565→55.23%`、`1.0→100%`。

## 修法

### 曲线层（hook `getBrightness(F,String,I)`）

1. **归一化**：`t = (raw - min(mBrightness)) / (max - min)`，使输出覆盖 `[0.0, 1.0]`，
   低端落到 2 nits、高端落到 800 nits。
2. **去平台**：把曲线里连续相等的内部段按对数 lux 线性插值展开。实测去平台后
   180–1000 lux 段变为 `0.264 → 0.312 → 0.349 → 0.465 → 0.551`（归一化值），
   单调上升。
3. 归一化基准取自 `curveAt()`（去平台后的曲线）而非 `raw` 参数。否则在平台段内
   两者不一致，偏移会被算歪。

### 调节层（hook `addUserDataPoint(FF)`）

不插入控制点，只记 `(userLux, userBrightness)`。输出为：

```
out = clamp(t + (userBrightness - curveNorm(userLux)) * weight)
weight = 1 - |log10(1+lux) - log10(1+userLux)| / 0.5
```

超过 `0.5` 个数量级（约 3.2 倍）权重为 0，完全回到原曲线。

**为什么不用幂律**（先试过 `curve ^ exponent`，即 AOSP `getAdjustedCurve()` 的做法）：
它天然保持 `0→0`、`1→1`，但把调节施加到**整条**曲线。暗处拖高时，要满足极低的
曲线基值就需要极小的指数，中段会被一起推到接近满亮；指数夹在 `[0.25, 4.0]` 时
实测拖到 19% 只输出 7%，滑块手感与目标严重不符。按环境光距离加权的偏移只影响
拖拽点附近，语义更接近 AOSP 的短期模型，且不改动曲线本身。

### 复位（hook `AutomaticBrightnessController.setLightSensorEnabled(Z)Z`）

该值变化即熄屏、亮屏、关开自动亮度，清掉所有策略的用户偏移。重启时策略实例重建，
天然从无偏移开始。

### RRO 层（profile）

`tools/gsi-adapt/profiles/pd2172f-a16-crdroid/profile.json` 的
`config_autoBrightnessLcdBacklightValues` 原值 180–1000 lux 是 5 个 `102`，
按对数插值展开，首点同时从 `30` 降到 `4`：

```
4 40 50 60 70 80 89 100 109 135 154 180 200 210 230 255
```

低端 40–80 与原厂一致（保留原厂手感）。RRO 与 hook 互补：RRO 修资源级缺陷
（平台段、首点），hook 修运行时缺陷（调节模型、控制点压平）。

## 已验证

- 离线构建成功；产物结构符合官方示例（二进制 manifest + 三个 META-INF 文件 +
  已签名 + dex 无 API 类）。
- `adb install -r` 成功（v2/v3 签名校验通过）。
- Vector CLI `modules ls` 识别 `dev.pd2172f.brightnessfix` 且 enabled；
  作用域 `system/0`；管理器显示模块声明的描述，不再显示"未知"。
- **hook 已生效**（0.3.0 用文件标记确认，`/data/system/brightnessfix/09-total-6`
  即两个策略类各挂 3 个方法）：`lux=4.0840487 → unclampedBrt=0.011344583`，
  与归一化算式 `(0.11366-0.10359)/(1-0.10359)=0.0113` 吻合。
- **拖滑块精确命中**（0.6.0/0.7.x）：`lux=1.8586178` 拖到 `0.19291338`，
  事件里 `unclampedBrt=0.19291338`，与请求值完全一致。
- **离开光照后恢复曲线**：离线按 `REACH_DECADES=0.5` 计算，10 lux 起权重为 0，
  300 lux 输出 `0.3493`、10000 lux 输出 `1.0000`。
- **复位三路径**（0.5.0 起）：熄屏、亮屏、关开自动亮度均输出
  `adjustment cleared on 1 strategy(s): sensor off`。
- `tools/gsi-adapt` 单测 48 项通过；profile 校验（长度、单调、首末项）通过。
- **完整构建 + 刷入验证**（2026-12-10）：`dev/build-device.sh` 无变量完整构建，
  `verify.sh` 校验 53 个文件通过；按 safe 清单刷入 boot/dtbo/vbmeta/
  vbmeta_system/vendor_boot/recovery/vm-bootsys/vbmeta_vgc/super 共 9 个分区
  （保留 userdata），另刷 vbmeta_oem；开机正常（SDK 37）。
  - RRO 已生效：`cmd overlay list` 显示 `[x] dev.gsiadapt.pd2172f`，
    `mSpline` 首点为 `(0.0, 0.0)`，`180–1000 lux` 段变为
    `0.3386 → 0.3825 → 0.4183 → 0.5219 → 0.5976`，平台消失。
  - hook 在新曲线上仍生效：`lux=0.166 → unclampedBrt=0.19291338`，
    与请求值完全一致；熄屏输出 `adjustment cleared ... sensor off`。
  - 手动端点：`cmd display set-brightness 0.0 → 0%`、`1.0 → 100%`；
    自动亮度暗室 `lux=1.25 → 0.01119`（滑块约 2%），不再卡在 55%。
  - UDFPS 模块未受影响：daemon `[running, PID 3466]` 正常转发 32534，
    指纹 `count=2`，刷机后仍可解锁。
  - 两个模块由 `dev/build-device.sh` 在本次构建中重新产出，亮度 APK 重装后
    Vector 识别为 enabled、作用域 `system/0`。

## 未验证

- 偏移作用半径 `0.5` 个数量级的实际手感未在多种光照下长期验证。
- 强光（>10000 lux）实景下的完整 A–E 场景需人工改变光照，仅做了等效的
  `settings put system screen_brightness`、手动端点写入与熄屏/亮屏验证。

## 风险

- 归一化后暗端比出厂更暗（`0.1036 → 0.0`），极暗环境可能觉得过暗。
- 若 `mLux` / `mBrightness` 在 GSI 版本间改名，会退化为直通（已做 NaN 保护，不崩溃）；
  拿不到 `setLightSensorEnabled` 时只是失去自动复位。
- hook 失败最坏情况是 system_server 软循环；回退办法是 Vector 禁用模块。
- `addUserDataPoint` 被整体替换（不调用 proceed），短期模型不再学习用户调节，
  熄屏重置后不保留偏好。
- 去平台会改变曲线中段形状，与原厂手感不同。
