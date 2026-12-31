# PD2172F GSI 自动亮度修复（Xposed / libxposed API 102）

日期：2026-12-10 18:15 ~ 2026-12-31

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

不插入控制点，只记 `(userLux, userBrightness)`。**0.7.2 起**，手动调节后
`remap()` 直接返回 `userBrightness`，不再随环境光变化，直到会话边界清除锁定。

0.7.1 及以前使用按环境光距离衰减的局部偏移：

```
out = clamp(t + (userBrightness - curveNorm(userLux)) * weight)
weight = 1 - |log10(1+lux) - log10(1+userLux)| / 0.5
```

该公式在用户点附近 `t` 与 `weight` 同时随光照变化，导致亮度仍会小幅自动更新，
与用户预期不符，0.7.2 已删除。

**为什么不用幂律**（先试过 `curve ^ exponent`，即 AOSP `getAdjustedCurve()` 的做法）：
它天然保持 `0→0`、`1→1`，但把调节施加到**整条**曲线。暗处拖高时，要满足极低的
曲线基值就需要极小的指数，中段会被一起推到接近满亮；指数夹在 `[0.25, 4.0]` 时
实测拖到 19% 只输出 7%，滑块手感与目标严重不符。

### 复位（hook `AutomaticBrightnessController.setLightSensorEnabled(Z)Z`）

该值变化即熄屏、亮屏、关开自动亮度，清掉所有策略的手动锁定。重启时策略实例重建，
天然从无锁定开始。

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
- **离开光照后恢复曲线**（0.7.1 及以前）：离线按 `REACH_DECADES=0.5` 计算，
  10 lux 起权重为 0，300 lux 输出 `0.3493`、10000 lux 输出 `1.0000`。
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

- **用户实景实测**（2026-12-10，暗室与强光）：强光环境能升到最高，
  无光环境能降到最低，端到端行为符合预期。至此“降到一半不降”与
  “拖低后强光升不满”两个原始缺陷均已关闭。

## 0.7.2 手动调节后暂停自动调整（2026-12-28）

### 用户报告

自动亮度开启时手动调整亮度后，按预期应暂停自动调整，直到关闭再启用自动亮度、
熄屏后重新亮屏或重启才恢复；现状是手动调整后若环境光变化，亮度仍会小幅度自动
更新（幅度小于正常自动调整）。

### 目标

- 自动亮度开启时，用户手动调亮度后，显示亮度固定为用户请求值，不再随环境光变化。
- 关开自动亮度、熄屏再亮屏、重启后，恢复正常自动亮度曲线。
- 保留既有曲线归一化、去平台与复位逻辑，不破坏其他模块。
- 同时分析 `tools/gsi-adapt/profiles/pd2172f-a16-crdroid/overlay/display.json`
  各项值的合理性与影响，本次不擅自修改该文件。

### 约束

- 未经明确同意不安装新 APK、不写设备设置或节点；先离线修改与验证，再征得同意安装。
- 保留 `tools/gsi-adapt` overlay 与已有模块行为；不修改共享资源。
- 汇报区分“已改 / 已验证 / 未验证 / 风险”；全部验证完成前不提交。
- 开发计划与临时文件放在 `.agents/works/brightness-manual-pause/`；临时文件放 `tmp/`。

### 根因

- 旧实现 `modules/xposed/pd2172f/brightness/hook/BrightnessFix.java`：
  `getBrightness` 返回归一化曲线叠加局部偏移
  `t + offset * weight`，`weight = 1 - |decades(lux) - decades(userLux)| / 0.5`。
  手动调整后，环境光在用户点附近变化时 `t` 与 `weight` 都会变化，导致亮度仍会
  自动小幅更新；与用户观察一致。
- 设备日志证据（0.7.1）：`BrightnessEvent` 中 `unclampedBrt` 在手动调节后从
  `1.0` 随 `lastReadLux` 变化回 `0.6125894`；`BrightnessFix` 记录了
  `user point lux=... brightness=...` 与 `adjustment cleared ... sensor off`。
