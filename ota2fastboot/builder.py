"""Build pipeline: OTA directory in, fastboot package out."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path

from common.util import fmt_size, sha256_file

from .avb import patch_images, resign_chain
from .blobs import (
    BLOB_PARTITIONS,
    BlobImage,
    inspect_blobs,
    prepare_blobs,
    required_blob_size,
)
from .constants import BLOCK, DEFAULT_DEVICE_SIZE, SUPER_GROUP
from .device import (
    DeviceInfo,
    complete_with_bootloader,
    device_matches_ota,
    needs_bootloader,
    probe_device,
)
from .errors import ToolError
from .firmware import copy_firmware, firmware_size, write_flash_items
from .gsi import (
    GsiInfo,
    check_kernel,
    inspect_gsi,
    prepare_gsi,
    required_partition_size,
)
from .log import Log
from .ota import TransferList, parse_op_list, read_props
from .overrides import (
    apply_overrides,
    describe_plan,
    detect_gsi_skipped_partitions,
    load_overrides,
)
from .package import check_script_contract, copy_scripts, write_package_env
from .recovery import RecoveryImage, inspect_recovery, prepare_recovery
from .report import (
    collect_records,
    render_build_md,
    render_package_readme,
    write_manifest,
)
from .sparse import probe_sparse_device_size
from .stream import extract_partition
from .super_image import build_super, lp_metadata
from .util import free_space_check, reuse_image
from .variants import choose_oem, choose_vgc, model_candidates, oem_variants
from .verify import fsck_images, verify_avb

REPO_ROOT = Path(__file__).resolve().parent.parent


@dataclass
class SuperPlan:
    sizes: dict[str, int]
    groups: dict[str, str]
    oem_name: str
    oem_note: str
    vgc_name: str
    vgc_note: str
    vm_tl: Path | None
    vm_transfer: TransferList | None
    vm_size: int
    device_size: int
    device_size_source: str
    gsi: GsiInfo | None = None
    blobs: dict[str, BlobImage] = field(default_factory=dict)
    dropped: dict[str, int] = field(default_factory=dict)


def build(args: argparse.Namespace) -> int:
    package = args.package.resolve()
    scripts_dir = (args.scripts_dir or REPO_ROOT / "scripts").resolve()

    if not (package / "META-INF" / "com" / "android" / "metadata").is_file():
        print(f"error: {package} is not an extracted OTA package", file=sys.stderr)
        return 2

    try:
        out, display_out = _output_dir(args, package)
    except ToolError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1

    code = _prepare_output(args, out)
    if code is not None:
        return code

    log = Log(
        out / "meta" / "build.log",
        redact_serials=not getattr(args, "keep_serial", False),
    )
    log.add_redaction(out, "<out>")
    log.add_redaction(package, "<ota>")
    log.add_redaction(REPO_ROOT, "<repo>")
    log.add_redaction(scripts_dir, "<scripts>")
    if getattr(args, "avb_key", None):
        log.add_redaction(str(args.avb_key), "<avb-key>")
    if getattr(args, "gsi", None):
        log.add_redaction(str(args.gsi), "<gsi>")
    if getattr(args, "overrides", None):
        log.add_redaction(str(args.overrides), "<overrides>")
    if getattr(args, "vendor", None):
        log.add_redaction(str(args.vendor), "<vendor>")
    if getattr(args, "recovery", None):
        log.add_redaction(str(args.recovery), "<recovery>")

    try:
        return _run(args, package, out, display_out, scripts_dir, log)
    except ToolError as error:
        log(f"ABORT: {error}")
        print(f"error: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        log("ABORT: interrupted")
        return 130
    finally:
        log.close()


def _output_dir(args: argparse.Namespace, package: Path) -> tuple[Path, str]:
    if args.output:
        out = args.output
    else:
        props = read_props(package / "META-INF" / "com" / "android" / "metadata")
        name = props.get("post-version")
        if not name:
            raise ToolError("OTA metadata lacks post-version")
        if name in {".", ".."} or Path(name).name != name or "\0" in name:
            raise ToolError(f"invalid OTA post-version: {name!r}")
        out = REPO_ROOT / "out" / f"{name}-fastboot"
    out = out.resolve()
    try:
        display_out = out.relative_to(REPO_ROOT).as_posix()
    except ValueError:
        display_out = out.name
    return out, display_out


def _prepare_output(args: argparse.Namespace, out: Path) -> int | None:
    if out.exists() and not out.is_dir():
        print(f"error: output path is not a directory: {out}", file=sys.stderr)
        return 2

    if out.exists() and any(out.iterdir()):
        if args.force:
            if out == REPO_ROOT or out.parent == out:
                print(f"error: refusing to delete {out}", file=sys.stderr)
                return 2
            shutil.rmtree(out)
        elif not args.resume:
            print(
                f"error: output directory {out} is not empty "
                "(use --resume, --force or --output)",
                file=sys.stderr,
            )
            return 2
    out.mkdir(parents=True, exist_ok=True)
    # Remove metadata written by older layouts so a resumed build does not
    # carry stale reports into the new manifest.  A dry run must not modify
    # an existing package.
    if not args.dry_run:
        for name in ("BUILD.md", "build.json", "build.log", "device.json"):
            path = out / name
            if path.is_file():
                path.unlink()
        legacy_oem_vbmeta = out / "firmware-update" / "vbmeta_oem.img"
        if legacy_oem_vbmeta.is_file():
            legacy_oem_vbmeta.unlink()
    return None


def _load_props(package: Path, log: Log) -> dict[str, str]:
    props = read_props(package / "META-INF" / "com" / "android" / "metadata")
    if props.get("ota-type") != "BLOCK":
        raise ToolError(f"unsupported ota-type: {props.get('ota-type')}")
    if props.get("package-type") != "dota":
        log(f"warning: package-type is {props.get('package-type')}, expected dota")
    for required in ("pre-device", "post-build"):
        if required not in props:
            raise ToolError(f"OTA metadata lacks {required}")
    if props.get("anti-rollback-level") not in (None, "0"):
        log(f"warning: anti-rollback-level={props['anti-rollback-level']}")
    return props


def _drop_skipped(
    sizes: dict[str, int],
    groups: dict[str, str],
    skipped: set[str],
    log: Log,
) -> dict[str, int]:
    """Remove skipped logical partitions and give their bytes to system."""

    dropped: dict[str, int] = {}
    for name in sorted(set(skipped)):
        if name == "system" or name not in sizes:
            continue
        if name == "oem":
            # repair_oem flashes the OEM identity into the logical oem
            # partition after super is written.  Keep it in super so that
            # partition still exists in fastbootd.
            log("  keeping /oem in super: the OEM repair step flashes it")
            continue
        dropped[name] = sizes.pop(name)
        groups.pop(name, None)
    if not dropped:
        return {}

    freed = sum(dropped.values())
    old = sizes["system"]
    sizes["system"] = old + freed
    log(
        "  dropping partitions the GSI does not mount: "
        + ", ".join(
            f"/{name} ({fmt_size(size)})" for name, size in dropped.items()
        )
    )
    log(
        f"  reclaimed {fmt_size(freed)}; system partition grown: "
        f"{fmt_size(old)} -> {fmt_size(sizes['system'])}"
    )
    return dropped


def plan_super(
    package: Path,
    props: dict[str, str],
    oem_arg: str,
    vgc_arg: str,
    device_size: int | None,
    device: DeviceInfo | None,
    log: Log,
    gsi: GsiInfo | None = None,
    skipped: set[str] | None = None,
    blobs: dict[str, BlobImage] | None = None,
) -> SuperPlan:
    op_list = package / "dynamic_partitions_op_list"
    if not op_list.is_file():
        raise ToolError("dynamic_partitions_op_list not found")
    sizes, groups = parse_op_list(op_list)
    sizes = {name: size for name, size in sizes.items() if name != "scratch"}
    if not sizes:
        raise ToolError("op list defines no partitions")
    for name in sizes:
        if name in {"oem", "vgc"}:
            raise ToolError(f"unexpected {name} in the main op list")

    oem_name, oem_note = choose_oem(
        oem_arg,
        package,
        props,
        device.oem if device else None,
    )
    vgc_name, vgc_note = choose_vgc(
        vgc_arg,
        package,
        device.vgc if device else None,
    )

    if oem_name != "none":
        oem_sizes, oem_groups = parse_op_list(
            package / "oem" / f"dynamic_partitions_op_list_{oem_name}"
        )
        sizes.update(oem_sizes)
        groups.update(oem_groups)
        for name in oem_sizes:
            groups.setdefault(name, SUPER_GROUP)
    if vgc_name != "none":
        vgc_sizes, vgc_groups = parse_op_list(
            package / "vgc" / f"dynamic_partitions_op_list_{vgc_name}"
        )
        sizes.update(vgc_sizes)
        groups.update(vgc_groups)
        for name in vgc_sizes:
            groups.setdefault(name, SUPER_GROUP)

    vm_tl = package / "vm-bootsys.transfer.list"
    vm_transfer = TransferList(vm_tl) if vm_tl.is_file() else None
    vm_size = vm_transfer.max_block * BLOCK if vm_transfer else 0

    dropped: dict[str, int] = {}
    if gsi is not None and skipped:
        dropped = _drop_skipped(sizes, groups, skipped, log)

    if gsi is not None:
        if "system" not in sizes:
            raise ToolError("the OTA has no system partition for --gsi")
        needed = required_partition_size(gsi)
        current = sizes["system"]
        if needed > current:
            grown = (needed + BLOCK - 1) // BLOCK * BLOCK
            log(
                f"  system partition grown for GSI: {fmt_size(current)} -> "
                f"{fmt_size(grown)}"
            )
            sizes["system"] = grown
        else:
            log(
                f"  system partition: keeping planned size {fmt_size(current)} "
                f"(GSI needs {fmt_size(needed)})"
            )

    if blobs:
        for name in BLOB_PARTITIONS:
            blob = blobs.get(name)
            if blob is None:
                continue
            if name not in sizes:
                raise ToolError(
                    f"--vendor: the OTA has no {name} logical partition"
                )
            needed = required_blob_size(blob)
            current = sizes[name]
            if needed > current:
                grown = (needed + BLOCK - 1) // BLOCK * BLOCK
                log(
                    f"  {name} partition grown for --vendor: "
                    f"{fmt_size(current)} -> {fmt_size(grown)}"
                )
                sizes[name] = grown
            else:
                log(
                    f"  {name} partition: keeping planned size "
                    f"{fmt_size(current)} (image needs {fmt_size(needed)})"
                )

    if device_size is None:
        if device and device.super_size:
            device_size = device.super_size
            device_size_source = (
                f"connected device ({device.super_size_source or 'probe'})"
            )
            log(
                f"super size: {fmt_size(device_size)} from connected device "
                f"({device.super_size_source or 'probe'})"
            )
        else:
            device_size = DEFAULT_DEVICE_SIZE
            device_size_source = "built-in default"
            log(
                f"super size: default {fmt_size(device_size)} "
                "(override with --device-size for other devices)"
            )
    else:
        device_size_source = "explicit --device-size"
        if device and device.super_size and device_size != device.super_size:
            log(
                f"super size: using --device-size {fmt_size(device_size)} "
                f"(connected device reports {fmt_size(device.super_size)})"
            )

    total = sum(sizes.values())
    if device_size < total:
        hint = ""
        if gsi is not None:
            hint = (
                "; the GSI needs a larger system partition, so raise "
                "--device-size or use an OTA whose super layout leaves room"
            )
        raise ToolError(
            f"super size {fmt_size(device_size)} is smaller than the dynamic "
            f"partitions ({fmt_size(total)}){hint}"
        )

    return SuperPlan(
        sizes=sizes,
        groups=groups,
        oem_name=oem_name,
        oem_note=oem_note,
        vgc_name=vgc_name,
        vgc_note=vgc_note,
        vm_tl=vm_tl if vm_transfer else None,
        vm_transfer=vm_transfer,
        vm_size=vm_size,
        device_size=device_size,
        device_size_source=device_size_source,
        gsi=gsi,
        blobs=blobs or {},
        dropped=dropped,
    )


def extract_partitions(
    package: Path,
    out_fw: Path,
    raw_dir: Path,
    plan: SuperPlan,
    args: argparse.Namespace,
    log: Log,
) -> dict[str, Path]:
    if plan.vm_transfer:
        log("=== rebuilding vm-bootsys ===")
        extract_partition(
            "vm-bootsys",
            plan.vm_tl,
            out_fw / "vm-bootsys.img",
            plan.vm_size,
            log,
        )
    else:
        log("=== vm-bootsys ===")
        log("  skipped: OTA has no vm-bootsys.transfer.list")

    log("=== rebuilding dynamic partitions ===")
    raw_parts: dict[str, Path] = {}
    for name in sorted(plan.sizes):
        if name == "oem":
            tl = package / "oem" / f"OEM_{plan.oem_name}.transfer.list"
            target = out_fw / "oem" / f"OEM_{plan.oem_name}.img"
        elif name == "vgc":
            tl = package / "vgc" / f"VGC_{plan.vgc_name}.transfer.list"
            target = raw_dir / "vgc.img"
        else:
            tl = package / f"{name}.transfer.list"
            target = raw_dir / f"{name}.img"
        if name == "system" and plan.gsi is not None:
            if not target.is_file():
                raise ToolError("GSI system image was not prepared")
            log(
                f"  {name}: using GSI ({fmt_size(target.stat().st_size)} raw, "
                f"target {fmt_size(plan.sizes[name])})"
            )
            raw_parts[name] = target
            continue
        blob = plan.blobs.get(name)
        if blob is not None:
            if not blob.image.is_file():
                raise ToolError(f"--vendor image was not prepared: {blob.image}")
            log(
                f"  {name}: using --vendor image "
                f"({fmt_size(blob.data_size)} data, "
                f"target {fmt_size(plan.sizes[name])})"
            )
            raw_parts[name] = blob.image
            continue
        if not tl.is_file():
            raise ToolError(f"missing transfer list for {name}: {tl}")
        # The vendor image is modified by the default AVB removal, so a reused
        # copy would fail the AVB chain check and would not match the OTA.
        reuse = args.reuse_raw and (
            name != "vendor" or getattr(args, "keep_avb", False)
        )
        if not reuse_image(target, plan.sizes[name], reuse, log):
            extract_partition(name, tl, target, plan.sizes[name], log)
        raw_parts[name] = target
    return raw_parts


def extract_oem_variants(
    package: Path,
    out_fw: Path,
    raw_parts: dict[str, Path],
    plan: SuperPlan,
    args: argparse.Namespace,
    log: Log,
) -> list[str]:
    log("=== OEM variants ===")
    oem_dir = out_fw / "oem"
    oem_dir.mkdir(exist_ok=True)
    variants = oem_variants(package)
    if getattr(args, "all_oem", False):
        selected = variants
    elif plan.oem_name != "none":
        selected = [plan.oem_name]
    else:
        selected = []
    log(f"  packaging {len(selected)} of {len(variants)} variants")

    for variant in selected:
        tl = package / "oem" / f"OEM_{variant}.transfer.list"
        sizes, _ = parse_op_list(package / "oem" / f"dynamic_partitions_op_list_{variant}")
        size = sizes.get("oem", 0)
        target = oem_dir / f"OEM_{variant}.img"
        if target in raw_parts.values():
            log(f"  {variant}: already extracted for super")
        elif not reuse_image(target, size, args.reuse_raw, log):
            extract_partition("oem", tl, target, size, log)
        vbmeta = package / "firmware-update" / f"vbmeta_oem_{variant}.img"
        if not vbmeta.is_file():
            raise ToolError(f"missing {vbmeta}")
        shutil.copy2(vbmeta, oem_dir / vbmeta.name)

    if plan.vgc_name != "none":
        vbmeta = package / "firmware-update" / f"vbmeta_vgc_{plan.vgc_name}.img"
        if not vbmeta.is_file():
            raise ToolError(f"missing {vbmeta}")
        shutil.copy2(vbmeta, out_fw / "vbmeta_vgc.img")
    return selected


def assemble_super(
    out_fw: Path,
    raw_parts: dict[str, Path],
    plan: SuperPlan,
    args: argparse.Namespace,
    log: Log,
    allow_reuse: bool = True,
) -> dict:
    if args.no_super:
        log("super.img skipped (--no-super)")
        return {}

    super_path = out_fw / "super.img"
    super_parts: dict = {}
    if args.reuse_super and not allow_reuse and super_path.is_file():
        log("  not reusing super.img: a partition image changed in this build")
    if args.reuse_super and allow_reuse and super_path.is_file():
        try:
            candidate = lp_metadata(super_path, log)
        except ToolError as error:
            log(f"  cannot reuse super.img: {error}")
            candidate = {}
        if (
            candidate
            and probe_sparse_device_size(super_path) == plan.device_size
            and all(
                name in candidate and candidate[name]["bytes"] >= size
                for name, size in plan.sizes.items()
            )
        ):
            super_parts = candidate
            log(
                f"reused super.img: {fmt_size(super_path.stat().st_size)} sparse, "
                f"{len(super_parts)} partitions"
            )

    if not super_parts:
        log("=== building super.img ===")
        super_tmp = out_fw / "super.img.tmp"
        build_super(
            raw_parts,
            plan.sizes,
            plan.groups,
            plan.device_size,
            super_tmp,
            log,
        )
        super_parts = lp_metadata(super_tmp, log)
        expanded = probe_sparse_device_size(super_tmp)
        if expanded is not None and expanded != plan.device_size:
            raise ToolError(
                f"super.img expands to {expanded}, expected {plan.device_size}"
            )
        log(
            f"super.img: {fmt_size(super_tmp.stat().st_size)} sparse, "
            f"{len(super_parts)} partitions, {fmt_size(plan.device_size)} expanded"
        )
        super_tmp.replace(super_path)

    missing = sorted(set(plan.sizes) - set(super_parts))
    if missing:
        raise ToolError(f"super.img lacks partitions: {', '.join(missing)}")
    for name, size in plan.sizes.items():
        actual = super_parts[name]["bytes"]
        if actual < size:
            raise ToolError(
                f"super partition {name} is {actual} bytes, expected {size}"
            )
    return super_parts


def verify_chain(
    out: Path,
    out_fw: Path,
    raw_parts: dict[str, Path],
    args: argparse.Namespace,
    log: Log,
    oem_vbmeta: Path | None = None,
    gsi: bool = False,
    overridden: bool = False,
    vendor_blobs: bool = False,
) -> dict[str, bool]:
    log("=== AVB chain verification ===")
    avb_files = {
        name: path for name, path in raw_parts.items() if name not in {"oem", "vgc"}
    }
    avb_files.update(
        {
            "boot": out_fw / "boot.img",
            "dtbo": out_fw / "dtbo.img",
            "vendor_boot": out_fw / "vendor_boot.img",
            "recovery": out_fw / "recovery.img",
            "vm-bootsys": out_fw / "vm-bootsys.img",
            "system": raw_parts.get("system", Path("/nonexistent")),
            "vendor": raw_parts.get("vendor", Path("/nonexistent")),
            "product": raw_parts.get("product", Path("/nonexistent")),
            "system_ext": raw_parts.get("system_ext", Path("/nonexistent")),
            "odm": raw_parts.get("odm", Path("/nonexistent")),
            "vendor_dlkm": raw_parts.get("vendor_dlkm", Path("/nonexistent")),
            "oem": raw_parts.get("oem", Path("/nonexistent")),
            "vgc": raw_parts.get("vgc", Path("/nonexistent")),
            "vbmeta_system": out_fw / "vbmeta_system.img",
        }
    )
    avb_targets = [("vbmeta", out_fw / "vbmeta.img")]
    if (out_fw / "vbmeta_system.img").is_file():
        avb_targets.append(("vbmeta_system", out_fw / "vbmeta_system.img"))
    if oem_vbmeta and oem_vbmeta.is_file():
        avb_targets.append(("vbmeta_oem", oem_vbmeta))
    if (out_fw / "vbmeta_vgc.img").is_file():
        avb_targets.append(("vbmeta_vgc", out_fw / "vbmeta_vgc.img"))

    if args.skip_avb:
        log("  skipped (--skip-avb)")
        return {}

    if gsi:
        log(
            "  skipped: --gsi replaces system, so the OTA chain no longer "
            "matches; the chain is rebuilt and re-signed below"
        )
        return {}

    if overridden:
        log(
            "  skipped: --overrides changed partition content, so the OTA "
            "chain no longer matches; the chain is rebuilt and re-signed below"
        )
        return {}

    if vendor_blobs:
        log(
            "  skipped: --vendor replaced blob partitions, so the OTA chain "
            "no longer matches; the chain is rebuilt and re-signed below"
        )
        return {}

    if not getattr(args, "keep_avb", False):
        log("  checking the unmodified OTA images; the chain is re-signed afterwards")
    results = verify_avb(out, avb_files, avb_targets, log)
    failed = [name for name, ok in results.items() if not ok]
    if failed:
        raise ToolError("AVB verification failed: " + ", ".join(failed))
    return results


def install_scripts(
    out: Path,
    scripts_dir: Path,
    props: dict[str, str],
    models: list[str],
    plan: SuperPlan,
    args: argparse.Namespace,
    platform: str,
    avb_stripped: bool,
    devcfg_type: int,
    log: Log,
) -> list[str]:
    log("=== package scripts ===")
    if args.no_super:
        log("  skipped: super.img was not built")
        return []
    if args.no_scripts:
        log("  skipped (--no-scripts)")
        return []
    script_names = copy_scripts(scripts_dir, out, platform, log)
    write_package_env(
        out,
        props,
        "|".join(models),
        plan.oem_name,
        avb_stripped,
        plan.device_size,
        plan.device_size_source,
        devcfg_type,
        log,
    )
    check_script_contract(out, platform, log)
    return script_names


def _probe_target(
    args: argparse.Namespace,
    props: dict[str, str],
    log: Log,
) -> DeviceInfo | None:
    log("=== target device ===")
    if not (getattr(args, "probe_device", False) or args.require_device):
        log("  skipped (default; add --probe-device to read the connected phone)")
        return None

    device = probe_device(args.serial, log)
    if device is None:
        if args.require_device:
            raise ToolError("no ADB target device connected (--require-device)")
        log("  no ADB device connected; using OTA metadata only")
        return None

    compatible, reason = device_matches_ota(device, props)
    device.matched = compatible
    device.note = reason
    if compatible:
        log(f"  model check: ok ({reason})")
    elif args.skip_device_check:
        log(f"  model check: MISMATCH ({reason})")
        log("  using device data anyway (--skip-device-check)")
    else:
        log(f"  model check: MISMATCH ({reason})")
        device.used = False
        if args.require_device:
            raise ToolError(f"connected device does not match OTA: {reason}")
        log("  ignoring device-derived settings; package follows OTA metadata")

    if device.used and needs_bootloader(device):
        if args.device_size is None:
            complete_with_bootloader(device, log)
        else:
            log("  --device-size is set; skipping the bootloader pass")

    device.log_summary(log)
    if device.used and device.unlocked is False:
        log(
            "  warning: the connected device is locked; "
            "unlock the bootloader before flashing"
        )
    return device


def _devcfg_type(
    args: argparse.Namespace,
    device: DeviceInfo | None,
    log: Log,
) -> int:
    """Resolve which devcfg image the OTA's updater would select."""
    choice = getattr(args, "devcfg_type", "auto")
    if choice in ("0", "1"):
        log(f"devcfg type: {choice} (--devcfg-type)")
        return int(choice)

    raw = ""
    if device is not None:
        raw = device.props.get("ro.vivo.boot.devcfg_type", "").strip().lower()
    if raw == "1":
        log("devcfg type: 1 (ro.vivo.boot.devcfg_type)")
        return 1
    if raw in {"0", "null"}:
        log("devcfg type: 0 (ro.vivo.boot.devcfg_type)")
        return 0
    if raw:
        log(f"devcfg type: 0 (unknown ro.vivo.boot.devcfg_type={raw!r})")
    else:
        log("devcfg type: 0 (default; use --probe-device or --devcfg-type 1)")
    return 0


