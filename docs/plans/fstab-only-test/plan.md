# Fstab-only / stock-vbmeta 对照实验计划

> 本文为本地开发记录，设备序列号与本机路径已脱敏；文中构建产物路径可能已清理。

日期：2026-11-25
设备：iQOO 9 Pro（PD2172 / V2172A，序列号 <serial>）
当前系统：A15 system/product/system_ext + A12 vendor/odm/vendor_dlkm + A12 boot（混合状态）

## 1. 目标

判断 vivo 的 bootloader 在 `verifiedbootstate=orange`、`flash.locked=0` 状态下，
是否只校验 vbmeta 链的签名，而不校验 boot / vendor_boot / super 的内容摘要。

若成立，则可以通过“保留 stock vbmeta（签名有效）+ 只改 first-stage fstab”来关闭
dm-verity / force-encryption，并进一步在刷入前修改 system / vendor。

## 2. 已确认的关键事实

- `patch_vbmeta_flags()` 只改 flags 字节，没有重新签名。
  - patched `vbmeta`、`vbmeta_system`、`vbmeta_vgc` 全部报
    `avbtool: Signature check failed`。
  - stock `--keep-avb` 包的 vbmeta 签名完整，能正常开机。
- 之前“stock boot/vendor_boot + stock vbmeta 仍失败”的对照不干净：
  - OTA 的 `vbmeta_vgc` 刷入失败（文件名不匹配），设备上留下的仍是
    patched 的无效 `vbmeta_vgc`。
  - 因此那次失败不能证明 vendor 被校验。
- recovery 里 `abl` / `modem` SHA256 失败是用户态版本一致性检查：
  - 当前 A15 系统 + A12 abl/modem/dsp/boot。
  - A15 OTA 的 `vbmeta_system` 里 vendor/odm/vendor_dlkm 本来就是 12，属于官方组合。
  - 全量刷 A15（含 boot/abl/modem/dsp/recovery）后该检查应通过。
- 社区 A12.0.18.3 包使用 stock vbmeta + Magisk boot 可工作，说明 boot 内容摘要
  至少在该解锁状态下可能被容忍。

## 3. 实验设计

### Step 0：准备

- [x] 记录当前设备属性（`ro.boot.*`、`ro.bootimage.*`、`ro.vendor.*`）。
- [x] 确认 fastboot / adb 可用，设备已解锁。
- [x] 确认 stock A12 包与 patched A12 包路径、vbmeta 签名状态。
- [x] 确认 patched boot/vendor_boot 的 fstab 已去掉 `avb=`、`verify`、
      `fileencryption`，且 stock super/vbmeta 未动。

Step 0 记录：

- 设备当前：A15 system/product/system_ext；A12 vendor/odm/vendor_dlkm；
  A12 boot（`ro.bootimage` 12）；`secureboot=1`、`verifiedbootstate=orange`、
  `veritymode=enforcing`、`flash.locked=0`、`vbmeta.device_state=unlocked`。
- stock A12 `vbmeta.img`：`Successfully verified SHA256_RSA2048 vbmeta struct`。
- stock A12 `vbmeta_system.img` / `vbmeta_vgc.img`：签名有效；`avbtool` 只是
  找不到同目录的 `odm.img` / `vgc.img` 来继续链校验。
- stock `vbmeta_vgc.img` 与 OTA 的 `vbmeta_vgc_V000_PD2171MA.img` 哈希一致：
  `934962a2...`。
- patched `vbmeta`、`vbmeta_system`、`vbmeta_vgc`：全部
  `Signature check failed`。
- stock/patched boot、vendor_boot、super 哈希不同，符合 fstab 补丁预期。
- patched boot/vendor_boot 的 fstab 已确认没有 `avb=`、`verify`、
  `fileencryption` 残留。

### Step 1：恢复 stock A12 基线

- [x] 用 `out/PD2171_A_12.0.20.11.W10.V000L1-stock/flash.sh` 刷 stock A12。
  - 只刷 Android 分区 + OEM 修复，不刷 bootloader / modem。
  - 先不擦数据（回答 `n`），观察是否能启动。
  - 若因 A15 加密数据无法挂载而失败，记录现象；必要时再擦数据重试。
- [x] 确认 stock A12 能开机（已知基线；若不能，先解决数据/加密问题）。

### Step 2：只刷 patched boot / vendor_boot

- [x] 保持 stock A12 的 `vbmeta*`、`super` 不变。
- [x] 只刷：
  - `out/PD2171_A_12.0.20.11.W10.V000L1-fastboot/firmware-update/boot.img`
  - `out/PD2171_A_12.0.20.11.W10.V000L1-fastboot/firmware-update/vendor_boot.img`
