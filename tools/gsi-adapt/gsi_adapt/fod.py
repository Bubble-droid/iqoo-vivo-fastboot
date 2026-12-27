"""UDFPS geometry and screen-off UDFPS capabilities for HIDL fingerprint HALs.

HIDL fingerprint sensors are described by ``config_udfps_sensor_props``.  When
that array is empty the framework classifies the sensor as a rear sensor, so
SystemUI never creates the UDFPS controller and no fingerprint icon is shown.

The profile supplies the stock geometry as ``[x, y, radius]`` in the display's
physical (maximum-resolution) coordinate space.  SystemUI scales those values
by the current-resolution ratio before drawing the overlay.

``values`` optionally overrides boolean/integer capability resources such as
``config_screen_off_udfps_enabled`` and ``config_screen_off_udfps_default_on``
(the same resource subset as the display overlay).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .changes import Change
from .errors import GsiAdaptError
from .resources import read_values

RESOURCE = "config_udfps_sensor_props"

_SAFE_KEY = re.compile(r"^[A-Za-z0-9_.]+$")

# Resources whose framework type is boolean; reject integers for them instead
# of shipping a value that cannot compile into the overlay.
BOOLEAN_VALUES = (
    "config_screen_off_udfps_default_on",
    "config_screen_off_udfps_enabled",
)


def read_current(
    framework_res: Path,
    values: dict[str, Any],
    arrays: dict[str, list[Any]],
) -> dict[str, str]:
    """Return the GSI values of the requested UDFPS resources."""
    return read_values(framework_res, set(values) | set(arrays) | {RESOURCE})


def diff(
    current: dict[str, str],
    values: dict[str, Any],
    arrays: dict[str, list[Any]],
) -> list[Change]:
    changes: list[Change] = []
    for key in sorted(set(values) | set(arrays)):
        before = current.get(key, "-")
        if key in values:
            target = format_value(values[key])
            kind = "item"
        else:
            target = " ".join(str(item) for item in arrays[key])
            kind = "array"
        if before != target:
            changes.append(Change(key=key, kind=kind, current=before, target=target))
    return changes


def validate(
    values: dict[str, Any],
    arrays: dict[str, list[Any]],
) -> list[str]:
    """Reject malformed geometry and values before they reach the overlay."""
    problems: list[str] = []
    for key in sorted(values):
        if not _SAFE_KEY.match(key):
            problems.append(f"unsafe fod resource name: {key!r}")
            continue
        value = values[key]
        if key in BOOLEAN_VALUES:
            if not isinstance(value, bool):
                problems.append(f"{key} must be a boolean")
        elif not isinstance(value, bool) and not _is_int(value):
            problems.append(f"{key} must be a boolean or an integer")
    for key in sorted(arrays):
        if not _SAFE_KEY.match(key):
            problems.append(f"unsafe fod resource name: {key!r}")
        if key in values:
            problems.append(f"{key} must not be set in both values and arrays")
    props = arrays.get(RESOURCE)
    if props is None:
        return problems
    if len(props) != 3:
        return problems + [f"{RESOURCE} needs exactly 3 integers: [x, y, radius]"]
    if any(not _is_int(item) for item in props):
        return problems + [f"{RESOURCE} must contain integers"]
    x, y, radius = props
    if x <= 0 or y <= 0:
        problems.append(f"{RESOURCE} x and y must be positive")
    if radius <= 0:
        problems.append(f"{RESOURCE} radius must be positive")
    if radius > min(x, y):
        problems.append(f"{RESOURCE} radius must not exceed the center coordinates")
    return problems


def format_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if _is_int(value):
        return str(value)
    raise GsiAdaptError(f"unsupported fod value: {value!r}")


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)
