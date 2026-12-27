"""Display-domain resources: auto brightness and the minimum brightness floor.

The GSI ships an empty ``config_autoBrightnessLevels`` /
``config_autoBrightnessLcdBacklightValues`` pair and empty
``config_screenBrightnessBacklight`` / ``config_screenBrightnessNits`` arrays.
The former disables auto brightness; the latter makes ``DisplayDeviceConfig``
use a simple identity mapping, so brightness 0 reaches a backlight of 0 and
the panel goes completely black at the bottom of the slider.

``DisplayPowerController`` builds the slider range from
``BrightnessInfo.brightnessMinimum``, which is the maximum of the clamper
state and the HBM controller minimum.  The HBM controller minimum is hard
coded to ``PowerManager.BRIGHTNESS_MIN``, so a non-zero
``config_screenBrightnessSettingMinimumFloat`` cannot raise it.  Instead, give
the panel a real brightness-to-backlight mapping whose first entry is the
stock minimum backlight: ``DisplayDeviceConfig`` maps brightness 0 to
``config_screenBrightnessBacklight[0]``.  The profile lowers that entry below
the stock minimum so the bottom of the slider is dimmer than OriginOS.
"""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any

from .changes import Change
from .errors import GsiAdaptError
from .resources import read_values

# Resources read to validate the floor.  The profile may override the minimum
# setting so the backlight floor can go below the stock minimum; the float
# variants are only read.
READ_ONLY = (
    "config_screenBrightnessSettingMinimum",
    "config_screenBrightnessSettingMinimumFloat",
    "config_screenBrightnessSettingMaximum",
    "config_screenBrightnessSettingMaximumFloat",
)

_SAFE_KEY = re.compile(r"^[A-Za-z0-9_.]+$")
_FRACTION = re.compile(r"^-?(?:\d+(?:\.\d+)?)(?:%|)$")
_EPSILON = 1e-6


def read_current(
    framework_res: Path,
    values: dict[str, Any],
    arrays: dict[str, list[Any]],
    fractions: dict[str, str] | None = None,
    dimens: dict[str, Any] | None = None,
) -> dict[str, str]:
    return read_values(
        framework_res,
        set(values)
        | set(arrays)
        | set(fractions or {})
        | set(dimens or {})
        | set(READ_ONLY),
    )


def diff(
    current: dict[str, str],
    values: dict[str, Any],
    arrays: dict[str, list[Any]],
    fractions: dict[str, str] | None = None,
    dimens: dict[str, Any] | None = None,
) -> list[Change]:
    changes: list[Change] = []
    fractions = fractions or {}
    dimens = dimens or {}
    for key in sorted(set(values) | set(arrays) | set(fractions) | set(dimens)):
        before = current.get(key, "-")
        if key in fractions:
            target = str(fractions[key])
            kind = "fraction"
        elif key in dimens:
            target = _format_item(dimens[key])
            kind = "dimen"
            if _same_number(before, target):
                continue
        elif key in arrays:
            target = " ".join(_format_item(item) for item in arrays[key])
            kind = "array"
        else:
            target = _format_item(values[key])
            kind = "item"
        if before != target:
            changes.append(Change(key=key, kind=kind, current=before, target=target))
    return changes


def render_values_xml(
    values: dict[str, Any],
    arrays: dict[str, list[Any]],
    fractions: dict[str, str] | None = None,
    dimens: dict[str, Any] | None = None,
) -> str:
    lines = ['<?xml version="1.0" encoding="utf-8"?>', "<resources>"]
    for key in sorted(values):
        _check_key(key)
        value = values[key]
        if isinstance(value, bool):
            lines.append(f'    <bool name="{key}">{_format_item(value)}</bool>')
        elif isinstance(value, int):
            lines.append(f'    <integer name="{key}">{value}</integer>')
        else:
            raise GsiAdaptError(f"display value {key} must be a bool or an integer")
    for key in sorted(fractions or {}):
        _check_key(key)
        value = str(fractions[key]).strip()
        if not _FRACTION.match(value):
            raise GsiAdaptError(
                f"display fraction {key} must be a number or percentage"
            )
        lines.append(f'    <fraction name="{key}">{value}</fraction>')
    for key in sorted(dimens or {}):
        _check_key(key)
        _dimen_number(key, dimens[key])
        lines.append(f'    <dimen name="{key}">{_format_item(dimens[key])}</dimen>')
    for key in sorted(arrays):
        _check_key(key)
        items = arrays[key]
        if not items:
            raise GsiAdaptError(f"display array {key} must not be empty")
        tag = (
            "integer-array"
            if all(isinstance(item, int) and not isinstance(item, bool) for item in items)
            else "array"
        )
        lines.append(f'    <{tag} name="{key}">')
        for item in items:
            lines.append(f"        <item>{_format_item(item)}</item>")
        lines.append(f"    </{tag}>")
    lines.append("</resources>")
    return "\n".join(lines) + "\n"


