"""Build-time file overrides for the logical partition images.

The override source is a directory with one sub-directory per AVB
content partition (``system``, ``system_ext``, ``product``, ``vendor``,
``vendor_dlkm`` or ``odm``).  A marker named ``.remove`` removes the target
directory, while ``.replace`` replaces the whole target directory with the
directory that contains the marker.  Optional top-level ``remove.txt`` and
``replace.txt`` files work the same way for paths that are not convenient to
express as an override directory.

ext4 images are modified in place with ``debugfs``.  EROFS images cannot be
edited in place (the current set of supported EROFS layouts only allows
same-size data replacement), so they are extracted, overridden, packed into a
PAX tar that preserves ``security.selinux`` and ``security.capability``, and
rebuilt with ``mkfs.erofs``.
"""

from __future__ import annotations

import fnmatch
import hashlib
import os
import re
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from common.util import avb_hashtree_size, command_missing, fmt_size

from .avb import ErofsImage
from .constants import BLOCK, EXT4_MAGIC, EXT4_MAGIC_OFFSET
from .errors import ToolError
from .log import Log
from .super_image import super_metadata_reserve

OVERRIDE_PARTITIONS = (
    "system",
    "system_ext",
    "product",
    "vendor",
    "vendor_dlkm",
    "odm",
)
PARTITION_MOUNTS = {
    "system": "/system",
    "system_ext": "/system_ext",
    "product": "/product",
    "vendor": "/vendor",
    "vendor_dlkm": "/vendor_dlkm",
    "odm": "/odm",
}
GSI_LOGICAL_PARTITIONS = (
    "system",
    "system_ext",
    "product",
    "vendor",
    "vendor_dlkm",
    "odm",
    "oem",
    "vgc",
)
# The first-stage config lives under system_ext, which itself sits under
# /system in a system-as-root GSI.  The other paths cover older layouts.
SKIP_MOUNT_CONFIGS = (
    "system/system_ext/etc/init/config/skip_mount.cfg",
    "system_ext/etc/init/config/skip_mount.cfg",
    "system/etc/init/config/skip_mount.cfg",
)
DEFAULT_LABELS = {
    "system": "u:object_r:system_file:s0",
    "system_ext": "u:object_r:system_file:s0",
    "product": "u:object_r:system_file:s0",
    "vendor": "u:object_r:vendor_file:s0",
    "vendor_dlkm": "u:object_r:vendor_file:s0",
    "odm": "u:object_r:vendor_file:s0",
}
CONTEXT_FILES = {
    "system": ("etc/selinux/plat_file_contexts",),
    "system_ext": ("etc/selinux/system_ext_file_contexts",),
    "product": ("etc/selinux/product_file_contexts",),
    "vendor": ("etc/selinux/vendor_file_contexts",),
    "vendor_dlkm": (),
    "odm": ("etc/selinux/odm_file_contexts",),
}
_MARKERS = {".remove": "remove", ".replace": "replace"}
_EROFS_MAGIC = 0xE0F5E1E2
_EROFS_SUPER_OFFSET = 1024


# ---------------------------------------------------------------------------
# Plan parsing


@dataclass
class FileNode:
    rel: str
    source: Path
    kind: str
    mode: int
    link_to: str | None = None


@dataclass
class DirNode:
    rel: str
    source: Path | None
    marker: str | None = None
    children: dict[str, "DirNode | FileNode"] = field(default_factory=dict)


@dataclass
class OverridePlan:
    root: Path
    partitions: dict[str, DirNode]
    removals: dict[str, list[str]]
    replacements: dict[str, set[str]]

    def counts(self, partition: str) -> dict[str, int]:
        counts = {
            "files": 0,
            "dirs": 0,
            "symlinks": 0,
            "hardlinks": 0,
            "removed": len(self.removals.get(partition, ())),
            "replaced": len(self.replacements.get(partition, ())),
        }
        node = self.partitions.get(partition)
        if node is None:
            return counts
        stack = [node]
        while stack:
            current = stack.pop()
            if isinstance(current, DirNode):
                if current.rel:
                    counts["dirs"] += 1
                stack.extend(current.children.values())
            elif current.kind == "symlink":
                counts["symlinks"] += 1
            else:
                counts["files"] += 1
                if current.link_to is not None:
                    counts["hardlinks"] += 1
        return counts


def _bad_component(name: str, context: str) -> str | None:
    if name in ("", ".", ".."):
        return f"{context}: invalid path component {name!r}"
    if "/" in name or "\\" in name:
        return f"{context}: invalid path component {name!r}"
    if any(ord(char) < 0x20 or ord(char) == 0x7F for char in name):
        return f"{context}: control character in {name!r}"
    if any(char.isspace() for char in name):
        return f"{context}: whitespace in {name!r} is not supported"
    return None


def _validate_rel(rel: str, context: str) -> str:
    if not rel:
        raise ToolError(f"{context}: empty path")
    if rel.startswith("/"):
        raise ToolError(f"{context}: absolute path {rel!r} is not allowed")
    for part in rel.split("/"):
        problem = _bad_component(part, context)
        if problem:
            raise ToolError(problem)
    return rel


def _marker(source: Path) -> str | None:
    found = [value for name, value in _MARKERS.items() if (source / name).exists()]
    if len(found) > 1:
        names = " and ".join(f"`{name}`" for name in _MARKERS if (source / name).exists())
        raise ToolError(f"{source}: {names} cannot be used together")
    return found[0] if found else None


def _scan_dir(
    plan: OverridePlan,
    partition: str,
    source: Path,
    rel: str,
) -> DirNode | None:
    marker = _marker(source)
    entries = sorted(source.iterdir(), key=lambda item: item.name)
    content = [item for item in entries if item.name not in _MARKERS]
    if marker == "remove":
        if content:
            raise ToolError(
                f"{source}: `.remove` must be the only entry in the directory"
            )
        if not rel:
            raise ToolError(
                f"{source}: a partition root cannot use `.remove`; "
                "remove individual paths instead"
            )
        plan.removals[partition].append(rel)
        return None
    node = DirNode(rel=rel, source=source, marker=marker)
    if marker == "replace":
        if not rel:
            raise ToolError(
                f"{source}: a partition root cannot use `.replace`"
            )
        plan.replacements[partition].add(rel)
    for entry in content:
        if entry.is_symlink():
            info = entry.lstat()
            node.children[entry.name] = FileNode(
                rel=f"{rel}/{entry.name}" if rel else entry.name,
                source=entry,
                kind="symlink",
                mode=stat.S_IFLNK | 0o777,
            )
            continue
        info = entry.lstat()
        if stat.S_ISDIR(info.st_mode):
            child = _scan_dir(
                plan,
                partition,
                entry,
                f"{rel}/{entry.name}" if rel else entry.name,
            )
            if child is not None:
                node.children[entry.name] = child
        elif stat.S_ISREG(info.st_mode):
            node.children[entry.name] = FileNode(
                rel=f"{rel}/{entry.name}" if rel else entry.name,
                source=entry,
                kind="file",
                mode=info.st_mode,
            )
        else:
            raise ToolError(
                f"{entry}: unsupported file type "
                "(only regular files, directories and symlinks are allowed)"
            )
    return node


def _read_list(path: Path, context: str) -> list[str]:
    if not path.is_file():
        raise ToolError(f"{path}: not a file")
    result: list[str] = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        value = line.strip()
        if not value or value.startswith("#"):
            continue
        result.append(value)
    return result


def _split_partition_path(value: str, context: str) -> tuple[str, str]:
    partition, separator, rel = value.partition("/")
    if not separator or not partition or not rel:
        raise ToolError(
            f"{context}: {value!r} must use the form `partition/path`"
        )
    if partition not in OVERRIDE_PARTITIONS:
        raise ToolError(
            f"{context}: {partition!r} is not one of "
            + ", ".join(OVERRIDE_PARTITIONS)
        )
    return partition, _validate_rel(rel, context)


def _find_node(root: DirNode, rel: str) -> DirNode | None:
    node = root
    for part in rel.split("/"):
        child = node.children.get(part)
        if not isinstance(child, DirNode):
            return None
        node = child
    return node


def _group_hardlinks(node: DirNode) -> None:
    groups: dict[tuple[int, int], list[FileNode]] = {}
    stack = list(node.children.values())
    while stack:
        current = stack.pop()
        if isinstance(current, DirNode):
            stack.extend(current.children.values())
            continue
        if current.kind != "file":
            continue
        info = current.source.lstat()
        groups.setdefault((info.st_dev, info.st_ino), []).append(current)
    for files in groups.values():
        if len(files) < 2:
            continue
        files.sort(key=lambda item: item.rel)
        first = files[0]
        for other in files[1:]:
            other.link_to = first.rel


