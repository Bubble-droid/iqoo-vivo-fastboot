# 全局动画流畅度、刷新率与性能优化（含模糊掉帧）

日期：2026-12-28 23:19 ~ 2026-12-29 00:39
状态：已完成并验证；最终方案为禁用全局模糊 + ShadeFix（SystemUI 缓存 `statusbar_colored_icons`、Launcher 强制 `pref_blur_depth=0`）

## 用户报告与升级后的范围

- 原始问题：系统模糊默认启用时，最近应用、应用抽屉、下拉通知与快捷设置掉帧；Treble Settings 禁用模糊后缓解，但通知/快捷设置仍有掉帧感且观感变差。
- 最新要求：把任务提升为**全局性的动画流畅度、界面刷新率等性能提升**；并把 **GPU / 渲染性能提升**、**应用打开动画**、**上滑返回桌面动画** 纳入任务目标与验证范围。
- 目标：
  - 全局 UI 动画流畅（最近任务、应用抽屉、通知栏/QS、设置、桌面、应用打开、上滑返回桌面等）。
  - 刷新率策略正确（当前 120Hz 面板；排查 render rate 范围异常）。
  - 在保持模糊启用的前提下消除/显著缓解掉帧；无解时回退为禁用模糊且动画流畅。
  - 降低无谓的 CPU/GPU/内存/日志/渲染开销（含 HWUI/RenderEngine 后端、GPU 合成、图标重绘/纹理上传、RenderEffect 等），形成可复现、可回滚的配置（优先 overlay / 模块 / PHH 属性）。

## 约束

- 写设备设置、属性、安装模块/APK、重启设备前必须征得用户明确同意。
- 保留既有模块行为：亮度手动锁定、DozeFix、显示颜色、双击亮屏、UDFPS 等。
- 任务产物放 `.agents/works/blur-jank/`；计划与记录完成后归档或清理。
- 不把开发过程/验证记录写进 README。

## 只读排查发现（2026-12-28）

### 设备与显示

- iQOO 9 Pro (PD2172F)，crDroid 13.1 / Android 17 GSI，内核/显示为 vendor 侧高通平台。
- 当前显示模式：`1080x2400 @ 120Hz`（物理面板 1440x3200，`physicalPixelDisplaySizeRatio=0.75`，即已在较低分辨率模式）。
- `wm size=1080x2400`，`wm density=440`（面板物理 dpi 386）。
- 刷新率设置：`min_refresh_rate=60.0`、`peak_refresh_rate=120.00001`；`dumpsys display` 当前 active mode 120Hz、`mActiveRenderFrameRate=120.00001`。
- `mDisplayModeSpecs`：`primary=physical: (60.0 120.00001) render: (60.0 60.0) appRequest=physical: (0.0 120.00001) render: (0.0 120.00001)`。
  - `mVotesByDisplay` 显示 `PRIORITY_DEFAULT_REFRESH_RATE`（display -1）为 RenderVote max 60；display 0 有 `PRIORITY_USER_SETTING_PEAK_RENDER_FRAME_RATE` max 120.00001、`PRIORITY_USER_SETTING_PEAK_REFRESH_RATE` physical max 120.00001、`PRIORITY_USER_SETTING_MIN_RENDER_FRAME_RATE` min 60。
  - 实测（`/sys/class/drm/sde-crtc-0/measured_fps`，需 root 读取）Launcher 应用抽屉连续滑动期间持续约 107-116 fps，说明实际显示/渲染确实达到 120Hz；`render (60,60)` 暂未观察到把实际 UI 帧率限制在 60。
  - 仍需实测 `min_refresh_rate`/`peak_refresh_rate` 强制 120/90/60Hz 对 SystemUI 掉帧的影响。
- `dumpsys SurfaceFlinger` VsyncDispatch：`app workDuration=13.67ms readyDuration=10.33ms`、`sf workDuration=10.33ms`（与 vendor build.prop 的 `debug.sf.high_fps_*` phase offset、`presentationDeadlineNanos=11333333`、`appVsyncOffsetNanos=1000000` 相关）。
- SurfaceFlinger missed：Total/HWC 862、GPU missed 9（采样时）；热状态 0，GPU 约 49°C，CPU 62-68°C。

### 模糊与渲染后端（当前均关闭模糊）

- TrebleApp：`key_display_sf_blur_algorithm=disabled`。
- 属性：`persist.sys.phh.sf.background_blur=disabled`、`ro.surface_flinger.supports_background_blur=0`、`ro.sf.blurs_are_expensive=0`、`ro.launcher.blur.appLaunch=0`、`settings global disable_window_blurs=1`。
- `dumpsys window`：`mBlurEnabled=false`；SurfaceFlinger `RenderEngine chosen blur algorithm: KawaseDualFilterV2`（默认值，属性为空）。
- **Android 17 SurfaceFlinger 实际支持的模糊算法**（从 `/system/bin/surfaceflinger` strings 确认）：
  - 属性名 `debug.renderengine.blur_algorithm`。
  - 可选值字符串：`gaussian`、`gaussian_fp`、`kawase`、`kawase_darkmoon`；枚举含 `Gaussian`、`KawaseDarkmoon`、`KawaseDualFilterV2`、`Kawase`；日志字符串含 `Background Blurs Enabled (Gaussian/Kawase/Kawase Darkmoon/Kawase dual-filtering V2 algorithm)`。
  - **TrebleApp/phh-prop-handler 的 `kawase2` / `kawase2_fix_aliasing` 在 Android 17 已不是有效字符串**；phh 脚本还会执行 `aflags enable/disable com.android.graphics.surfaceflinger.flags.window_blur_kawase2*`，但当前系统 `aflags list` 中不存在这两个 flag（只剩 `window_blur_kawase2_preallocate_buffers` 等只读 flag）。因此启用模糊时应直接测试 Android 17 有效值，并观察 `dumpsys SurfaceFlinger` 的 chosen blur algorithm。
- TrebleApp 模糊合法值：`disabled / gaussian / kawase / kawase2 / kawase2_fix_aliasing`；由 `/system/bin/phh-prop-handler.sh` 处理，启用时设置 `supports_background_blur=1`、`disable_window_blurs=0`、`debug.renderengine.blur_algorithm=<算法>` 并切换 aconfig flags（见上）。
- RenderEngine 后端：`persist.sys.phh.sf.renderengine.backend=skiaglthreaded` → `debug.renderengine.backend=skiaglthreaded`；可选 `skiagl / skiaglthreaded / skiavk / skiavkthreaded`。
- HWUI 后端：TrebleApp `key_display_sf_hwui_backend=skiagl` → `persist.sys.phh.sf.debug.renderengine.backend=skiagl` → `ro.hwui.use_vulkan=0`；可选 `skiagl / skiavk`（需重启应用/系统进程生效）。`dumpsys gfxinfo` 确认 SystemUI `Pipeline=Skia (OpenGL)`。
- `device_config` 当前启用的模糊相关 flag（均显示 `enabled - default read-only system`）：`com.android.systemui.blur_on_more_surfaces`、`notification_shade_blur`、`enable_lockscreen_blur`、`lockscreen_blur_for_notifications`、`glanceable_hub_blurred_background`、`no_shade_blur_on_dream_start`、`com.android.launcher3.app_launch_blur`、`blur_on_more_surfaces`、`blurred_home_animation`、`enable_recents_window_blur`、`enable_widget_picker_blur`、`reduce_workspace_blur_usage` 等；需确认在 `disable_window_blurs=1` 时这些 flag 是否仍带来额外工作。

### 掉帧定位（模糊已禁用状态下仍存在）

- SystemUI 累计 `dumpsys gfxinfo`：约 34% Janky，Slow UI thread 2634、Slow issue draw commands 1759，GPU 90th 7ms / 99th 12ms（GPU 不是瓶颈）。
- 模拟下拉/收起通知栏（`input swipe`，只读测量）：
  - 某次 36 帧：61% Janky，50th 27ms，90th 48ms；另一次 98 帧：28.6% Janky，50th 18ms，90th 36ms。
  - 干净复测（先 collapse，再 swipe 下拉 1.2s 后 collapse）：122 帧，Janky 42 (34.43%)，50th 20ms，90th 36ms，99th 61ms，Missed Vsync 24，Slow UI thread 39，Slow issue draw commands 15，GPU 50th 3ms / 90th 4ms；`measured_fps` 峰值仅约 56 fps，多数窗口 46-55 fps。
  - FrameTracker：`JANK_APPLICATION`，totalDuration ~24-25ms，CUJ `NOTIFICATION_SHADE_EXPAND_COLLAPSE::Collapse`。
  - 逐帧拆解（NotificationShade 88 帧）：
    - `PerformTraversalsStart -> DrawStart`（measure/layout 等）：median 6.17ms，p90 11.99ms，max 20.76ms。
    - `FrameCompleted - Vsync`：median 17.27ms，p90 28.48ms（deadline 约 13.67ms）。
    - GPU 2-4ms，非瓶颈。
  - atrace（view/gfx/sched/freq，SystemUI 主线程 4391 + RenderThread 4807）：
    - 主线程 `traversal` 112 次共 844ms，avg 7.54ms，max 46.61ms；`animation` avg 1.01ms；`draw-VRI[NotificationShade]` avg 1.17ms；`postAndWait` avg 1.08ms，max 9.30ms。
    - 关键：UI 线程 `postAndWait` 会等待 RenderThread 完成当帧 `DrawFrames`；RenderThread 绘制全屏 1080x2400 `NotificationShade` 平均 3.49ms，max 10.01ms；`DrawFrames` max 11.79ms。
    - RenderThread 每帧大量 `VectorDrawable repaint` + `Texture upload`（QS 图标 44x44/66x66/55x55、通知图标等约 20 次/帧，每次 0.1-0.3ms），另有 `alpha caused saveLayer 1080x242`；纹理缓存计数持续增长，说明图标每帧被重新栅格化/上传。
    - 综合：UI 线程 traversal 与 RenderThread draw 基本串行，单帧约 7.5+3.5=11ms，超过 120Hz 的 8.33ms 预算；90Hz 预算 11.11ms 仍临界，60Hz 预算 16.67ms 可容纳。
- 桌面 Launcher（模糊禁用）：干净复测连续抽屉滑动：394 帧，Janky 7 (1.78%)，50th 12ms，90th 14ms，Missed Vsync 0，GPU 50th 7ms / 90th 7ms；`measured_fps` 持续 107-116 fps。说明 120Hz 渲染正常，Launcher 在无模糊时流畅；启用模糊后的 Launcher/最近任务掉帧需在启用模糊后复测。
- **FPS 悬浮窗**：`settings secure show_fps_overlay=1`，`FPSInfoService` 在 SystemUI 进程内创建 135x71 小窗，每 1s 读取 `/sys/class/drm/sde-crtc-0/measured_fps` 并 `TextView.setText`；空闲时 SystemUI 仍有约 2 帧/秒的小窗重绘（120Hz 下被 gfxinfo 计为 janky）。建议测试期间关闭以减少干扰，并确认用户是否日常需要保留。

### 系统负载与配置

