"""Read-only trees for directories, ext4 images and EROFS images.

All paths are POSIX-looking absolute paths inside the source root.  Symbolic
links are followed, but never outside that root.
"""

from __future__ import annotations

import os
import struct
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from ota2fastboot.avb import ErofsImage, Ext4Image
from ota2fastboot.constants import EXT4_MAGIC, EXT4_MAGIC_OFFSET

from .errors import FontPatchError

_EROFS_MAGIC = 0xE0F5E1E2
_EROFS_SUPER_OFFSET = 1024
_MAX_SYMLINK_DEPTH = 40


@dataclass(frozen=True)
class Entry:
    kind: str  # file / dir / symlink / other
    size: int
    mode: int = 0
    target: str | None = None


def _kind_from_mode(mode: int) -> str:
    if mode & 0xF000 == 0x4000:
        return "dir"
    if mode & 0xF000 == 0x8000:
        return "file"
    if mode & 0xF000 == 0xA000:
        return "symlink"
    return "other"


def _kind_from_ftype(file_type: int) -> str:
    return {1: "file", 2: "dir", 7: "symlink"}.get(file_type, "other")


def _normalise(path: str) -> list[str]:
    parts = []
    for part in path.replace("\\", "/").split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            raise FontPatchError(f"path escapes the source root: {path}")
        parts.append(part)
    return parts


class Tree:
    """Common interface for directory and image trees."""

    def listdir(self, path: str) -> dict[str, Entry]:
        raise NotImplementedError

    def stat(self, path: str) -> Entry:
        raise NotImplementedError

    def read_file(self, path: str) -> bytes:
        raise NotImplementedError

    def readlink(self, path: str) -> str | None:
        raise NotImplementedError

    def exists(self, path: str) -> bool:
        try:
            self.stat(path)
        except (KeyError, FileNotFoundError, NotADirectoryError):
            return False
        return True

    def is_dir(self, path: str) -> bool:
        try:
            return self.stat(path).kind == "dir"
        except (KeyError, FileNotFoundError, NotADirectoryError):
            return False

    def is_file(self, path: str) -> bool:
        try:
            return self.stat(path).kind == "file"
        except (KeyError, FileNotFoundError, NotADirectoryError):
            return False


class DirTree(Tree):
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        if not self.root.is_dir():
            raise FontPatchError(f"not a directory: {root}")

    def _lookup(self, path: str) -> Path:
        pending = _normalise(path)
        current = self.root
        depth = 0
        while pending:
            part = pending.pop(0)
            candidate = current / part
            if candidate.is_symlink():
                depth += 1
                if depth > _MAX_SYMLINK_DEPTH:
                    raise FontPatchError(f"too many symbolic links: {path}")
                target = os.readlink(candidate)
                if target.startswith("/"):
                    current = self.root
                pending = _normalise(target.lstrip("/")) + pending
                continue
            current = candidate
        resolved = current.resolve()
        try:
            resolved.relative_to(self.root)
        except ValueError as error:
            raise FontPatchError(
                f"symbolic link escapes the source root: {path}"
            ) from error
        return resolved

    def listdir(self, path: str) -> dict[str, Entry]:
        directory = self._lookup(path)
        if not directory.is_dir():
            raise NotADirectoryError(str(directory))
        entries: dict[str, Entry] = {}
        with os.scandir(directory) as iterator:
            for item in iterator:
                try:
                    info = item.stat(follow_symlinks=False)
                except OSError:
                    continue
                kind = (
                    "symlink"
                    if item.is_symlink()
                    else "dir"
                    if item.is_dir(follow_symlinks=False)
                    else "file"
                    if item.is_file(follow_symlinks=False)
                    else "other"
                )
                entries[item.name] = Entry(
                    kind=kind,
                    size=info.st_size,
                    mode=info.st_mode,
                )
        return entries

    def stat(self, path: str) -> Entry:
        target = self._lookup(path)
        info = target.stat()
        kind = (
            "dir"
            if target.is_dir()
            else "file"
            if target.is_file()
            else "other"
        )
        return Entry(kind=kind, size=info.st_size, mode=info.st_mode)

    def read_file(self, path: str) -> bytes:
        return self._lookup(path).read_bytes()

    def readlink(self, path: str) -> str | None:
        # ``_lookup`` follows the final link, so resolve the parent only.
        parts = _normalise(path)
        if not parts:
            return None
        parent = self._lookup("/".join(parts[:-1]))
        candidate = parent / parts[-1]
        if not candidate.is_symlink():
            return None
        return os.readlink(candidate)


