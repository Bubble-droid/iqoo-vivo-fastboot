# crDroid GSI Treble 上游 README 与发布记录

> 本文是 `https://github.com/Doze-off/crdroid_gsi_treble` 的本地镜像，便于离线查看。
> 抓取日期：2026-12-04。上游默认分支为 `16.2`。
> 正文保持原文（英文、拼写与链接均未改动），仅发布记录加了发布日期、标签和链接。

## 上游 README

<div align="center">
  <a href="https://github.com/ProjectInfinity-X">
    <img src="https://camo.githubusercontent.com/afcb6f7b08a4af0886e4b1cf9abe2ecec216b08bc815a5fdccc25816e3b3909d/68747470733a2f2f637264726f69642e6e65742f696d672f6c6f676f2e706e67" width="70%" />
  </a>
</div>

CrDroid GSI Treble
------------------

This is a GSI trebledroid with patches for specific devices, BPF bypass, firewall bypass, and much more.

------------------

Create an overlay for your device to increase compatibility with GSI.

build_overlay:

Manual method:
For creating an overlay, follow this guide: How to create an overlay https://github.com/TrebleDroid/treble_experimentations/wiki/How-to-create-an-overlay%3F?
Before submitting your overlay to the repository, make a correction using the #fix_overlay note in support group.

Semi-automatic tool:
Required Linux pc or Termux, automatically creates flashable module: https://github.com/uzbforce/treble-rro-creator

Submit your overlay to this repository: https://github.com/Doze-off/vendor_hardware_overlay

---

Verify Overlay Status

PC:
adb shell cmd overlay list --user current

Termux:
su
cmd overlay list --user current

You should see something like:
android
[x]
me.phh.treble.overlay.hotwav.w10pro

------------------

How to flash ?

