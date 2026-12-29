# Usage: Quick Start, Output Layout, Flash Scripts and Options

## Quick start

```bash
git clone <repo>
cd <repo>

./ota2fastboot.py /path/to/<full-ota>
```

The package is written to `build/out/fastboot/<OTA name>-fastboot/` by default, where `<OTA name>` comes from the OTA metadata field `post-version`, not the source directory name. For example, `.firmwares/PD2171_A_12.0.20.11.W10.V000L1-update-full` maps to `build/out/fastboot/PD2171_A_12.0.20.11.W10.V000L1-fastboot/`.

By default the converter does **not** read a connected phone, so the same OTA and flags always produce the same `super.img`. Pass `--probe-device` to read the `super` size, OEM/VGC identity or devcfg type from the current phone:

```bash
./ota2fastboot.py /path/to/<full-ota> --probe-device
```

The probe accepts **ADB connections only** (USB debugging enabled). When ADB cannot read the exact `super` size, the phone is automatically rebooted to the bootloader, the remaining data is read with `fastboot getvar`, and the phone is rebooted back to Android. The probe never writes, flashes or unlocks anything. Use `--serial` when more than one device is connected. Release packages should pin `--device-size` instead of relying on a probe.

To validate and print the plan without writing images:

```bash
./ota2fastboot.py /path/to/<full-ota> --dry-run
```

After the build, flash with the scripts that match the package target.

Linux / macOS package (the default, follows the build host):

```bash
cd build/out/fastboot/<OTA name>-fastboot
chmod +x ./*.sh

./verify.sh       # verify manifest.sha256
./flash.sh        # default: Android partitions only; bootloader and fastboot rollback path preserved
./flash-full.sh   # full flash, bootloader and UFS firmware included
```

Windows package (`--target-platform windows`):

```powershell
cd build\<OTA name>-fastboot

.\verify.cmd      # verify manifest.sha256
.\flash.cmd       # default: Android partitions only
.\flash-full.cmd  # full flash, bootloader and UFS firmware included
```

The `.cmd` launchers invoke the matching `.ps1` with `-ExecutionPolicy Bypass`, so no system policy change is needed.

After every partition is written and before the automatic reboot, the scripts ask whether to erase data (default: keep). Only `userdata`, `metadata`, `cache` and `frp` are cleared; the system partitions just written are left intact.

## Output layout

Linux / macOS package:

```text
build/out/fastboot/<OTA name>-fastboot/
├── README.md                 # package usage notes (Chinese)
├── package.env               # package title, model pattern, default OEM identity
├── flash.sh                  # default safe flash: no bootloader / storage / modem
├── flash-full.sh             # full flash
├── flash-safe.sh             # compatibility alias for flash.sh
├── fix-oem.sh                # OEM identity repair
├── verify.sh                 # verify manifest.sha256
├── resign.sh                 # recompute and re-sign AVB after image changes
├── common.sh                 # shared helpers for the scripts above
├── manifest.sha256           # package integrity manifest
├── manifest.json
├── meta/
│   ├── BUILD.md              # build report: partition table, variants, verification
│   ├── build.json            # machine-readable build result (including the device probe)
│   └── build.log             # full log; host paths and serial masked by default
└── firmware-update/
    ├── boot.img vendor_boot.img dtbo.img recovery.img vm-bootsys.img
    ├── vbmeta.img vbmeta_system.img vbmeta_vgc.img
    ├── super.img             # sparse image built by lpmake
    ├── NON-HLOS.bin dspso.bin BTFM.bin abl.elf tz.mbn xbl_s.melf ...
    └── oem/
        ├── OEM_<selected variant>.img
        └── vbmeta_oem_<selected variant>.img
```

Windows package:

```text
build/out/fastboot/<OTA name>-fastboot/
├── README.md
├── package.env
├── flash.ps1 / flash.cmd                  # default safe flash
├── flash-full.ps1 / flash-full.cmd        # full flash
├── flash-safe.ps1 / flash-safe.cmd        # compatibility alias
├── fix-oem.ps1 / fix-oem.cmd              # OEM identity repair
├── verify.ps1 / verify.cmd                # verify manifest.sha256
├── resign.ps1 / resign.cmd                # recompute and re-sign AVB after image changes
├── common.ps1                             # shared helpers
├── manifest.sha256
├── manifest.json
├── meta/
│   ├── BUILD.md
│   ├── build.json
│   └── build.log
├── platform-tools/           # optional: present with --platform-tools-dir
└── firmware-update/
    ├── ... same images as the Linux package ...
    └── oem/
        ├── OEM_<selected variant>.img
        └── vbmeta_oem_<selected variant>.img
```

`manifest.sha256` covers every file except `meta/build.log` and the manifest files themselves. `device-info.txt` is written into the package when flashing and records the pre-flash model, OEM, Android version and package version.

## Flash scripts

