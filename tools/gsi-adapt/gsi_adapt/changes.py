"""A single resource change reported by ``probe`` and ``build --dry-run``."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Change:
    key: str
    kind: str
    current: str
    target: str
