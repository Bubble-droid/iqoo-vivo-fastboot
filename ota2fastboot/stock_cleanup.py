"""Detect stock-partition files that are invalid under a GSI system image.

The cleanup is intentionally conservative: only files whose invalidity can be
derived from the GSI and stock image contents are removed.  lib/bin cleanup is
reported as candidates but not removed, because static ELF dependency checks
cannot reliably model APEX libraries, VNDK namespaces and ``dlopen``.
"""

from __future__ import annotations

import io
import os
import posixpath
import re
import shutil
import stat
import struct
import subprocess
import tempfile
import xml.etree.ElementTree as ET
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
            elif name == "overlay":
                target = attrs.get("targetPackage")
                if isinstance(target, str):
                    manifest.overlay_target = target
                static = attrs.get("isStatic")
                manifest.overlay_static = bool(static) if static is not None else False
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


def _sdk_number(value: str) -> int | None:
    value = value.strip()
    if value.isdigit():
        return int(value)
    return None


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

    def read_symlink(self, rel: str) -> str | None:
        if self._erofs is not None:
            try:
                nid = self._erofs.find("/" + rel)
                inode = self._erofs.inode(nid)
                if _inode_kind(inode["mode"]) != "symlink":
                    return None
                return self._erofs.read_data(inode).decode("utf-8", "replace")
            except Exception:
                return None
        assert self._ext4 is not None
        try:
            ino = self._ext4.find("/" + rel)
            inode = self._ext4.inode(ino)
            if _inode_kind(inode["mode"]) != "symlink":
                return None
            return self._ext4.read_data(inode).decode("utf-8", "replace")
        except Exception:
            return None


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
    loader: Callable[[], bytes]
    is_gsi: bool = False
    apex: str | None = None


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
    candidates: list[CleanupItem] = field(default_factory=list)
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
            "candidates": {
                "lib_bin": [item.to_dict() for item in self.candidates],
            },
            "warnings": list(self.warnings),
            "scanned": self.scanned,
        }


# ---------------------------------------------------------------------------
# Detection


