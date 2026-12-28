# PD2172F Shade & Launcher Smoothness Fix（Xposed 模块）

消除 PD2172F 在 GSI 上通知栏 / QS 展开时的每帧 SettingsProvider binder 往返，
并关闭 Launcher 抽屉 / 最近任务的全屏背景模糊，使 120Hz 下这些动画恢复流畅。

## 原理

模块作用域为 `com.android.systemui` 与 `com.android.launcher3`。

### SystemUI：缓存 `statusbar_colored_icons`

crDroid 的 SystemUI 在
`NotificationIconContainer$IconState.initFrom()` / `applyToView()` 中，对每个状态栏
通知图标、每次 pre-draw 都同步读取 `Settings.System "statusbar_colored_icons"`；
`NotificationStackScrollLayout` 展开动画期间约 6.7 次 SettingsProvider binder
往返/帧，在 120Hz 下直接挤爆帧预算。

- `getIntForUser()` 只有 9 条 dex 指令，会被 ART 内联到调用点，直接 hook 无效；
  因此 hook 较大的 `Settings$System.getStringForUser(ContentResolver, String, int)`。
- 仅对 `statusbar_colored_icons` 做 1000ms TTL 的内存缓存，其它 key 原样透传；
  修改该设置后最迟 1 秒生效。

### Launcher：关闭全屏模糊深度

Launcher3 的 `pref_blur_depth`（设置项 "Background blur depth"，默认 30）会为
应用抽屉与最近任务创建全屏模糊表面；在 120Hz 下即使较小的模糊半径也会让
抽屉与上滑动画超出帧预算。

- 模块在 Launcher 进程中 hook `android.app.SharedPreferencesImpl.getInt(String, int)`，
  仅当 key 为 `pref_blur_depth` 时返回 0，不修改用户数据文件；禁用模块即可恢复
  原有设置值。

## 依赖与系统配置

- KernelSU + **zygisksu** + **Vector 2.2+**（libxposed API 102）。
- Vector 作用域：**`com.android.systemui`**、**`com.android.launcher3`**（模块已声明
  为推荐且固定作用域）。
- 全局背景模糊需关闭：`persist.sys.phh.sf.background_blur=disabled`（TrebleApp 的
  Display blur algorithm 选 disabled），使 `mBlurEnabled=false`、
  `settings global disable_window_blurs=1`。SystemUI 通知栏 / QS 的模糊在 120Hz 下
  仍超出帧预算。

## 构建与安装

```sh
modules/xposed/pd2172f/shade/build.sh
# 产物：build/out/modules/xposed/pd2172f-shade-<版本>.apk
adb install -r build/out/modules/xposed/pd2172f-shade-<版本>.apk
```

产物是标准 Xposed 模块 APK（libxposed API 102），用 `adb install` 安装为普通应用，
不是 KernelSU 模块。APK 结构、离线编译方式与 `doze` 模块相同：入口类继承
`XposedModule`，`META-INF/xposed/scope.list` 声明两个作用域，`classes.dex` 只含
hook 类，签名复用 gsi-adapt 的 `~/.config/iqoo-vivo-fastboot/gsi-adapt.p12`。

安装后在 Vector 中启用模块，并确认两个作用域均已勾选：

```sh
/data/adb/modules/zygisk_vector/cli modules enable io.github.<owner>.<project>.xposed.shadefix.<model>
/data/adb/modules/zygisk_vector/cli scope set io.github.<owner>.<project>.xposed.shadefix.<model> com.android.systemui/0
/data/adb/modules/zygisk_vector/cli scope set io.github.<owner>.<project>.xposed.shadefix.<model> com.android.launcher3/0
```

## 验证

1. `adb logcat -s ShadeFix`：SystemUI 启动后出现
   `hooked Settings$System.getStringForUser(statusbar_colored_icons) cache TTL=1000ms`；
   Launcher 启动后出现 `forced Launcher pref_blur_depth=0`。
2. 通知栏 / QS 展开 / 收起动画：`dumpsys gfxinfo com.android.systemui` 帧统计中
   Janky 明显下降；`atrace` 中 SystemUI 主线程不再有每帧多次 `IContentProvider`
   同步调用。
3. 应用抽屉 / 最近任务 / 上滑返回桌面：`dumpsys gfxinfo com.android.launcher3`
   帧统计中 Janky 明显下降，且 SF 中不再出现 Launcher 的全屏模糊层。
4. `settings get system statusbar_colored_icons` 改变后 1 秒内状态栏图标着色仍跟随。

## 回滚

在 Vector 里禁用或卸载模块即可；Launcher 模糊深度会立即恢复为用户设置值，
SystemUI 恢复正常读取 Settings。全局模糊可在 TrebleApp 中重新启用。

## 已知限制

- hook 依赖 `Settings$System.getStringForUser(ContentResolver, String, int)` 与
  `android.app.SharedPreferencesImpl.getInt(String, int)` 的签名；GSI 更新后若签名
  变化需同步调整，失败时记录 `hook failed` 并退回原行为。
- `statusbar_colored_icons` 修改后最多延迟 1 秒生效（TTL 1000ms）。
- 模块固定强制 Launcher `pref_blur_depth=0`，Launcher 设置里的 "Background blur
  depth" 调整不会生效；需要恢复模糊时禁用模块。
- SystemUI 侧缓存只针对 `statusbar_colored_icons` 一个 key，其它 Settings 读取不受影响。
