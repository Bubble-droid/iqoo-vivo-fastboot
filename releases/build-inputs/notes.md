# build-inputs

Build-time inputs for `tools/gsi-adapt`, `tools/recovery-patch`,
`tools/font-patch`, `tools/boot-patch` and the `pd2172f-udfps` KernelSU module
that cannot be derived from the stock OTA or GSI. Everything else is derived by
`dev/prepare-inputs.sh`.

## Download

`build-inputs.tar.gz` is rooted at the project directory. Extract it at the
repository root to populate `build/input/...`:

```sh
gh release download build-inputs --pattern build-inputs.tar.gz
tar -xzf build-inputs.tar.gz
```

`dev/prepare-inputs.sh` automatically downloads and verifies this archive. When
the local `releases/build-inputs/assets` mirror exists (git-ignored, so usually
absent in a fresh clone) it is preferred, and the release is only contacted
when the mirror is missing or fails verification.

For KernelSU (`tiann/KernelSU`), the donor TWRP
(`lingqiqi5211/twrp_device_xiaomi_taro`) and the default Porsche font
(`ayss2188/porsche-font`), `dev/prepare-inputs.sh` first fetches the pinned
upstream release asset and verifies its sha256 (the font comes from
`porsche-font-718-v4.6.0.1.zip`, member `builtin/none.ttf`). If an upstream
source fails (network error, 404, timeout, checksum mismatch or extraction
failure), it prints a warning and falls back to the local mirror when present
and then to this archive. The IMS APK and FingerprintUI dex are archive-only
and skip the upstream step.

## Assets

| File | sha256 | Source |
| --- | --- | --- |
| `build-inputs.tar.gz` | `274fc6dd8ea02b8c5ad48d194f907874dc0be62031fd154d37d39142e6a818d3` | Single deterministic archive of all inputs below; members are rooted at the project directory |

### Members inside `build-inputs.tar.gz`

| Path | sha256 | Source |
| --- | --- | --- |
| `build/input/gsi-adapt/org.codeaurora.ims.apk` | `09a72f205255a5d86b596373a4c85797decad9067beaaf7cee8df1a03d952fe8` | Qualcomm IMS stack (`org.codeaurora.ims`); archive-only |
| `build/input/recovery-patch/recovery-taro-20260906.img` | `86b2db6bca32607505a0c60fdb24d00c9ff66fc1337954e4937ade8fc0e24c23` | `lingqiqi5211/twrp_device_xiaomi_taro` release `v20260906` (TWRP 3.7.1 ramdisk); upstream first, archive backup |
| `build/input/font-patch/porsche-none.ttf` | `e2a3c093b8de331b4a6dd362a129553ab0843413451198f8c97b93d80dc73749` | `ayss2188/porsche-font` release `v4.6.0.1`, `porsche-font-718-v4.6.0.1.zip` member `builtin/none.ttf`; upstream first, archive backup |
| `build/input/udfps-fix/fpui-dex-pd2172f-a15.dex` | `80e961cf62ee59ef76c9511db1079d3747bbd5f22302e529c0a678f6d229437a` | `classes.dex` from stock `FingerprintUI.apk` (PD2172F A15); archive-only |
| `build/input/boot-patch/ksuinit-aarch64` | `365c66e5435a9ecdb3dbb23ceda2d9253568defeee3682af95220087094eff5d` | `tiann/KernelSU` release `v3.3.1` init stub (`aarch64`); upstream first, archive backup |
| `build/input/boot-patch/lkm-aarch64-android12-5.10_kernelsu.ko` | `11373ebe84e2ff1848b0e075f6ad325b96f298f19c45db5c180a48119e476256` | `tiann/KernelSU` release `v3.3.1` LKM (`android12-5.10`, arm64); upstream first, archive backup |

## Provenance

- IMS APK: signed by TrebleDroid; crDroid treats it as a platform signature.
- Donor TWRP: [lingqiqi5211/twrp_device_xiaomi_taro](https://github.com/lingqiqi5211/twrp_device_xiaomi_taro);
  `tools/recovery-patch` uses only the ramdisk/TWRP body and pins this sha256.
- Font: [ayss2188/porsche-font](https://github.com/ayss2188/porsche-font)
  release `v4.6.0.1`, extracted from `porsche-font-718-v4.6.0.1.zip`
  (sha256 `35e8dae260c841164635a47ed6cc9a78e4ea7810717d2b6ddd5f9bd8cef89eee`)
  member `builtin/none.ttf`, published unchanged; proprietary typeface,
  distributed under upstream terms.
- FingerprintUI dex: firmware-derived input; all rights remain with vivo.
- KernelSU assets: [KernelSU `v3.3.1`](https://github.com/tiann/KernelSU/releases/tag/v3.3.1),
  GPL-2.0, unmodified.
- IMS APK: archive-only; the upstream `treble.phh.me/stable/` directory is
  rolling and does not provide a pinned asset.

Not included: `framework-res.apk`, stock `recovery.img`, `aw8697_haptic.bin`,
device property snapshots and signing keys; `dev/prepare-inputs.sh` derives or
handles them separately.
