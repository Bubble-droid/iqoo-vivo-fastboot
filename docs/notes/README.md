# 开发记录

本目录按任务保存开发记录：每份文档包含目标、方案、实施过程、验证与结论，而不只是
最初的计划。每个任务一个目录，记录文件统一为 `<任务名>/notes.md`。文档已脱敏，
设备序列号与本机绝对路径不再保留，文中引用的构建产物可能已被清理。

| 任务 | 日期 | 状态 |
| --- | --- | --- |
| [AVB 兼容性与自签策略](avb-compat/notes.md) | 2026-11-25 | OTA 兼容性修复与 fstab-only 实验完成；自签全链、保留 verity 的方案实机验证通过 |
| [构建期文件覆盖](overrides/notes.md) | 2026-12-01 | 实现完成；路径自动映射与分区自动扩容已合并，实机验证通过 |
| [字体修补附属工具](font-patch/notes.md) | 2026-12-03 | 实现完成；补充 emoji / 符号回退，避免旗帜等 emoji 被自定义字体遮蔽；单测、构建与实机验证通过 |
| [GSI 构建的 super 逻辑分区处理](gsi-partitions/notes.md) | 2026-12-02 | 删除跳过分区并保留 oem；真实构建、AVB 与实机刷入通过 |
| [替换 recovery 分区（--recovery IMG）](recovery-arg/notes.md) | 2026-12-02 | 实现完成；单元测试与离线重签验证通过，未用真实 OTA 完整构建 |
| [iQOO 9 Pro TWRP 移植与修复](twrp-port/notes.md) | 2026-12-03 | 移植完成；触摸、亮度、电量、MTP、Wi-Fi、振动、恢复默认设置与 Wi-Fi 易失化实机验证通过 |
| [recovery-patch 工具规格与实现](recovery-patch/notes.md) | 2026-12-03 | 实现完成；离线校验、实机刷入与 TWRP 功能验证通过 |
| [gsi-adapt 机型适配层（power_profile + display + ims）](gsi-adapt/notes.md) | 2026-12-08 | power_profile 与 display 最低亮度/斜坡验证通过；自动亮度拖低后不升亮已由 Xposed 模块解决；ims 已刷入并确认服务注册；含 A17 GSI 只读复核（运行时优先级语义、条件 overlay 未生效的坑）与设备侧 CMCC 电话/短信/4G 排查 |
| [PD2172F GSI 自动亮度修复（Xposed）](pd2172f-brightness/notes.md) | 2026-12-10 | libxposed API 102 模块；曲线归一化 + 去平台、滑块偏移按环境光距离衰减、`setLightSensorEnabled` 变化复位；RRO + hook 完整构建并刷机验证通过（曲线首点 0、平台消失、拖滑块精确命中、三处复位、UDFPS 未受影响），用户实景实测强光满亮/无光最低符合预期 |
| [PD2172F GSI 双电芯电池信息修复（Xposed）](pd2172f-battery/notes.md) | 2026-12-11 | hook `BatteryService.update(HealthInfo)`，满充/剩余 ×2、设计容量取官方 4700；原厂固件与 GSI 反编译确认半包/整包基准不一致根因；实机设置页 4700/3958 (84%)、主页 98%/3474 mAh，幂等与百分比未破坏均验证；两个坑：system_server ClassLoader、Vector scope 须手动设 |
| [gsi-adapt / recovery-patch 的构建资源](res-pipeline/notes.md) | 2026-12-08 | 提取、合成与下载脚本完成；属性快照可离线合成，release `build-inputs` 已发布，端到端真实构建通过 |
| [PD2172F GSI 屏下指纹录入与解锁修复](udfps-enroll/notes.md) | 2026-12-18 | 合并 fod-fix + udfps-enroll 两份工作记录；两个独立缺陷（空几何致 SystemUI 不识别、无人发 cmd 32534）分别修复；root daemon 反射原厂 dex 转发触摸，录入/解锁实机通过；原厂图标偏低，实测传感器有效区 y≈2461~2616，gsi-adapt 将 config_udfps_sensor_props y 改为 2500 并刷机验证按图标中心可触发；daemon 增加 PID 复用防护、崩溃记录、自动重启与模块描述状态；2026-12-18 增加传感器圆与亮屏/锁屏/录入/验证状态门控，1.1.0 实机验证锁屏/录入/普通应用/熄屏；1.1.1 增加 `dumpsys fingerprint` 运行中 `FingerprintAuthenticationClient` 判定并实机验证 Settings 指纹验证成功；应用内 BiometricPrompt（Authenticator）`CurrentSession` 路径实机验证成功（主机测试 30 项） |
| [boot-patch 与 ota2fastboot --boot](boot-patch/notes.md) | 2026-12-10 | KernelSU LKM 注入、AVB 自签与可选同 KMI 内核替换完成；ramdisk 与设备原有修补逐文件一致，离线构建、实机刷入、KernelSU 与 Hybrid Mount 验证通过；首个产物漏掉 AVB footer 属性导致解锁失败，修复后实机解锁通过；`--kernel` 同版本替换实机通过，A12 跨版本内核 bootloop 已回滚 |
| [PD2172F GSI 显示颜色模式修复（KernelSU）](display-color/notes.md) | 2026-12-17 | 排除 IDisplayColor/QDCM/SF 矩阵后走 Pixelworks Iris 直通；实测 4=sRGB、13=P3、28=BT.2020 对应自然/增强/饱和，16 偏黄、1000 无效；KernelSU daemon 监听 `display_color_mode` 调 `irisConfig`，三档切换与重启自启实机验证；修复开机 settings 服务未就绪竞态，并把 DMS 首选模式持久化为 1080×2400 消除 phh TrebleApp 强制切模式前的开机 1440×3200 |
| [PD2172F GSI 后置三摄与原厂属性适配（gsi-adapt props）](camera-aux/notes.md) | 2026-12-18 | `libvivochihook` 缺 `ro.vivo.os.version` 致只暴露 2 摄、`cameraserver` 按 `persist.sys.phh.include_all_cameras` 过滤逻辑相机、TrebleApp 偏好重放覆盖属性三层根因；`gsi-adapt props` 静态 init rc + `restore` 触发器修复，实机 25 台可见、AGC 9.2 三摄连接正常，触发器实测通过 |
| [build 目录分层与 release 单包整理](dir-layout/notes.md) | 2026-12-18 | 输入/临时/输出统一到 build/input、build/tmp、build/out；release 只发布一个以项目根为布局的 build-inputs.tar.gz；工具、模块、ota2fastboot、清理脚本与 .gitignore 同步改造；单测与 dry-run 通过，未做实机刷机验证 |
| [包名规范化、按功能拆 overlay 与本地密钥重建](package-naming/notes.md) | 2026-12-18 | overlay 按 power/display/fod 拆包，owner/project/model 从 git 动态推导并带回退；Xposed 包名同步；KernelSU 评估不改；profile 按 overlay/static 分组；新增 dev/generate-keys.sh 与规范密钥；单测与构建通过，未实机刷机 |
