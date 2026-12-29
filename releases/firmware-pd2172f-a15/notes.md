# firmware-pd2172f-a15

Stock full OTA firmware for vivo / iQOO PD2172F (iQOO 9 Pro), Android 15
(`PD2172F_EX_A_15.3.19.0.W30.V000L1`). The original update archive is split
into 1024 MiB parts so every asset stays below GitHub's 2 GiB limit. This
release is separate from `build-inputs`; the extracted tree is the OTA input
for `ota2fastboot` and `dev/prepare-inputs.sh`.

## Download

`dev/prepare-inputs.sh --fetch-firmware` downloads all parts, verifies the
reassembled archive and extracts it to
`build/input/android/firmwares/update-full/PD2172F_EX_A_15.3.19.0.W30.V000L1-update-full/`.

Manual download and reassembly:

```sh
gh release download firmware-pd2172f-a15 --pattern 'pd2172f-a15.part-*'
cat pd2172f-a15.part-* > PD2172F_EX_A_15.3.19.0.W30.V000L1-update-full.zip
sha256sum PD2172F_EX_A_15.3.19.0.W30.V000L1-update-full.zip
```

The reassembled archive must match the whole-archive digest below. Place it in
`build/input/android/firmwares/update-full/` and run
`./dev/prepare-inputs.sh --fetch-firmware` to extract it.

## Assets

| File | Size | sha256 |
| --- | --- | --- |
| `pd2172f-a15.part-000` | 1073741824 | `d41be6fc819095bdc44ef7f2d31af1be16305fb3ee65b5a88ac381777286c747` |
| `pd2172f-a15.part-001` | 1073741824 | `8a2b24b61733ab0b25005cfb2accdd4192a8140b64ed5f7cf217fb0ab2e08563` |
| `pd2172f-a15.part-002` | 1073741824 | `b87b664e47913f042757398066a21f33e49e8e531b652a7eeeb8e0121cf677e6` |
| `pd2172f-a15.part-003` | 1073741824 | `00889281aac9e96be14a15e4d6f580bc89953241fe132d8083c724e989eec1ce` |
| `pd2172f-a15.part-004` | 1073741824 | `c35f9818d6fbd97634a3d084f4bc28a9769f3bb314a1906ea12ff77fd74f062d` |
| `pd2172f-a15.part-005` | 1073741824 | `6e8a616ebfd21262428465d68b614734d5d4dbf4ab0dc2d57bfd268f6e7bfb19` |
| `pd2172f-a15.part-006` | 380485336 | `788f317e67847e850a92ad42333a96555ba9eeb482c89aaeaa5acc6343bd6528` |

Reassembled archive:

| File | Size | sha256 |
| --- | --- | --- |
| `PD2172F_EX_A_15.3.19.0.W30.V000L1-update-full.zip` | 6822936280 | `9a6ed360aa11fc7df1aed5903178f2b2b738e3755f06959717c79466ce5dadb6` |

## Provenance

- Stock vivo / iQOO PD2172F Android 15 full OTA update archive; all rights
  remain with the manufacturer. The bytes are unchanged apart from splitting
  into parts; concatenating the parts restores the original archive digest.
