"""UDFPS geometry for HIDL fingerprint HALs.

HIDL fingerprint sensors are described by ``config_udfps_sensor_props``.  When
that array is empty the framework classifies the sensor as a rear sensor, so
SystemUI never creates the UDFPS controller and no fingerprint icon is shown.

The profile supplies the stock geometry as ``[x, y, radius]`` in the display's
physical (maximum-resolution) coordinate space.  SystemUI scales those values
by the current-resolution ratio before drawing the overlay.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .changes import Change
from .resources import read_values

RESOURCE = "config_udfps_sensor_props"


def read_current(
    framework_res: Path, arrays: dict[str, list[Any]]
) -> dict[str, str]:
    """Return the GSI values of the requested UDFPS resources."""
    return read_values(framework_res, set(arrays) | {RESOURCE})


def diff(current: dict[str, str], arrays: dict[str, list[Any]]) -> list[Change]:
    changes: list[Change] = []
    for key in sorted(arrays):
        target = " ".join(str(item) for item in arrays[key])
        before = current.get(key, "-")
        if before != target:
            changes.append(
                Change(key=key, kind="array", current=before, target=target)
            )
    return changes


def validate(arrays: dict[str, list[Any]]) -> list[str]:
    """Reject malformed geometry before it reaches the overlay."""
    props = arrays.get(RESOURCE)
    if props is None:
        return []
    if len(props) != 3:
        return [f"{RESOURCE} needs exactly 3 integers: [x, y, radius]"]
    if any(not isinstance(item, int) or isinstance(item, bool) for item in props):
        return [f"{RESOURCE} must contain integers"]
    x, y, radius = props
    problems: list[str] = []
    if x <= 0 or y <= 0:
        problems.append(f"{RESOURCE} x and y must be positive")
    if radius <= 0:
        problems.append(f"{RESOURCE} radius must be positive")
    if radius > min(x, y):
        problems.append(f"{RESOURCE} radius must not exceed the center coordinates")
    return problems