def _package_models(models: list[str], device: DeviceInfo | None) -> list[str]:
    values = list(models)
    if device and device.used:
        for value in (device.model, device.product, device.device):
            if value and value not in values:
                values.append(value)
    return values


def _ota_boot_image(package: Path) -> Path | None:
    for relative in ("boot.img", "firmware-update/boot.img"):
        path = package / relative
        if path.is_file():
            return path
    return None


def _ota_recovery_image(package: Path) -> Path | None:
    for relative in ("firmware-update/recovery.img", "recovery.img"):
        path = package / relative
        if path.is_file():
            return path
    return None


def _warn_build_age(
    device: DeviceInfo,
    props: dict[str, str],
    log: Log,
) -> None:
    try:
        device_timestamp = int(device.props.get("ro.build.date.utc", ""))
        ota_timestamp = int(props.get("post-timestamp", ""))
    except ValueError:
        return
    if device_timestamp > ota_timestamp:
        log(
            "  warning: connected device build is newer than the OTA "
            f"({device_timestamp} > {ota_timestamp}); this is a downgrade"
        )


def _target_platform(args: argparse.Namespace) -> str:
    if args.target_platform:
        return args.target_platform
    if sys.platform.startswith("win"):
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    return "linux"


def _install_platform_tools(
    out: Path,
    args: argparse.Namespace,
    platform: str,
    log: Log,
) -> dict | None:
    log("=== target platform ===")
    log(f"  {platform}")
    directory = getattr(args, "platform_tools_dir", None)
    if platform != "windows":
        if directory is not None:
            raise ToolError("--platform-tools-dir requires --target-platform windows")
        log("  platform-tools: not bundled for this target")
        return None
    if directory is None:
        log("  platform-tools: skipped (no --platform-tools-dir)")
        return None

    source = directory.resolve()
    if not source.is_dir():
        raise ToolError(f"platform-tools directory not found: {source}")
    names = {path.name for path in source.iterdir()}
    if "fastboot.exe" not in names and "fastboot" not in names:
        raise ToolError(f"platform-tools directory has no fastboot: {source}")
    destination = out / "platform-tools"
    shutil.copytree(source, destination, dirs_exist_ok=True)
    files = [path for path in destination.rglob("*") if path.is_file()]
    size = sum(path.stat().st_size for path in files)
    log(f"  platform-tools: {len(files)} files, {fmt_size(size)}")
    return {"files": len(files), "size": size}


