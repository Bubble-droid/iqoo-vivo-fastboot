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

`dev/prepare-inputs.sh` downloads and verifies the archive automatically.

## Assets

| File | sha256 | Source |
| --- | --- | --- |
| `build-inputs.tar.gz` | `274fc6dd8ea02b8c5ad48d194f907874dc0be62031fd154d37d39142e6a818d3` | Single deterministic archive of all inputs below; members are rooted at the project directory |

### Members inside `build-inputs.tar.gz`

| Path | sha256 | Source |
| --- | --- | --- |
| `build/input/gsi-adapt/org.codeaurora.ims.apk` | `09a72f205255a5d86b596373a4c85797decad9067beaaf7cee8df1a03d952fe8` | Qualcomm IMS stack (`org.codeaurora.ims`) |
| `build/input/recovery-patch/recovery-taro-20260906.img` | `86b2db6bca32607505a0c60fdb24d00c9ff66fc1337954e4937ade8fc0e24c23` | `taro-by-qiqi` TWRP 3.7.1 ramdisk |
| `build/input/font-patch/porsche-none.ttf` | `e2a3c093b8de331b4a6dd362a129553ab0843413451198f8c97b93d80dc73749` | Porsche Sans `none` variant |
| `build/input/udfps-fix/fpui-dex-pd2172f-a15.dex` | `80e961cf62ee59ef76c9511db1079d3747bbd5f22302e529c0a678f6d229437a` | `classes.dex` from stock `FingerprintUI.apk` (PD2172F A15) |
| `build/input/boot-patch/ksuinit-aarch64` | `365c66e5435a9ecdb3dbb23ceda2d9253568defeee3682af95220087094eff5d` | KernelSU `v3.3.1` init stub (`aarch64`) |
| `build/input/boot-patch/lkm-aarch64-android12-5.10_kernelsu.ko` | `11373ebe84e2ff1848b0e075f6ad325b96f298f19c45db5c180a48119e476256` | KernelSU `v3.3.1` LKM (`android12-5.10`, arm64) |

## Provenance

- IMS APK: signed by TrebleDroid; crDroid treats it as a platform signature.
- Donor TWRP: [lingqiqi5211/twrp_device_xiaomi_taro](https://github.com/lingqiqi5211/twrp_device_xiaomi_taro);
  `tools/recovery-patch` uses only the ramdisk/TWRP body and pins this sha256.
- Font: [ayss2188/porsche-font](https://github.com/ayss2188/porsche-font),
  published unchanged; proprietary typeface, distributed under upstream terms.
- FingerprintUI dex: firmware-derived input; all rights remain with vivo.
- KernelSU assets: [KernelSU `v3.3.1`](https://github.com/tiann/KernelSU/releases/tag/v3.3.1),
  GPL-2.0, unmodified.

Not included: `framework-res.apk`, stock `recovery.img`, `aw8697_haptic.bin`,
device property snapshots and signing keys; `dev/prepare-inputs.sh` derives or
handles them separately.
