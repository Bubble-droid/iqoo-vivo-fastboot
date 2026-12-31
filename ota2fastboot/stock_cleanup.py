"""Detect stock-partition files that should be cleaned under a GSI system image.

Precompiled ART artifacts and stock overlay APKs are removed because they are
stale under the GSI or would override GSI system resources/theme.  Stock
application APKs (including Qualcomm platform components) and lib/bin files
are kept.
"""

from __future__ import annotations

import io
import os
import stat
import struct
import subprocess
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .avb import ErofsImage, Ext4Image
from .errors import ToolError
from .log import Log
from .overrides import OVERRIDE_PARTITIONS, OverridePlan

_MOUNTED_STOCK_SKIP = {"system", "oem", "vgc"}


# ---------------------------------------------------------------------------
# Minimal Android binary XML parser (manifest only)


class _AxStringPool:
    def __init__(self, data: bytes, offset: int) -> None:
        self.data = data
        self.offset = offset
        chunk_type, header_size, chunk_size = struct.unpack_from(
            "<HHI", data, offset
        )
        if chunk_type != 0x0001:
            raise ValueError("missing XML string pool")
        count, style_count, flags, strings_start, _styles_start = (
            struct.unpack_from("<IIIII", data, offset + 8)
        )
        self.count = count
        self.offsets = [
            struct.unpack_from("<I", data, offset + 28 + index * 4)[0]
            for index in range(count)
        ]
        self.base = offset + strings_start
        self.utf8 = bool(flags & 0x100)
        self.strings: list[str] = []
        for item in self.offsets:
            self.strings.append(self._read_string(item))

    def _read_string(self, item: int) -> str:
        data = self.data
        pos = self.base + item
        if self.utf8:
            # UTF-8 string: u8/varint UTF-16 length, u8/varint byte length.
            first = data[pos]
            pos += 1
            if first & 0x80:
                pos += 1
            second = data[pos]
            pos += 1
            if second & 0x80:
                pos += 1
            end = data.find(b"\0", pos)
            if end < 0:
                end = len(data)
            return data[pos:end].decode("utf-8", "replace")
        length = struct.unpack_from("<H", data, pos)[0]
        pos += 2
        if length & 0x8000:
            length = ((length & 0x7FFF) << 16) | struct.unpack_from(
                "<H", data, pos
            )[0]
            pos += 2
        raw = data[pos : pos + length * 2]
        return raw.decode("utf-16-le", "replace")

    def get(self, index: int) -> str:
        if 0 <= index < len(self.strings):
            return self.strings[index]
        return ""


@dataclass
class ApkManifest:
    package: str | None = None
    version_code: int | None = None
    min_sdk: int | None = None
    target_sdk: int | None = None
    shared_user_id: str | None = None
    uses_libraries: list[tuple[str, bool]] = field(default_factory=list)
    overlay_target: str | None = None
    overlay_static: bool = False
    overlay_priority: int | None = None
    is_overlay: bool = False
    application_persistent: bool = False
    has_activity: bool = False


def _ax_value(
    strings: _AxStringPool,
    data_type: int,
    data: int,
    raw: int,
) -> str | int | bool | None:
    if raw != 0xFFFFFFFF:
        return strings.get(raw)
    if data_type == 0x03:  # string
        return strings.get(data)
    if data_type in (0x10, 0x11):  # int dec/hex
        return struct.unpack("<i", struct.pack("<I", data))[0]
    if data_type == 0x12:  # boolean
        return bool(data)
    return data


def _ax_bool(value: object) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in ("true", "1")
    return False


def _ax_attrs(
    data: bytes,
    offset: int,
    header_size: int,
    strings: _AxStringPool,
) -> dict[str, str | int | bool | None]:
    # ResXMLTree_attrExt starts right after the 16-byte node header.
    attr_ext = offset + header_size
    attr_start, attr_size, attr_count = struct.unpack_from(
        "<HHH", data, attr_ext + 8
    )
    result: dict[str, str | int | bool | None] = {}
    base = attr_ext + attr_start
    for index in range(attr_count):
        entry = base + index * attr_size
        if entry + 20 > len(data):
            break
        _ns, name, raw, value_size, _res0, data_type, value = struct.unpack_from(
            "<IIIHBBI", data, entry
        )
        key = strings.get(name)
        if not key:
            continue
        if value_size < 8:
            continue
        result[key] = _ax_value(strings, data_type, value, raw)
    return result


