"""Read-only comparison of the GSI, the device and the profile."""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Any

from .changes import Change
from .display import diff as diff_display
from .display import read_current as read_display_current
from .display import validate as validate_display
from .errors import GsiAdaptError
from .fod import diff as diff_fod
from .fod import read_current as read_fod_current
from .fod import validate as validate_fod
from .overlay_resources import diff as diff_overlay_resources
from .overlay_resources import read_current as read_overlay_resources_current
from .overlay_resources import validate as validate_overlay_resources
from .power import PowerProfile, format_value, read_power_profile
from .props import diff_component as diff_props_component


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

    overlays: dict[str, dict[str, Any]] = {}
    props_report: dict[str, dict[str, Any]] = {}
    power_base: PowerProfile | None = None
    for component in profile.get("components", []):
        kind = component["type"]
        name = component["name"]
        if kind == "overlay":
            fmt = component["format"]
            data = component["data"]
            changes: list[Change] = []
            if fmt == "power":
                if power_base is None:
                    power_base = read_power_profile(framework_res)
                changes = diff_power_profile(
                    power_base,
                    data.get("values", {}),
                    data.get("arrays", {}),
                    data.get("remove", []),
                )
            elif fmt == "display":
                values = data.get("values", {})
                arrays = data.get("arrays", {})
                fractions = data.get("fractions", {})
                dimens = data.get("dimens", {})
                current = read_display_current(
                    framework_res, values, arrays, fractions, dimens
                )
                changes = diff_display(
                    current, values, arrays, fractions, dimens
                )
                errors.extend(
                    validate_display(
                        values, arrays, current, fractions, dimens
                    )
                )
            elif fmt == "fod":
                values = data.get("values", {})
                arrays = data.get("arrays", {})
                problems = validate_fod(values, arrays)
                errors.extend(problems)
                if not problems:
                    current = read_fod_current(framework_res, values, arrays)
                    changes = diff_fod(current, values, arrays)
            elif fmt == "resources":
                problems = validate_overlay_resources(data)
                errors.extend(problems)
                if not problems:
                    current = read_overlay_resources_current(framework_res, data)
                    changes = diff_overlay_resources(current, data)
            else:
                raise GsiAdaptError(
                    f"unknown overlay format {fmt!r} for component {name!r}"
                )
            overlays[name] = {
                "framework_res": str(framework_res),
                "changes": [asdict(change) for change in changes],
            }
        elif kind == "props":
            changes = diff_props_component(props, component)
            props_report[name] = {
                "changes": [asdict(change) for change in changes]
            }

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
        "overlays": overlays,
        "props": props_report,
        "battery": battery,
        "warnings": warnings,
        "errors": errors,
    }
