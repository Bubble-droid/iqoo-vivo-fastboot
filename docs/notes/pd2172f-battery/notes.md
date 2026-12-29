# PD2172F GSI 双电芯电池信息修复（Xposed / libxposed API 102）

日期：2026-12-10 23:53 ~ 2026-12-11 00:03

## 结论

crDroid 13.1 GSI（Android 17 / SDK 37）在 iQOO 9 Pro（PD2172F）上把电池信息显示成
`设计 4150 mAh / 最大 1969 mAh (47%)`，主页剩余电量也只有半包尺度。根因是**容量缩放基准
不一致**：health HAL 把满充 `charge_full` 按单芯半包上报（~1969 mAh），而设计容量
`charge_full_design` 是整包（4150 mAh），AOSP UI 直接相除得到 47%。原厂 vivo 设置页
走独立链路（`/sys/class/fuelsummary/` 的 SOH/cycle 查表），不读 `charge_full`，所以原厂
不出问题；GSI 用 AOSP UI 才暴露。

方案是 Xposed hook `com.android.server.BatteryService.update(HealthInfo)V`，在 HAL 对象
被存为 `mHealthInfo` 之前改写三个容量字段：满充 ×2、剩余电量 ×2、设计容量设为官方
4700 mAh（从 power_profile 动态读取）。百分比 `level` 与电压保持 HAL 原值。实机验证：
设置页显示 `设计 4700 mAh / 最大 3958 mAh (84%)`，主页 `98% / 3474 mAh`，比例自洽且
保留电池损耗语义。

## 权威依据（原厂固件 A15，只读解包）

- `framework-res.apk` 的 `power_profile.xml`：`battery.capacity=5000`（A15 模板值），
  旧版 A12 按硬件标定为 `4700`。gsi-adapt 把 GSI 改成 4700 方向正确。
  但 power_profile 只用于耗电统计换算，**不决定设置页容量**。
- health HAL（`android.hardware.health@2.0-impl-2.1-qti.so`）直接把 sysfs
  `charge_full` / `charge_full_design` / `voltage_now` 原文上报，**固件内无 ×2 缩放**。
- 原厂 vivo 设置页（`BatteryHealthController` → `BatteryCapacityCalculator`）读
  `/sys/class/fuelsummary/soh|cycle` 并用 cycle→容量查表算健康度，完全不读 `charge_full`。
- 快充功率曲线在 `vendor/firmware/DirectCharger*.bin` + 内核 charger 驱动；温控策略在
  `thermal-engine-v2`。两者都依赖 vendor/内核，**没有能直接迁移到 GSI 的配置**，
  Xposed 也改不了硬件层。本次只修信息显示与耗电统计基准。

## GSI 字段来源（逐字节反编译确认）

| UI 字段 | 来源 | 处理 |
| --- | --- | --- |
| 设计容量 / 最大容量 | sticky `ACTION_BATTERY_CHANGED` 的 `android.os.extra.MAXIMUM_CAPACITY` / `DESIGN_CAPACITY`，由 `BatteryService` 从 `HealthInfo.batteryFullChargeUah` / `batteryFullChargeDesignCapacityUah` 写入 | hook HealthInfo 即全链路生效 |
| 主页剩余 mAh | `BatteryHeaderPreference$Companion.quickUpdateHeaderPreference()` 读 `charge_counter` extra /1000 显示 | 同源于 `batteryChargeCounterUah` |
| 百分比 | `HealthInfo.batteryLevel`，HAL 直读（bq_bms.capacity），Java 层无换算 | 不动 |
| 电压 | `HealthInfo.batteryVoltageMillivolts`，HAL 已报单芯值（~4291 mV） | 不动 |
| batterystats 学习容量 | `IBatteryStats.setBatteryState` ← `batteryFullChargeUah` | 随 full ×2 自动修正 |

## 方案与实现

模块：`modules/xposed/pd2172f-battery/`（libxposed API 102，scope=system，参照
`pd2172f-brightness` 构建）。Hook `BatteryService.update(HealthInfo)V` before：