- `top`：system_server 约 77% CPU（8 核中约 1 核），logd 约 18.5%，SystemUI 约 3.7%；整体 idle 567-715%，CPU 非饱和但 system_server/logd 偏高（后续空闲采样：system_server 13%、SystemUI 11%、SF 8%、launcher 7.4%、logd 3.2%；logcat 近 800 行中 `LocaleConfig` 575 行）。
- 内存：11.3GB total，MemFree ~119MB 但 MemAvailable ~7.5GB（Cached 7.1GB），swap 已用 ~750MB；`/proc/pressure/{cpu,memory,io}` 全为 0；内存压力不是当前掉帧主因。
- CPU：`walt` governor；小核 0-3 max 1.78GHz，中/大核 4-5 max 2.49GHz，6-7 max 2.99GHz；8 核均在线。SystemUI/launcher 的 `Cpus_allowed_list` 由 vendor vperf 动态调整（观察到 SystemUI 主线程在 0-5 与 0-7 间变化；实测主线程主要跑在 CPU 4/5/6，频率 2.49GHz；core 7 多在 806MHz）。不是被固定限制在小核。
- GPU：Adreno 730，`msm-adreno-tz`，min 220MHz / max 818MHz，采样时 285MHz。
- PHH 性能相关属性：`persist.sys.phh.scroll_boost=true` → `persist.sys.perf.scroll_opt=true`、`persist.sys.perf.scroll_opt.heavy_app=2`、`ro.surface_flinger.uclamp.min=135`。
- vendor build.prop 其它 SF 属性：`debug.sf.hw=0`、`debug.sf.disable_client_composition_cache=1`、`debug.sf.enable_gl_backpressure=1`、`debug.sf.latch_unsignaled=1`、`debug.sf.auto_latch_unsignaled=0`、`debug.sf.enable_hwc_vds=1`、`debug.sf.enable_advanced_sf_phase_offset=1`、`debug.sf.predict_hwc_composition_strategy=0`、`debug.sf.high_fps_late_app_phase_offset_ns=1000000`、`debug.sf.high_fps_late_sf_phase_offset_ns=-2000000`、`debug.sf.high_fps_early_phase_offset_ns=-4000000`、`debug.sf.high_fps_early_gl_phase_offset_ns=-2000000`。
- `/system/build.prop`：`ro.hwui.use_vulkan=0`；`/product/etc/build.prop`：`ro.surface_flinger.supports_background_blur=1`、`ro.sf.blurs_are_expensive=0`、`ro.launcher.blur.appLaunch=0`（当前运行时被 TrebleApp disabled 覆盖）。
- TrebleApp 其它选项：`key_misc_scroll_boost=true`、`key_misc_sf_auto_latch_unsignaled=true`、`key_misc_dynamic_sysbta=true`、`key_misc_traffic_indicator=true`、`key_misc_securize=true`；`key_misc_disable_sf_gl_backpressure=false`、`key_misc_sf_disable_backpressure=false`、`key_misc_lmk_tweaks=false`、`key_misc_dynamic_fps=false`。
- crDroid SystemUI 设置：
  - `qs_panel_style=1`（classic；0=card）
  - `qs_tile_shape=0`
  - `qs_tile_icon_shape=rice_balls`（28 种自定义形状）
  - `qs_tile_animation_style=0`（default）
  - `shade_color_style=2`（tinted；0=Stock Android colors，1=glass/frosted）
  - `qs_dual_shade=1`
  - `qs_tiles_columns=5`、`qs_tiles_rows=5`、`sysui_qs_tiles` 当前 20 个 tile
  - `qs_tile_label_hide=0`、`qs_tile_gradient=0`、`qs_brightness_slider_gradient=0`
  - `ls_media_art_blur_level=200`
  - `show_fps_overlay=1`
  - SystemUI 实现：QS 面板为 Jetpack Compose（`com.android.systemui.qs.panels.ui.compose.infinitegrid.TileKt`）；`qs_panel_style`/`qs_tile_shape`/`qs_tile_icon_shape`/`qs_tile_animation_style` 均在 Compose Tile 路径读取；`shade_color_style` 在 `ShadeColors`、`AxDynamicBarSettings`、`ThemeOverlayController` 读取；`ls_media_art_blur_level` 在 `MediaViewController` 读取。
- 已装模块：`De-bloater`、`fontpatch_2022`、`hma_oss_zygisk`、`hybrid_mount`、`pd2172f_display_color_fix`、`pd2172f_udfps_fix`、`zygisk-sui`、`zygisk_vector`、`zygisksu`。
- Vector 作用域：DozeFix→SystemUI；BrightnessFix/BatteryFix/InxLocker/SFA/corepatch→system；Hail→launcher；qauxv→TIM。SystemUI 仅 DozeFix 挂钩（doze/brightness，非动画路径）。

## 测试记录（2026-12-28）

测量脚本：`.agents/works/blur-jank/tmp/bench/perf.sh`（`drawer / shade-left / shade-right / open / home / recents / scroll / idle`），每轮前重置 `dumpsys gfxinfo <pkg>`，输出帧数、Janky、50/90/95/99th 百分位、Missed Vsync、Slow UI thread、Slow issue draw commands。`shade-left` 为 x=270 下滑，`shade-right` 为 x=810 下滑（双栏下分别对应通知/QS 方向，具体对应关系待截图确认）；`open` 用 `am start -n com.android.settings/.Settings`，`home` 从设置页底部上滑，`recents` 用 `KEYCODE_APP_SWITCH` 后滑动。注意：`show_fps_overlay` 已临时置 0；`stay_on_while_plugged_in` 临时置 15（原值 0）；锁屏状态下结果无效。

### 基线：模糊禁用、原始设置（tinted2 / dual_shade=1 / 20 tiles）

- 初始干净复测（x=540 下滑+收起）：120 帧，Janky 42 (35.00%)，50th 21ms，90th 36ms，95th 40ms，99th 48ms，Missed Vsync 25，Slow UI 41，Slow issue 16；`measured_fps` 峰值约 56–70。
- 确定性 `cmd statusbar expand-settings`：70 帧，Janky 25 (35.71%)，50th 20ms，90th 42ms，Missed Vsync 14，Slow UI 25，Slow issue 14。
- 确定性 `cmd statusbar expand-notifications`：79 帧，Janky 28 (35.44%)，50th 23ms，90th 31ms，Missed Vsync 6，Slow UI 28。
- 分左右滑动（tinted2）：x=270 为 39.29% / 33.33% Janky；x=810 为 51.58% Janky。
- 初步样式测试（x=540，方差大，仅作方向参考）：`shade_color_style=0` 多次 9.86%–25% Janky、50th 7–19ms，优于 tinted2 的 27–35%；`shade_color_style=1` 约 19.7%；`qs_panel_style=0`(card) 43.4%；`qs_tile_icon_shape=circle` 47.2%、`rounded_rect` 31.2%；`qs_tile_label_hide=1` 30.8%。
- Launcher 应用抽屉：394 帧，Janky 7 (1.78%)，50th 12ms，90th 14ms，Missed Vsync 0，GPU 50th 7ms，`measured_fps` 107–116。
- 设置滚动：221 帧，Janky 4 (1.81%)，50th 7ms，90th 10ms。
- 应用打开（Settings）：Launcher 12 帧，Janky 1 (8.33%)，50th 7ms；Settings 23 帧，Janky 3 (13.04%)，50th 6ms，90th 16ms。
- 上滑返回桌面（从 Settings）：Launcher 144 帧，Janky 16 (11.11%)，50th 14ms，90th 25ms，Missed Vsync 1，Slow UI 11，Slow issue 15；SystemUI 18 帧 0%。
- 最近任务：Launcher 41 帧，Janky 1 (2.44%)，50th 8ms，90th 9ms。

### 模糊启用：SF 仍为默认 KawaseDualFilterV2

- 仅运行时置 `persist.sys.phh.sf.background_blur=gaussian` 后 `mBlurEnabled=true`、`supports_background_blur=1`、`disable_window_blurs=0`，但未重启 SF，`dumpsys SurfaceFlinger` 仍显示 `RenderEngine chosen blur algorithm: KawaseDualFilterV2`。
- 通知栏 x=270：122 帧，Janky 36 (29.51%)，50th 20ms，90th 36ms，Missed Vsync 18，Slow UI 34，Slow issue 20。
- QS x=810：104 帧，Janky 51 (49.04%)，50th 29ms，90th 46ms，Missed Vsync 26，Slow UI 50，Slow issue 32。
- Launcher 抽屉：279 帧，Janky 64 (22.94%)，50th 16ms，90th 34ms，Missed Vsync 5，Slow UI 41，Slow issue 60；`measured_fps` 峰值约 80。
- 应用打开：Launcher 13 帧 7.69%；Settings 29 帧 10.34%，50th 5ms，90th 18ms。
- 设置滚动：222 帧 0.90%。
- 上滑返回桌面：Launcher 147 帧 9.52%，50th 16ms，90th 23ms；SystemUI 19 帧 15.79%。

### 模糊算法：Kawase（软重启 SF 后，首次记录，锁屏状态未核验，待复测）

- `setprop ctl.restart surfaceflinger` 会重启 zygote（`onrestart restart --only-if-running zygote`），约数秒后 SF/SystemUI/Launcher 均换新 PID；`dumpsys SurfaceFlinger` 确认 `RenderEngine chosen blur algorithm: Kawase`。首次 Kawase 测量时设备已处于解锁桌面（抽屉能产生帧），但未在每项前检查 `isKeyguardShowing`，且刚重启 load≈6.7，需在解锁确认后复测。
- 抽屉：342 帧 4.09%（50th 11ms，90th 16ms，Slow issue 13）；346 帧 4.62%（50th 9ms，90th 15ms，Slow issue 15）。
- 通知 x=270：78 帧 15.38%（50th 14ms，90th 31ms，99th 89ms）；81 帧 17.28%（50th 12ms，90th 27ms，99th 81ms）。
- QS x=810：134 帧 20.90%（50th 20ms，90th 32ms，99th 69ms）；136 帧 22.79%（50th 19ms，90th 28ms，99th 44ms）。
- 应用打开：Launcher 10/15 帧 20%/13.33%；Settings 15/16 帧 6.67%/6.25%（90th 93/69ms，首帧慢）。
- 上滑返回桌面：Launcher 139 帧 15.83%（50th 16ms，90th 30ms）；133 帧 16.54%（50th 15ms，90th 31ms）；SystemUI 17 帧 17.65%。
- 设置滚动：193 帧 0.52%。
- 最近任务：30 帧 23.33%（50th 17ms，90th 32ms）。

### 模糊算法：Kawase 解锁后复测（2026-12-28 21:52–21:56）