- 复位依赖 `AutomaticBrightnessController.setLightSensorEnabled(boolean)` 的
  值变化，以及重启后重建状态；与用户预期边界一致。

### Android 17 设备 `services.jar` 核实

- 手动调节：`DisplayPowerController.setScreenBrightnessByUser(float)` →
  `AutomaticBrightnessController.setScreenBrightnessByUser(float,float)` →
  `BrightnessMappingStrategy.addUserDataPoint(float,float)`，并同时调用
  `ShortTermModel.setUserBrightness(lux, brightness)`。
- 自动更新：`AutomaticBrightnessController.updateAutoBrightness(boolean,boolean)`
  直接调用 `mCurrentBrightnessMapper.getBrightness(lux, pkg, category)`，随后做
  clamp、阈值比较与 `updateBrightness()` 回调；`ShortTermModel` 不参与该输出值。
- 因此把 `remap()` 改为手动调节后直接返回 `userBrightness` 即可锁定输出；
  原局部偏移逻辑与 `REACH_DECADES`、`decades()` 删除。

### 修法

- `modules/xposed/pd2172f/brightness/hook/BrightnessFix.java`：`remap()` 在
  `st.adjusted()` 时直接返回 `st.userBrightness`，删除 `REACH_DECADES` 与
  `decades()`，保留曲线归一化、去平台与 `setLightSensorEnabled` 复位 hook。
- 版本升至 `0.7.2` / `versionCode=14`，同步 `module.prop`、`build.sh`
  模块描述、模块 README、`modules/README.md` 与 `tools/gsi-adapt/README.md`。

### display.json 分析结论（仅分析，暂不改动）

- `config_screenBrightnessBacklight=[4,255]` 与
  `config_screenBrightnessSettingMinimum=4` 配对：4→`(4-1)/254≈0.011811`，
  亮度 0 映射背光 24/2047（约 2 nits），解决最低亮度黑屏；两者必须同步，
  若被 `minimal_brightness` 等 overlay 改成 1 会失配并可能回到背光 0。
- `config_screenBrightnessNits=[2.0,800.0]`：线性两点估算，只影响 nits 上报与
  潜在 HDR 映射，不影响 SDR 亮度曲线；800 nits 是近似值，需知道面板实际峰值
  才能精确。
- 自动亮度曲线：15 个 lux 点 + 16 个背光值，单调递增；180–1000 lux 段由原厂
  5×102 平台改为按 140–2000 lux 对数插值（89/100/109/135/154），消除平台。
  首值 4 与次值 40 在 0–16 lux 间跨度为 24→314/2047，低光斜坡较陡，是压低
  暗场下限的取舍；Xposed 模块归一化/去平台后仍基于该曲线。
- `config_autoBrightnessShortTermModelTimeout=0`：`setDisplayPolicy` 切换显示策略时
  立即触发短期模型过期消息，避免旧控制点跨熄屏存活；亮屏期间光照变化不会自动
  清除控制点（由 Xposed 模块的 `setLightSensorEnabled` 复位覆盖）。
- `config_autoBrightnessAdjustmentMaxGamma=100%`：`getAdjustedCurve` 以该值作
  gamma 底数，100% 使 `screen_auto_brightness_adj` 全局 gamma 调整恒定无效，
  去掉旧滑块 gamma 压缩；模块启用后 `getBrightness` 已重写，该值主要保留为
  无模块时的兜底，代价是失去系统自动亮度微调 gamma 功能。
- `config_brightness_ramp_rate_slow=150`：慢速斜坡约 0.5866/s（满量程约 1.7 s），
  比 GSI 60 快，实测 26→2047 约 1.4 s、反向约 1.1 s；加快响应但可能让频繁
  光照波动更明显，去抖/滞回仍在。