| Action | Linux / macOS | Windows |
| --- | --- | --- |
| Default safe flash | `flash.sh` | `flash.ps1` or `flash.cmd` |
| Full flash | `flash-full.sh` | `flash-full.ps1` or `flash-full.cmd` |
| OEM repair | `fix-oem.sh` | `fix-oem.ps1` or `fix-oem.cmd` |
| Verify the package | `verify.sh` | `verify.ps1` or `verify.cmd` |
| Re-sign after image changes | `resign.sh` | `resign.ps1` or `resign.cmd` |
| Old-name alias | `flash-safe.sh` | `flash-safe.ps1` / `flash-safe.cmd` |

After modifying an image (for example, patching `boot.img` with Magisk or KernelSU), re-sign it before flashing:

```bash
./resign.sh boot
./resign.sh --all
```

```powershell
.\resign.cmd boot
.\resign.cmd --all
```

The script reads the partition name, size, salt, hash algorithm and signing algorithm from the existing footer, recomputes the hash or dm-verity hashtree, and signs it again with your private key. The key is not packaged: pass `--key`, set `AVB_KEY`, or place `avb.pem` next to the script. `boot`, `dtbo` and `vendor_boot` are hash-footer images; `vbmeta*` is re-signed in place; logical partition images extracted from `super` get a new hashtree and require a `vbmeta_system` rebuild with `ota2fastboot`. The top-level `vbmeta` chain stores public keys, not digests, so it does not need rebuilding when the same key is used.

The safe flash writes `boot`, `dtbo`, `vendor_boot`, `recovery`, `vm-bootsys`, `vbmeta*`, `super` and repairs the OEM identity when the package `super` includes the `oem` partition (skipped automatically otherwise). Fastboot remains reachable, so an older package can be flashed back if it fails. The full flash also writes `xbl`, `abl`, `tz`, `hyp`, `storage` and the rest of the bootloader chain; an interrupted bootloader write may be unrecoverable without EDL.

`flash-safe.sh` / `flash-safe.cmd` is the old name and remains as a compatibility alias.

The modem group is skipped by default. To include it:

```bash
FLASH_SAFE_WITH_MODEM=1 ./flash.sh
```

```powershell
$env:FLASH_SAFE_WITH_MODEM = "1"
.\flash.cmd
```

OEM repair:

```bash
./fix-oem.sh --list
./fix-oem.sh --name PD2171_CN-ZH_FULL_SC_NULL
./fix-oem.sh --name BMW --yes
./fix-oem.sh --filter CT-BMW
```

```powershell
.\fix-oem.cmd --list
.\fix-oem.cmd --name PD2171_CN-ZH_FULL_SC_NULL
.\fix-oem.cmd --name BMW --yes
.\fix-oem.cmd --filter CT-BMW
```

By default only the OEM variant used in `super` is packaged. Add `--all-oem` at build time to keep every variant.

## Common options

| Option | Description |
| --- | --- |
| `--output DIR` | Output directory |
| `--oem NAME\|auto\|none` | OEM variant placed in `super`. Default `auto`: uses the `--probe-device` identity, otherwise a matching `FULL_SC` variant from the OTA |
| `--vgc NAME\|auto\|none` | VGC variant placed in `super`. Default `auto`: uses the `--probe-device` identity, otherwise `V000` |
| `--device-size SIZE` | Device `super` partition size. Default `15032385536` (14 GiB, iQOO 9 / 9 Pro); `--probe-device` uses the phone value |
| `--gsi PATH` | Replace `system` with a GSI: `PATH` is a `system.img` or a directory containing it. Sparse images are expanded, the logical `system` partition grows when needed, and the hashtree / AVB chain is re-signed; requires `--avb-key` and cannot be combined with `--keep-avb` |
| `--keep-skipped-partitions` | With `--gsi`: keep OTA logical partitions (including `oem`) that `skip_mount.cfg` says not to mount instead of dropping them |
| `--keep-stock-files` | With `--gsi`: disable automatic cleanup of stock files (stale ART artifacts, stock overlays, unusable or helper-only stock APKs) in still-mounted OTA partitions; enabled by default |
| `--recovery IMG` | Replace the physical `recovery` partition with `IMG`: a recovery image or a directory containing `recovery.img`. Sparse images are expanded, the image is checked against the OTA recovery partition size, and its AVB hash footer is recomputed and re-signed; requires `--avb-key` and cannot be combined with `--keep-avb` |
| `--boot IMG` | Replace the physical `boot` partition with `IMG`: a boot image or a directory containing `boot.img`. The image is checked against the OTA boot partition size, and its AVB hash footer is recomputed and re-signed; requires `--avb-key` and cannot be combined with `--keep-avb` |
| `--overrides DIR` | Build-time file overrides: `DIR` contains `system/`, `system_ext/`, `product/`, `vendor/`, `vendor_dlkm/` and/or `odm/`; `.replace` / `.remove` markers and top-level `remove.txt` / `replace.txt` are supported. Changed partitions get fresh hashtrees and a re-signed AVB chain; requires `--avb-key` and cannot be combined with `--keep-avb` or `--no-super` |
| `--no-grow-overrides` | With `--overrides`: do not grow a logical partition to fit the payload; fail instead when the free space is too small |
| `--devcfg-type auto\|0\|1` | `0` packages `devcfg.mbn`, `1` packages `devcfg_overlay1.mbn`; `auto` reads `ro.vivo.boot.devcfg_type` when probing, otherwise uses `0` |
| `--serial SERIAL` | ADB device serial for `--probe-device`; default is the first ADB device |
| `--keep-serial` | Keep the full device serial in the reports and log; default keeps only the last four characters |
| `--all-oem` | Package every OEM repair variant from the OTA; default keeps only the variant placed in `super` |
| `--target-platform PLATFORM` | Package target: `linux`, `windows` or `macos`; default follows the build host. `linux` / `macos` get bash scripts, `windows` gets PowerShell plus `.cmd` |
| `--platform-tools-dir DIR` | Windows target only: copy `adb.exe` / `fastboot.exe` from this directory into `platform-tools/`; omitted means skip |
| `--probe-device` | Read a connected phone (ADB, then the bootloader when needed) and use its `super` size, OEM/VGC identity, devcfg type and model; off by default |
| `--require-device` | Same as `--probe-device`, and fail when no compatible device is connected |
| `--no-device` | Legacy no-op; no probe happens by default |
| `--skip-device-check` | With `--probe-device`, use the phone even when it does not match the OTA |
| `--scripts-dir DIR` | Script template root containing `bash/` and `windows/`; default `scripts/` in the repository |
| `--dry-run` | Parse, validate and print the plan only |
| `--resume` | Keep an existing output directory and continue |
| `--reuse-raw` | With `--resume`: skip extraction when a partition image already has the expected size |
| `--reuse-super` | With `--resume`: skip `lpmake` when `super.img` matches |
| `--keep-raw` | Keep intermediate images under `build/out/fastboot/<name>/.raw/` |
| `--avb-key FILE` | PEM private key used to re-sign the AVB chain and recompute hashtrees for modified partitions; required unless `--keep-avb` is given |
| `--keep-avb` | Keep the OTA AVB / dm-verity / force-encryption settings |
| `--skip-fsck` / `--skip-avb` | Skip the corresponding check; not recommended |
| `--no-super` / `--no-scripts` | Generate only part of the package, for debugging |
| `--force` | Delete a non-empty output directory and rebuild |