def parse_axml_manifest(raw: bytes) -> ApkManifest:
    """Parse the small subset of AndroidManifest.xml used by cleanup rules."""

    manifest = ApkManifest()
    if len(raw) < 8:
        raise ValueError("empty binary XML")
    root_type, root_header, root_size = struct.unpack_from("<HHI", raw, 0)
    if root_type != 0x0003:
        raise ValueError("not an Android binary XML document")
    strings: _AxStringPool | None = None
    pos = root_header
    end = min(len(raw), root_size or len(raw))
    stack: list[str] = []
    while pos + 8 <= end:
        chunk_type, header_size, chunk_size = struct.unpack_from(
            "<HHI", raw, pos
        )
        if chunk_size < 8 or pos + chunk_size > end:
            break
        if chunk_type == 0x0001:
            strings = _AxStringPool(raw, pos)
        elif chunk_type == 0x0102 and strings is not None:
            ns_idx, name_idx = struct.unpack_from("<II", raw, pos + 16)
            del ns_idx
            name = strings.get(name_idx)
            attrs = _ax_attrs(raw, pos, header_size, strings)
            if name == "manifest":
                package = attrs.get("package")
                if isinstance(package, str):
                    manifest.package = package
                version = attrs.get("versionCode")
                if isinstance(version, int):
                    manifest.version_code = version
                shared = attrs.get("sharedUserId")
                if isinstance(shared, str):
                    manifest.shared_user_id = shared
            elif name == "uses-sdk":
                minimum = attrs.get("minSdkVersion")
                if isinstance(minimum, int):
                    manifest.min_sdk = minimum
                elif isinstance(minimum, str):
                    manifest.min_sdk = _sdk_number(minimum)
                target = attrs.get("targetSdkVersion")
                if isinstance(target, int):
                    manifest.target_sdk = target
                elif isinstance(target, str):
                    manifest.target_sdk = _sdk_number(target)
            elif name == "application":
                manifest.application_persistent = _ax_bool(
                    attrs.get("persistent", False)
                )
            elif name in ("activity", "activity-alias"):
                manifest.has_activity = True
            elif name == "overlay":
                manifest.is_overlay = True
                target = attrs.get("targetPackage")
                if isinstance(target, str):
                    manifest.overlay_target = target
                manifest.overlay_static = _ax_bool(attrs.get("isStatic", False))
                priority = attrs.get("priority")
                if isinstance(priority, int):
                    manifest.overlay_priority = priority
            elif name == "uses-library":
                lib = attrs.get("name")
                if isinstance(lib, str):
                    required = attrs.get("required", True)
                    manifest.uses_libraries.append((lib, bool(required)))
            stack.append(name)
        elif chunk_type == 0x0103 and stack:
            stack.pop()
        pos += chunk_size
    return manifest


_SDK_CODENAMES = {
    "Q": 29,
    "R": 30,
    "S": 31,
    "T": 33,
    "U": 34,
    "V": 35,
    "B": 36,
    "C": 37,
}


def _sdk_number(value: str) -> int | None:
    value = value.strip()
    if value.isdigit():
        return int(value)
    return _SDK_CODENAMES.get(value.upper())


def parse_apk_manifest(data: bytes) -> ApkManifest:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        raw = archive.read("AndroidManifest.xml")
    return parse_axml_manifest(raw)


# ---------------------------------------------------------------------------
# Read-only image access


