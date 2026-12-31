"""Generic resource overlays for framework-res and other target packages.

The older ``display`` and ``fod`` formats carry domain-specific validation
for brightness and UDFPS geometry.  This format covers the remaining
device-specific resources (booleans, integers, strings, dimensions and
arrays) that are copied from stock overlays, without imposing a single target
package.  A profile component selects the target with ``target_package`` and
``target_name``; both default to the framework-res behaviour.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .changes import Change
from .errors import GsiAdaptError
from .resources import read_values

SECTIONS = ("values", "strings", "dimens", "arrays")

_SAFE_KEY = re.compile(r"^[A-Za-z0-9_.]+$")
_DIMEN = re.compile(r"^-?(?:\d+(?:\.\d+)?)(?:dp|dip|px|sp|pt|in|mm)$")
_DIMEN_PARTS = re.compile(
    r"^(-?(?:\d+(?:\.\d+)?))\s*(dp|dip|px|sp|pt|in|mm)$"
)
_QUOTED_TOKEN = re.compile(r'"((?:\\.|[^"\\])*)"|(\S+)')


def read_current(target_res: Path, data: dict[str, Any]) -> dict[str, str]:
    """Return the target APK's default values for the requested resources."""
    names = set()
    for section in SECTIONS:
        names.update(data.get(section, {}))
    raw = read_values(target_res, names)
    current: dict[str, str] = {}
    for key, value in raw.items():
        if key in data.get("strings", {}):
            current[key] = _normalize_string(value)
        elif key in data.get("arrays", {}):
            current[key] = " ".join(_split_items(value))
        else:
            current[key] = value
    return current


def diff(current: dict[str, str], data: dict[str, Any]) -> list[Change]:
    """List resources whose stock target value differs from the profile."""
    values = data.get("values", {})
    strings = data.get("strings", {})
    dimens = data.get("dimens", {})
    arrays = data.get("arrays", {})
    changes: list[Change] = []
    for key in sorted(
        set(values) | set(strings) | set(dimens) | set(arrays)
    ):
        before = current.get(key, "-")
        if key in strings:
            target = str(strings[key])
            kind = "string"
            if before == target:
                continue
        elif key in dimens:
            target = str(dimens[key])
            kind = "dimen"
            if _same_dimen(before, target):
                continue
        elif key in arrays:
            target = " ".join(_format_item(item) for item in arrays[key])
            kind = "array"
            if before == target:
                continue
        else:
            target = _format_item(values[key])
            kind = "item"
            if before == target:
                continue
        changes.append(Change(key=key, kind=kind, current=before, target=target))
    return changes


def validate(data: dict[str, Any]) -> list[str]:
    """Reject malformed resource names, sections and values."""
    problems: list[str] = []
    unknown = sorted(set(data) - set(SECTIONS))
    if unknown:
        problems.append(
            "unknown resources section(s): " + ", ".join(unknown)
        )
    seen: dict[str, str] = {}
    for section in SECTIONS:
        raw = data.get(section, {})
        if not isinstance(raw, dict):
            problems.append(f"resources `{section}` must be an object")
            continue
        for key in sorted(raw):
            if not _SAFE_KEY.match(key):
                problems.append(f"unsafe resource name: {key!r}")
                continue
            if key in seen:
                problems.append(
                    f"{key} must not be set in both {seen[key]} and {section}"
                )
                continue
            seen[key] = section
            value = raw[key]
            if section == "values":
                if not isinstance(value, bool) and not _is_int(value):
                    problems.append(f"{key} must be a bool or an integer")
            elif section == "strings":
                if not isinstance(value, str):
                    problems.append(f"{key} must be a string")
            elif section == "dimens":
                if not isinstance(value, str) or not _DIMEN.match(value):
                    problems.append(
                        f"{key} must be a dimension string with a unit"
                    )
            elif section == "arrays":
                if not isinstance(value, list) or not value:
                    problems.append(f"{key} must be a non-empty array")
                    continue
                for item in value:
                    if (
                        isinstance(item, bool)
                        or not isinstance(item, (str, int, float))
                    ):
                        problems.append(
                            f"{key} array items must be strings or numbers"
                        )
                        break
    return problems


def render_values_xml(data: dict[str, Any]) -> str:
    """Render the resource sections as an aapt2 ``values.xml``."""
    lines = ['<?xml version="1.0" encoding="utf-8"?>', "<resources>"]
    for key in sorted(data.get("values", {})):
        value = data["values"][key]
        if isinstance(value, bool):
            lines.append(f'    <bool name="{key}">{_format_item(value)}</bool>')
        elif _is_int(value):
            lines.append(f'    <integer name="{key}">{value}</integer>')
        else:
            raise GsiAdaptError(
                f"resources value {key} must be a bool or an integer"
            )
    for key in sorted(data.get("strings", {})):
        lines.append(
            f'    <string name="{key}">{_escape(data["strings"][key])}</string>'
        )
    for key in sorted(data.get("dimens", {})):
        lines.append(
            f'    <dimen name="{key}">{_escape(str(data["dimens"][key]))}</dimen>'
        )
    for key in sorted(data.get("arrays", {})):
        items = data["arrays"][key]
        tag = (
            "integer-array"
            if all(_is_int(item) for item in items)
            else "array"
        )
        lines.append(f'    <{tag} name="{key}">')
        for item in items:
            lines.append(f"        <item>{_escape(_format_item(item))}</item>")
        lines.append(f"    </{tag}>")
    lines.append("</resources>")
    return "\n".join(lines) + "\n"


def _format_item(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, str):
        return value
    raise GsiAdaptError(f"unsupported resources value: {value!r}")


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _normalize_string(value: str) -> str:
    if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
        return value[1:-1]
    return value


def _split_items(value: str) -> list[str]:
    if not value:
        return []
    return [
        match.group(1) if match.group(1) is not None else match.group(2)
        for match in _QUOTED_TOKEN.finditer(value)
    ]


def _same_dimen(left: str, right: str) -> bool:
    left_match = _DIMEN_PARTS.match(left)
    right_match = _DIMEN_PARTS.match(right)
    if left_match is None or right_match is None:
        return left == right
    left_unit = "dp" if left_match.group(2) == "dip" else left_match.group(2)
    right_unit = "dp" if right_match.group(2) == "dip" else right_match.group(2)
    return (
        left_unit == right_unit
        and float(left_match.group(1)) == float(right_match.group(1))
    )


def _escape(value: str) -> str:
    return (
        value.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