Examples:

```bash
# Default: re-sign the AVB chain and drop force-encryption (needs a PEM key)
./ota2fastboot.py /path/to/<full-ota> --avb-key ~/avb/testkey.pem

# Select an OEM variant explicitly
./ota2fastboot.py /path/to/<full-ota> --avb-key ~/avb/testkey.pem \
    --oem PD2172C_CN-ZH_FULL_SC_CT-BMW

# Keep the stock AVB chain and force-encryption (no key needed)
./ota2fastboot.py /path/to/<full-ota> --keep-avb

# Continue after an interruption
./ota2fastboot.py /path/to/<full-ota> --avb-key ~/avb/testkey.pem \
    --resume --reuse-raw --reuse-super

# Other devices: set the super size (bytes, or a value such as 14GiB)
./ota2fastboot.py /path/to/<full-ota> --avb-key ~/avb/testkey.pem \
    --device-size 8GiB

# Probe one specific ADB device and require it to exist and match the OTA
./ota2fastboot.py /path/to/<full-ota> --avb-key ~/avb/testkey.pem \
    --probe-device --serial <serial> --require-device

# Windows target with bundled platform-tools
./ota2fastboot.py /path/to/<full-ota> \
    --target-platform windows \
    --platform-tools-dir /path/to/platform-tools

# Replace system with a GSI (directory or system.img)
./ota2fastboot.py /path/to/<full-ota> \
    --gsi /path/to/aosp_arm64-exp-...-59a822d9 \
    --avb-key ~/.config/iqoo-vivo-fastboot/avb.pem

# Merge build-time file overrides, then re-sign AVB and rebuild super
./ota2fastboot.py /path/to/<full-ota> \
    --overrides ./overrides \
    --avb-key ~/.config/iqoo-vivo-fastboot/avb.pem

# Replace the stock recovery (for example the output of tools/recovery-patch)
./ota2fastboot.py /path/to/<full-ota> \
    --recovery /path/to/recovery-patched.img \
    --avb-key ~/.config/iqoo-vivo-fastboot/avb.pem

# Replace the boot image (for example the output of tools/boot-patch)
./ota2fastboot.py /path/to/<full-ota> \
    --boot /path/to/boot-patched.img \
    --avb-key ~/.config/iqoo-vivo-fastboot/avb.pem

# Keep every OEM repair variant in the package
./ota2fastboot.py /path/to/<full-ota> --all-oem
```

## Model check

The converter derives the model list from the OTA metadata fields `pre-device` and `hardware-device` and writes it to `MODEL_REGEX` in `package.env`. When a compatible device is probed at build time, its model / product values are appended as well. The flash scripts read `fastboot oem product-model` from the phone and compare it.

To skip the check when you are certain:

```bash
SKIP_MODEL_CHECK=1 ./flash.sh
```

```powershell
$env:SKIP_MODEL_CHECK = "1"
.\flash.cmd
```