def load_overrides(root: Path, partitions: set[str] | None = None) -> OverridePlan:
    """Parse *root* and validate it against the partitions in this build."""

    if root.is_symlink():
        raise ToolError(f"overrides directory must not be a symlink: {root}")
    root = root.resolve()
    if not root.is_dir():
        raise ToolError(f"overrides directory not found: {root}")

    plan = OverridePlan(
        root=root,
        partitions={},
        removals={name: [] for name in OVERRIDE_PARTITIONS},
        replacements={name: set() for name in OVERRIDE_PARTITIONS},
    )
    allowed = set(partitions) if partitions is not None else set(OVERRIDE_PARTITIONS)

    for entry in sorted(root.iterdir(), key=lambda item: item.name):
        if entry.name in ("remove.txt", "replace.txt"):
            continue
        if entry.is_symlink() or not entry.is_dir():
            raise ToolError(
                f"{entry}: unknown top-level item; expected a partition "
                "directory, remove.txt or replace.txt"
            )
        if entry.name not in OVERRIDE_PARTITIONS:
            raise ToolError(
                f"{entry}: unknown partition; expected one of "
                + ", ".join(OVERRIDE_PARTITIONS)
            )
        if entry.name not in allowed:
            raise ToolError(
                f"{entry}: partition {entry.name!r} is not part of this build"
            )
        node = _scan_dir(plan, entry.name, entry, "")
        if node is not None:
            plan.partitions[entry.name] = node

    remove_txt = root / "remove.txt"
    if remove_txt.is_symlink():
        raise ToolError(f"{remove_txt}: must not be a symlink")
    if remove_txt.exists():
        for value in _read_list(remove_txt, str(remove_txt)):
            partition, rel = _split_partition_path(value, str(remove_txt))
            if partition not in allowed:
                raise ToolError(
                    f"{remove_txt}: partition {partition!r} is not part of this build"
                )
            plan.removals[partition].append(rel)

    replace_txt = root / "replace.txt"
    if replace_txt.is_symlink():
        raise ToolError(f"{replace_txt}: must not be a symlink")
    if replace_txt.exists():
        for value in _read_list(replace_txt, str(replace_txt)):
            partition, rel = _split_partition_path(value, str(replace_txt))
            if partition not in allowed:
                raise ToolError(
                    f"{replace_txt}: partition {partition!r} is not part of this build"
                )
            node = plan.partitions.get(partition)
            found = _find_node(node, rel) if node else None
            if found is None:
                raise ToolError(
                    f"{replace_txt}: {value!r} has no matching directory in "
                    f"{root / partition / rel}"
                )
            if found.marker == "remove":
                raise ToolError(
                    f"{replace_txt}: {value!r} is also marked `.remove`"
                )
            found.marker = "replace"
            plan.replacements[partition].add(rel)

    for partition, node in plan.partitions.items():
        _group_hardlinks(node)

    # A removal of an ancestor would silently throw away override content.
    for partition, removals in plan.removals.items():
        node = plan.partitions.get(partition)
        if node is None:
            continue
        source_paths: list[str] = []
        stack = list(node.children.values())
        while stack:
            current = stack.pop()
            source_paths.append(current.rel)
            if isinstance(current, DirNode):
                stack.extend(current.children.values())
        for removed in removals:
            prefix = removed + "/"
            for source in source_paths:
                if source == removed or source.startswith(prefix):
                    raise ToolError(
                        f"overrides/{partition}: `{removed}` is removed but "
                        f"override content exists at `{source}`"
                    )
    return plan


def describe_plan(plan: OverridePlan) -> list[str]:
    lines: list[str] = []
    for partition in sorted(plan.partitions):
        counts = plan.counts(partition)
        if not any(counts.values()):
            continue
        details = ", ".join(
            f"{value} {name}"
            for name, value in counts.items()
            if value
        )
        lines.append(f"  {partition}: {details}")
    return lines


# ---------------------------------------------------------------------------
# SELinux contexts


@dataclass
class _ContextRule:
    pattern: re.Pattern[str]
    context: str
    file_type: str | None
    specificity: tuple[int, int, int]


_TYPE_ALIASES = {
    "dir": ("-d", "--"),
    "file": ("-f", "--"),
    "symlink": ("-l", "--"),
}


