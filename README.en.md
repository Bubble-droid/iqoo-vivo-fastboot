# iQOO / vivo OTA to Fastboot Package Builder

[中文](README.md) | **English**

`ota2fastboot.py` converts an **extracted vivo / iQOO full OTA package** (block
OTA) into a complete Fastboot package with native flash scripts for Linux /
macOS (bash) and Windows (PowerShell with `.cmd` launchers). The default entry
is the safe flash `./flash.sh` / `.\flash.cmd`; full flash is
`./flash-full.sh` / `.\flash-full.cmd`.

> **Disclaimer**
>
> This project and its generated packages have only been tested on the
> iQOO 9 Pro. A successful test does not imply other models, or other units,
> variants and firmware versions of the same model, are safe. Flashing can
> brick the device or lose data; you decide whether to flash and accept the
> risk.

## Quick start

```bash
git clone <repo>
cd <repo>
./ota2fastboot.py /path/to/<full-ota>
```

- Default output is `build/out/fastboot/<OTA name>-fastboot/`; the name comes
  from the OTA `post-version` metadata, not the source directory.
- No device is read by default. Use `--dry-run` to preview and
  `--probe-device` to read `super` size, OEM/VGC identity and model from the
  phone.
- dm-verity is kept and the AVB chain is re-signed by default, so `--avb-key`
  must point to a PEM private key (see [AVB, keys and baseband](docs/guide/en/avb.md)).
  Use `--keep-avb` to keep stock AVB.
- For Windows packages add `--target-platform windows`; the scripts become
  `verify.cmd` / `flash.cmd`.

After building:

```bash
cd build/out/fastboot/<OTA name>-fastboot
chmod +x ./*.sh
./verify.sh       # verify manifest.sha256
./flash.sh        # safe default: Android partitions only
./flash-full.sh   # full flash: bootloader and UFS firmware included
```

See [Usage](docs/guide/en/usage.md) for all options, output layout and flash
script details.

## Highlights

- Rebuilds dynamic partitions in `super.img`; handles complete, split and
  Brotli `new.dat`, plus ext4 / EROFS, boot v3/v4 and vendor_boot v3/v4.
- Supports `--gsi`, `--recovery` / `--boot` and build-time `--overrides`, with
  automatic hashtree recalculation and AVB re-signing. `--gsi` builds also
  clean stock files (stale ART artifacts, stock overlays, unusable or
  helper-only stock APKs) in still-mounted OTA partitions and rebuild affected
  images at their actual size; use `--keep-stock-files` to disable cleanup.
- Optional ADB probing for `super` size, OEM/VGC identity and model; off by
  default so builds stay reproducible.
- Generates safe, full and modem flash item lists for Linux, macOS and Windows
  target platforms.
- See [Scope](docs/guide/en/scope.md) for limits and requirements, and
  [Feature details](docs/guide/en/features.md) for the full feature list.

## Documentation

| Document | Contents |
| --- | --- |
| [Documentation index](docs/guide/en/README.md) | Entry point for all docs and subdirectories |
| [Scope, features and requirements](docs/guide/en/scope.md) | Supported OTAs, models/CPUs, features, host and flash requirements |
| [Usage](docs/guide/en/usage.md) | Quick start, output layout, flash scripts, common options, model check |
| [Feature details](docs/guide/en/features.md) | GSI, `--recovery`, `--boot`, `--overrides`, device probing, build verification |
| [AVB, keys and baseband](docs/guide/en/avb.md) | dm-verity, custom AVB chain, `dev/generate-keys.sh`, IMEI/baseband notes |
| [Build layout and developer scripts](docs/guide/en/build.md) | Repository layout, `build/` conventions, `dev/` scripts and build flow |
| [Safety and troubleshooting](docs/guide/en/troubleshooting.md) | Flashing risks, data wipe, common errors |
| [Helper tools](tools/README.md) | `ota-sync`, `font-patch`, `gsi-adapt`, `recovery-patch`, `boot-patch` |
| [KernelSU / Xposed modules](modules/README.md) | UDFPS & double-tap gesture, display color, auto-brightness, dual-cell battery info, bright screen-off fingerprint & AOD, shade/Launcher/freeform smoothness, flashlight brightness & state sync |
| [Release inputs](releases/README.md) | `build-inputs`, split firmware release and local mirror layout |
| [Development notes](docs/notes/README.md) | Archived task goals, designs, process and verification |

Chinese: [中文 README](README.md) · [中文文档索引](docs/README.md)

## Repository overview

| Path | Description |
| --- | --- |
| `ota2fastboot.py` / `ota2fastboot/` | Converter entry point and source |
| `common/` | Pure helpers shared by the converter and tools |
| `scripts/` | Bash / PowerShell flash script templates |
| `dev/` | Build, input preparation, key generation, cleanup and release sync scripts; see [dev/README.md](dev/README.md) |
| `tools/` | Standalone helper tools; see [tools/README.md](tools/README.md) |
| `modules/` | KernelSU / Xposed modules; see [modules/README.md](modules/README.md) |
| `releases/` | Local mirror of release inputs; see [releases/README.md](releases/README.md) |
| `docs/` | User guide and development notes; see [docs/guide/en/README.md](docs/guide/en/README.md) |
| `build/` | Generated inputs, scratch and outputs (git-ignored) |

See [Build layout and developer scripts](docs/guide/en/build.md) for the full
layout and `build/` conventions.

## Safety

- The converter only builds and verifies packages; it never flashes, unlocks
  or rescues a device. Device probing is read-only.
- Full flash writes the bootloader chain and UFS firmware; prefer the safe
  flash unless you have an EDL recovery path.
- The bootloader must be unlocked; cross-version flashing may trip
  anti-rollback, and wiping data deletes all files.
- Keep the AVB private key safe; leaking it lets anyone sign system images for
  your device.

More in [Safety and troubleshooting](docs/guide/en/troubleshooting.md).
