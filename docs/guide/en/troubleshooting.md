# Safety and Troubleshooting

## Safety

- The converter **never flashes anything**; it only builds and verifies the package.
- Device probing never writes, flashes or unlocks. When needed it reboots the phone to the bootloader and then back to Android.
- The full flash scripts (`flash-full.sh` / `flash-full.cmd`) write the bootloader chain and UFS firmware. When EDL recovery is unavailable, prefer the safe scripts (`flash.sh` / `flash.cmd`).
- The safe scripts do not write `storage`, `xbl`, `xbl_config`, `abl`, `tz`, `hyp`, `aop`, `devcfg`, `keymaster`, `uefisecapp`, `uefi`, `shrm`, `cpucp`, `imagefv`, `multiimg*`, `storsec`, `featenabler`, `toolsfv` or `xbl_ramdump`.
- Flashing across versions may raise the anti-rollback counter; the device may refuse a bootloader downgrade.
- Generated packages keep dm-verity but sign the whole AVB chain with your own key; guard the `--avb-key` private key and use them only on your own device.
- Flashing can optionally wipe data after the writes; wiping removes all apps and files, so back up first.
- The bootloader must be unlocked.

## Troubleshooting

**`brotli not found`**: install `brotli`, or make sure it is in `PATH`.

**`lpmake not found`**: install `android-sdk-libsparse-utils`.

**Not enough disk space**: peak usage is roughly dynamic partition total × 2 + firmware size × 2. A large package needs about 25 GiB free.

**`dynamic_partitions_op_list not found`**: the input is not a fully extracted directory, or it is not a block OTA. Extract the official full package again.

**`unsupported ota-type`**: `metadata` is not `BLOCK`, for example a `payload.bin` A/B OTA; this tool does not support it.

**Stuck at the boot logo after flashing**: flash the older package back with `./flash.sh` (on Windows, `.\flash.cmd`), or check whether the bootloader must be updated together.

**"System corrupt" or wrong OEM identity**: run `./fix-oem.sh` (on Windows, `.\fix-oem.cmd`) and select the variant that matches the phone; rebuild with `--all-oem` if that variant was not packaged.

**Wrong `super.img` size**: pass `--device-size` explicitly, or add `--probe-device` to read the target phone. The default is 14 GiB. The converter does not read a package already installed on the host to guess the size.
