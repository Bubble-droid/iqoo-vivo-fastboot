"""Static file components: copy profile-local files into the overrides tree."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .changes import Change


def component_label(component: dict[str, Any]) -> str:
    return f"files.{component['name']}"


def plan_component(component: dict[str, Any]) -> dict[str, Any]:
    """Build the output list for one normalized static files component."""

    outputs: list[dict[str, Any]] = []
    changes: list[Change] = []
    for item in component.get("files", []):
        relative = item["relative"]
        outputs.append(
            {
                "relative": relative,
                "path": Path(item["path"]),
                "text": None,
                "mode": item.get("mode", 0o644),
            }
        )
        changes.append(
            Change(
                key=relative,
                kind="file",
                current="(not overridden)",
                target=relative,
            )
        )
    return {"outputs": outputs, "changes": changes, "warnings": []}