- [x] 重启并观察：
  - **能过 bootloader、出现开机动画/加密或数据错误界面**：
    bootloader 接受改过的 boot/vendor_boot；进入 Step 3。
  - **品牌 logo 约 1 秒后直接回 fastboot**：
    bootloader 校验 boot/vendor_boot 内容摘要；预刷改 system 基本无望。
- [x] 记录屏幕现象、fastboot 是否仍在、`avbtool` 对 stock vbmeta 的验签结果。

**Step 2 结果：失败。** 刷入后约 26 秒回到 bootloader（`fastboot`），
没有进入 Android。刷回 stock boot/vendor_boot 后立即恢复开机，
说明失败来自镜像内容被拒，不是设备或数据问题。

`avbtool verify_image` 对比：

- stock boot/vendor_boot：footer 签名有效，且内容 SHA256 与 descriptor 一致。
- patched boot/vendor_boot：footer 签名仍然有效（我们没动 footer），
  但内容 SHA256 与 descriptor **不一致**：
  `sha256 digest ... does not match digest in descriptor`。

这说明 bootloader 使用的是 stock vbmeta 链里的 hash descriptor，
boot/vendor_boot 内容一改就必然失败。要让它接受，只能重新签名
descriptor（需要 vivo 私钥），或让 vbmeta 的 `VERIFICATION_DISABLED`
生效（同样需要有效 vbmeta 签名）。两条路都被堵死。

同时确认 patched boot/vendor_boot 结构本身没有损坏：
`unpack_bootimg` 能正常解开，ramdisk 能正常 `cpio -it` 列出，
fstab 内容确实只有 flags 变化。所以失败不是重打包 bug。

### Step 2b：自定义密钥 vbmeta 测试（关键分叉）

之前只证明了“签名被改坏”的 vbmeta 会被拒，不能区分以下两种策略：

1. bootloader **固定信任 OEM 公钥**，任何非 OEM 签名都拒绝；
2. bootloader 在解锁状态（orange）下**接受任意自洽签名**，只拒绝损坏的签名。

社区 Magisk 包能工作的现象提示 2 有可能。用 `avbtool resign_image`
把 stock vbmeta 用自建 RSA 2048 密钥重新签名（flags 保持 0，
descriptors 不变），刷入后观察：

- **能开机**：bootloader 接受自定义根密钥。下一步就可以用同一密钥
  重签 flags=3 的 vbmeta + patched boot/vendor_boot，关闭 AVB/dm-verity，
  预刷修改 system/vendor 变为可行。
- **1 秒回 fastboot**：bootloader 固定信任 OEM 密钥，预刷修改彻底不可行，
  只能走运行时方案或 bootloader 漏洞。

产物：`/tmp/opencode/avb-key-test/vbmeta-testkey.img`
（新公钥 sha1 `1dc18b429f7c52257e26407149d027809ebde51a`，签名自洽）。
风险：失败时 fastboot 仍可用，重刷 stock vbmeta 即可恢复。

**Step 2b 结果：成功。** 刷入自定义密钥、flags=0 的 vbmeta 后，
设备正常开机（`SP1A.210812.003`，`verifiedbootstate=orange`，
`veritymode=enforcing`）。

**结论二**：bootloader 在解锁状态接受自洽的自定义根密钥，
只拒绝损坏签名。因此可用同一密钥重签 flags=3 的 vbmeta，
令 `VERIFICATION_DISABLED` / `HASHTREE_DISABLED` 生效。

### Step 2c：flags=3 自签 vbmeta + patched boot/vendor_boot

- [x] 刷 `/tmp/opencode/avb-key-test/vbmeta-flags3-testkey.img`
      （自建密钥、flags=3、descriptors 保留 OEM 链公钥、8192 字节）。
- [x] 刷 patched `boot` / `vendor_boot`（内容与 descriptor 不一致，
      但 flags=3 应跳过 digest 校验）。
- [x] 重启观察：
  - **能开机**：AVB/dm-verity 已关，进入 Step 3。
  - **1 秒回 fastboot**：vivo 只信 flags 但仍在链上校验 digest；
    再做 flags=3 + stock boot 对照，分离“flag 未生效”与“boot 镜像问题”。

**Step 2c 结果：失败。** 26 秒返 fastboot。
对照（flags=3 + stock boot/vendor_boot）更糟：解锁警告后黑屏 bootloop，
logo 偶现，不返 fastboot。故 flags=3 被 vivo 拒绝，不可用。

对照实验（进行中）：保持 flags=3 自签 vbmeta，刷回 **stock**
boot/vendor_boot：

- 若能开机：flags=3 被接受，但链上 hash descriptor 仍被校验
  （或 patched boot 另有问题）。
- 若仍返 fastboot：vivo 直接拒绝 flags=3 的 vbmeta，
  只能走“全链自签 + flags=0”方案。