class _ImageTree(Tree):
    def _inode(self, path: str) -> dict:
        raise NotImplementedError

    def _root(self) -> int:
        raise NotImplementedError

    def _list(self, node: int) -> dict[str, tuple[int, int]]:
        raise NotImplementedError

    def _inode_by_id(self, node: int) -> dict:
        raise NotImplementedError

    def _read(self, inode: dict) -> bytes:
        raise NotImplementedError

    def _link_data(self, inode: dict) -> bytes:
        return self._read(inode)

    def _walk(self, path: str) -> dict:
        pending = _normalise(path)
        current = self._root()
        depth = 0
        while pending:
            part = pending.pop(0)
            entries = self._list(current)
            if part not in entries:
                raise KeyError(part)
            node = entries[part][0]
            inode = self._inode_by_id(node)
            if inode["mode"] & 0xF000 == 0xA000:
                depth += 1
                if depth > _MAX_SYMLINK_DEPTH:
                    raise FontPatchError(f"too many symbolic links: {path}")
                target = self._link_data(inode).decode("utf-8", "replace")
                target = target.split("\0", 1)[0]
                if target.startswith("/"):
                    current = self._root()
                    pending = _normalise(target) + pending
                else:
                    pending = _normalise(target) + pending
                    # Relative links are resolved from the containing
                    # directory, which is ``current``.
                continue
            if pending and inode["mode"] & 0xF000 != 0x4000:
                raise NotADirectoryError(path)
            current = node
        return self._inode_by_id(current)

    def listdir(self, path: str) -> dict[str, Entry]:
        inode = self._walk(path)
        if inode["mode"] & 0xF000 != 0x4000:
            raise NotADirectoryError(path)
        entries: dict[str, Entry] = {}
        for name, (node, file_type) in self._list(
            inode.get("nid", inode.get("ino"))
        ).items():
            if name in (".", ".."):
                continue
            child = self._inode_by_id(node)
            kind = _kind_from_mode(child["mode"])
            if kind == "other" and file_type:
                kind = _kind_from_ftype(file_type)
            entries[name] = Entry(
                kind=kind,
                size=child.get("size", 0),
                mode=child.get("mode", 0),
            )
        return entries

    def stat(self, path: str) -> Entry:
        inode = self._walk(path)
        return Entry(
            kind=_kind_from_mode(inode["mode"]),
            size=inode.get("size", 0),
            mode=inode.get("mode", 0),
        )

    def read_file(self, path: str) -> bytes:
        inode = self._walk(path)
        if inode["mode"] & 0xF000 != 0x8000:
            raise FontPatchError(f"not a regular file: {path}")
        return self._read(inode)

    def readlink(self, path: str) -> str | None:
        parts = _normalise(path)
        if not parts:
            return None
        parent = self._walk("/".join(parts[:-1]))
        if parent["mode"] & 0xF000 != 0x4000:
            return None
        node = self._list(parent.get("nid", parent.get("ino"))).get(parts[-1])
        if node is None:
            return None
        inode = self._inode_by_id(node[0])
        if inode["mode"] & 0xF000 != 0xA000:
            return None
        return self._link_data(inode).decode("utf-8", "replace").split("\0", 1)[0]


class Ext4Tree(_ImageTree):
    def __init__(self, path: Path) -> None:
        self.path = path
        self.image = Ext4Image(path)

    def close(self) -> None:
        self.image.close()

    def _root(self) -> int:
        return 2

    def _list(self, node: int) -> dict[str, tuple[int, int]]:
        return self.image.list_directory(node)

    def _inode_by_id(self, node: int) -> dict:
        return self.image.inode(node)

    def _read(self, inode: dict) -> bytes:
        return self.image.read_data(inode)

    def _link_data(self, inode: dict) -> bytes:
        size = inode.get("size", 0)
        if size <= 60:
            return self.image._read_at(inode["location"] + 40, size)
        return self.image.read_data(inode)


class ErofsTree(_ImageTree):
    def __init__(self, path: Path) -> None:
        self.path = path
        self.image = ErofsImage(path)

    def close(self) -> None:
        self.image.close()

    def _root(self) -> int:
        return self.image.root_nid

    def _list(self, node: int) -> dict[str, tuple[int, int]]:
        return self.image.list_directory(node)

    def _inode_by_id(self, node: int) -> dict:
        inode = self.image.inode(node)
        inode["nid"] = node
        return inode

    def _read(self, inode: dict) -> bytes:
        return self.image.read_data(inode)


def image_kind(path: Path) -> str | None:
    try:
        with path.open("rb") as stream:
            stream.seek(EXT4_MAGIC_OFFSET)
            if stream.read(2) == EXT4_MAGIC:
                return "ext4"
            stream.seek(_EROFS_SUPER_OFFSET)
            magic = struct.unpack("<I", stream.read(4))[0]
            if magic == _EROFS_MAGIC:
                return "erofs"
    except (OSError, struct.error):
        return None
    return None


def open_tree(path: Path) -> Tree:
    if path.is_dir():
        return DirTree(path)
    kind = image_kind(path)
    if kind == "ext4":
        return Ext4Tree(path)
    if kind == "erofs":
        return ErofsTree(path)
    raise FontPatchError(f"unsupported filesystem image: {path}")


def logical_join(*parts: str) -> str:
    return "/" + "/".join(part.strip("/") for part in parts if part.strip("/"))


def relative_parts(path: str) -> list[str]:
    return [part for part in PurePosixPath(path).parts if part != "/"]