- `config_automatic_brightness_available=true`：GSI 原为 false，设备有
  `tcs3707` 光感；开启后自动亮度菜单与策略可用，无额外副作用。
- `config_screenBrightnessDozeFloat=0.062992`：等效原厂整数 17
  `(17-1)/254`，作为无 DozeFix 时熄屏/AOD 基线；仅靠 overlay 时被 Dim 上限
  钳到约 0.023，装 DozeFix 后由 Module 固定 0.6，不影响正常亮度。
- `config_autoBrightnessLevels` 上限 10000 lux：超过后钳到 1.0；对当前 Xposed
  模块无影响，但无模块时在曲线外拖滑块仍可能触发旧的压平问题（模块已替代该路径）。

### 离线验证

- `modules/xposed/pd2172f/brightness/build.sh` 产出
  `build/out/modules/xposed/pd2172f-brightness-0.7.2.apk`；
  `apksigner verify` v2/v3 通过；manifest `versionCode=14` / `versionName=0.7.2`；
  `resources.arsc` 描述为新文案；dex 仅含 hook 类，`remap` 反汇编确认
  `adjusted()` 时直接返回 `userBrightness`，且无 `REACH_DECADES` / `decades`。
- `tests/` 33 项、`tools/gsi-adapt/tests/` 92 项通过；`git diff --check` 无输出。

### 实机验证记录（2026-12-28，用户已安装 0.7.2 并重启）

- 只读确认：
  - 设备包 `io.github.bubbledroid.iqoo_vivo_fastboot.xposed.brightnessfix.pd2172f`
    为 `versionName=0.7.2`、`versionCode=14`，`lastUpdateTime=2026-12-28 20:39:13`。
  - Vector `modules ls` 中该模块 `enabled`；Vector 日志显示
    `Loaded module io.github.bubbledroid.iqoo_vivo_fastboot.xposed.brightnessfix.pd2172f successfully.`
    （`system_server` pid 2904，20:42:45）。
  - 当前 `screen_brightness_mode=1`、`screen_brightness=23`、`screen_auto_brightness_adj=0.0`；
    `dumpsys display` 显示自动亮度开启，`mMaxGamma=1.0`、`mShortTermModelTimeout=0`、
    `mBacklight=[0.011811024,1.0]`、`mNits=[2.0,800.0]`、曲线 15 lux / 16 背光点。
  - 开机后 `BrightnessEvent` 正常：`lux≈6.35` 时 `unclampedBrt≈0.0569`，
    随后随 lux 变化；屏幕进入 `DOZE` 时 Doze 亮度仍为 `0.6`，DozeFix 未回归。
  - logcat 主缓冲已滚过开机 hook 日志，未直接看到 `hooked ... methods`；
    需通过行为验证确认 hook 生效。