- 首次软重启后未核验锁屏的 Kawase 数据保留在上节，但随后发现设备曾锁屏，第一次 4% 抽屉结果与后续复测差异大，需以解锁复测为准。
- 解锁后第一次复测（load≈2.9，设备已运行一段时间）：
  - 抽屉：292 帧 18.84%（50th 17ms，90th 38ms，Slow issue 55）；278 帧 25.18%（50th 20ms，90th 38ms，Slow issue 70）。
  - 通知 x=270：66 帧 40.91%（50th 21ms，90th 38ms）；77 帧 37.66%（50th 21ms，90th 31ms）。
  - QS x=810：123 帧 30.89%（50th 22ms，90th 40ms）；122 帧 39.34%（50th 23ms，90th 34ms）。
  - 上滑返回桌面：Launcher 144 帧 13.19%（50th 18ms，90th 28ms）；145 帧 8.28%（50th 15ms，90th 18ms）；SystemUI 17 帧 5.88% / 16 帧 31.25%。
  - 应用打开：Launcher 51 帧 1.96%（50th 9ms，99th 97ms）；16 帧 6.25%；Settings 17 帧 11.76%（90th 85ms）；18 帧 11.11%（90th 97ms，首帧慢）。
  - 设置滚动：185 帧 1.08%。
  - 最近任务（打开后滑动）：38 帧 2.63%（50th 5ms，90th 7ms）；29 帧 34.48%（50th 19ms，90th 32ms）。两次差异大，需改进测试。
- 解锁后低负载复测（load≈1.1，`screen_off_timeout=1800000` 防锁屏）：
  - 抽屉：274 帧 25.91%（50th 20ms，90th 38ms，Missed Vsync 10，Slow UI 39，Slow issue 70）；269 帧 26.02%（50th 20ms，90th 38ms，Missed Vsync 9，Slow UI 43，Slow issue 68）；350 帧 6.86%（50th 13ms，90th 23ms，Missed Vsync 1，Slow UI 4，Slow issue 22）。同一算法内波动仍大，需增加重复次数/固定前置状态。
  - 通知 x=270：84 帧 26.19%（50th 22ms，90th 40ms）；97 帧 14.43%（50th 13ms，90th 23ms）。
  - QS x=810：126 帧 30.95%（50th 24ms，90th 40ms，Missed Vsync 22，Slow UI 37，Slow issue 34）；123 帧 35.77%（50th 22ms，90th 36ms，Missed Vsync 21，Slow UI 44，Slow issue 22）。
  - 上滑返回桌面：Launcher 148 帧 9.46%（50th 18ms，90th 22ms）；149 帧 8.05%（50th 14ms，90th 22ms）；SystemUI 17 帧 11.76% / 17 帧 17.65%。
  - 应用打开：Launcher 49 帧 10.20%（50th 13ms，90th 20ms，99th 89ms）；15 帧 13.33%（50th 6ms，90th 12ms）；Settings 17 帧 17.65%（90th 77ms）；17 帧 11.76%（90th 77ms，首帧慢）。
  - 设置滚动：196 帧 1.02%。
  - 最近任务（打开后滑动）：28 帧 28.57%（50th 20ms，90th 32ms）；26 帧 38.46%（50th 25ms，90th 34ms）。
- 结论倾向：Kawase 下 Launcher 抽屉仍 7–26% janky、QS 31–39%、最近任务 29–38%；Gaussian 解锁后抽屉 4–8%、上滑 0.6–1.9%、QS 23–26%，但两组测量条件/负载不同，需在同一脚本、同一时段交叉复测。当前 Kawase 设置尚未恢复。

### 模糊算法：KawaseDarkmoon（软重启 SF，`debug.renderengine.blur_algorithm=kawase_darkmoon`）

- 软重启后自动上滑即可解锁（设备无安全锁屏）；`dumpsys SurfaceFlinger` 确认 `RenderEngine chosen blur algorithm: KawaseDarkmoon`。
- 先做 1 轮抽屉/通知/QS 预热，再测量（load≈5.9，重启后后台任务仍在跑）：
  - 抽屉：308 帧 10.71%（50th 13ms，90th 24ms，Slow issue 32）；326 帧 9.20%（50th 11ms，90th 22ms，Slow issue 28）；306 帧 11.76%（50th 14ms，90th 23ms，Slow issue 33）。
  - 通知 x=270：90 帧 26.67%（50th 17ms，90th 27ms）；88 帧 14.77%（50th 12ms，90th 22ms）。
  - QS x=810：117 帧 32.48%（50th 24ms，90th 36ms，Missed Vsync 20，Slow UI 38，Slow issue 25）；121 帧 37.19%（50th 22ms，90th 40ms，Missed Vsync 22，Slow UI 45，Slow issue 29）。
  - 上滑返回桌面：Launcher 149 帧 4.70%（50th 14ms，90th 16ms）；139 帧 11.51%（50th 16ms，90th 22ms）；SystemUI 17 帧 5.88% / 14 帧 42.86%。
  - 应用打开：Launcher 13 帧 7.69%（50th 6ms，90th 10ms）；Settings 16 帧 18.75%（90th 89ms，首帧慢）。
  - 设置滚动：195 帧 0.51%。
  - 最近任务（打开后滑动）：39 帧 0.00%（50th 5ms，90th 8ms）。
- 小结：Launcher 抽屉/上滑和最近任务表现较好，但 QS 仍 32–37%、通知 15–27%，且重启后负载偏高；需与 Gaussian 在同条件交叉复测。

### 模糊算法：gaussian_fp 与默认回落（软重启 SF）

- 设 `persist.sys.phh.sf.background_blur=gaussian` 后直接 `setprop debug.renderengine.blur_algorithm gaussian_fp`，软重启 SF 后 `dumpsys SurfaceFlinger` 显示 `RenderEngine chosen blur algorithm: KawaseDualFilterV2`，说明 Android 17 SF 不接受 `gaussian_fp`，回落到默认算法。
- 该状态下（等价默认 KawaseDualFilterV2）预热后复测（load≈7.4，但设备已预热）：
  - 抽屉：337 帧 5.93%（50th 11ms，90th 20ms）；338 帧 4.14%（50th 12ms，90th 20ms）。
  - 通知 x=270：73 帧 26.03%（50th 16ms，90th 29ms）；92 帧 23.91%（50th 15ms，90th 31ms）。
  - QS x=810：118 帧 34.75%（50th 21ms，90th 40ms）；121 帧 39.67%（50th 22ms，90th 32ms）。
  - 上滑返回桌面：Launcher 145 帧 9.66%（50th 14ms，90th 21ms）；143 帧 11.89%（50th 18ms，90th 26ms）；SystemUI 17 帧 5.88% / 11.76%。
  - 最近任务（打开后滑动）：39 帧 2.56%（50th 5ms，90th 9ms）。
- 注意：此前 Kawase 低负载抽屉 25–26% 与本次默认算法 4–6% 差距大，但预热后 50th/90th 接近；说明首轮/冷态测量波动很大，后续统一先预热再测，并以 50th/90th 百分位与多轮中位数为主。

### 模糊算法：Gaussian（软重启 SF 后）

- 首次重启后未解锁：抽屉 0 帧、Launcher 上滑 0 帧、Settings 打开出现 200–800ms 异常帧；结合用户提醒与后续 `isKeyguardShowing=true` 确认锁屏干扰，**整组作废**。
- 解锁后复测（load≈7.4）：
  - 抽屉：341 帧 4.11%（50th 10ms，90th 17ms，Slow issue 13）；325 帧 8.00%（50th 12ms，90th 22ms，Slow issue 25）。
  - 通知 x=270：75 帧 16.00%（50th 14ms，90th 32ms，99th 77ms）；84 帧 19.05%（50th 14ms，90th 22ms，99th 40ms）。
  - QS x=810：131 帧 25.95%（50th 17ms，90th 32ms，99th 48ms）；142 帧 23.24%（50th 15ms，90th 25ms，99th 46ms）。
  - 上滑返回桌面：Launcher 161 帧 1.86%（50th 7ms，90th 8ms，99th 26ms）；160 帧 0.62%（50th 7ms，90th 8ms，99th 13ms）；SystemUI 17/16 帧 0%。明显优于 Kawase 首次记录，需复测确认是否与负载/锁屏差异有关。
  - 应用打开：Launcher 12/15 帧 8.33%/0%；Settings 17 帧 5.88%（90th 65/81ms，首帧慢）。
  - 设置滚动：197 帧 0.51%。
  - 最近任务：26 帧 46.15%（50th 21ms，90th 34ms，Slow issue 12）；帧数偏少，测试方法需改进后复测。

### 渲染后端：HWUI Vulkan（`ro.hwui.use_vulkan=1`，Gaussian 模糊，RenderEngine=skiaglthreaded）

- 设 `persist.sys.phh.sf.debug.renderengine.backend=skiavk` 后软重启，`dumpsys gfxinfo` 确认 SystemUI/Launcher/Settings 均为 `Pipeline=Skia (Vulkan)`，`dumpsys SurfaceFlinger` 为 `Gaussian`。
- 预热后测量（load≈7.9）：抽屉 342 帧 3.80%（50th 10ms，90th 14ms）；337 帧 5.04%（50th 10ms，90th 17ms）；但第 3 次异常 229 帧 44.98%（50th 25ms）。
- 通知 x=270：61 帧 47.54%（50th 23ms，90th 40ms）；81 帧 41.98%（50th 23ms，90th 34ms）。
- QS x=810：110 帧 38.18%（50th 21ms，90th 38ms）；107 帧 50.47%（50th 26ms，90th 42ms）。
- 上滑返回桌面：Launcher 140 帧 6.43%（50th 7ms，90th 20ms）；149 帧 6.04%（50th 14ms，90th 19ms）；SystemUI 16 帧 6.25% / 17 帧 5.88%。
- 设置滚动：192 帧 1.56%；最近任务：37 帧 2.70%（50th 10ms，90th 12ms）。
- 静置 15s 后复测（load≈3.1）：抽屉 235 帧 42.55%（50th 23ms，90th 36ms，Slow issue 94）；227 帧 43.61%（50th 24ms，90th 38ms）；通知 73 帧 41.10%（50th 24ms，90th 44ms）；83 帧 37.35%（50th 19ms，90th 34ms）；QS 102 帧 50.00%（50th 28ms，90th 46ms）；112 帧 49.11%（50th 26ms，90th 36ms）。
- 结论：HWUI Vulkan 在 SystemUI/Launcher 上明显更差（抽屉 42–44%、QS 49–50%），应恢复 OpenGL（`skiagl`，`ro.hwui.use_vulkan=0`）。

### RenderEngine 后端：skiavkthreaded（Gaussian，HWUI OpenGL）

- 设 `persist.sys.phh.sf.renderengine.backend=skiavkthreaded` 后软重启；`dumpsys SurfaceFlinger` 显示 `RE Vulkan (Ganesh)`、`Vulkan device initialized: 1`、`chosen blur algorithm: Gaussian`；`ro.hwui.use_vulkan=0`（应用仍 OpenGL）。
- 预热后测量（load≈3.3）：
  - 抽屉：297 帧 12.12%（50th 14ms，90th 24ms）；297 帧 14.14%（50th 14ms，90th 23ms）；235 帧 37.02%（50th 22ms，90th 36ms）。
  - 通知 x=270：88 帧 27.27%（50th 17ms，90th 38ms）；80 帧 48.75%（50th 21ms，90th 34ms）。
  - QS x=810：104 帧 46.15%（50th 23ms，90th 40ms）；127 帧 31.50%（50th 20ms，90th 31ms）。
  - 上滑返回桌面：Launcher 153 帧 5.23%（50th 14ms，90th 17ms）；144 帧 9.03%（50th 15ms，90th 24ms）；SystemUI 17 帧 11.76% / 23.53%。
  - 应用打开：Launcher 13 帧 15.38%；Settings 17 帧 5.88%（90th 85ms）。
  - 设置滚动：193 帧 1.04%；最近任务：38 帧 7.89%（50th 9ms，90th 13ms）。
