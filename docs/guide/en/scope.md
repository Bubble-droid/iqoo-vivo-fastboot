# Scope, Features and Requirements

## Scope

### Supported OTA packages

Only **official full OTAs** are supported, and they must be an extracted directory — not a zip, not an incremental package, not a `payload.bin`.

| Item | Requirement |
| --- | --- |
| Package type | Official full OTA, not incremental / differential |
| OTA type | `ota-type=BLOCK` in `META-INF/com/android/metadata`; `package-type` is normally `dota` |
| Partition layout | **A-only / single slot**; no `_a` / `_b` suffixes |
| Dynamic partition data | `*.transfer.list` (version 4) plus a complete `*.new.dat`, split `*.new.dat.1..N`, or Brotli `*.new.dat.br` |
| Physical images | `.img`, `.mbn`, `.elf`, `.bin` under `firmware-update/`, copied as-is |
| Variant directories | Optional `oem/` and `vgc/`, each with `dynamic_partitions_op_list_<variant>` |
| Required metadata | `post-version` (output directory name), `pre-device`, `post-build` |

The input directory must contain at least:

```text
META-INF/com/android/metadata
META-INF/com/google/android/updater-script
dynamic_partitions_op_list
*.transfer.list
*.new.dat  or  *.new.dat.N  or  *.new.dat.br
firmware-update/
oem/        # optional, OEM variants
vgc/        # optional, VGC variants
```

If you have a zip:

```bash
unzip -q <full-ota>.zip -d <full-ota>
```

**Quick compatibility check:**

1. The extracted directory has `dynamic_partitions_op_list`, `*.transfer.list` and `*.new.dat*`;
2. `metadata` says `ota-type=BLOCK`;
3. `firmware-update/` and `updater-script` are present;
4. Dynamic partition names have no `_a` / `_b` suffix;
5. Firmware uses Qualcomm names such as `xbl`, `abl`, `tz`, `hyp`, `devcfg`.

All five must hold before the package is a good fit for this tool.

### Image packaging and output format

- Dynamic partitions come from an Android block OTA as transfer-list + `new.dat` streams; the tool reconstructs raw partition images (ext4 or EROFS, as shipped by the vendor).
- Every dynamic partition plus the selected `oem/` and `vgc/` variants is merged by `lpmake` into one **sparse `super.img`**, sized to the target device's `super` partition.
- `boot`, `vendor_boot`, `dtbo`, `recovery`, `vm-bootsys` and similar images stay raw; by default only the fstab inside the existing LZ4 ramdisk frame is rewritten in place, without rebuilding the cpio.
- `vbmeta*` and bootloader / modem / UFS firmware are copied as-is; nothing is re-signed or repacked.
- The output also contains flash scripts, `package.env`, a SHA-256 manifest, a build report and the flash-item lists.

### Supported models and CPUs

| Item | Status |
| --- | --- |
| Tested model | iQOO 9 Pro (PD2171 family), with one Android 12 and one Android 15 full OTA; the same-generation iQOO 9 shares the layout but was not tested separately |
| CPU platform | Qualcomm Snapdragon 8 Gen 1 (SM8450) |
| Design scope | vivo / iQOO Qualcomm devices, A-only, block OTA, vivo dynamic partition layout |
| Other Snapdragon models | Untested. May work when the OTA layout, partition names and firmware mapping match, but booting is not guaranteed |
| Other Android versions | Untested. The code adapts to boot v3/v4, vendor_boot v3/v4, LZ4 and ext4 / EROFS, but only A12 / A15 were verified |
| Not supported | MediaTek (MTK), Samsung Exynos, Google Tensor; A/B or Virtual A/B devices; generic `payload.bin` OTAs |

### Missing capabilities

- **It does not flash, unlock or recover a brick.** The tool only builds and verifies a fastboot package; unlocking the bootloader, entering Fastboot and EDL recovery are up to you.
- **No incremental / differential OTAs.** A full package is required.
- **No `payload.bin` or whole-package `.bin` support.** Only extracted transfer-list + `new.dat` directories are accepted.
- **No A/B or Virtual A/B support.** There is no slot suffix, dual-slot `super` or `boot_a` / `boot_b` handling.
- **No MediaTek support.** The firmware map, `devcfg` handling and partition names are Qualcomm-specific.
- **It does not determine the `super` size automatically.** The default is 14 GiB (iQOO 9 / 9 Pro); other devices need an explicit `--device-size` or `--probe-device`.
- **Booting is not guaranteed across models or versions.** OEM / VGC identity, bootloader and anti-rollback state may differ between batches.
- **A GSI is not guaranteed to boot.** `--gsi` only replaces `system`; `vendor`, `odm` and the other partitions still come from the OTA. Logical partitions that the GSI's `skip_mount.cfg` says not to mount (for example `product` and `system_ext`) are removed from `super`, leaving that space free in `super`; `oem` is always kept because the flash script's OEM repair step writes to that logical partition. `--keep-skipped-partitions` keeps the old layout. A cross-version GSI or an insufficient kernel baseline may stop at the boot animation or lose features that need a newer kernel.
- **Anti-rollback is not bypassed.** A bootloader downgrade may be refused.
- **Data is not wiped automatically.** The flash scripts ask before rebooting and keep data by default; wiping removes all apps and files.
- **The build host is verified on Linux only.** macOS is untested; Windows is a flash-side target with no build workflow.
- **You must supply an AVB private key.** The default build re-signs the whole chain with the key given via `--avb-key`; without a key only `--keep-avb` is possible. Anyone who obtains the key can sign system images for your device.