- 已执行并验证：
  - 手动调节：`cmd display set-brightness 0.4` 触发
    `BrightnessFix: user point lux=7.4217343 brightness=0.4` 与
    `BrightnessEvent ... brt=0.4(user_set) ... unclampedBrt=0.4`。
  - 锁定期间光照变化：手动点 lux 7.42 后，`lastReadLux` 变为 13.27 时
    `unclampedBrt` 仍为 0.4；另一次用户配合遮光/照光使
    `mAmbientLux` 在 8.896→16.712→12.157 间变化，`mCurrentScreenBrightness`
    始终为 0.4，且未产生自动亮度事件；旧局部偏移算法此时会输出约 0.31。
  - 熄屏再亮屏：`input keyevent KEYCODE_SLEEP` 后日志
    `adjustment cleared on 1 strategy(s): sensor off`；亮屏后 lux 6.19 输出
    曲线值 0.05548805，不再保持 0.4。
  - 关开自动亮度：`settings put system screen_brightness_mode 0` 后日志
    `adjustment cleared ... sensor off`，`screen_brightness_mode=1` 恢复后
    lux 6.15 输出 0.055149782，随后随 lux 变化到 0.07974771。
  - 重启后恢复：手动锁定 0.4 状态下重启（`sys.boot_completed=1`），
    `mLastUserSetScreenBrightness=NaN`、`mAppliedAutoBrightness=true`；
    `BrightnessEvent` 按曲线输出：lux 7.30→0.06544945、9.06→0.08121467、
    10.83→0.09710358、7.40→0.06635086，不再固定 0.4。
  - 正常自动亮度、overlay 资源（`mMaxGamma=1.0`、`mShortTermModelTimeout=0`）
    与 `screen_brightness_mode=1` 保持正常；`screen_brightness` 设置值由自动亮度
    曲线同步（测试值 103 已不再保留）。
  - DozeFix：屏幕进入 DOZE 时 `BrightnessEvent ... unclampedBrt=0.6` 未回归。
  - 双击亮屏：`double_tap_to_wake=1` 设置保持不变；本次改动仅涉及亮度映射 hook，
    未触碰 SystemUI 或输入逻辑。

### 任务清单（已完成）

- [x] 只读检查设备当前模块版本、日志与亮度事件，确认实际行为。
- [x] 确认 AOSP 调用路径与手动调节语义，设计“手动锁定直到会话边界”的最小改动。
- [x] 分析 display.json 各项合理性与影响。
- [x] 更新 `BrightnessFix.java`、模块版本/描述/README、`modules/README.md` 与
  `tools/gsi-adapt/README.md`。
- [x] 离线构建 APK、签名与 dex 检查、相关单测与 `git diff --check`。
- [x] 征得用户同意后安装并在实机验证：
  - [x] 手动拖动后光照变化，亮度保持用户请求值不变。
  - [x] 自动亮度关闭再开启后恢复随光调整。
  - [x] 熄屏再亮屏后恢复随光调整。
  - [x] 重启后恢复正常自动亮度。
  - [x] 正常自动亮度、DozeFix 熄屏亮度与双击亮屏设置未回归。
- [x] 更新归档记录（合并进 `docs/notes/pd2172f-brightness/notes.md`）、提交并清理
  任务工作目录。

## 未验证

- 无。

## 风险

- 归一化后暗端比出厂更暗（`0.1036 → 0.0`），极暗环境可能觉得过暗。
- 若 `mLux` / `mBrightness` 在 GSI 版本间改名，会退化为直通（已做 NaN 保护，不崩溃）；
  拿不到 `setLightSensorEnabled` 时只是失去自动复位。
- hook 失败最坏情况是 system_server 软循环；回退办法是 Vector 禁用模块。
- `addUserDataPoint` 被整体替换（不调用 proceed），短期模型不再学习用户调节，
  熄屏或关开自动亮度重置后不保留偏好。
- 去平台会改变曲线中段形状，与原厂手感不同。
- 手动锁定期间即使环境光大幅变化，亮度也保持用户请求值；这是本版目标行为，
  需要恢复自动曲线时关开自动亮度、熄屏再亮屏或重启。

---

## 极暗显示修复（2026-12-31）

日期：2026-12-31


日期：2026-12-31
状态：已完成（0.8.2，实机验证并用户确认）

### 目标与边界

- 定位并修复 PD2172F + crDroid 13.1 / Android 17 GSI 上“极暗显示”（Extra dim /
  dim_screen）不可用或效果异常的问题。
- 优先用 gsi-adapt overlay / 静态属性解决；确认不可行后再考虑 Xposed 或 KernelSU。
- 不修改设备持久化状态前先征得用户明确同意；只读探测与日志抓取无需询问。

### 初始已知事实

- 设备当前 `settings get secure dim_screen=1`，`reduce_bright_colors_activated=0`、
  `reduce_bright_colors_level=0`。
