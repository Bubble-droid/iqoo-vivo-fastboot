"""Read framework resource values from a ``framework-res.apk``."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Iterable

from .errors import GsiAdaptError

_RESOURCE = re.compile(r"^\s*resource 0x[0-9a-f]+ (\w+)/(\S+)\s*$")
_ARRAY = re.compile(r"^\(array\) size=(\d+)$")


def read_values(apk: Path, names: Iterable[str]) -> dict[str, str]:
    """Return the default-config value of each requested resource.

    Array values are rendered as space-separated items; an empty array is an
    empty string.  Missing resources are simply absent from the result.
    """

    wanted = set(names)
    if not wanted:
        return {}
    if not apk.is_file():
        raise GsiAdaptError(f"framework-res APK not found: {apk}")
    try:
        result = subprocess.run(
            ["aapt2", "dump", "resources", str(apk)],
            capture_output=True,
            text=True,
        )
    except FileNotFoundError as exc:
        raise GsiAdaptError("aapt2 not found in PATH") from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise GsiAdaptError(f"cannot read resources from {apk}: {detail}")
    return parse_aapt2_resources(result.stdout, wanted)


def parse_aapt2_resources(text: str, names: set[str]) -> dict[str, str]:
    lines = text.splitlines()
    values: dict[str, str] = {}
    index = 0
    while index < len(lines):
        header = _RESOURCE.match(lines[index])
        if header is None or header.group(2) not in names:
            index += 1
            continue
        name = header.group(2)
        value = _default_value(lines, index + 1)
        if value is not None:
            values[name] = value
        index += 1
    return values


def _default_value(lines: list[str], start: int) -> str | None:
    index = start
    while index < len(lines):
        if _RESOURCE.match(lines[index]):
            return None
        stripped = lines[index].strip()
        if stripped.startswith("() "):
            rest = stripped[3:]
            array = _ARRAY.match(rest)
            if array is None:
                return rest
            size = int(array.group(1))
            if size == 0:
                return ""
            items: list[str] = []
            index += 1
            while index < len(lines) and not _RESOURCE.match(lines[index]):
                chunk = lines[index].strip().replace("[", "").replace("]", "")
                items.extend(part.strip() for part in chunk.split(",") if part.strip())
                if "]" in lines[index]:
                    break
                index += 1
            return " ".join(items)
        index += 1
    return None
