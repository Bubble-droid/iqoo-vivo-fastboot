"""Command-line entry point for boot-patch."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

from common.util import parse_size, prune_empty_dirs, sha256_file, fmt_size

from . import __version__
from .bootimg import (
    avb_info,
    footer_props,
    has_avb_footer,
    repack,
    require_tools,
    sign_hash_footer,
    unpack,
    verify,
)
from .errors import BootPatchError
from .kernel import KernelInfo, check_compatible, kernel_info, validate_image
from .log import Log
from .patch import patch_tree, validate_asset
from .ramdisk import compress, decompress, detect_format, extract, pack

DEFAULT_AVB_ALGORITHM = "SHA256_RSA2048"
DEFAULT_AVB_SALT = "d00df00d"
DEFAULT_PARTITION_NAME = "boot"
RESOURCE_INIT = "ksuinit-{arch}"
RESOURCE_MODULE = "lkm-{arch}-{kmi}_kernelsu.ko"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="boot-patch",
        description=(
            "Inject the KernelSU LKM into a GKI boot image, optionally replace "
            "the kernel, and re-sign the AVB footer. The tool only writes an "
            "image, hash and report; it never flashes the device."
        ),
    )
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument(
        "--boot",
        type=Path,
        required=True,
        help="input boot.img, or an OTA directory containing boot.img / firmware-update/boot.img",
    )
    parser.add_argument("--output", type=Path, required=True, help="output boot image")
    parser.add_argument(
        "--kernel",
        type=Path,
        help="optional replacement kernel Image; must use the same KMI as the input boot image",
    )
    parser.add_argument(
        "--avb-key",
        type=Path,
        help=(
            "AVB private key (PEM); defaults to "
            "${XDG_CONFIG_HOME:-~/.config}/iqoo-vivo-fastboot/avb.pem"
        ),
    )
    parser.add_argument(
        "--no-sign",
        action="store_true",
        help="skip the AVB footer; the output cannot boot on a locked-verity chain",
    )
    parser.add_argument(
        "--partition-size",
        type=parse_size,
        help="AVB partition size; defaults to the input image's footer or file size",
    )
    parser.add_argument(
        "--partition-name",
        help=f"AVB partition name (default: input footer or {DEFAULT_PARTITION_NAME})",
    )
    parser.add_argument(
        "--avb-algorithm",
        default=None,
        help=f"AVB signing algorithm (default: input footer or {DEFAULT_AVB_ALGORITHM})",
    )
    parser.add_argument(
        "--salt",
        default=None,
        help=f"AVB hash salt in hex (default: input footer or {DEFAULT_AVB_SALT})",
    )
    parser.add_argument(
        "--ksu-init",
        type=Path,
        help="KernelSU init stub; defaults to the resource named ksuinit-<arch>",
    )
    parser.add_argument(
        "--ksu-module",
        type=Path,
        help="KernelSU LKM; defaults to the resource named lkm-<arch>-<kmi>_kernelsu.ko",
    )
    parser.add_argument(
        "--resources",
        type=Path,
        help="resource directory (default: build/input/boot-patch)",
    )
    parser.add_argument(
        "--arch",
        help="KernelSU asset architecture (default: detect from the kernel Image)",
    )
    parser.add_argument(
        "--kmi",
        help="override the KMI used to pick the KernelSU LKM (for example android12-5.10)",
    )
    parser.add_argument(
        "--allow-kmi-mismatch",
        action="store_true",
        help="allow --kernel with a different KMI or architecture (dangerous)",
    )
    parser.add_argument(
        "--boot-signature",
        type=Path,
        help="boot header v4 signature block to append instead of the input's",
    )
    parser.add_argument(
        "--no-boot-signature",
        action="store_true",
        help="drop the boot header v4 signature block",
    )
    parser.add_argument("--report", type=Path, help="markdown report path")
    parser.add_argument("--work-dir", type=Path, help="temporary directory")
    parser.add_argument("--keep-work", action="store_true", help="keep the unpacked ramdisk tree")
    parser.add_argument("--dry-run", action="store_true", help="validate inputs and print the plan")
    parser.add_argument("--json", action="store_true", help="print a machine-readable summary")
    parser.add_argument("--force", action="store_true", help="overwrite --output and its report")
    parser.add_argument("--verbose", action="store_true", help="print per-file details")
    return parser


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[3]


def _default_resources() -> Path:
    new = _repo_root() / "build" / "input" / "boot-patch"
    legacy = _repo_root() / "resources" / "boot-patch"
    return new if new.exists() else legacy


def _default_avb_key() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "iqoo-vivo-fastboot" / "avb.pem"


def _default_work_dir() -> Path:
    base = _repo_root() / "build" / "tmp" / "boot-patch"
    base.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=f"{int(time.time())}-{os.getpid()}-", dir=base))


def find_boot_image(path: Path) -> Path:
    if path.is_file():
        return path
    if not path.is_dir():
        raise BootPatchError(f"boot path not found: {path}")
    for relative in ("boot.img", "firmware-update/boot.img"):
        candidate = path / relative
        if candidate.is_file():
            return candidate
    raise BootPatchError(
        f"{path}: no boot.img or firmware-update/boot.img in this directory"
    )


def _read_signature(path: Path) -> bytes:
    data = path.read_bytes()
    if not data.startswith(b"AVB0"):
        raise BootPatchError(f"{path}: not an AVB boot signature block")
    return data


def _resolve_resource(
    explicit: Path | None, resources: Path, name: str, label: str
) -> Path:
    if explicit is not None:
        return explicit
    path = resources / name
    if not path.is_file():
        raise BootPatchError(
            f"{label} not found: {path}; run ./dev/prepare-inputs.sh or pass an explicit path"
        )
    return path


def _print_plan(
    args: argparse.Namespace,
    input_image: Path,
    input_info: KernelInfo,
    output_kernel: KernelInfo,
    arch: str,
    kmi: str,
    ksuinit: Path,
    module: Path,
    ramdisk_format: str,
    signature: Path | None,
    partition_size: int,
    algorithm: str,
    salt: str,
    warnings: list[str],
) -> None:
    replace = "yes" if args.kernel else "no"
    print(f"input:    {input_image}")
    print(f"kernel:   {input_info.version} (KMI {input_info.kmi}, arch {input_info.arch})")
    print(f"replace:  {replace}")
    if args.kernel:
        print(f"new:      {args.kernel} ({output_kernel.version}, KMI {output_kernel.kmi})")
    print(f"ramdisk:  {ramdisk_format}")
    print(f"arch/KMI: {arch} / {kmi}")
    print(f"ksuinit:  {ksuinit}")
    print(f"module:   {module}")
    print(f"sign:     {'no (--no-sign)' if args.no_sign else f'yes ({algorithm}, salt {salt})'}")
    print(f"partition:{partition_size} bytes ({fmt_size(partition_size)})")
    print(
        "signature:"
        + (f" preserve {signature.name}" if signature else " none")
    )
    print(f"output:   {args.output}")
    for warning in warnings:
        print(f"warning:  {warning}")
    print("steps:")
    print("  - init -> init.real; install KernelSU init stub and kernelsu.ko")
    print("  - set ksu_config bundled=1")
    print("  - repack boot.img with the donor header fields")
    print("  - re-sign the AVB hash footer")
    print("dry-run: no output written")


def _write_report(path: Path, data: dict) -> None:
    lines = [
        "# boot-patch report",
        "",
        f"- input: `{data['input']}`",
        f"- input sha256: `{data.get('input_sha256', '')}`",
        f"- kernel: `{data['kernel']['version']}` (KMI `{data['kernel']['kmi']}`)",
        f"- replacement kernel: `{data.get('replacement_kernel', '')}`",
        f"- ramdisk: `{data.get('ramdisk', '')}`",
        f"- output: `{data['output']}`",
        f"- output sha256: `{data.get('output_sha256', '')}`",
        f"- signed: {'yes' if data.get('signed') else 'no'}",
        "",
        "## Applied",
        "",
    ]
    for item in data.get("applied", []):
        lines.append(f"- {item}")
    if data.get("warnings"):
        lines += ["", "## Warnings", ""]
        for item in data["warnings"]:
            lines.append(f"- {item}")
    lines += [
        "",
        "## Scope",
        "",
        "The boot header v4 signature block is copied unchanged; only the AVB "
        "footer is recomputed. Hybrid Mount is a separate KernelSU metamodule "
        "installed under /data, not part of this image.",
        "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.no_sign and args.avb_key:
        parser.error("--no-sign and --avb-key are mutually exclusive")
    if args.no_boot_signature and args.boot_signature:
        parser.error("--no-boot-signature and --boot-signature are mutually exclusive")

    log = Log(verbose=args.verbose)
    work_dir = args.work_dir or _default_work_dir()
    cleanup = args.work_dir is None and not args.keep_work
    data: dict = {
        "input": str(args.boot),
        "output": str(args.output),
        "applied": [],
        "warnings": [],
    }

    try:
        input_image = find_boot_image(args.boot)
        data["input"] = str(input_image)
        data["input_sha256"] = sha256_file(input_image)
        require_tools("unpack_bootimg", "mkbootimg", "lz4", "cpio")
        avb_key = None if args.no_sign else (args.avb_key or _default_avb_key())
        if avb_key is not None:
            require_tools("avbtool")
            if not avb_key.is_file():
                raise BootPatchError(
                    f"AVB key not found: {avb_key}; pass --avb-key or use --no-sign"
                )

        input_args, input_kernel, input_ramdisk, input_signature = unpack(
            input_image, work_dir / "input"
        )
        info = kernel_info(input_kernel)
        data["kernel"] = info.to_dict()

        output_info = info
        output_kernel = input_kernel
        if args.kernel is not None:
            output_info = kernel_info(args.kernel)
            data["replacement_kernel"] = str(args.kernel)
            data["warnings"].extend(
                check_compatible(info, output_info, args.allow_kmi_mismatch)
            )
            output_kernel = args.kernel

        arch = args.arch or info.arch or output_info.arch
        if not arch:
            raise BootPatchError(
                "cannot detect the kernel architecture; pass --arch (for example aarch64)"
            )
        if args.kernel is not None:
            validate_image(args.kernel, arch)
        kmi = args.kmi or info.kmi
        if args.kmi and args.kmi != info.kmi:
            data["warnings"].append(
                f"--kmi {args.kmi} overrides the image KMI {info.kmi}"
            )

        resources = args.resources or _default_resources()
        ksuinit = _resolve_resource(
            args.ksu_init, resources, RESOURCE_INIT.format(arch=arch), "KernelSU init stub"
        )
        module = _resolve_resource(
            args.ksu_module,
            resources,
            RESOURCE_MODULE.format(arch=arch, kmi=kmi),
            "KernelSU LKM",
        )
        validate_asset(ksuinit, "KernelSU init stub", arch)
        validate_asset(module, "KernelSU LKM", arch)

        ramdisk_format = detect_format(input_ramdisk)

        if args.boot_signature:
            signature = args.boot_signature
        elif args.no_boot_signature:
            signature = None
        else:
            signature = input_signature
        signature_data = _read_signature(signature) if signature else None

        footer = avb_info(input_image) if avb_key is not None and has_avb_footer(input_image) else {}
        footer_properties = (
            footer_props(input_image)
            if avb_key is not None and has_avb_footer(input_image)
            else []
        )
        algorithm = args.avb_algorithm or footer.get("Algorithm") or DEFAULT_AVB_ALGORITHM
        salt = args.salt or footer.get("Salt") or DEFAULT_AVB_SALT
        partition_name = args.partition_name or footer.get("Partition Name") or DEFAULT_PARTITION_NAME
        partition_size = (
            args.partition_size
            or (int(footer["Image size"].split()[0]) if footer.get("Image size") else 0)
            or input_image.stat().st_size
        )
        rollback_index = int(footer.get("Rollback Index", "0"))
        rollback_index_location = int(footer.get("Rollback Index Location", "0"))
        flags = int(footer.get("Flags", "0"))

        if signature_data is not None:
            data["warnings"].append(
                "boot header v4 signature is preserved unchanged; it is not "
                "recomputed (AOSP documents that the bootloader does not verify it)"
            )

        if args.dry_run:
            _print_plan(
                args,
                input_image,
                info,
                output_info,
                arch,
                kmi,
                ksuinit,
                module,
                ramdisk_format,
                signature,
                partition_size,
                algorithm,
                salt,
                data["warnings"],
            )
            if args.json:
                data["dry_run"] = True
                print(json.dumps(data, indent=2, ensure_ascii=False))
            return 0

        if args.output.exists() and not args.force:
            raise BootPatchError(
                f"output exists: {args.output} (use --force to overwrite)"
            )
        args.output.parent.mkdir(parents=True, exist_ok=True)

        cpio, outer_format = decompress(input_ramdisk, work_dir / "ramdisk.cpio")
        tree = work_dir / "ramdisk"
        extract(cpio, tree)
        applied = patch_tree(tree, ksuinit, module)
        data["ramdisk"] = outer_format

        new_cpio = work_dir / "ramdisk-new.cpio"
        new_ramdisk = work_dir / "ramdisk-new"
        pack(tree, new_cpio)
        compress(new_cpio, new_ramdisk, outer_format)
        repack(
            input_args,
            output_kernel,
            new_ramdisk,
            args.output,
            signature=signature_data,
        )
        data["applied"] = applied

        if avb_key is not None:
            sign_hash_footer(
                args.output,
                avb_key,
                partition_name,
                partition_size,
                algorithm,
                salt,
                props=footer_properties,
                rollback_index=rollback_index,
                rollback_index_location=rollback_index_location,
                flags=flags,
            )
            verify(args.output, avb_key, partition_name)
            data["signed"] = True

        output_sha = sha256_file(args.output)
        data["output_sha256"] = output_sha
        if avb_key is not None:
            data["applied"].append(
                f"AVB footer: {partition_name}, {partition_size} bytes, {algorithm}"
            )
            if footer_properties:
                data["applied"].append(
                    f"AVB footer properties: {len(footer_properties)} preserved"
                )
        if signature:
            data["applied"].append(f"boot signature: preserved from {signature}")

        report_path = args.report or args.output.with_suffix(".report.md")
        _write_report(report_path, data)
        (args.output.with_suffix(".sha256")).write_text(
            f"{output_sha}  {args.output.name}\n", encoding="utf-8"
        )
        log.info(
            f"wrote {args.output} ({args.output.stat().st_size} bytes, sha256 {output_sha})"
        )
        log.info(f"report: {report_path}")
        if args.json:
            print(json.dumps(data, indent=2, ensure_ascii=False))
        return 0
    except BootPatchError as exc:
        log.error(str(exc))
        if args.json:
            data["error"] = str(exc)
            print(json.dumps(data, indent=2, ensure_ascii=False))
        return 1
    finally:
        if cleanup:
            if work_dir.exists():
                shutil.rmtree(work_dir, ignore_errors=True)
            prune_empty_dirs(work_dir.parent, _repo_root() / "build")
