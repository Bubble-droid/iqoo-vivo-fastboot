# Build Layout, Developer Scripts and Repository Structure

## Repository layout

| Path | Description |
| --- | --- |
| `ota2fastboot.py` | Executable entry point; keeps `./ota2fastboot.py` working |
| `ota2fastboot/` | Converter source package |
| `common/` | Pure helpers shared by the converter and tools (sizes, hashes, command checks, serial masking) |
| `ota2fastboot/cli.py` | Command line arguments |
| `ota2fastboot/builder.py` | Build pipeline |
| `ota2fastboot/avb.py` | Remove force-encryption flags, re-sign the AVB chain, recompute hashtrees |
| `ota2fastboot/boot.py` | Replace the `boot` partition and validate the image against the partition size |
| `ota2fastboot/device.py` | ADB probe, automatic bootloader pass, model matching |
| `ota2fastboot/ota.py` | OTA metadata, transfer lists, op lists |
| `ota2fastboot/stream.py` | `.new.dat` extraction |
| `ota2fastboot/sparse.py` | Sparse image reading and writing |
| `ota2fastboot/super_image.py` | `super.img` build and inspection |
| `ota2fastboot/verify.py` | ext4 / AVB verification |
| `ota2fastboot/variants.py` | OEM / VGC variant selection |
| `ota2fastboot/firmware.py` | Physical image mapping |
| `ota2fastboot/package.py` | Flash scripts and `package.env` |
| `ota2fastboot/report.py` | Manifest and build report |
| `scripts/bash/common.sh` | Shared helpers for Linux / macOS flash scripts |
| `scripts/bash/flash.sh` | Default safe flash template |
| `scripts/bash/flash-full.sh` | Full flash template |
| `scripts/bash/flash-safe.sh` | Old-name compatibility alias |
| `scripts/bash/fix-oem.sh` | OEM repair template |
| `scripts/bash/verify.sh` | Package integrity verification template |
| `scripts/bash/resign.sh` | AVB re-sign template for locally modified images |
| `scripts/windows/common.ps1` | Shared helpers for Windows flash scripts |
| `scripts/windows/flash.ps1` | Default safe flash template |
| `scripts/windows/flash-full.ps1` | Full flash template |
| `scripts/windows/flash-safe.ps1` | Old-name compatibility alias |
| `scripts/windows/fix-oem.ps1` | OEM repair template |
| `scripts/windows/verify.ps1` | Package integrity verification template |
| `scripts/windows/resign.ps1` | AVB re-sign template for locally modified images |
| `scripts/windows/*.cmd` | Launchers that bypass the execution policy |
| `dev/build-gsi.sh` | Generic build wrapper: forwards `ota2fastboot` options and can run tool steps before the build; carries no device defaults |
| `dev/build-device.sh` | Example wrapper for this device: prepares the inputs, then runs gsi-adapt → recovery-patch → boot-patch → `ota2fastboot` |
| `dev/build-modules.sh` | Module build wrapper: discovers and builds every KernelSU / Xposed module under `modules/` |
| `dev/prepare-inputs.sh` | Prepares the build inputs of the `tools/` helpers: extracts from the OTA/GSI, downloads release assets, sanitises device snapshots |
| `dev/generate-keys.sh` | Generates the local AVB key and APK signing keystore (canonical metadata from git, old keys backed up) |
| `dev/clean.sh` | Removes regenerable build outputs and caches; `--resources` also cleans regenerable `build/input` but keeps device backups |
| `tools/` | Standalone helper tools; list and usage in [`tools/README.md`](../../../tools/README.md) |
| `docs/records/` | Archived task records (goals, process, conclusions, verification); index in [`docs/records/README.md`](../../records/README.md) |
| `build/` | Generated inputs, scratch files and outputs (git ignored) |

See [`dev/README.md`](../../../dev/README.md) for each script's options, dependencies and examples.

### `build/` layout

| Directory | Purpose |
| --- | --- |
| `build/input/<category>/` | Build inputs: OTA/GSI (`android/`), font, property snapshots and release assets. Prepared by `dev/prepare-inputs.sh`, git ignored |
| `build/tmp/<category>/` | Scratch space for tool unpack/pack intermediates (`font-patch`, `recovery-patch`, `boot-patch`, `gsi-adapt`, `modules`, `ota2fastboot`), removed when done |
| `build/out/fastboot/` | Default `ota2fastboot` fastboot package output |
| `build/out/patches/` | Images from recovery-patch / boot-patch; font-patch / gsi-adapt overrides go to `build/input/overrides/` as build input |
| `build/out/modules/` | KernelSU module zips and Xposed APKs for manual installation |

