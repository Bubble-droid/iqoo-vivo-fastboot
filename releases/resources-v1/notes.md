# resources-v1

Build-time inputs for `tools/gsi-adapt`, `tools/recovery-patch`,
`tools/font-patch`, `tools/boot-patch` and the `pd2172f-udfps` KernelSU module
that are device independent but cannot be derived from the stock OTA or the GSI
image.

Everything else is derived on demand by `dev/prepare-inputs.sh`; see
`tools/gsi-adapt/README.md` and `tools/recovery-patch/README.md`.

## Download

This release publishes a single archive, `resources-v1.tar.gz`. Its members are
paths rooted at the project directory, so extract it there and the inputs land
in `build/input/...`:

```sh
# with gh installed, from the repository root:
gh release download resources-v1 --pattern resources-v1.tar.gz
tar -xzf resources-v1.tar.gz
ls build/input/font-patch/porsche-none.ttf
```

`dev/prepare-inputs.sh` downloads and verifies this archive automatically; you
do not need to extract it manually for a normal build.

## Assets

| File | sha256 | Source |
| --- | --- | --- |
| `resources-v1.tar.gz` | `d350c149f4efa7553596fd0dca890db3e0edb73a53ff31177cbddf77a4a7069b` | Single deterministic archive of all inputs below; members are rooted at the project directory |

### Members inside `resources-v1.tar.gz`

Each row is a member path relative to the project root and the sha256 of the
extracted file. `dev/prepare-inputs.sh` and `dev/release-sync.sh` verify these.