- `batteryFullChargeUah` ×2 → 当前最大容量（整包尺度）
- `batteryChargeCounterUah` ×2 → 主页剩余电量（与最大同尺度）
- `batteryFullChargeDesignCapacityUah` = 官方 4700 mAh，从
  `PowerProfile(Context).getBatteryCapacity()` 动态读取（RRO 已设为 4700），
  读不到回退常量 4700000 µAh
- `batteryLevel` / `batteryVoltageMillivolts` 不动

幂等：用 WeakHashMap 分别记录每个 HealthInfo 对象上次写入的 full/counter/design 值，
HAL 未刷新字段时跳过，防止重复放大。

效果（实机）：设置页 `设计 4700 mAh / 最大 3958 mAh (84%)`，主页 `98% / 3474 mAh`；
`dumpsys battery` 的 Maximum/Design/Charge counter 均为整包尺度；batterystats 的
`Last learned battery capacity` 已更新，`Estimated` 是历史值，需一次完整充放电收敛。

## 关键坑

1. **ClassLoader**：`HealthInfo` / `PowerProfile` 在 system_server 的 services.jar /
   framework.jar 中，必须用 `param.getClassLoader()` 加载。用模块自身 classloader
   `Class.forName` 会 `ClassNotFoundException`（实测报在 `batteryFullChargeUah`）。
2. **Vector scope**：新装模块的 scope 默认为空，`module.prop` 的 `scope.list=system`
   不被 Vector 读取。必须用 `vector-cli scope set <pkg> system/0` 显式设置，否则
   `onSystemServerStarting` 根本不被调用（无任何 hook 日志）。
3. **PowerProfile 构造**：无参构造 `getBatteryCapacity()` 返回 0.0；必须用
   `PowerProfile(Context)`（从 BatteryService 的 `mContext` 反射取 context）。
   读取失败时回退官方常量，保证设计容量仍为 4700。
4. **只放大 full 不改 counter 会制造新矛盾**：早期版本 full→3958 但 counter 留 1744，
   主页显示 1744/3958≈44%，比原来的 88% 更失真。两者必须同尺度。
   level 98% 是独立 SOC 字段，不随容量变化，原厂 SOC 与库仑计之间本就有口径差
   （放大前 1744/1979≈88% vs SOC 98%），修复保留该差异即可。
5. **电压不 ×2**：调研报告曾建议电压 ×2 修显示，但实测 Java 侧拿到的 4291 mV
   已是单芯正确值（HAL 已处理），×2 会显示 8.58 V，故不采纳。

## 验证

- 构建：APK 结构校验通过（`java_init.list` / `module.prop` / scope=system / dex 仅 3 类无 stub）。
- 实机（安装 + Vector 启用 + scope=system + 重启）：
  - 设置页：设计 4700 mAh / 最大 3958 mAh (84%) / 电压 4.22 V / 温度正常。
  - 主页：98% / 3474 mAh / 正在快速充电。
  - `dumpsys battery`：Maximum 3962000、Design 4700000、Charge counter 3474000、level 98。
  - 连续采样容量稳定不累积（幂等有效），百分比与剩余电量未被破坏。
- Vector 新装模块须手动设 scope 并重启；模块已启用运行中。

## 产物与提交

- 模块：`modules/xposed/pd2172f-battery/`
- 已接入 `dev/build-device.sh`（与亮度模块共用 Xposed 构建 helper）与 `dev/clean.sh`。
- 提交：`0d4335b`（模块实现）、`e6a55ea`（剩余电量同尺度）、
  `cfefb4b`（构建/清理接入）、`965ff1e`（UDFPS 模块命名对齐，前置杂务）。

## 未验证 / 风险

- batterystats `Estimated battery capacity` 仍是历史学习值，需一次完整充放电收敛。
- 快充档位/功率与温控属 vendor 硬件层，本次未改；原厂 UI 已显示"正在快速充电"。
- 未在原厂 ROM 实机核对 settings 页数字；原厂显示语义基于固件代码推断。