class ContextResolver:
    def __init__(
        self,
        texts: list[str],
        partition: str,
        *,
        system_as_root: bool = False,
    ) -> None:
        self.rules: list[_ContextRule] = []
        self.partition = partition
        self.system_as_root = system_as_root
        for text in texts:
            self._add_text(text)

    def _add_text(self, text: str) -> None:
        for number, line in enumerate(text.splitlines(), 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            fields = line.split()
            if len(fields) == 2:
                pattern, file_type, context = fields[0], None, fields[1]
            elif len(fields) >= 3:
                pattern, file_type, context = fields[0], fields[1], fields[2]
            else:
                continue
            if not context.startswith("u:object_r:"):
                continue
            try:
                compiled = re.compile(pattern)
            except re.error:
                continue
            prefix = pattern
            for marker in "\\^$.*+?()[]{}|":
                index = prefix.find(marker)
                if index >= 0:
                    prefix = prefix[:index]
            literal = sum(
                1 for char in pattern if char.isalnum() or char in "/_-.@"
            )
            self.rules.append(
                _ContextRule(
                    pattern=compiled,
                    context=context,
                    file_type=file_type,
                    specificity=(len(prefix), literal, number),
                )
            )

    def lookup(self, mount_path: str, kind: str) -> str | None:
        allowed = _TYPE_ALIASES.get(kind, ("--",))
        best: _ContextRule | None = None
        for rule in self.rules:
            if rule.file_type not in allowed:
                continue
            try:
                if rule.pattern.fullmatch(mount_path) is None:
                    continue
            except re.error:
                continue
            key = (0, *rule.specificity)
            if best is None or key > (0, *best.specificity):
                best = rule
        return best.context if best else None


def _image_fs(path: Path) -> str | None:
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


def _run(
    command: list[str],
    *,
    what: str,
    cwd: Path | None = None,
    input_text: str | None = None,
) -> subprocess.CompletedProcess:
    result = subprocess.run(
        command,
        cwd=str(cwd) if cwd else None,
        input=input_text,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).decode("utf-8", "replace").strip()
        raise ToolError(f"{what} failed: {detail[-2000:] or 'no output'}")
    return result


def _read_erofs_file(path: Path, rel: str) -> bytes | None:
    result = subprocess.run(
        ["dump.erofs", "--cat", f"--path=/{rel}", str(path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if result.returncode != 0 or b"<E>" in result.stderr:
        return None
    return result.stdout


def _read_ext4_file(path: Path, rel: str) -> bytes | None:
    result = subprocess.run(
        ["debugfs", "-R", f"cat /{rel}", str(path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if result.returncode != 0 or b"not found" in result.stderr.lower():
        return None
    return result.stdout


def _load_context_texts(
    raw_parts: dict[str, Path],
    partitions: set[str],
    log: Log,
    layout: OverrideLayout | None = None,
) -> dict[str, list[str]]:
    texts: dict[str, list[str]] = {name: [] for name in partitions}
    if shutil.which("dump.erofs") is None or shutil.which("debugfs") is None:
        log("  warning: dump.erofs/debugfs not found; new paths inherit labels")
        return texts
    base: list[str] = []
    system = raw_parts.get("system")
    if system is not None:
        filesystem = _image_fs(system)
        if filesystem == "erofs":
            data = _read_erofs_file(system, "etc/selinux/plat_file_contexts")
        elif filesystem == "ext4":
            data = _read_ext4_file(system, "etc/selinux/plat_file_contexts")
        else:
            data = None
        if data:
            base.append(data.decode("utf-8", "replace"))
            log("  system: loaded etc/selinux/plat_file_contexts")
    for partition in sorted(partitions):
        path = raw_parts.get(partition)
        if path is None:
            continue
        filesystem = _image_fs(path)
        for rel in CONTEXT_FILES.get(partition, ()):
            if filesystem == "erofs":
                data = _read_erofs_file(path, rel)
            elif filesystem == "ext4":
                data = _read_ext4_file(path, rel)
            else:
                data = None
            if data:
                texts[partition].append(data.decode("utf-8", "replace"))
                log(f"  {partition}: loaded {rel}")
        if partition != "system" and base:
            texts[partition].extend(base)

    if layout is not None and system is not None:
        filesystem = _image_fs(system)
        for source, prefix in sorted(layout.redirects.items()):
            for rel in CONTEXT_FILES.get(source, ()):
                target_rel = f"{prefix}/{rel}"
                if filesystem == "erofs":
                    data = _read_erofs_file(system, target_rel)
                elif filesystem == "ext4":
                    data = _read_ext4_file(system, target_rel)
                else:
                    data = None
                if data:
                    texts.setdefault("system", []).append(
                        data.decode("utf-8", "replace")
                    )
                    log(
                        f"  system: loaded {target_rel} "
                        f"(for redirected {source})"
                    )
    return texts


# ---------------------------------------------------------------------------
# EROFS metadata and tar writer


def _inode_kind(mode: int) -> str:
    if stat.S_ISDIR(mode):
        return "dir"
    if stat.S_ISLNK(mode):
        return "symlink"
    if stat.S_ISREG(mode):
        return "file"
    return "special"


def _erofs_uid_gid(image: ErofsImage, inode: dict) -> tuple[int, int]:
    raw = image._read_at(inode["location"], inode["inode_size"])
    if inode["version"] == 0:
        return struct.unpack_from("<HH", raw, 24)
    return struct.unpack_from("<II", raw, 24)


def _erofs_nlink(image: ErofsImage, inode: dict) -> int:
    raw = image._read_at(inode["location"], inode["inode_size"])
    if inode["version"] == 1:
        return struct.unpack_from("<I", raw, 44)[0]
    if inode["format"] & 0x10 and not stat.S_ISDIR(inode["mode"]):
        return 1
    return struct.unpack_from("<H", raw, 6)[0]


def _xattr_entry(data: bytes, pos: int) -> tuple[str, bytes, int]:
    if pos + 4 > len(data):
        raise ToolError("truncated EROFS xattr entry")
    name_len, index, value_size = struct.unpack_from("<BBH", data, pos)
    pos += 4
    if pos + name_len + value_size > len(data):
        raise ToolError("truncated EROFS xattr value")
    name = data[pos : pos + name_len].decode("utf-8", "replace")
    pos += name_len
    value = data[pos : pos + value_size]
    pos += value_size
    pos = (pos + 3) & ~3
    long_prefix = index & 0x80
    if long_prefix:
        raise ToolError("EROFS long xattr names are not supported")
    prefix = {
        1: "user.",
        2: "system.posix_acl_access",
        3: "system.posix_acl_default",
        4: "trusted.",
        5: "lustre.",
        6: "security.",
    }.get(index)
    if prefix is None:
        raise ToolError(f"unknown EROFS xattr index {index}")
    return prefix + name, value, pos


def _erofs_xattrs(image: ErofsImage, inode: dict) -> dict[str, bytes]:
    size = inode.get("xattr_size", 0)
    if not size:
        return {}
    start = inode["location"] + inode["inode_size"]
    area = image._read_at(start, size)
    if len(area) < size:
        raise ToolError(f"truncated EROFS xattr area for nid {inode['nid']}")
    shared_count = area[4]
    result: dict[str, bytes] = {}
    shared_ids = (
        struct.unpack_from(f"<{shared_count}I", area, 12)
        if shared_count
        else ()
    )
    for shared_id in shared_ids:
        shared = image._read_at(
            image.xattr_block * image.block_size + shared_id * 4, 4096
        )
        name, value, _ = _xattr_entry(shared, 0)
        result[name] = value
    pos = 12 + shared_count * 4
    while pos + 4 <= len(area):
        name, value, pos = _xattr_entry(area, pos)
        result[name] = value
    return result


def _collect_erofs_metadata(path: Path, log: Log) -> dict[str, dict]:
    metadata: dict[str, dict] = {}
    seen_dirs: set[int] = set()
    with ErofsImage(path) as image:
        stack: list[tuple[str, int]] = [("", image.root_nid)]
        while stack:
            rel, nid = stack.pop()
            inode = image.inode(nid)
            mode = inode["mode"]
            kind = _inode_kind(mode)
            uid, gid = _erofs_uid_gid(image, inode)
            metadata[rel] = {
                "kind": kind,
                "mode": mode,
                "uid": uid,
                "gid": gid,
                "nlink": _erofs_nlink(image, inode),
                "nid": nid,
                "xattrs": _erofs_xattrs(image, inode),
            }
            if kind != "dir":
                continue
            if nid in seen_dirs:
                continue
            seen_dirs.add(nid)
            for name, (child, _file_type) in image.list_directory(nid).items():
                if name in (".", ".."):
                    continue
                stack.append((f"{rel}/{name}" if rel else name, child))
    log(f"  read {len(metadata)} EROFS inodes")
    return metadata


def _pax_record(key: str, value: bytes) -> bytes:
    body = key.encode("utf-8") + b"=" + value + b"\n"
    length = len(body) + 3
    while True:
        prefix = f"{length} ".encode("ascii")
        if len(prefix) + len(body) == length:
            return prefix + body
        length = len(prefix) + len(body)


def _tar_header(
    name: str,
    mode: int,
    uid: int,
    gid: int,
    size: int,
    mtime: int,
    typeflag: bytes,
    linkname: str,
) -> bytes:
    data = bytearray(512)
    encoded_name = name.encode("utf-8")
    data[0:100] = encoded_name[:100].ljust(100, b"\0")
    data[100:108] = f"{mode & 0o7777:07o}\0".encode("ascii")
    data[108:116] = (
        f"{uid:07o}\0".encode("ascii") if uid <= 0o7777777 else b"0000000\0"
    )
    data[116:124] = (
        f"{gid:07o}\0".encode("ascii") if gid <= 0o7777777 else b"0000000\0"
    )
    data[124:136] = (
        f"{size:011o}\0".encode("ascii")
        if size <= 0o77777777777
        else b"00000000000\0"
    )
    data[136:148] = f"{mtime:011o}\0".encode("ascii")
    data[148:156] = b"        "
    data[156:157] = typeflag
    encoded_link = linkname.encode("utf-8")
    data[157 : 157 + min(len(encoded_link), 100)] = encoded_link[:100]
    data[257:263] = b"ustar\0"
    data[263:265] = b"00"
    checksum = sum(data)
    data[148:156] = f"{checksum:06o}\0 ".encode("ascii")
    return bytes(data)


def _write_tar_entry(
    stream,
    rel: str,
    source: Path | None,
    kind: str,
    mode: int,
    uid: int,
    gid: int,
    xattrs: dict[str, bytes],
    link_to: str | None = None,
) -> None:
    arc = "." if not rel else f"./{rel}"
    linkname = ""
    if kind == "symlink":
        if source is None:
            raise ToolError(f"symlink {rel} has no source")
        linkname = os.readlink(source)
        if any(ord(char) < 0x20 or char.isspace() for char in linkname):
            raise ToolError(
                f"{source}: symlink target contains whitespace or control "
                "characters, which debugfs/tar cannot represent safely"
            )
    if link_to is not None:
        linkname = "." if not link_to else f"./{link_to}"

    records: list[tuple[str, bytes]] = []
    if len(arc.encode("utf-8")) > 100:
        records.append(("path", arc.encode("utf-8")))
    if len(linkname.encode("utf-8")) > 100:
        records.append(("linkpath", linkname.encode("utf-8")))
    if uid > 0o7777777:
        records.append(("uid", str(uid).encode("ascii")))
    if gid > 0o7777777:
        records.append(("gid", str(gid).encode("ascii")))
    if kind == "file":
        size = 0 if link_to is not None else source.stat().st_size
        if size > 0o77777777777:
            records.append(("size", str(size).encode("ascii")))
    else:
        size = 0
    for key, value in sorted(xattrs.items()):
        records.append((f"SCHILY.xattr.{key}", value))

    if records:
        payload = b"".join(_pax_record(key, value) for key, value in records)
        stream.write(
            _tar_header(
                name="././@PaxHeader",
                mode=0,
                uid=0,
                gid=0,
                size=len(payload),
                mtime=0,
                typeflag=b"x",
                linkname="",
            )
        )
        stream.write(payload)
        stream.write(b"\0" * ((-len(payload)) % 512))

    typeflag = {
        "dir": b"5",
        "file": b"0",
        "symlink": b"2",
    }[kind]
    if link_to is not None:
        typeflag = b"1"
    stream.write(
        _tar_header(
            name=arc,
            mode=mode,
            uid=uid,
            gid=gid,
            size=size,
            mtime=0,
            typeflag=typeflag,
            linkname=linkname,
        )
    )
    if kind == "file" and link_to is None:
        if source is None:
            raise ToolError(f"file {rel} has no source")
        written = 0
        with source.open("rb") as handle:
            while chunk := handle.read(1024 * 1024):
                stream.write(chunk)
                written += len(chunk)
        if written != size:
            raise ToolError(f"{source}: size changed while reading")
        stream.write(b"\0" * ((-size) % 512))


def _walk_tree(root: Path) -> list[tuple[str, Path]]:
    entries: list[tuple[str, Path]] = [("", root)]

    def walk(directory: Path, prefix: str) -> None:
        with os.scandir(directory) as iterator:
            children = sorted(iterator, key=lambda item: item.name)
        for child in children:
            rel = f"{prefix}/{child.name}" if prefix else child.name
            entries.append((rel, Path(child.path)))
            if child.is_dir(follow_symlinks=False):
                walk(Path(child.path), rel)

    walk(root, "")
    return entries


def _nearest_label(
    rel: str,
    metadata: dict[str, dict],
    overridden: dict[str, dict],
) -> str | None:
    current = rel
    while current:
        parent = current.rsplit("/", 1)[0] if "/" in current else ""
        for source in (overridden.get(parent), metadata.get(parent)):
            if source:
                value = source.get("xattrs", {}).get("security.selinux")
                if value:
                    return value.decode("utf-8", "replace")
                if source.get("label"):
                    return source["label"]
        current = parent
    return None


def _context_path(partition: str, rel: str, system_as_root: bool) -> str:
    # In a system-as-root image the root already is the runtime /, so an image
    # path such as ``system/fonts`` is ``/system/fonts``.  In a classic system
    # image the root is mounted at /system and needs the usual prefix.
    if (
        system_as_root
        and partition == "system"
        and (rel == "system" or rel.startswith("system/"))
    ):
        return f"/{rel}"
    return f"{PARTITION_MOUNTS[partition]}/{rel}"


def _new_label(
    partition: str,
    rel: str,
    kind: str,
    metadata: dict[str, dict],
    overridden: dict[str, dict],
    resolver: ContextResolver | None,
) -> str:
    if resolver is not None:
        value = resolver.lookup(
            _context_path(partition, rel, resolver.system_as_root), kind
        )
        if value:
            return value
    value = _nearest_label(rel, metadata, overridden)
    if value:
        return value
    return DEFAULT_LABELS[partition]


def _override_xattrs(
    partition: str,
    rel: str,
    kind: str,
    metadata: dict[str, dict],
    overridden: dict[str, dict],
    resolver: ContextResolver | None,
    keep_existing: bool,
) -> dict[str, bytes]:
    original = metadata.get(rel)
    if keep_existing and original:
        xattrs = original.get("xattrs", {})
        if xattrs:
            return dict(xattrs)
    label = _new_label(partition, rel, kind, metadata, overridden, resolver)
    return {"security.selinux": label.encode("utf-8")}


def _remove_path(path: Path) -> bool:
    if path.is_symlink() or path.is_file():
        path.unlink()
        return True
    if path.is_dir():
        shutil.rmtree(path)
        return True
    return False


def _guard_erofs_path(
    partition: str,
    tree: Path,
    rel: str,
    *,
    include_final: bool = False,
) -> None:
    """Refuse paths that would traverse a symlinked directory.

    The extracted EROFS tree keeps symlinks as-is.  Following an absolute
    symlink such as ``/odm/etc`` with pathlib would escape the tree, so only
    plain directory components are allowed.  A symlink in the final position
    is still fine when the caller replaces or removes that entry itself.
    """
    parts = [part for part in rel.split("/") if part not in ("", ".")]
    limit = len(parts) if include_final else len(parts) - 1
    current = tree
    for index, part in enumerate(parts[:limit]):
        current = current / part
        if current.is_symlink():
            shown = "/".join(parts[: index + 1])
            where = (
                f"passes through the symlinked directory /{shown}"
                if index < len(parts) - 1
                else f"is the symlinked directory /{shown}"
            )
            raise ToolError(
                f"{partition}: /{rel} {where} in the EROFS tree; "
                "overrides cannot follow it"
            )


def _apply_erofs_dir(
    partition: str,
    node: DirNode,
    tree: Path,
    metadata: dict[str, dict],
    overridden: dict[str, dict],
    resolver: ContextResolver | None,
    stats: dict[str, int],
    *,
    is_root: bool = False,
) -> None:
    target = tree if is_root else tree / node.rel
    replaced = node.marker == "replace"
    if replaced:
        stats["replaced"] += 1
    if not is_root:
        _guard_erofs_path(partition, tree, node.rel, include_final=True)
        if replaced:
            _remove_path(target)
        elif target.exists() and not target.is_dir():
            _remove_path(target)
        target.mkdir(parents=True, exist_ok=True)
        if replaced or node.rel not in metadata:
            overridden[node.rel] = {
                "kind": "dir",
                "mode": stat.S_IFDIR | 0o755,
                "uid": 0,
                "gid": 0,
                "xattrs": _override_xattrs(
                    partition,
                    node.rel,
                    "dir",
                    metadata,
                    overridden,
                    resolver,
                    keep_existing=node.rel in metadata,
                ),
            }
    for child in node.children.values():
        if isinstance(child, DirNode):
            _apply_erofs_dir(
                partition,
                child,
                tree,
                metadata,
                overridden,
                resolver,
                stats,
            )
            continue
        child_target = tree / child.rel
        _guard_erofs_path(partition, tree, child.rel)
        if child_target.exists() or child_target.is_symlink():
            _remove_path(child_target)
        child_target.parent.mkdir(parents=True, exist_ok=True)
        executable = bool(child.mode & 0o111)
        if child.kind == "symlink":
            os.symlink(os.readlink(child.source), child_target)
        else:
            shutil.copyfile(child.source, child_target)
            child_target.chmod(0o755 if executable else 0o644)
        overridden[child.rel] = {
            "kind": child.kind,
            "mode": (
                stat.S_IFLNK | 0o777
                if child.kind == "symlink"
                else stat.S_IFREG | (0o755 if executable else 0o644)
            ),
            "uid": 0,
            "gid": 0,
            "xattrs": _override_xattrs(
                partition,
                child.rel,
                child.kind,
                metadata,
                overridden,
                resolver,
                keep_existing=child.kind in ("file", "symlink"),
            ),
            "link_to": child.link_to,
        }


def _collect_tar_links(
    entries: list[tuple[str, Path]],
    metadata: dict[str, dict],
    overridden: dict[str, dict],
) -> dict[str, str]:
    present = {rel for rel, _path in entries}
    links: dict[str, str] = {}
    groups: dict[int, list[str]] = {}
    for rel in present:
        info = metadata.get(rel)
        if (
            info
            and info["kind"] == "file"
            and info.get("nlink", 1) > 1
            and rel not in overridden
        ):
            groups.setdefault(info["nid"], []).append(rel)
    for paths in groups.values():
        if len(paths) < 2:
            continue
        paths.sort()
        first = paths[0]
        for other in paths[1:]:
            links[other] = first
    for rel, info in overridden.items():
        target = info.get("link_to")
        if target is not None and target in present:
            links[rel] = target
    return links


def _write_tar(
    partition: str,
    tree: Path,
    output: Path,
    metadata: dict[str, dict],
    overridden: dict[str, dict],
    resolver: ContextResolver | None,
) -> None:
    entries = _walk_tree(tree)
    links = _collect_tar_links(entries, metadata, overridden)
    with output.open("wb") as stream:
        for rel, path in entries:
            if rel in links:
                info = metadata.get(rel) or overridden.get(rel) or {}
                _write_tar_entry(
                    stream,
                    rel,
                    None,
                    "file",
                    info.get("mode", stat.S_IFREG | 0o644),
                    info.get("uid", 0),
                    info.get("gid", 0),
                    {},
                    link_to=links[rel],
                )
                continue
            info = overridden.get(rel) or metadata.get(rel)
            lstat = path.lstat()
            kind = _inode_kind(lstat.st_mode)
            if info is None:
                if kind == "dir":
                    info = {
                        "kind": "dir",
                        "mode": stat.S_IFDIR | 0o755,
                        "uid": 0,
                        "gid": 0,
                        "xattrs": {
                            "security.selinux": _new_label(
                                partition,
                                rel,
                                "dir",
                                metadata,
                                overridden,
                                resolver,
                            ).encode("utf-8")
                        },
                    }
                elif kind == "symlink":
                    info = {
                        "kind": "symlink",
                        "mode": stat.S_IFLNK | 0o777,
                        "uid": 0,
                        "gid": 0,
                        "xattrs": {
                            "security.selinux": _new_label(
                                partition,
                                rel,
                                "symlink",
                                metadata,
                                overridden,
                                resolver,
                            ).encode("utf-8")
                        },
                    }
                else:
                    raise ToolError(f"{path}: missing override metadata")
            if kind == "special":
                raise ToolError(
                    f"{path}: special files are not supported in EROFS overrides"
                )
            _write_tar_entry(
                stream,
                rel,
                path if kind != "dir" else None,
                kind,
                info["mode"],
                info["uid"],
                info["gid"],
                info.get("xattrs", {}),
                link_to=None,
            )
        stream.write(b"\0" * 1024)


def _erofs_mkfs_flags(image: Path) -> list[str]:
    with ErofsImage(image) as erofs:
        block_size = erofs.block_size
        incompat = erofs.feature_incompat
    flags = ["mkfs.erofs", f"-b{block_size}"]
    if incompat & 0x1 or incompat & 0x2:
        flags.append("-zlz4hc,level=9")
        flags.append("-C65536" if incompat & 0x2 else "-C4096")
    return flags


def _verify_erofs_output(
    image: Path,
    overridden: dict[str, dict],
    tree: Path,
    resolver: ContextResolver | None,
    partition: str,
    log: Log,
) -> None:
    checks = 0
    with ErofsImage(image) as erofs:
        for rel, info in sorted(overridden.items()):
            try:
                nid = erofs.find(f"/{rel}")
            except KeyError:
                raise ToolError(f"rebuilt EROFS image is missing /{rel}")
            inode = erofs.inode(nid)
            if inode["mode"] != info["mode"]:
                raise ToolError(
                    f"rebuilt EROFS /{rel} mode is {oct(inode['mode'])}, "
                    f"expected {oct(info['mode'])}"
                )
            uid, gid = _erofs_uid_gid(erofs, inode)
            if (uid, gid) != (info["uid"], info["gid"]):
                raise ToolError(f"rebuilt EROFS /{rel} ownership mismatch")
            xattrs = _erofs_xattrs(erofs, inode)
            expected_label = info.get("xattrs", {}).get("security.selinux")
            actual_label = xattrs.get("security.selinux")
            if expected_label is not None and actual_label != expected_label:
                raise ToolError(
                    f"rebuilt EROFS /{rel} SELinux label is "
                    f"{actual_label!r}, expected {expected_label!r}"
                )
            if info["kind"] == "dir":
                continue
            if info["kind"] == "symlink":
                if not stat.S_ISLNK(inode["mode"]):
                    raise ToolError(f"rebuilt EROFS /{rel} is not a symlink")
                checks += 1
                continue
            if inode["size"] != (tree / rel).stat().st_size:
                raise ToolError(
                    f"rebuilt EROFS /{rel} has size {inode['size']}, "
                    f"expected {(tree / rel).stat().st_size}"
                )
            expected = _sha256(tree / rel)
            data = _read_erofs_file(image, rel)
            if data is None:
                raise ToolError(f"cannot read back rebuilt EROFS /{rel}")
            if hashlib.sha256(data).hexdigest() != expected:
                raise ToolError(f"rebuilt EROFS /{rel} content mismatch")
            checks += 1
    log(f"  verified {checks} rebuilt EROFS files")


def _apply_erofs(
    partition: str,
    path: Path,
    plan: OverridePlan,
    sizes: dict[str, int] | None,
    work: Path,
    resolver: ContextResolver | None,
    log: Log,
    *,
    grow: bool = True,
    shrink: bool = False,
    device_size: int | None = None,
) -> dict:
    log(f"  {partition}: reading EROFS metadata")
    metadata = _collect_erofs_metadata(path, log)
    if shutil.which("fsck.erofs") is None or shutil.which("mkfs.erofs") is None:
        raise ToolError("fsck.erofs and mkfs.erofs are required for EROFS overrides")
    if _has_footer(path):
        _run(
            ["avbtool", "erase_footer", "--image", str(path)],
            what=f"avbtool erase_footer {partition}",
        )
    tree = work / f"overrides-{partition}.tree"
    tar_path = work / f"overrides-{partition}.tar"
    new_path = work / f"overrides-{partition}.img"
    for stale in (tree, tar_path, new_path):
        if stale.is_dir():
            shutil.rmtree(stale)
        elif stale.exists():
            stale.unlink()
    _run(
        [
            "fsck.erofs",
            f"--extract={tree}",
            "--preserve-perms",
            "--no-preserve-owner",
            str(path),
        ],
        what=f"fsck.erofs extract {partition}",
    )
    removed = 0
    for rel in sorted(plan.removals.get(partition, ()), key=len, reverse=True):
        _guard_erofs_path(partition, tree, rel)
        target = tree / rel
        if _remove_path(target):
            removed += 1
    stats = {"removed": removed, "replaced": 0}
    overridden: dict[str, dict] = {}
    node = plan.partitions.get(partition)
    if node is not None:
        _apply_erofs_dir(
            partition,
            node,
            tree,
            metadata,
            overridden,
            resolver,
            stats,
            is_root=True,
        )
    _write_tar(partition, tree, tar_path, metadata, overridden, resolver)
    flags = _erofs_mkfs_flags(path)
    _run(
        [*flags, "--tar=f", str(new_path), str(tar_path)],
        what=f"mkfs.erofs {partition}",
    )
    _run(["fsck.erofs", "-p", str(new_path)], what=f"fsck.erofs -p {partition}")
    _verify_erofs_output(new_path, overridden, tree, resolver, partition, log)
    new_size = new_path.stat().st_size
    grown = None
    shrunk = None
    if sizes and partition in sizes:
        required = _min_avb_partition_size(new_size)
        old_size = sizes[partition]
        if required > old_size:
            if not grow:
                raise ToolError(
                    f"rebuilt {partition} needs {required} bytes, larger than "
                    f"the {old_size}-byte partition; rerun without "
                    "--no-grow-overrides or reduce the override payload"
                )
            limit = (
                _partition_limit(partition, sizes, device_size)
                if device_size
                else 0
            )
            if not device_size or required > limit:
                raise ToolError(
                    f"rebuilt {partition} needs {required} bytes, but super "
                    f"only allows {limit}; enlarge --device-size or reduce the "
                    "override payload"
                )
            sizes[partition] = required
            grown = {
                "partition": partition,
                "from": old_size,
                "to": required,
                "fs": new_size,
            }
            log(
                f"  {partition}: partition grown {fmt_size(old_size)} -> "
                f"{fmt_size(required)} for the rebuilt EROFS image"
            )
        elif shrink and required < old_size:
            sizes[partition] = required
            shrunk = {
                "partition": partition,
                "from": old_size,
                "to": required,
                "fs": new_size,
            }
            log(
                f"  {partition}: partition shrunk {fmt_size(old_size)} -> "
                f"{fmt_size(required)} for the rebuilt EROFS image"
            )
    new_path.replace(path)
    shutil.rmtree(tree, ignore_errors=True)
    tar_path.unlink(missing_ok=True)
    report = {
        "files": sum(1 for item in overridden.values() if item["kind"] == "file"),
        "dirs": sum(1 for item in overridden.values() if item["kind"] == "dir"),
        "symlinks": sum(
            1 for item in overridden.values() if item["kind"] == "symlink"
        ),
        "removed": removed,
        "replaced": stats["replaced"],
        "rebuilt_size": new_size,
        "fs": "erofs",
    }
    if grown:
        report["grown"] = grown
    if shrunk:
        report["shrunk"] = shrunk
    return report


def _has_footer(path: Path) -> bool:
    try:
        with path.open("rb") as stream:
            stream.seek(-64, 2)
            return stream.read(4) == b"AVBf"
    except OSError:
        return False


# ---------------------------------------------------------------------------
# ext4 implementation


_LS_RE = re.compile(
    r"^\s*(\d+)\s+([0-7]+)\s+\(\d+\)\s+(\d+)\s+(\d+)\s+(\d+)\s+"
    r"\S+\s+\S+\s+(.*)$"
)


def _dq(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


@dataclass
class _Ext4Entry:
    kind: str
    mode: int
    uid: int
    gid: int


class _Ext4Target:
    def __init__(
        self,
        path: Path,
        log: Log,
        tmpdir: Path | None = None,
    ) -> None:
        self.path = path
        self.log = log
        self.tmpdir = tmpdir or path.parent
        self.listings: dict[str, dict[str, _Ext4Entry]] = {}
        self.removed: set[str] = set()
        self.created_dirs: set[str] = set()
        self.created_files: dict[str, _Ext4Entry] = {}
        self.labels: dict[str, str] = {}
        self.links: dict[str, str] = {}

    def _debugfs(self, command: str) -> bytes:
        result = subprocess.run(
            ["debugfs", "-R", command, str(self.path)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        if result.returncode != 0:
            detail = (result.stderr or result.stdout).decode("utf-8", "replace")
            raise ToolError(f"debugfs {command} failed: {detail[-1500:]}")
        return result.stdout

    def list_dir(self, rel: str) -> dict[str, _Ext4Entry]:
        if rel in self.created_dirs:
            return {}
        if rel in self.removed:
            return {}
        if rel in self.listings:
            return self.listings[rel]
        path = "/" if not rel else f"/{rel}"
        output = self._debugfs(f"ls -l {_dq(path)}").decode("utf-8", "replace")
        entries: dict[str, _Ext4Entry] = {}
        for line in output.splitlines():
            match = _LS_RE.match(line)
            if not match:
                continue
            mode = int(match.group(2), 8)
            name = match.group(6)
            if name in (".", ".."):
                continue
            if stat.S_ISDIR(mode):
                kind = "dir"
            elif stat.S_ISLNK(mode):
                kind = "symlink"
            elif stat.S_ISREG(mode):
                kind = "file"
            else:
                kind = "special"
            entries[name] = _Ext4Entry(
                kind=kind,
                mode=mode,
                uid=int(match.group(3)),
                gid=int(match.group(4)),
            )
        self.listings[rel] = entries
        return entries

    def _is_removed(self, rel: str) -> bool:
        current = rel
        while current:
            if current in self.removed:
                return True
            current = current.rpartition("/")[0]
        return False

    def _entry_at(self, rel: str) -> _Ext4Entry | None:
        if not rel:
            return _Ext4Entry("dir", stat.S_IFDIR | 0o755, 0, 0)
        if rel in self.created_files:
            return self.created_files[rel]
        if rel in self.created_dirs:
            return _Ext4Entry("dir", stat.S_IFDIR | 0o755, 0, 0)
        if self._is_removed(rel):
            return None
        parent, _, name = rel.rpartition("/")
        return self.list_dir(parent).get(name)

    def readlink(self, rel: str) -> str:
        if rel in self.links:
            return self.links[rel]
        output = self._debugfs(f"stat {_dq('/' + rel)}").decode("utf-8", "replace")
        match = re.search(r'Fast link dest: "(.*)"', output)
        if match:
            target = match.group(1)
        else:
            handle, name = tempfile.mkstemp(
                prefix="overrides-link-",
                dir=self.tmpdir,
            )
            os.close(handle)
            dump_path = Path(name)
            try:
                result = subprocess.run(
                    [
                        "debugfs",
                        "-R",
                        f"dump {_dq('/' + rel)} {_dq(str(dump_path))}",
                        str(self.path),
                    ],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                )
                if result.returncode != 0 or not dump_path.is_file():
                    detail = (result.stderr or result.stdout).decode(
                        "utf-8", "replace"
                    )
                    raise ToolError(
                        f"cannot read ext4 symlink /{rel}: {detail[-1500:]}"
                    )
                target = dump_path.read_bytes().decode("utf-8", "surrogateescape")
            finally:
                dump_path.unlink(missing_ok=True)
        self.links[rel] = target
        return target

    def resolve(
        self,
        rel: str,
        *,
        follow_final: bool = False,
        _depth: int = 0,
    ) -> str:
        """Return the canonical path, following symlinks inside the image.

        Intermediate symlinks are always followed.  The final component is
        only followed when ``follow_final`` is true, so callers that replace
        or remove a named entry keep normal filesystem semantics.
        """
        if _depth > 32:
            raise ToolError(f"symbolic link loop while resolving ext4 /{rel}")
        parts = [part for part in rel.split("/") if part not in ("", ".")]
        resolved: list[str] = []
        index = 0
        while index < len(parts):
            part = parts[index]
            if part == "..":
                if resolved:
                    resolved.pop()
                index += 1
                continue
            candidate = "/".join(resolved + [part])
            is_final = index == len(parts) - 1
            entry = self._entry_at(candidate)
            if (
                entry is not None
                and entry.kind == "symlink"
                and (follow_final or not is_final)
            ):
                target = self.readlink(candidate)
                rest = parts[index + 1 :]
                target_parts = [
                    item for item in target.split("/") if item not in ("", ".")
                ]
                base = [] if target.startswith("/") else resolved
                combined = "/".join(base + target_parts + rest)
                return self.resolve(
                    combined,
                    follow_final=follow_final,
                    _depth=_depth + 1,
                )
            resolved.append(part)
            index += 1
        return "/".join(resolved)

    def lookup(
        self,
        rel: str,
        *,
        follow_final: bool = False,
    ) -> _Ext4Entry | None:
        if not rel:
            return _Ext4Entry("dir", stat.S_IFDIR | 0o755, 0, 0)
        return self._entry_at(self.resolve(rel, follow_final=follow_final))

    def label(self, rel: str) -> bytes | None:
        rel = self.resolve(rel)
        path = "/" if not rel else f"/{rel}"
        result = subprocess.run(
            ["debugfs", "-R", f"ea_get {_dq(path)} security.selinux", str(self.path)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        match = re.search(rb'security\.selinux \(\d+\) = "(.*)"', result.stdout)
        if not match:
            return None
        raw = match.group(1)
        raw = re.sub(
            rb"\\([0-7]{3})",
            lambda item: bytes([int(item.group(1), 8)]),
            raw,
        )
        return raw.rstrip(b"\0")

    def remove_tree(self, rel: str, commands: list[str]) -> None:
        rel = self.resolve(rel)
        if self._is_removed(rel):
            return
        entry = self._entry_at(rel)
        if entry is None:
            return
        if entry.kind == "dir":
            for name in sorted(self.list_dir(rel)):
                self.remove_tree(f"{rel}/{name}", commands)
            commands.append(f"rmdir {_dq('/' + rel)}")
        else:
            commands.append(f"rm {_dq('/' + rel)}")
        self.removed.add(rel)
        self.created_files.pop(rel, None)
        self.created_dirs.discard(rel)

    def mkdir(self, rel: str, commands: list[str]) -> None:
        rel = self.resolve(rel)
        commands.append(f"mkdir {_dq('/' + rel)}")
        self.created_dirs.add(rel)

    def write(self, rel: str, staged: str, commands: list[str]) -> None:
        rel = self.resolve(rel)
        commands.append(f"write {_dq(staged)} {_dq('/' + rel)}")
        self.created_files[rel] = _Ext4Entry("file", stat.S_IFREG | 0o644, 0, 0)

    def symlink(self, rel: str, target: str, commands: list[str]) -> None:
        rel = self.resolve(rel)
        commands.append(f"symlink {_dq('/' + rel)} {_dq(target)}")
        self.created_files[rel] = _Ext4Entry("symlink", stat.S_IFLNK | 0o777, 0, 0)

    def hardlink(self, first: str, rel: str, commands: list[str]) -> None:
        first = self.resolve(first)
        rel = self.resolve(rel)
        commands.append(f"ln {_dq('/' + first)} {_dq('/' + rel)}")
        self.created_files[rel] = _Ext4Entry("file", stat.S_IFREG | 0o644, 0, 0)

    def inode_field(self, rel: str, field: str, value: str, commands: list[str]) -> None:
        rel = self.resolve(rel)
        commands.append(f"sif {_dq('/' + rel)} {field} {value}")

    def xattr(self, rel: str, name: str, value: str, commands: list[str]) -> None:
        rel = self.resolve(rel)
        commands.append(f"ea_set {_dq('/' + rel)} {name} {_dq(value)}")

    def stat(self, rel: str) -> dict:
        rel = self.resolve(rel)
        output = self._debugfs(f"stat {_dq('/' + rel)}").decode("utf-8", "replace")
        mode_match = re.search(r"Mode:\s+([0-7]+)", output)
        user_match = re.search(r"User:\s+(\d+)", output)
        group_match = re.search(r"Group:\s+(\d+)", output)
        size_match = re.search(r"Size:\s+(\d+)", output)
        links_match = re.search(r"Links:\s+(\d+)", output)
        if not (mode_match and user_match and group_match):
            raise ToolError(f"cannot parse debugfs stat /{rel}")
        file_type = 0
        if "Type: directory" in output:
            file_type = stat.S_IFDIR
        elif "Type: regular" in output:
            file_type = stat.S_IFREG
        elif "Type: symlink" in output:
            file_type = stat.S_IFLNK
        return {
            "mode": file_type | int(mode_match.group(1), 8),
            "uid": int(user_match.group(1)),
            "gid": int(group_match.group(1)),
            "size": int(size_match.group(1)) if size_match else 0,
            "links": int(links_match.group(1)) if links_match else 0,
        }


def _ext4_label(
    target: _Ext4Target,
    partition: str,
    rel: str,
    resolved_rel: str,
    kind: str,
    resolver: ContextResolver | None,
) -> str:
    if resolver is not None:
        value = resolver.lookup(
            _context_path(partition, rel, resolver.system_as_root), kind
        )
        if value:
            return value
    current = resolved_rel.rpartition("/")[0]
    while True:
        if current in target.labels:
            return target.labels[current]
        value = target.label(current)
        if value:
            return value.decode("utf-8", "replace")
        if not current:
            break
        current = current.rpartition("/")[0]
    return DEFAULT_LABELS[partition]


def _apply_ext4_dir(
    partition: str,
    node: DirNode,
    target: _Ext4Target,
    commands: list[str],
    staged: dict[Path, str],
    staging: Path,
    resolver: ContextResolver | None,
    stats: dict[str, int],
    *,
    is_root: bool = False,
) -> dict[str, dict]:
    overridden: dict[str, dict] = {}
    if not is_root:
        resolved = target.resolve(node.rel, follow_final=True)
        entry = target.lookup(resolved)
        existing_label = target.label(resolved) if entry is not None else None
        replaced = node.marker == "replace"
        if replaced:
            stats["replaced"] += 1
            target.remove_tree(resolved, commands)
            entry = None
        elif entry is not None and entry.kind != "dir":
            target.remove_tree(resolved, commands)
            entry = None
        if entry is None:
            target.mkdir(resolved, commands)
            target.inode_field(resolved, "mode", "040755", commands)
            target.inode_field(resolved, "uid", "0", commands)
            target.inode_field(resolved, "gid", "0", commands)
            label = (
                existing_label.decode("utf-8", "replace")
                if existing_label
                else _ext4_label(
                    target, partition, node.rel, resolved, "dir", resolver
                )
            )
            target.labels[resolved] = label
            overridden[node.rel] = {
                "kind": "dir",
                "mode": stat.S_IFDIR | 0o755,
                "uid": 0,
                "gid": 0,
                "xattrs": {},
                "label": label,
                "source": None,
            }
    for child in node.children.values():
        if isinstance(child, DirNode):
            overridden.update(
                _apply_ext4_dir(
                    partition,
                    child,
                    target,
                    commands,
                    staged,
                    staging,
                    resolver,
                    stats,
                )
            )
            continue
        resolved = target.resolve(child.rel)
        entry = target.lookup(child.rel)
        existing_label = target.label(child.rel) if entry is not None else None
        if entry is not None:
            target.remove_tree(child.rel, commands)
        if child.link_to is not None:
            target.hardlink(child.link_to, child.rel, commands)
            overridden[child.rel] = {
                "kind": "file",
                "mode": stat.S_IFREG | (0o755 if child.mode & 0o111 else 0o644),
                "uid": 0,
                "gid": 0,
                "xattrs": {},
                "link_to": child.link_to,
                "source": child.source,
            }
            continue
        if child.source not in staged:
            staged[child.source] = f"src{len(staged):06d}"
            link = staging / staged[child.source]
            try:
                link.symlink_to(child.source.resolve())
            except OSError:
                shutil.copyfile(child.source, link)
        if child.kind == "symlink":
            target.symlink(child.rel, os.readlink(child.source), commands)
            mode = stat.S_IFLNK | 0o777
            kind = "symlink"
        else:
            target.write(child.rel, staged[child.source], commands)
            mode = stat.S_IFREG | (0o755 if child.mode & 0o111 else 0o644)
            kind = "file"
        target.inode_field(child.rel, "mode", f"{mode:07o}", commands)
        target.inode_field(child.rel, "uid", "0", commands)
        target.inode_field(child.rel, "gid", "0", commands)
        label = (
            existing_label.decode("utf-8", "replace")
            if existing_label
            else _ext4_label(
                target, partition, child.rel, resolved, kind, resolver
            )
        )
        target.labels[resolved] = label
        overridden[child.rel] = {
            "kind": kind,
            "mode": mode,
            "uid": 0,
            "gid": 0,
            "xattrs": {},
            "label": label,
            "source": child.source,
        }
    return overridden


def _apply_ext4(
    partition: str,
    path: Path,
    plan: OverridePlan,
    sizes: dict[str, int] | None,
    work: Path,
    resolver: ContextResolver | None,
    log: Log,
    *,
    shrink: bool = False,
) -> dict:
    if shutil.which("debugfs") is None or shutil.which("e2fsck") is None:
        raise ToolError("debugfs and e2fsck are required for ext4 overrides")
    staging = work / f"overrides-{partition}.stage"
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    target = _Ext4Target(path, log, staging)
    commands: list[str] = []
    stats = {"removed": 0, "replaced": 0}
    removed = 0
    for rel in sorted(plan.removals.get(partition, ()), key=len, reverse=True):
        before = len(commands)
        target.remove_tree(rel, commands)
        if len(commands) != before:
            removed += 1
    stats["removed"] = removed
    node = plan.partitions.get(partition)
    overridden: dict[str, dict] = {}
    if node is not None:
        overridden = _apply_ext4_dir(
            partition,
            node,
            target,
            commands,
            {},
            staging,
            resolver,
            stats,
            is_root=True,
        )
    if commands:
        for rel, info in overridden.items():
            if info.get("link_to") is not None:
                continue
            label = info.get("label")
            if not label:
                raise ToolError(f"no SELinux label resolved for ext4 /{rel}")
            target.xattr(rel, "security.selinux", label, commands)
        command_file = work / f"overrides-{partition}.debugfs"
        command_file.write_text("\n".join(commands) + "\n", encoding="utf-8")
        result = subprocess.run(
            ["debugfs", "-w", "-f", str(command_file), str(path)],
            cwd=str(staging),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        output = (result.stdout + result.stderr).decode("utf-8", "replace")
        if result.returncode != 0:
            raise ToolError(f"debugfs update {partition} failed: {output[-2000:]}")
        lowered = output.lower()
        for marker in (
            "file not found",
            "no such file",
            "file exists",
            "not a directory",
            "usage:",
            "operation not permitted",
            "read-only",
        ):
            if marker in lowered:
                raise ToolError(
                    f"debugfs update {partition} reported {marker!r}: "
                    f"{output[-2000:]}"
                )
        command_file.unlink(missing_ok=True)
    else:
        log(f"  {partition}: no ext4 changes needed")

    first = subprocess.run(
        ["e2fsck", "-fy", str(path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if first.returncode not in (0, 1, 2):
        detail = (first.stderr or first.stdout).decode("utf-8", "replace")
        raise ToolError(f"e2fsck -fy {partition} failed: {detail[-2000:]}")
    second = subprocess.run(
        ["e2fsck", "-fn", str(path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if second.returncode != 0:
        detail = (second.stderr or second.stdout).decode("utf-8", "replace")
        raise ToolError(f"e2fsck -fn {partition} failed: {detail[-2000:]}")

    _verify_ext4_output(path, overridden, staging, resolver, partition, log)
    shrunk = None
    rebuilt_size = None
    if shrink and sizes and partition in sizes:
        if command_missing("resize2fs"):
            log(
                f"  {partition}: resize2fs not found; keeping the original "
                "partition size after cleanup"
            )
        else:
            if _has_footer(path):
                _run(
                    ["avbtool", "erase_footer", "--image", str(path)],
                    what=f"avbtool erase_footer {partition}",
                )
            _run(
                ["resize2fs", "-M", str(path)],
                what=f"resize2fs -M {partition}",
            )
            fs_size = _ext4_block_count(path) * BLOCK
            if fs_size > 0:
                _truncate_file(path, fs_size)
                rebuilt_size = fs_size
                check = subprocess.run(
                    ["e2fsck", "-fn", str(path)],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                )
                if check.returncode != 0:
                    detail = (check.stderr or check.stdout).decode(
                        "utf-8", "replace"
                    )
                    raise ToolError(
                        f"e2fsck -fn {partition} failed after shrink: "
                        f"{detail[-2000:]}"
                    )
                required = _min_avb_partition_size(fs_size)
                if required < sizes[partition]:
                    old_size = sizes[partition]
                    sizes[partition] = required
                    shrunk = {
                        "partition": partition,
                        "from": old_size,
                        "to": required,
                        "fs": fs_size,
                    }
                    log(
                        f"  {partition}: partition shrunk {fmt_size(old_size)} -> "
                        f"{fmt_size(required)} after cleanup"
                    )
    shutil.rmtree(staging, ignore_errors=True)
    report = {
        "files": sum(1 for item in overridden.values() if item["kind"] == "file"),
        "dirs": sum(1 for item in overridden.values() if item["kind"] == "dir"),
        "symlinks": sum(
            1 for item in overridden.values() if item["kind"] == "symlink"
        ),
        "removed": removed,
        "replaced": stats["replaced"],
        "fs": "ext4",
    }
    if rebuilt_size is not None:
        report["rebuilt_size"] = rebuilt_size
    if shrunk:
        report["shrunk"] = shrunk
    return report


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _verify_ext4_output(
    path: Path,
    overridden: dict[str, dict],
    staging: Path,
    resolver: ContextResolver | None,
    partition: str,
    log: Log,
) -> None:
    target = _Ext4Target(path, log, staging)
    checks = 0
    for rel, info in sorted(overridden.items()):
        if info.get("link_to") is not None:
            continue
        stat_info = target.stat(rel)
        if stat_info["mode"] != info["mode"]:
            raise ToolError(
                f"ext4 /{rel} mode is {oct(stat_info['mode'])}, "
                f"expected {oct(info['mode'])}"
            )
        if stat_info["uid"] != info["uid"] or stat_info["gid"] != info["gid"]:
            raise ToolError(f"ext4 /{rel} ownership mismatch")
        label = target.label(rel)
        if not label:
            raise ToolError(f"ext4 /{rel} has no SELinux label")
        expected_label = info.get("label")
        if expected_label and label.decode("utf-8", "replace") != expected_label:
            raise ToolError(
                f"ext4 /{rel} SELinux label is {label!r}, "
                f"expected {expected_label!r}"
            )
        if info["kind"] == "file":
            source = info.get("source")
            if source is None:
                raise ToolError(f"ext4 /{rel} has no source for hash verification")
            dump_path = staging / f"verify{checks:06d}"
            result = subprocess.run(
                [
                    "debugfs",
                    "-R",
                    f"dump {_dq('/' + rel)} {_dq(dump_path.name)}",
                    str(path),
                ],
                cwd=str(staging),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            if result.returncode != 0 or not dump_path.is_file():
                raise ToolError(f"cannot dump ext4 /{rel} for verification")
            if _sha256(dump_path) != _sha256(source):
                raise ToolError(f"ext4 /{rel} content mismatch")
            dump_path.unlink(missing_ok=True)
        checks += 1
    log(f"  verified {checks} ext4 entries")


# ---------------------------------------------------------------------------
# System-as-root path mapping


@dataclass
class OverrideLayout:
    """How the logical partitions are exposed by this system image."""

    system_as_root: bool = False
    redirects: dict[str, str] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)


def _root_entries(
    path: Path,
    work: Path,
    log: Log,
) -> dict[str, tuple[str, str | None]]:
    """Return ``name -> (kind, symlink_target)`` for the image root."""

    filesystem = _image_fs(path)
    if filesystem == "ext4":
        target = _Ext4Target(path, log, work)
        entries: dict[str, tuple[str, str | None]] = {}
        for name, entry in target.list_dir("").items():
            link = target.readlink(name) if entry.kind == "symlink" else None
            entries[name] = (entry.kind, link)
        return entries
    if filesystem == "erofs":
        entries = {}
        with ErofsImage(path) as image:
            for name, (nid, _file_type) in image.list_directory(
                image.root_nid
            ).items():
                if name in (".", ".."):
                    continue
                inode = image.inode(nid)
                kind = _inode_kind(inode["mode"])
                link = (
                    image.read_data(inode).decode("utf-8", "replace")
                    if kind == "symlink"
                    else None
                )
                entries[name] = (kind, link)
        return entries
    raise ToolError(
        f"unsupported filesystem for layout detection: {filesystem or 'unknown'}"
    )


def _image_has(path: Path, rel: str, work: Path, log: Log) -> bool:
    filesystem = _image_fs(path)
    if filesystem == "ext4":
        target = _Ext4Target(path, log, work)
        return target.lookup(rel) is not None
    if filesystem == "erofs":
        with ErofsImage(path) as image:
            try:
                image.find(f"/{rel}")
            except KeyError:
                return False
            return True
    return False


def _image_entry_kind(
    path: Path,
    rel: str,
    work: Path,
    log: Log,
) -> str | None:
    """Return the kind of *rel* without following its final symlink."""

    parent, _, name = rel.rpartition("/")
    if not name:
        return None
    filesystem = _image_fs(path)
    if filesystem == "ext4":
        target = _Ext4Target(path, log, work)
        entry = target.list_dir(parent).get(name)
        return entry.kind if entry else None
    if filesystem == "erofs":
        with ErofsImage(path) as image:
            try:
                nid = image.find(f"/{parent}") if parent else image.root_nid
            except KeyError:
                return None
            entry = image.list_directory(nid).get(name)
            if entry is None:
                return None
            return _inode_kind(image.inode(entry[0])["mode"])
    return None


def _link_destination(target: str) -> str:
    import posixpath

    if target.startswith("/"):
        return posixpath.normpath(target)
    return posixpath.normpath(posixpath.join("/", target))


def detect_gsi_skipped_partitions(
    system: Path,
    log: Log,
    *,
    quiet: bool = False,
) -> set[str]:
    """Partitions the GSI's ``skip_mount.cfg`` tells first-stage init to skip.

    AOSP reads ``/system_ext/etc/init/config/skip_mount.cfg`` after switching
    root to the GSI ``system`` partition and removes every fstab entry whose
    mount point matches one of the glob patterns.  A matching logical
    partition is therefore never mounted at runtime.
    """

    filesystem = _image_fs(system)
    if filesystem == "ext4":
        if shutil.which("debugfs") is None:
            log("  GSI skip_mount.cfg: skipped (debugfs not found)")
            return set()
        reader = _read_ext4_file
    elif filesystem == "erofs":
        if shutil.which("dump.erofs") is None:
            log("  GSI skip_mount.cfg: skipped (dump.erofs not found)")
            return set()
        reader = _read_erofs_file
    else:
        return set()

    text: str | None = None
    config = ""
    for rel in SKIP_MOUNT_CONFIGS:
        data = reader(system, rel)
        if data is not None:
            text = data.decode("utf-8", "replace")
            config = "/" + rel
            break
    if text is None:
        if not quiet:
            log("  GSI skip_mount.cfg: not found; keeping all OTA partitions")
        return set()

    patterns = [
        line.strip()
        for line in text.splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    skipped = {
        name
        for name in GSI_LOGICAL_PARTITIONS
        if name != "system"
        and any(fnmatch.fnmatchcase(f"/{name}", pattern) for pattern in patterns)
    }
    if not quiet:
        if skipped:
            log(
                f"  GSI skip_mount.cfg ({config}): "
                + ", ".join("/" + name for name in sorted(skipped))
            )
        else:
            log(
                f"  GSI skip_mount.cfg ({config}): no matching logical partitions"
            )
    return skipped


def detect_layout(
    raw_parts: dict[str, Path],
    work: Path,
    log: Log,
) -> OverrideLayout:
    """Detect system-as-root and partitions that are redirected into it."""

    system = raw_parts.get("system")
    layout = OverrideLayout()
    if system is None or not system.is_file():
        return layout

    filesystem = _image_fs(system)
    if filesystem not in ("ext4", "erofs"):
        return layout

    root = _root_entries(system, work, log)
    system_entry = root.get("system")
    layout.system_as_root = bool(
        system_entry
        and system_entry[0] == "dir"
        and _image_has(system, "system/build.prop", work, log)
    )
    if not layout.system_as_root:
        return layout
    layout.notes.append(
        "system-as-root image: /system overrides are placed under system/"
    )

    for partition in OVERRIDE_PARTITIONS:
        if partition == "system":
            continue
        entry = root.get(partition)
        if entry is None or entry[0] != "symlink" or not entry[1]:
            continue
        destination = _link_destination(entry[1])
        expected = f"/system/{partition}"
        if destination != expected:
            continue
        # The target must be a real directory in the system image.  A symlink
        # there (stock images use one that points back to the separate
        # partition) means the partition still mounts normally.
        if (
            _image_entry_kind(system, f"system/{partition}", work, log)
            != "dir"
        ):
            continue
        layout.redirects[partition] = f"system/{partition}"
        layout.notes.append(
            f"{partition} overrides are redirected into system/{partition}: "
            f"/{partition} is a symlink and the partition is not mounted"
        )
    return layout


def _remap_rel(partition: str, rel: str, layout: OverrideLayout) -> str:
    if partition in layout.redirects:
        prefix = layout.redirects[partition]
        return f"{prefix}/{rel}" if rel else prefix
    if partition == "system" and layout.system_as_root and rel:
        if rel == "system" or rel.startswith("system/"):
            return rel
        return f"system/{rel}"
    return rel


def _clone_file(node: FileNode, rel: str, mapper) -> FileNode:
    return FileNode(
        rel=rel,
        source=node.source,
        kind=node.kind,
        mode=node.mode,
        link_to=mapper(node.link_to) if node.link_to is not None else None,
    )


def _clone_dir(node: DirNode, rel: str, mapper) -> DirNode:
    clone = DirNode(rel=rel, source=node.source, marker=node.marker)
    for name, child in node.children.items():
        child_rel = f"{rel}/{name}" if rel else name
        if isinstance(child, DirNode):
            clone.children[name] = _clone_dir(child, child_rel, mapper)
        else:
            clone.children[name] = _clone_file(child, child_rel, mapper)
    return clone


def _ensure_dir(root: DirNode, rel: str) -> DirNode:
    node = root
    if not rel:
        return node
    for part in rel.split("/"):
        child = node.children.get(part)
        if child is None:
            child = DirNode(
                rel=f"{node.rel}/{part}" if node.rel else part,
                source=None,
            )
            node.children[part] = child
        elif not isinstance(child, DirNode):
            raise ToolError(
                f"override path conflict: /{child.rel} is a file, but "
                f"/{node.rel or ''} needs a directory"
            )
        node = child
    return node


def _merge_dir(dest: DirNode, src: DirNode) -> None:
    for name, child in src.children.items():
        existing = dest.children.get(name)
        if existing is None:
            dest.children[name] = child
            continue
        if not isinstance(existing, DirNode) or not isinstance(child, DirNode):
            raise ToolError(
                f"override path conflict at /{child.rel}: two sources target "
                "the same path"
            )
        if (
            existing.marker
            and child.marker
            and existing.marker != child.marker
        ):
            raise ToolError(
                f"override path conflict at /{child.rel}: "
                f"`.{existing.marker}` and `.{child.marker}`"
            )
        existing.marker = existing.marker or child.marker
        if existing.source is None:
            existing.source = child.source
        _merge_dir(existing, child)
    if src.marker:
        if dest.marker and dest.marker != src.marker:
            raise ToolError(
                f"override path conflict at /{src.rel}: "
                f"`.{dest.marker}` and `.{src.marker}`"
            )
        dest.marker = src.marker
    if dest.source is None:
        dest.source = src.source


def _insert_child(root: DirNode, target_rel: str, child, mapper) -> None:
    parent_rel, _, name = target_rel.rpartition("/")
    parent = _ensure_dir(root, parent_rel)
    if isinstance(child, DirNode):
        clone = _clone_dir(child, target_rel, mapper)
    else:
        clone = _clone_file(child, target_rel, mapper)
    existing = parent.children.get(name)
    if existing is None:
        parent.children[name] = clone
        return
    if isinstance(existing, DirNode) and isinstance(clone, DirNode):
        _merge_dir(existing, clone)
        return
    raise ToolError(
        f"override path conflict at /{target_rel}: two sources target "
        "the same path"
    )


def remap_plan(plan: OverridePlan, layout: OverrideLayout) -> OverridePlan:
    """Rewrite the plan from intuitive source paths to image paths."""

    if not layout.system_as_root and not layout.redirects:
        return plan

    result = OverridePlan(
        root=plan.root,
        partitions={},
        removals={name: [] for name in OVERRIDE_PARTITIONS},
        replacements={name: set() for name in OVERRIDE_PARTITIONS},
    )

    def target_root(partition: str) -> DirNode:
        node = result.partitions.get(partition)
        if node is None:
            node = DirNode(rel="", source=None)
            result.partitions[partition] = node
        return node

    for source_partition in OVERRIDE_PARTITIONS:
        node = plan.partitions.get(source_partition)
        removals = plan.removals.get(source_partition, ())
        replacements = plan.replacements.get(source_partition, ())
        if node is None and not removals and not replacements:
            continue

        target_partition = (
            "system" if source_partition in layout.redirects else source_partition
        )
        root = target_root(target_partition)

        def mapper(value: str, source: str = source_partition) -> str:
            return _remap_rel(source, value, layout)

        if node is not None:
            for child in node.children.values():
                target_rel = mapper(child.rel)
                _insert_child(root, target_rel, child, mapper)
        for rel in removals:
            result.removals[target_partition].append(mapper(rel))
        for rel in replacements:
            result.replacements[target_partition].add(mapper(rel))

    return result


# ---------------------------------------------------------------------------
# Logical partition growth


_CAPACITY_MARGIN = 16 * 1024 * 1024


def _align_up(value: int, unit: int = BLOCK) -> int:
    return ((value + unit - 1) // unit) * unit


# avbtool reserves 64 KiB for the vbmeta struct and one block for the footer.
# It also sizes the hashtree for the whole partition, not only for the data.
_AVB_METADATA_RESERVE = 64 * 1024 + BLOCK


def _avb_overhead(data_size: int) -> int:
    return avb_hashtree_size(data_size, BLOCK) + _AVB_METADATA_RESERVE


def _max_avb_data_size(partition_size: int) -> int:
    """Largest filesystem image that avbtool accepts for *partition_size*."""

    tree = avb_hashtree_size(partition_size, BLOCK)
    available = partition_size - tree - _AVB_METADATA_RESERVE
    return max((available // BLOCK) * BLOCK, 0)


def _min_avb_partition_size(data_size: int) -> int:
    """Smallest partition that holds *data_size* plus its AVB metadata."""

    data_size = _align_up(data_size)
    size = _align_up(data_size + _avb_overhead(data_size))
    while _max_avb_data_size(size) < data_size:
        size = _align_up(size + BLOCK)
    return size


def _partition_limit(
    name: str,
    sizes: dict[str, int],
    device_size: int,
) -> int:
    reserved = super_metadata_reserve()
    other = sum(size for part, size in sizes.items() if part != name)
    return max(device_size - reserved - other, 0)


def _required_ext4_blocks(node: DirNode | None, block_size: int) -> int:
    if node is None:
        return 0
    blocks = 0
    stack = list(node.children.values())
    while stack:
        current = stack.pop()
        if isinstance(current, DirNode):
            blocks += 1
            stack.extend(current.children.values())
            continue
        if current.kind == "file" and current.link_to is None:
            blocks += (current.source.stat().st_size + block_size - 1) // block_size
        elif current.kind == "file":
            blocks += 1
    return blocks


def _ext4_free_blocks(path: Path) -> tuple[int, int]:
    result = subprocess.run(
        ["dumpe2fs", "-h", str(path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).decode("utf-8", "replace")
        raise ToolError(f"dumpe2fs {path.name} failed: {detail[-1500:]}")
    values: dict[str, int] = {}
    for line in result.stdout.decode("utf-8", "replace").splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.strip()
        try:
            values[key] = int(value.strip())
        except ValueError:
            continue
    try:
        return values["Free blocks"], values["Block size"]
    except KeyError as error:
        raise ToolError(
            f"cannot read ext4 free space from {path.name}: missing {error}"
        )


def _ext4_block_count(path: Path) -> int:
    result = subprocess.run(
        ["dumpe2fs", "-h", str(path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if result.returncode != 0:
        return 0
    for line in result.stdout.decode("utf-8", "replace").splitlines():
        if line.startswith("Block count:"):
            try:
                return int(line.split(":", 1)[1].strip())
            except ValueError:
                return 0
    return 0


def _truncate_file(path: Path, size: int) -> None:
    with path.open("r+b") as stream:
        stream.truncate(size)


def _resize_ext4_file(path: Path, target: int, log: Log) -> None:
    if command_missing("resize2fs"):
        raise ToolError(
            "resize2fs is required to make room for overrides; install "
            "e2fsprogs"
        )
    target = _align_up(target, BLOCK)
    current_fs = _ext4_block_count(path) * BLOCK
    if target <= current_fs:
        return
    current_file = path.stat().st_size
    if current_file < target:
        _truncate_file(path, target)
    try:
        _run(
            ["resize2fs", "-f", str(path), str(target // BLOCK)],
            what=f"resize2fs {path.name}",
        )
    except ToolError:
        # A partially grown file must not be reused as a valid image.
        _truncate_file(path, current_file)
        raise
    log(
        f"  {path.name}: filesystem grown to {fmt_size(target)} "
        f"(was {fmt_size(current_fs)})"
    )


def _prepare_ext4_capacity(
    partition: str,
    path: Path,
    plan: OverridePlan,
    sizes: dict[str, int] | None,
    *,
    grow: bool,
    device_size: int | None,
    work: Path,
    log: Log,
) -> dict | None:
    """Make sure the ext4 image has room for the planned files."""

    if sizes is None or partition not in sizes:
        return None
    node = plan.partitions.get(partition)
    if node is None:
        return None
    if command_missing("dumpe2fs"):
        raise ToolError(
            "dumpe2fs is required to check ext4 free space; install e2fsprogs"
        )
    free_blocks, block_size = _ext4_free_blocks(path)
    if not block_size:
        raise ToolError(f"cannot determine the ext4 block size of {path.name}")
    required_blocks = _required_ext4_blocks(node, block_size)
    if required_blocks <= free_blocks:
        return None

    # Do not count the empty blocks right after the filesystem as data: the
    # AVB hashtree and footer need that space later.
    partition_size = sizes[partition]
    max_data = _max_avb_data_size(partition_size)
    block_count = _ext4_block_count(path)
    margin_blocks = max(1, _CAPACITY_MARGIN // block_size)

    # First use the space the partition already declares.  A raw GSI is often
    # smaller than its logical partition.
    if block_count * block_size < max_data:
        target = min(
            max_data,
            (
                block_count
                + required_blocks
                - free_blocks
                + margin_blocks
            )
            * block_size,
        )
        if _has_footer(path):
            _run(
                ["avbtool", "erase_footer", "--image", str(path)],
                what=f"avbtool erase_footer {partition}",
            )
        _resize_ext4_file(path, target, log)
        free_blocks, block_size = _ext4_free_blocks(path)
        block_count = _ext4_block_count(path)
        if required_blocks <= free_blocks:
            return {
                "partition": partition,
                "from": partition_size,
                "to": partition_size,
                "fs": target,
                "super": False,
            }

    deficit_blocks = required_blocks - free_blocks
    needed_data = (block_count + deficit_blocks + margin_blocks) * block_size
    new_size = _min_avb_partition_size(needed_data)
    limit = _partition_limit(partition, sizes, device_size) if device_size else 0
    if not grow:
        raise ToolError(
            f"overrides need about {fmt_size(required_blocks * block_size)} "
            f"on {partition}, but only {fmt_size(free_blocks * block_size)} "
            "is free; rerun without --no-grow-overrides or enlarge super"
        )
    if not device_size or new_size > limit:
        raise ToolError(
            f"overrides need {partition} to grow to {fmt_size(new_size)}, "
            f"but super only allows {fmt_size(limit)}; enlarge --device-size "
            "or reduce the override payload"
        )
    old_size = sizes[partition]
    sizes[partition] = new_size
    target = min(_max_avb_data_size(new_size), needed_data)
    if _has_footer(path):
        _run(
            ["avbtool", "erase_footer", "--image", str(path)],
            what=f"avbtool erase_footer {partition}",
        )
    _resize_ext4_file(path, target, log)
    log(
        f"  {partition}: partition grown {fmt_size(old_size)} -> "
        f"{fmt_size(new_size)} for overrides"
    )
    return {
        "partition": partition,
        "from": old_size,
        "to": new_size,
        "fs": target,
        "super": True,
    }


# ---------------------------------------------------------------------------
# Public entry point


def apply_overrides(
    plan: OverridePlan,
    raw_parts: dict[str, Path],
    sizes: dict[str, int] | None,
    work: Path,
    log: Log,
    *,
    grow: bool = True,
    shrink: set[str] | None = None,
    device_size: int | None = None,
) -> dict:
    """Apply the plan to the raw partition images and return a report."""

    work = work.resolve()
    raw_parts = {name: path.resolve() for name, path in raw_parts.items()}
    layout = detect_layout(raw_parts, work, log)
    plan = remap_plan(plan, layout)
    for note in layout.notes:
        log(f"  {note}")
    changed_lines = describe_plan(plan)
    if changed_lines:
        log("  target layout:")
        for line in changed_lines:
            log(line)

    partitions = set(plan.partitions) | {
        name for name, items in plan.removals.items() if items
    }
    if not partitions:
        log("  overrides directory contains no changes")
        return {
            "partitions": {},
            "grown": [],
            "shrunk": [],
            "grow": grow,
            "layout": {
                "system_as_root": layout.system_as_root,
                "redirects": dict(layout.redirects),
            },
            "sizes": dict(sizes) if sizes else None,
        }

    context_texts = _load_context_texts(raw_parts, partitions, log, layout)
    report: dict = {
        "partitions": {},
        "grown": [],
        "shrunk": [],
        "grow": grow,
        "layout": {
            "system_as_root": layout.system_as_root,
            "redirects": dict(layout.redirects),
        },
    }
    for partition in sorted(partitions):
        path = raw_parts.get(partition)
        if path is None or not path.is_file():
            raise ToolError(
                f"overrides reference {partition}, but this build has no such image"
            )
        filesystem = _image_fs(path)
        if filesystem not in ("ext4", "erofs"):
            raise ToolError(
                f"unsupported filesystem for {partition} overrides: "
                f"{filesystem or 'unknown'}"
            )
        log(f"=== overrides: {partition} ({filesystem}) ===")
        resolver = ContextResolver(
            context_texts.get(partition, []),
            partition,
            system_as_root=layout.system_as_root,
        )
        grown = None
        if filesystem == "ext4":
            grown = _prepare_ext4_capacity(
                partition,
                path,
                plan,
                sizes,
                grow=grow,
                device_size=device_size,
                work=work,
                log=log,
            )
            details = _apply_ext4(
                partition,
                path,
                plan,
                sizes,
                work,
                resolver,
                log,
                shrink=bool(shrink and partition in shrink),
            )
            if grown:
                details["grown"] = grown
        else:
            details = _apply_erofs(
                partition,
                path,
                plan,
                sizes,
                work,
                resolver,
                log,
                grow=grow,
                shrink=bool(shrink and partition in shrink),
                device_size=device_size,
            )
        if details.get("grown"):
            report["grown"].append(details["grown"])
        if details.get("shrunk"):
            report["shrunk"].append(details["shrunk"])
        report["partitions"][partition] = details
    if sizes is not None:
        report["sizes"] = dict(sizes)
    return report
