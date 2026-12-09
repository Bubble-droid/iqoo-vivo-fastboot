# iQOO 9 Pro（PD2172F）GSI 屏下指纹录入与解锁修复

目标读者：需要在其他 vivo/iQOO 机型或 GSI 上复刻 UDFPS 修复的人。
本文记录从根因定位到实机验证的完整链路，以及最终的交付形态。

状态：**录入与解锁均实机验证通过**（2026-12-09）。

---

## 1. 症状与目标

设备：iQOO 9 Pro（PD2172F，taro，vndk 32），crDroid 13.1 / Android 17 GSI，KernelSU root。

- 指纹录入必定卡住，59s 后 `ERROR_TIMEOUT`（code 3）。
- 无法用指纹解锁。
- `dumpsys fingerprint`：`Fps state` 正常，但 `prints count=0`；HAL 日志 `evSensor` 恒为 0。

目标：让录入能完成（count+1）、解锁成功，且不改 GSI system 分区、模块可装可卸。

---

## 2. 根因

GSI 没有原厂 `FingerprintUI`，而 vivo HAL 的 sensor DOWN/UP 依赖一条 HIDL 命令：

```
sendCommandWithBundle(32534, state, 0, "x y")
  → udfp so send_common_cmd
      → qfp_set_touch_info       → QfpService::updateCoordsCache（只更新坐标）
      → qfp_screen_event(state)  → QfpService::setFingerState
                                 → QfpTz::setFingerState → write(eventfd)
  → QfpTz::readEvent 命中 → 返回 DOWN/UP → 录入/认证线程推进
```

没人发 32534 → `readEvent` 永远等不到 sensor 事件 → 只收到 cancel → `evSensor` 恒 0 → 超时。

### 关键判别：40000 不是主入口

早期误判 `40000 (CMD_ON_TOUCH)` 是触摸主入口。从运行中的 HAL 进程内存读虚表实测确认：

- `qfp_set_touch_info`（40000 调用）尾部走 `vptr+0x1e0` = `updateCoordsCache`，**不写 eventfd**。
- `qfp_screen_event`（32534 调用）走 `vptr+0x1d0` = `setFingerState`，**才写 eventfd**。

即 **32534 是唯一写 eventfd 的路径**，40000 只更新坐标缓存。

### 静态分析踩坑

`libqfs2630_hal.so` 的 `.rela.dyn` 是 APS2 打包格式，静态解析器反复失败。
改用 `dd if=/proc/<pid>/mem` 读运行中虚表才拿到真实槽位。教训：遇到厂商自定义重定位格式，
直接读进程内存比死磕静态解析可靠。

---

## 3. 键盘/内核侧排查（确认不是主因）

kprobe 实测（用户按图标中心）：

- `qbt_touch_report_event` 大量触发，`qbt_gpio_isr` / `qbt_fd_report_event` 为 0。
- `qbt_ioctl` 仅收到 107/108；内核 cmd104 门控的 `[0x250]` 恒 0，`queue_work` 分支不执行。
- dtbo 里 `qcom_qfs2630` 节点只有 `gpio_irq`，没有 `intr2-gpio` / `finger-detect-gpio`
  （这两个在 `status=disabled` 的 `qcom,qbt_handler` 节点上）。

结论：内核 qbt 通道确实没完整上报，但录入阻塞点在**上层 eventfd**，
只要能发出 32534，链路就能走通。因此不改 dtbo、不刷分区。

---

## 4. 最终方案：root daemon 转触摸事件

### 为什么不用 Xposed / 自包含 HIDL

- Xposed hook SystemUI 需重新验证 hook 点，且 SystemUI（system uid）读不了 `/dev/input`（0660 root:input）。
- 自包含复刻 HIDL proxy（`HwParcel` + `IHwBinder.transact`）在 Android 17 上反复踩坑：
  `HwRemoteBinder` 不实现 `android.os.IBinder`，4 参数 `HwParcel` transact 在 native 层抛
  `IllegalArgumentException`。放弃了去原厂 dex 依赖的尝试。

最可靠且唯一实测成功的路径：**root 下 `app_process` 读 input + 反射原厂 dex 的类**。

### daemon 逻辑（AutoEnroll.java）

1. 反射加载原厂 `FingerprintUI` dex 的 `H1.c` proxy：
   - `H1.c.a()` 单例 = `sendCommandWithBundle` 代理。
   - `H1.c.b(int,long,long,String)` = 发命令。
2. 读 `/dev/input/event4`（`vivo_ts`）。注意：专用 `vivo_ts_fp` / `vivo_fp` 设备在这套固件上无事件。
3. 解 24 字节 `input_event`（小端，timeval 16 + type/code/value）：
   - `type=3(ABS)`，`code=0x35(X)`、`0x36(Y)`、`0x39(TRACKING_ID)`。
   - `TRACKING_ID != -1` = DOWN，`== -1` = UP。