class _ImageView:
    def __init__(self, name: str, path: Path, log: Log) -> None:
        self.name = name
        self.path = path
        self.log = log
        self.fs = _image_fs(path)
        if self.fs not in ("erofs", "ext4"):
            raise ToolError(
                f"stock cleanup: unsupported filesystem for {name}: "
                f"{self.fs or 'unknown'}"
            )
        self._erofs: ErofsImage | None = None
        self._ext4: Ext4Image | None = None
        self._entries: list[tuple[str, str, int]] | None = None
        if self.fs == "erofs":
            self._erofs = ErofsImage(path)
        else:
            self._ext4 = Ext4Image(path)

    def close(self) -> None:
        if self._erofs is not None:
            self._erofs.close()
            self._erofs = None
        if self._ext4 is not None:
            self._ext4.close()
            self._ext4 = None

    def __enter__(self) -> "_ImageView":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def entries(self) -> list[tuple[str, str, int]]:
        if self._entries is not None:
            return self._entries
        result: list[tuple[str, str, int]] = []
        if self._erofs is not None:
            image = self._erofs
            stack: list[tuple[str, int]] = [("", image.root_nid)]
            seen: set[int] = set()
            while stack:
                prefix, nid = stack.pop()
                if nid in seen:
                    continue
                seen.add(nid)
                inode = image.inode(nid)
                kind = _inode_kind(inode["mode"])
                if prefix:
                    result.append((prefix, kind, inode.get("size", 0)))
                if kind != "dir":
                    continue
                for child_name, (child_nid, _file_type) in sorted(
                    image.list_directory(nid).items()
                ):
                    if child_name in (".", ".."):
                        continue
                    child = f"{prefix}/{child_name}" if prefix else child_name
                    stack.append((child, child_nid))
        elif self._ext4 is not None:
            image = self._ext4
            stack: list[tuple[str, int]] = [("", 2)]
            seen: set[int] = set()
            while stack:
                prefix, ino = stack.pop()
                if ino in seen:
                    continue
                seen.add(ino)
                inode = image.inode(ino)
                kind = _inode_kind(inode["mode"])
                if prefix:
                    result.append((prefix, kind, inode.get("size", 0)))
                if kind != "dir":
                    continue
                for child_name, (child_ino, _file_type) in sorted(
                    image.list_directory(ino).items()
                ):
                    if child_name in (".", ".."):
                        continue
                    child = f"{prefix}/{child_name}" if prefix else child_name
                    stack.append((child, child_ino))
        self._entries = sorted(result)
        return self._entries

    def read_bytes(self, rel: str) -> bytes:
        if self._erofs is not None:
            try:
                nid = self._erofs.find("/" + rel)
                inode = self._erofs.inode(nid)
                return self._erofs.read_data(inode)
            except Exception:
                result = subprocess.run(
                    ["dump.erofs", "--cat", f"--path=/{rel}", str(self.path)],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                )
                if result.returncode != 0 or b"<E>" in result.stderr:
                    detail = result.stderr.decode("utf-8", "replace").strip()
                    raise ToolError(f"cannot read /{rel} from {self.name}: {detail}")
                return result.stdout
        assert self._ext4 is not None
        try:
            ino = self._ext4.find("/" + rel)
            return self._ext4.read_data(self._ext4.inode(ino))
        except Exception:
            handle, name = tempfile.mkstemp(
                prefix="stock-cleanup-read-", dir=str(self.path.parent)
            )
            handle_path = Path(name)
            handle_path.unlink(missing_ok=True)
            os.close(handle)
            try:
                result = subprocess.run(
                    [
                        "debugfs",
                        "-R",
                        f"dump /{rel} {handle_path}",
                        str(self.path),
                    ],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                )
                if result.returncode != 0 or not handle_path.is_file():
                    detail = (result.stderr or result.stdout).decode(
                        "utf-8", "replace"
                    )
                    raise ToolError(
                        f"cannot read /{rel} from {self.name}: {detail[-1000:]}"
                    )
                return handle_path.read_bytes()
            finally:
                handle_path.unlink(missing_ok=True)

    def exists(self, rel: str) -> bool:
        rel = rel.strip("/")
        if not rel:
            return True
        for path, _kind, _size in self.entries():
            if path == rel:
                return True
        return False


def _image_fs(path: Path) -> str | None:
    try:
        with path.open("rb") as stream:
            stream.seek(1024 + 56)
            if stream.read(2) == b"\x53\xef":
                return "ext4"
            stream.seek(1024)
            magic = struct.unpack("<I", stream.read(4))[0]
            if magic == 0xE0F5E1E2:
                return "erofs"
    except (OSError, struct.error):
        return None
    return None


