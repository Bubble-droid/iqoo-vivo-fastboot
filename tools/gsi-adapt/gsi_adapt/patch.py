"""Write the generated files into an ``--overrides`` directory."""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from pathlib import Path

from .errors import GsiAdaptError


@dataclass
class WrittenFile:
    logical: str
    size: int
    sha256: str


def write_overrides(
    source: Path,
    relative: str,
    output: Path,
    force: bool,
    mode: int | None = None,
) -> WrittenFile:
    """Copy *source* into ``output/relative``."""

    return write_bytes(source.read_bytes(), relative, output, force, mode)


def write_bytes(
    data: bytes,
    relative: str,
    output: Path,
    force: bool,
    mode: int | None = None,
) -> WrittenFile:
    """Write *data* into ``output/relative``."""

    if output.is_symlink():
        raise GsiAdaptError("--output must not be a symbolic link")
    if output.exists() and not output.is_dir():
        raise GsiAdaptError(f"--output is not a directory: {output}")
    target = output / relative
    if target.exists() and not force:
        raise GsiAdaptError(
            f"{target} already exists; pass --force to replace files written "
            "by this tool"
        )
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".tmp")
    temporary.write_bytes(data)
    if mode is not None:
        os.chmod(temporary, mode)
    os.replace(temporary, target)
    return WrittenFile(
        logical=relative,
        size=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
    )