### Step 2d：全链自签 + flags=0（若 flags=3 被拒）

**结果：失败。** 全鏈自簽（boot/vendor_boot 以自建密鑰重算 digest，
dtbo/vbmeta_system/vgc 換鑰，頂層 flags=0）刷入後 26 秒返 fastboot。
已先 `fastboot erase userdata/metadata/cache/frp`，故非加密數據所致。

需分離三因：

1. bootloader 是否接受**鏈上自定義密鑰**（dtbo/vbmeta_system/vgc）；
2. 是否接受**自簽 boot/vendor_boot**（內容不變、digest 正確）；
3. 是否接受**改過內容的 boot/vendor_boot**（fstab 補丁）。

為此先做 **mixedA**：boot/vendor_boot 保持 OEM 簽名與 OEM 鏈公鑰，
只把 dtbo/vbmeta_system/vgc 換成自建密鑰，頂層自簽。

**mixedA 結果：成功。** 設備正常開機（A12 `SP1A.210812.003`，
`orange` / `enforcing`）。故 bootloader **接受鏈上自定義密鑰**：
dtbo / vbmeta_system / vbmeta_vgc 換鑰後仍被信任，且
vbmeta_system 的 hashtree descriptors 對 stock super 校驗通過。

推論：即使 boot/vendor_boot 不可改，也可自簽 vbmeta_system
並重算 hashtree，實現預刷改 system/vendor。

下一步 **mixedB**：boot/vendor_boot 用自建密鑰重簽但**內容不變**
（digest 正確），鏈公鑰亦換自建。若開機，則自簽 boot 可行；
若敗，則 boot/vendor_boot 釘死 OEM 密鑰。

**mixedB 結果：進入 recovery（44 秒），非 26 秒 fastboot。**
此與 AVB 被拒之表現不同，說明 bootloader 已接受自簽
boot/vendor_boot；進 recovery 更可能是 `/data` 掛載失敗
（mixedA 首次開機未完成加密初始化即被重啟）。
用戶已按屏幕提示清除數據。清後重啟 144 秒出現
`adb ... unauthorized`，即已進入 Android（數據已清，adb 密鑰失效），
故 **mixedB 成功**：bootloader 接受自簽但內容不變的 boot/vendor_boot。
Step 2d 之敗確在「改過的內容」，非簽名或密鑰。

### Step 2e：C1 / C2 分離 boot 與 vendor_boot

若 mixedB 在清數據後能正常開機，則「自簽 stock boot」可行，
Step 2d 之敗在於**改過的內容**。再分二測：

- **C1**：只改 patched `vendor_boot`（first-stage fstab），
  `boot` 保持 stock + OEM 鏈公鑰。
  頂層 `vbmeta-C1.img`：boot 用 OEM 公鑰，其餘用自建。
- **C2**：只改 patched `boot`，`vendor_boot` 保持 stock + OEM 公鑰。
  頂層 `vbmeta-C2.img`：vendor_boot 用 OEM 公鑰，其餘用自建。

兩者皆需先擦 `userdata/metadata/cache/frp`，因 patched fstab
已去 `fileencryption`。腳本：`/tmp/opencode/avb-C1.sh`、
`/tmp/opencode/avb-C2.sh`。

**C1 結果：失敗（26 秒返 fastboot）。**
但已查 `vendor_boot` header v4：`signature_size = 0`，即
vendor_boot **沒有** boot signature；`boot` 則有 4096 字節 signature。
故 C1 之敗不能歸於 vendor_boot 的 boot signature。

C1 與 mixedB 之差有二：

1. boot 用 OEM 鏈公鑰（C1）vs 自建（mixedB）；
2. vendor_boot 內容改過（C1）vs 原樣（mixedB）。

故再作 **C1stock** 對照：boot 用 OEM 公鑰、vendor_boot 用自建公鑰，
但 vendor_boot **內容原樣**（只重簽）。若成，則敗因在內容；
若敗，則「boot OEM + vendor_boot 自建」之混合鏈本身有問題。

**C1stock 結果：成功（186 秒後 adb unauthorized）。**
故「boot 用 OEM 公鑰 + vendor_boot 用自建公鑰」之混合鏈無問題；
C1 之敗確在 **patched vendor_boot 的內容**。

再作 **C1stockfstab**：把 patched vendor_boot 的 fstab 還原為 stock
內容（長度相同，僅覆蓋回去），但保留重新壓縮與自簽。此測分離
「fstab flags」與「重壓/重打包」：

- 若成 → 敗因在 fstab flags（去 avb / fileencryption）。
- 若敗 → 敗因在內容字節/重打包，bootloader 有 AVB 以外之校驗。

**C1stockfstab 結果：成功（46 秒開機，adb 可用）。**
故重壓／重打包／自簽皆無罪，**敗因確在 fstab flags**。

