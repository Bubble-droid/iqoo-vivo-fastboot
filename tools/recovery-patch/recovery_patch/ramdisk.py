"""Ramdisk compression and cpio helpers."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from .errors import RecoveryPatchError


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
        raise RecoveryPatchError(f"required tool not found: {command[0]}") from exc
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", "replace").strip()
        raise RecoveryPatchError(f"{' '.join(command)} failed: {detail}")


def _magic(path: Path) -> bytes:
    with path.open("rb") as handle:
        return handle.read(4)


def decompress(source: Path, destination: Path) -> Path:
    """Decompress every LZ4/gzip layer, then leave the cpio at destination.

    Some recovery ramdisks are wrapped twice (an LZ4 frame around an LZ4 legacy
    stream). Decompress until the magic is no longer a compressor.
    """

    current = source
    temporary: list[Path] = []
    try:
        for layer in range(4):
            magic = _magic(current)
            if magic[:4] == b"\x04\x22\x4d\x18" or magic[:4] == b"\x02\x21\x4c\x18":
                target = destination.with_name(destination.name + f".layer{layer}")
                _run(["lz4", "-d", "-f", str(current), str(target)])
                temporary.append(target)
                current = target
                continue
            if magic[:2] == b"\x1f\x8b":
                target = destination.with_name(destination.name + f".layer{layer}")
                with target.open("wb") as out:
                    _run(["gzip", "-dc", str(current)], stdout=out)
                temporary.append(target)
                current = target
                continue
            break
        if current != destination:
            shutil.copyfile(current, destination)
        return destination
    finally:
        for path in temporary:
            if path != destination:
                path.unlink(missing_ok=True)


def compress(source: Path, destination: Path) -> None:
    _run(["lz4", "-l", "-12", "-f", str(source), str(destination)])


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
        raise RecoveryPatchError(f"refusing to pack an empty ramdisk tree: {tree}")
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
            raise RecoveryPatchError(
                "cpio failed: " + stderr.decode("utf-8", "replace").strip()
            )