🚨Test first in dsu sideloader use [DSU Sideloader](https://github.com/VegaBobo/DSU-Sideloader)

There is no universal installation method, as each device has some different commands, but the one that works best is this one

You can get vbmeta from the stock rom or from google

🟢 Clean Flash (GSI):

fastboot devices

fastboot --disable-verification flash vbmeta vbmeta.img

fastboot --disable-verity --disable-verification flash vbmeta_system vbmeta_system.img

fastboot reboot fastboot

fastboot erase system

fastboot flash system system.img

fastboot reboot recovery
→ Clear data/cache
→ Factory reset

⚠️ Error: "out of space" when flashing, use:
fastboot delete-logical-partition product

❗️If the error persists, use:
fastboot delete-logical-partition system
fastboot create-logical-partition system 0

🔴 Dirty Flash:
fastboot flash system system.img

------------------

### Support Group: [DozeOff GSI Treble](https://t.me/dozeoff_treble)

Big thanks
for @TrebleDroid for some patches

---

## 发布记录

## crDroid 13.1 | A17 QPR0 | TREBLE GSI UNOFFICIAL-signed

- 发布：2026-12-02T03:46:37Z
- 标签：`2026-12-02`
- 链接：https://github.com/Doze-off/crdroid_gsi_treble/releases/tag/2026-12-02

**Changelog:**
- Fist build release on android 17

**Note**
- Disable **Private Compute Services**
- For Firewall bypass patch (**internet acess and Wifi bug** ) Disable Treble app -> Misc -> Universal legacy-kernel BPF fallback
- for hotspot /DNS private `disable ipv4/ipv6 in apn settings use only ipv4`
- For small partitions, I recommend removing some unused VNDKs for your vendor.
- Check which VNDK your vendor uses and use the [#edit_gsi](https://t.me/dozeoff_treble/10190/32850) note in the support group to remove the unnecessary ones.

```
### system_ext/apex

Android 9 v28
Android 10 v29
Android 11 v30
Android 12 v31
Android 12L v32
Android 13 v33
Android 14 v34
```

**SUPPORT GROUP** - [LINK](https://t.me/dozeoff_treble)

---

## crDroid 12.12 | A16 QPR2 | TREBLE GSI UNOFFICIAL-signed

- 发布：2026-09-22T12:57:11Z
- 标签：`2026-09-22`
- 链接：https://github.com/Doze-off/crdroid_gsi_treble/releases/tag/2026-09-22

**for users if not boot in DSU user note [#edit_gsi](https://t.me/dozeoff_treble/10190/32850) and put this init file in system/bin
The reason for this is that some of my patches broke the DSU function on some old devices, and since I don't have a user to keep testing and testing until I figure it out, it's better if you push the working file.**

**Changelog:**
- [Add NFC AIDL SELinux rule](https://github.com/Doze-off/device_phh_treble-doze/commit/5344c87ac5b3ddd769a59257beeb4ec480a9cce2)
- [Remove custom dexopt tuning](https://github.com/Doze-off/device_phh_treble-doze/commit/225a3a49dd4d9e454ee0dc1963373139d04f6209)
- Fix IMS download URL and enqueue errors
- Add codec compatibility and screen recorder fixes and legacy mode
- Drop MTK VNDK S+ IMS selection
- Disable Vulkan and trim features
- apex compressed enabled  ( size system.img smaller)
- revert[ [dual_allocator] using jemalloc for display stack](https://github.com/Lunaris-AOSP/bionic/commit/f3ab1c1ffc0f4faaf25686dcf43e897870c1f13d) Fixes boot hang on devices affected by allocator incompatibility in
  vendor/odm.
- [Add vendor_sysfs_touch SELinux type](https://github.com/Doze-off/device_phh_treble-doze/commit/14c7484cf56712403739f582c261e6f07f7338d4)
- [properly detect oppo and realme devices for oppo setttings](https://github.com/Doze-off/treble_app-doze/commit/bafd8283426b0f201048a6a4da114cf841627f88) by @real-omar
- Reworked device tree; removed several TrebleDroid patches that broke functionality and booting on some devices.
- Add A2DP identity address toggle
- Add patch to disable safe media volume
- Add scroll-boost prop handler in treble app
- Add axion props handler in treble app
- Add patch to update lmk tweaks
- Avoid fatal crashes on AIDL composer init
- Remove reboot_on_failure from netbpfload configs
- AudioDeviceInventory: gate A2DP default codec fallback
 behind  PHH property
- [Add kawase2_fix_aliasing blur mode support](https://github.com/Doze-off/device_phh_treble-doze/commit/bf8666ae3167fcec71f61e952966f6bb5212d9f5)
- [Add ro.hwui.use_vulkan prop and handler](https://github.com/Doze-off/device_phh_treble-doze/commit/f8c55ba12a16768a910a396904b13b16e0be2eec)
- [Add renderengine prop hook; avoid SF restart](https://github.com/Doze-off/device_phh_treble-doze/commit/b22697e69df5d93b66269c2266d9ff1a4e2b83ab)
- [Enable stagefright debug and LZ4 ramdisk](https://github.com/Doze-off/device_phh_treble-doze/commit/c57d519416c6aa9a6778b1bae15499fa8de0dc66)
- [Adjust build flags and remove USB/zram boot handlers](https://github.com/Doze-off/device_phh_treble-doze/commit/de79a139edcab8e4593d8ae91d36e985cb8765da)
- [Set game default frame rate to 120Hz](https://github.com/Doze-off/device_phh_treble-doze/commit/5de7bf82461674d25354e11c673189214207c259)
- [Limit phh codec property triggers to true](https://github.com/Doze-off/device_phh_treble-doze/commit/4dbddca00a62a6dea7ef1b3bdc4389b6fa9d9ac7)

**Note**
- First boot and post-OTA are faster, background optimization is moderate, and storage usage is kept reasonable while maintaining good runtime performance on both low-end and high-end devices.
- For Firewall bypass patch (**internet acess and Wifi bug** ) Disable Treble app -> Misc -> Universal legacy-kernel BPF fallback
- Axion props disabled by default ( Treble app -> Misc -> axion props and reboot )
- Unisoc users, use option in  ( Treble app -> Misc -> fix Blank screen and reboot )
- for fix storage enable  ( Treble app -> Misc -> prefer software codecs )
- for hotspot /DNS private `disable ipv4/ipv6 in apn settings use only ipv4`
- For small partitions, I recommend removing some unused VNDKs for your vendor.
- Check which VNDK your vendor uses and use the [#edit_gsi](https://t.me/dozeoff_treble/10190/32850) note in the support group to remove the unnecessary ones.

```
### system_ext/apex

Android 9 v28
Android 10 v29
Android 11 v30
Android 12 v31
Android 12L v32
Android 13 v33
Android 14 v34
```

**SUPPORT GROUP** - [LINK](https://t.me/dozeoff_treble)

---

## crDroid 12.11 | A16  QPR2 | TREBLE GSI UNOFFICIAL-signed

- 发布：2026-06-09T03:15:00Z
- 标签：`2026-06-09`
- 链接：https://github.com/Doze-off/crdroid_gsi_treble/releases/tag/2026-06-09

**Changelog**:
- fixed hotspot

**Note**
- for fix storage enable (treble app ->misc -> prefer hardware codecs)
- For small partitions, I recommend removing some unused VNDKs for your vendor.
- Check which VNDK your vendor uses and use the #edit_gsi note in the support group to remove the unnecessary ones.

```
### system_ext/apex

Android 9 v28
Android 10 v29
Android 11 v30
Android 12 v31
Android 12L v32
Android 13 v33
Android 14 v34

```

**SUPPORT GROUP** - [LINK](https://t.me/acgsi_chat)

---

## crDroid 12.10 | A16  QPR2 | TREBLE GSI UNOFFICIAL-signed

- 发布：2026-05-30T09:30:46Z
- 标签：`2026-05-30`
- 链接：https://github.com/Doze-off/crdroid_gsi_treble/releases/tag/2026-05-30

**Changelog**:
- initial build of Android 16 QPR2

**Bug**
- hotspot wifi
- traffic indicator on some old devices

**Note**
- for fix storage enable (treble app ->misc -> prefer hardware codecs)
- for fix hotspot use [link1](https://t.me/acgsi_chat/191036)  and if u use root [link2](https://t.me/acgsi_chat/192394)
- For small partitions, I recommend removing some unused VNDKs for your vendor.
- Check which VNDK your vendor uses and use the #edit_gsi note in the support group to remove the unnecessary ones.

```
### system_ext/apex

Android 9 v28
Android 10 v29
Android 11 v30
Android 12 v31
Android 12L v32
Android 13 v33
Android 14 v34
Android 15 v35
Android 16 v36
```

**SUPPORT GROUP** - [LINK](https://t.me/acgsi_chat)

---

## crDroid 12.0 | A16 QPR0 | TREBLE GSI UNOFFICIAL-signed

- 发布：2025-08-02T20:22:55Z
- 标签：`2025-08-02`
- 链接：https://github.com/Doze-off/crdroid_gsi_treble/releases/tag/2025-08-02

**Changelog:**
- **July security patch**
- **Sync** latest source of TrebleDroid
- **Sync** latest source of crDroid
- **New treble app interface, with material3 with buttons.**
- **Added** Patch for incoming calls (**but this still depends on your vendor**).
- **Added** Patch for installing and uninstalling apps and reboots and RiL.
- **Added** Overlay for hotwav w10 pro
- **Added** overlay for samsung a23
- **Added** overlay for  Tecno Spark 8 Pro
- **Added** overlay for samsung s22 ultra
- **Added** overlay for Infinity note 40
- **Added** overlay for redmi note 12s
- **Added** more apns
- Force LTE_CA
- arm32_binder64 build
- bpf : Allow overriding kernel version (basically if you have a 4.4 kernel, 4.14 will be recognized as a 5.4 kernel by the system)
- merged pull present in treble app https://github.com/Doze-off/treble_app/pull/5

**Note**
- arm32_binder64 gapps are always broken, so there will always be only microG version

SCREENSHOTS - [LINK](https://t.me/acgsi_screenshots/464)
SUPPORT GROUP - [LINK](https://t.me/acgsi_chat)

---

## crDroid 11.6 | A15 QPR2 TREBLE GSI UNOFFICIAL-signed

- 发布：2025-06-18T04:01:26Z
- 标签：`2025-06-18`
- 链接：https://github.com/Doze-off/crdroid_gsi_treble/releases/tag/2025-06-18

**Changelog**
- added  patches sysinput for samsung  devices
- added overlay for scambug A23
- added overlay for ximi redmini note 12s
- added overlay for Infinity note 40
- Sync latest source of crDroid

**Notes**
- Build RW
- Bugs? Report to my group with logs
Other bugs you may encounter will depend especially on your vendor/kernel

SCREENSHOTS - [LINK](https://t.me/GSIs_MODs_tweaks/6/2354)
SUPPORT GROUP - [LINK](https://t.me/GSIs_MODs_tweaks)

---

## crDroid 11.5 | A15 QPR2 TREBLE GSI UNOFFICIAL-signed

- 发布：2025-05-17T17:50:12Z
- 标签：`2025-05-17`
- 链接：https://github.com/Doze-off/crdroid_gsi_treble/releases/tag/2025-05-17

Changelog:
- May security patch
- Rounded corners
- no SD card bug
- biometrics might work for you, it depends on the vendor

NOTE
There is a new build, with fixed boot on several devices, but it may not start on Samsung devices due to the lack of the ISO9660 patch. The reason I didn't apply it was because the server I'm using is under maintenance, so I was just testing and reverting patches to start with, I ended up reverting the ISO9660 patch.

SCREENSHOTS - [LINK](https://t.me/Papacu_GSI_MODs/15/1111)
SUPPORT GROUP - [LINK](https://t.me/Papacu_GSI_MODs)

---

## crDroid 11.4 QPR2 TREBLE GSI UNOFFICIAL A15

- 发布：2025-04-30T07:17:58Z
- 标签：`2025-04-30`
- 链接：https://github.com/Doze-off/crdroid_gsi_treble/releases/tag/2025-04-30

Changelog:
- Rounded corners
- AOD by default
- D2TW by default

coming soon version with gapps

IF YOU DON'T HAVE INTERNET ACCESS AND YOU HAVE AN OLD KERNEL, IT'S NOT A GSI PROBLEM, IT'S A MISSING BPF PATCH IN THE KERNE

SCREENSHOTS - [LINK](https://t.me/Papacu_GSI_MODs/15/1111)
SUPPORT GROUP - [LINK](https://t.me/Papacu_GSI_MODs)