- 仓库 `tools/gsi-adapt/README.md` 明确记录当前方案“不引入 Extra dim”；
  `docs/records/gsi-adapt/record.md` 提到 even-dimmer 需要额外
  `/product/etc/displayconfig` XML 并会引入 Extra dim，改动面较大，故当时未采用。
- 现有 `tools/gsi-adapt/profiles/pd2172f-a16-crdroid/overlay/display.json` 使用
  `config_screenBrightnessBacklight=[4,255]`、`config_screenBrightnessNits=[2.0,800.0]`
  等亮度映射数组；现有 `modules/xposed/pd2172f/brightness` 只修自动亮度曲线与手动锁定。
- 尚未确认“极暗显示”具体表现为：开关缺失、开启后亮度不变、亮度降得不够、或开启后
  与自动亮度/DozeFix 冲突。

### 初始计划

1. 只读检查设备当前极暗显示开关、亮度值、SystemUI/DisplayPowerController 日志、
   dumpsys display 与相关资源，确认具体故障表现。
2. 对照 crDroid/AOSP Android 17 的 Extra dim / ReduceBrightColors 实现，定位缺少的
   资源、displayconfig 或运行时 hook 点。
3. 评估 overlay/静态资源、displayconfig XML、Xposed 三条路径，选择最小可行方案。
4. 实现修复并构建验证；需要动设备时先征得用户同意。
5. 实机验证后更新 README、归档记录并按确认提交。

### 排查进展

#### 2026-12-31：根因定位（极暗矩阵未到达面板）

- 用户确认现象：极暗开关可开、强度可调，但屏幕观感不变暗。
- 框架链路正常：
  - 开启极暗后 `ColorDisplayService` 设置 `rbcStrength`，`mStrength` 随
    `reduce_bright_colors_level` 变化（0 映射到最小值 25，100 钳到 90）。
  - `DisplayTransformManager: SetColorMatrix level: 250`，
    `dumpsys SurfaceFlinger` 的 `colorTransformMatrix` 随强度变化
    （strength 25 → 0.761，strength 90 → 0.140）。
  - logcat 中 `SDM: ColorManager::ColorMgrSetColorTransform: Success to SetProperty
    prop ColorTransform:0.761111` 与 `DisplayBuiltIn::SyncColorTransform` 成功。
- 但显示端颜色变换实际不生效：
  - 参考已完成任务 `docs/records/display-color/record.md` §2.5.2 / §3.2.2 / §3.7：
    真机肉眼实测 `display_engine_mode=6`（B 增益 0.549）物理屏完全无变化；
    SDM 持续报 `StcManager::ProcessModeSwAssets(): Cannot find mode
    (gamut 255 gamma 255 intent 65535) in mode list`。
  - 根因链：本机无面板 QDCM 校准文件 → QDCM STC 模式列表为空 → pxlw STC 只有占位
    `standard` 模式 → `HWCColorModeStc` 模式表只剩 NATIVE + 无效三元组
    255/255/65535 → `ApplyCurrentColorModeWithRenderIntent` 查表失败直接返回，
    STC/PostBlendPCC 不输出 → SF 下发的 colorTransformMatrix 不进入 DPU/面板。
  - 该任务已因此改用 `irisConfig -configure 516 1 <mode>` 直通 Iris 色域切换，
    但未修复 STC 颜色变换路径。
- `screencap` 不包含显示端颜色变换（display-color 任务已实测），因此之前
  “截图 mean 变低”不能作为极暗生效证据；差异来自 UI 内容变化。
- 本机当前状态复核（只读 + 临时切换极暗，已恢复）：
  - `screen_brightness_mode=1`（自动亮度）、`screen_brightness=13`、
    `screen_brightness` 实际背光 `123/2047`。
  - 临时开启极暗（level=100 → strength 90）后：背光仍为 `123`，
    `dumpsys display` 中 `mIsRbcActive=true` 但 `mScreenBrightness` 仍为
    `0.04863682`，`settings screen_brightness` 仍为 `13`；
    仅 `colorTransformMatrix` 变为 `0.140`。
  - 已恢复 `reduce_bright_colors_activated=0`、`reduce_bright_colors_level=0`。
