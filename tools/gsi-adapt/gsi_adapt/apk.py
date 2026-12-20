"""APK components: copy a source APK into the overrides tree.

A profile ``apk`` component declares the source APK path (relative to the
repository root unless absolute) and the destination directory below the
overrides tree.  The package name is read from the APK itself with ``aapt2``
so the file lands at ``<target>/<package>/<package>.apk``.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any

from .changes import Change
from .errors import GsiAdaptError

REPO_ROOT = Path(__file__).resolve().parents[3]
_BADGING_PACKAGE = re.compile(r"^package: name='(?P<name>[^']+)'", re.MULTILINE)


def read_package_name(apk: Path) -> str:
    """Return the package name declared by *apk*."""

    if not apk.is_file():
        raise GsiAdaptError(f"APK not found: {apk}")
    try:
        result = subprocess.run(
            ["aapt2", "dump", "badging", str(apk)],
            capture_output=True,
            text=True,
        )
    except FileNotFoundError as exc:
        raise GsiAdaptError("aapt2 not found in PATH") from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise GsiAdaptError(f"cannot read {apk}: {detail}")
    match = _BADGING_PACKAGE.search(result.stdout)
    if match is None:
        raise GsiAdaptError(f"{apk} declares no package name")
    return match.group("name")


def resolve_source(
    component: dict[str, Any], override: Path | None = None
) -> tuple[Path | None, bool]:
    """Return ``(path, explicit)`` for an apk component.

    An explicit CLI override wins and is reported as ``explicit`` so a missing
    file is an error.  Profile ``source`` paths are resolved against the
    repository root when relative.
    """

    if override is not None:
        return Path(override), True
    raw = component.get("source")
    if not raw:
        return None, False
    path = Path(str(raw))
    if not path.is_absolute():
        path = REPO_ROOT / path
    return path, False


def plan(
    component: dict[str, Any],
    source: Path | None,
    explicit: bool = False,
) -> dict[str, Any]:
    """Build the output list for one normalized apk component."""

    name = component["name"]
    warnings: list[str] = []
    if source is None:
        if name == "ims":
            warnings.append(
                "no source for apk 'ims' (pass --ims-apk PATH or set `source` "
                "in the profile); the IMS stack is not installed"
            )
        else:
            warnings.append(
                f"no source for apk {name!r} (set `source` in the profile); skipped"
            )
        return {"outputs": [], "changes": [], "warnings": warnings}
    if not source.is_file():
        if explicit:
            raise GsiAdaptError(f"APK not found: {source}")
        warnings.append(
            f"apk {name!r} source not found: {source}; skipped"
        )
        return {"outputs": [], "changes": [], "warnings": warnings}

    package = read_package_name(source)
    target = str(component.get("target") or "product/app").strip().strip("/")
    relative = f"{target}/{package}/{package}.apk"
    return {
        "outputs": [{"relative": relative, "path": source, "text": None}],
        "changes": [
            Change(
                key=f"apk {package}",
                kind="apk",
                current="(not installed)",
                target=relative,
            )
        ],
        "warnings": warnings,
    }