- 结论：SF Vulkan 后端不如默认 `skiaglthreaded`（抽屉 12–14% vs 4–5%，最近任务 7.9% vs 2.6%），应恢复 `skiaglthreaded`。

### 恢复 HWUI OpenGL 后的 Gaussian 复测（Gaussian + skiagl + skiaglthreaded）

- 软重启后解锁，先预热再测（load≈5.65）：
  - 抽屉：337 帧 4.75%（50th 11ms，90th 20ms）；335 帧 5.07%（50th 12ms，90th 19ms）；345 帧 4.06%（50th 10ms，90th 15ms）。
  - 通知 x=270：81 帧 14.81%（50th 13ms，90th 40ms）；79 帧 22.78%（50th 13ms，90th 29ms）。
  - QS x=810：108 帧 46.30%（50th 26ms，90th 46ms）；122 帧 31.97%（50th 21ms，90th 34ms）。
  - 上滑返回桌面：Launcher 129 帧 17.05%（50th 18ms，90th 30ms）；138 帧 16.67%（50th 7ms，90th 24ms）；SystemUI 15 帧 46.67% / 17 帧 5.88%。
  - 应用打开：Launcher 13 帧 7.69%；Settings 16 帧 6.25%（90th 81ms，首帧慢）。
  - 设置滚动：197 帧 0.51%；最近任务：39 帧 2.56%（50th 5ms，90th 7ms）。

### 样式组合复测（Gaussian + OpenGL）

- `shade_color_style=0` + `rice_balls` + `label_hide=0`：通知 81 帧 12.35%（50th 13ms，90th 27ms）；88 帧 32.95%（50th 22ms，90th 34ms）；QS 108 帧 41.67%（50th 24ms，90th 44ms）；122 帧 33.61%（50th 23ms，90th 34ms）。
- `shade_color_style=0` + `rounded_rect` + `label_hide=0`：QS 121 帧 29.75%（50th 21ms，90th 44ms）；154 帧 25.32%（50th 19ms，90th 32ms）。
- `shade_color_style=0` + `rounded_rect` + `label_hide=1`：QS 102 帧 44.12%（50th 27ms，90th 44ms）；119 帧 36.97%（50th 22ms，90th 38ms）。label_hide=1 无益。
- 已恢复 `shade_color_style=2`、`qs_tile_icon_shape=rice_balls`、`qs_tile_label_hide=0`。

### 刷新率/显示模式限制（重要发现）

- `dumpsys display`：`mModeSwitchingType=SWITCHING_TYPE_WITHIN_GROUPS`、`allowGroupSwitching=false`；`dumpsys SurfaceFlinger` 显示每个分辨率/刷新率 mode 都在**独立 group**（1080x2400@120 group=0、@90 group=12、@60 group=269/1038/15 等，互不相同）。
- 因此 `min_refresh_rate`/`peak_refresh_rate` 虽改变 `mDisplayModeSpecs`（例如 60..60、baseModeId=6），但 `mActiveModeId` 始终为 1、`RenderEngine`/SF `activeMode` 始终 120Hz、`renderRate=120.00 Hz`，实际无法切到 90/60Hz。
- 用 `cmd display set-user-preferred-display-mode 1080 2400 60/90 0 false` 同样无法切换 activeMode；已用 `su -c "cmd display clear-user-preferred-display-mode 0"` 清空，`get-user-preferred-display-mode` 恢复 `null`，`userPreferredModeId=-1`。
- 结论：当前 vendor 显示模式分组导致 120Hz 是唯一实际可用刷新率；之前刷新率测试组无效的原因即在此。后续要么接受 120Hz 下优化 UI 帧时间，要么研究强制切 60/90Hz 的 vendor/框架手段（风险较高）。

### 运行时样式/刷新率测试（Gaussian 模糊启用、已解锁）

- `qs_dual_shade=1`、tinted2（当前）：通知 72 帧 34.72%（50th 20ms，90th 32ms）；QS 128 帧 29.69%（50th 22ms，90th 34ms）。
- `qs_dual_shade=0`：通知 107 帧 39.25%；QS 82 帧 42.68%。更差，保持双栏。
- `shade_color_style=0`：通知 84 帧 17.86%（50th 14ms，90th 46ms）；QS 190 帧 21.05%（50th 20ms，90th 36ms）。
- `shade_color_style=1`：通知 92 帧 17.39%（50th 15ms，90th 26ms）；QS 191 帧 22.51%（50th 22ms，90th 34ms）。
- 仅保留 6 个 QS tile（`sysui_qs_tiles` 临时缩短）：通知 70 帧 40.00%；QS 175 帧 30.29%；tile 数减少未见改善（反而更差，受负载波动影响）。
- 6 tile + `shade_color_style=0`：QS 130 帧 21.54%。
- 刷新率测试（`min_refresh_rate`/`peak_refresh_rate` 120/120、90/90、60/60）：结果异常，`dumpsys display` 始终显示 `mActiveModeId=1`、`mActiveRenderFrameRate=120.00001`，且同时段后台负载升高（抽屉 Janky 30% vs 之前 4–8%），**本组无效**；需先确认设置是否生效、控制后台负载后重测。
- 当前所有运行时设置已恢复原值：`shade_color_style=2`、`qs_dual_shade=1`、`sysui_qs_tiles` 原始 20 项、`min_refresh_rate=60.0`、`peak_refresh_rate=120.00001`；`show_fps_overlay=0` 仍为测试临时值。

### atrace 对比：Gaussian 模糊开启 vs 禁用（QS 展开，SystemUI/Launcher/SF 关键切片）

- 采样方式：`atrace -t 4 -b 32768 -z gfx view sched freq`，`cmd statusbar collapse; HOME; sleep 1.5` 后开始，0.6s 后 `input swipe 810 20 810 2000 250`（右侧 QS 下拉），1.1s 后 collapse。
- **模糊开启（Gaussian + skiaglthreaded + HWUI OpenGL）**：
  - SystemUI 主线程：`traversal` n=119 avg 9.77ms max 45.19ms；`draw-VRI[NotificationShade]` n=96 avg 5.21ms max 20.71ms；`postAndWait` n=101 avg 4.22ms max 20.52ms；`animation` n=117 avg 1.42ms；`Record View#draw()` n=101 avg 1.17ms；`draw-VRI[StatusBar]` n=6 avg 8.54ms。
  - SystemUI RenderThread：`dequeueBuffer` n=88 avg 7.07ms max 21.29ms；`waitForBufferRelease` n=62 avg 9.97ms max 21.19ms；`Drawing 1080x2400` n=80 avg 5.24ms max 20.25ms；`flush commands` n=87 avg 1.83ms；`eglSwapBuffersWithDamageKHR` n=88 avg 1.43ms；`DrawFrames` 单帧 20–33ms。
  - SurfaceFlinger：`present` n=85 avg 9.56ms max 14.39ms；`finishFrame` n=96 avg 5.95ms；`composeSurfaces` n=96 avg 5.40ms；`REThreaded::drawLayers` n=102 avg 5.81ms max 10.55ms；`prepareFrame` n=96 avg 2.04ms；`HwcValidateDisplay` n=92 avg 1.84ms。
  - 结论：模糊主要把 SF 单帧 `present` 从 2.63ms 推到 9.56ms（其中 `REThreaded::drawLayers` 5.81ms），并造成 RenderThread `dequeueBuffer`/`waitForBufferRelease` 等待 7–10ms（GPU 背压），进而拖慢应用侧帧提交；SystemUI 主线程本身 `traversal` 也从 6.74ms 升到 9.77ms（`postAndWait` 4.22ms 是等 RT/GPU 同步）。
- **模糊禁用（同一后端/HWUI OpenGL）**：
  - SystemUI 主线程：`traversal` n=167 avg 6.74ms max 37.25ms；`draw-VRI[NotificationShade]` n=144 avg 1.90ms max 18.92ms；`Record View#draw()` n=150 avg 1.03ms max 18.61ms；`animation` n=168 avg 1.09ms max 8.74ms；`postAndWait` n=150 avg 1.00ms max 22.71ms；`measure` n=14 avg 1.51ms max 14.31ms（仅布局变化帧）；`layout` n=14 avg 0.16ms；`draw-VRI[StatusBar]` n=7 avg 5.42ms max 23.23ms。
  - RenderThread：`Drawing 1080x2400` n=122 avg 4.19ms max 10.96ms；`flush commands` n=130 avg 1.47ms；`eglSwapBuffersWithDamageKHR` n=131 avg 1.16ms；`DrawFrames` 典型 10–18ms。
  - SurfaceFlinger：`present` n=141 avg 2.63ms max 5.23ms；`finishFrame` n=141 avg 2.20ms；`prepareFrame` n=141 avg 2.20ms；`HwcPresentOrValidateDisplay` n=141 avg 2.11ms；`updateLayerSnapshots` n=139 avg 0.99ms。
  - 结论：禁用模糊后 SF 压力大幅下降、Launcher 抽屉仅 1% Janky，但 **QS 仍 25–34% Janky**：主因在 SystemUI 自身（`traversal` avg 6.74ms + RT `Drawing` 4.19ms ≈ 11ms，超过 120Hz 8.33ms 预算；`animation` 1.09ms、`draw-VRI[NotificationShade]` 1.90ms、`postAndWait` 1.0ms 占大头；`measure` 在布局帧单次可达 14ms）。需要继续拆解 SystemUI QS 动画/绘制开销，或确认是否只能通过降低 SystemUI 负载/刷新率策略解决。

### QS 掉帧根因定位（2026-12-28，模糊禁用）

- **FrameTimeline（`dumpsys gfxinfo com.android.systemui framestats`，NotificationShade 119 帧）**：
  - `trav->draw`（PerformTraversalsStart→DrawStart）中位 5.27ms、p90 8.40ms、max 19.19ms，是单帧最大段；`draw->syncq` 0.69ms，`issue->swap` 2.41ms，`swap->done` 3.37ms；`vsync->done` 中位 18.63ms，超过 120Hz 8.33ms 预算。
  - atrace 同期：`traversal` n=167 avg 6.74ms max 37.25ms，其中 on-CPU 约 43%、off-CPU 约 57%（667ms/1166ms）；off-CPU 中约 514ms（约 3.06ms/帧）是等 system_server binder 线程（`binder:26270_19`/`_C`/`_17`）唤醒，共约 1099 次唤醒 / 168 帧 ≈ 6.5 次同步 binder 往返/帧，单次约 0.45ms。
- **binder_driver + aidl 追踪**（`atrace -z binder_driver aidl view gfx`，QS 下拉 163 帧）：
  - SystemUI 主线程 → system_server（pid 26270）共 1096 次 `code=0x15 flags=0x10` 同步调用；对应 system_server 侧 `AIDL::java::android.content.IContentProvider::#21::server` 约 1105 次（0.31ms/次），即每帧约 6.7 次 SettingsProvider（system_server 进程内）同步 `call`。
