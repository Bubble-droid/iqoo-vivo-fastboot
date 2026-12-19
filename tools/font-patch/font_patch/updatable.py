"""Discover PostScript names installed by updatable-font providers."""

from __future__ import annotations

import io
import struct
import zipfile
import xml.etree.ElementTree as ET

from .errors import FontPatchError
from .log import Log
from .sfnt import parse_faces
from .sources import Source

_UPDATE_FONTS_PERMISSION = "android.permission.UPDATE_FONTS"
_XML_TYPE = 0x0003
_STRING_POOL_TYPE = 0x0001
_START_ELEMENT_TYPE = 0x0102
_NO_INDEX = 0xFFFFFFFF
_FONT_EXTENSIONS = (".ttf", ".otf", ".ttc")
_APK_ROOTS = ("app", "priv-app")


def _read_length8(data: bytes, offset: int, end: int) -> tuple[int, int]:
    if offset >= end:
        raise ValueError("truncated string length")
    value = data[offset]
    offset += 1
    if value & 0x80:
        if offset >= end:
            raise ValueError("truncated string length")
        value = ((value & 0x7F) << 8) | data[offset]
        offset += 1
    return value, offset


def _read_string_pool(data: bytes, offset: int, chunk_size: int) -> list[str]:
    if chunk_size < 28:
        raise ValueError("truncated string pool")
    (
        string_count,
        _style_count,
        flags,
        strings_start,
        _styles_start,
    ) = struct.unpack_from("<IIIII", data, offset + 8)
    if string_count > 1_000_000:
        raise ValueError("string pool is too large")
    header_size = struct.unpack_from("<H", data, offset + 2)[0]
    table_end = offset + header_size + string_count * 4
    chunk_end = offset + chunk_size
    strings_base = offset + strings_start
    if table_end > chunk_end or strings_base > chunk_end:
        raise ValueError("string pool is out of bounds")
    utf8 = bool(flags & 0x100)
    values: list[str] = []
    for index in range(string_count):
        relative = struct.unpack_from("<I", data, offset + header_size + index * 4)[0]
        cursor = strings_base + relative
        if cursor >= chunk_end:
            raise ValueError("string is out of bounds")
        if utf8:
            _utf16_length, cursor = _read_length8(data, cursor, chunk_end)
            byte_length, cursor = _read_length8(data, cursor, chunk_end)
            if cursor + byte_length > chunk_end:
                raise ValueError("truncated UTF-8 string")
            values.append(
                data[cursor : cursor + byte_length].decode("utf-8", "replace")
            )
        else:
            if cursor + 2 > chunk_end:
                raise ValueError("truncated UTF-16 string")
            length = struct.unpack_from("<H", data, cursor)[0]
            cursor += 2
            if length & 0x8000:
                if cursor + 2 > chunk_end:
                    raise ValueError("truncated UTF-16 length")
                length = ((length & 0x7FFF) << 16) | struct.unpack_from(
                    "<H", data, cursor
                )[0]
                cursor += 2
            byte_length = length * 2
            if cursor + byte_length > chunk_end:
                raise ValueError("truncated UTF-16 string")
            values.append(
                data[cursor : cursor + byte_length].decode("utf-16-le", "replace")
            )
    return values


def read_manifest_package(data: bytes) -> str | None:
    """Return the package name from a compiled AndroidManifest.xml."""

    if len(data) < 8:
        return None
    chunk_type, header_size, total_size = struct.unpack_from("<HHI", data, 0)
    if chunk_type != _XML_TYPE or header_size < 8 or total_size > len(data):
        return None
    if total_size < header_size:
        return None
    strings: list[str] = []
    offset = header_size
    try:
        while offset + 8 <= total_size:
            xml_type, chunk_header, chunk_size = struct.unpack_from(
                "<HHI", data, offset
            )
            if chunk_size < 8 or offset + chunk_size > total_size:
                break
            if xml_type == _STRING_POOL_TYPE:
                strings = _read_string_pool(data, offset, chunk_size)
            elif xml_type == _START_ELEMENT_TYPE:
                if chunk_size < 36:
                    return None
                (
                    _line,
                    _comment,
                    _namespace,
                    name_index,
                    attr_start,
                    attr_size,
                    attr_count,
                    _id_index,
                    _class_index,
                    _style_index,
                ) = struct.unpack_from("<IIIIHHHHHH", data, offset + 8)
                if name_index >= len(strings):
                    return None
                if strings[name_index] != "manifest" or attr_size < 20:
                    return None
                attrs_offset = offset + 16 + attr_start
                if attrs_offset + attr_count * attr_size > offset + chunk_size:
                    return None
                for index in range(attr_count):
                    attr = attrs_offset + index * attr_size
                    (
                        _attr_ns,
                        attr_name,
                        raw_value,
                        _typed_size,
                        _res0,
                        value_type,
                        value_data,
                    ) = struct.unpack_from("<IIIHBBI", data, attr)
                    if attr_name >= len(strings):
                        continue
                    if strings[attr_name] != "package":
                        continue
                    if raw_value != _NO_INDEX and raw_value < len(strings):
                        return strings[raw_value]
                    if value_type == 0x3 and value_data < len(strings):
                        return strings[value_data]
                    return None
                return None
            offset += chunk_size
    except (struct.error, IndexError, ValueError):
        return None
    return None