def _record(out: Path, path: Path) -> dict:
    return {
        "file": path.relative_to(out).as_posix(),
        "size": path.stat().st_size,
        "sha256": sha256_file(path),
    }


def _replace_firmware_record(
    records: list[dict], partition: str, path: Path, source: str
) -> list[dict]:
    for record in records:
        if record["partition"] == partition:
            record["file"] = f"firmware-update/{path.name}"
            record["source"] = source
            record["size"] = path.stat().st_size
            record["optional"] = False
            return records
    records.append(
        {
            "partition": partition,
            "file": f"firmware-update/{path.name}",
            "source": source,
            "size": path.stat().st_size,
            "optional": False,
        }
    )
    return records


def _run(
    args: argparse.Namespace,
    package: Path,
    out: Path,
    display_out: str,
    scripts_dir: Path,
    log: Log,
) -> int:
    props = _load_props(package, log)
    log(f"=== {package.name} ===")
    log(f"device={props['pre-device']} build={props['post-build']}")
    log(f"output={display_out}")

    target_platform = _target_platform(args)
    log(f"target platform: {target_platform}")
    if args.platform_tools_dir is not None:
        if target_platform != "windows":
            raise ToolError("--platform-tools-dir requires --target-platform windows")
        if not args.platform_tools_dir.is_dir():
            raise ToolError(
                f"platform-tools directory not found: {args.platform_tools_dir}"
            )

    probed_device = _probe_target(args, props, log)
    device = probed_device if probed_device and probed_device.used else None
    if device:
        _warn_build_age(device, props, log)
    devcfg_type = _devcfg_type(args, device, log)

    gsi: GsiInfo | None = None
    gsi_kernel: dict | None = None
    if args.gsi is not None:
        if args.no_super:
            raise ToolError("--gsi needs super.img; drop --no-super")
        if args.keep_avb:
            raise ToolError(
                "--gsi requires AVB re-signing; drop --keep-avb and pass "
                "--avb-key"
            )
        if not args.avb_key:
            raise ToolError(
                "--gsi requires --avb-key to re-sign the GSI's AVB footer"
            )
        gsi = inspect_gsi(args.gsi, log)
        gsi_kernel = check_kernel(gsi, _ota_boot_image(package), log)

    skipped: set[str] = set()
    if gsi is not None:
        if getattr(args, "keep_skipped_partitions", False):
            log("  GSI skip_mount.cfg: ignored (--keep-skipped-partitions)")
        elif gsi.sparse:
            if args.dry_run:
                log(
                    "  GSI skip_mount.cfg: cannot inspect a sparse image in "
                    "--dry-run; keeping all OTA partitions"
                )
            else:
                log("  GSI skip_mount.cfg: inspecting after sparse expansion")
        else:
            skipped = detect_gsi_skipped_partitions(gsi.image, log)

    blobs: dict[str, BlobImage] = {}
    if args.vendor is not None:
        if args.no_super:
            raise ToolError("--vendor needs super.img; drop --no-super")
        if args.keep_avb:
            raise ToolError(
                "--vendor requires AVB re-signing; drop --keep-avb and pass "
                "--avb-key"
            )
        if not args.avb_key:
            raise ToolError(
                "--vendor requires --avb-key to re-sign the replaced "
                "partitions and the AVB chain"
            )
        blobs = inspect_blobs(args.vendor, log)

    recovery: RecoveryImage | None = None
    if args.recovery is not None:
        if args.keep_avb:
            raise ToolError(
                "--recovery requires AVB re-signing; drop --keep-avb and pass "
                "--avb-key"
            )
        if not args.avb_key:
            raise ToolError(
                "--recovery requires --avb-key to re-sign the replacement "
                "recovery image"
            )
        recovery = inspect_recovery(
            args.recovery, _ota_recovery_image(package), log
        )

    if args.overrides is not None:
        if args.no_super:
            raise ToolError("--overrides needs super.img; drop --no-super")
        if args.keep_avb:
            raise ToolError(
                "--overrides requires AVB re-signing; drop --keep-avb and pass "
                "--avb-key"
            )
        if not args.avb_key:
            raise ToolError(
                "--overrides requires --avb-key to re-sign the modified "
                "partitions and the AVB chain"
            )
        if not args.overrides.is_dir():
            raise ToolError(
                f"overrides directory not found: {args.overrides}"
            )

    plan = plan_super(
        package,
        props,
        args.oem,
        args.vgc,
        args.device_size,
        device,
        log,
        gsi=gsi,
        skipped=skipped,
        blobs=blobs,
    )
    models = model_candidates(props)
    package_models = _package_models(models, device)
    log(f"oem variant: {plan.oem_name} ({plan.oem_note})")
    log(f"vgc variant: {plan.vgc_name} ({plan.vgc_note})")
    log(f"model candidates: {', '.join(package_models) if package_models else 'unknown'}")
    log(f"super device size: {plan.device_size} bytes ({fmt_size(plan.device_size)})")
    log(
        "super partitions: "
        + ", ".join(
            f"{name}={fmt_size(size)}" for name, size in sorted(plan.sizes.items())
        )
    )
    log(
        "AVB: "
        + (
            "stock (--keep-avb)"
            if args.keep_avb
            else f"custom key ({args.avb_key})"
        )
        + "; force-encryption removal: "
        + ("disabled" if args.keep_avb else "enabled")
    )

    overrides_plan = None
    if args.overrides is not None:
        overrides_plan = load_overrides(
            args.overrides, set(plan.sizes) | set(plan.dropped)
        )
        log("=== overrides ===")
        lines = describe_plan(overrides_plan)
        if lines:
            for line in lines:
                log(line)
        else:
            log("  no changes")

    data_bytes = sum(plan.sizes.values())
    need = (
        data_bytes
        + int(data_bytes * 1.1)
        + plan.vm_size * 2
        + firmware_size(package) * 2
        + 512 * 1024 * 1024
    )
    free_space_check(out, need)
    log(f"disk space estimate: {fmt_size(need)}")

    if args.dry_run:
        log("dry-run: plan validated, no partition images written")
        return 0

    out_fw = out / "firmware-update"
    out_fw.mkdir(parents=True, exist_ok=True)
    raw_dir = out / ".raw"
    raw_dir.mkdir(exist_ok=True)

    if recovery is not None:
        prepare_recovery(recovery, raw_dir / "recovery.img", log)

    if gsi is not None:
        prepare_gsi(gsi, raw_dir / "system.img", log)
        if gsi.sparse and not getattr(args, "keep_skipped_partitions", False):
            extra = detect_gsi_skipped_partitions(raw_dir / "system.img", log)
            new = _drop_skipped(plan.sizes, plan.groups, extra, log)
            if new:
                plan.dropped.update(new)
                log(
                    "super partitions after GSI skips: "
                    + ", ".join(
                        f"{name}={fmt_size(size)}"
                        for name, size in sorted(plan.sizes.items())
                    )
                )
        if gsi_kernel is None or gsi_kernel.get("required") is None:
            # A sparse image without a sidecar build.prop can only be read
            # after simg2img has expanded it.
            gsi_kernel = check_kernel(gsi, _ota_boot_image(package), log)

    if blobs:
        prepare_blobs(blobs, raw_dir, log)

    log("=== copying physical images ===")
    firmware_copied = copy_firmware(package, out_fw, log, devcfg_type)

    if overrides_plan is not None and args.reuse_raw:
        log("overrides: --reuse-raw disabled so overrides are not applied twice")
        args.reuse_raw = False
    raw_parts = extract_partitions(package, out_fw, raw_dir, plan, args, log)
    packaged_oem = extract_oem_variants(
        package, out_fw, raw_parts, plan, args, log
    )

    overridden: set[str] = set()
    overrides_report: dict = {}
    if overrides_plan is not None:
        overrides_report = apply_overrides(
            overrides_plan,
            raw_parts,
            plan.sizes,
            raw_dir,
            log,
            grow=not getattr(args, "no_grow_overrides", False),
            device_size=plan.device_size,
        )
        overridden = set(overrides_report.get("partitions", {}))
        updated_sizes = overrides_report.get("sizes")
        if updated_sizes:
            plan.sizes.update(updated_sizes)
        if overrides_report.get("grown"):
            log(
                "super partitions after overrides: "
                + ", ".join(
                    f"{name}={fmt_size(size)}"
                    for name, size in sorted(plan.sizes.items())
                )
            )

    log("=== filesystem check ===")
    fsck_targets = {
        name: raw_parts[name]
        for name in sorted(raw_parts)
        if raw_parts[name].suffix == ".img"
    }
    if args.skip_fsck:
        fsck_results: dict[str, bool] = {}
        log("  skipped (--skip-fsck)")
    else:
        fsck_results = fsck_images(fsck_targets, log)

    oem_vbmeta = (
        out_fw / "oem" / f"vbmeta_oem_{plan.oem_name}.img"
        if plan.oem_name != "none"
        else None
    )
    # Verify the untouched OTA images: the AVB descriptors no longer match
    # once the fstab patches below rewrite boot, vendor_boot and vendor.
    avb_results = verify_chain(
        out,
        out_fw,
        raw_parts,
        args,
        log,
        oem_vbmeta=oem_vbmeta,
        gsi=gsi is not None,
        overridden=bool(overridden),
        vendor_blobs=bool(blobs),
    )

    if recovery is not None:
        replacement = raw_dir / "recovery.img"
        destination = out_fw / "recovery.img"
        shutil.copyfile(replacement, destination)
        firmware_copied = _replace_firmware_record(
            firmware_copied, "recovery", destination, "--recovery"
        )
        log(
            f"  recovery.img: replaced with {recovery.source.name} "
            f"({fmt_size(destination.stat().st_size)})"
        )

    avb_stripped = not getattr(args, "keep_avb", False)
    avb_key = getattr(args, "avb_key", None)
    avb_patch: dict = {}
    log("=== AVB / verity / force-encryption ===")
    if avb_stripped:
        if not avb_key:
            raise ToolError(
                "this device rejects the AVB disable flags (flags=1 and "
                "flags=3 both fail); pass --avb-key KEY.pem to re-sign the "
                "chain with a custom key, or --keep-avb to keep stock AVB"
            )
        log(f"  custom key: {avb_key}")
        avb_patch = patch_images(
            out_fw,
            raw_parts,
            log,
            include_vendor=not args.no_super,
            include_boot=False,
            remove_verity=False,
        )
        patched_ext4 = {
            name: raw_parts[name]
            for name, report in avb_patch.items()
            if report and report.get("fs") == "ext4" and name in raw_parts
        }
        if patched_ext4 and not args.skip_fsck:
            log("=== filesystem check (after fstab patch) ===")
            results = fsck_images(patched_ext4, log)
            failed = [name for name, ok in results.items() if not ok]
            if failed:
                raise ToolError(
                    "patched image failed e2fsck: " + ", ".join(failed)
                )
        modified = {
            name
            for name, report in avb_patch.items()
            if report and name in raw_parts
        }
        modified |= overridden
        if gsi is not None:
            # The GSI's own footer is signed by another key, so system always
            # needs a fresh hashtree even though its content was not patched.
            modified.add("system")
        modified |= set(blobs)
        avb_patch["vbmeta"] = resign_chain(
            out_fw,
            raw_parts,
            plan.sizes,
            Path(avb_key),
            log,
            modified=modified,
            recovery=recovery is not None,
            recovery_size=recovery.partition_size if recovery else None,
        )
        if overrides_report:
            avb_patch["overrides"] = overrides_report
    else:
        log("  skipped (--keep-avb)")

    assemble_super(
        out_fw,
        raw_parts,
        plan,
        args,
        log,
        allow_reuse=(
            not bool(avb_patch.get("vendor"))
            and gsi is None
            and not blobs
            and not overridden
        ),
    )

    write_flash_items(out, firmware_copied, log)

    script_names = install_scripts(
        out,
        scripts_dir,
        props,
        package_models,
        plan,
        args,
        target_platform,
        avb_stripped,
        devcfg_type,
        log,
    )

    platform_tools = _install_platform_tools(out, args, target_platform, log)
    if not args.keep_raw:
        shutil.rmtree(raw_dir, ignore_errors=True)
    else:
        log("raw images kept in .raw/")

    model_regex = "|".join(package_models)
    if script_names:
        (out / "README.md").write_text(
            render_package_readme(
                package=package,
                props=props,
                model_regex=model_regex,
                oem_name=plan.oem_name,
                vgc_name=plan.vgc_name,
                oem_variant_count=len(packaged_oem),
                all_oem=getattr(args, "all_oem", False),
                device_size=plan.device_size,
                target_platform=target_platform,
                platform_tools_bundled=bool(platform_tools),
                avb_stripped=avb_stripped,
                gsi=gsi,
                gsi_skipped=plan.dropped,
            ),
            encoding="utf-8",
        )
        log("README.md: package usage notes")

    # Hash the payload once, then add the two generated report files.  The
    # build log is excluded because it is still open.
    payload_records = collect_records(out)
    firmware_records = [
        record
        for record in payload_records
        if record["file"].startswith("firmware-update/")
    ]

    meta_dir = out / "meta"
    meta_dir.mkdir(exist_ok=True)
    build_md = meta_dir / "BUILD.md"
    build_md.write_text(
        render_build_md(
            package,
            props,
            plan.device_size,
            plan.device_size_source,
            plan.sizes,
            plan.oem_name,
            plan.oem_note,
            plan.vgc_name,
            plan.vgc_note,
            firmware_records,
            log,
            device=probed_device,
            keep_serial=args.keep_serial,
            target_platform=target_platform,
            oem_variant_count=len(packaged_oem),
            avb_stripped=avb_stripped,
            avb_patch=avb_patch,
            gsi=gsi,
            gsi_kernel=gsi_kernel,
            gsi_skipped=plan.dropped,
            overrides=overrides_report,
            recovery=recovery,
        ),
        encoding="utf-8",
    )

    summary = {
        "source_package": package.name,
        "output_dir": out.name,
        "device": props["pre-device"],
        "hardware_devices": props.get("hardware-device", ""),
        "model_candidates": models,
        "package_models": package_models,
        "target_device": (
            probed_device.to_dict(keep_serial=args.keep_serial)
            if probed_device
            else None
        ),
        "serial_redacted": bool(probed_device) and not args.keep_serial,
        "build": props["post-build"],
        "version": props.get("post-version"),
        "target_platform": target_platform,
        "platform_tools": platform_tools,
        "super_device_size": plan.device_size,
        "super_device_size_source": plan.device_size_source,
        "super_partitions": plan.sizes,
        "gsi_skipped_partitions": plan.dropped,
        "gsi": gsi.to_dict() if gsi else None,
        "gsi_kernel": gsi_kernel,
        "vendor_blobs": (
            {name: blob.to_dict() for name, blob in blobs.items()}
            if blobs
            else None
        ),
        "recovery": recovery.to_dict() if recovery else None,
        "devcfg_type": devcfg_type,
        "firmware": firmware_copied,
        "oem_variant": plan.oem_name,
        "oem_variants_packaged": packaged_oem,
        "all_oem_variants": getattr(args, "all_oem", False),
        "vgc_variant": plan.vgc_name,
        "scripts": script_names,
        "fsck": fsck_results,
        "avb": avb_results,
        "avb_stripped": avb_stripped,
        "avb_patch": avb_patch,
        "overrides": overrides_report,
    }
    build_json = meta_dir / "build.json"
    build_json.write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    records = sorted(
        payload_records
        + [_record(out, build_md), _record(out, build_json)],
        key=lambda record: record["file"],
    )
    manifest = write_manifest(out, log, records)

    log("=== done ===")
    log(f"package: {display_out}")
    log(f"size: {fmt_size(sum(record['size'] for record in manifest))}")
    if script_names:
        if target_platform == "windows":
            log(f"run: cd {display_out} && .\\verify.cmd && .\\flash.cmd")
            log("full flash: .\\flash-full.cmd (writes bootloader and UFS firmware)")
            if avb_stripped:
                log("after modifying an image: .\\resign.cmd boot")
        else:
            log(
                f"run: cd {display_out} && chmod +x ./*.sh && "
                "./verify.sh && ./flash.sh"
            )
            log("full flash: ./flash-full.sh (writes bootloader and UFS firmware)")
            if avb_stripped:
                log("after modifying an image: ./resign.sh boot")
    return 0