- **simpleperf Java 调用栈（`simpleperf record -p 26639 -f 1000 -g`，QS 下拉 3s）**：
  - `ViewRootImpl.performTraversals` → `ViewTreeObserver.dispatchOnPreDraw`（47.99%）→ `NotificationStackScrollLayout$1.onPreDraw` → `applyCurrentState` → `NotificationShelf$ShelfState.applyToView` → `NotificationShelf.updateAppearance`（60.51%）→ `NotificationIconContainer.resetViewStates` → `IconState.initFrom`（48.54%，其中 95.6% 是 `Settings$System.getStringForUser`→`ContentProviderProxy.call`）与 `IconState.applyToView`（38.09%，其中 97.05% 同样是 Settings 读取）。
  - 反汇编确认 crDroid 修改的 `NotificationIconContainer$IconState`：
    - `initFrom(View)`：先 `super.initFrom(view)`，随后对每个 `StatusBarIconView` 无条件 `Settings.System.getIntForUser(resolver, "statusbar_colored_icons", 0, USER_CURRENT)`，结果和 `icon.pkg.contains("systemui")` 均被丢弃（死代码）。
    - `applyToView(View)`：在每帧应用图标状态时同样对每个图标调用 `getIntForUser(..., "statusbar_colored_icons", 0, USER_CURRENT)`，用于判断是否对 SystemUI 图标做颜色覆盖。
  - 结论：**QS/通知栏掉帧的主因是 crDroid SystemUI 在每次 pre-draw 对每个状态栏通知图标同步读 SettingsProvider，约 6.7 次 binder 往返/帧（约 3ms 阻塞）**；模糊禁用时已足够让 120Hz 帧超时。该问题同时影响通知栏与 QS 展开/收起动画。
  - 修复方向：用 Xposed/Vector 模块在 `com.android.systemui` 作用域内缓存 `statusbar_colored_icons`（或 hook `NotificationIconContainer$IconState`）以消除每帧 binder 读取；保留模糊与否需在修复后重新对比。

### 其他只读检查（2026-12-28）

- CPU governor=walt，小核 4×614MHz–1.78GHz、大核 3×633MHz–2.49GHz、超大核 806MHz–2.99GHz；负载低时 0.78；GPU 频率 sysfs 未直接读到；`top` 见 `sui_supervisor`、`crtc_event:161`、`surfaceflinger`、`gms`、`system_server` 等少量后台 CPU，但 `loadavg` 可降至 <1，非 QS 掉帧主因。
- `aflags` 的 `com.android.systemui.qs_tiles_reveal_animation` 等为只读，无法本地覆盖。
- `device_config` systemui 中 `notification_shade_blur=true` 等 flag 无法通过 `device_config put` 覆盖（allowlist 拒绝）。
- 设备已安装 Vector 2.2（API 102，8 个模块启用），现有 Xposed 模块：brightness、battery、doze；`settings get system statusbar_colored_icons=0`。

## TODO

- [x] 只读提取 TrebleApp 模糊/渲染后端选项及对应属性。
- [x] 只读采集当前禁用模糊状态的帧统计、atrace、CPU/GPU/内存状态。
- [x] 只读分析 crDroid SystemUI 样式/QS 配置与 RenderEffect、模糊相关资源，确认 Compose QS 路径与可调项。
- [x] 只读分析刷新率 render 范围 60..60 的来源与影响，确认实际 UI 动画可达 ~115fps。
- [x] 只读分析 system_server/logd/内存压力/后台进程：当前非主要瓶颈。
- [x] 已获用户授权全部设备写入测试（含必要时重启/SF 重启）；`show_fps_overlay` 测试期间临时关闭、测完恢复为 1。
- [x] 首次样式测试（需复测确认）：`shade_color_style=0`（Stock colors）多次 10–25% janky、50th 7–19ms，明显优于当前 `shade_color_style=2`（tinted，27–35% janky、50th 18–22ms）；`qs_panel_style=0`（card）更差（43%）；`qs_tile_icon_shape=circle` 更差（47%），`rounded_rect` 略好（31%）；`qs_tile_label_hide=1` 略好（31%）。
  - 注意：`qs_dual_shade=1` 下 `input swipe` x=540 落在双栏分界，可能左右栏目标不一致造成方差；后续改用 `cmd statusbar expand-settings` / `expand-notifications` 或固定 x 坐标做确定性测试。
- [x] 征得用户同意后逐项测试（每项先记录原值，测试后恢复）：
  - [x] 关闭 `show_fps_overlay` 做纯净测量（已临时关闭，结束恢复为 1）。
  - [x] crDroid 样式选项初步测试：`shade_color_style=0/1` 明显优于 tinted2；`qs_dual_shade=0` 更差；减少 tile 数无改善；`qs_panel_style=0`/`circle` 更差（需在控制负载后复测确认）。
  - [x] 刷新率策略：确认所有显示模式分属不同 HWC group，`min_refresh_rate`/`peak_refresh_rate` 与 `cmd display set-user-preferred-display-mode` 均无法切换 120/90/60，120Hz 是唯一实际可用刷新率；已清空 `userPreferredModeId`。
  - [x] 确认模糊可运行时启用（`setprop persist.sys.phh.sf.background_blur` 触发 phh 脚本立即改 `mBlurEnabled`），但 `debug.renderengine.blur_algorithm` 需重启 SF/zygote 才生效；已测默认 KawaseDualFilterV2、Kawase、Gaussian（Kawase/Gaussian 需解锁确认后复测）。
  - [x] 继续测试模糊算法：`gaussian_fp`、`kawase_darkmoon`、`kawase2`（Android 17 是否回落默认）；已确认 `gaussian_fp` 回落 `KawaseDualFilterV2`，`kawase2`/`kawase2_fix_aliasing` 已失效；Gaussian/OpenGL 综合最优。
  - [x] RenderEngine 后端：`skiavkthreaded` 明显更差，已恢复 `skiaglthreaded`。
  - [x] HWUI 后端：`ro.hwui.use_vulkan=1` 明显更差，已恢复 OpenGL（0）。
  - [x] vendor SF 调优项：已分析原厂 `/vendor/build.prop`、`advanced_sf_offsets.xml`、`perfboostsconfig.xml`、`SilkyScrollsFeature.xml`、`vperfmaps.xml`、`init.qti.kernel.rc` 与 TrebleApp/`phh-prop-handler.sh`；现有原厂相位/scroll_boost 配置保留，未发现需额外覆盖的 SF 属性。
  - [x] GPU/渲染性能：已检查 GPU/CPU/内存/后台进程与 atrace/framestats/simpleperf；主因是 SF 模糊合成与 SystemUI 每帧 SettingsProvider binder，已分别通过禁用全局模糊与 ShadeFix 缓存解决。
  - [x] 动画验证：最近任务、应用抽屉、通知栏/QS（左栏与右栏）、设置滚动、应用打开动画、上滑返回桌面动画均已在最终配置下多轮测量（`perf.sh` 与 recents 手势脚本，测量前检查 `isKeyguardShowing`）。
  - [ ] 运行时线程调度测试（可选，未执行）：临时用 `taskset` 把 SystemUI 主线程/RenderThread 放到不同大核观察效果（vendor vperf 可能动态覆盖，需评估是否可持久化）。
- [x] 每次重启/软重启后等待用户解锁并确认 `isKeyguardShowing=false` 再测；结束已恢复 `show_fps_overlay=1`、`stay_on_while_plugged_in=0`、`screen_off_timeout=30000`、`persist.sys.phh.sf.background_blur=disabled` 等原始值。
- [x] 分析 `me.phh.treble.app` 预设设置（`shared_prefs` 当前值）、`phh-prop-handler.sh` 属性处理逻辑与原厂固件（vendor build.prop / SF / vperf / display 配置），确认可复用的模糊、SF backpressure/latch、scroll_boost、phase offset、GPU/CPU 调度优化项，避免重复造轮子。
- [x] 根据结果选择“禁用全局模糊 + ShadeFix（SystemUI 缓存 + Launcher 强制 `pref_blur_depth=0`）”，已整理模块与文档（`modules/xposed/pd2172f/shade/`、`modules/README.md`、根 README）。
- [x] 验证最近任务、应用抽屉、通知栏/QS、设置、应用打开、上滑返回桌面等动画与刷新率；最终配置全链路测量已完成。

### ShadeFix 模块试验与设备断连（2026-12-28 晚）

- 根因修复尝试：新增 `modules/xposed/pd2172f/shade`（`ShadeFix`，Vector/libxposed 102，作用域 `com.android.systemui`），目标是缓存 `Settings.System.getStringForUser("statusbar_colored_icons")`，消除 crDroid `NotificationIconContainer$IconState` 每帧每图标读 SettingsProvider。
  - **第一版**：hook `Settings$System.getIntForUser(ContentResolver, String, int, int)`，TTL 1s。安装并在软重启 SF 后，atrace `binder_driver aidl view gfx` 仍记录 SystemUI→system_server `code=0x15` 588 次/1.19s（约 494 次/s，与修复前 1108 次/1.91s ≈ 580 次/s 同量级），`IContentProvider::#21::server` 584 次，确认未拦截。
  - 原因：`getIntForUser` 仅 9 条 dex 指令，ART 会内联到 `IconState.initFrom`/`applyToView`；simpleperf 栈也只显示 `Settings$System.getStringForUser` 而非 `getIntForUser`。
  - **第二版**：改为 hook `Settings$System.getStringForUser(ContentResolver, String, int)`（98 条指令，未被内联），同时实现 `onPackageLoaded` 与 `onPackageReady` 双入口并加 `android.util.Log` 调试输出。`adb install -r` 成功，但随后无线 adb 断开，软重启与验证未执行；模块当前状态（设备上）为已安装第二版但 SystemUI 进程可能仍跑第一版。
  - 发现 Vector 的 `Log.muted` 会静默模块 `log()` 的 INFO 级日志（`Log.println` 对 priority < ERROR 直接 return），这解释了此前 `logcat -s ShadeFix`/`DozeFix` 看不到输出；后续模块日志若需可观测，用 ERROR 级或直接 `android.util.Log`（仅调试用）。
- 性能观察（第一版未生效时，模糊禁用 + ShadeFix 安装后）：`shade-right` Janky 18.57%/15.33%（50th 15/13ms，90th 26/23ms）；`shade-cmd` 20.93%/25.00%（50th 14/16ms，90th 24/24ms），较此前 25–34% 略低但波动范围内，不能归因于模块。
- 设备当前无线 adb 断开（`adb devices` 无设备、mDNS 无服务）；需恢复连接后再继续软重启、验证 hook 与测量。
- 已从 GitHub 拉取上游 `phhusson/device_phh_treble/phh-prop-handler.sh` 至 `.agents/works/blur-jank/tmp/reference/phh-prop-handler.sh`，待对照 TrebleApp 预设与原厂固件分析可复用优化项。

### ShadeFix 第二版验证与修复后测量（2026-12-28 22:38–22:45，模糊禁用）

- 软重启 SF 后新启动的 SystemUI（pid 15983）未被 Vector 注入（`/proc/15983/maps` 无 `zygisk-module`，Vector 日志无该 pid 的模块加载记录），因此第二版 hook 未加载。原因推测为软重启后 zygote64 刚启动、SystemUI 早于 Vector 模块加载完成；手动 `kill $(pidof com.android.systemui)` 让 system_server 重启 SystemUI 后（新 pid 23004）Vector 正常加载 DozeFix 与 ShadeFix。
- logcat 确认回调与 hook：
  - `I ShadeFix: package ready/loaded: com.android.systemui loader=dalvik.system.PathClassLoader[.../SystemUI.apk...]`
  - `I ShadeFix: hooked Settings$System.getStringForUser(statusbar_colored_icons) cache TTL=1000ms`
