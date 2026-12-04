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

from . import __version__
from .display import diff as diff_display
from .display import read_current as read_display_current
from .display import render_values_xml
from .display import validate as validate_display
from .errors import GsiAdaptError, ProfileMismatch
from .log import Log
from .patch import write_overrides
from .power import apply, read_power_profile, render_xml
from .probe import diff_power_profile, probe
from .profile import (
    check_device,
    check_gsi,
    list_profiles,
    load_profile,
    read_props,
)
from .rro import build_rro

_PACKAGE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z][A-Za-z0-9_]*)+$")
_DOMAINS = ("power", "display")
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
            "`ota2fastboot --overrides DIR`. Supported domains: the framework "
            "power profile (battery statistics) and display brightness."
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
        help="build the overlay APK and write it into an overrides directory",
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
            required=True,
            help="GSI framework-res.apk, also used as the aapt2 -I framework",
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
        choices=("all", *_DOMAINS),
        default="all",
        help="only build one domain (default: all domains in the profile)",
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
    domains = _selected_domains(getattr(args, "domain", "all"), profile)
    sections = {domain: _section(profile, domain) for domain in domains}
    for domain, section in sections.items():
        package = str(section.get("package", ""))
        if not _PACKAGE.match(package):
            raise GsiAdaptError(f"invalid {domain} overlay package name: {package!r}")
        int(section.get("priority", 500))
    sdks = profile.get("gsi", {}).get("sdks") or [36]
    target_sdk = int(sdks[0])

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

    plans = [
        _plan_domain(domain, sections[domain], args, target_sdk)
        for domain in domains
    ]
    if args.dry_run:
        _print_build_plan(profile, props, plans, args.json)
        return 0

    args.output.parent.mkdir(parents=True, exist_ok=True)
    for plan in plans:
        with tempfile.TemporaryDirectory(
            prefix=".gsi-adapt-", dir=args.output.parent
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
            written = write_overrides(
                apk, plan["relative"], args.output, args.force
            )
        plan["sha256"] = written.sha256
        plan["size"] = written.size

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
            log.info(f"wrote {plan['target']} ({plan['size']} bytes)")
            log.info(f"sha256 {plan['sha256']}")
        if args.runtime:
            log.info("next: install and enable each overlay for a quick test")
            for plan in plans:
                log.info(f"  adb install -r {plan['target']}")
                log.info(
                    f"  adb shell cmd overlay enable --user 0 {plan['package']}"
                )
        else:
            log.info("next: pass this directory to `ota2fastboot --overrides`")
    return 0


def _selected_domains(requested: str, profile: dict[str, Any]) -> list[str]:
    if requested != "all":
        if not isinstance(profile.get(_section_name(requested)), dict):
            raise GsiAdaptError(f"profile has no {requested} section")
        return [requested]
    selected = [
        domain for domain in _DOMAINS if isinstance(profile.get(_section_name(domain)), dict)
    ]
    if not selected:
        raise GsiAdaptError("profile has no power_profile or display section")
    return selected


def _section_name(domain: str) -> str:
    return "power_profile" if domain == "power" else domain


def _section(profile: dict[str, Any], domain: str) -> dict[str, Any]:
    section = profile.get(_section_name(domain))
    if not isinstance(section, dict):
        raise GsiAdaptError(f"profile has no {_section_name(domain)} section")
    return section


def _plan_domain(
    domain: str,
    section: dict[str, Any],
    args: argparse.Namespace,
    target_sdk: int,
) -> dict[str, Any]:
    package = str(section.get("package", ""))
    priority = int(section.get("priority", 500))
    output_package = package + (".runtime" if args.runtime else "")
    relative = (
        f"{output_package}.apk"
        if args.runtime
        else f"product/overlay/{output_package}.apk"
    )
    target = args.output / relative
    files: dict[str, str] = {}
    values_xml: str | None = None
    if domain == "power":
        base = read_power_profile(args.framework_res)
        values = section.get("values", {})
        arrays = section.get("arrays", {})
        remove = section.get("remove", [])
        changes = diff_power_profile(base, values, arrays, remove)
        merged = apply(base, values, arrays, remove)
        files["xml/power_profile.xml"] = render_xml(merged)
    else:
        values = section.get("values", {})
        arrays = section.get("arrays", {})
        fractions = section.get("fractions", {})
        current = read_display_current(args.framework_res, values, arrays, fractions)
        problems = validate_display(values, arrays, current)
        if problems:
            raise GsiAdaptError(
                "display profile is unsafe: " + "; ".join(problems)
            )
        changes = diff_display(current, values, arrays, fractions)
        values_xml = render_values_xml(values, arrays, fractions)
    return {
        "domain": domain,
        "package": output_package,
        "priority": priority,
        "relative": relative,
        "target": str(target),
        "changes": changes,
        "files": files,
        "values_xml": values_xml,
    }


def _public_plan(plan: dict[str, Any]) -> dict[str, Any]:
    return {
        "domain": plan["domain"],
        "package": plan["package"],
        "priority": plan["priority"],
        "output": plan["target"],
        "sha256": plan.get("sha256"),
        "size": plan.get("size"),
        "changes": [change.__dict__ for change in plan["changes"]],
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
    print(f"power_profile changes: {len(changes)}")
    for change in changes:
        print(f"  {change['key']}: {change['current']} -> {change['target']}")
    display_changes = result["display"]["changes"]
    print(f"display changes: {len(display_changes)}")
    for change in display_changes:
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
                "package": item["package"],
                "priority": item["priority"],
                "output": item["target"],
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
        print(
            f"{item['domain']}: package={item['package']} "
            f"priority={item['priority']} output={item['target']}"
        )
        print(f"  changes: {len(item['changes'])}")
        for change in item["changes"]:
            print(f"    {change.key}: {change.current} -> {change.target}")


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
        lines += [
            f"## {plan['domain']}",
            "",
            f"- package: `{plan['package']}`",
            f"- output: `{plan['output']}`",
            f"- sha256: `{plan['sha256']}`",
            f"- size: {plan['size']} bytes",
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
