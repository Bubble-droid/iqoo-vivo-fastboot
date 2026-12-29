# Feature Details: GSI, recovery, boot, overrides and Device Probing

## Using a GSI

`--gsi` puts the GSI `system` image into `super`; dynamic partitions the GSI does not skip still come from the OTA:

```bash
./ota2fastboot.py /path/to/<full-ota> \
    --gsi /path/to/gsi-directory-or-system.img \
    --avb-key ~/.config/iqoo-vivo-fastboot/avb.pem \
    --output build/out/fastboot/<full-ota>-gsi-fastboot
```

- **Input**: a directory (reads `system.img` and `build.prop`) or a `system.img` file. The image may be sparse or raw; sparse images are expanded with `simg2img` and copied into the build directory, so the source GSI is never modified.
- **Partition size**: with `--gsi` the `system` logical partition is sized to what the GSI actually needs (data + hashtree + 4 MiB headroom, 4 KiB aligned). The OTA's original `system` size is neither kept nor added to, so a base OTA with a large `system` no longer leaves several GiB of unused partition. `--overrides` still grows the partition when it needs more room, then the `super` total is checked again.
- **AVB**: the GSI's hashtree / footer is signed by another key. The build runs `erase_footer`, recomputes the hashtree for the target partition size, and re-signs `system`, `vbmeta_system` and the top-level `vbmeta` with `--avb-key`. Therefore `--gsi` cannot be used with `--keep-avb`.
- **Kernel baseline**: the GSI `build.prop` Android SDK is mapped to a baseline (Android 15/16 -> 5.10, Android 17+ -> 5.15) and compared with the OTA `boot.img` kernel. A lower device kernel only prints a warning and does not block the build. The baseline is a rule of thumb: an Android 17 crDroid 13.1 GSI has booted on 5.10.233 in practice, so the warning does not mean the GSI will fail, though features that need a newer kernel may be missing.
- **Unmounted partitions are dropped**: the build reads `system_ext/etc/init/config/skip_mount.cfg` from the GSI and matches logical partition mount points with AOSP glob semantics. The crDroid GSI skips `/product`, `/system_ext` and `/oem`, so `product` and `system_ext` are no longer written to `super`, leaving their space free in `super`. `oem` (about 0.9 MiB) is kept because `repair_oem` writes to it. Runtime `product` / `system_ext` come from the GSI's embedded copies. Without the file or a match the old layout is kept; `--keep-skipped-partitions` forces all OTA partitions to stay. A sparse GSI is not expanded during `--dry-run`, so it cannot be inspected and keeps every partition.
- **Data**: a GSI may not boot with incompatible vendor data or encryption state; wipe `userdata` before the first boot. The flash script asks before rebooting.