- binder 追踪（`atrace -z -t 3 -b 65536 binder_driver aidl`，QS 展开/收起）：
  - 修复前：`code=0x15` 543 次 / 1.09s（约 769/s），`IContentProvider::#21::server` 540 次。
  - 修复后：`code=0x15` 18 次 / 1.65s（约 11/s），`IContentProvider::#21::server` 15 次；每帧约 6.7 次 SettingsProvider binder 已消除。
- 修复后测量（模糊禁用，ShadeFix 生效，先预热 shade-right/shade-cmd 各 1 轮）：
  - `shade-right` x3：149 帧 9.40%（50th 11ms，90th 20ms，Slow UI 9，Slow issue 7）；149 帧 6.71%（50th 10ms，90th 15ms，Slow UI 8，Slow issue 5）；152 帧 9.21%（50th 11ms，90th 19ms，Slow UI 11，Slow issue 9）。
  - `shade-cmd` x3：127 帧 11.02%（50th 11ms，90th 17ms，Slow UI 9，Slow issue 9）；125 帧 11.20%（50th 10ms，90th 19ms，Slow UI 8，Slow issue 11）；124 帧 12.10%（50th 10ms，90th 20ms，Slow UI 8，Slow issue 11）。
  - 对比修复前模糊禁用：shade-right 25–34% Janky（50th 18–20ms，90th 31–36ms），shade-cmd 20.93–35.71%；修复后通知/QS 明显改善，剩余约 7–12% 为其它 UI/绘制开销。

### ShadeFix 生效后模糊启用（Gaussian + skiaglthreaded + OpenGL，2026-12-28 22:42–22:47）

- 配置：`persist.sys.phh.sf.background_blur=gaussian`（触发 phh 脚本，`disable_window_blurs=0`、`supports_background_blur=1`）、`debug.renderengine.blur_algorithm=gaussian`、`persist.sys.phh.sf.renderengine.backend=skiaglthreaded`、`ro.hwui.use_vulkan=0`、`RenderEngine chosen blur algorithm: Gaussian`；软重启 SF 后 Vector 首次启动 SystemUI（pid 24428）未触发模块生命周期回调（无 ShadeFix hook，binder `code=0x15` 仍约 1482/s），手动 `kill` 重启 SystemUI（pid 29221）后 logcat 确认 `hooked Settings$System.getStringForUser(statusbar_colored_icons)`。**结论：软重启 SF 后需再重启一次 SystemUI 以确保 Vector 模块加载并收到 package 回调。**
- 预热 shade-right / shade-cmd 各 1 轮后测量：
  - `shade-right` x3：116 帧 39.66%（50th 24ms，90th 36ms，Slow UI 40，Slow issue 43）；142 帧 13.38%（50th 14ms，90th 27ms，Slow UI 13，Slow issue 14）；116 帧 38.79%（50th 22ms，90th 38ms，Slow UI 38，Slow issue 39）。
  - `shade-cmd` x3：119 帧 20.17%（50th 14ms，90th 23ms，Slow UI 16，Slow issue 16）；95 帧 47.37%（50th 24ms，90th 38ms，Slow UI 34，Slow issue 38）；115 帧 19.13%（50th 14ms，90th 25ms，Slow UI 13，Slow issue 16）。
- 对比：
  - 模糊禁用 + ShadeFix：shade-right 6.71–9.40%、shade-cmd 11.02–12.10%，50th 10–11ms。
  - 模糊启用（Gaussian）+ ShadeFix：shade-right 13.38–39.66%、shade-cmd 19.13–47.37%，50th 14–24ms，波动大且明显差于禁用模糊。
- 当前方向：ShadeFix 已解决 SettingsProvider binder 根因，但模糊本身仍使 SF/GPU 超 120Hz 帧预算；继续分析 TrebleApp/phh 脚本与原厂 SF 调优属性，看能否在不明显牺牲流畅度的前提下保留模糊，否则按用户优先级回退为禁用模糊。

### 模糊半径与 Launcher 抽屉模糊测试（2026-12-28 22:46–22:58）

- 目标：验证能否通过缩小模糊半径或关闭 Launcher 抽屉/最近任务模糊，在保留模糊的同时恢复 120Hz 流畅度。
- 尝试通过 RRO 覆盖 SystemUI `dimen/max_shade_window_blur_radius`：`adb install` 因证书不同且缺少 `android:targetName` 被 PackageManager 拒绝（`INSTALL_FAILED_INTERNAL_ERROR: ... signed with different certificates, and the overlay lacks <overlay android:targetName>`）；改为在 ShadeFix 测试版中 hook `BlurUtils.applyBlur(ViewRootImpl, int, float)` 截断 radius 参数（`blurRadiusOfRatio` 被 ART 内联，直接 hook 无效；`applyBlur` 180 条指令未被内联，hook 生效，SF dump 显示 `backgroundBlurRadius=28/48/64/1`）。
- SystemUI 模糊（Gaussian + skiaglthreaded + OpenGL + ShadeFix，预热后多轮）：
  - radius=1px：`shade-cmd` 13.11–16.81%、`shade-right` 10.96–12.59%。
  - radius=28px：`shade-cmd` 11.38–18.49%、`shade-right` 10.56–18.12%。
  - radius=48px：`shade-cmd` 12.80–15.83%、`shade-right` 10.74–12.08%。
  - radius=64px：`shade-cmd` 14.01–25.23%、`shade-right` 13.29–18.90%。
  - radius=94px（原值，ShadeFix 生效前测）：`shade-cmd` 19.13–47.37%、`shade-right` 13.38–39.66%。
  - 结论：半径越大 SF Gaussian 开销越高；48px 是当前测得兼顾视觉与流畅的拐点（再降到 1px 无额外收益），64px 起明显变差。
- Launcher 抽屉模糊：`pref_blur_depth` 默认 30，对应 Launcher 窗口 `backgroundBlurRadius=30`；SystemUI 的 `BlurUtils` hook 不影响 Launcher 进程。
  - `pref_blur_depth=30`（原值）：抽屉 34.17–39.24% Janky（50th 22–24ms，90th 34–38ms），与模糊禁用时 0.79–1.86% 差距极大。
  - `pref_blur_depth=10`：`backgroundBlurRadius=10`，抽屉仍 32.50–34.85%（50th 22–23ms，90th 36–38ms）。
  - `pref_blur_depth=0`：抽屉 1.86–3.84%（50th 12–13ms，90th 15–16ms），与模糊禁用相当。
  - 结论：Launcher 全屏模糊只要启用（即使半径 10px）就会让抽屉动画每帧多约 10ms，无法在 120Hz 下流畅；必须将 Launcher 抽屉/最近任务模糊关闭（`pref_blur_depth=0`），同时 SystemUI 通知栏/QS 保留半径 48px 模糊。
- 最终方向（用户已确认）：通知栏/QS 保留模糊（ShadeFix 限制 `BlurUtils.applyBlur` 半径 48px + Settings 缓存），Launcher 抽屉/最近任务关闭模糊（模块在 `com.android.launcher3` 作用域强制 `pref_blur_depth=0`），其余保持 Gaussian + OpenGL + skiaglthreaded。
- 设备期间进入安全锁屏（`KeyguardStateController mSecure=true`，primary bouncer）；已请用户解锁，后续遇锁屏立即停止并通知用户，不做无效尝试。

### 最终方案验证（2026-12-28 23:05–23:25）

- **方案修正**：此前 22:58 记录的“保留通知栏/QS 48px 模糊 + Launcher 关闭模糊”在用户解锁后完成全链路复测，结果不达标：
  - Gaussian + ShadeFix + 48px + Launcher `pref_blur_depth=0`：`shade-left` 10.32%（预热）/ 18.57% / 19.86% / 22.30%（50th 14–15ms，90th 32–36ms），`shade-right` 13.33%（预热，50th 14ms，90th 22ms）；相比完全禁用模糊时 `shade-left` 3.59–4.29% 明显更差。
  - 切换为全局模糊禁用（`persist.sys.phh.sf.background_blur=disabled`，`disable_window_blurs=1`，`supports_background_blur=0`）并保留 ShadeFix 后：`shade-left` 3.59–5.45%，`shade-right` 7.84–10.00%，`shade-cmd` 11.02%+，达到可接受水平。因此最终选择 **全局模糊禁用 + ShadeFix**（同时恢复设备原始模糊配置），不保留通知栏/QS 模糊。
- **Launcher 模糊仍需单独关闭**：全局模糊禁用时，Launcher 自己的 `pref_blur_depth=30` 仍会创建 Launcher 模糊层：
  - `pref_blur_depth=30` 时 `home`（上滑返回桌面）11.49% Janky（148 帧，50th 14ms，90th 20ms）。
  - `pref_blur_depth=0` 时 `home` 1.86% / 5.13%（以及后续 0.63–5.73%），`drawer` 1.33–3.84%。
  - 结论：即使全局模糊禁用，也必须在 Launcher 进程强制 `pref_blur_depth=0`。
- **最终 ShadeFix 模块**（`modules/xposed/pd2172f/shade/`）：
  - SystemUI 作用域：hook `Settings$System.getStringForUser(ContentResolver, String, int)`，仅缓存 `statusbar_colored_icons`，TTL 1000ms。
  - Launcher 作用域：hook `android.app.SharedPreferencesImpl.getInt(String, int)`，key 为 `pref_blur_depth` 时返回 0，不改用户数据文件。
  - 推荐作用域同时声明 `com.android.systemui`、`com.android.launcher3`。
  - 构建产物 `build/out/modules/xposed/pd2172f-shade-0.1.0.apk`；`adb install -r` 安装成功，Vector 中模块已启用，作用域已添加 `com.android.systemui/0` 与 `com.android.launcher3/0`。
  - Launcher 原始 `pref_blur_depth=30` 已恢复到 `/data/data/com.android.launcher3/shared_prefs/com.android.launcher3.prefs.xml`；重启 Launcher 后 logcat 出现 `I ShadeFix: ... forced Launcher pref_blur_depth=0`，抽屉 0.83%（360 帧，50th 12ms，90th 13ms）、上滑 0.62%（160 帧，50th 7ms，90th 8ms），确认模块强制生效。
