"""Manifest, package README and human-readable build report."""

from __future__ import annotations

import json
from pathlib import Path

from common.util import fmt_size, mask_serial, sha256_file

from .constants import METADATA_SLOTS, SUPER_GROUP
from .device import DeviceInfo
from .gsi import GsiInfo
from .log import Log
from .boot import BootImage
from .recovery import RecoveryImage

# The build log is written while the manifest is generated and is therefore
# excluded, together with the manifest files themselves.  Every other file is
# covered, including the report, build.json, README and scripts.
MANIFEST_EXCLUDE = {
    "manifest.json",
    "manifest.sha256",
    "build.log",
    "meta/build.log",
}


def collect_records(out: Path) -> list[dict]:
    records: list[dict] = []
    for path in sorted(out.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(out).as_posix()
        if relative in MANIFEST_EXCLUDE:
            continue
        if relative.startswith(".raw/"):
            continue
        records.append(
            {
                "file": relative,
                "size": path.stat().st_size,
                "sha256": sha256_file(path),
            }
        )
    return records


def write_manifest(out: Path, log: Log, records: list[dict] | None = None) -> list[dict]:
    if records is None:
        records = collect_records(out)
    with (out / "manifest.sha256").open("w", encoding="utf-8") as stream:
        for record in records:
            stream.write(f"{record['sha256']}  {record['file']}\n")
    (out / "manifest.json").write_text(
        json.dumps(records, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    log(f"manifest: {len(records)} files, {fmt_size(sum(r['size'] for r in records))}")
    return records


def render_package_readme(
    package: Path,
    props: dict[str, str],
    model_regex: str,
    oem_name: str,
    vgc_name: str,
    oem_variant_count: int,
    all_oem: bool,
    device_size: int,
    target_platform: str,
    platform_tools_bundled: bool,
    avb_stripped: bool,
    gsi: GsiInfo | None = None,
    gsi_skipped: dict[str, int] | None = None,
    stock_cleanup: dict | None = None,
) -> str:
    version = props.get("post-version", props.get("post-build-incremental", "unknown"))
    device = props.get("pre-device", "unknown")
    windows = target_platform == "windows"
    dropped = gsi_skipped or {}
    oem_in_super = oem_name != "none" and "oem" not in dropped
    oem_text = (
        f"`{oem_name}`"
        if oem_in_super
        else "未写入 `super`，刷机脚本会自动跳过 OEM 修复"
    )
    if all_oem:
        oem_note = f"已打包全部 {oem_variant_count} 个 OEM 变体。"
    elif oem_variant_count:
        oem_note = (
            f"只打包了 {oem_variant_count} 个与目标设备匹配的 OEM 变体。"
            "如需要其他制式，重新构建时加 `--all-oem`。"
        )
    else:
        oem_note = "未打包 OEM 修复镜像。"
    if platform_tools_bundled:
        tools_note = "本包附带 `platform-tools/`，脚本会自动把它加入 `PATH`。"
    else:
        tools_note = (
            "本包未附带 `adb` / `fastboot`。请先安装 Android platform-tools，"
            "或把 `platform-tools/` 放到包目录，脚本会自动加入 `PATH`。"
        )

    if windows:
        requirements = (
            "- 刷机脚本是原生 PowerShell，Windows 10/11 自带的 PowerShell 5.1+ 即可。\n"
            "- 建议运行包内 `.cmd` 启动器；它会用 `-ExecutionPolicy Bypass` 调用 `.ps1`。\n"
            "- 直接运行 `.ps1` 时，如被执行策略阻止，请使用 `.cmd` 启动器。"
        )
        verify_block = (
            "```powershell\n"
            "Unblock-File .\\*.ps1\n"
            ".\\verify.cmd\n"
            "```"
        )
        flash_block = (
            "```powershell\n"
            ".\\flash.cmd        # 默认：只写 Android 分区，保留 bootloader 与 Fastboot 退路\n"
            ".\\flash-full.cmd   # 完整线刷：包含 bootloader 链与 UFS 固件，风险高\n"
            "```"
        )
        modem_block = (
            "```powershell\n"
            "$env:FLASH_SAFE_WITH_MODEM = \"1\"\n"
            ".\\flash.cmd\n"
            "```"
        )
        fix_block = (
            "```powershell\n"
            ".\\fix-oem.cmd --list\n"
            ".\\fix-oem.cmd --name <变体名>\n"
            "```"
        )
        alias_note = "`flash-safe.cmd` 是旧名称，保留为 `flash.cmd` 的兼容别名。"
        platform_note = (
            f"{tools_note}\n\n"
            "Windows 包只包含 PowerShell 脚本（`.ps1` 与 `.cmd` 启动器），"
            "不需要 Git Bash 或 WSL。"
        )
    else:
        requirements = (
            "- 刷机脚本需要 bash。Linux 与 macOS 原生可用。"
        )
        verify_block = (
            "```bash\n"
            "chmod +x ./*.sh\n"
            "./verify.sh\n"
            "```"
        )
        flash_block = (
            "```bash\n"
            "./flash.sh        # 默认：只写 Android 分区，保留 bootloader 与 Fastboot 退路\n"
            "./flash-full.sh   # 完整线刷：包含 bootloader 链与 UFS 固件，风险高\n"
            "```"
        )
        modem_block = (
            "```bash\n"
            "FLASH_SAFE_WITH_MODEM=1 ./flash.sh\n"
            "```"
        )
        fix_block = (
            "```bash\n"
            "./fix-oem.sh --list\n"
            "./fix-oem.sh --name <变体名>\n"
            "```"
        )
        alias_note = "`flash-safe.sh` 是旧名称，保留为 `flash.sh` 的兼容别名。"
        platform_note = (
            f"{tools_note}\n\n"
            "Linux 与 macOS 包只包含 bash 脚本。"
        )

    if oem_in_super:
        fix_section = f"刷完后如需更换制式：\n\n{fix_block}"
    else:
        fix_section = "本包 `super` 不含 `oem` 逻辑分区，不提供 OEM 制式更换。"

    if avb_stripped:
        avb_note = (
            "## AVB 与强制加密\n\n"
            "本包保留 dm-verity，并以构建时指定的自建 AVB 密钥重签整条校验链：\n\n"
            "- `boot.img`、`dtbo.img`：内容不变，仅重签 vbmeta 尾部\n"
            "- `vendor_boot.img`：移除 `fileencryption=`、`keydirectory=`、"
            "`metadata_encryption=` 等强制加密标记后，重算 hash footer\n"
            "- `vendor.img`：移除 `/etc/fstab.qcom` 的强制加密标记，重算 hashtree，"
            "并重建 `vbmeta_system`\n"
            "- `vbmeta_system`、`vbmeta_vgc`、`vbmeta`：以自建密钥重签，flags 保持 0\n\n"
            "本机 bootloader 拒绝 AVB 的 disable-verity / disable-verification 标记"
            "（flags=1 与 flags=3 均失败），因此 `avb=` 与 dm-verity 必须保留；"
            "修改过的分区会以自建密钥重算 hashtree，verity 仍会校验本包内容。"
            "刷机脚本按普通镜像直接写入 `vbmeta*`，不再给 fastboot 附加 "
            "`--disable-verity` / `--disable-verification`。若需要保留原厂校验，"
            "重新构建时加 `--keep-avb`。\n\n"
            "移除强制加密后，首次启动可能需要清空 `userdata`。刷机脚本在全部写入"
            "完成、重启之前会询问是否清空数据（默认保留）：确认后先用 "
            "`fastboot erase userdata` 擦除数据分区，再补擦 `metadata`、`cache`、"
            "`frp`；Android 首次开机会自行建立文件系统。旧版平台工具与部分 "
            "bootloader 对 `fastboot -w` 的 sparse 写入会卡死或留下半格式化的 "
            "`userdata`，因此不再默认使用；确需 `-w` 时设 "
            "`WIPE_WITH_FASTBOOT_W=1`。只清理"
            "数据分区，系统、boot、vendor、super、modem 与 OEM 分区保持已刷入状态。"
        )
    else:
        avb_note = (
            "## AVB 与强制加密\n\n"
            "本包保留了 OTA 原始的 AVB / dm-verity / 强制加密设置"
            "（构建时使用 `--keep-avb`）。`vbmeta*` 镜像按 OTA 原样写入，"
            "刷机脚本不附加任何禁用参数。"
        )

    if avb_stripped:
        resign_cmd = ".\\resign.cmd" if windows else "./resign.sh"
        resign_lang = "powershell" if windows else "bash"
        resign_block = (
            f"```{resign_lang}\n"
            f"{resign_cmd} boot        # 例如 Magisk / KernelSU 修补 boot.img 之后\n"
            f"{resign_cmd} --all       # 重签包内全部 AVB 镜像\n"
            "```"
        )
        resign_note = (
            "\n\n## 修改镜像后重签\n\n"
            "包内镜像使用构建密钥签名。刷机前若自行改过镜像（例如用 Magisk / "
            "KernelSU 修补 `boot.img`），原 AVB footer 已与内容不符，须先重签：\n\n"
            f"{resign_block}\n\n"
            "脚本从现有 footer 读取分区名、大小、salt、哈希算法与签名算法，"
            "重算 hash 或 dm-verity hashtree，再用你的私钥重签。私钥不在包内："
            "用 `--key` 指定，或设 `AVB_KEY`，或把 `avb.pem` 放在脚本旁。"
            "`boot`、`dtbo`、`vendor_boot` 为 hash footer；`vbmeta`、"
            "`vbmeta_system`、`vbmeta_vgc` 原地重签；从 `super` 拆出的逻辑分区"
            "会重算 hashtree，之后须用 `ota2fastboot` 重建 `vbmeta_system`。"
            "顶层 `vbmeta` 的 chain 只存公钥，不存镜像摘要，同一把密钥重签"
            "无需重建。"
        )
    else:
        resign_note = (
            "\n\n## 修改镜像后重签\n\n"
            "本包用 `--keep-avb` 构建，镜像仍由原厂密钥签名。`resign` 脚本虽已"
            "附带，但改用其他密钥会破坏原厂校验链，故不建议使用。"
        )

    nv_note = (
        "\n\n### 基带、IMEI 与 AVB\n\n"
        "AVB 重签只改动系统校验链，不涉及基带校准与 IMEI / MEID 存储。"
        "改写 fstab、重算 hashtree、替换签名密钥都不会改变 NV 分区。"
        "AVB 链覆盖 `boot`、`dtbo`、`vendor_boot`、`vendor`、"
        "`vbmeta_system` 与顶层 `vbmeta`；IMEI / MEID 所在的 `persist`、"
        "`modemst1`、`modemst2`、`fsg` 不在 OTA 包内，也不在 "
        "`flash-items-*.txt` 中，构建不生成，刷机脚本不写、不擦。"
        "清空数据只处理 `userdata`、`metadata`、`cache`、`frp`。\n\n"
        "可能影响基带或 IMEI 的操作：跨大版本只刷 Android 分区"
        "（`flash.sh` 不写 bootloader 与 modem，版本不匹配时 RIL 可能读不到）、"
        "手动擦除 `persist` / `modemst1` / `modemst2` / `fsg` / `devinfo`，"
        "以及降级触发的修复流程。A12 与 A15 之间切换应使用 "
        "`flash-full.sh`。NV 分区一旦擦除，OTA 包无法恢复 IMEI，只能依赖"
        "完整字库或 NV 备份。vivo 零售版对普通 `adb shell` 隐藏 IMEI，"
        "`getprop persist.radio.imei` 为空并不表示丢失，应以设置或 "
        "`*#06#` 为准。"
    )

    cleanup_line = ""
    if gsi is not None and stock_cleanup is not None:
        removed = stock_cleanup.get("removed") or {}
        count = removed.get("items", 0)
        if count:
            cleanup_line = (
                f"\n- 已自动清理仍挂载原厂分区中的 {count} 个文件"
                f"（{fmt_size(removed.get('bytes', 0))}），并按清理后的实际"
                "镜像大小重建受影响分区。"
            )
        else:
            cleanup_line = (
                "\n- 已检查仍挂载的原厂分区，未发现需要清理的文件。"
            )

    if gsi is None:
        gsi_note = ""
        gsi_line = ""
    else:
        gsi_line = (
            f"\n- `system` 来源: GSI `{gsi.fingerprint}` "
            f"(Android {gsi.release})"
        )
        if dropped:
            skipped_text = "、".join(
                f"`/{name}`" for name in sorted(dropped)
            )
            mount_note = (
                f"- GSI 的 `skip_mount.cfg` 声明运行时不挂载 {skipped_text}；"
                "这些分区已从 `super` 删除，释放 "
                f"{fmt_size(sum(dropped.values()))} 留作 `super` 空闲空间。"
                "运行时的 `product` / `system_ext` 等来自 GSI 内嵌副本。\n"
                "- 其余动态分区（`vendor`、`odm`、`vendor_dlkm` 等）仍来自 "
                "OTA。\n"
            )
        else:
            mount_note = (
                "- 其余动态分区（`vendor`、`product`、`system_ext`、`odm`、"
                "`vendor_dlkm`）仍来自 OTA；GSI 未声明跳过这些挂载点时不删除。\n"
            )
        gsi_note = (
            "\n## GSI\n\n"
            f"本包的 `system` 分区来自 GSI `{gsi.fingerprint}`，"
            "不是 OTA 原厂 system。\n\n"
            f"- Android: `{gsi.release}`"
            f"（SDK `{gsi.sdk if gsi.sdk is not None else 'unknown'}`）\n"
            "- 构建时已按需展开 sparse 镜像，并按 `super` 目标尺寸重算 "
            "AVB hashtree，再用包内密钥重签整条校验链。\n"
            f"{mount_note}{cleanup_line}\n"
            "- GSI 与厂商分区版本不匹配时可能无法开机；首次启动前建议清空 "
            "`userdata`。\n"
        )

    return f"""# {device} Fastboot 刷机包

- 来源 OTA: `{package.name}`
- 版本: `{version}`
- 目标机型匹配: `{model_regex or 'unknown'}`{gsi_line}
- 默认 OEM 制式: {oem_text}
- 默认 VGC 变体: `{vgc_name}`
- `super` 分区大小: {device_size} bytes ({fmt_size(device_size)})
- 目标平台: `{target_platform}`
- 生成工具: `ota2fastboot.py`

## 免责声明

- 本项目仅在 **iQOO 9 Pro** 上完成过实机刷入测试。
- 测试通过不代表其他机型可以安全刷入，也不代表同机型（其他批次、制式或系统版本）一定可以安全刷入。
- 刷机存在变砖、数据丢失等风险；请先确认包与设备匹配，并自行判断是否刷入，风险与后果自负。

## 前置条件

- 手机已解锁 Bootloader。
- 电量高于 35%，USB 数据线保持连接。
- 刷机完成后可选择清空数据；清空会丢失全部应用与文件，请先备份。
{requirements}

## 校验

刷机前先校验包内文件：

{verify_block}

`manifest.sha256` 覆盖除 `meta/build.log` 和清单文件自身以外的全部文件。

## 刷机

{flash_block}

刷机脚本会写入 `boot`、`dtbo`、`vendor_boot`、`recovery`、`vm-bootsys`、
`vbmeta*`、`super`；包内 `super` 包含 `oem` 逻辑分区时会在最后修复 OEM 身份，
不包含时自动跳过。需要连同 modem 组一起写入时：

{modem_block}

完整线刷脚本额外写入 `xbl`、`abl`、`tz`、`hyp`、`storage` 等。bootloader
写入中断可能只能靠 EDL 恢复。没有 EDL 手段时不要使用。

{alias_note}
{gsi_note}
{avb_note}{nv_note}{resign_note}

## OEM 与 VGC

- `super` 内默认 OEM: {oem_text}
- `super` 内默认 VGC: `{vgc_name}`
- {oem_note}

刷机脚本会优先读取手机当前的 OEM 身份并恢复对应镜像；无法读取时才回退到
本包默认值；`super` 不含 `oem` 分区时自动跳过 OEM 修复。

{fix_section}

## 平台说明

{platform_note}

## 刷机记录

脚本会在包目录写入 `device-info.txt`，记录刷机前的 product model、OEM、
Android 版本和包版本。它不参与 SHA-256 清单。

## 其他文件

- `firmware-update/`：所有分区镜像。
- `firmware-update/flash-items-*.txt`：刷机脚本读取的镜像清单。
- `firmware-update/oem/`：OEM 修复镜像与对应 `vbmeta_oem_*.img`。
- `meta/BUILD.md`：构建报告。
- `meta/build.json`：机器可读的构建结果。
- `meta/build.log`：构建日志；主机路径与设备序列号默认脱敏。
- `package.env`：脚本读取的包元数据。
"""


def render_build_md(
    package: Path,
    props: dict[str, str],
    device_size: int,
    device_size_source: str,
    super_parts: dict[str, int],
    oem_name: str,
    oem_note: str,
    vgc_name: str,
    vgc_note: str,
    records: list[dict],
    log: Log,
    device: DeviceInfo | None = None,
    keep_serial: bool = True,
    target_platform: str = "linux",
    oem_variant_count: int = 0,
    avb_stripped: bool = False,
    avb_patch: dict | None = None,
    gsi: GsiInfo | None = None,
    gsi_kernel: dict | None = None,
    gsi_skipped: dict[str, int] | None = None,
    overrides: dict | None = None,
    stock_cleanup: dict | None = None,
    recovery: RecoveryImage | None = None,
    boot: BootImage | None = None,
) -> str:
    del log  # kept for call-site symmetry with the other builders
    oem_in_super = oem_name != "none" and "oem" not in (gsi_skipped or {})
    lines = [
        "# Fastboot package build report",
        "",
        f"Source OTA: `{package.name}`",
        f"Target device (OTA metadata): `{props.get('pre-device', 'unknown')}`",
        f"Build fingerprint: `{props.get('post-build', 'unknown')}`",
        f"Version: `{props.get('post-version', props.get('post-build-incremental', 'unknown'))}`",
        f"Target platform: `{target_platform}`",
        "",
        "Generated by `ota2fastboot.py`.",
        "",
        "## Target device probe",
        "",
    ]
    if device is None:
        lines += [
            "No device was probed at build time (the default); the package",
            "follows the OTA metadata and the explicit command-line options.",
            "Add `--probe-device` to use the connected phone instead.",
            "",
        ]
    else:
        state = "used for this build" if device.used else "ignored for this build"
        serial = device.serial if keep_serial else mask_serial(device.serial)
        if device.bootloader:
            stage = (
                f"Probed over ADB, then the bootloader (`{serial}`), "
                f"{state}."
            )
        else:
            stage = f"Probed over ADB (`{serial}`), {state}."
        lines += [
            stage,
            "",
            "| property | value |",
            "|----------|-------|",
            f"| product | `{device.product or 'unknown'}` |",
            f"| model | `{device.model or 'unknown'}` |",
            f"| OEM identity | `{device.oem or 'unknown'}` |",
            f"| VGC identity | `{device.vgc or 'unknown'}` |",
            f"| Android | `{device.android or 'unknown'}` |",
            f"| fingerprint | `{device.fingerprint or 'unknown'}` |",
            f"| slot | `{device.slot or 'unknown'}` |",
            "| unlocked | "
            f"`{device.unlocked if device.unlocked is not None else 'unknown'}` |",
            f"| super size | "
            f"`{fmt_size(device.super_size) if device.super_size else 'unknown'}` |",
            "",
        ]
        if device.note:
            lines += [f"Model check: {device.note}.", ""]
        if device.bootloader:
            values = [
                f"`{key}={device.bootloader[key]}`"
                for key in (
                    "product",
                    "product-model",
                    "current-slot",
                    "unlocked",
                    "partition-size:super",
                )
                if device.bootloader.get(key)
            ]
            if values:
                lines += ["Bootloader variables: " + ", ".join(values) + ".", ""]
        if device.dynamic_partitions:
            lines += [
                "Dynamic partitions on the device: "
                + ", ".join(f"`{name}`" for name in device.dynamic_partitions)
                + ".",
                "",
            ]
    lines += [
        "## super.img",
        "",
        f"Device size: {device_size} bytes ({fmt_size(device_size)}), "
        f"source: {device_size_source or 'unspecified'}; "
        f"metadata slots {METADATA_SLOTS}, group `{SUPER_GROUP}`.",
        "",
        "| partition | size (bytes) |",
        "|-----------|--------------|",
    ]
    for name in sorted(super_parts):
        lines.append(f"| `{name}` | {super_parts[name]} |")

    if gsi is not None:
        kernel = gsi_kernel or {}
        dropped = gsi_skipped or {}
        lines += [
            "",
            "## GSI",
            "",
            f"Source: `{gsi.source.name}` / `{gsi.image.name}`.",
            f"Fingerprint: `{gsi.fingerprint}`.",
            f"Android: `{gsi.release}` (SDK `{gsi.sdk if gsi.sdk is not None else 'unknown'}`).",
            f"Image: {'sparse' if gsi.sparse else 'raw'}, "
            f"{gsi.filesystem or 'unknown'}, {fmt_size(gsi.data_size)} data.",
            "",
            "| item | value |",
            "|------|-------|",
            f"| required kernel | `{kernel.get('required') or 'unknown'}` |",
            f"| OTA boot kernel | `{kernel.get('firmware') or 'unknown'}` |",
            f"| kernel compatible | `{kernel.get('compatible')}` |",
            "",
        ]
        if dropped:
            freed = sum(dropped.values())
            lines += [
                "The GSI `skip_mount.cfg` tells first-stage init not to mount",
                "these partitions, so they were removed from `super`; their",
                f"space ({fmt_size(freed)}) stays free inside `super`:",
                "",
                "| partition | freed (bytes) |",
                "|-----------|---------------|",
            ]
            for name in sorted(dropped):
                lines.append(f"| `{name}` | {dropped[name]} |")
            lines += [
                "",
                "`product` and `system_ext` are served by the GSI's embedded",
                "`/system/product` and `/system/system_ext` directories.",
                "",
            ]
        else:
            lines += [
                "The GSI replaces the OTA `system` image. The other dynamic",
                "partitions stay from the OTA; none of their mount points are",
                "listed in the GSI `skip_mount.cfg`.",
                "",
            ]

    if stock_cleanup is not None:
        removed = stock_cleanup.get("removed") or {}
        items = removed.get("paths") or []
        lines += [
            "",
            "## GSI stock cleanup",
            "",
            "Stock files removed from still-mounted stock partitions before AVB",
            "re-signing; affected images were rebuilt at their actual cleaned",
            "size.",
            "",
            f"Removed {removed.get('items', 0)} paths, "
            f"{removed.get('bytes', 0)} bytes "
            f"({fmt_size(removed.get('bytes', 0))}).",
            "",
        ]
        partitions = removed.get("partitions") or {}
        if partitions:
            lines += [
                "| partition | items | bytes | categories |",
                "|-----------|-------|-------|------------|",
            ]
            for name in sorted(partitions):
                entry = partitions[name]
                categories = ", ".join(
                    f"`{key}`: {value}"
                    for key, value in sorted((entry.get("categories") or {}).items())
                )
                lines.append(
                    f"| `{name}` | {entry.get('items', 0)} | "
                    f"{entry.get('bytes', 0)} | {categories} |"
                )
            lines.append("")
        if items:
            lines += [
                "Removed paths are recorded in `meta/build.json`; each entry",
                "includes the partition, path, category, reason and size.",
                "",
            ]
        changes = stock_cleanup.get("size_changes") or {}
        for label, key in (("grown", "grown"), ("shrunk", "shrunk")):
            entries = changes.get(key) or []
            if not entries:
                continue
            lines += [
                f"Partition size changes ({label}):",
                "",
                "| partition | previous (bytes) | new (bytes) | filesystem (bytes) |",
                "|-----------|------------------|-------------|--------------------|",
            ]
            for item in entries:
                lines.append(
                    f"| `{item.get('partition', 'unknown')}` | "
                    f"{item.get('from', 0)} | "
                    f"{item.get('to', 0)} | "
                    f"{item.get('fs', 0)} |"
                )
            lines.append("")
        warnings = stock_cleanup.get("warnings") or []
        if warnings:
            lines += ["Warnings: " + "; ".join(str(item) for item in warnings), ""]

    if boot is not None:
        lines += [
            "",
            "## Boot",
            "",
            f"Source: `{boot.source.name}` / `{boot.image.name}`.",
            f"Image: {fmt_size(boot.data_size)} data, partition "
            f"{fmt_size(boot.partition_size)}.",
            f"AVB footer: {'present' if boot.signed else 'none'} "
            "(re-signed with the custom key).",
            "",
            "The flash scripts write `boot.img` as a physical partition.",
            "",
        ]

    if recovery is not None:
        lines += [
            "",
            "## Recovery",
            "",
            f"Source: `{recovery.source.name}` / `{recovery.image.name}`.",
            f"Image: {'sparse' if recovery.sparse else 'raw'}, "
            f"{fmt_size(recovery.data_size)} data, partition "
            f"{fmt_size(recovery.partition_size)}.",
            f"AVB footer: {'present' if recovery.signed else 'none'} "
            "(re-signed with the custom key).",
            "",
            "The flash scripts write `recovery.img` as a physical partition.",
            "",
        ]

    if overrides:
        partitions = overrides.get("partitions") or {}
        if partitions:
            lines += [
                "",
                "## Build-time file overrides",
                "",
                "`--overrides` merged files into these partition images before",
                "the AVB chain was rebuilt and re-signed.",
                "",
                "| partition | filesystem | files | dirs | symlinks | removed | replaced |",
                "|-----------|------------|-------|------|----------|---------|----------|",
            ]
            for name in sorted(partitions):
                item = partitions[name]
                lines.append(
                    f"| `{name}` | {item.get('fs', 'unknown')} | "
                    f"{item.get('files', 0)} | {item.get('dirs', 0)} | "
                    f"{item.get('symlinks', 0)} | {item.get('removed', 0)} | "
                    f"{item.get('replaced', 0)} |"
                )
            layout = overrides.get("layout") or {}
            if layout.get("system_as_root"):
                lines += [
                    "",
                    "The `system` image is system-as-root: paths under",
                    "`overrides/system/` were placed under the image's `system/`",
                    "directory. Paths already starting with `system/` were kept",
                    "as image paths for backward compatibility.",
                ]
            redirects = layout.get("redirects") or {}
            if redirects:
                mapping = ", ".join(
                    f"`{source}` -> `system/{source}`"
                    for source in sorted(redirects)
                )
                lines += [
                    "",
                    f"Partition redirects: {mapping}. The system image uses",
                    "root symlinks for these partitions, so their separate",
                    "logical partitions are not mounted at runtime; overrides",
                    "for them are written into the `system` image instead.",
                ]
            grown = overrides.get("grown") or []
            if grown:
                lines += [
                    "",
                    "| partition | previous partition | new partition | filesystem data |",
                    "|-----------|--------------------|---------------|-----------------|",
                ]
                for item in grown:
                    lines.append(
                        f"| `{item.get('partition', 'unknown')}` | "
                        f"{fmt_size(item.get('from', 0))} | "
                        f"{fmt_size(item.get('to', 0))} | "
                        f"{fmt_size(item.get('fs', 0))} |"
                    )
                lines += [
                    "",
                    "The filesystem column is the data area after reserving",
                    "space for the AVB hashtree and footer. A rewritten EROFS",
                    "image always reports its new filesystem size; ext4 may",
                    "only use space the partition already declares.",
                ]
            if overrides.get("grow") is False:
                lines += [
                    "",
                    "Automatic partition growth was disabled by",
                    "`--no-grow-overrides`; overrides that do not fit the",
                    "existing partition make the build fail.",
                ]
            else:
                lines += [
                    "",
                    "When the payload does not fit, the logical partition is",
                    "grown automatically within the free space of `super`,",
                    "and the new size is used for `lpmake` and AVB. Pass",
                    "`--no-grow-overrides` to fail instead of growing a",
                    "partition.",
                ]
            lines += [
                "",
                "New paths inherit the nearest existing SELinux label; overridden",
                "files keep the target label. Permissions and ownership are",
                "normalized to root:root with mode 0755/0644 (directories 0755).",
                "On EROFS, overridden existing files keep their original xattrs",
                "(including `security.capability`); on ext4 only the SELinux",
                "label is preserved.",
                "",
            ]

    lines += ["", "## AVB / verity / force-encryption", ""]
    if avb_stripped:
        if boot is not None:
            lines += [
                "dm-verity stays enabled, but the whole AVB chain is re-signed with a",
                "build-time custom key. `boot.img` is the replacement image and gets a",
                "fresh hash footer; `dtbo.img` keeps its content and only gets a new",
                "vbmeta footer; `vendor_boot.img` and `vendor.img` lose the",
                "force-encryption flags and get a freshly computed hash footer /",
                "hashtree. `vbmeta_system`, `vbmeta_vgc` and the top-level `vbmeta`",
                "are re-signed with the same key, with `flags` kept at 0.",
                "",
            ]
        else:
            lines += [
                "dm-verity stays enabled, but the whole AVB chain is re-signed with a",
                "build-time custom key. `boot.img` and `dtbo.img` keep their content",
                "and only get a new vbmeta footer; `vendor_boot.img` and `vendor.img`",
                "lose the force-encryption flags and get a freshly computed hash",
                "footer / hashtree. `vbmeta_system`, `vbmeta_vgc` and the top-level",
                "`vbmeta` are re-signed with the same key, with `flags` kept at 0.",
                "",
            ]
        patch = avb_patch or {}
        rows = []
        for name in ("boot", "vendor_boot", "vendor"):
            entry = patch.get(name)
            if not entry:
                continue
            if entry.get("entries"):
                entries = ", ".join(f"`{item}`" for item in entry["entries"])
                rows.append(
                    f"| `{name}.img` | {entries} | "
                    f"{len(entry.get('flags', []))} |"
                )
            else:
                rows.append(f"| `{name}.img` | (content preserved) | 0 |")
        if rows:
            lines += [
                "| image | fstab entries patched | encryption flags removed |",
                "|-------|-----------------------|--------------------------|",
                *rows,
                "",
            ]
        vbmeta = patch.get("vbmeta") or {}
        if vbmeta:
            signed = ", ".join(f"`{name}`" for name in vbmeta.get("signed", []))
            if signed:
                lines += [f"Re-signed with the custom key: {signed}.", ""]
            if vbmeta.get("key"):
                lines += [f"Public key: `{vbmeta['key']}`.", ""]
            if vbmeta.get("verified") is not None:
                state = "verified" if vbmeta["verified"] else "did not verify"
                lines += [f"Local `avbtool verify_image` run: {state}.", ""]
        lines += [
            "Because the AVB disable flags are rejected by this bootloader, the",
            "`avb=` and `verify`/`vverify` markers are kept and `vbmeta*` images",
            "are flashed unmodified by the scripts. Boot loader verification",
            "still runs, against the custom key and the recomputed digests.",
            "",
            "Removing force-encryption may require clearing `userdata`. After",
            "the writes the flash scripts ask whether to erase data (default:",
            "keep); a confirmed wipe calls `fastboot erase userdata` and then",
            "`metadata`, `cache` and `frp`; Android creates the filesystem on",
            "first boot. `fastboot -w` is no longer the default because some",
            "bootloaders stall on its sparse userdata write; set",
            "`WIPE_WITH_FASTBOOT_W=1` to opt in. Only data partitions are",
            "touched, so the system partitions stay as written.",
            "",
            "Baseband calibration and IMEI/MEID storage are outside the AVB",
            "chain: `persist`, `modemst1`, `modemst2` and `fsg` are not in",
            "the package and the scripts never write or erase them. Possible",
            "causes of IMEI problems are flashing only Android partitions",
            "across a major version (bootloader and modem keep the old",
            "release), erasing NV partitions by hand, or vendor repair flows",
            "on downgrade. Use `flash-full.sh` for A12 <-> A15. An empty",
            "`getprop persist.radio.imei` under `adb shell` is normal on vivo",
            "retail builds; check Settings or dial `*#06#`.",
            "",
        ]
    else:
        lines += [
            "AVB removal was disabled with `--keep-avb`. The OTA AVB metadata,",
            "dm-verity and force-encryption flags are kept, and the `vbmeta*`",
            "images are flashed unchanged.",
            "",
            "Baseband calibration and IMEI/MEID storage are not part of any",
            "image in this package: `persist`, `modemst1`, `modemst2` and",
            "`fsg` stay untouched. Cross-version flashes that write only",
            "Android partitions can still leave RIL unable to read the",
            "baseband or IMEI because the bootloader and modem keep the old",
            "release; use `flash-full.sh` for A12 <-> A15.",
            "",
        ]

    if avb_stripped:
        if target_platform == "windows":
            resign_examples = [
                "```powershell",
                ".\\resign.cmd boot        # after patching boot.img",
                ".\\resign.cmd --all       # every packaged AVB image",
                "```",
            ]
        else:
            resign_examples = [
                "```bash",
                "./resign.sh boot          # after patching boot.img",
                "./resign.sh --all         # every packaged AVB image",
                "```",
            ]
        lines += [
            "## Re-signing after local changes",
            "",
            "The package images are signed with the build key. If an image is",
            "modified afterwards (for example, `boot.img` patched by Magisk or",
            "KernelSU), its AVB footer no longer matches the content. Re-sign it",
            "before flashing:",
            "",
            *resign_examples,
            "",
            "The script reads the partition name, size, salt, hash algorithm and",
            "signing algorithm from the existing footer, recomputes the hash or",
            "dm-verity hashtree, and signs it again with your private key. Pass",
            "`--key PATH`, set `AVB_KEY`, or put `avb.pem` next to the script.",
            "The private key is not included in the package.",
            "",
            "`boot`, `dtbo` and `vendor_boot` are hash-footer images.",
            "`vbmeta`, `vbmeta_system` and `vbmeta_vgc` are re-signed in place.",
            "Extracted logical partition images (`system`, `vendor`, ...) get a",
            "new hashtree; rebuild `vbmeta_system` afterwards with `ota2fastboot`",
            "so it carries the new root digests.",
            "",
            "The top-level `vbmeta` chain stores public keys, not image digests,",
            "so it does not need to be rebuilt when the same key is used. A",
            "different key requires a full rebuild with `ota2fastboot --avb-key`.",
            "",
        ]
    else:
        lines += [
            "The `resign` script is packaged but is not useful with `--keep-avb`:",
            "the images are signed with the stock key, and re-signing them with",
            "another key would break the stock chain.",
            "",
        ]

    if target_platform == "windows":
        flashing = [
            "```powershell",
            ".\\verify.cmd     # verify manifest.sha256",
            ".\\flash.cmd      # default: Android partitions only",
            ".\\flash-full.cmd # full flash, bootloader included",
            "```",
            "",
            "Both scripts require an unlocked bootloader. `flash-full.cmd` writes",
            "the bootloader chain (`xbl`, `abl`, `tz`, `hyp`, `aop`, `devcfg`,",
            "...) and the UFS firmware. A failed bootloader write can leave the",
            "phone unbootable without EDL recovery; use `flash.cmd` when that",
            "recovery path is unavailable. `flash-safe.cmd` remains as an alias",
            "for `flash.cmd`.",
            "",
        ]
    else:
        flashing = [
            "```bash",
            "chmod +x ./*.sh",
            "./verify.sh       # verify manifest.sha256",
            "./flash.sh        # default: Android partitions only",
            "./flash-full.sh   # full flash, bootloader included",
            "```",
            "",
            "Both scripts require an unlocked bootloader. `flash-full.sh` writes",
            "the bootloader chain (`xbl`, `abl`, `tz`, `hyp`, `aop`, `devcfg`,",
            "...) and the UFS firmware. A failed bootloader write can leave the",
            "phone unbootable without EDL recovery; use `flash.sh` when that",
            "recovery path is unavailable. `flash-safe.sh` remains as an alias",
            "for `flash.sh`.",
            "",
        ]

    if oem_in_super:
        if target_platform == "windows":
            flashing += [
                "If the OEM identity is wrong after flashing, run `.\\fix-oem.cmd` and",
                "select the variant that matches the phone.",
            ]
        else:
            flashing += [
                "If the OEM identity is wrong after flashing, run `./fix-oem.sh` and",
                "select the variant that matches the phone.",
            ]
    else:
        flashing.append(
            "`super` has no `oem` partition, so OEM repair is skipped automatically."
        )

    lines += [
        "",
        f"OEM variant: `{oem_name}` ({oem_note}); in super: "
        f"{'yes' if oem_in_super else 'no'}.",
        f"VGC variant in super: `{vgc_name}` ({vgc_note}).",
        f"OEM repair variants packaged: {oem_variant_count}.",
        "",
        "## Flashing",
        "",
    ]
    lines += flashing
    lines += [
        "",
        "## Images",
        "",
        "| file | size | sha256 |",
        "|------|------|--------|",
    ]
    for record in records:
        lines.append(
            f"| `{record['file']}` | {record['size']} | `{record['sha256'][:16]}...` |"
        )
    lines += [
        "",
        "The complete file list, including scripts and this report, is in",
        "`manifest.json`; run the package verify script (`verify.sh` or",
        "`verify.cmd`) to check it.",
        "",
        "## Not included",
        "",
        f"- `{package.name}/dyn/`, `oem_zip/`: vivo dynamic-feature images that",
        "  belong under `/data/vivo-common/`, not on fastboot partitions.",
        "- `META-INF/`: OTA update-script and certificates.",
        "",
    ]
    return "\n".join(lines)