- 补充：`BrightnessFix` 已 hook `getBrightness(F,String,I)` 并返回归一化曲线值，
  绕过了 `PhysicalMappingStrategy` 的 RBC 调整曲线，因此自动亮度侧不会补偿极暗；
  极暗唯一生效途径就是已失效的显示端颜色矩阵。

#### 方案评估

- `gsi-adapt` overlay / 静态属性：无法修复 vendor STC/QDCM 颜色变换路径（且
  `config_evenDimmerEnabled` 也依赖同一 RBC 矩阵），排除。
- Xposed（system_server）：在最终背光亮度上按 RBC 强度缩放亮度，绕开失效的
  颜色矩阵，对自动/手动亮度都有效；已有 `pd2172f/brightness` 模块可承载或新建
  独立模块。优先评估最小改动。
- KernelSU：daemon 写背光节点会与框架亮度动画/自动亮度互相覆盖，最后考虑。

#### 2026-12-31：设备 framework 核实与修复点选择

- 已拉取设备 `/system/framework/services.jar` 到 `tmp/services.jar`，解包
  `classes*.dex` 并用 `dexdump -d` 核实本机实际类/方法签名：
  - `com.android.server.display.DisplayPowerController` 存在
    `animateScreenBrightness(FFFZ)V`（private）、`animateScreenBrightness(FFF)V`、
    `clampScreenBrightness(F)F`、`handleRbcChanged()V`、`mCdsi` 字段
    （`ColorDisplayService$ColorDisplayServiceInternal`）、`mPowerState` 字段。
  - `ColorDisplayServiceInternal` 有 public
    `isReduceBrightColorsActivated()Z`、
    `getReduceBrightColorsAdjustedBrightnessNits(F)F`、
    `getReduceBrightColorsStrength()I`。
  - `DisplayPowerState` 有 `getScreenBrightness()F`、`getScreenState()I`。
  - `RampAnimator.DualRampAnimator.animateTo(FFFZF)Z` 在 target 未变化时返回
    false，不重置动画；因此重复调用 `animateScreenBrightness` 且缩放后 target
    相同时是安全的。
- 选定修复思路（Xposed，system_server）：
  1. hook `DisplayPowerController.handleRbcChanged()`：从 `mCdsi` 读取当前
     RBC 激活状态与 factor（`getReduceBrightColorsAdjustedBrightnessNits(1f)`，
     strength 25→0.761、90→0.14），更新模块缓存；若屏幕处于 `STATE_ON`，
     用上次逻辑目标亮度强制调用一次 `animateScreenBrightness`，让极暗开关/
     强度变化立即生效。
  2. hook `DisplayPowerController.animateScreenBrightness(FFFZ)`：仅对默认
     显示（`mCdsi != null`）且 `mPowerState.getScreenState() == STATE_ON` 时，
     把 target/sdrTarget 乘以 RBC factor 后再 proceed；DOZE/OFF 不缩放，避免
     干扰 DozeFix 的 AOD 亮度。逻辑亮度、设置值、BrightnessEvent 仍保持原值，
     仅最终 ramp/背光目标被缩放。
- 说明：RBC 在极低亮度（归一化 brightness=0，背光下限 24/2047）时缩放后仍为 0，
  无法低于 2 nits 下限；属于此背光缩放方案的已知限制（当前用户亮度 13 约 5%，
  缩放有效）。
- 备选（未采用）：修改 vendor `snapdragon_color_libs_config.xml` 让 pxlw 处理
  ColorTransform，需要 KernelSU 覆盖 vendor 文件并重启，且会让当前
  `display_engine_mode=4` 的色调矩阵一并生效，风险与影响面更大。