References: AOSP [GSI flashing requirements](https://source.android.com/setup/build/gsi#flashing-gsis) and the [crDroid GSI Treble README](https://github.com/Doze-off/crdroid_gsi_treble/blob/16.2/README.mkdn).

### Automatic cleanup of stock partitions under a GSI

With `--gsi`, the build cleans still-mounted stock partitions by default after extracting them and before `--overrides` and AVB re-signing; `--keep-stock-files` disables cleanup. Only paths whose invalidity can be derived from the GSI and stock image contents are removed:

- Removes precompiled stock ART artifacts under `<partition>/{app,priv-app}/**/oat` directories, keeping the APK itself.
- Removes overlay APKs whose target package is absent from both the GSI and the retained stock partitions. Overlays targeting `android` whose resources still exist in the GSI `framework-res`, and overlays whose target package exists with at least some valid resources, are kept. Resource comparison uses `aapt2`.
- Removes unusable stock APKs: `minSdkVersion` newer than the GSI SDK, platform shared-UID signature conflict, a missing required `<uses-library>`, or a package that also exists in the GSI with a different signature and a version not newer than the GSI copy. Signature comparison uses `apksigner`. When `aapt2` or `apksigner` is unavailable the corresponding check is skipped with a warning and no APK is removed on insufficient evidence.
- lib/bin files are never removed automatically. The build only scans and reports suspicious entries (missing ELF interpreter target, unresolved `DT_NEEDED`, dangling internal symlinks) to the log and `meta/build.json` under `stock_cleanup.candidates.lib_bin`, because static dependency analysis cannot reliably model APEX, VNDK and linker namespaces.
- Unmounted or already-dropped partitions, vendor HALs/firmware, `vendor_dlkm` modules, `etc` configuration and overlays that may still take effect are left alone. Explicit `--overrides` win over automatic cleanup; conflicting paths are skipped by cleanup.
- Cleanup is merged into the override removal plan. Modified partitions are rebuilt at their actual cleaned image size and shrunk to the minimum partition size required by AVB: EROFS partitions are rebuilt from a full tree, and ext4 partitions use `resize2fs -M` when available. New sizes are written back to the `super` plan and used by `lpmake`, the AVB hashtrees and the reports. `meta/BUILD.md` and `meta/build.json` record removed paths, byte counts and partition size changes. When cleanup is enabled, `--reuse-raw` is ignored and the stock partitions are extracted again.
- `--dry-run` does not extract OTA partitions and therefore cannot preview cleanup; it only logs that cleanup runs after extraction.
- Combined with `--overrides`, user additions/replacements follow the normal override rules while cleanup only appends removals. Use `--keep-stock-files` to keep every stock file.

## Replacing the recovery partition (--recovery)

`--recovery IMG` swaps the OTA physical `recovery` partition for a whole image, mirroring `--gsi`:

```bash
./ota2fastboot.py /path/to/<full-ota> \
    --recovery /path/to/recovery-patched.img \
    --avb-key ~/.config/iqoo-vivo-fastboot/avb.pem \
    --output build/out/fastboot/<full-ota>-recovery-fastboot
```

- **Input**: `IMG` is a recovery image or a directory containing `recovery.img`. Sparse images are expanded with `simg2img`; the inputs are never modified.
- **Partition size**: the OTA `recovery.img` size is treated as the physical partition size. The expanded image must fit; a smaller image is padded by the new AVB footer.
- **AVB**: the replacement gets a fresh hash footer signed with `--avb-key`; `--avb-key` is required and `--keep-avb` cannot be combined. If the top-level `vbmeta` chains recovery, that chain entry also switches to the custom key.
- **With `--no-super`**: recovery is outside `super`, so it can be replaced on its own.
- **Typical use**: build `recovery-patched.img` with `tools/recovery-patch`, then hand it to `--recovery` for the full flash package.

## Replacing the boot partition (--boot)

`--boot IMG` swaps the OTA physical `boot` partition for a whole image, mainly for
boot images carrying a boot-time patch such as KernelSU:

```bash
./ota2fastboot.py /path/to/<full-ota> \
    --boot build/out/patches/boot-patch/boot-patched.img \
    --avb-key ~/.config/iqoo-vivo-fastboot/avb.pem \
    --output build/out/fastboot/<full-ota>-ksu-fastboot
```

- **Input**: `IMG` is a boot image or a directory containing `boot.img` or
  `firmware-update/boot.img`; it must be raw, a sparse image is rejected.
- **Partition size**: the OTA `boot.img` size is the physical partition size. The
  replacement's data must fit; a smaller image is padded by the new AVB footer.
- **AVB**: the replacement gets a fresh hash footer signed with `--avb-key`;
  `--avb-key` is required and `--keep-avb` cannot be combined. The boot header v4
  signature block is copied unchanged; the bootloader verifies the AVB footer.
- **With `--gsi`**: the GSI kernel baseline check reads the replacement boot image
  instead of the OTA one.
- **Typical use**: build `boot-patched.img` with `tools/boot-patch`, then hand it
  to `--boot` for the full flash package. boot-patch signs once and the build
  signs again at the OTA partition size; this is expected.

## Build-time file overrides (--overrides)

`--overrides DIR` writes files from `DIR` into the dynamic partition images after they are extracted or built, before AVB re-signing and `super` assembly. It behaves like a Magisk module's file replacement, but the files go directly into the images and are covered by AVB.

Supported partitions:

| Partition | Filesystem on this A15 OTA | Notes |
| --- | --- | --- |
| `system` | EROFS in the OTA; ext4 after `--gsi` | Both are supported |
| `system_ext` | EROFS | |
| `product` | EROFS | |
| `vendor` | EROFS | Also receives the existing fstab patch |
| `vendor_dlkm` | EROFS | |
| `odm` | EROFS | |

Not supported: `boot`, `dtbo`, `vendor_boot`, `oem`, `vgc`, bootloader and other physical firmware partitions. Those are handled by the existing fstab / OEM / VGC logic or need the stock keys.

### Directory layout

```text
overrides/
├── remove.txt                 # optional: directories to delete, one partition/path per line
├── replace.txt                # optional: directories to replace, one partition/path per line
├── system/
│   ├── etc/fonts.xml
│   ├── bin/my-tool
│   └── fonts/
│       ├── .replace           # replace /system/fonts with this directory
│       └── Custom.ttf
├── product/
│   └── etc/permissions/foo.xml
├── vendor/
│   └── etc/.remove            # delete /vendor/etc
├── system_ext/
├── vendor_dlkm/
└── odm/
```

Rules:

- `overrides/<partition>/<path>` maps to `/<path>` inside the partition. Missing target directories are created. When the `system` image is system-as-root (its root contains `system/build.prop`), it is interpreted from the runtime view: `overrides/system/fonts/...` is written to the image's `system/fonts/...`, which is `/system/fonts/...` at runtime. Older sources that already contain `overrides/system/system/...` keep working and reach the same destination.
- `.replace` inside a directory deletes the target directory and replaces it with that directory's content. It cannot be combined with `.remove`.
- `.remove` inside a directory deletes the corresponding target directory. It must be the only entry in that directory.
- `remove.txt` / `replace.txt` use `partition/path`, for example `system/etc/preload`. Blank lines and `#` comments are ignored.
- Absolute paths, `..`, empty paths, unknown partitions, replacing or removing a partition root, and source names containing whitespace or control characters are rejected.
- A normal merge replaces existing files; existing directories are merged recursively.
- Hardlinks between override files are preserved; symlinks are written as symlinks.
- When a system-as-root image has root symlinks `/product` -> `/system/product` and `/system_ext` -> `/system/system_ext`, and those target directories exist in the `system` image, the separate logical partitions are not mounted there. `overrides/product/...` and `overrides/system_ext/...` are then redirected automatically to `system/product/...` and `system/system_ext/...`. Images whose root entries are real directories, or whose partitions mount normally, keep the old behaviour.
- Device nodes, FIFOs and sockets are rejected.
- `--resume` disables `--reuse-raw` so overrides are not applied twice; `--reuse-super` is also bypassed because partition content changed.

### Permissions and SELinux

- uid/gid are normalized to `0`.
- Directories are `0755`; regular files are `0755` when the source is executable, otherwise `0644`; symlinks are `0777`.
- Overridden existing paths keep the target's SELinux label. On EROFS they also keep the original `security.capability` and other xattrs. On ext4, only the SELinux label is kept; capability / ACL xattrs are not preserved.
- New paths are labelled from the `*_file_contexts` files inside the images. If no rule matches, the nearest existing parent label is inherited, then the partition default (`system_file` / `vendor_file`) is used.
- A newly executable file may lack a dedicated `*_exec` label. Place it on a path matched by the policy, or verify the policy first.

### AVB and build behaviour

- Changed partitions are added to `modified`; `resign_chain()` recomputes their hashtrees, rebuilds `vbmeta_system` and re-signs the top-level `vbmeta`.
- Original OTA AVB verification is skipped when overrides are present, because the chain no longer matches; the chain is rebuilt with `--avb-key` afterwards.
- `--overrides` requires `--avb-key` and cannot be combined with `--keep-avb` or `--no-super`.
- EROFS partitions use a full-tree extract, a PAX tar with xattrs, and `mkfs.erofs`; this needs extra disk space and time. If the rebuilt image is larger than the current partition, the partition grows automatically within the free space of `super`.
- When the payload does not fit, the target logical partition grows automatically. On ext4 the build first uses the space the partition already declares but the GSI image does not use, then enlarges the partition if needed. On EROFS the rebuilt image size drives the new partition size. The new sizes are written back to the build plan and used for `lpmake`, the AVB hashtrees and the final report, with space reserved for the hashtree and footer.
- Growth is limited by `--device-size` minus the `super` metadata reserve and the other logical partitions; exceeding that limit still fails. Pass `--no-grow-overrides` to disable growth and make insufficient space an immediate error.
- `meta/BUILD.md` and `meta/build.json` record the per-partition file, directory, symlink, removed and replaced counts, together with the path mapping and any partition growth.

Example:

```bash
python3 -m ota2fastboot /path/to/<full-ota> \
    --overrides ./overrides \
    --avb-key ~/.config/iqoo-vivo-fastboot/avb.pem \
    --output build/out/fastboot/<full-ota>-override-fastboot
```

Run with `--dry-run` first to inspect the override plan and partition list. Verify target paths and SELinux policy before flashing.

## Probing an ADB device (optional)

No probe happens by default. Add `--probe-device` or `--require-device` to read the connected phone. The converter accepts **ADB connections only**. A phone that is visible only in Fastboot is not probed; boot Android and enable USB debugging first. The probe never writes, flashes or unlocks anything.

| Stage | Read | Used for |
| --- | --- | --- |
| ADB | `getprop` (model, OEM/VGC identity, Android version, fingerprint, unlock state, `ro.vivo.boot.devcfg_type`), `/dev/block/mapper`, `df -k` | OEM/VGC selection, devcfg type, model check, `MODEL_REGEX`, build report |
| Automatic bootloader pass | `fastboot getvar all` (`partition-size:super`, `current-slot`, `unlocked`, ...), `fastboot oem product-model` | The `super` size and current slot that ADB cannot read; the phone is rebooted back to Android afterwards |

- Without `--probe-device`, `super` comes from `--device-size` or the 14 GiB default; OEM/VGC use the OTA auto-selection; devcfg defaults to type `0`.
- The phone is rebooted to the bootloader only when ADB cannot provide the exact `super` size and `--device-size` was not given; otherwise no reboot happens.
- If the bootloader does not appear within the timeout, or reading fails, the build continues with the ADB data and defaults.
- A device-reported `super` size, or the value read in the bootloader, takes precedence over the built-in default; an explicit `--device-size` still wins.
- When the device-reported OEM identity exists in the OTA, `--oem auto` selects it directly; VGC works the same way. When converting across Android versions the newer identity may be absent from the older OTA; the build falls back to the OTA model match and records that in the log.
- When the device model does not match the OTA `pre-device` / `hardware-device`, device data is ignored by default and the package follows the OTA metadata. `--skip-device-check` forces the device data, while `--require-device` requires a compatible ADB device.
- The device model / product values are appended to `MODEL_REGEX` in `package.env`, so the flash-time check accepts the real device.
- The probe result is written to `target_device` in `meta/build.json` and included in `meta/BUILD.md`; the serial is masked to its last four characters by default.
- The device serial is also masked in the build log; use `--keep-serial` to keep it in full.
- Rebooting to the bootloader and back takes some time; keep the USB cable connected.
- For reproducible release packages, do **not** pass `--probe-device`; pin `--device-size` instead.

## Build verification

1. `e2fsck -fn` on every ext4 image, including `oem` and `vgc`
2. `lpdump` to confirm that every dynamic partition exists in `super.img` and is not smaller than the op list declares
3. `avbtool verify_image --follow_chain_partitions` for:
   - `vbmeta` (covering `boot`, `dtbo`, `vendor_boot`, `recovery`, `vm-bootsys`)
   - `vbmeta_system` (covering all dynamic partitions)
   - `vbmeta_oem`
   - `vbmeta_vgc`

   With the default custom-key build this runs on the original OTA images before patching; the build also verifies the re-signed chain at the end and only warns on failure.
4. Flash-item lists: every required image in the generated `firmware-update/flash-items-*.txt` exists
5. The sparse image expands to exactly the requested `super` size (`--device-size`, the device probe value, or the default)
6. The SHA-256 manifest can be verified:

```bash
./verify.sh
```

```powershell
.\verify.cmd
```

The manifest covers every file except `meta/build.log` and the manifest files themselves.