### Step 2f：F1 / F2 分離 verity 與 encryption

- **F1**：只去 `avb=` / `avb_keys=` / `verify`，保留
  `fileencryption=` / `keydirectory=` / `metadata_encryption=`。
- **F2**：只去 encryption 三旗，保留 `avb=`。

產物：`vendor_boot-verity-custom.img`、`vendor_boot-encrypt-custom.img`
（腳本 `/tmp/opencode/build-fstab-variant.py`，已驗簽）。

F1 先測，無需清數據：

- F1 成 → verity 可關而數據不動，super 可預刷改。
- F1 敗 → 去 `avb=` 本身即致敗，需查是否 vivo 要求 first-stage
  必須帶 `avb=`（例如 init 對 logical 分區之校驗流程）。

**F1 結果：失敗（26 秒返 fastboot）。**

stock fstab 中 `verify` 僅出現於 `/oem` 一行；system / vendor 等
logical 分區之 verity 完全由 `avb=vbmeta_system` 觸發，並無 `verify`。
故 F1 之敗實為**去掉 `avb=`**。合理推測：first-stage init 無 `avb=`
即找不到 hashtree descriptor，掛載失敗，boot 失敗後回 fastboot。

### Step 2g：F4 — 保留 stock fstab，改為空 vbmeta_system

若 `avb=` 必須保留，則關 verity 之法不在 fstab，而在
**移除 vbmeta_system / vbmeta_vgc 內的 hashtree descriptors**。
如此 fstab 仍有 `avb=vbmeta_system`，但查無 descriptor，
fs_mgr 應視為「無 verity」而直接掛載。

- **F4**：stock fstab、stock `boot`/`vendor_boot`/`dtbo`（僅重簽），
  `vbmeta_system` 與 `vbmeta_vgc` 換成**自簽空 vbmeta**（無 descriptor），
  頂層 `vbmeta-C1stock.img` 不變。
- 產物：`vbmeta_system-empty.img`、`vbmeta_vgc-empty.img`（各 4096 字節）。
- 腳本：`/tmp/opencode/avb-F4.sh`。

判讀：

- F4 成且 `system-verity` mapper 消失 → verity 可關，super 可任意預刷。
- F4 成但 mapper 仍在 → descriptor 缺失時 init 自動跳過，等效關閉。
- F4 敗 → `avb=` 要求 descriptor 必須存在；只能保留 verity，
  改為「自簽 vbmeta_system + 重算 hashtree」，讓 verity 驗我們自己的內容。

**F4 結果：失敗。卡 logo 後 bootloop，376 秒返 fastboot。**
故 `avb=` 必須有對應 hashtree descriptor；移除 descriptor 不可行。
**dm-verity 無法關閉**，只能保留並改為驗自建 hashtree。

### Step 2h：F2 — 只去加密旗，保留 verity

F1 同時去了 `avb=` 與 `/oem` 的 `verify`，無法分辨是「去 avb=」還是
「去 fileencryption」致敗。F2 只去 `/data` 行的
`fileencryption=` / `keydirectory=` / `metadata_encryption=`，
保留所有 `avb=`，並先清數據（原 /data 已加密）。

- 產物：`vendor_boot-encrypt-custom.img`（已驗簽）。
- 腳本：`/tmp/opencode/avb-F2.sh`。

判讀：

- F2 成 → force-encryption 可關（需清數據），verity 保留。
- F2 敗 → 連加密旗亦不可去；`/data` 之 fstab 行必須原樣，
  工具只能做「自簽 + 重算 hashtree」，fstab 完全不動。

**F2 結果：成功（清數據後 136 秒開機，adb 出現）。**
故 force-encryption 可關（須清數據），`avb=` 保留則開機無礙。
致命者唯**去 `avb=`**。

### Step 2i：G1 — 以 HASHTREE_DISABLED 正規關 verity

既然 `avb=` 必須留，且 descriptor 必須有，則可改在 vbmeta 層：
把 `vbmeta_system` 之 flags 設為 `1`（HASHTREE_DISABLED），
保留全部 hashtree descriptors，頂層 vbmeta flags 仍為 0。

此與先前被拒之 `flags=3` 不同：3 含 VERIFICATION_DISABLED
（叫 bootloader 不驗 vbmeta），vivo 拒絕；1 只叫 init 不做
dm-verity，vbmeta 簽名仍驗。

- 產物：`vbmeta_system-flags1.img`（8192 字節，descriptors 完整）。
- 腳本：`/tmp/opencode/avb-G1.sh`。

判讀：

- G1 成且 `system-verity` mapper 消失 → verity 可關，super 可任意改，
  工具只需重簽 vbmeta_system 為 flags=1。
