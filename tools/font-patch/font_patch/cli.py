"""Command-line entry point for the standalone font patch tool."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from pathlib import Path

from common.util import fmt_size, prune_empty_dirs
from ota2fastboot.errors import ToolError

from . import __version__
from .errors import FontPatchError
from .log import Log
from .module import (
    ModulePlan,
    check_module_target,
    plan_module,
    write_module,
)
from .patch import write_overrides
from .plan import Plan, make_plan
from .profile import list_profiles, load_profile, resolve_roles
from .profile_plan import ProfilePlan, make_profile_plan
from .sfnt import describe_axes, parse_faces
from .sources import cleanup_work, open_device_source, open_source

_DEFAULT_PARTITIONS = "system,product,system_ext"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="font-patch",
        description=(
            "Build an overrides directory that replaces Android system fonts "
            "with a custom font.  The output is consumed by "
            "`ota2fastboot --overrides DIR`."
        ),
    )
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument(
        "--font",
        type=Path,
        help="custom TTF / OTF / TTC file (TTC: choose a face with --face)",
    )
    parser.add_argument(
        "--profile",
        metavar="NAME|DIR",
        help=(
            "apply a font profile (built-in name under tools/font-patch/profiles "
            "or a directory containing profile.json); mutually exclusive with "
            "--font"
        ),
    )
    parser.add_argument(
        "--list-profiles",
        action="store_true",
        help="list built-in font profiles and exit",
    )
    parser.add_argument(
        "--output",
        type=Path,
        metavar="DIR",
        help=(
            "overrides directory to write; must be empty unless --force; "
            "optional when --module-zip is given"
        ),
    )
    source = parser.add_argument_group("source")
    source.add_argument(
        "--source",
        type=Path,
        help=(
            "update-full OTA directory, GSI image / directory, raw partition "
            "image directory, or an extracted system tree"
        ),
    )
    source.add_argument(
        "--ota",
        type=Path,
        help="update-full OTA directory (product / system_ext)",
    )
    source.add_argument(
        "--gsi",
        type=Path,
        help="GSI image or directory (system); combine with --ota for the "
        "same layout the converter builds",
    )
    source.add_argument(
        "--from-device",
        nargs="?",
        const="",
        metavar="SERIAL",
        help=(
            "read fonts, configs and updatable APK resources from a connected "
            "adb device; omit SERIAL when exactly one device is connected "
            "(ANDROID_SERIAL is also respected)"
        ),
    )
    module = parser.add_argument_group("module")
    module.add_argument(
        "--module-zip",
        type=Path,
        metavar="FILE",
        help=(
            "write a compact Magisk / KernelSU font module zip (one font "
            "copy, install-time hardlinks and boot-time sha256 relink "
            "check); requires --from-device and cannot be combined with "
            "--name-clone; --output may be omitted to skip writing overrides"
        ),
    )
    module.add_argument(
        "--module-id",
        metavar="ID",
        help="override the generated module.prop id (requires --module-zip)",
    )
    module.add_argument(
        "--module-author",
        metavar="NAME",
        help="override the generated module.prop author (requires --module-zip)",
    )
    parser.add_argument(
        "--scope",
        choices=("main", "latin", "cjk", "all"),
        default="main",
        help=(
            "font slots to replace: main = Latin + CJK (default), latin, cjk, "
            "or all text scripts; emoji / symbols / clock are always kept"
        ),
    )
    parser.add_argument(
        "--face",
        type=int,
        default=0,
        help="face index when --font is a TTC collection (default: 0)",
    )
    parser.add_argument(
        "--ttc",
        choices=("wrap", "reference"),
        default="wrap",
        help=(
            "how to fill .ttc slots: wrap the custom face into a TTC (default) "
            "or emit a .ttf and rewrite the configuration reference"
        ),
    )
    parser.add_argument(
        "--theme-fonts",
        action="store_true",
        help=(
            "also replace the selectable theme fonts declared in "
            "fonts_customization.xml (off by default)"
        ),
    )
    parser.add_argument(
        "--name-clone",
        action="store_true",
        help=(
            "give each target font the target's name table so GMS sees the "
            "expected family; creates one copy per target name (large; "
            "incompatible with --module-zip)"
        ),
    )
    parser.add_argument(
        "--include",
        action="append",
        default=[],
        metavar="GLOB",
        help="extra slot glob (partition/path or basename), may be repeated",
    )
    parser.add_argument(
        "--exclude",
        action="append",
        default=[],
        metavar="GLOB",
        help="slot glob to skip, may be repeated",
    )
    parser.add_argument(
        "--partitions",
        default=_DEFAULT_PARTITIONS,
        help=(
            "partitions to read from an OTA or device "
            f"(default: {_DEFAULT_PARTITIONS})"
        ),
    )
    parser.add_argument(
        "--work-dir",
        type=Path,
        help=(
            "temporary extraction directory (default: a timestamped directory "
            "under build/tmp/font-patch)"
        ),
    )
    parser.add_argument(
        "--keep-work",
        action="store_true",
        help="keep extracted OTA / GSI files under --work-dir",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help=(
            "print the plan without writing the overrides directory or "
            "module zip"
        ),
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="print a machine-readable summary to stdout",
    )
    parser.add_argument(
        "--report",
        type=Path,
        metavar="FILE",
        help="write the JSON summary to FILE (must be outside --output)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help=(
            "allow writing into a non-empty --output directory and "
            "overwriting an existing --module-zip"
        ),
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="show per-file details",
    )
    return parser


def _repo_root() -> Path:
    # tools/font-patch/font_patch/cli.py -> repository root
    candidate = Path(__file__).resolve().parents[3]
    if (candidate / ".agents").is_dir() or (candidate / "ota2fastboot").is_dir():
        return candidate
    return Path.cwd()


def _default_work_dir() -> Path:
    # Scratch directory under build/tmp/, created with mkdtemp so the
    # name is unique and cleanup can only remove what this run created.
    root = _repo_root()
    base = root / "build" / "tmp" / "font-patch"
    base.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix="work-", dir=base))


def _parse_partitions(value: str) -> set[str]:
    result = {item.strip() for item in value.split(",") if item.strip()}
    allowed = {"system", "product", "system_ext"}
    unknown = result - allowed
    if unknown:
        raise FontPatchError(
            "unsupported --partitions entries: " + ", ".join(sorted(unknown))
        )
    if not result:
        raise FontPatchError("--partitions must not be empty")
    return result


def _plan_dict(plan: Plan) -> dict:
    selected = plan.selected
    selected_bytes = sum(slot.size for slot in selected)
    return {
        "font": {
            "path": str(plan.custom_path),
            "family": plan.custom.family_name(),
            "axes": {
                axis.tag: [axis.minimum, axis.default, axis.maximum]
                for axis in plan.custom.axes.values()
            },
            "variable": bool(plan.custom.axes),
        },
        "source": {
            "kind": plan.source.kind,
            "partitions": sorted(plan.source.partitions),
            "notes": plan.source.notes,
            "device": (
                plan.source.device.as_dict()
                if plan.source.device is not None
                else None
            ),
        },
        "scope": plan.scope,
        "ttc": plan.ttc_mode,
        "name_clone": plan.name_clone,
        "theme_fonts": plan.theme_fonts,
        "fallback_codepoints": len(plan.fallback_codepoints),
        "updatable": {
            "detected": plan.updatable_names,
            "mapped": (
                list(plan.updatable_family.post_script_names)
                if plan.updatable_family is not None
                else []
            ),
            "config": (
                plan.updatable_family.config_key
                if plan.updatable_family is not None
                else None
            ),
            "family": (
                plan.updatable_family.family_name
                if plan.updatable_family is not None
                else None
            ),
            "font": (
                plan.updatable_family.font_filename
                if plan.updatable_family is not None
                else None
            ),
        },
        "configs": [
            {
                "path": config.logical_path,
                "families": config.family_count,
                "fonts": len(config.fonts),
            }
            for config in plan.configs
        ],
        "slots": {
            "total": len(plan.slots),
            "selected": len(selected),
            "protected": sum(1 for slot in plan.slots if slot.protected),
            "skipped": sum(
                1 for slot in plan.slots if not slot.selected and not slot.protected
            ),
            "selected_source_bytes": selected_bytes,
            "files": [
                {
                    "path": slot.logical_path,
                    "category": slot.category,
                    "selected": slot.selected,
                    "reason": slot.reason,
                    "size": slot.size,
                    "ttc": slot.is_ttc,
                    "faces": slot.face_count if slot.is_ttc else None,
                    "output": slot.output_rel,
                }
                for slot in plan.slots
            ],
        },
    }


def _print_plan(plan: Plan, json_mode: bool) -> None:
    if json_mode:
        return
    print("=== font ===")
    family = plan.custom.family_name() or "unknown"
    print(f"  family: {family}")
    print(f"  axes: {describe_axes(plan.custom)}")
    print(f"  scope: {plan.scope}")
    print("=== source ===")
    for line in plan.source.describe():
        print(f"  {line}")
    print("=== configs ===")
    for config in plan.configs:
        print(
            f"  {config.logical_path}: {config.family_count} families, "
            f"{len(config.fonts)} font references"
        )
    selected = plan.selected
    print("=== slots ===")
    print(
        f"  total: {len(plan.slots)}, selected: {len(selected)}, "
        f"protected: {sum(1 for slot in plan.slots if slot.protected)}"
    )
    for slot in selected:
        print(
            f"  + {slot.logical_path} [{slot.category}]"
            + (f" -> {slot.output_rel}" if slot.output_rel != slot.rel else "")
        )
    skipped = [slot for slot in plan.slots if not slot.selected and not slot.protected]
    reasons: dict[str, int] = {}
    for slot in skipped:
        reasons[slot.reason] = reasons.get(slot.reason, 0) + 1
    for reason, count in sorted(reasons.items()):
        print(f"  - {count} skipped: {reason}")
    if selected:
        print(
            f"  source font bytes: {fmt_size(sum(slot.size for slot in selected))}"
        )
    if plan.fallback_codepoints:
        print(
            f"  fallback codepoints kept on system fonts: "
            f"{len(plan.fallback_codepoints)}"
        )
    if plan.updatable_names:
        print("=== updatable fonts ===")
        print(f"  detected: {len(plan.updatable_names)}")
        if plan.updatable_family is not None:
            mapping = plan.updatable_family
            print(
                f"  hidden family: {mapping.family_name} in "
                f"{mapping.config_key} -> {mapping.font_filename}"
            )
            print(f"  mapped: {len(mapping.post_script_names)}")


def _profile_plan_dict(plan: ProfilePlan) -> dict:
    return {
        "profile": {
            "name": plan.profile.name,
            "description": plan.profile.description,
            "manifest": str(plan.profile.manifest),
            "roles": {
                name: [
                    {
                        "file": str(face.path),
                        "index": face.index,
                        "weight": face.weight,
                        "style": face.style,
                        "family": face.family,
                    }
                    for face in faces
                ]
                for name, faces in plan.roles.items()
            },
        },
        "source": {
            "kind": plan.source.kind,
            "partitions": sorted(plan.source.partitions),
            "notes": plan.source.notes,
            "device": (
                plan.source.device.as_dict()
                if plan.source.device is not None
                else None
            ),
        },
        "scope": plan.scope,
        "theme_fonts": plan.theme_fonts,
        "fallback_codepoints": len(plan.fallback_codepoints),
        "updatable": {
            "detected": plan.updatable_names,
            "mapped": (
                list(plan.updatable_family.post_script_names)
                if plan.updatable_family is not None
                else []
            ),
            "config": (
                plan.updatable_family.config_key
                if plan.updatable_family is not None
                else None
            ),
            "family": (
                plan.updatable_family.family_name
                if plan.updatable_family is not None
                else None
            ),
            "font": (
                plan.updatable_family.font_filename
                if plan.updatable_family is not None
                else None
            ),
        },
        "configs": [
            {
                "path": config.logical_path,
                "families": config.family_count,
                "fonts": len(config.fonts),
            }
            for config in plan.configs
        ],
        "outputs": [
            {
                "path": output.logical_path,
                "source": str(output.source_path),
                "size": output.size,
                "ttc": output.is_ttc,
                "faces": output.face_count,
                "roles": sorted(output.roles),
                "indexes": sorted(output.face_indexes),
            }
            for output in plan.outputs
        ],
        "replacements": [
            replacement.as_dict() for replacement in plan.replacements
        ],
        "skipped": dict(sorted(plan.skipped.items())),
    }


def _print_profile_plan(plan: ProfilePlan, json_mode: bool) -> None:
    if json_mode:
        return
    print("=== profile ===")
    print(f"  name: {plan.profile.name}")
    if plan.profile.description:
        print(f"  description: {plan.profile.description}")
    print(
        f"  roles: {len(plan.roles)}, faces: "
        f"{sum(len(faces) for faces in plan.roles.values())}"
    )
    print(f"  scope: {plan.scope}")
    print("=== source ===")
    for line in plan.source.describe():
        print(f"  {line}")
    print("=== configs ===")
    for config in plan.configs:
        print(
            f"  {config.logical_path}: {config.family_count} families, "
            f"{len(config.fonts)} font references"
        )
    print("=== replacements ===")
    for replacement in plan.replacements:
        target = replacement.family or replacement.lang or ""
        if replacement.fallback_for:
            target += f" (fallbackFor={replacement.fallback_for})"
        old = ", ".join(replacement.old_filenames)
        print(
            f"  {replacement.action}: {replacement.config} [{replacement.role}] "
            f"{target}"
            + (f": {old}" if old else "")
            + f" -> {len(replacement.new_fonts)} font(s)"
        )
    for reason, count in sorted(plan.skipped.items()):
        print(f"  - {count} skipped: {reason}")
    print("=== outputs ===")
    for output in plan.outputs:
        print(
            f"  + {output.logical_path} [{', '.join(sorted(output.roles))}] "
            f"({fmt_size(output.size)}"
            + (f", {output.face_count} faces" if output.is_ttc else "")
            + ")"
        )
    if plan.fallback_codepoints:
        print(
            f"  fallback codepoints kept on system fonts: "
            f"{len(plan.fallback_codepoints)}"
        )
    if plan.updatable_names:
        print("=== updatable fonts ===")
        print(f"  detected: {len(plan.updatable_names)}")
        if plan.updatable_family is not None:
            mapping = plan.updatable_family
            print(
                f"  hidden family: {mapping.family_name} in "
                f"{mapping.config_key} -> {mapping.font_filename}"
            )
            print(f"  mapped: {len(mapping.post_script_names)}")


def _print_module_plan(
    module_plan: ModulePlan, dry_run: bool, json_mode: bool
) -> None:
    if json_mode:
        return
    metadata = module_plan.metadata
    print("=== module ===")
    print(f"  id: {metadata.id}")
    print(f"  name: {metadata.name}")
    print(f"  version: {metadata.version} (versionCode {metadata.version_code})")
    print(f"  author: {metadata.author}")
    print(f"  path: {module_plan.target}")
    for name, prefix in sorted(module_plan.prefixes.items()):
        print(f"  {name}: /{prefix}")
    fonts = module_plan.fonts or [module_plan.font]
    if module_plan.multi_font:
        print(f"  fonts: {len(fonts)} (packaged once each)")
        for font in fonts:
            print(f"    {font.path} <- {font.logical}")
    else:
        print(
            f"  font: {module_plan.font.path} <- {module_plan.font.logical} "
            "(single packaged copy)"
        )
    print(
        f"  targets: {len(module_plan.targets)} "
        "(hardlinked by customize.sh at install time)"
    )
    print(
        f"  files: {len(module_plan.planned_paths())} "
        "(module.prop, README.md, common.sh, customize.sh, "
        f"post-fs-data.sh, fonts.list, {len(fonts)} font(s), "
        f"{len(module_plan.configs)} config(s))"
    )
    if dry_run:
        print("  dry-run: zip not written")


def _inside(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
    except ValueError:
        return False
    return True


def _check_output_location(
    output: Path | None, sources: list[Path | None], dry_run: bool
) -> None:
    if output is None or dry_run:
        return
    for source in sources:
        if source is None or not source.is_dir():
            continue
        if _inside(output, source):
            raise FontPatchError(
                f"--output must not be inside the read-only source: {source}"
            )


def _same_path(left: Path, right: Path) -> bool:
    return left.resolve() == right.resolve()


def _check_report_target(
    report: Path | None, output: Path | None, module_zip: Path | None
) -> None:
    if report is None:
        return
    if output is not None:
        try:
            report.resolve().relative_to(output.resolve())
        except ValueError:
            pass
        else:
            raise FontPatchError("--report must be outside --output")
    if module_zip is not None and _same_path(report, module_zip):
        raise FontPatchError("--report must not be the same file as --module-zip")


def _write_report(path: Path, data: dict, output: Path | None) -> None:
    if output is not None:
        try:
            path.resolve().relative_to(output.resolve())
        except ValueError:
            pass
        else:
            raise FontPatchError("--report must be outside --output")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    log = Log(verbose=args.verbose, stderr_info=args.json)

    try:
        if args.list_profiles:
            names = list_profiles()
            if args.json:
                print(
                    json.dumps(
                        {"profiles": names}, ensure_ascii=False, indent=2
                    )
                )
            else:
                if not names:
                    print("(no built-in profiles)")
                for name in names:
                    profile = load_profile(name)
                    suffix = (
                        f" - {profile.description}"
                        if profile.description
                        else ""
                    )
                    print(f"{name}{suffix}")
            return 0
        if args.font is None and args.profile is None:
            raise FontPatchError("pass --font or --profile")
        if args.font is not None and args.profile is not None:
            raise FontPatchError(
                "--font and --profile are mutually exclusive"
            )
        if args.profile is not None and args.name_clone:
            raise FontPatchError(
                "--profile cannot be combined with --name-clone"
            )
        if args.profile is not None and args.face != 0:
            raise FontPatchError(
                "--face only applies to --font; profile roles select their own faces"
            )
        if args.profile is not None and args.ttc != "wrap":
            raise FontPatchError(
                "--ttc only applies to --font; profile manages TTC references"
            )
        custom = None
        if args.font is not None:
            if not args.font.is_file():
                raise FontPatchError(f"custom font not found: {args.font}")
            faces = parse_faces(args.font.read_bytes())
            if args.face < 0 or args.face >= len(faces):
                raise FontPatchError(
                    f"{args.font}: face {args.face} does not exist "
                    f"(file has {len(faces)})"
                )
            custom = faces[args.face]
            if custom.family_name() is None and not custom.name_records():
                log.warn(f"{args.font}: no font name table found")

        partitions = _parse_partitions(args.partitions)
        from_device = args.from_device is not None
        if args.output is None and args.module_zip is None:
            raise FontPatchError("--output is required unless --module-zip is given")
        if from_device and (
            args.source is not None
            or args.ota is not None
            or args.gsi is not None
        ):
            raise FontPatchError(
                "--from-device cannot be combined with --source / --ota / --gsi"
            )
        if args.source is not None and (args.ota is not None or args.gsi is not None):
            raise FontPatchError("--source cannot be combined with --ota / --gsi")
        if not from_device and args.source is None and args.ota is None and args.gsi is None:
            raise FontPatchError(
                "pass --source, --ota, --gsi or --from-device"
            )
        if args.module_zip is not None and not from_device:
            raise FontPatchError("--module-zip requires --from-device")
        if args.module_zip is not None and args.name_clone:
            raise FontPatchError(
                "--module-zip cannot be combined with --name-clone: "
                "name cloning creates a separate font per target"
            )
        if (args.module_id is not None or args.module_author is not None) and (
            args.module_zip is None
        ):
            raise FontPatchError(
                "--module-id / --module-author require --module-zip"
            )

        _check_report_target(args.report, args.output, args.module_zip)
        if args.module_zip is not None:
            check_module_target(
                args.module_zip, args.output, args.force, args.dry_run
            )

        profile = None
        roles = None
        if args.profile is not None:
            profile = load_profile(args.profile)
            roles = resolve_roles(profile, log)

        auto_work = args.work_dir is None
        _check_output_location(
            args.output, [args.source, args.ota, args.gsi], args.dry_run
        )
        work = args.work_dir or _default_work_dir()
        work.mkdir(parents=True, exist_ok=True)
        source = None
        try:
            if from_device:
                source = open_device_source(
                    args.from_device or None, partitions, log
                )
            else:
                source = open_source(
                    args.source, args.ota, args.gsi, partitions, work, log
                )
            if profile is not None:
                assert roles is not None
                plan = make_profile_plan(
                    source=source,
                    profile=profile,
                    roles=roles,
                    scope=args.scope,
                    include=args.include,
                    exclude=args.exclude,
                    theme_fonts=args.theme_fonts,
                    log=log,
                )
                plan_data = _profile_plan_dict(plan)
                print_plan = _print_profile_plan
            else:
                assert custom is not None
                plan = make_plan(
                    source=source,
                    custom=custom,
                    custom_path=args.font,
                    scope=args.scope,
                    ttc_mode=args.ttc,
                    include=args.include,
                    exclude=args.exclude,
                    name_clone=args.name_clone,
                    theme_fonts=args.theme_fonts,
                    log=log,
                )
                plan_data = _plan_dict(plan)
                print_plan = _print_plan
            module_plan = None
            if args.module_zip is not None:
                module_plan = plan_module(
                    plan,
                    args.module_zip,
                    args.module_id,
                    args.module_author,
                    _repo_root(),
                )
            if module_plan is not None:
                plan_data["module"] = module_plan.as_dict(dry_run=True)

            if args.dry_run:
                print_plan(plan, args.json)
                if module_plan is not None:
                    _print_module_plan(module_plan, True, args.json)
                plan_data["dry_run"] = True
                if args.json:
                    print(json.dumps(plan_data, ensure_ascii=False, indent=2))
                if args.report:
                    _write_report(args.report, plan_data, args.output)
                return 0

            print_plan(plan, args.json)
            plan_data["dry_run"] = False
            temp_output: Path | None = None
            output = args.output
            if output is None:
                temp_output = Path(
                    tempfile.mkdtemp(prefix="overrides-", dir=work)
                )
                output = temp_output
            try:
                report = write_overrides(plan, output, args.force, log)
                if args.output is not None:
                    plan_data["output"] = {
                        "path": str(args.output),
                        "files": [
                            {
                                "path": item.logical,
                                "size": item.size,
                                "sha256": item.sha256,
                                "linked": item.linked,
                            }
                            for item in report.files
                        ],
                        "configs": report.configs,
                        "unique_bytes": report.unique_bytes,
                        "apparent_bytes": report.apparent_bytes,
                        "hardlinks": report.links,
                        "warnings": report.warnings,
                        "dropped_codepoints": report.dropped_codepoints,
                    }
                module_result = None
                if module_plan is not None:
                    module_result = write_module(
                        module_plan, output, report, args.force, log
                    )
                    plan_data["module"] = module_result.as_dict()
                if args.report:
                    _write_report(args.report, plan_data, args.output)
                if args.json:
                    print(json.dumps(plan_data, ensure_ascii=False, indent=2))
                else:
                    if args.output is not None:
                        print("=== output ===")
                        print(f"  {args.output}")
                        print(
                            f"  {len(report.files)} files, "
                            f"{fmt_size(report.unique_bytes)} unique, "
                            f"{fmt_size(report.apparent_bytes)} apparent, "
                            f"{report.links} hardlink(s)"
                        )
                    for warning in report.warnings:
                        print(f"  warning: {warning}")
                    if module_result is not None:
                        metadata = module_result.plan.metadata
                        print("=== module ===")
                        print(f"  {module_result.plan.target}")
                        print(
                            f"  id: {metadata.id}, name: {metadata.name}, "
                            f"version: {metadata.version}"
                        )
                        print(f"  author: {metadata.author}")
                        print(
                            f"  sha256: {module_result.sha256}, "
                            f"{len(module_result.files)} files"
                        )
                        if module_result.plan.multi_font:
                            print(
                                f"  fonts: {len(module_result.plan.fonts)} "
                                f"packaged, "
                                f"{len(module_result.plan.targets)} "
                                "hardlink target(s)"
                            )
                        else:
                            print(
                                f"  font: {module_result.plan.font.path} "
                                f"({len(module_result.plan.targets)} hardlink target(s))"
                            )
                        print(
                            "  install: Magisk Manager / KernelSU Manager -> "
                            "install from storage"
                        )
                    if args.output is not None:
                        print(
                            "  next: pass this directory to `ota2fastboot --overrides`"
                        )
                return 0
            finally:
                if temp_output is not None:
                    shutil.rmtree(temp_output, ignore_errors=True)
        finally:
            if source is not None:
                source.close()
            # Only remove the timestamped directory this run created.  A
            # user-supplied --work-dir may contain unrelated files.
            if auto_work and not args.keep_work:
                cleanup_work(work)
                prune_empty_dirs(work.parent, _repo_root() / "build")
    except (FontPatchError, ToolError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