The `build-inputs` release publishes a single `build-inputs.tar.gz`. Its members are rooted at the project directory, so extracting it at the repository root lands in `build/input/...`. `dev/prepare-inputs.sh` verifies the archive and member digests and stages only missing inputs. Among non-derivable inputs, KernelSU, the donor TWRP and the default font are fetched from their pinned upstream releases first (the font from `ayss2188/porsche-font` release `porsche-font-718-v4.6.0.1.zip`, member `builtin/none.ttf`); any upstream failure prints a warning and falls back to the local `releases/build-inputs/assets` mirror when present (git-ignored, absent in fresh clones) and then to `build-inputs.tar.gz`. The IMS APK and FingerprintUI dex are archive-only. The stock full OTA lives in a separate `firmware-pd2172f-a15` release split into 1024 MiB parts; digests and reassembly instructions are in `releases/firmware-pd2172f-a15/notes.md`. The GSI source is the `Doze-off/crdroid_gsi_treble` release `2026-12-02`. Legacy `resources/`, `.android/` and `build/<package>/` paths remain as fallbacks but new flows no longer write to them.

Tools under `tools/` are not part of the conversion pipeline; see [`tools/README.md`](../../../tools/README.md) for the list and usage.

`dev/build-gsi.sh` is a generic wrapper with no device defaults: it forwards its arguments to `ota2fastboot` unchanged, and `--tool 'name args...'` runs `tools/<name>/<name>` before the build in command-line order, with `{package}`, `{gsi}`, `{overrides}` and `{output}` in the argument string resolved to this build's values. See the script header for a full example.

`dev/build-device.sh` is the worked example for this device: it calls `dev/prepare-inputs.sh`, runs gsi-adapt → recovery-patch → boot-patch, and hands the result to `ota2fastboot`. `font-patch` is not part of this flow; run `tools/font-patch/font-patch` separately when font overrides are needed. KernelSU / Xposed modules are built separately with `dev/build-modules.sh` (installed by hand after flashing, never baked into the OTA). `--gsi-variant GAPPS|VANILLA` (default `GAPPS`, also `GSI_VARIANT`) selects the default GSI filename and is passed to `prepare-inputs.sh`; an explicit `GSI_IMAGE` still wins. Copy it and change the defaults for your own device, OTA, GSI or font; every value can be overridden from the environment.

Use `--skip` to leave steps out of one run (repeatable or comma-separated; also available as `SKIP_STEPS`). Valid names: `prepare-inputs`, `gsi-adapt`, `recovery-patch`, `boot-patch`. Skipping a tool also drops the artifact it would produce from `ota2fastboot` (e.g. no `--recovery` when `recovery-patch` is skipped):

```bash
./dev/build-device.sh --skip gsi-adapt,recovery-patch
./dev/build-device.sh --skip prepare-inputs --skip recovery-patch
```

`dev/build-modules.sh` scans `modules/kernelsu/` and `modules/xposed/` for `build.sh` at any depth, so adding or moving a module needs no script change; `--skip` accepts a module directory name or relative path, and `SKIP_MODULES` sets the same list. Artifacts go to `build/out/modules/`; missing `javac` / `d8` / `aapt2` / `apksigner` warns and skips affected modules:

```bash
./dev/build-modules.sh --dry-run
./dev/build-modules.sh --skip brightness --skip udfps
```

`dev/prepare-inputs.sh` prepares the inputs of the `tools/` helpers: it derives what can be derived from the OTA/GSI, fetches non-derivable inputs from pinned upstream sources first, and writes everything to the git-ignored `build/input/`. Existing files with a matching digest are reused without network access; `--check` only verifies locally and `--force` forces a refresh. KernelSU, the donor TWRP and the default font are fetched from their pinned upstream releases first; if an upstream source fails (network, 404, timeout, checksum mismatch or extraction failure), the script prints a warning and falls back to the local `releases/build-inputs/assets` mirror when present (git-ignored, absent in fresh clones) and then to the `build-inputs` release archive. The IMS APK and FingerprintUI dex are archive-only. Release assets are fetched with `gh` when installed (bounded by `DOWNLOAD_TIMEOUT=300` seconds) and otherwise directly over HTTPS through Python (the repository defaults to `origin` and can be overridden with `RELEASE_REPO`). Device property snapshots are synthesised from the OTA `vendor` partition and the GSI, so no phone is needed; pass `--from-device` to read the attached device instead. Fetching the baselines is optional: `--fetch-firmware` downloads the parts from `firmware-pd2172f-a15`, reassembles/verifies and extracts the stock OTA when missing; `--fetch-gsi GAPPS|VANILLA` fetches an explicitly chosen variant from the upstream release `2026-12-02`; `--gsi-variant GAPPS|VANILLA` selects the default GSI filename (default `GAPPS`).

`dev/clean.sh` removes regenerable artifacts: by default `build/out`, `build/tmp`, legacy package files and Python caches; `--resources` also removes the inputs that `prepare-inputs.sh` downloads or derives under `build/input`, keeping `build/input/android`, `.nobackup` and `boot-device-backup*`. Run `--dry-run` and read the list before deleting; `./dev/prepare-inputs.sh` fetches the removed inputs again.

The converter can also be run as a module:

```bash
python3 -m ota2fastboot /path/to/<full-ota>
```

`pyproject.toml` provides an optional `pip install .` install. `package.env` in the generated package is written by the converter and loaded automatically by the flash scripts.