def validate(
    values: dict[str, Any],
    arrays: dict[str, list[Any]],
    current: dict[str, str],
    fractions: dict[str, str] | None = None,
    dimens: dict[str, Any] | None = None,
) -> list[str]:
    problems: list[str] = []
    fractions = fractions or {}
    dimens = dimens or {}
    for key in sorted(dimens):
        if not _SAFE_KEY.match(key):
            problems.append(f"unsafe display resource name: {key!r}")
            continue
        if key in values or key in arrays or key in fractions:
            problems.append(f"{key} must not be set in more than one display section")
        try:
            value = _dimen_number(key, dimens[key])
        except GsiAdaptError as exc:
            problems.append(str(exc))
            continue
        if key == "config_screenBrightnessDozeFloat" and not 0.0 <= value <= 1.0:
            problems.append(f"{key} must be between 0.0 and 1.0")
    levels = arrays.get("config_autoBrightnessLevels")
    backlights = arrays.get("config_autoBrightnessLcdBacklightValues")
    if (levels is None) != (backlights is None):
        problems.append(
            "auto brightness needs both config_autoBrightnessLevels and "
            "config_autoBrightnessLcdBacklightValues"
        )
    if levels is not None and backlights is not None:
        if len(backlights) != len(levels) + 1:
            problems.append(
                "config_autoBrightnessLcdBacklightValues must have one more "
                f"entry than config_autoBrightnessLevels ({len(backlights)} vs "
                f"{len(levels) + 1})"
            )
        if not _non_decreasing(levels):
            problems.append("config_autoBrightnessLevels must be non-decreasing")
        if not _non_decreasing(backlights):
            problems.append(
                "config_autoBrightnessLcdBacklightValues must be non-decreasing"
            )

    mapping = arrays.get("config_screenBrightnessBacklight")
    if mapping is None:
        return problems
    nits = arrays.get("config_screenBrightnessNits")
    if nits is None:
        problems.append(
            "config_screenBrightnessBacklight requires config_screenBrightnessNits"
        )
    else:
        if len(nits) != len(mapping):
            problems.append(
                "config_screenBrightnessNits must have the same length as "
                "config_screenBrightnessBacklight"
            )
        if not _non_decreasing(nits):
            problems.append("config_screenBrightnessNits must be non-decreasing")
    if len(mapping) < 2:
        problems.append("config_screenBrightnessBacklight needs at least two entries")
        return problems
    if not _non_decreasing(mapping):
        problems.append("config_screenBrightnessBacklight must be non-decreasing")
    if mapping[0] < 1:
        problems.append("config_screenBrightnessBacklight[0] must be at least 1")

    minimum = _brightness_minimum(current, values)
    maximum = _brightness_maximum(current, values)
    if minimum is None:
        problems.append("cannot read config_screenBrightnessSettingMinimum*")
    elif _int_to_float(mapping[0]) > minimum + _EPSILON:
        problems.append(
            f"config_screenBrightnessBacklight[0]={mapping[0]} is above the "
            f"framework minimum {minimum:.6f}; DisplayDeviceConfig would throw"
        )
    if maximum is None:
        problems.append("cannot read config_screenBrightnessSettingMaximum*")
    elif _int_to_float(mapping[-1]) < maximum - _EPSILON:
        problems.append(
            f"config_screenBrightnessBacklight[-1]={mapping[-1]} is below the "
            f"framework maximum {maximum:.6f}; DisplayDeviceConfig would throw"
        )
    return problems


def _brightness_minimum(
    current: dict[str, str], values: dict[str, Any]
) -> float | None:
    return _brightness_limit(
        current,
        values,
        "config_screenBrightnessSettingMinimumFloat",
        "config_screenBrightnessSettingMinimum",
    )


def _brightness_maximum(
    current: dict[str, str], values: dict[str, Any]
) -> float | None:
    return _brightness_limit(
        current,
        values,
        "config_screenBrightnessSettingMaximumFloat",
        "config_screenBrightnessSettingMaximum",
    )


def _brightness_limit(
    current: dict[str, str],
    values: dict[str, Any],
    float_name: str,
    int_name: str,
) -> float | None:
    text = values.get(float_name, current.get(float_name))
    if text is not None:
        try:
            value = float(text)
        except (TypeError, ValueError):
            value = None
        if value is not None and value >= 0:
            return value
    text = values.get(int_name, current.get(int_name))
    if text is None:
        return None
    try:
        return _int_to_float(int(text))
    except (TypeError, ValueError):
        return None


def _int_to_float(value: int) -> float:
    # Matches BrightnessSynchronizer.brightnessIntToFloat() for 1..255.
    return (value - 1) / 254.0


def _non_decreasing(values: list[Any]) -> bool:
    return all(
        float(values[index]) <= float(values[index + 1])
        for index in range(len(values) - 1)
    )


def _dimen_number(key: str, value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise GsiAdaptError(f"display dimen {key} must be a number")
    number = float(value)
    if not math.isfinite(number):
        raise GsiAdaptError(f"display dimen {key} must be finite")
    return number


def _same_number(left: str, right: str) -> bool:
    try:
        return float(left) == float(right)
    except ValueError:
        return False


def _format_item(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return repr(value)
    raise GsiAdaptError(f"unsupported display value: {value!r}")


def _check_key(key: str) -> None:
    if not _SAFE_KEY.match(key):
        raise GsiAdaptError(f"unsafe display resource name: {key!r}")
