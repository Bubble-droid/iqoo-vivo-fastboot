"""Command-line entry point for gsi-adapt."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any

from common import detect_model, detect_namespace, valid_package
from common.util import prune_empty_dirs

from . import __version__
from .changes import Change
from .display import diff as diff_display
from .display import read_current as read_display_current
from .display import render_values_xml
from .display import validate as validate_display
from .errors import GsiAdaptError, ProfileMismatch
from .fod import diff as diff_fod
from .fod import read_current as read_fod_current
from .fod import validate as validate_fod
from .ims import plan as plan_ims
from .log import Log
from .patch import write_bytes, write_overrides
from .power import apply, read_power_profile, render_xml
from .probe import diff_power_profile, probe
from .profile import (
    check_device,
    check_gsi,
    list_profiles,
    load_profile,
    read_props,
)
from .props import plan as plan_props
from .rro import build_rro

_RESOURCE_DOMAINS = ("power", "display", "fod")
# Each resource domain builds its own overlay APK; ``overlay`` selects all of
# them.  Package names come from the git-derived namespace.
_ALL_DOMAINS = (*_RESOURCE_DOMAINS, "overlay", "ims", "props")
_DEFAULT_KEYSTORE = (
    Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    / "iqoo-vivo-fastboot"
    / "gsi-adapt.p12"
)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gsi-adapt",
        description=(
            "Adapt a GSI build to one device by generating files for "
            "`ota2fastboot --overrides DIR`. Supported content: one overlay "
            "APK per resource domain (power profile, display brightness and "
            "UDFPS geometry), the IMS stack and product init properties."
        ),
    )
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument(
        "--list-profiles",
        action="store_true",
        help="list built-in profiles and exit",
    )
    subparsers = parser.add_subparsers(dest="command")

    probe_parser = subparsers.add_parser(
        "probe",
        help="compare the device, the GSI and the profile without writing",
    )
    build_parser = subparsers.add_parser(
        "build",
        help=(
            "build the overlay APK and the extra files, then write them into "
            "an overrides directory"
        ),
    )
    for child in (probe_parser, build_parser):
        child.add_argument(
            "--profile",
            required=True,
            help="built-in profile name or a profile directory",
        )
        child.add_argument(
            "--device-props",
            type=Path,
            required=True,
            help="getprop snapshot used to verify the device and GSI",
        )
        child.add_argument(
            "--framework-res",
            type=Path,
            help=(
                "GSI framework-res.apk, also used as the aapt2 -I framework; "
                "required unless every selected domain is `ims` or `props`"
            ),
        )
        child.add_argument(
            "--allow-mismatch",
            action="store_true",
            help="continue even if the device/GSI does not match the profile",
        )
        child.add_argument("--json", action="store_true", help="print JSON to stdout")
        child.add_argument("--verbose", action="store_true")

    probe_parser.add_argument(
        "--battery-uevent",
        type=Path,
        help="snapshot of /sys/class/power_supply/battery/uevent",
    )

    build_parser.add_argument(
        "--output",
        type=Path,
        required=True,
        metavar="DIR",
        help="overrides directory consumed by `ota2fastboot --overrides`",
    )
    build_parser.add_argument(
        "--domain",
        choices=("all", *_ALL_DOMAINS),
        default="all",
        help=(
            "restrict the build; `power`/`display`/`fod` build only that "
            "domain's overlay APK, `overlay` builds all three, `ims` produces "
            "the IMS files, `props` produces the product init property script "
            "(default: everything in the profile)"
        ),
    )
    build_parser.add_argument(
        "--report",
        type=Path,
        help="write a Markdown report to this file",
    )
    build_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print the plan without building or writing files",
    )
    build_parser.add_argument(
        "--force",
        action="store_true",
        help="replace an APK previously written by this tool",
    )
    build_parser.add_argument(
        "--runtime",
        action="store_true",
        help=(
            "build a non-static APK for `adb install` + `cmd overlay enable`; "
            "the package name gets a .runtime suffix"
        ),
    )
    build_parser.add_argument(
        "--keystore",
        type=Path,
        default=_DEFAULT_KEYSTORE,
        help=f"APK signing keystore (default: {_DEFAULT_KEYSTORE})",
    )
    build_parser.add_argument(
        "--model",
        help=(
            "model segment used in generated package names "
            "(default: detected from git remote, e.g. pd2172f)"
        ),
    )
    build_parser.add_argument(
        "--namespace-owner",
        help="override the owner segment of generated package names",
    )
    build_parser.add_argument(
        "--namespace-project",
        help="override the project segment of generated package names",
    )
    build_parser.add_argument(
        "--ims-apk",
        type=Path,
        help=(
            "IMS stack APK to install for the `ims` domain (for example the "
            "Qualcomm `org.codeaurora.ims` build that TrebleApp downloads); "
            "it is copied into the overrides directory, never into this repo"
        ),
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.list_profiles:
        for name in list_profiles():
            print(name)
        return 0
    if not args.command:
        parser.print_help()
        return 2
    log = Log(verbose=args.verbose)
    try:
        return _run(args, log)
    except (GsiAdaptError, ProfileMismatch) as exc:
        log.error(str(exc))
        return 1


def _run(args: argparse.Namespace, log: Log) -> int:
    profile, _profile_dir = load_profile(args.profile)
    features, want_ims, want_props = _selected_parts(
        getattr(args, "domain", "all"), profile
    )
    want_overlay = bool(features)

    namespace = detect_namespace(
        repo=Path(__file__).resolve().parents[3],
        owner=getattr(args, "namespace_owner", None),
        project=getattr(args, "namespace_project", None),
        model=getattr(args, "model", None) or detect_model(profile.get("name")),
    )

    needs_framework = args.command == "probe" or want_overlay
    if needs_framework and args.framework_res is None:
        raise GsiAdaptError(
            "--framework-res is required for the power/display overlay and "
            "for probe"
        )

    props = read_props(args.device_props)
    warnings, errors = check_device(profile, props)
    gsi_warnings, gsi_errors = check_gsi(profile, props)
    warnings += gsi_warnings
    errors += gsi_errors
    if errors and not args.allow_mismatch:
        raise ProfileMismatch("device/GSI does not match profile: " + "; ".join(errors))

    if args.command == "probe":
        battery_text = None
        if args.battery_uevent:
            battery_text = args.battery_uevent.read_text(
                encoding="utf-8", errors="replace"
            )
        result = probe(
            profile, props, args.framework_res, battery_text, warnings, errors
        )
        _print_probe(result, args.json)
        return 1 if result["errors"] and not args.allow_mismatch else 0

    for warning in warnings:
        log.warn(warning)
    for error in errors:
        log.warn(f"ignored mismatch: {error}")
    printed_warnings = len(warnings)

    plans: list[dict[str, Any]] = []
    if want_overlay:
        plans.extend(_plan_overlays(profile, args, namespace, features))
    if want_ims:
        plans.append(_plan_ims(_section(profile, "ims"), args, props))
    if want_props:
        plans.append(_plan_props(_section(profile, "props"), args, props))
    for plan in plans:
        warnings.extend(plan.get("warnings", []))
    if args.dry_run:
        _print_build_plan(profile, props, plans, args.json)
        return 0

    args.output.parent.mkdir(parents=True, exist_ok=True)
    sdks = profile.get("gsi", {}).get("sdks") or [36]
    target_sdk = int(sdks[0])
    repo = Path(__file__).resolve().parents[3]
    tmp_base = repo / "build" / "tmp" / "gsi-adapt"
    try:
        for plan in plans:
            if plan["kind"] != "overlay":
                plan["written"] = _write_files(plan, args)
                continue
            # Build the overlay in the shared scratch tree, not next to the output.
            tmp_base.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(
                prefix="overlay-", dir=str(tmp_base)
            ) as work:
                apk = build_rro(
                    plan["package"],
                    plan["priority"],
                    args.framework_res,
                    Path(work),
                    args.keystore,
                    files=plan["files"],
                    values_xml=plan["values_xml"],
                    static=not args.runtime,
                    target_sdk=target_sdk,
                )
                record = write_overrides(
                    apk, plan["relative"], args.output, args.force
                )
            plan["written"] = [
                {
                    "logical": record.logical,
                    "target": plan["target"],
                    "size": record.size,
                    "sha256": record.sha256,
                }
            ]
            plan["sha256"] = record.sha256
            plan["size"] = record.size
    finally:
        prune_empty_dirs(tmp_base, repo / "build")

    packages = [p["package"] for p in plans if p["kind"] == "overlay"]
    stale = _stale_overlays(args.output, packages)
    if stale:
        warnings.append(
            "older merged/per-domain overlays are still in --output: "
            + ", ".join(stale)
            + "; delete them so only the current APKs stay enabled"
        )

    result = {
        "profile": profile.get("name"),
        "runtime": bool(args.runtime),
        "plans": [_public_plan(plan) for plan in plans],
        "warnings": warnings,
    }
    if args.report:
        _write_report(args.report, args.output, result, props)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        for plan in plans:
            for item in plan.get("written", []):
                log.info(f"wrote {item['logical']} ({item['size']} bytes)")
                log.info(f"sha256 {item['sha256']}")
        for warning in warnings:
            log.warn(warning)
        if args.runtime:
            log.info("next: install and enable each overlay for a quick test")
            for plan in plans:
                if plan["kind"] != "overlay":
                    continue
                for item in plan.get("written", []):
                    log.info(f"  adb install -r {args.output / item['logical']}")
                    log.info(
                        f"  adb shell cmd overlay enable --user 0 "
                        f"{plan.get('package')}"
                    )
        else:
            log.info("next: pass this directory to `ota2fastboot --overrides`")
    return 0


def _selected_parts(
    requested: str, profile: dict[str, Any]
) -> tuple[tuple[str, ...], bool, bool]:
    """Return ``(features, want_ims, want_props)`` for ``--domain``."""

    available = tuple(
        domain
        for domain in _RESOURCE_DOMAINS
        if isinstance(profile.get(_section_name(domain)), dict)
    )
    has_ims = isinstance(profile.get("ims"), dict)
    has_props = isinstance(profile.get("props"), dict)
    if requested == "all":
        if not available and not has_ims and not has_props:
            raise GsiAdaptError(
                "profile has no power_profile, display, fod, ims or props "
                "section"
            )
        return available, has_ims, has_props
    if requested == "overlay":
        if not available:
            raise GsiAdaptError(
                "profile has no power_profile, display or fod section"
            )
        return available, False, False
    if requested in _RESOURCE_DOMAINS:
        if requested not in available:
            raise GsiAdaptError(f"profile has no {_section_name(requested)} section")
        return (requested,), False, False
    if requested == "ims":
        if not has_ims:
            raise GsiAdaptError("profile has no ims section")
        return (), True, False
    if requested == "props":
        if not has_props:
            raise GsiAdaptError("profile has no props section")
        return (), False, True
    raise GsiAdaptError(f"unknown domain {requested!r}")


def _section_name(domain: str) -> str:
    return "power_profile" if domain == "power" else domain


def _section(profile: dict[str, Any], domain: str) -> dict[str, Any]:
    section = profile.get(_section_name(domain))
    if not isinstance(section, dict):
        raise GsiAdaptError(f"profile has no {_section_name(domain)} section")
    return section


def _overlay_priority(profile: dict[str, Any]) -> int:
    """Return the shared overlay priority, with a legacy per-domain fallback."""

    shared = profile.get("overlay")
    if isinstance(shared, dict):
        return int(shared.get("priority", 500))
    sections = [
        profile[_section_name(domain)]
        for domain in _RESOURCE_DOMAINS
        if isinstance(profile.get(_section_name(domain)), dict)
    ]
    if not sections:
        raise GsiAdaptError(
            "profile has no power_profile, display or fod section"
        )
    return int(sections[0].get("priority", 500))


def _package_override(profile: dict[str, Any]) -> str | None:
    """Honour an explicit package in the profile, otherwise derive from git."""

    shared = profile.get("overlay")
    if isinstance(shared, dict) and shared.get("package"):
        value = str(shared["package"])
        if not valid_package(value):
            raise GsiAdaptError(f"invalid overlay package name: {value!r}")
        return value
    return None


def _plan_overlays(
    profile: dict[str, Any],
    args: argparse.Namespace,
    namespace: Any,
    features: tuple[str, ...],
) -> list[dict[str, Any]]:
    """Plan one overlay APK per selected resource domain.

    Each domain gets its own package
    ``io.github.<owner>.<project>.overlay.<feature>.<model>`` so the APKs can be
    enabled or disabled independently.  Domain names are normalized by the
    namespace helper; ``power`` maps to the ``power_profile`` profile section.
    """

    priority = _overlay_priority(profile)
    override = _package_override(profile)
    plans: list[dict[str, Any]] = []

    for domain in features:
        package = override or namespace.overlay_package(domain)
        output_package = package + (".runtime" if args.runtime else "")
        relative = (
            f"{output_package}.apk"
            if args.runtime
            else f"product/overlay/{output_package}.apk"
        )
        target = args.output / relative
        files: dict[str, str] = {}
        values: dict[str, Any] = {}
        arrays: dict[str, list[Any]] = {}
        fractions: dict[str, str] = {}
        changes: list[Change] = []

        if domain == "power":
            section = _section(profile, "power")
            base = read_power_profile(args.framework_res)
            power_values = section.get("values", {})
            power_arrays = section.get("arrays", {})
            remove = section.get("remove", [])
            changes += diff_power_profile(base, power_values, power_arrays, remove)
            merged = apply(base, power_values, power_arrays, remove)
            files["xml/power_profile.xml"] = render_xml(merged)

        elif domain == "display":
            section = _section(profile, "display")
            values = section.get("values", {})
            arrays = section.get("arrays", {})
            fractions = section.get("fractions", {})
            current = read_display_current(args.framework_res, values, arrays, fractions)
            problems = validate_display(values, arrays, current)
            if problems:
                raise GsiAdaptError(
                    "display profile is unsafe: " + "; ".join(problems)
                )
            changes += diff_display(current, values, arrays, fractions)

        elif domain == "fod":
            section = _section(profile, "fod")
            arrays = section.get("arrays", {})
            problems = validate_fod(arrays)
            if problems:
                raise GsiAdaptError("fod profile is unsafe: " + "; ".join(problems))
            current = read_fod_current(args.framework_res, arrays)
            changes += diff_fod(current, arrays)

        else:
            raise GsiAdaptError(f"unknown overlay feature {domain!r}")

        values_xml: str | None = None
        if values or arrays or fractions:
            values_xml = render_values_xml(values, arrays, fractions)

        plans.append(
            {
                "kind": "overlay",
                "domain": domain,
                "package": output_package,
                "priority": priority,
                "relative": relative,
                "target": str(target),
                "changes": changes,
                "warnings": [],
                "files": files,
                "values_xml": values_xml,
                "outputs": [
                    {
                        "relative": relative,
                        "target": str(target),
                        "text": None,
                        "path": None,
                    }
                ],
            }
        )
    return plans


def _plan_files(
    domain: str, built: dict[str, Any], args: argparse.Namespace
) -> dict[str, Any]:
    outputs = [
        {
            "relative": item["relative"],
            "target": str(args.output / item["relative"]),
            "text": item["text"],
            "path": item["path"],
        }
        for item in built["outputs"]
    ]
    return {
        "kind": domain,
        "domain": domain,
        "changes": built["changes"],
        "warnings": built["warnings"],
        "outputs": outputs,
    }


def _plan_ims(
    section: dict[str, Any],
    args: argparse.Namespace,
    props: dict[str, str],
) -> dict[str, Any]:
    return _plan_files("ims", plan_ims(section, args.ims_apk, props), args)


def _plan_props(
    section: dict[str, Any],
    args: argparse.Namespace,
    props: dict[str, str],
) -> dict[str, Any]:
    return _plan_files("props", plan_props(section, props), args)


def _stale_overlays(output: Path, packages: list[str]) -> list[str]:
    """Return leftover legacy overlays in ``--output``.

    Older builds shipped one merged APK (``dev.gsiadapt.pd2172f.apk``) or
    per-domain APKs (``dev.gsiadapt.<domain>.apk``).  Those stack additional
    overlays on the same target, so point them out instead of silently
    shipping both old and new packages.
    """

    keep = {f"{package}.apk" for package in packages}
    stale: list[str] = []
    for directory in (output / "product" / "overlay", output):
        if not directory.is_dir():
            continue
        for path in sorted(directory.glob("*.apk")):
            if path.name in keep:
                continue
            # Only flag packages that look like our own legacy namespace.
            if path.name.startswith("dev.gsiadapt"):
                stale.append(str(path))
    return stale


def _write_files(plan: dict[str, Any], args: argparse.Namespace) -> list[dict[str, Any]]:
    written: list[dict[str, Any]] = []
    for item in plan["outputs"]:
        if item["text"] is not None:
            record = write_bytes(
                item["text"].encode("utf-8"),
                item["relative"],
                args.output,
                args.force,
            )
        else:
            record = write_overrides(
                item["path"], item["relative"], args.output, args.force
            )
        written.append(
            {
                "logical": record.logical,
                "target": item["target"],
                "size": record.size,
                "sha256": record.sha256,
            }
        )
    return written


def _public_plan(plan: dict[str, Any]) -> dict[str, Any]:
    written = plan.get("written") or []
    return {
        "domain": plan["domain"],
        "package": plan.get("package"),
        "priority": plan.get("priority"),
        "output": plan["outputs"][0]["target"] if plan["outputs"] else None,
        "outputs": [
            {
                "path": item["target"],
                "sha256": item.get("sha256"),
                "size": item.get("size"),
            }
            for item in written
        ],
        "sha256": written[0].get("sha256") if len(written) == 1 else None,
        "size": written[0].get("size") if len(written) == 1 else None,
        "changes": [change.__dict__ for change in plan["changes"]],
        "warnings": plan.get("warnings", []),
    }


def _print_probe(result: dict[str, Any], as_json: bool) -> None:
    if as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return
    device = result["device"]
    gsi = result["gsi"]
    print(f"profile: {result['profile']}")
    print(f"device:  {device['device']} {device['platform']} vndk={device['vndk']}")
    print(f"gsi:     release={gsi['release']} sdk={gsi['sdk']} crdroid={gsi['crdroid']}")
    changes = result["power_profile"]["changes"]
    display_changes = result["display"]["changes"]
    fod_changes = result["fod"]["changes"]
    print(
        f"overlay (power_profile + display + fod) changes: "
        f"{len(changes) + len(display_changes) + len(fod_changes)}"
    )
    for change in changes + display_changes + fod_changes:
        print(f"  {change['key']}: {change['current']} -> {change['target']}")
    ims_changes = result["ims"]["changes"]
    print(f"ims changes: {len(ims_changes)}")
    for change in ims_changes:
        print(f"  {change['key']}: {change['current']} -> {change['target']}")
    props_changes = result["props"]["changes"]
    print(f"props changes: {len(props_changes)}")
    for change in props_changes:
        print(f"  {change['key']}: {change['current']} -> {change['target']}")
    battery = result.get("battery")
    if battery:
        print(
            "battery: "
            f"{battery['capacity']}% {battery['status']} "
            f"{battery['voltage_now']}uV {battery['current_now']}uA "
            f"{battery['temperature']}C"
        )
        print(
            "  charge_full/design: "
            f"{battery['charge_full']}/{battery['charge_full_design']} "
            f"({battery['charge_full_ratio']}%)"
        )
    for warning in result["warnings"]:
        print(f"warning: {warning}")
    for error in result["errors"]:
        print(f"error: {error}")


def _print_build_plan(
    profile: dict[str, Any],
    props: dict[str, str],
    plans: list[dict[str, Any]],
    as_json: bool,
) -> None:
    plan = {
        "profile": profile.get("name"),
        "device": props.get("ro.vendor.build.fingerprint"),
        "plans": [
            {
                "domain": item["domain"],
                "package": item.get("package"),
                "priority": item.get("priority"),
                "outputs": [entry["target"] for entry in item["outputs"]],
                "changes": [change.__dict__ for change in item["changes"]],
            }
            for item in plans
        ],
    }
    if as_json:
        print(json.dumps(plan, ensure_ascii=False, indent=2))
        return
    print(f"profile: {plan['profile']}")
    for item in plans:
        if item["kind"] != "overlay":
            print(f"{item['domain']}: outputs={len(item['outputs'])}")
        else:
            print(
                f"{item['domain']}: package={item['package']} "
                f"priority={item['priority']} output={item['target']}"
            )
        print(f"  changes: {len(item['changes'])}")
        for change in item["changes"]:
            print(f"    {change.key}: {change.current} -> {change.target}")
        for warning in item.get("warnings", []):
            print(f"  warning: {warning}")


def _write_report(
    path: Path,
    output: Path,
    result: dict[str, Any],
    props: dict[str, str],
) -> None:
    resolved = path.resolve()
    if output.resolve() in resolved.parents:
        raise GsiAdaptError("--report must be outside --output")
    lines = [
        "# gsi-adapt report",
        "",
        f"- profile: `{result['profile']}`",
        f"- device fingerprint: `{props.get('ro.vendor.build.fingerprint', '')}`",
        f"- GSI: `{props.get('ro.build.version.release', '')}` "
        f"SDK `{props.get('ro.build.version.sdk', '')}` "
        f"crDroid `{props.get('ro.crdroid.build.version', '')}`",
        "",
    ]
    for plan in result["plans"]:
        lines += [f"## {plan['domain']}", ""]
        if plan.get("package"):
            lines.append(f"- package: `{plan['package']}`")
        for item in plan.get("outputs") or []:
            lines.append(f"- output: `{item['path']}`")
            if item.get("sha256"):
                lines.append(f"- sha256: `{item['sha256']}`")
                lines.append(f"- size: {item['size']} bytes")
        lines += [
            "",
            "| key | current | target |",
            "| --- | --- | --- |",
        ]
        for change in plan["changes"]:
            lines.append(
                f"| `{change['key']}` | {change['current']} | {change['target']} |"
            )
        lines.append("")
    lines += [
        "## Warnings",
        "",
    ]
    lines += [f"- {warning}" for warning in result["warnings"]] or ["- none"]
    lines.append("")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")
