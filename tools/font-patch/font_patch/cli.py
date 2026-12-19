"""Command-line entry point for the standalone font patch tool."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

from common.util import fmt_size, prune_empty_dirs
from ota2fastboot.errors import ToolError

from . import __version__
from .errors import FontPatchError
from .log import Log
from .patch import write_overrides
from .plan import Plan, make_plan
from .sfnt import describe_axes, parse_faces
from .sources import cleanup_work, open_source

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
        required=True,
        help="custom TTF / OTF / TTC file (TTC: choose a face with --face)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        required=True,
        metavar="DIR",
        help="overrides directory to write; must be empty unless --force",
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
            "expected family; creates one copy per target name (large)"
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
        help=f"OTA partitions to extract (default: {_DEFAULT_PARTITIONS})",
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
        help="print the plan without writing the overrides directory",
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
        help="allow writing into a non-empty --output directory",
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


def _inside(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
    except ValueError:
        return False
    return True


def _check_output_location(
    output: Path, sources: list[Path | None], dry_run: bool
) -> None:
    if dry_run:
        return
    for source in sources:
        if source is None or not source.is_dir():
            continue
        if _inside(output, source):
            raise FontPatchError(
                f"--output must not be inside the read-only source: {source}"
            )


def _write_report(path: Path, data: dict, output: Path) -> None:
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
    log = Log(verbose=args.verbose)

    try:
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
        if args.source is not None and (args.ota is not None or args.gsi is not None):
            raise FontPatchError("--source cannot be combined with --ota / --gsi")
        if args.source is None and args.ota is None and args.gsi is None:
            raise FontPatchError("pass --source, --ota or --gsi")

        auto_work = args.work_dir is None
        _check_output_location(
            args.output, [args.source, args.ota, args.gsi], args.dry_run
        )
        work = args.work_dir or _default_work_dir()
        work.mkdir(parents=True, exist_ok=True)
        source = None
        try:
            source = open_source(
                args.source, args.ota, args.gsi, partitions, work, log
            )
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

            if args.dry_run:
                _print_plan(plan, args.json)
                plan_data["dry_run"] = True
                if args.json:
                    print(json.dumps(plan_data, ensure_ascii=False, indent=2))
                if args.report:
                    _write_report(args.report, plan_data, args.output)
                return 0

            _print_plan(plan, args.json)
            report = write_overrides(plan, args.output, args.force, log)
            plan_data["dry_run"] = False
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
            if args.report:
                _write_report(args.report, plan_data, args.output)
            if args.json:
                print(json.dumps(plan_data, ensure_ascii=False, indent=2))
            else:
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
                print(
                    "  next: pass this directory to `ota2fastboot --overrides`"
                )
            return 0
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