def _inode_kind(mode: int) -> str:
    if stat.S_ISDIR(mode):
        return "dir"
    if stat.S_ISLNK(mode):
        return "symlink"
    if stat.S_ISREG(mode):
        return "file"
    return "special"


# ---------------------------------------------------------------------------
# APK metadata


@dataclass
class ApkInfo:
    partition: str
    rel: str
    manifest: ApkManifest
    size: int


@dataclass
class CleanupItem:
    partition: str
    path: str
    category: str
    reason: str
    size: int = 0

    def to_dict(self) -> dict:
        return {
            "partition": self.partition,
            "path": self.path,
            "category": self.category,
            "reason": self.reason,
            "bytes": self.size,
        }


@dataclass
class StockCleanupPlan:
    items: list[CleanupItem] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    scanned: dict[str, dict] = field(default_factory=dict)

    def removals(self) -> dict[str, list[str]]:
        result: dict[str, list[str]] = {}
        for item in self.items:
            result.setdefault(item.partition, []).append(item.path)
        for paths in result.values():
            paths.sort()
        return result

    def partitions(self) -> set[str]:
        return {item.partition for item in self.items}

    def total_bytes(self) -> int:
        return sum(item.size for item in self.items)

    def to_dict(self) -> dict:
        partitions: dict[str, dict] = {}
        for item in self.items:
            entry = partitions.setdefault(
                item.partition,
                {"items": 0, "bytes": 0, "categories": {}},
            )
            entry["items"] += 1
            entry["bytes"] += item.size
            entry["categories"][item.category] = (
                entry["categories"].get(item.category, 0) + 1
            )
        return {
            "removed": {
                "items": len(self.items),
                "bytes": self.total_bytes(),
                "partitions": partitions,
                "paths": [item.to_dict() for item in self.items],
            },
            "warnings": list(self.warnings),
            "scanned": self.scanned,
        }


# ---------------------------------------------------------------------------
# Detection


class _Detector:
    def __init__(self, stock: dict[str, _ImageView]) -> None:
        self.stock = stock
        self.plan = StockCleanupPlan()

    def _apk_info(
        self,
        partition: str,
        rel: str,
        size: int,
        loader: Callable[[], bytes],
    ) -> ApkInfo | None:
        try:
            data = loader()
            manifest = parse_apk_manifest(data)
        except Exception as error:
            self.plan.warnings.append(
                f"{partition}/{rel}: cannot parse APK manifest ({error})"
            )
            return None
        return ApkInfo(
            partition=partition,
            rel=rel,
            manifest=manifest,
            size=size,
        )

    def scan_stock_apks(self) -> list[ApkInfo]:
        result: list[ApkInfo] = []
        for partition in sorted(self.stock):
            image = self.stock[partition]
            for rel, kind, size in image.entries():
                if kind != "file" or not rel.endswith(".apk"):
                    continue
                if not (
                    rel.startswith("app/")
                    or rel.startswith("priv-app/")
                    or rel.startswith("overlay/")
                ):
                    continue
                info = self._apk_info(
                    partition,
                    rel,
                    size,
                    lambda image=image, rel=rel: image.read_bytes(rel),
                )
                if info is not None:
                    result.append(info)
        return result

    def _collect_oat(self) -> list[CleanupItem]:
        items: list[CleanupItem] = []
        for partition in sorted(self.stock):
            image = self.stock[partition]
            entries = image.entries()
            by_path = {rel: (kind, size) for rel, kind, size in entries}
            for rel, kind, _size in entries:
                if kind != "dir" or not rel.endswith("/oat"):
                    continue
                parts = rel.split("/")
                if len(parts) < 3 or parts[0] not in ("app", "priv-app"):
                    continue
                total = 0
                prefix = rel + "/"
                for path, (child_kind, child_size) in by_path.items():
                    if path.startswith(prefix) and child_kind == "file":
                        total += child_size
                items.append(
                    CleanupItem(
                        partition=partition,
                        path=rel,
                        category="art",
                        reason="precompiled ART artifacts for the stock system",
                        size=total,
                    )
                )
        return items

    def _collect_overlays(self, overlays: list[ApkInfo]) -> None:
        for info in overlays:
            self.plan.items.append(
                CleanupItem(
                    partition=info.partition,
                    path=info.rel,
                    category="overlay",
                    reason=(
                        "stock overlay would override GSI system resources/theme"
                    ),
                    size=info.size,
                )
            )

    def run(self) -> StockCleanupPlan:
        stock_apks = self.scan_stock_apks()
        self.plan.scanned["stock_apks"] = len(stock_apks)
        self.plan.items.extend(self._collect_oat())
        overlays = [
            info
            for info in stock_apks
            if info.manifest.is_overlay or info.rel.startswith("overlay/")
        ]
        self._collect_overlays(overlays)
        return self.plan