- G1 敗 → verity 不可關；只能「自簽 + 重算 hashtree」。

**G1 結果：失敗，且僅 9 秒即返 fastboot。**
9 秒遠快於先前 26 秒（init 掛載失敗）與 376 秒（bootloop），
表示 **ABL 在載入 kernel 前即拒絕 `flags=1`**。
故 vivo 同時拒絕 `flags=3` 與 `flags=1`；`HASHTREE_DISABLED` 亦不可用。

### 最終結論（實驗階段）

在此 iQOO 9 Pro（PD2172，A12）上：

1. **自簽 AVB 鏈可行**：全自建密鑰、`flags=0`、digest 正確，
   連改過內容的 `dtbo` / `vbmeta_system` / `vbmeta_vgc` 亦被接受
   （mixedA）。`boot` / `vendor_boot` 換鑰亦可（mixedB、C1stock）。
2. **fstab 之 `avb=` 不可去**：去之則 first-stage 掛載失敗（F1）。
3. **verity 不可關**：`flags=1`（9 秒）與 `flags=3`（黑屏）皆被 ABL 拒。
4. **force-encryption 可關**：去 `/data` 之加密三旗並清數據後可開機（F2）。
5. **改內容須重算 hashtree**：verity 保留，故 super 內改過的分區
   必須以自建密鑰重算 hashtree 並重建 `vbmeta_system`。

下一步應驗證端到端：
修改 super 內某分區（如 `vendor_dlkm` 加一檔案）→ `add_hashtree_footer`
重算 → 重建並自簽 `vbmeta_system` → 重組 super → 刷入 → 開機後確認檔案存在。

判讀：

- C1 成、C2 敗 → boot 內容有額外校驗（boot header v4 signature），
  但只改 vendor_boot 即可關 dm-verity / force-encryption。
- C1 敗、C1stock 成 → vendor_boot 內容被額外校驗，
  只能改 super（自簽 vbmeta_system + 重算 hashtree）。
- C1stock 敗 → 混合鏈公鑰組合有問題，改用全自建或全 OEM。

思路：bootloader 既已接受自簽頂層 vbmeta，則可把整條鏈都換成
自建密鑰，並保持 flags=0、digest 全部正確：

1. `avbtool resign_image` 重簽未改動的 `dtbo`、`vbmeta_system`、
   `vbmeta_vgc`（內容不變，簽名有效，可直接換鑰）。
2. `avbtool add_hash_footer` 重簽 patched `boot`、`vendor_boot`
   （重算 digest，簽名自洽）。
3. `avbtool make_vbmeta_image --include_descriptors_from_image` 重建頂層
   vbmeta，chain descriptors 指向自建公鑰，flags=0。
4. 刷入整鏈，觀察是否開機。
5. 若成，改 `vendor`/`system` 時，用 `add_hashtree_footer` 重算
   hashtree，重建並自簽 `vbmeta_system`，再刷 super。

### Step 3：再刷 patched super（修改 vendor）

原计划仅在 Step 2 通过后执行。Step 2 已失败，但 Step 3 仍值得独立执行：
它检验的是 **动态分区（super 内 system/vendor）是否被 dm-verity 校验**，
与 boot/vendor_boot 的 bootloader 校验是两个不同层面。

当前 stock A12 已能开机，所以可以保持 stock boot/vendor_boot/vbmeta，
只刷 patched super，观察是否能开机。若能，说明动态分区可预刷修改
（至少 vendor fstab 这类内容改动可被接受）。

- [ ] 保持 stock A12 的 `vbmeta*` 和 patched boot/vendor_boot。
- [ ] 刷：
  - `out/PD2171_A_12.0.20.11.W10.V000L1-fastboot/firmware-update/super.img`
- [ ] 重启并观察：
  - **能开机**：bootloader 不校验 vendor 内容摘要，预刷修改 system/vendor 可行。
  - **1 秒回 fastboot**：bootloader 校验 vendor/super 内容；预刷改 system 不可行。
- [ ] 若 Step 3 失败，可再做一个“只改 system、不改 vendor”的对照，确认是否所有
      动态分区都被校验。

### Step 4：结论与工具修正

- [ ] 把结果写入本文件“进度日志”和 `.agents/avb-compat-plan.md`。
- [ ] 根据结果修正工具：
  - 默认不修改 vbmeta flags（或改后验签并报错）。
  - 存在 `vendor_boot` 时，默认只改 boot/vendor_boot 的 first-stage fstab，
    跳过 vendor 补丁。
  - 更新 README / BUILD.md 的 AVB 说明。
- [ ] 如实验失败，恢复 stock A12 或 A15 包。

## 4. 解释矩阵

