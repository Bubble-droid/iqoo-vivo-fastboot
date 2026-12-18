"""Read-only comparison of the GSI, the device and the profile."""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Any

from .changes import Change
from .display import diff as diff_display
from .display import read_current as read_display_current
from .display import validate as validate_display
from .fod import diff as diff_fod
from .fod import read_current as read_fod_current
from .ims import diff as diff_ims
from .power import PowerProfile, format_value, read_power_profile
from .props import diff as diff_props


def diff_power_profile(
    base: PowerProfile,
    values: dict[str, float],
    arrays: dict[str, list[float]],
    remove: list[str],
) -> list[Change]:
    changes: list[Change] = []
    for key in sorted(set(values) | set(arrays) | set(remove)):
        current = base.current(key)
        if key in remove:
            target = "(removed)"
            kind = "remove"
        elif key in values:
            target = format_value(values[key])
            kind = "item"
        else:
            target = " ".join(format_value(value) for value in arrays[key])
            kind = "array"
        if current != target:
            changes.append(Change(key=key, kind=kind, current=current, target=target))
    return changes


def parse_uevent(text: str) -> dict[str, str]:
    props: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if "=" in line:
            key, value = line.split("=", 1)
            props[key] = value
    return props


def battery_report(text: str | None) -> dict[str, Any] | None:
    if text is None:
        return None
    props = parse_uevent(text)
    full = _int(props.get("POWER_SUPPLY_CHARGE_FULL"))
    design = _int(props.get("POWER_SUPPLY_CHARGE_FULL_DESIGN"))
    ratio = round(full / design * 100, 1) if full and design else None
    report: dict[str, Any] = {
        "name": props.get("POWER_SUPPLY_NAME"),
        "status": props.get("POWER_SUPPLY_STATUS"),
        "health": props.get("POWER_SUPPLY_HEALTH"),
        "capacity": _int(props.get("POWER_SUPPLY_CAPACITY")),
        "voltage_now": _int(props.get("POWER_SUPPLY_VOLTAGE_NOW")),
        "current_now": _int(props.get("POWER_SUPPLY_CURRENT_NOW")),
        "temperature": _tenths(props.get("POWER_SUPPLY_TEMP")),
        "charge_counter": _int(props.get("POWER_SUPPLY_CHARGE_COUNTER")),
        "charge_full": full,
        "charge_full_design": design,
        "cycle_count": _int(props.get("POWER_SUPPLY_CYCLE_COUNT")),
        "charge_full_ratio": ratio,
        "model": props.get("POWER_SUPPLY_MODEL_NAME"),
    }
    return report


def _tenths(value: str | None) -> float | None:
    number = _int(value)
    return round(number / 10, 1) if number is not None else None


def _int(value: str | None) -> int | None:
    try:
        return int(value) if value is not None else None
    except ValueError:
        return None


def probe(
    profile: dict[str, Any],
    props: dict[str, str],
    framework_res: Path,
    battery_uevent: str | None,
    warnings: list[str] | None = None,
    errors: list[str] | None = None,
) -> dict[str, Any]:
    warnings = list(warnings or [])
    errors = list(errors or [])

    power_section = profile.get("power_profile", {})
    power_base = read_power_profile(framework_res)
    power_changes = diff_power_profile(
        power_base,
        power_section.get("values", {}),
        power_section.get("arrays", {}),
        power_section.get("remove", []),
    )

    display_section = profile.get("display", {})
    display_values = display_section.get("values", {})
    display_arrays = display_section.get("arrays", {})
    display_fractions = display_section.get("fractions", {})
    display_changes: list[Change] = []
    if display_section:
        display_current = read_display_current(
            framework_res, display_values, display_arrays, display_fractions
        )
        display_changes = diff_display(
            display_current, display_values, display_arrays, display_fractions
        )
        errors.extend(validate_display(display_values, display_arrays, display_current))

    fod_section = profile.get("fod", {})
    fod_arrays = fod_section.get("arrays", {})
    fod_changes: list[Change] = []
    if fod_section:
        fod_current = read_fod_current(framework_res, fod_arrays)
        fod_changes = diff_fod(fod_current, fod_arrays)

    battery = battery_report(battery_uevent)
    if battery and battery.get("charge_full_ratio") is not None:
        ratio = battery["charge_full_ratio"]
        if ratio < 80:
            warnings.append(
                f"charge_full/charge_full_design is {ratio}% "
                f"({battery['charge_full']} / {battery['charge_full_design']}); "
                "this comes from the kernel/fuel gauge and cannot be changed by "
                "an overlay"
            )
    ims_section = profile.get("ims", {})
    ims_changes: list[Change] = []
    if ims_section:
        ims_changes = diff_ims(props, ims_section)
    props_section = profile.get("props", {})
    props_changes: list[Change] = []
    if props_section:
        props_changes = diff_props(props, props_section)
    return {
        "profile": profile.get("name"),
        "device": {
            "fingerprint": props.get("ro.vendor.build.fingerprint"),
            "device": props.get("ro.product.vendor.device"),
            "platform": props.get("ro.board.platform"),
            "vndk": props.get("ro.vndk.version"),
        },
        "gsi": {
            "release": props.get("ro.build.version.release"),
            "sdk": props.get("ro.build.version.sdk"),
            "crdroid": props.get("ro.crdroid.build.version"),
        },
        "power_profile": {
            "framework_res": str(framework_res),
            "changes": [asdict(change) for change in power_changes],
        },
        "display": {
            "framework_res": str(framework_res),
            "changes": [asdict(change) for change in display_changes],
        },
        "fod": {
            "framework_res": str(framework_res),
            "changes": [asdict(change) for change in fod_changes],
        },
        "ims": {
            "changes": [asdict(change) for change in ims_changes],
        },
        "props": {
            "changes": [asdict(change) for change in props_changes],
        },
        "battery": battery,
        "warnings": warnings,
        "errors": errors,
    }