- **最终配置全链路测量**（设备最终状态：`background_blur=disabled`、`disable_window_blurs=1`、`supports_background_blur=0`、`debug.renderengine.blur_algorithm=`、`debug.renderengine.backend=skiaglthreaded`、`ro.hwui.use_vulkan=0`；ShadeFix 生效；Launcher 文件值 30 但运行时强制 0；每项先预热 1 轮再测 3 轮）：
  - `drawer`：1.36%（预热）/ 1.34% / 1.61% / 1.33%（369–376 帧，50th 12–13ms，90th 15–16ms，Missed Vsync 0）。
  - `shade-left`：4.19%（预热）/ 3.59% / 4.29% / 3.61%（163–167 帧，50th 9–10ms，90th 12–14ms）。
  - `shade-right`：8.50%（预热）/ 9.27% / 6.00% / 7.33%（150–153 帧，50th 11ms，90th 14–20ms）。
  - `shade-cmd`：12.80%（预热）/ 12.20% / 9.52% / 11.38%（123–126 帧，50th 10–11ms，90th 16–21ms）。
  - `open`：Launcher 0.00%（预热 15.38%，2/13 帧，小样本）；Settings 5.88–14.29%（14–17 帧，1–2 帧首帧冷启动 jank，90th 61–85ms）。
  - `home`（上滑返回桌面）：Launcher 0.63%（预热）/ 1.26% / 1.24% / 5.73%（157–161 帧；前两轮 50th 7ms、90th 8–9ms，第三轮 50th 15ms 为波动）；SystemUI 0% / 5.56% / 5.88% / 17.65%（17–18 帧小样本，0–3 帧）。
  - `recents`（启动 Settings → APP_SWITCH → 手势上滑/下拉）：3.01% / 2.29% / 2.29%（131–133 帧，50th 6–7ms，90th 9–10ms）。
  - `scroll`（Settings 列表滚动）：0.51%（预热）/ 0.51% / 1.04% / 0.51%（193–197 帧，50th 8ms，90th 10–11ms）。
  - `idle`（静置 4s）：SystemUI 0 帧；Launcher 0 帧（其中两轮 4 帧微小重绘，不计入动画流畅度）。
- **设备临时项已恢复**：
  - `secure show_fps_overlay=1`、`system screen_off_timeout=30000`、`global stay_on_while_plugged_in=0`。
  - `secure shade_color_style=2`、`system qs_tile_icon_shape=rice_balls`、`qs_tile_label_hide=0`、`qs_dual_shade=1`、`qs_tile_animation_style=0`、`min_refresh_rate=60.0`、`peak_refresh_rate=120.00001`。
  - `persist.sys.phh.sf.background_blur=disabled`、`debug.renderengine.blur_algorithm=`、`persist.sys.shadefix.max_blur_px=`（空）；RenderEngine/HWUI/backpressure/scroll_boost 等保持原厂与原始配置。
  - Launcher `pref_blur_depth` 文件值恢复为 30（运行时由模块强制 0）。
  - `/data/local/tmp/` 下本次测试临时文件已清理；设备保持解锁（`isKeyguardShowing=false`）。
- **文档与模块整理**：
  - `modules/xposed/pd2172f/shade/` 包含 `ShadeFix.java`（清理测试用 `applyBlur` hook 与调试输出，保留 SystemUI 缓存与 Launcher `pref_blur_depth` 强制 0）、`build.sh`、`module.prop`、`README.md`。
  - `modules/README.md` 增加 `shade` 条目；根 `README.md` / `README.en.md` 模块说明同步加入通知栏/桌面流畅度。
  - 最终 APK 重新构建后安装到设备，功能 hook 已由最终运行验证。

## 2026-12-29：构建期开机重跑模糊 handler（gsi-adapt boot_completed）

### 根因

- 设备已刷入旧版 `product/etc/init/gsi-adapt-blur.rc`（742 字节），`persist.sys.phh.sf.background_blur=disabled`、`ro.surface_flinger.supports_background_blur=0` 均生效，但 `settings get global disable_window_blurs` 仍为 `0`，`dumpsys window` 显示 `mBlurEnabled=true`。
- PHH `phh-prop-handler.sh` 的 `disabled` 分支需要执行 `settings put global disable_window_blurs 1`；该脚本在开机早期（约 12–14s）由属性触发器调用，早于 SettingsProvider 就绪（`sys.boot_completed=1` 约在 27s 之后），写入失败且之后没有重触发。
- `CrossWindowBlurListeners.CROSS_WINDOW_BLUR_SUPPORTED` 为进程内 static final，读取 `ro.surface_flinger.supports_background_blur`；早期值或缓存也会影响 `BlurController.mBlurEnabled`。

### 方案与实现

- 扩展 `tools/gsi-adapt` 的 `props` 组件：支持可选 `boot_completed` 列表，生成 `on property:sys.boot_completed=1` 的 init `exec` 命令（支持可选 `seclabel` / `user` / `group` 与 `args`）。
- 在 `pd2172f-a16-crdroid` profile 的 `props.blur` 组件配置 `boot_completed`：以 `u:r:phhsu_daemon:s0 root` 在 boot_completed 后重跑 `/system/bin/phh-prop-handler.sh persist.sys.phh.sf.background_blur`，复用 PHH 原有 disabled 分支写 `disable_window_blurs=1`、`supports_background_blur=0`、删除 `debug.renderengine.blur_algorithm`。
- 代码：`tools/gsi-adapt/gsi_adapt/props.py` 新增 `read_boot_completed()`、`render_init_rc()` 生成与校验；`gsi_adapt/profile.py` 透传 `boot_completed`；`profiles/pd2172f-a16-crdroid/profile.json` 配置 `props.blur`；同步更新 `tools/gsi-adapt/README.md` 与单测。
- 设备 init 顺序：`init.rc` 在 `post-fs-data` 中先 `load_persist_props` 再 `trigger load_persist_props_action`；`on boot` 执行 `class_start hal`/`core`；`on nonencrypted` 执行 `class_start main`。

### 验证记录

- 单测：`python3 -m unittest discover -s tools/gsi-adapt/tests` 98 项通过。
- 构建：`build --domain props` 生成 `product/etc/init/gsi-adapt-blur.rc`：880 字节，sha256 `7374b9d6c561c8dcc25bfae7197282b9656f8c6318e84dd01611fb45a7e3797e`。
- 设备侧临时 KernelSU 模块验证：模块挂载新 rc/脚本后重启，发现 KernelSU 临时模块挂载发生在 init 解析 rc 之后，开机仍执行旧 rc（日志触发旧 `camera.rc:40` 的 restore），新 `boot_completed` exec 未在开机触发；已向用户说明并取得同意接受当前验证、跳过设备侧开机触发复现。
- 手动以 `u:r:phhsu_daemon:s0` 执行 handler：`disable_window_blurs=1`、`supports_background_blur=0`、`debug.renderengine.blur_algorithm` 为空、`mBlurEnabled=false`。
- 重启后模糊设置保持 1、`mBlurEnabled=false`。
- 清理：删除临时模块与暂存目录，恢复 `disable_window_blurs=0`，重启后确认旧 rc（742 字节）、模糊设置 0、`mBlurEnabled=true`，设备回到验证前状态。

### 结论与回滚

- 下次刷入包含新 overrides 的镜像后，开机 `sys.boot_completed=1` 会执行 `props.blur` 的 exec；可通过 `disable_window_blurs=1` 与 `mBlurEnabled=false` 确认。
- 回滚：从 profile 删除 `props.blur` 的 `boot_completed` 或整个组件后重新构建 overrides。

## 2026-12-30：小窗界面掉帧优化计划

### 目标

- 延续 2026-12-29 的「全局动画流畅度、刷新率与性能优化」计划，定位并优化小窗应用的小窗界面内掉帧感。
- 保持既有 ShadeFix、模糊禁用等最终配置不回退；改动需可复现、可回滚。
- 只读排查阶段不修改设备；任何设置写入、模块/APK 安装、重启或强杀进程前先征得用户同意。

### 约束

- 不写死机型、序列号、路径、大小；优先复用既有模块与系统配置。
- 任务产物放 `./.agents/works/small-window-jank/`，命令输出重定向到 `tmp/`。
- 单文件长度遵守 AGENTS.md 上限；开发记录超限时新建同任务线续篇。
- 不把开发过程/验证记录写进 README；用户可见行为变化才同步 README。

### TODO

- [x] 确认设备当前状态：模块、模糊/渲染配置、小窗功能实现与入口。
- [x] 复现并量化小窗界面掉帧：gfxinfo、framestats、SurfaceFlinger/窗口状态。
- [x] 全屏/小窗同应用 A/B 对照（Settings，同一组 8 次 swipe）并定位根因。
- [x] 实现最小可行修复（Xposed 模块，虚拟显示改为宿主视图 1:1 并修正 resize 密度正反馈）。
- [x] 安装模块并重启验证；对比帧统计、framestats、截图与缩放/点按回归。
- [x] 1:1 方案已达标，无需移植上游 SurfaceView/BLAST 路径。
- [x] 同步文档、归档开发记录、清理临时物、提交。

### 已确认信息

- 既有全局优化最终方案：禁用全局模糊 + ShadeFix（SystemUI 缓存 `statusbar_colored_icons`、Launcher 强制 `pref_blur_depth=0`）。
- 既有记录：`docs/notes/pd2172f-smoothness/notes.md`；本次记录并入同文件。
- 关联模块：`modules/xposed/pd2172f/shade/`、`modules/xposed/pd2172f/freeform/`。
- 设备：I2022，Android 17 / SDK 37，crDroid 17 GSI（系统文件 2026-12-02），KernelSU + Vector 2.2+。
- 设备小窗实现仍在旧版 TextureView 路径，早于上游 17.0 的 LMOFreeform 重构（`a83fe14` 版本）。
- 上游 `0de7fded` 已改为 SurfaceView + BLASTBufferQueue；提交说明指出旧实现每帧经 TextureView 复制。

### 设备固件与上游差异

- `services.jar` 含旧版 `FreeformWindow`（TextureView）、`FreeformConfig`、`LMOFreeformDisplayAdapter`。
- 旧版尺寸计算：物理屏 1080x2400 / 440dpi，`measureSize` 得窗口 756x960，`measureScale` 得 `scale=min(1080/756,2400/960)=1.42857`，`freeformWidth/Height=1080x1371`；虚拟显示 buffer 为 1080x1371，再由 TextureView 缩放到 756x960；像素约 2.04 倍。
- 旧版 `LMOFreeformDisplayAdapter.FreeformDisplayDevice.getDisplayDeviceInfoLocked()` 设 `presentationDeadlineNanos = 1e9/120 + 1e9/120 ≈ 16.67ms`，而 Display 0 实际 `presDeadline=11.33ms`；Display 3 模式为 120.00001Hz、`renderFrameRate=0.0`。
- 旧版关闭小窗存在清理缺陷：DisplayManager 已移除 Display 3，但 SF 残留 `RequestedLayerState{Display 3 ... layerStack=3}`；再次启动小窗改用 Display 4，SF 同时存在残留 Display 3 层。上游 `59b7aa2`（`FLAG_DESTROY_CONTENT_ON_REMOVAL`）与 `7cae6de` 修复；重启后残留清除，本次不扩大改动范围。
- 旧版 `resizeLocked()` 未置 `PENDING_RESIZE`（上游 `fd7da1f` 修复）；上游 `e16d74e` 避免 system server ANR。

### 复现与 A/B 数据（2026-12-30，UTC+8）

