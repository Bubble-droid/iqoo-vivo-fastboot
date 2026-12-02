"""Apply a profile to an extracted ramdisk tree."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from .errors import RecoveryPatchError


def copy_overlay(overlay: Path, tree: Path) -> list[str]:
    if not overlay.is_dir():
        raise RecoveryPatchError(f"profile overlay is missing: {overlay}")
    copied: list[str] = []
    for source in sorted(overlay.rglob("*")):
        if source.is_dir():
            continue
        relative = source.relative_to(overlay)
        destination = tree / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
        copied.append(str(relative))
    return copied


def apply_binary_patch(tree: Path, patch: dict[str, Any]) -> str:
    relative = patch["file"]
    find = patch["find"].encode()
    replace = patch["replace"].encode()
    path = tree / relative
    if not path.is_file():
        raise RecoveryPatchError(f"binary patch target not found: {relative}")
    data = path.read_bytes()
    count = data.count(find)
    if count != 1:
        raise RecoveryPatchError(
            f"binary patch expected exactly one occurrence of the donor string in "
            f"{relative}, found {count}. The donor binary is not the one this profile "
            "was written for."
        )
    if len(replace) > len(find):
        raise RecoveryPatchError(
            f"binary patch replacement is longer than the donor string in {relative}"
        )
    padded = replace + b"\x00" * (len(find) - len(replace))
    path.write_bytes(data.replace(find, padded, 1))
    return f"{relative}: {find.decode(errors='replace')!r} -> {replace.decode(errors='replace')!r}"


def apply_renames(tree: Path, renames: list[dict[str, Any]]) -> list[str]:
    done: list[str] = []
    for item in renames:
        source = tree / item["from"]
        destination = tree / item["to"]
        if not source.is_file():
            raise RecoveryPatchError(f"rename source not found: {item['from']}")
        if destination.exists():
            raise RecoveryPatchError(f"rename destination already exists: {item['to']}")
        source.rename(destination)
        done.append(f"{item['from']} -> {item['to']}")
    return done


def remove_paths(tree: Path, paths: list[str]) -> list[str]:
    removed: list[str] = []
    for relative in paths:
        target = tree / relative
        if not target.exists():
            continue
        if target.is_dir() and not target.is_symlink():
            shutil.rmtree(target)
        else:
            target.unlink()
        removed.append(relative)
    return removed


def install_haptic(tree: Path, source: Path, relative: str) -> str:
    if not source.is_file():
        raise RecoveryPatchError(f"haptic firmware not found: {source}")
    destination = tree / relative
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, destination)
    return f"{source} -> {relative}"
