"""Read, merge and render ``framework-res`` ``power_profile.xml`` values."""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from .errors import GsiAdaptError

POWER_PROFILE = "res/xml/power_profile.xml"

_ELEMENT = re.compile(r"^\s*E: (\w+)")
_NAME = re.compile(r'^\s*A: name="([^"]+)"')
_VALUE = re.compile(r"^\s*T: '([^']*)'")
_SAFE_KEY = re.compile(r"^[A-Za-z0-9_.]+$")


@dataclass
class PowerProfile:
    values: dict[str, float] = field(default_factory=dict)
    arrays: dict[str, list[float]] = field(default_factory=dict)

    def clone(self) -> "PowerProfile":
        return PowerProfile(
            values=dict(self.values),
            arrays={key: list(value) for key, value in self.arrays.items()},
        )

    def current(self, key: str) -> str:
        if key in self.values:
            return format_value(self.values[key])
        if key in self.arrays:
            return " ".join(format_value(value) for value in self.arrays[key])
        return "-"


def format_value(value: float) -> str:
    number = float(value)
    if number.is_integer():
        return str(int(number))
    return repr(number)


def parse_aapt2_xmltree(text: str) -> PowerProfile:
    """Parse the output of ``aapt2 dump xmltree`` for a power profile."""

    profile = PowerProfile()
    current: str | None = None
    in_container = False
    is_array = False
    for line in text.splitlines():
        element = _ELEMENT.match(line)
        if element:
            tag = element.group(1)
            if tag == "value":
                continue
            in_container = tag in ("item", "array")
            is_array = tag == "array"
            current = None
            continue
        name = _NAME.match(line)
        if name:
            if not in_container:
                continue
            if is_array:
                profile.arrays.setdefault(name.group(1), [])
            else:
                profile.values.setdefault(name.group(1), 0.0)
            current = name.group(1)
            continue
        value = _VALUE.match(line)
        if value and current is not None:
            number = float(value.group(1))
            if is_array:
                profile.arrays[current].append(number)
            else:
                profile.values[current] = number
    return profile


def read_power_profile(apk: Path) -> PowerProfile:
    """Read ``res/xml/power_profile.xml`` from a framework-res APK."""

    if not apk.is_file():
        raise GsiAdaptError(f"framework-res APK not found: {apk}")
    try:
        result = subprocess.run(
            [
                "aapt2",
                "dump",
                "xmltree",
                "--file",
                POWER_PROFILE,
                str(apk),
            ],
            capture_output=True,
            text=True,
        )
    except FileNotFoundError as exc:
        raise GsiAdaptError("aapt2 not found in PATH") from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise GsiAdaptError(f"cannot read power profile from {apk}: {detail}")
    return parse_aapt2_xmltree(result.stdout)


def apply(
    base: PowerProfile,
    values: dict[str, float],
    arrays: dict[str, list[float]],
    remove: list[str],
) -> PowerProfile:
    """Return a copy of *base* with profile overrides applied."""

    merged = base.clone()
    for key in remove:
        merged.values.pop(key, None)
        merged.arrays.pop(key, None)
    for key, value in values.items():
        _check_key(key)
        merged.arrays.pop(key, None)
        merged.values[key] = float(value)
    for key, values_list in arrays.items():
        _check_key(key)
        if not values_list:
            raise GsiAdaptError(f"array {key} must not be empty")
        merged.values.pop(key, None)
        merged.arrays[key] = [float(value) for value in values_list]
    return merged


def _check_key(key: str) -> None:
    if not _SAFE_KEY.match(key):
        raise GsiAdaptError(f"unsafe power profile key: {key!r}")


def render_xml(profile: PowerProfile) -> str:
    lines = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<device name="Android">',
    ]
    for key in sorted(profile.values):
        _check_key(key)
        lines.append(f'    <item name="{key}">{format_value(profile.values[key])}</item>')
    for key in sorted(profile.arrays):
        _check_key(key)
        lines.append(f'    <array name="{key}">')
        for value in profile.arrays[key]:
            lines.append(f"        <value>{format_value(value)}</value>")
        lines.append("    </array>")
    lines.append("</device>")
    return "\n".join(lines) + "\n"
