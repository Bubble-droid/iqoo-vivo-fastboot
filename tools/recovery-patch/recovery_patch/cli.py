"""Command-line entry point for recovery-patch."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

from common.util import prune_empty_dirs

from . import __version__
from .bootimg import avb_sign, avb_verify, repack, require_tools, unpack
from .errors import ProfileMismatch, RecoveryPatchError
from .log import Log
from .patch import (
    apply_binary_patch,
    apply_renames,
    copy_overlay,
    install_haptic,
    remove_paths,
)
from .profile import (
    check_device,
    check_donor,
    check_stock,
    list_profiles,
    load_profile,
    read_props,
    sha256_file,
)
from .ramdisk import compress, decompress, extract, pack

DEFAULT_PROFILE = "pd2172-a15-taro-qiqi"
DEFAULT_HAPTIC = "vendor/firmware/aw8697_haptic.bin"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="recovery-patch",
        description=(
            "Patch a third-party recovery ramdisk for one exact device/firmware "
            "combination, using the stock recovery kernel and AVB key. The tool "
            "refuses images that do not match the selected profile."
        ),
    )
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument(
        "--profile",
        default=DEFAULT_PROFILE,
        help=f"built-in profile name or directory (default: {DEFAULT_PROFILE})",
    )
    parser.add_argument("--donor", type=Path, help="third-party recovery image")
    parser.add_argument("--stock", type=Path, help="stock recovery image for this firmware")
    parser.add_argument(
        "--device-props",
        type=Path,
        help="getprop snapshot from the running device (text, `[key]: [value]` or key=value)",
    )
    parser.add_argument("--avb-key", type=Path, help="AVB private key (PEM); omit to skip signing")
    parser.add_argument("--output", type=Path, help="output recovery image")
    parser.add_argument(
        "--haptic-firmware",
        type=Path,
        help="stock aw8697_haptic.bin; without it the image boots but UI vibration is silent",
    )
    parser.add_argument(
        "--vendor-dir",
        type=Path,
        help="extracted stock vendor tree, used to find firmware/aw8697_haptic.bin",
    )
    parser.add_argument("--work-dir", type=Path, help="temporary directory (kept only with --keep-work)")
    parser.add_argument("--keep-work", action="store_true", help="keep the unpacked ramdisk tree")
    parser.add_argument("--dry-run", action="store_true", help="validate inputs and print the plan")
    parser.add_argument("--json", action="store_true", help="print a machine-readable summary")
    parser.add_argument("--report", type=Path, help="write the markdown report to this path")
    parser.add_argument("--force", action="store_true", help="overwrite --output and its report")
    parser.add_argument(
        "--allow-mismatch",
        action="store_true",
        help="continue even when image / kernel hashes do not match the profile",
    )
    parser.add_argument("--verbose", action="store_true", help="print per-file details")
    parser.add_argument("--list-profiles", action="store_true", help="list built-in profiles")
    return parser


def _default_work_dir() -> Path:
    repo = Path(__file__).resolve().parents[3]
    base = repo / "build" / "tmp" / "recovery-patch"
    base.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=f"{int(time.time())}-{os.getpid()}-", dir=base))


def _find_haptic(args: argparse.Namespace) -> Path | None:
    if args.haptic_firmware:
        return args.haptic_firmware
    if args.vendor_dir:
        candidates = [
            args.vendor_dir / "firmware" / "aw8697_haptic.bin",
            args.vendor_dir / "vendor" / "firmware" / "aw8697_haptic.bin",
            args.vendor_dir / "aw8697_haptic.bin",
        ]
        for candidate in candidates:
            if candidate.is_file():
                return candidate
    return None


def _print_plan(
    profile: dict,
    profile_dir: Path,
    donor_sha: str,
    stock_sha: str,
    kernel_sha: str,
    haptic: Path | None,
    args: argparse.Namespace,
    warnings: list[str],
) -> None:
    print(f"profile: {profile['name']} ({profile_dir})")
    print(f"donor:   {args.donor} sha256={donor_sha}")
    print(f"stock:   {args.stock} sha256={stock_sha}")
    print(f"kernel:  sha256={kernel_sha}")
    print(f"output:  {args.output}")
    print(f"sign:    {'yes' if args.avb_key else 'no (unsigned)'}")
    print(f"haptic:  {haptic if haptic else 'not installed (optional)'}")
    print("steps:")
    overlay = profile_dir / profile.get("overlay", "overlay")
    overlay_count = sum(1 for path in overlay.rglob("*") if path.is_file())
    print(f"  - overlay {overlay_count} files")
    for patch in profile.get("binary_patches", []):
        print(f"  - patch {patch['file']}: {patch.get('description', '')}")
    for item in profile.get("rename", []):
        print(f"  - rename {item['from']} -> {item['to']}")
    for item in profile.get("remove", []):
        print(f"  - remove {item}")
    if not haptic:
        print("  - warning: no aw8697_haptic.bin; UI vibration will stay silent")
    for warning in warnings:
        print(f"  - warning: {warning}")
    print("dry-run: no output written")


def _write_report(path: Path, data: dict) -> None:
    lines = [
        "# recovery-patch report",
        "",
        f"- profile: `{data['profile']}`",
        f"- donor: `{data['donor']}`",
        f"- donor sha256: `{data['donor_sha256']}`",
        f"- stock: `{data['stock']}`",
        f"- stock sha256: `{data['stock_sha256']}`",
        f"- kernel sha256: `{data['kernel_sha256']}`",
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
        "This image is built for one exact device and firmware combination. "
        "A different donor, stock recovery, kernel or vendor tree can produce a "
        "recovery that does not boot or does not match the device.",
        "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.list_profiles:
        for name in list_profiles():
            print(name)
        return 0

    missing = [
        option
        for option, value in (
            ("--donor", args.donor),
            ("--stock", args.stock),
            ("--device-props", args.device_props),
            ("--output", args.output),
        )
        if value is None
    ]
    if missing:
        parser.error("the following arguments are required: " + ", ".join(missing))

    log = Log(verbose=args.verbose)
    work_dir = args.work_dir or _default_work_dir()
    cleanup = args.work_dir is None and not args.keep_work
    data: dict = {
        "profile": args.profile,
        "donor": str(args.donor),
        "stock": str(args.stock),
        "output": str(args.output),
        "applied": [],
        "warnings": [],
    }

    try:
        profile, profile_dir = load_profile(args.profile)
        data["profile"] = profile["name"]
        props = read_props(args.device_props)
        warnings, errors = check_device(profile, props)
        data["warnings"].extend(warnings)
        if errors:
            raise ProfileMismatch("; ".join(errors))
        if warnings:
            for warning in warnings:
                log.warn(warning)

        donor_sha = check_donor(profile, args.donor, args.allow_mismatch)
        stock_sha = check_stock(profile, args.stock, args.allow_mismatch)
        data["donor_sha256"] = donor_sha
        data["stock_sha256"] = stock_sha

        require_tools("unpack_bootimg", "mkbootimg", "lz4", "cpio")
        if args.avb_key:
            require_tools("avbtool")

        _, _, donor_ramdisk = unpack(args.donor, work_dir / "donor")
        stock_args, stock_kernel, _ = unpack(args.stock, work_dir / "stock")
        kernel_sha = sha256_file(stock_kernel)
        data["kernel_sha256"] = kernel_sha
        expected_kernel = profile.get("stock", {}).get("kernel_sha256")
        if expected_kernel and kernel_sha != expected_kernel and not args.allow_mismatch:
            raise ProfileMismatch(
                f"stock kernel sha256 {kernel_sha} does not match profile {expected_kernel}; "
                "the ramdisk fixes are tied to this kernel/firmware pair"
            )

        haptic = _find_haptic(args)
        if args.dry_run:
            _print_plan(profile, profile_dir, donor_sha, stock_sha, kernel_sha, haptic, args, warnings)
            if args.json:
                data["dry_run"] = True
                print(json.dumps(data, indent=2, ensure_ascii=False))
            return 0

        if args.output.exists() and not args.force:
            raise RecoveryPatchError(f"output exists: {args.output} (use --force to overwrite)")
        args.output.parent.mkdir(parents=True, exist_ok=True)

        cpio = decompress(donor_ramdisk, work_dir / "ramdisk.cpio")
        tree = work_dir / "ramdisk"
        extract(cpio, tree)

        applied: list[str] = []
        applied += [f"rename {item}" for item in apply_renames(tree, profile.get("rename", []))]
        applied += [f"remove {item}" for item in remove_paths(tree, profile.get("remove", []))]
        overlay = profile_dir / profile.get("overlay", "overlay")
        copied = copy_overlay(overlay, tree)
        applied.append(f"overlay {len(copied)} files")
        for patch in profile.get("binary_patches", []):
            applied.append("binary " + apply_binary_patch(tree, patch))
        if haptic:
            applied.append("haptic " + install_haptic(tree, haptic, DEFAULT_HAPTIC))
        else:
            data["warnings"].append(
                "no aw8697_haptic.bin supplied; UI vibration will stay silent"
            )

        new_cpio = work_dir / "ramdisk-new.cpio"
        new_lz4 = work_dir / "ramdisk-new.lz4"
        pack(tree, new_cpio)
        compress(new_cpio, new_lz4)
        # Reuse the stock header fields (version, cmdline) so the result matches
        # the firmware's own recovery layout; only kernel and ramdisk differ.
        repack(stock_args, stock_kernel, new_lz4, args.output)

        if args.avb_key:
            avb = profile.get("avb", {})
            stock_size = profile.get("stock", {}).get("partition_size") or args.stock.stat().st_size
            fingerprint = profile.get("stock", {}).get("fingerprint", "")
            avb_sign(
                args.output,
                args.avb_key,
                avb.get("partition_name", "recovery"),
                int(stock_size),
                avb.get("algorithm", "SHA256_RSA2048"),
                fingerprint,
            )
            avb_verify(args.output, args.avb_key, avb.get("partition_name", "recovery"))
            data["signed"] = True

        output_sha = sha256_file(args.output)
        data["output_sha256"] = output_sha
        data["applied"] = applied

        report_path = args.report or args.output.with_suffix(".report.md")
        _write_report(report_path, data)
        (args.output.with_suffix(".sha256")).write_text(
            f"{output_sha}  {args.output.name}\n", encoding="utf-8"
        )
        log.info(f"wrote {args.output} ({args.output.stat().st_size} bytes, sha256 {output_sha})")
        log.info(f"report: {report_path}")
        if args.json:
            print(json.dumps(data, indent=2, ensure_ascii=False))
        return 0
    except RecoveryPatchError as exc:
        log.error(str(exc))
        if args.json:
            data["error"] = str(exc)
            print(json.dumps(data, indent=2, ensure_ascii=False))
        return 1
    finally:
        if cleanup:
            if work_dir.exists():
                shutil.rmtree(work_dir, ignore_errors=True)
            prune_empty_dirs(work_dir.parent, Path(__file__).resolve().parents[3] / "build")