#### 2026-12-31：实现与离线构建

- 复用 `modules/xposed/pd2172f/brightness`（作用域已是 `system`），扩展
  `BrightnessFix` 而非新建模块，避免重复模块与安装步骤。
- 实现细节：
  - 在 `DisplayPowerController.animateScreenBrightness(FFFZ)` hook 中记录逻辑
    target/sdrTarget/rate（仅 `STATE_ON`），并用
    `mCdsi.isReduceBrightColorsActivated()` +
    `getReduceBrightColorsAdjustedBrightnessNits(1f)` 计算因子，缩放 target 与
    sdrTarget 后 proceed；非 `STATE_ON` 或因子不在 `(0,1)` 时不缩放。
  - 在 `DisplayPowerController.handleRbcChanged()` proceed 后用记录的逻辑亮度
    反射调用 `animateScreenBrightness`，解决逻辑亮度未变导致 updatePowerState
    跳过动画的问题。
  - 反射只读 `mCdsi`、`mPowerState`，调用 `DisplayPowerState.getScreenState()`；
    失败时退化为不缩放，不影响原亮度逻辑。
- 模块版本升至 `0.8.0`（versionCode 15），更新 module.prop、模块 README 与
  `modules/README.md` 描述。
- 已运行 `modules/xposed/pd2172f/brightness/build.sh` 与
  `./dev/build-modules.sh`（仅构建 brightness），产物
  `build/out/modules/xposed/pd2172f-brightness-0.8.0.apk` 构建成功，APK 签名
  校验通过，dex 中确认包含新 hook 类/方法引用。
- 待办：需用户明确同意后 `adb install -r` 安装并实机验证（当前设备已装
  0.7.2 / versionCode 14）。
- 已简化 `module.prop` description 并重新构建 `0.8.0` APK。

#### 2026-12-31：实机验证

- 用户确认后安装 `0.8.0`（versionCode 15）并重启，Vector 模块 `enabled`、
  scope `system/0`；logcat 无 BrightnessFix 警告/错误。
- 自动亮度模式测试（`screen_brightness_mode=1`，设置值 `14` 保持不变）：
  - 极暗关闭：背光 `132`，`mScreenBrightness=0.05309058`。
  - 开启极暗 level 100（strength 90）：背光 `39`，
    `mScreenBrightness=0.0074326834`（= 0.05309058 × 0.14）。
  - 开启极暗 level 0（strength 25）：背光 `106`，
    `mScreenBrightness=0.040407833`（= 0.05309058 × 0.761）。
  - 关闭极暗：背光恢复 `132`，`mScreenBrightness` 恢复 `0.05309058`。
- 手动亮度模式测试（`screen_brightness_mode=0`）：
  - brightness 120、极暗关闭：背光 `972`，`mScreenBrightness=0.46850392`。
  - 开启极暗 level 100：背光 `157`，`mScreenBrightness=0.06559057`。
  - 极暗开启时把 brightness 调到 180：背光 `224`，
    `mScreenBrightness=0.09866145`，`settings screen_brightness=180`，说明
    极暗开启时基础亮度调节仍正常、设置值未被缩放。
  - 关闭极暗：背光恢复 `1450`，`mScreenBrightness=0.70472443`。
- 测试后已恢复：`screen_brightness_mode=1`、`reduce_bright_colors_activated=0`、
  `reduce_bright_colors_level=0`（自动亮度自行调整 `screen_brightness`）。

#### 2026-12-31：最低亮度下极暗无效的修正

- 用户反馈：手动把亮度调到最低再开极暗没有效果（肉眼与数据均无变化）。
- 原因：`DisplayDeviceConfig` 把 brightness `0` 映射到面板正常背光下限
  `24/2047`（`mBacklightMinimum≈0.0118`），原实现只缩放 brightness 目标，乘
  因子后仍为 `0`，最终背光仍被夹到 `24`；亮度为 0 时缩放后目标也不随强度变化，
  无法触发刷新。