def _updater_packages(source: Source, log: Log) -> set[str]:
    packages: set[str] = set()
    for partition in source.partitions.values():
        root = partition.path("etc/permissions")
        if not partition.tree.is_dir(root):
            continue
        try:
            entries = partition.tree.listdir(root)
        except (OSError, KeyError, NotADirectoryError, FontPatchError):
            continue
        for name in sorted(entries):
            if not name.lower().endswith(".xml"):
                continue
            path = f"{root}/{name}"
            if not partition.tree.is_file(path):
                continue
            try:
                raw = partition.tree.read_file(path)
                xml = ET.fromstring(raw)
            except (
                OSError,
                KeyError,
                ValueError,
                ET.ParseError,
                FontPatchError,
            ) as error:
                log.debug(f"  cannot read permission file {path}: {error}")
                continue
            for element in _update_font_permission_elements(xml):
                package = element.get("package")
                if not package:
                    continue
                if any(
                    child.tag == "permission"
                    and child.get("name") == _UPDATE_FONTS_PERMISSION
                    for child in element
                ):
                    packages.add(package)
    return packages


def _update_font_permission_elements(xml: ET.Element):
    if xml.tag == "privapp-permissions":
        yield xml
        return
    if xml.tag != "permissions":
        return
    for child in xml:
        if child.tag == "privapp-permissions":
            yield child


def _walk_apks(partition, root: str) -> list[str]:
    if not partition.tree.is_dir(root):
        return []
    found: list[str] = []
    stack = [(root, 0)]
    while stack:
        current, depth = stack.pop()
        try:
            entries = partition.tree.listdir(current)
        except (OSError, KeyError, NotADirectoryError, FontPatchError):
            continue
        for name in sorted(entries, reverse=True):
            path = f"{current}/{name}"
            if partition.tree.is_dir(path):
                if depth < 5:
                    stack.append((path, depth + 1))
            elif (
                partition.tree.is_file(path)
                and name.lower().endswith(".apk")
            ):
                found.append(path)
    return sorted(found)


def _discover_device_updatable_names(
    source: Source,
    packages: set[str],
    tree,
    log: Log,
) -> list[str]:
    names: set[str] = set()
    for package in sorted(packages):
        try:
            apk_paths = tree.package_apk_paths(package)
        except (OSError, FontPatchError) as error:
            log.warn(f"cannot query APK path for {package}: {error}")
            continue
        if not apk_paths:
            log.debug(f"  update-fonts package {package}: no APK path")
            continue
        for apk_path in apk_paths:
            try:
                members = tree.zip_entries(apk_path)
            except (OSError, FontPatchError) as error:
                log.warn(f"cannot list APK {apk_path}: {error}")
                continue
            for member in members:
                lower = member.lower()
                if not lower.startswith("assets/"):
                    continue
                if not lower.endswith(_FONT_EXTENSIONS):
                    continue
                try:
                    font_data = tree.zip_member(apk_path, member)
                    faces = parse_faces(font_data)
                except (OSError, FontPatchError) as error:
                    log.warn(
                        f"cannot read font asset {apk_path}:{member}: {error}"
                    )
                    continue
                for face in faces:
                    for name in face.post_script_names():
                        names.add(name)
                        log.debug(
                            f"    updatable font {name}: {apk_path}:{member}"
                        )
    return sorted(names)


def discover_updatable_font_names(source: Source, log: Log) -> list[str]:
    """Return PostScript names from APKs allowed to call updateFont."""

    packages = _updater_packages(source, log)
    if not packages:
        return []
    log.debug("  update-fonts packages: " + ", ".join(sorted(packages)))
    if source.device is not None:
        tree = None
        for partition in source.partitions.values():
            if hasattr(partition.tree, "package_apk_paths"):
                tree = partition.tree
                break
        if tree is not None:
            return _discover_device_updatable_names(source, packages, tree, log)
    names: set[str] = set()
    for partition in source.partitions.values():
        for root_name in _APK_ROOTS:
            root = partition.path(root_name)
            for apk_path in _walk_apks(partition, root):
                try:
                    payload = partition.tree.read_file(apk_path)
                except (OSError, KeyError, FontPatchError) as error:
                    log.debug(f"  cannot read APK {apk_path}: {error}")
                    continue
                try:
                    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
                        try:
                            manifest = archive.read("AndroidManifest.xml")
                        except KeyError:
                            continue
                        package = read_manifest_package(manifest)
                        if package not in packages:
                            continue
                        log.debug(f"  update-fonts provider {package}: {apk_path}")
                        for member in archive.namelist():
                            lower = member.lower()
                            if not lower.startswith("assets/"):
                                continue
                            if not lower.endswith(_FONT_EXTENSIONS):
                                continue
                            try:
                                font_data = archive.read(member)
                                faces = parse_faces(font_data)
                            except (
                                KeyError,
                                OSError,
                                zipfile.BadZipFile,
                                FontPatchError,
                            ) as error:
                                log.warn(
                                    f"cannot read font asset {apk_path}:{member}: "
                                    f"{error}"
                                )
                                continue
                            for face in faces:
                                for name in face.post_script_names():
                                    names.add(name)
                                    log.debug(
                                        f"    updatable font {name}: "
                                        f"{apk_path}:{member}"
                                    )
                except (OSError, zipfile.BadZipFile, FontPatchError) as error:
                    log.debug(f"  cannot inspect APK {apk_path}: {error}")
    return sorted(names)