- 启动命令：`am broadcast -n com.libremobileos.freeform/.receiver.StartFreeformReceiver -a com.libremobileos.freeform.START_FREEFORM --es packageName com.android.settings --es activityName com.android.settings.Settings --ei userId 0`
- 手势：`input swipe 540 1250 540 620 300` / 反向，间隔 0.4s，共 4 组 8 次；每次重置 timestats 与 gfxinfo。
- 小窗 Display 3（1080x1371@120，presDeadline 16.67ms，TextureView 路径）：
  - gfxinfo：611 帧 janky 72（11.78%），90th 22ms；framestats（120 帧）：`SyncStart-SyncQueued` p50 5.46ms、`DequeueBufferDuration` p50 5.66ms/p90 9.19ms、`SwapBuffers-IssueDraw` p50 7.29ms、`FrameCompleted-Intended` p50 18.34ms、`DisplayPresent-Intended` p50 40.68ms；deadline miss 10.8%。
  - SF timestats：Display 0 `totalFrames=627 missedFrames=169`；Display 3 `totalFrames=606 janky=168`（appBufferStuffing 384、sfScheduling 82、sfLongCpu 75）；宿主聚合层 `totalTimelineFrames=592 janky=97`。
- 小窗 Display 4 二次复现（同一路径）：gfxinfo 652 帧 janky 43（6.60%），90th 19ms；framestats p90 `DequeueBufferDuration` 7.76ms、`SyncStart-SyncQueued` 9.00ms、`SwapBuffers-IssueDraw` 9.41ms；SF timestats Display 0 `662 帧 / missed 74`，Settings 层 `647 帧 / janky 107`（appBufferStuffing 366、sfScheduling 55、sfLongCpu 38）。
- 全屏 Settings（同应用同手势，Display 0）：
  - gfxinfo：684 帧 janky 7（1.02%），90th 9ms。
  - framestats：`SyncStart-SyncQueued` p50 0.11ms、`DequeueBufferDuration` p50 0.02ms、`SwapBuffers-IssueDraw` p50 1.93ms、`FrameCompleted-Intended` p50 6.41ms、`DisplayPresent-Intended` p50 24.00ms；deadline miss 0.8%。
  - SF timestats：684 帧 missedFrames 2；Settings 层 janky 2（appBufferStuffing 300、sfScheduling 1、sfLongCpu 0）。
- 结论：掉帧不在 Settings 应用自身或测试手势，而在小窗双显示链路；主要阻塞发生在 app 生产者等待 buffer（`DequeueBufferDuration`/`SyncQueued→SyncStart`）以及渲染提交（`IssueDraw→SwapBuffers`），与 1080x1371→756x960 超采样 + TextureView 每帧额外合成/消费路径一致。

### 实现结论

- 最终模块：`modules/xposed/pd2172f/freeform/`（0.2.0，system/0 作用域），hook `FreeformWindow.measureScale()` 后设 `freeformWidth/Height = width/height`、`scale = 1`、`densityDpi = round(物理屏 densityDpi / 原始 scale)`；物理密度取 `context.resources.displayMetrics.densityDpi`，不依赖 `FreeformConfig` 当前密度。
- 修复后同协议验证：gfxinfo 741 帧 janky 1（0.13%）、90th 7ms；SF Display 0 `757 帧 missed 0`、Settings 层 `738 帧 janky 2`；framestats `DequeueBufferDuration` p50/p90 0.02ms、`SyncStart-SyncQueued` p50 0.09ms、`FrameCompleted-Intended` p50 5.10ms、`DisplayPresent-Intended` p50 24.00ms、逾期帧 0%。
- 缩放回归：连续两次放大得 `804x1008 328dpi`、`852x1056 347dpi`，界面等比放大且点击坐标映射正确；第一版按 config 缓存密度的方案会在 resize 时正反馈缩小，已彻底移除。

### 授权记录

- 2026-12-30：用户允许操作设备复现小窗并做只读性能采样（启动小窗、发送滑动/点按手势、读取 gfxinfo/atrace/logcat）。
- 2026-12-30：用户同意安装测试 Xposed 模块、Vector 启用 `system/0` 作用域并重启复测；回滚为 Vector 禁用/卸载并重启。

### 采样文件

- `.agents/works/small-window-jank/tmp/measure/`：`small-timestats-1.txt`、`small-framestats-1.txt`、`small-timestats-2.txt`、`small-framestats-2.txt`、`full-timestats-1.txt`、`full-framestats-1.txt`、`fix3-timestats.txt`、`fix3-framestats.txt`、`fs-ab-summary.txt`、`fs-final-summary.txt`、各阶段截图等。
- `.agents/works/small-window-jank/tmp/state/`：设备状态快照。

## 2026-12-30：定位小窗 TextureView 超采样瓶颈并实现 1:1 虚拟显示

### 目标

延续 `pd2172f-smoothness`（全局动画流畅度、刷新率与性能优化），定位并优化小窗应用在小窗界面内的掉帧感；不回退禁用全局模糊 + ShadeFix 的最终方案。

### 根因定位

- 小窗组件为 LibreMobileOS LMOFreeform / Sidebar：`com.libremobileos.freeform`、`com.libremobileos.sidebar`，`FreeformWindow` 位于 `services.jar` 的 `classes3.dex`，运行于 `system_server`。设备 GSI 系统文件日期 2026-12-02，早于上游 crDroid 17.0 的 `0de7fde` SurfaceView + BLASTBufferQueue 重构，仍走旧版 `TextureView`/`SurfaceTexture` 路径。
- 旧版 `FreeformWindow.measureScale()`：`scale = min(1080/756, 2400/960) = 1.4285715`，`freeformWidth/Height = 1080x1371`，`densityDpi = 440`；虚拟显示渲染 1080x1371，再经 TextureView 每帧复制并缩放到宿主 756x960，像素约 2.04 倍。
- 同协议 A/B（Settings，8 次 `input swipe`）：
  - 原始小窗（Display 3）：gfxinfo 611 帧 janky 72（11.78%），90th 22ms；再次复现（Display 4）652 帧 janky 43（6.60%）。SF timestats Display 0 missedFrames 169 / 74；Settings 层 janky 168 / 107，其中 appBufferStuffing 384 / 366、sfScheduling 82 / 55、sfLongCpu 75 / 38。
  - 全屏 Settings：gfxinfo 684 帧 janky 7（1.02%），90th 9ms；SF missedFrames 2，Settings 层 janky 2。
  - framestats 小窗 vs 全屏：`DequeueBufferDuration` p50 5.66ms vs 0.02ms、`SyncStart-SyncQueued` p50 5.46ms vs 0.11ms、`SwapBuffers-IssueDraw` p50 7.29ms vs 1.93ms、`FrameCompleted-Intended` p50 18.34ms vs 6.41ms、`DisplayPresent-Intended` p50 40.68ms vs 24.00ms；逾期帧 10.8% vs 0.8%。
- 结论：瓶颈在小窗双显示链路的生产者 buffer 反压与宿主 TextureView 复制/缩放，不在 Settings 应用本身或滑动手势。
- 其他已确认的上游差异：旧版 `presentationDeadlineNanos` 为 8.33ms，adapter 加一帧得 16.67ms（与 120Hz 的 8.33ms 帧间隔不一致）；关闭小窗后 SF 残留 `Display 3` 层（上游 `59b7aa2` `FLAG_DESTROY_CONTENT_ON_REMOVAL`、`7cae6de` 修复）；旧版 `resizeLocked()` 缺 `PENDING_RESIZE`（上游 `fd7da1f`）；上游 `e16d74e` 避免 system server ANR。本次不扩大范围。

### 方案与实现

- 新增 `modules/xposed/pd2172f/freeform/`（libxposed API 102，作用域 `system/0`）：hook `FreeformWindow.measureScale()`，保留上游原始 scale 计算，然后把 `freeformWidth/Height` 改为 `width/height`、`scale = 1`、`densityDpi = round(physicalDensity / originalScale)`（初始 440 / 1.4285715 = 308）。dp 视口与视觉大小不变，触摸映射随 `scale = 1` 正确，去掉 2.04 倍超采样与 TextureView 缩放。
- `FreeformFix.java` 通过反射访问 Android 与 LMOFreeform 内部类，hook 使用 `PROTECTIVE` 异常模式；失败记录 `hook failed` 并退回原行为。
- 同步更新 `modules/README.md`、根 `README.md` / `README.en.md` 与新模块 README。

### 关键坑：调整小窗尺寸后界面无限缩小

- 第一版（0.1.0）用 `WeakHashMap<FreeformConfig, Integer>` 缓存“首次密度”，resize 时按缓存基准除当前 `scale`。实际 `ScaleTouchListener.onTouch(ACTION_UP)` 只修改 `rootView.layoutParams` 的宽高并重新调用 `measureScale()`，`FreeformConfig.densityDpi` 不变；而 `FreeformConfig` 在重建时会被新实例继承已缩小的密度，缓存失效后发生正反馈：日志出现 `804x1008 density 308 -> 229`、`770x773 30`、`798x960 117`，每缩放一次界面就小一圈。
- 第二版（0.2.0）改为从 `context.resources.displayMetrics.densityDpi`（物理屏 440）取恒定基准，每次都用上游 `measureScale()` 算出的原始 `scale` 折算，不再读取或缓存 `freeformConfig.densityDpi` 作为基准。
- 期间一次尝试读取 `android.view.DisplayInfo.densityDpi` 失败：`NoSuchFieldException: No field densityDpi in class Landroid/view/DisplayInfo`（该字段在 Android 17 改名/隐藏），已去掉该依赖，改用 `context.getResources().getDisplayMetrics().densityDpi`。

### 验证记录

- 构建：`./modules/xposed/pd2172f/freeform/build.sh` 产出 `pd2172f-freeform-0.2.0.apk`；`./dev/build-modules.sh --dry-run` 纳入新模块。
- 设备：KernelSU + Vector 2.2+，启用模块并设置 `system/0` 作用域，重启后 `system_server` 日志 `hooked FreeformWindow.measureScale`。
- 虚拟显示：`dumpsys display` 为 756x960 @308dpi；启动日志 `freeform 756x960 @308dpi (base 440, was 1080x1371 scale 1.4285715)`。
- 同协议 8 次滑动（修复后）：gfxinfo 741 帧 janky 1（0.13%），90th 7ms；SF Display 0 `totalFrames=757 missedFrames=0`，Settings 层 `738 帧 janky 2`，appBufferStuffing 110。framestats：`DequeueBufferDuration` p50/p90 0.02ms、`SyncStart-SyncQueued` p50 0.09ms、`SwapBuffers-IssueDraw` p50 1.69ms、`FrameCompleted-Intended` p50 5.10ms、`DisplayPresent-Intended` p50 24.00ms、逾期帧 0%，已达到甚至优于全屏对照。
- 缩放回归：连续两次右下角拖动放大，虚拟显示依次为 `804x1008 328dpi`、`852x1056 347dpi`，截图确认界面随窗口等比放大、文字与控件比例正常，不再无限缩小；缩放后点击“已连接的设备”可正常进入页面，坐标映射正确。
- 既有方案未回退：模糊禁用 + ShadeFix 保持启用。

### 结论与回滚

- 1:1 虚拟显示方案在本 GSI 上足以消除小窗滑动掉帧，无需移植上游 SurfaceView/BLAST（Xposed 实现风险与复杂度更高）。
- 回滚：Vector 禁用/卸载 `io.github.bubbledroid.iqoo_vivo_fastboot.xposed.freeformfix.pd2172f` 并重启，恢复原 1080x1371 @440dpi 小窗。
- 上游刷新后若 `FreeformWindow` 改走 SurfaceView/BLAST，本模块 hook 失败即自动退回原实现，届时可移除。