- 修改（`0.8.1`，versionCode 16）：
  - `DisplayPowerController` 在 `STATE_ON` 且极暗激活时记录静态因子；亮度为 0
    时用 `1e-4 × 因子` 作为非零缩放目标以驱动刷新。
  - hook `LocalDisplayAdapter$LocalDisplayDevice$1.setDisplayBrightness(FF)`：
    `STATE_ON` 时设置线程因子。
  - hook `DisplayDeviceConfig.getBacklightFromBrightness(F)`：设置期间把缩放
    后亮度除回逻辑值，再把背光映射结果乘以因子，使背光可低于面板正常下限。
  - `DOZE` / 熄屏不缩放；`BACKLIGHT_FACTOR` 为 `ThreadLocal`，避免影响其他线程。
- 已构建并安装 `0.8.1`，重启后实机验证：
  - 手动亮度 `screen_brightness=0`（正常背光下限 `24`）：
    - 极暗关闭：背光 `24`（逻辑亮度 0）；
    - 极暗 level 0（strength 25）：背光 `19`；
    - 极暗 level 100（strength 90）：背光 `3`；
    - 关闭极暗：背光恢复 `24`；显示状态始终 `ON`。
  - 手动 brightness 180：极暗关闭背光 `1450`，开启 level 100 后背光 `203`，
    关闭恢复 `1450`。
  - 手动 brightness 120：极暗关闭 `972`，开启 level 100 后 `136`。
  - 已恢复 `screen_brightness_mode=1`、`reduce_bright_colors_activated=0`、
    `reduce_bright_colors_level=0`。
- 待用户肉眼确认最低亮度下极暗是否可见变暗。

#### 2026-12-31：最低亮度下极暗滑块过暗/黑屏修正

- 用户反馈：最低亮度开极暗后，滑块前约 30% 有轻微变暗，之后无变化，拉到
  最强直接完全黑屏。
- 实测 `0.8.1` 在 `screen_brightness=0` 下 level 0..100 背光从 `19` 连续降到
  `3`；说明映射正常，但 `3/2047` 已低于面板可见范围（正常下限 `24/2047`）。
- 修改（`0.8.2`，versionCode 17）：
  - `DisplayDeviceConfig.getBacklightFromBrightness` hook 在缩放后把结果钳到
    `mBacklightMinimum * 0.5`（本机 `12/2047`，约 1 nit），避免继续变暗至肉眼
    全黑；其余亮度（如 180）仍按因子缩放。
- 已构建、安装 `0.8.2`、重启并验证：
  - `screen_brightness=0`：极暗关闭背光 `24`；level 0 `19`、20 `16`、
    40 `12`、60/80/100 均 `12`（钳底，不再变黑）。
  - brightness 180：极暗关闭 `1450`，level 100 `203`，关闭恢复 `1450`。
  - 已恢复 `screen_brightness_mode=1`、`reduce_bright_colors_activated=0`、
    `reduce_bright_colors_level=0`。
- 待用户肉眼确认最低亮度下极暗观感与不黑屏。

#### 2026-12-31：用户确认

- 用户确认当前效果可接受（“就这样吧，到此为止，归档提交”）；最低亮度下极暗
  不再全黑，滑块后段无变化为面板低亮下限。

### TODO 清单

- [x] 只读检查设备极暗显示设置、dumpsys 与日志，确认故障表现。
- [x] 定位 AOSP/crDroid 极暗显示实现与本机缺失配置。
- [x] 确定最小修复方案并记录取舍（Xposed 缩放背光 vs vendor STC 修复）。
- [x] 实现修复并离线构建验证。
- [x] 征得同意后实机验证并记录结果。
- [x] 最低亮度下极暗效果用户肉眼确认。
- [x] 更新文档、归档并按确认提交。