| Path | sha256 | Source |
| --- | --- | --- |
| `build/input/gsi-adapt/org.codeaurora.ims.apk` | `09a72f205255a5d86b596373a4c85797decad9067beaaf7cee8df1a03d952fe8` | Qualcomm IMS stack (`org.codeaurora.ims`) that TrebleApp downloads and installs on the GSI |
| `build/input/recovery-patch/recovery-taro-20260906.img` | `86b2db6bca32607505a0c60fdb24d00c9ff66fc1337954e4937ade8fc0e24c23` | `taro-by-qiqi` TWRP 3.7.1 ramdisk, donor for `tools/recovery-patch` |
| `build/input/font-patch/porsche-none.ttf` | `e2a3c093b8de331b4a6dd362a129553ab0843413451198f8c97b93d80dc73749` | Default `font-patch` font: Porsche Sans, from [ayss2188/porsche-font](https://github.com/ayss2188/porsche-font) |
| `build/input/udfps-fix/fpui-dex-pd2172f-a15.dex` | `80e961cf62ee59ef76c9511db1079d3747bbd5f22302e529c0a678f6d229437a` | `classes.dex` extracted from the stock `FingerprintUI.apk`, used by the `pd2172f-udfps` KernelSU module (UDFPS enroll/unlock on PD2172F GSI) |
| `build/input/boot-patch/ksuinit-aarch64` | `365c66e5435a9ecdb3dbb23ceda2d9253568defeee3682af95220087094eff5d` | KernelSU `v3.3.1` init stub for `aarch64`, loaded as `init` by `tools/boot-patch` |
| `build/input/boot-patch/lkm-aarch64-android12-5.10_kernelsu.ko` | `11373ebe84e2ff1848b0e075f6ad325b96f298f19c45db5c180a48119e476256` | KernelSU `v3.3.1` LKM for KMI `android12-5.10` (arm64), installed as `kernelsu.ko` |

## Provenance

### org.codeaurora.ims.apk

Package `org.codeaurora.ims`, signed by the TrebleDroid key
(`CN=TrebleDroid, O=TrebleDroid`, SHA-256 `9f6b1fac…`). The crDroid GSI treats
that signature as a platform signature, so the package becomes privileged even
when installed under `product/app`.

### recovery-taro-20260906.img

Third-party TWRP 3.7.1 for SM8450 `taro`, built by
[lingqiqi5211/twrp_device_xiaomi_taro](https://github.com/lingqiqi5211/twrp_device_xiaomi_taro).
`tools/recovery-patch` uses it only as the ramdisk/TWRP body donor and replaces
the kernel with the stock A15 recovery kernel; the profile pins this exact
sha256 and refuses any other image.

### porsche-none.ttf

Porsche Sans, distributed as the `none` (no colon in the clock) variant of the
Porsche font module:

- [ayss2188/porsche-font](https://github.com/ayss2188/porsche-font) — the
  Magisk / KernelSU / APatch font module and its release packaging.
- [ayss2188/custom-font-switcher](https://github.com/ayss2188/custom-font-switcher)
  — the font switcher that imports and applies these modules.

The file is published here unchanged, so `dev/prepare-inputs.sh` can prepare a
build without cloning the module. All credit belongs to its authors.

Note: Porsche Sans is a proprietary typeface. Neither upstream repository
declares a license for the font itself, and the font's own `name` table reads
`PorscheSans-Regular`. Treat this asset as redistributed under the same terms
as the upstream project, and do not assume it is free for commercial use.

### fpui-dex-pd2172f-a15.dex

The single `classes.dex` from the stock `FingerprintUI.apk` of the iQOO 9 Pro
(PD2172F) firmware base `PD2172F_EX_A_15.3.19.0.W30.V000L1` (Android 15).
It is firmware-derived, not device-specific: any PD2172F on that firmware base
yields the same file; no device identity or key is involved.

The `pd2172f-udfps` KernelSU module reflects `H1.c` from this dex to send HIDL
command `32534` to the vivo fingerprint HAL, which the GSI otherwise never
sends. The asset name intentionally omits the firmware base so a replacement
keeps the same download URL; `dev/prepare-inputs.sh` records the source base
in `FPUI_BASE` and pins the exact bytes with `FPUI_SHA256`.

Caveat: `H1.c` is an obfuscated class name. A firmware major upgrade may rename
it, requiring a freshly extracted dex and a new sha256. The file is redistributed
here as a firmware-derived input for the fix; all rights to the original
`FingerprintUI.apk` remain with vivo.

### ksuinit-aarch64 / lkm-aarch64-android12-5.10_kernelsu.ko

Both files come from the upstream
[KernelSU `v3.3.1` release](https://github.com/tiann/KernelSU/releases/tag/v3.3.1)
and match the files already inside the patched boot ramdisk of the test device
(PD2172F, kernel `5.10.233-android12-9`). `tools/boot-patch` installs them as
`init` and `kernelsu.ko`; the LKM name encodes the KMI, so a device on another
KMI needs a different asset. GPL-2.0, redistributed unmodified.

## Not here

- `framework-res.apk` — extracted from the GSI with `debugfs`/`dump.erofs`.
- stock `recovery.img` — lives in the OTA under `firmware-update/`.
- `aw8697_haptic.bin` — extracted from the stock `vendor` partition.
- device `getprop` snapshots — synthesised from the OTA/GSI, or captured from
  the running device and sanitised.
- AVB and overlay signing keys — never distributed.

## Verify

```sh
python3 dev/release-archive.py verify resources-v1.tar.gz \
  d350c149f4efa7553596fd0dca890db3e0edb73a53ff31177cbddf77a4a7069b \
  '09a72f205255a5d86b596373a4c85797decad9067beaaf7cee8df1a03d952fe8  build/input/gsi-adapt/org.codeaurora.ims.apk' \
  '86b2db6bca32607505a0c60fdb24d00c9ff66fc1337954e4937ade8fc0e24c23  build/input/recovery-patch/recovery-taro-20260906.img' \
  'e2a3c093b8de331b4a6dd362a129553ab0843413451198f8c97b93d80dc73749  build/input/font-patch/porsche-none.ttf' \
  '80e961cf62ee59ef76c9511db1079d3747bbd5f22302e529c0a678f6d229437a  build/input/udfps-fix/fpui-dex-pd2172f-a15.dex' \
  '365c66e5435a9ecdb3dbb23ceda2d9253568defeee3682af95220087094eff5d  build/input/boot-patch/ksuinit-aarch64' \
  '11373ebe84e2ff1848b0e075f6ad325b96f298f19c45db5c180a48119e476256  build/input/boot-patch/lkm-aarch64-android12-5.10_kernelsu.ko'
```
