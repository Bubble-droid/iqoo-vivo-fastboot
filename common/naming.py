"""Namespace helpers for package/module identifiers derived from git metadata.

The owner and project come from ``git remote get-url origin`` so every tool
produces the same prefix without hard-coded host names.  Only the repository
basename and owner are used; if the URL cannot be parsed (for example in a
source tarball without git metadata) the caller's explicit override wins.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

_OWNER_DEFAULT = "bubbledroid"
_PROJECT_DEFAULT = "iqoo_vivo_fastboot"
_MODEL_DEFAULT = "pd2172f"
_LEGAL = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z][A-Za-z0-9_]*)+$")


def _normalize(value: str) -> str:
    """Lower-case and turn every non alphanumeric run into one underscore."""

    cleaned = re.sub(r"[^A-Za-z0-9]+", "_", value).strip("_").lower()
    return cleaned or "unknown"


def _normalize_owner(value: str) -> str:
    """Owner segment: lower-case and drop separators (Bubble-droid -> bubbledroid)."""

    cleaned = re.sub(r"[^A-Za-z0-9]", "", value).lower()
    return cleaned or "unknown"


@dataclass(frozen=True)
class Namespace:
    owner: str
    project: str
    model: str

    @property
    def prefix(self) -> str:
        return f"io.github.{self.owner}.{self.project}"

    def overlay_package(self, feature: str) -> str:
        return f"{self.prefix}.overlay.{_normalize(feature)}.{self.model}"

    def xposed_package(self, feature: str) -> str:
        return f"{self.prefix}.xposed.{_normalize(feature)}fix.{self.model}"


def _git(*args: str, repo: Path | None = None) -> str:
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=str(repo) if repo else None,
            check=True,
            capture_output=True,
            text=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return ""
    return result.stdout.strip()


def detect_model(name: str | None) -> str:
    """Extract the stable device prefix from a profile/module name.

    ``pd2172f-a16-crdroid`` and ``pd2172f-brightness`` both yield ``pd2172f``.
    Falls back to ``_MODEL_DEFAULT`` when the name is empty.
    """

    if not name:
        return _MODEL_DEFAULT
    return _normalize(str(name).split("-", 1)[0]) or _MODEL_DEFAULT


def detect_namespace(
    *,
    repo: Path | None = None,
    owner: str | None = None,
    project: str | None = None,
    model: str | None = None,
) -> Namespace:
    """Build a Namespace from git metadata with explicit overrides.

    ``owner`` is derived from the GitHub owner in the origin URL and
    ``project`` from the repository basename.  Both are normalized to valid
    Java package segments.  ``model`` stays the stable device prefix used by
    profiles and modules; it is not read from props at build time.
    """

    url = _git("remote", "get-url", "origin", repo=repo)
    match = re.search(r"(?:github\.com[:/])([^/]+)/([^/]+?)(?:\.git)?$", url)
    detected_owner = _normalize_owner(match.group(1)) if match else ""
    detected_project = _normalize(match.group(2)) if match else ""
    return Namespace(
        owner=_normalize_owner(owner) if owner else (detected_owner or _OWNER_DEFAULT),
        project=_normalize(project) if project else (detected_project or _PROJECT_DEFAULT),
        model=_normalize(model) if model else _MODEL_DEFAULT,
    )


def valid_package(value: str) -> bool:
    return bool(_LEGAL.match(value))