4. DOWN/UP 时同进程反射调用
   `H1.c.b(32534, state, 0, "px py")`，坐标 = 原始值 / 7.68（物理 1440×3200）。
5. 过滤首帧 `(0,0)` 误触发（`x>0 && y>0`）。
6. `seconds<=0` 时常驻，供 KernelSU `service.sh` 开机自启。

### 原厂命令语义（实测）

- `extras=0` → `setFingerState(0)` → `read sensor 1 DOWN` → `Finger event 3`
- `extras=1` → `setFingerState(1)` → `read sensor 0 UP` → `Finger event 4`
- `enroll result -2/-3` 是正常中间态；连续几次后 `enroll result 1` + `commit result 0` 完成。
- `asp_detect 24 / aiq_score` 非零 = 采到真实图像。

---

## 5. ⚠️ 关键事实：真实传感器位置高于图标

按压**图标中心的实体区域无效**，必须按**指纹图标上方**。

GSI 的 UDFPS 图标 `udfpsBounds=Rect(445,1918-635,2108)` @1080×2400，中心约 y=2013，
比物理传感器中心（约 y=2684 @3200 物理高）**偏低**。

实测成功落点：

- 主触摸原始坐标：x≈5279~6045、y≈18954~21721
- 换算物理像素（÷7.68）：x≈687~787、y≈2468~2828

模块不改图标，只按真实触摸坐标触发。任何复刻方案都要按实体传感器位置，不能假设图标中心。

---

## 6. 验证证据

录入（2026-12-09 23:03）：

```
QfpThreadEnroll::execute: enroll result 1
QfpThreadEnroll::execute: commit result 0
onEnroll: groupId: 0 fingerprintId: 16157473 progress: 0
onEnrollResult(fid=16157473, gid=0, rem=0)
BiometricLogger: Enrolled! Modality: fingerprint, latency: 43331
dumpsys fingerprint: count 0 -> 1
```

解锁（2026-12-09 23:05，同一 daemon，锁屏界面按一次指纹）：

```
KeyguardUnlock: surfaceBehindEntryAnimator#onAnimationEnd
WindowManagerShell: reason= keyguard unlocked.
Bubbles: handleKeyguardOrDreamChange keyguardShowing=false
NearbySharing: Screen is unlocked
```

---

## 7. 交付形态

模块：`modules/kernelsu/pd2172f-fix/`（KernelSU 模块，非 Xposed）。

- `module.prop` / `service.sh`：开机自启 daemon。
- `daemon/AutoEnroll.java`：已验证源码。
- `build.sh`：编译 daemon + 从固件资源提取 `fpui.dex`。
- `dex/fpui.dex`：固件派生，**不入库**，由 build.sh 生成。
- `README.md`：安装 / 验证 / 回滚 / 传感器位置说明。

**不接入主构建流程**：模块独立构建，刷机后手动安装（KernelSU Manager 或复制到模块目录）。

---

## 8. 能否集成进 GSI system 分区

技术上可行，但**不建议**，保持 KernelSU 模块形态。

能集成：daemon 是纯 Java（`app_process` + dex），不依赖 KernelSU 内核 hook。
集成等价于把 dex 放进 system + 加 init rc 开机启动 + 补 SELinux allow 规则，
需 avb 自签 + 重打包 system（仓库已具备这套能力）。

不建议的理由：

1. **SELinux**：当前能读 `/dev/input` 靠 `su` 的 root + permissive 上下文。
   实测设备 `getenforce=Enforcing`、`/dev/input/event4` 是 `u:object_r:input_device:s0`、
   `app_process64` 是 `zygote_exec`。集成后无 `su`，`app_process` 读 `input_device`
   会被拒绝，必须改 sepolicy（新增域 + allow 规则），比模块复杂得多。
2. **原厂 dex 与 GSI 通用性矛盾**：`fpui.dex`（1.7MB、vivo `H1.c` 混淆类）是固件派生文件，
   塞进 system 会让 GSI 绑死 PD2172F，且固件升级后混淆类名变化需重打包 system。
3. **升级成本**：GSI 高频更新，每次都要重注入 dex + sepolicy + init rc 并重签；
   模块则跨 GSI 升级存活。
4. **可卸性**：模块随时禁用/删除、不改分区；集成回滚须重刷 system。

仅当要求"无 root、开机即用、面向不懂模块的用户"时才值得集成，且应做成
GSI 构建流程里的可选 `--tool` 回调（类似 `gsi-adapt`）自动注入 dex + sepolicy + init rc。
当前版本不采用。

## 9. 约束与风险

- 依赖原厂 `fpui.dex` 内部混淆类名 `H1.c`，固件大版本更新后需重新提取并核对。
- daemon 需 root 读 input 设备；机型/内核不同需改 `AutoEnroll.java` 中的设备路径。
- service.sh 仅开机启动一次，daemon 被杀后需重启。
- 不写任何分区、不改系统文件，仅运行时读 input + 调 HAL。
