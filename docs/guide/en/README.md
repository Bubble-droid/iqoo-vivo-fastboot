# Documentation

Repository documentation lives under `docs/`. Tool, module and release details
stay in their own directories.

## User guide

| Document | Contents |
| --- | --- |
| [Scope, Features and Requirements](scope.md) | Supported OTA packages, models/CPUs, feature list, build and flash requirements |
| [Usage](usage.md) | Quick start, output layout, flash scripts, common options, model check |
| [Feature details](features.md) | GSI, `--recovery`, `--boot`, `--overrides`, device probing, build verification |
| [AVB, keys and baseband](avb.md) | dm-verity, custom AVB chain, `dev/generate-keys.sh`, IMEI/baseband notes |
| [Build layout and developer scripts](build.md) | Repository layout, `build/` conventions, `dev/` scripts and build flow |
| [Safety and troubleshooting](troubleshooting.md) | Flashing risks, data wipe, common errors |

Chinese: [中文 README](../../../README.md) · [中文文档索引](../../README.md)

## Other directories

- [Helper tools](../../../tools/README.md): `ota-sync`, `font-patch`, `gsi-adapt`, `recovery-patch`, `boot-patch`
- [KernelSU / Xposed modules](../../../modules/README.md): UDFPS, display color, auto-brightness, dual-cell battery info
- [Release inputs](../../../releases/README.md): `build-inputs` release and local mirror layout
- [Development notes](../../notes/README.md): archived task goals, designs, process and verification