def detect_stock_cleanup(
    raw_parts: dict[str, Path],
    sizes: dict[str, int],
    skipped: set[str],
    log: Log,
) -> StockCleanupPlan:
    """Inspect still-mounted stock partitions for files to clean."""

    mounted: dict[str, Path] = {}
    for name, path in raw_parts.items():
        if name not in OVERRIDE_PARTITIONS:
            continue
        if name in _MOUNTED_STOCK_SKIP or name in skipped:
            continue
        if name not in sizes or not path.is_file():
            continue
        mounted[name] = path
    system = raw_parts.get("system")
    if not mounted or system is None or not system.is_file():
        return StockCleanupPlan()
    log(f"  mounted stock partitions: {', '.join(sorted(mounted))}")

    images: dict[str, _ImageView] = {}
    try:
        for name, path in sorted(mounted.items()):
            images[name] = _ImageView(name, path, log)
        detector = _Detector(images)
        plan = detector.run()
    finally:
        for image in images.values():
            image.close()
    return plan


# ---------------------------------------------------------------------------
# Merge with user overrides


def _source_paths(node: object) -> list[str]:
    from .overrides import DirNode, FileNode

    paths: list[str] = []
    if isinstance(node, FileNode):
        paths.append(node.rel)
    elif isinstance(node, DirNode):
        if node.marker == "replace" and node.rel:
            paths.append(node.rel + "/")
        for child in node.children.values():
            paths.extend(_source_paths(child))
    return paths


def _under(path: str, prefix: str) -> bool:
    prefix = prefix.rstrip("/")
    return path == prefix or path.startswith(prefix + "/")


def merge_cleanup_plan(
    plan: OverridePlan | None,
    cleanup: StockCleanupPlan,
    allowed: set[str],
    log: Log,
) -> tuple[OverridePlan | None, list[CleanupItem]]:
    """Merge automatic removals into *plan*; explicit user content wins."""

    if not cleanup.items:
        return plan, []
    if plan is None:
        plan = OverridePlan(
            root=Path("."),
            partitions={},
            removals={name: [] for name in OVERRIDE_PARTITIONS},
            replacements={name: set() for name in OVERRIDE_PARTITIONS},
        )
    user_removals: dict[str, list[str]] = {
        name: list(paths) for name, paths in plan.removals.items()
    }
    user_sources: dict[str, list[str]] = {}
    user_replaced: dict[str, list[str]] = {}
    for name, node in plan.partitions.items():
        user_sources[name] = _source_paths(node)
        user_replaced[name] = [
            path.rstrip("/")
            for path in user_sources[name]
            if path.endswith("/")
        ]
    accepted: list[CleanupItem] = []
    for item in cleanup.items:
        if item.partition not in allowed:
            continue
        partition = item.partition
        path = item.path
        conflict = False
        for removal in user_removals.get(partition, []):
            if _under(path, removal) or _under(removal, path):
                conflict = True
                break
        if conflict:
            log(f"  cleanup skipped {partition}/{path}: removed by --overrides")
            continue
        for source in user_sources.get(partition, []):
            if _under(path, source) or _under(source, path):
                conflict = True
                break
        if conflict:
            log(
                f"  cleanup skipped {partition}/{path}: "
                "provided by --overrides"
            )
            continue
        for replaced in user_replaced.get(partition, []):
            if _under(path, replaced):
                conflict = True
                break
        if conflict:
            log(
                f"  cleanup skipped {partition}/{path}: "
                "replaced by --overrides"
            )
            continue
        removals = plan.removals.setdefault(partition, [])
        if path not in removals:
            removals.append(path)
            accepted.append(item)
    return plan, accepted