## Features

- Rebuilds every dynamic partition: `system`, `vendor`, `product`, `system_ext`, `odm`, `vendor_dlkm`
- `--gsi` replaces the OTA `system` with a GSI image, expands sparse images, grows the logical partition when needed, recomputes and re-signs AVB, cleans known-invalid stock files (stale ART artifacts, inapplicable overlays, unusable APKs) in still-mounted OTA partitions and rebuilds affected partitions at their actual size by default (`--keep-stock-files` disables cleanup), and compares the GSI kernel baseline with the OTA `boot.img`
- `--recovery IMG` replaces the physical `recovery` partition with `IMG`, expands sparse images, checks the image against the OTA recovery partition size, and recomputes and re-signs its AVB hash footer
- `--overrides DIR` merges files into the dynamic partition images at build time, for both ext4 and EROFS, then recomputes the hashtrees and re-signs AVB
- Supports a complete `*.new.dat`, split `*.new.dat.1..N` and Brotli `*.new.dat.br` streams
- Rebuilds block images outside `super`, such as `vm-bootsys` (when the OTA provides them)
- Builds a sparse `super.img` with `lpmake` sized to the device `super` partition
- Does not touch a connected phone by default; `--probe-device` reads the real `super` size, OEM/VGC identity, devcfg type and model; when ADB cannot read the `super` size, the bootloader is queried automatically
- Adapts to both Android 12 and Android 15 firmware forms: boot v3/v4, vendor_boot v3/v4, LZ4 ramdisks, ext4 or EROFS vendor, different physical partition sets and OEM/VGC variant counts
- Adds physical partitions that only exist in newer OTAs (such as A15 `qweslicstore` and `rtice`) from `updater-script`, and generates the flash-item lists the scripts consume
- Packages and flashes only the `devcfg` image matching `ro.vivo.boot.devcfg_type` (`--devcfg-type` overrides)
- Extracts the OEM repair image for the variant placed in `super`; `--all-oem` packages every variant
- Extracts the VGC variant and places it in `super`
- Copies the bootloader, modem, xbl, tz and other physical images required by the full flash scripts
- Generates a package `README.md`, `package.env`, the platform flash scripts, the verify script, a build report and a SHA-256 manifest
- The target platform selects the scripts: `linux` / `macos` get bash, `windows` gets native PowerShell plus `.cmd`
- Optional Windows target: `--target-platform windows` with `--platform-tools-dir` bundles the Windows `adb.exe` / `fastboot.exe` under `platform-tools/`
- Masks the device serial in the build log and reports by default; `--keep-serial` opts out
- Keeps dm-verity enabled by default and re-signs `boot`, `dtbo`, `vendor_boot`, `vbmeta_system`, `vbmeta_vgc` and the top-level `vbmeta` with the private key from `--avb-key`, removing only the force-encryption flags; `--keep-avb` keeps the stock chain
- Verifies with `e2fsck`, `lpdump`, the AVB chain, script reference completeness and sparse image expansion size
- Generated files never contain the absolute path of the build machine

## Requirements

### Build host

| Tool | Purpose |
| --- | --- |
| Linux x86_64 | Build host; only Linux is verified, macOS / Windows builds are untested |
| `python3` 3.8+ | Run the converter |
| `brotli` | Decompress `*.new.dat.br` |
| `lpmake` / `lpdump` | Build and inspect `super.img` |
| `e2fsck` | Check ext4 partition images |
| `debugfs` / `resize2fs` | Modify ext4 partition images and shrink them after GSI cleanup |
| `dump.erofs` / `fsck.erofs` / `mkfs.erofs` | Read, verify and rebuild EROFS partition images |
| `aapt2` / `apksigner` | Optional: compare overlay resources and APK signatures during GSI cleanup; missing tools skip the check with a warning |
| `avbtool` | Verify and re-sign the AVB chain, recompute hashtrees; `--skip-avb` skips verification |
| `liblz4` | Recompress the vendor_boot ramdisk and EROFS fstab when patched; `--keep-avb` skips it |
| `adb` / `fastboot` | Only used for `--probe-device` / `--require-device`; also used to flash the package |
| ~25 GiB free disk | Peak usage is roughly dynamic partition total × 2 + firmware size × 2 |

Debian / Ubuntu:

```bash
sudo apt install python3 brotli android-sdk-libsparse-utils e2fsprogs liblz4-1
```

`avbtool` comes from AOSP `external/avb`; some distributions require you to add it to `PATH` yourself.

### Flash host

| Platform | Requirement |
| --- | --- |
| Linux / macOS | `bash`, Android platform-tools (`adb` / `fastboot`), USB connection |
| Windows | PowerShell 5.1+ (included with Windows 10/11), Android platform-tools, USB connection |

Packages follow the build host by default; add `--target-platform windows` when preparing a package for Windows users.