| Step 2 | Step 3 | 结论 |
| --- | --- | --- |
| 过 bootloader | 能开机 | 可预刷修改 system/vendor；fstab-only 方案成立 |
| 过 bootloader | 1 秒回 fastboot | bootloader 校验 super/vendor 内容；system 预刷改不可行 |
| 1 秒回 fastboot | 能开机 | boot/vendor_boot 被 bootloader 校验；但动态分区可预刷修改 |
| 1 秒回 fastboot | 1 秒回 fastboot | boot 与动态分区都被校验；预刷改 system 不可行 |

**当前已确认：Step 2 失败。** 因此“改 boot/vendor_boot 来关 dm-verity”
在这台设备上不可行。Step 3 仍需单独验证：它决定能否预刷改 system/vendor。

## 5. 回滚

- stock A12：`out/PD2171_A_12.0.20.11.W10.V000L1-stock/flash.sh`
- A15：`out/PD2171_A_15.3.19.0.W10.V000L1-fastboot/flash.sh`（keep-avb）
- 设备已解锁，fastboot 始终可用；不要刷非官方 bootloader。

## 6. 进度日志

- 2026-11-25：创建计划。当前设备为 A15 混合状态，adb 可用。
- 2026-11-25：Step 0 完成。stock vbmeta 签名有效；patched vbmeta 全部
  `Signature check failed`；patched boot/vendor_boot 的 fstab 已确认去掉
  `avb=` / `verify` / `fileencryption`。
- 2026-11-25：Step 1 开始。正在用 stock A12 包刷 Android 分区，先不擦数据。
  日志：`/tmp/opencode/flash-fstab-step1.log`。
- 2026-11-25：Step 1 刷写完成；脚本停在 wipe 提示，已手动结束进程并重启。
  A15 数据与 A12 不兼容，设备报“机器异常”，用户确认清除数据。
- 2026-11-25：Step 1 通过。stock A12 已开机：
  `ro.bootimage` / `ro.vendor` 均为 `SP1A.210812.003`，`release=12`。
- 已知问题：清数据后 IMEI / MEID 丢失。用户有早期备份
  `~/Data/12.0.20.11_完整字库.zip`（6.8 GB），暂不处理，继续实验。
- 2026-11-25：Step 2 开始。准备只刷 patched boot/vendor_boot，
  保留 stock vbmeta/super。

## 工具改造：--avb-key 全鏈重簽

實驗結論既定，工具由「去 AVB」改為「自簽整鏈、保留 verity」：

- 新增 `--avb-key PATH`（PEM 私鑰）。未給 key 且未 `--keep-avb` 時直接報錯。
- fstab 只去**強制加密**旗（`fileencryption=`、`keydirectory=`、
  `metadata_encryption=` 等），保留 `avb=`、`avb_keys=`、`verify`、`vverify`。
- `boot`、`dtbo` 內容不動，僅 `avbtool resign_image` 重簽（保留 boot header v4
  signature）。
- `vendor_boot`：去加密旗後 `erase_footer` + `add_hash_footer` 重算。
- `vendor`：去加密旗後 `erase_footer` + `add_hashtree_footer`
  （`--do_not_generate_fec`，因本機缺 `fec` 工具；verity 不依賴 FEC）。
- `vbmeta_system`：以各分區鏡像的 descriptor 重建並自簽。
- `vbmeta_vgc`：`resign_image`。
- 頂層 `vbmeta`：解析原 chain descriptors，將已重簽分區的公鑰換成自建，
  其餘保留原公鑰，`flags` 保持 0。

相關代碼：

- `ota2fastboot/avb.py`：`strip_fstab_flags(remove_verity=)`、`resign_chain()`、
  `_vbmeta_descriptors()`。
- `ota2fastboot/builder.py`：AVB 段改為 key 重簽流程。
- `ota2fastboot/cli.py`：新增 `--avb-key`。
- `ota2fastboot/report.py`：包內說明改寫。

驗證包：`out/PD2171_A_12.0.20.11.W10.V000L1-custom`（建置中）。

## 自簽包建置結果

- 2026-11-25：`--avb-key` 全鏈重簽首次完整出包成功：
  `out/PD2171_A_12.0.20.11.W10.V000L1-custom`（11.3 GiB）。
- `vendor_boot` 去 3 個加密旗（`fileencryption=`、`keydirectory=`、
  `metadata_encryption=`），重算 hash footer。
- `vendor` 去同 3 個加密旗，重算 hashtree（無 FEC）。
- `vbmeta_system` 重建 6 個 hashtree descriptor；`vbmeta_vgc` 重簽；
  頂層 `vbmeta` 5 條 chain 全部換成自建公鑰（sha1
  `1dc18b429f7c52257e26407149d027809ebde51a`），`flags=0`。
- 建置末尾 `avbtool verify_image --follow_chain_partitions` 通過
  （BUILD.md 記錄 verified）。
