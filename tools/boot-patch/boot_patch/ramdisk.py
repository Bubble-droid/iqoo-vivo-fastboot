"""Ramdisk compression and cpio helpers.

A boot ramdisk is a cpio archive wrapped in an optional compressor.  The
compressor is detected from the outermost magic so a repacked image keeps the
same layout as the input: GKI boot images normally use the legacy LZ4 stream,
some vendors use an LZ4 frame, and recovery images occasionally use gzip.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from .errors import BootPatchError

LZ4_LEGACY = b"\x02\x21\x4c\x18"
LZ4_FRAME = b"\x04\x22\x4d\x18"
GZIP = b"\x1f\x8b"

FORMAT_LEGACY = "lz4-legacy"
FORMAT_FRAME = "lz4-frame"
FORMAT_GZIP = "gzip"
FORMAT_NONE = "none"


def _run(command: list[str], cwd: Path | None = None, stdin=None, stdout=None) -> None:
    try:
        result = subprocess.run(
            command,
            cwd=str(cwd) if cwd else None,
            check=False,
            stdin=stdin,
            stdout=stdout,
            stderr=subprocess.PIPE,
            text=False,
        )
    except FileNotFoundError as exc:
        raise BootPatchError(f"required tool not found: {command[0]}") from exc
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", "replace").strip()
        raise BootPatchError(f"{' '.join(command)} failed: {detail}")


def _magic(path: Path) -> bytes:
    with path.open("rb") as handle:
        return handle.read(4)


def detect_format(path: Path) -> str:
    """Return the outermost compression format of *path*."""

    magic = _magic(path)
    if magic == LZ4_LEGACY:
        return FORMAT_LEGACY
    if magic == LZ4_FRAME:
        return FORMAT_FRAME
    if magic[:2] == GZIP:
        return FORMAT_GZIP
    return FORMAT_NONE


def decompress(source: Path, destination: Path) -> tuple[Path, str]:
    """Decompress every compressor layer and leave the cpio at *destination*.

    Returns the destination path and the outermost format, so the caller can
    compress the rebuilt cpio the same way.
    """

    outer = detect_format(source)
    current = source
    temporary: list[Path] = []
    try:
        for layer in range(4):
            magic = _magic(current)
            if magic in (LZ4_LEGACY, LZ4_FRAME):
                target = destination.with_name(destination.name + f".layer{layer}")
                _run(["lz4", "-d", "-f", str(current), str(target)])
                temporary.append(target)
                current = target
                continue
            if magic[:2] == GZIP:
                target = destination.with_name(destination.name + f".layer{layer}")
                with target.open("wb") as out:
                    _run(["gzip", "-dc", str(current)], stdout=out)
                temporary.append(target)
                current = target
                continue
            break
        if current != destination:
            shutil.copyfile(current, destination)
        return destination, outer
    finally:
        for path in temporary:
            if path != destination:
                path.unlink(missing_ok=True)


def compress(source: Path, destination: Path, fmt: str) -> None:
    """Compress *source* with the format detected on the original ramdisk."""

    destination.parent.mkdir(parents=True, exist_ok=True)
    if fmt == FORMAT_LEGACY:
        _run(["lz4", "-l", "-12", "-f", str(source), str(destination)])
    elif fmt == FORMAT_FRAME:
        _run(["lz4", "-12", "-f", str(source), str(destination)])
    elif fmt == FORMAT_GZIP:
        with destination.open("wb") as out:
            _run(["gzip", "-9", "-n", "-c", str(source)], stdout=out)
    elif fmt == FORMAT_NONE:
        shutil.copyfile(source, destination)
    else:
        raise BootPatchError(f"unknown ramdisk format: {fmt}")


def extract(cpio: Path, tree: Path) -> None:
    tree.mkdir(parents=True, exist_ok=True)
    with cpio.open("rb") as handle:
        _run(["cpio", "-idm", "--quiet"], cwd=tree, stdin=handle)


def pack(tree: Path, cpio: Path) -> None:
    listing = sorted(
        str(path.relative_to(tree))
        for path in tree.rglob("*")
        if path != tree
    )
    if not listing:
        raise BootPatchError(f"refusing to pack an empty ramdisk tree: {tree}")
    cpio.parent.mkdir(parents=True, exist_ok=True)
    with cpio.open("wb") as out:
        process = subprocess.Popen(
            ["cpio", "-o", "-H", "newc", "--owner=0:0", "--quiet"],
            cwd=str(tree),
            stdin=subprocess.PIPE,
            stdout=out,
            stderr=subprocess.PIPE,
        )
        assert process.stdin is not None
        try:
            process.stdin.write(("\n".join(listing) + "\n").encode())
            process.stdin.close()
        except BrokenPipeError:
            pass
        stderr = b""
        if process.stderr is not None:
            stderr = process.stderr.read()
            process.stderr.close()
        code = process.wait()
        if code != 0:
            raise BootPatchError(
                "cpio failed: " + stderr.decode("utf-8", "replace").strip()
            )