class _Detector:
    def __init__(
        self,
        gsi: _ImageView,
        stock: dict[str, _ImageView],
        work: Path,
        log: Log,
        gsi_sdk: int | None,
    ) -> None:
        self.gsi = gsi
        self.stock = stock
        self.work = work
        self.log = log
        self.gsi_sdk = gsi_sdk
        self.plan = StockCleanupPlan()
        self.aapt2 = shutil.which("aapt2")
        self.apksigner = shutil.which("apksigner")
        self._temp_dir: Path | None = None
        self._gsi_packages: dict[str, ApkInfo] | None = None
        self._gsi_apks: list[ApkInfo] | None = None
        self._apex_scanned = False
        self._apex_temp: Path | None = None
        self._framework: ApkInfo | None = None
        self._libraries: set[str] | None = None
        self._cert_cache: dict[str, str | None] = {}
        self._resource_cache: dict[str, set[tuple[str, str]] | None] = {}
        self.stock_apks_cache: list[ApkInfo] = []

    def close(self) -> None:
        if self._temp_dir is not None:
            shutil.rmtree(self._temp_dir, ignore_errors=True)
            self._temp_dir = None
        if self._apex_temp is not None:
            shutil.rmtree(self._apex_temp, ignore_errors=True)
            self._apex_temp = None

    def temp_dir(self) -> Path:
        if self._temp_dir is None:
            self._temp_dir = Path(
                tempfile.mkdtemp(prefix="stock-cleanup-", dir=str(self.work))
            )
        return self._temp_dir

    def _materialize(self, data: bytes, suffix: str = ".apk") -> Path:
        handle = tempfile.NamedTemporaryFile(
            prefix="apk-", suffix=suffix, dir=str(self.temp_dir()), delete=False
        )
        handle.write(data)
        handle.close()
        return Path(handle.name)

    def _apk_info(
        self,
        partition: str,
        rel: str,
        size: int,
        loader: Callable[[], bytes],
        *,
        is_gsi: bool = False,
        apex: str | None = None,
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
            loader=loader,
            is_gsi=is_gsi,
            apex=apex,
        )

    def _scan_gsi_apks(self) -> list[ApkInfo]:
        if self._gsi_apks is not None:
            return self._gsi_apks
        result: list[ApkInfo] = []
        for rel, kind, size in self.gsi.entries():
            if kind != "file" or not rel.endswith(".apk"):
                continue
            info = self._apk_info(
                "system",
                rel,
                size,
                lambda rel=rel: self.gsi.read_bytes(rel),
                is_gsi=True,
            )
            if info is None:
                continue
            if rel.endswith("framework-res.apk") or rel == "framework-res.apk":
                self._framework = info
            result.append(info)
        self._gsi_apks = result
        self._gsi_packages = {
            info.manifest.package: info
            for info in result
            if info.manifest.package
        }
        return result

    def _scan_apex_packages(self) -> None:
        if self._apex_scanned:
            return
        self._apex_scanned = True
        if self._gsi_packages is None:
            self._scan_gsi_apks()
        assert self._gsi_packages is not None
        apexes = [
            (rel, size)
            for rel, kind, size in self.gsi.entries()
            if kind == "file"
            and rel.endswith(".apex")
            and (rel.startswith("system/apex/") or rel.startswith("apex/"))
        ]
        if not apexes:
            return
        self._apex_temp = Path(
            tempfile.mkdtemp(prefix="stock-cleanup-apex-", dir=str(self.work))
        )
        for index, (rel, size) in enumerate(apexes):
            try:
                data = self.gsi.read_bytes(rel)
                with zipfile.ZipFile(io.BytesIO(data)) as archive:
                    names = [
                        name
                        for name in archive.namelist()
                        if name == "apex_payload.img"
                        or name.endswith("/apex_payload.img")
                    ]
                    if not names:
                        continue
                    payload = archive.read(names[0])
                payload_path = self._apex_temp / f"{index}.img"
                payload_path.write_bytes(payload)
                try:
                    with _ImageView(f"system/{rel}", payload_path, self.log) as image:
                        for apk_rel, apk_kind, apk_size in image.entries():
                            if apk_kind != "file" or not apk_rel.endswith(".apk"):
                                continue
                            try:
                                apk_data = image.read_bytes(apk_rel)
                                manifest = parse_apk_manifest(apk_data)
                            except Exception:
                                continue
                            package = manifest.package
                            if package and package not in self._gsi_packages:
                                apk_path = self._materialize(apk_data)
                                self._gsi_packages[package] = ApkInfo(
                                    partition="system",
                                    rel=f"{rel}!{apk_rel}",
                                    manifest=manifest,
                                    size=apk_size,
                                    loader=lambda apk_path=apk_path: apk_path.read_bytes(),
                                    is_gsi=True,
                                    apex=rel,
                                )
                finally:
                    payload_path.unlink(missing_ok=True)
            except Exception as error:
                self.plan.warnings.append(
                    f"system/{rel}: cannot inspect APEX ({error})"
                )

    def resolve_gsi_package(self, package: str) -> ApkInfo | None:
        self._scan_gsi_apks()
        assert self._gsi_packages is not None
        if package in self._gsi_packages:
            return self._gsi_packages[package]
        self._scan_apex_packages()
        return self._gsi_packages.get(package)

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

    def dump_resources(self, info: ApkInfo) -> set[tuple[str, str]] | None:
        if not self.aapt2:
            return None
        key = f"{info.partition}:{info.rel}"
        if key in self._resource_cache:
            return self._resource_cache[key]
        path: Path | None = None
        result = None
        try:
            path = self._materialize(info.loader())
            result = subprocess.run(
                [self.aapt2, "dump", "resources", str(path)],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
        except Exception as error:
            self.plan.warnings.append(
                f"{info.partition}/{info.rel}: cannot dump resources ({error})"
            )
        finally:
            if path is not None:
                path.unlink(missing_ok=True)
        resources: set[tuple[str, str]] | None = None
        if result is not None:
            if result.returncode != 0:
                detail = (result.stderr or result.stdout).strip()
                self.plan.warnings.append(
                    f"{info.partition}/{info.rel}: aapt2 dump resources failed: "
                    f"{detail[-500:]}"
                )
            else:
                resources = set()
                for line in result.stdout.splitlines():
                    match = re.match(
                        r"\s*resource\s+0x[0-9a-fA-F]+\s+([^/\s]+)/([^\s]+)",
                        line,
                    )
                    if match:
                        resources.add((match.group(1), match.group(2)))
        self._resource_cache[key] = resources
        return resources

    def apk_cert(self, info: ApkInfo) -> str | None:
        if not self.apksigner:
            return None
        key = f"{info.partition}:{info.rel}"
        if key in self._cert_cache:
            return self._cert_cache[key]
        path: Path | None = None
        try:
            path = self._materialize(info.loader())
            result = subprocess.run(
                [self.apksigner, "verify", "--print-certs", str(path)],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            cert = None
            if result.returncode == 0:
                match = re.search(
                    r"certificate SHA-256 digest:\s*([0-9a-fA-F]+)",
                    result.stdout,
                )
                if match:
                    cert = match.group(1).lower()
        except Exception:
            cert = None
        finally:
            if path is not None:
                path.unlink(missing_ok=True)
        self._cert_cache[key] = cert
        return cert

    def provided_libraries(self) -> set[str] | None:
        if self._libraries is not None:
            return self._libraries
        libraries: set[str] = set()
        files = 0
        for image in [self.gsi, *self.stock.values()]:
            for rel, kind, _size in image.entries():
                if kind != "file" or not rel.endswith(".xml"):
                    continue
                if "/etc/permissions/" not in "/" + rel and not rel.startswith(
                    "etc/permissions/"
                ):
                    continue
                try:
                    root = ET.fromstring(image.read_bytes(rel))
                except Exception:
                    continue
                files += 1
                for element in root.iter():
                    if element.tag.split("}")[-1] != "library":
                        continue
                    name = element.attrib.get("name")
                    if name:
                        libraries.add(name)
        self._libraries = libraries if files else None
        return self._libraries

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

    def _collect_unusable_apks(
        self, apks: list[ApkInfo]
    ) -> list[ApkInfo]:
        removed: list[ApkInfo] = []
        libraries = self.provided_libraries()
        framework_cert: str | None | bool = False
        for info in apks:
            manifest = info.manifest
            reason: str | None = None
            if (
                manifest.min_sdk is not None
                and self.gsi_sdk is not None
                and manifest.min_sdk > self.gsi_sdk
            ):
                reason = (
                    f"minSdkVersion {manifest.min_sdk} is newer than "
                    f"GSI SDK {self.gsi_sdk}"
                )
            if reason is None and manifest.uses_libraries and libraries is not None:
                missing = [
                    name
                    for name, required in manifest.uses_libraries
                    if required and name not in libraries
                ]
                if missing:
                    reason = "requires missing shared library: " + ", ".join(
                        sorted(missing)
                    )
            if reason is None and manifest.shared_user_id:
                if manifest.shared_user_id.startswith("android.uid."):
                    if self.apksigner:
                        if framework_cert is False:
                            self._scan_gsi_apks()
                            framework_cert = (
                                self.apk_cert(self._framework)
                                if self._framework is not None
                                else None
                            )
                        cert = self.apk_cert(info)
                        if (
                            cert
                            and isinstance(framework_cert, str)
                            and cert != framework_cert
                        ):
                            reason = (
                                f"sharedUserId {manifest.shared_user_id} conflicts "
                                "with the GSI platform signature"
                            )
            if reason is None and manifest.package:
                target = self.resolve_gsi_package(manifest.package)
                if target is not None and self.apksigner:
                    cert = self.apk_cert(info)
                    target_cert = self.apk_cert(target)
                    if (
                        cert
                        and target_cert
                        and cert != target_cert
                        and manifest.version_code is not None
                        and target.manifest.version_code is not None
                        and manifest.version_code <= target.manifest.version_code
                    ):
                        reason = (
                            "package also exists in the GSI with a different "
                            "signature and is shadowed"
                        )
            if reason is not None:
                removed.append(info)
                self.plan.items.append(
                    CleanupItem(
                        partition=info.partition,
                        path=info.rel,
                        category="apk",
                        reason=reason,
                        size=info.size,
                    )
                )
        return removed

    def _collect_overlays(
        self,
        overlays: list[ApkInfo],
        removed_packages: set[str],
    ) -> None:
        if not self.aapt2:
            self.plan.warnings.append(
                "aapt2 not found; overlay resource checks were skipped"
            )
        for info in overlays:
            manifest = info.manifest
            target = manifest.overlay_target
            if not target:
                continue
            target_info: ApkInfo | None = None
            if target == "android":
                self._scan_gsi_apks()
                target_info = self._framework
            else:
                if target not in removed_packages:
                    target_info = self.resolve_gsi_package(target)
                if target_info is None and target not in removed_packages:
                    for other in self.stock_apks_cache:
                        if (
                            other.manifest.package == target
                            and other.partition + ":" + other.rel
                            not in {
                                item.partition + ":" + item.path
                                for item in self.plan.items
                            }
                        ):
                            target_info = other
                            break
            if target_info is None:
                self.plan.items.append(
                    CleanupItem(
                        partition=info.partition,
                        path=info.rel,
                        category="overlay",
                        reason=(
                            f"overlay target package {target!r} is not present "
                            "in the GSI or retained stock partitions"
                        ),
                        size=info.size,
                    )
                )
                continue
            if not manifest.overlay_static or not self.aapt2:
                continue
            overlay_resources = self.dump_resources(info)
            if not overlay_resources:
                continue
            target_resources = self.dump_resources(target_info)
            if not target_resources:
                continue
            if overlay_resources.isdisjoint(target_resources):
                self.plan.items.append(
                    CleanupItem(
                        partition=info.partition,
                        path=info.rel,
                        category="overlay",
                        reason=(
                            "all overlaid resources are absent from target "
                            f"{target!r} in the GSI"
                        ),
                        size=info.size,
                    )
                )

    def _available_entries(self) -> dict[str, set[str]]:
        result: dict[str, set[str]] = {}
        for name, image in [("system", self.gsi), *sorted(self.stock.items())]:
            result[name] = {rel for rel, _kind, _size in image.entries()}
        return result

    def _runtime_path_exists(
        self, target: str, entries: dict[str, set[str]]
    ) -> bool:
        target = posixpath.normpath(target)
        if target.startswith("/apex/"):
            # APEX payloads are mounted at runtime and are not part of the
            # GSI system image tree.
            return True
        if target.startswith("/system/"):
            rel = target[len("/system/") :]
            return (
                f"system/{rel}" in entries.get("system", set())
                or rel in entries.get("system", set())
            )
        if target.startswith("/product/"):
            rel = target[len("/product/") :]
            return (
                f"product/{rel}" in entries.get("system", set())
                or f"system/product/{rel}" in entries.get("system", set())
            )
        if target.startswith("/system_ext/"):
            rel = target[len("/system_ext/") :]
            return (
                f"system_ext/{rel}" in entries.get("system", set())
                or f"system/system_ext/{rel}" in entries.get("system", set())
            )
        for partition in ("vendor", "odm", "vendor_dlkm"):
            prefix = f"/{partition}/"
            if target.startswith(prefix):
                rel = target[len(prefix) :]
                return rel in entries.get(partition, set())
        return False

    def _elf_dependencies(
        self, data: bytes
    ) -> tuple[str | None, list[str], int] | None:
        """Return (interp, needed, elf_type) for a little/big-endian ELF."""

        if len(data) < 52 or data[:4] != b"\x7fELF":
            return None
        elf_class = data[4]
        elf_data = data[5]
        if elf_class not in (1, 2) or elf_data not in (1, 2):
            return None
        endian = "<" if elf_data == 1 else ">"
        try:
            elf_type = struct.unpack_from(endian + "H", data, 16)[0]
            if elf_class == 2:
                if len(data) < 64:
                    return None
                e_phoff = struct.unpack_from(endian + "Q", data, 32)[0]
                e_phentsize, e_phnum = struct.unpack_from(endian + "HH", data, 54)
            else:
                e_phoff = struct.unpack_from(endian + "I", data, 28)[0]
                e_phentsize, e_phnum = struct.unpack_from(endian + "HH", data, 42)
        except struct.error:
            return None
        if e_phentsize <= 0 or e_phoff >= len(data):
            return None
        loads: list[tuple[int, int, int]] = []
        interp: str | None = None
        dynamic: tuple[int, int] | None = None
        for index in range(e_phnum):
            base = e_phoff + index * e_phentsize
            if base + e_phentsize > len(data):
                break
            try:
                p_type = struct.unpack_from(endian + "I", data, base)[0]
                if elf_class == 2:
                    p_offset, p_vaddr, _paddr, p_filesz = struct.unpack_from(
                        endian + "QQQQ", data, base + 8
                    )
                else:
                    p_offset, p_vaddr, _paddr, p_filesz = struct.unpack_from(
                        endian + "IIII", data, base + 4
                    )
            except struct.error:
                continue
            if p_type == 1:  # PT_LOAD
                loads.append((p_vaddr, p_offset, p_filesz))
            elif p_type == 2:  # PT_DYNAMIC
                dynamic = (p_offset, p_filesz)
            elif p_type == 3:  # PT_INTERP
                raw = data[p_offset : p_offset + p_filesz]
                interp = raw.split(b"\0", 1)[0].decode("utf-8", "replace")
        needed: list[str] = []
        if dynamic is not None:
            dyn_offset, dyn_size = dynamic
            strtab = 0
            strsz = 0
            needed_offsets: list[int] = []
            entry_size = 16 if elf_class == 2 else 8
            fmt = endian + ("qQ" if elf_class == 2 else "iI")
            pos = dyn_offset
            end = min(len(data), dyn_offset + dyn_size)
            while pos + entry_size <= end:
                tag, value = struct.unpack_from(fmt, data, pos)
                pos += entry_size
                if tag == 0:
                    break
                if tag == 1:
                    needed_offsets.append(value)
                elif tag == 5:
                    strtab = value
                elif tag == 10:
                    strsz = value
            if strtab and strsz:
                str_offset = None
                for vaddr, offset, filesz in loads:
                    if vaddr <= strtab < vaddr + filesz:
                        str_offset = offset + (strtab - vaddr)
                        break
                if str_offset is not None and str_offset < len(data):
                    table = data[str_offset : str_offset + strsz]
                    for item in needed_offsets:
                        if item >= len(table):
                            continue
                        end_item = table.find(b"\0", item)
                        if end_item < 0:
                            end_item = len(table)
                        name = table[item:end_item].decode("utf-8", "replace")
                        if name:
                            needed.append(name)
        return interp, needed, elf_type

    def _collect_lib_bin_candidates(self) -> None:
        entries = self._available_entries()
        available_names: set[str] = set()
        for paths in entries.values():
            for rel in paths:
                available_names.add(posixpath.basename(rel))
        prefixes = ("/vendor/", "/odm/", "/vendor_dlkm/", "/system/")
        count = 0
        total = 0
        elf_scanned = 0
        symlinks_scanned = 0
        for partition in sorted(self.stock):
            image = self.stock[partition]
            for rel, kind, size in image.entries():
                in_lib_bin = rel.startswith("bin/") or rel.startswith("lib/") or rel.startswith("lib64/")
                if kind == "file" and in_lib_bin:
                    count += 1
                    total += size
                    try:
                        data = image.read_bytes(rel)
                    except Exception as error:
                        self.plan.warnings.append(
                            f"{partition}/{rel}: cannot read for ELF check ({error})"
                        )
                        continue
                    info = self._elf_dependencies(data)
                    if info is None:
                        continue
                    elf_scanned += 1
                    interp, needed, _elf_type = info
                    problems: list[str] = []
                    if interp and not self._runtime_path_exists(interp, entries):
                        problems.append(f"DT_INTERP target missing: {interp}")
                    missing_needed = sorted(
                        name for name in needed if posixpath.basename(name) not in available_names
                    )
                    if missing_needed:
                        problems.append(
                            "unresolved DT_NEEDED: " + ", ".join(missing_needed)
                        )
                    if problems:
                        self.plan.candidates.append(
                            CleanupItem(
                                partition=partition,
                                path=rel,
                                category="elf",
                                reason="; ".join(problems),
                                size=size,
                            )
                        )
                if kind != "symlink":
                    continue
                target = image.read_symlink(rel)
                if not target or not target.startswith(prefixes):
                    continue
                symlinks_scanned += 1
                if not self._runtime_path_exists(target, entries):
                    self.plan.candidates.append(
                        CleanupItem(
                            partition=partition,
                            path=rel,
                            category="symlink",
                            reason=f"dangling internal symlink -> {target}",
                            size=0,
                        )
                    )
        self.plan.scanned["lib_bin"] = {
            "files": count,
            "bytes": total,
            "elf_scanned": elf_scanned,
            "symlinks_scanned": symlinks_scanned,
        }
        self.plan.warnings.append(
            "lib/bin files were left untouched: static dependency checks cannot "
            "reliably model APEX, VNDK and linker namespaces"
        )

    def run(self) -> StockCleanupPlan:
        self._scan_gsi_apks()
        stock_apks = self.scan_stock_apks()
        self.stock_apks_cache = stock_apks
        self.plan.scanned["stock_apks"] = len(stock_apks)
        self.plan.scanned["gsi_apks"] = len(self._gsi_apks or [])
        self.plan.items.extend(self._collect_oat())
        apps = [
            info
            for info in stock_apks
            if info.rel.startswith("app/") or info.rel.startswith("priv-app/")
        ]
        overlays = [
            info for info in stock_apks if info.rel.startswith("overlay/")
        ]
        removed_apks = self._collect_unusable_apks(apps + overlays)
        removed_packages = {
            info.manifest.package
            for info in removed_apks
            if info.manifest.package
        }
        self._collect_overlays(
            [info for info in overlays if info not in removed_apks],
            removed_packages,
        )
        self._collect_lib_bin_candidates()
        return self.plan


def detect_stock_cleanup(
    raw_parts: dict[str, Path],
    sizes: dict[str, int],
    skipped: set[str],
    work: Path,
    log: Log,
    gsi_sdk: int | None = None,
) -> StockCleanupPlan:
    """Inspect still-mounted stock partitions for known-invalid files."""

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
    log(f"  GSI system image: {system.name}")

    images: dict[str, _ImageView] = {}
    gsi: _ImageView | None = None
    detector: _Detector | None = None
    try:
        gsi = _ImageView("system", system, log)
        for name, path in sorted(mounted.items()):
            images[name] = _ImageView(name, path, log)
        detector = _Detector(gsi, images, work, log, gsi_sdk)
        plan = detector.run()
    finally:
        if detector is not None:
            detector.close()
        for image in images.values():
            image.close()
        if gsi is not None:
            gsi.close()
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