- 已知小問題：`BUILD.md` / `build.json` 曾寫入私鑰絕對路徑，已改為
  `avb/custom.avbpubkey` 相對路徑；本包為修正前生成，下一次建置生效。
- 2026-11-25：代碼提交 `22de15f feat(avb): re-sign the chain with a custom key`。
- 待辦：接機刷入 `custom` 包，確認可開機；其後在 `vendor_dlkm` 加測試檔重簽，
  驗證修改過的分區能通過 dm-verity。

## 實機驗證：自簽包可開機

- 2026-11-25 18:2x：以 `flash.sh` 刷入 `PD2171_A_12.0.20.11.W10.V000L1-custom`，
  boot/dtbo/vbmeta/vbmeta_system/vendor_boot/recovery/vm-bootsys/vbmeta_vgc/
  super 全部寫入成功，OEM 修復分區亦寫入。
- 首次重啟卡 logo；進 recovery 清資料後成功進系統。符合「移除強制加密後
  舊加密資料不相容」的預期，往後此類包需清 `userdata`。
- 進系統後確認：
  - `ro.boot.veritymode=enforcing`（dm-verity 仍生效）
  - `ro.boot.verifiedbootstate=orange`（解鎖 + 自簽）
  - `ro.crypto.state=unsupported`，`/data` 為 f2fs、無 `fileencryption=`
  - `/vendor/etc/fstab.qcom` 保留 `avb=vbmeta_system`、`avb=vbmeta_vgc`，
    已無加密旗
  - `ro.product.model=V2172A`
- 結論：自簽全鏈 + 重算 vendor hashtree 的包可正常開機，verity 未被關閉；
  修改過的分區（vendor fstab）通過了 dm-verity 校驗。
- IMEI / MEID 仍為空，待後續用 `12.0.20.11_完整字库.zip` 恢復。
- 已清理本包 `meta/` 中的私鑰絕對路徑並重算 manifest（`avb/custom.avbpubkey`）。

## A15 自簽包

- 新密鑰：`~/.config/iqoo-vivo-fastboot/avb.pem`（RSA 2048），
  公鑰 sha1 `bc24fa465049ca55d393e5ce22a8aa726d31d242`。舊 `/tmp` 密鑰已隨
  重啟消失。
- A15 頂層 `vbmeta` 只有 4 條 chain：`boot:1`、`dtbo:4`、`vbmeta_system:10`、
  `vendor_boot:11`；`vbmeta_vgc` 不參與頂層 chain。
- A15 的 `vbmeta_vgc.img` 是**未簽名** vbmeta（Algorithm NONE、1600 bytes、
  只有 prop descriptor），因此不能 `resign_image`；工具改為跳過未簽名
  vbmeta，vgc 內容不變時保持原樣。
- 曾因系統重啟中斷 `system.img` 解包：`truncate` 先建立完整大小、內容未寫完，
  `--reuse-raw` 只檢查大小而誤用，AVB 鏈校驗報
  `hashtree of system.img does not match descriptor`。已把解包改為先寫
  `<name>.img.part`，完整讀完 stream 後才 rename，中斷不再留下可被誤用的
  目標檔。
- `_resign_image` 只對獨立 vbmeta 檢查簽名；`boot`/`dtbo` 的 vbmeta 在
  footer，直接交給 avbtool。
- 2026-11-25：A15 自簽包重新建置中。

## A15 的 `fastboot -w` 問題

- A15 全量刷入後，手動 `fastboot -w`：主機先跑 `mkfs.f2fs`（日誌裡的
  `7.3.5-zen1-1-zen` 是主機內核），再把 471221 MB 的 userdata 以 89 KB sparse
  映像寫入。
- 寫入回報 OKAY 後，主機 `fastboot -w` 進入 D 狀態，連 `fastboot getvar` 都
  卡死；A12 bootloader 沒這現象。
- 重啟後 bootloop；改用 `fastboot erase userdata` 或 recovery 清資料才進系統。
  推測 A15 bootloader 的 sparse userdata 寫入有問題，sparse 展開位置不正確或
  未清掉舊區塊，f2fs 的 superblock / checkpoint 與實際內容不一致。
- 對策：刷機腳本預設改為 `fastboot erase userdata`，再擦 `metadata`、`cache`、
  `frp`；Android 首次開機自行 mkfs。舊行為用 `WIPE_WITH_FASTBOOT_W=1` 開啟。
- 已同步更新 `scripts/bash/common.sh`、`scripts/windows/common.ps1`、
  `ota2fastboot/report.py`、兩份 README，以及現有 A15 包內的 `common.sh` /
  `README.md` / `manifest`。

## 實機驗證：A15 自簽包

- 2026-11-25 晚：A15 `--avb-key` 包（新密鑰 `bc24fa46…`）全量刷入後，
  `fastboot -w` 造成 bootloop；改用 `fastboot erase userdata` /
  recovery 清資料後成功進入系統。
- 進系統確認：
  - `ro.build.version.release=15`
  - `ro.boot.veritymode=enforcing`，`ro.boot.verifiedbootstate=orange`
  - `/vendor` 由 `dm-11` 掛載為 erofs（dm-verity 生效）
  - `/vendor/etc/fstab.qcom` 已無 `fileencryption` / `keydirectory` /
    `metadata_encryption`，`avb=vbmeta_system` 保留
  - `gsm.version.baseband=SS.DE.2.0-00780.7-WAIPIO_GEN_PACK-1.10720.393`
  - 基帶與電信商自動恢復，SIM 註冊中國移動 NR，`ro.imei_match.status=check_ok`
- 結論：A12 與 A15 兩代都可「自簽全鏈 + 保留 verity + 改 fstab」正常開機；
  修改過的 ext4 / EROFS 分區 hashtree 可被 dm-verity 驗證。A15 的
  `fastboot -w` 不可用，統一改用 `fastboot erase`。

## 基带 / IMEI 与 AVB 的关系评估

- 现象：A12 降级并清数据后，`persist.radio.imei` / `ro.ril.oem.imei` 读空；
  A15 整套刷入后基带恢复，`gsm.version.baseband` 有值。
- 证据：
  - IMEI 读不到发生在刷 stock A12（`AVB_STRIPPED=0`、`--keep-avb`）之后，
    当时尚未刷任何自签链，时间上早于 `--avb-key` 实验。
  - 自签链只覆盖 `boot`、`dtbo`、`vendor_boot`、`vendor`、
    `vbmeta_system`、顶层 `vbmeta`；`persist`、`modemst1`、`modemst2`、
    `fsg`、`devinfo` 不在 OTA 包内，也不在 `flash-items-*.txt` 中，构建与
    刷机脚本从不读写它们。
  - 现机 `/mnt/vendor/persist` 正常挂载；`ro.imei_match.status=check_ok`；
    SIM 已注册 CMCC NR。说明 NV 数据仍在。
  - vivo 零售版对普通 `adb shell` 隐藏 IMEI，空的 prop 不能当作丢失证据。
- 推测真因：A12 只用 `flash.sh` 刷 Android 分区，未写 bootloader 与 modem，
  A12 系统与 A15 abl / modem 混搭，RIL 读不到基带 / IMEI；A15 整套刷入后
  版本一致，基带恢复。
- 结论：与 `--avb-key` / 自签 AVB **不強相關**，不应归因于 AVB 处理模式。
- 真正风险：跨大版本用 safe flash、手动擦除 NV 分区、降级触发的
  “机器异常”修复流程。
- 已写入 `README.md` / `README.en.md` 的「基带、IMEI 与 AVB」章节，并更新
  `ota2fastboot/report.py`，使后续生成的包内 README 与 BUILD.md 自带说明；
  现有 A12 custom / A15 custom 包的 README 与 manifest 也已就地更新。

## A12 自簽包重建（新密鑰）

- 2026-11-25 21:08：以 `~/.config/iqoo-vivo-fastboot/avb.pem`
  （sha1 `bc24fa465049ca55d393e5ce22a8aa726d31d242`）重建
  `out/PD2171_A_12.0.20.11.W000L1-custom`，源為
  `.firmwares/PD2171_A_12.0.20.11.W000L1-update-full`。
- 參數：`--device-size 15032385536 --oem PD2172C_CN-ZH_FULL_SC_CT-BMW
  --vgc V000_PD2171MA --devcfg-type 0`。
- 結果：頂層 5 條 chain（boot:1、dtbo:4、vbmeta_system:10、vendor_boot:11、
  vbmeta_vgc:12）全部指向新公鑰；`vbmeta_system`、`vbmeta_vgc` 重新簽名；
  `vendor_boot` 與 `vendor` 各移除 3 個強制加密旗；`avb=` / `verify` 保留；
  本地 AVB 鏈驗證通過；包 11.3 GiB、50 files，`verify.sh` 通過。
- 未刷入。A12 與 A15 互刷仍應使用 `flash-full.sh`，並先備份完整字庫。

### 源目錄目錄項異常

- 構建前 `.firmwares/PD2171_A_12.0.20.11.W000L1-update-full` 出現
  `ls` 可見、但 `stat` / `ls <path>` 報 ENOENT 的現象；以 dirfd
  `renameat` 改名再改回後恢復。推測為 ext4 目錄索引或 dcache 的單項異常。
  若再遇，先確認資料仍在，再用 dirfd 重新命名該目錄，勿直接刪除。
