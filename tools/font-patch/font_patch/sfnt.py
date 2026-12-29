"""Minimal sfnt / TTC reader and writer used by the font patch tool.

The tool must work without third-party Python packages, so this module only
implements the parts it needs: table directories, ``cmap`` coverage,
``fvar`` axes, ``name`` records, checksums, single-face extraction and TTC
wrapping.
"""

from __future__ import annotations

import struct
import sys
from array import array
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .errors import FontPatchError

_SFNT_VERSIONS = (b"\x00\x01\x00\x00", b"OTTO", b"true", b"typ1")
_NAME_IDENTITY = {1, 2, 3, 4, 6, 16, 17, 18, 20, 21, 22}
# The highest positive 16.16 fixed-point value accepted by Android's font
# updater (head.fontRevision is a signed 32-bit fixed-point field).
MAX_FONT_REVISION = 0x7FFFFFFF


def _u16(data: bytes, offset: int) -> int:
    if offset + 2 > len(data):
        raise FontPatchError("truncated font table")
    return struct.unpack_from(">H", data, offset)[0]


def _u32(data: bytes, offset: int) -> int:
    if offset + 4 > len(data):
        raise FontPatchError("truncated font table")
    return struct.unpack_from(">I", data, offset)[0]


def fixed_to_float(value: int) -> float:
    return value / 65536.0


def table_checksum(data: bytes) -> int:
    padded = data + b"\0" * ((4 - len(data) % 4) % 4)
    words = array("I")
    if words.itemsize == 4:
        words.frombytes(padded)
        if sys.byteorder == "little":
            words.byteswap()
        return sum(words) & 0xFFFFFFFF
    total = 0
    for offset in range(0, len(padded), 4):
        total = (total + int.from_bytes(padded[offset : offset + 4], "big")) & 0xFFFFFFFF
    return total


@dataclass
class TableRecord:
    tag: str
    checksum: int
    offset: int
    length: int


@dataclass
class NameRecord:
    platform: int
    encoding: int
    language: int
    name_id: int
    value: bytes


@dataclass
class Axis:
    tag: str
    minimum: float
    default: float
    maximum: float
    flags: int
    name_id: int


@dataclass
class Cmap:
    # ``None`` means the font has a cmap but this tool cannot parse it.
    segments: list[tuple[int, int, int, int]] | None = None
    groups: list[tuple[int, int, int]] | None = None
    glyph_array: dict[int, int] | None = None

    def supports(self, codepoint: int) -> bool | None:
        if self.groups is not None:
            for start, end, glyph in self.groups:
                if start <= codepoint <= end:
                    return glyph + (codepoint - start) != 0
            return False
        if self.glyph_array is not None:
            return self.glyph_array.get(codepoint, 0) != 0
        if self.segments is not None:
            for start, end, delta, range_offset in self.segments:
                if not start <= codepoint <= end:
                    continue
                # ``range_offset`` here is already relative to the segment's
                # idRangeOffset word index.
                if range_offset == 0:
                    return ((codepoint + delta) & 0xFFFF) != 0
                index = range_offset + (codepoint - start)
                if 0 <= index < len(self._format4_glyphs):
                    return self._format4_glyphs[index] != 0
                return False
            return False
        return None

    # Filled by _parse_cmap_format4; kept out of the constructor to keep the
    # dataclass simple.
    _format4_glyphs: list[int] = field(default_factory=list, repr=False)


@dataclass
class Face:
    container: bytes
    base: int
    version: bytes
    records: dict[str, TableRecord]
    axes: dict[str, Axis] = field(default_factory=dict)
    cmap: Cmap | None = None

    def table(self, tag: str) -> bytes | None:
        record = self.records.get(tag)
        if record is None:
            return None
        start = record.offset
        end = start + record.length
        if start < 0 or end > len(self.container):
            raise FontPatchError(f"font table {tag!r} is out of bounds")
        return self.container[start:end]

    def has_codepoint(self, codepoint: int) -> bool | None:
        if self.cmap is None:
            return None
        return self.cmap.supports(codepoint)

    def name_records(self) -> list[NameRecord]:
        data = self.table("name")
        if not data:
            return []
        return _parse_name_records(data)

    def family_name(self) -> str | None:
        records = self.name_records()
        if not records:
            return None
        preferred = []
        for record in records:
            if record.name_id not in (16, 1):
                continue
            score = 0
            if record.name_id == 16:
                score -= 10
            if record.platform == 3 and record.language == 0x409:
                score -= 5
            elif record.platform == 3 and record.language == 0:
                score -= 4
            preferred.append((score, record))
        if not preferred:
            return None
        preferred.sort(key=lambda item: item[0])
        return _decode_name(preferred[0][1])

    def post_script_names(self) -> list[str]:
        names = {
            _decode_name(record)
            for record in self.name_records()
            if record.name_id == 6
        }
        return sorted(name for name in names if name)

    def font_revision(self) -> int:
        data = self.table("head")
        if not data or len(data) < 8:
            raise FontPatchError("font head table is missing or truncated")
        return _u32(data, 4)


def _decode_name(record: NameRecord) -> str:
    if record.platform in (0, 3):
        try:
            return record.value.decode("utf-16-be").strip("\0")
        except UnicodeDecodeError:
            pass
    try:
        return record.value.decode("latin-1").strip("\0")
    except UnicodeDecodeError:
        return ""


def _parse_name_records(data: bytes) -> list[NameRecord]:
    if len(data) < 6:
        return []
    _format, count, string_offset = struct.unpack_from(">HHH", data, 0)
    if count > 4096:
        raise FontPatchError("font name table has too many records")
    if 6 + count * 12 > len(data):
        raise FontPatchError("truncated font name table")
    records: list[NameRecord] = []
    for index in range(count):
        base = 6 + index * 12
        platform, encoding, language, name_id, length, offset = struct.unpack_from(
            ">HHHHHH", data, base
        )
        start = string_offset + offset
        end = start + length
        if start < 0 or end > len(data):
            continue
        records.append(
            NameRecord(platform, encoding, language, name_id, data[start:end])
        )
    return records


def _parse_fvar(data: bytes) -> dict[str, Axis]:
    if len(data) < 16:
        return {}
    _version, axes_offset, _reserved, axis_count, axis_size = struct.unpack_from(
        ">IHHHH", data, 0
    )
    if axis_size < 20 or axis_count > 256:
        return {}
    if axes_offset + axis_count * axis_size > len(data):
        return {}
    axes: dict[str, Axis] = {}
    for index in range(axis_count):
        base = axes_offset + index * axis_size
        tag = data[base : base + 4].decode("latin-1")
        minimum, default, maximum = struct.unpack_from(">iii", data, base + 4)
        flags, name_id = struct.unpack_from(">HH", data, base + 16)
        axes[tag] = Axis(
            tag=tag,
            minimum=fixed_to_float(minimum),
            default=fixed_to_float(default),
            maximum=fixed_to_float(maximum),
            flags=flags,
            name_id=name_id,
        )
    return axes


def _parse_cmap(data: bytes) -> Cmap | None:
    if len(data) < 4:
        return None
    _version, count = struct.unpack_from(">HH", data, 0)
    best: tuple[int, int] | None = None
    for index in range(count):
        base = 4 + index * 8
        if base + 8 > len(data):
            break
        platform, encoding, offset = struct.unpack_from(">HHI", data, base)
        score = {
            (3, 10): 0,
            (0, 6): 1,
            (0, 4): 2,
            (3, 1): 3,
            (0, 3): 4,
            (0, 0): 5,
        }.get((platform, encoding))
        if score is None:
            continue
        if best is None or score < best[0]:
            best = (score, offset)
    if best is None:
        return None
    return _parse_cmap_subtable(data, best[1])


def _parse_cmap_subtable(data: bytes, offset: int) -> Cmap | None:
    if offset + 2 > len(data):
        return None
    fmt = struct.unpack_from(">H", data, offset)[0]
    if fmt == 12:
        if offset + 16 > len(data):
            return None
        _fmt, _reserved, length, _language, count = struct.unpack_from(
            ">HHIII", data, offset
        )
        if offset + length > len(data):
            return None
        groups = []
        for index in range(count):
            base = offset + 16 + index * 12
            if base + 12 > offset + length:
                break
            start, end, glyph = struct.unpack_from(">III", data, base)
            if start > end or glyph > 0xFFFF:
                continue
            groups.append((start, end, glyph))
        return Cmap(groups=groups)
    if fmt == 4:
        if offset + 14 > len(data):
            return None
        _fmt, length, _language, seg_x2 = struct.unpack_from(">HHHH", data, offset)
        seg_count = seg_x2 // 2
        if seg_count <= 0 or seg_count > 0x4000:
            return None
        end_offset = offset + 14
        start_offset = end_offset + seg_x2 + 2
        delta_offset = start_offset + seg_x2
        range_offset = delta_offset + seg_x2
        if range_offset + seg_x2 > offset + length:
            return None
        ends = struct.unpack_from(f">{seg_count}H", data, end_offset)
        starts = struct.unpack_from(f">{seg_count}H", data, start_offset)
        deltas = struct.unpack_from(f">{seg_count}h", data, delta_offset)
        ranges = struct.unpack_from(f">{seg_count}H", data, range_offset)
        segments = []
        glyphs: list[int] = []
        for index in range(seg_count):
            start = starts[index]
            end = ends[index]
            if start > end:
                continue
            # idRangeOffset is a byte offset from its own position to the
            # glyphIdArray entry for ``start``. Express it as an index into
            # the contiguous glyph array so ``supports`` stays simple.
            raw = ranges[index]
            if raw == 0:
                glyph_index = 0
            else:
                # ``raw`` is relative to this segment's own idRangeOffset
                # word, so the prefix must include the segment position.
                glyph_index = (raw // 2) - seg_count + index
            segments.append((start, end, deltas[index], glyph_index))
        # The glyphIdArray follows idRangeOffset; collect it once and let the
        # segment records index into it.
        glyph_start = range_offset + seg_x2
        glyph_end = offset + length
        if glyph_start < glyph_end:
            usable = (glyph_end - glyph_start) // 2
            glyphs = list(struct.unpack_from(f">{usable}H", data, glyph_start))
        cmap = Cmap(segments=segments)
        cmap._format4_glyphs = glyphs
        return cmap
    if fmt == 6:
        if offset + 10 > len(data):
            return None
        _fmt, length, _language, first, count = struct.unpack_from(
            ">HHHHH", data, offset
        )
        if offset + length > len(data):
            return None
        values = {}
        for index in range(count):
            base = offset + 10 + index * 2
            if base + 2 > offset + length:
                break
            values[first + index] = struct.unpack_from(">H", data, base)[0]
        return Cmap(glyph_array=values)
    if fmt == 0:
        if offset + 262 > len(data):
            return None
        values = {
            index: data[offset + 6 + index] for index in range(256)
        }
        return Cmap(glyph_array=values)
    return None


def parse_face(data: bytes, base: int = 0) -> Face:
    if base < 0 or base + 12 > len(data):
        raise FontPatchError("truncated sfnt header")
    version = data[base : base + 4]
    if version not in _SFNT_VERSIONS:
        raise FontPatchError(f"unsupported sfnt version {version!r}")
    num_tables = _u16(data, base + 4)
    if num_tables < 1 or num_tables > 512:
        raise FontPatchError(f"invalid sfnt table count {num_tables}")
    directory_end = base + 12 + num_tables * 16
    if directory_end > len(data):
        raise FontPatchError("truncated sfnt table directory")
    records: dict[str, TableRecord] = {}
    for index in range(num_tables):
        record_base = base + 12 + index * 16
        tag = data[record_base : record_base + 4].decode("latin-1")
        checksum, offset, length = struct.unpack_from(
            ">III", data, record_base + 4
        )
        if offset < 0 or length < 0 or offset + length > len(data):
            raise FontPatchError(f"font table {tag!r} is out of bounds")
        if tag in records:
            raise FontPatchError(f"duplicate font table {tag!r}")
        records[tag] = TableRecord(tag, checksum, offset, length)
    face = Face(container=data, base=base, version=version, records=records)
    fvar = face.table("fvar")
    if fvar:
        face.axes = _parse_fvar(fvar)
    cmap = face.table("cmap")
    if cmap:
        face.cmap = _parse_cmap(cmap)
    return face


def parse_faces(data: bytes) -> list[Face]:
    """Return every face in an sfnt or TTC container."""

    if len(data) < 4:
        raise FontPatchError("font file is too small")
    if data[:4] != b"ttcf":
        return [parse_face(data, 0)]
    if len(data) < 12:
        raise FontPatchError("truncated TTC header")
    _version = _u32(data, 4)
    count = _u32(data, 8)
    if count < 1 or count > 256:
        raise FontPatchError(f"invalid TTC face count {count}")
    if 12 + count * 4 > len(data):
        raise FontPatchError("truncated TTC face offsets")
    offsets = [_u32(data, 12 + index * 4) for index in range(count)]
    faces = []
    for offset in offsets:
        if offset >= len(data):
            raise FontPatchError("TTC face offset is out of bounds")
        faces.append(parse_face(data, offset))
    return faces


def load_faces(path: Path) -> list[Face]:
    try:
        data = path.read_bytes()
    except OSError as error:
        raise FontPatchError(f"cannot read font {path}: {error}") from error
    return parse_faces(data)


def build_sfnt(version: bytes, tables: dict[str, bytes]) -> bytes:
    """Build a standalone sfnt from a table map with correct checksums."""

    if version not in _SFNT_VERSIONS:
        raise FontPatchError(f"unsupported sfnt version {version!r}")
    tags = sorted(tables, key=lambda tag: tag.encode("latin-1"))
    count = len(tags)
    if count < 1 or count > 512:
        raise FontPatchError(f"invalid sfnt table count {count}")
    entry_selector = 0
    while (1 << (entry_selector + 1)) <= count:
        entry_selector += 1
    search_range = (1 << entry_selector) * 16
    range_shift = count * 16 - search_range

    header = struct.pack(
        ">4sHHHH", version, count, search_range, entry_selector, range_shift
    )
    offset = 12 + count * 16
    records = b""
    payload = b""
    head_offset: int | None = None
    layout: list[tuple[str, bytes, int, int]] = []
    for tag in tags:
        original = tables[tag]
        data = original
        if tag == "head":
            if len(data) < 12:
                raise FontPatchError("font head table is too short")
            data = data[:8] + b"\0\0\0\0" + data[12:]
        checksum = table_checksum(data)
        padding = b"\0" * ((4 - len(data) % 4) % 4)
        entries: list[tuple[str, bytes, int, int]] = []
        if tag == "head":
            head_offset = offset
        records += struct.pack(
            ">4sIII", tag.encode("latin-1"), checksum, offset, len(original)
        )
        payload += data + padding
        offset += len(data) + len(padding)
        layout.append((tag, original, checksum, 0))

    font = bytearray(header + records + payload)
    if head_offset is not None:
        total = table_checksum(bytes(font))
        adjustment = (0xB1B0AFBA - total) & 0xFFFFFFFF
        struct.pack_into(">I", font, head_offset + 8, adjustment)
    return bytes(font)


def extract_face(face: Face) -> bytes:
    tables = {}
    for tag in face.records:
        data = face.table(tag)
        if data is None:
            continue
        tables[tag] = data
    return build_sfnt(face.version, tables)


def _find_head_record(
    data: bytes, base: int
) -> tuple[int, int, int]:
    """Return ``(record_offset, table_offset, table_length)`` for ``head``."""

    if base < 0 or base + 12 > len(data):
        raise FontPatchError("truncated sfnt header")
    num_tables = _u16(data, base + 4)
    if num_tables < 1 or num_tables > 512:
        raise FontPatchError(f"invalid sfnt table count {num_tables}")
    end = base + 12 + num_tables * 16
    if end > len(data):
        raise FontPatchError("truncated sfnt table directory")
    for index in range(num_tables):
        record = base + 12 + index * 16
        if data[record : record + 4] != b"head":
            continue
        _checksum, offset, length = struct.unpack_from(">III", data, record + 4)
        if offset + length > len(data) or length < 12:
            raise FontPatchError("font head table is missing or truncated")
        return record, offset, length
    raise FontPatchError("font has no head table")


def read_font_revision(data: bytes) -> int:
    """Read the raw ``head.fontRevision`` value from an sfnt or first TTC face."""

    if len(data) < 12:
        raise FontPatchError("font file is too small")
    base = 0
    if data[:4] == b"ttcf":
        _version = _u32(data, 4)
        count = _u32(data, 8)
        if count < 1 or 12 + count * 4 > len(data):
            raise FontPatchError("invalid TTC face count")
        base = _u32(data, 12)
    else:
        if data[:4] not in _SFNT_VERSIONS:
            raise FontPatchError("unsupported sfnt version")
    _record, offset, _length = _find_head_record(data, base)
    return _u32(data, offset + 4)


def set_font_revision(data: bytes, revision: int = MAX_FONT_REVISION) -> bytes:
    """Return an sfnt with ``head.fontRevision`` replaced and checksums fixed."""

    if revision < 0 or revision > 0xFFFFFFFF:
        raise FontPatchError(f"invalid font revision: {revision}")
    if len(data) < 12 or data[:4] == b"ttcf" or data[:4] not in _SFNT_VERSIONS:
        raise FontPatchError("set_font_revision requires a standalone sfnt")
    record, offset, length = _find_head_record(data, 0)
    font = bytearray(data)
    struct.pack_into(">I", font, offset + 4, revision)
    # The head table checksum covers checkSumAdjustment as zero.
    struct.pack_into(">I", font, offset + 8, 0)
    head_checksum = table_checksum(bytes(font[offset : offset + length]))
    struct.pack_into(">I", font, record + 4, head_checksum)
    total = table_checksum(bytes(font))
    adjustment = (0xB1B0AFBA - total) & 0xFFFFFFFF
    struct.pack_into(">I", font, offset + 8, adjustment)
    return bytes(font)


def set_ttc_font_revision(data: bytes, revision: int = MAX_FONT_REVISION) -> bytes:
    """Return a TTC with every face's ``head.fontRevision`` updated.

    TTC faces commonly share tables, so each distinct ``head`` table is
    updated once and every face directory record that points to it is fixed.
    ``head.checkSumAdjustment`` is left at zero: Android only relies on the
    revision value and a collection-wide checksum adjustment is not portable
    across face offsets.
    """

    if revision < 0 or revision > 0xFFFFFFFF:
        raise FontPatchError(f"invalid font revision: {revision}")
    if len(data) < 12 or data[:4] != b"ttcf":
        raise FontPatchError("set_ttc_font_revision requires a TTC")
    count = _u32(data, 8)
    if count < 1 or count > 64 or 12 + count * 4 > len(data):
        raise FontPatchError("invalid TTC face count")
    offsets = [_u32(data, 12 + index * 4) for index in range(count)]
    font = bytearray(data)
    heads: dict[int, tuple[int, int]] = {}
    records: list[tuple[int, int]] = []
    for base in offsets:
        record, offset, length = _find_head_record(data, base)
        records.append((record, offset))
        if offset in heads:
            continue
        struct.pack_into(">I", font, offset + 4, revision)
        struct.pack_into(">I", font, offset + 8, 0)
        checksum = table_checksum(bytes(font[offset : offset + length]))
        heads[offset] = (length, checksum)
    for record, offset in records:
        _length, checksum = heads[offset]
        struct.pack_into(">I", font, record + 4, checksum)
    return bytes(font)


def iter_cmap_ranges(cmap: Cmap) -> list[tuple[int, int, int]]:
    """Return ``(start, end, first_glyph)`` runs with consecutive glyph IDs."""

    ranges: list[tuple[int, int, int]] = []

    def add(start: int, end: int, glyph: int) -> None:
        if start > end or glyph <= 0:
            return
        if ranges:
            prev_start, prev_end, prev_glyph = ranges[-1]
            if (
                start == prev_end + 1
                and glyph == prev_glyph + (start - prev_start)
            ):
                ranges[-1] = (prev_start, end, prev_glyph)
                return
        ranges.append((start, end, glyph))

    def add_run(start: int, end: int, glyph_at: Callable[[int], int]) -> None:
        run_start = None
        run_glyph = 0
        for codepoint in range(start, end + 1):
            glyph = glyph_at(codepoint)
            if glyph <= 0 or glyph > 0xFFFF:
                if run_start is not None:
                    add(run_start, codepoint - 1, run_glyph)
                    run_start = None
                continue
            if run_start is None:
                run_start, run_glyph = codepoint, glyph
            elif glyph != run_glyph + (codepoint - run_start):
                add(run_start, codepoint - 1, run_glyph)
                run_start, run_glyph = codepoint, glyph
        if run_start is not None:
            add(run_start, end, run_glyph)

    if cmap.groups is not None:
        for start, end, glyph in cmap.groups:
            if start > end or glyph <= 0:
                continue
            if glyph + (end - start) > 0xFFFF:
                add_run(start, end, lambda cp, s=start, g=glyph: g + (cp - s))
            else:
                add(start, end, glyph)
        return ranges
    if cmap.segments is not None:
        for start, end, delta, range_offset in cmap.segments:
            if start > end:
                continue
            if range_offset == 0:
                add_run(start, end, lambda cp, d=delta: (cp + d) & 0xFFFF)
            else:
                glyphs = cmap._format4_glyphs

                def glyph_at(cp: int, s: int = start, ro: int = range_offset) -> int:
                    index = ro + (cp - s)
                    return glyphs[index] if 0 <= index < len(glyphs) else 0

                add_run(start, end, glyph_at)
        return ranges
    if cmap.glyph_array is not None:
        add_run(
            min(cmap.glyph_array),
            max(cmap.glyph_array),
            lambda cp: cmap.glyph_array.get(cp, 0),
        )
        return ranges
    return ranges


def iter_cmap_codepoints(cmap: Cmap) -> list[int]:
    codepoints: list[int] = []
    for start, end, _glyph in iter_cmap_ranges(cmap):
        codepoints.extend(range(start, end + 1))
    return codepoints


def _build_cmap_format12(ranges: list[tuple[int, int, int]]) -> bytes:
    groups = []
    for start, end, glyph in ranges:
        if start > 0x10FFFF:
            continue
        end = min(end, 0x10FFFF)
        if start > end:
            continue
        groups.append((start, end, glyph))
    groups.sort()
    body = b"".join(struct.pack(">III", *group) for group in groups)
    length = 16 + len(body)
    return (
        struct.pack(">HHIII", 12, 0, length, 0, len(groups))
        + body
    )


def _build_cmap_format4(ranges: list[tuple[int, int, int]]) -> bytes | None:
    segments: list[tuple[int, int, int]] = []
    for start, end, glyph in ranges:
        if start > 0xFFFF:
            continue
        end = min(end, 0xFFFE)
        if start > end:
            continue
        if glyph + (end - start) > 0xFFFF:
            # The BMP subset cannot represent this run; format 12 still can.
            continue
        segments.append((start, end, glyph))
    segments.sort()
    if len(segments) >= 0x3FFF:
        return None
    segments.append((0xFFFF, 0xFFFF, 0))
    count = len(segments)
    seg_x2 = count * 2
    entry_selector = 0
    while (1 << (entry_selector + 1)) <= count:
        entry_selector += 1
    search_range = 2 * (1 << entry_selector)
    range_shift = seg_x2 - search_range

    ends = b"".join(struct.pack(">H", end) for _start, end, _glyph in segments)
    starts = b"".join(
        struct.pack(">H", start) for start, _end, _glyph in segments
    )
    deltas = b""
    for start, _end, glyph in segments:
        delta = 1 if start == 0xFFFF else (glyph - start) & 0xFFFF
        deltas += struct.pack(">H", delta)
    offsets = b"\0\0" * count
    length = 16 + count * 8
    body = (
        struct.pack(">HHH", search_range, entry_selector, range_shift)
        + ends
        + b"\0\0"
        + starts
        + deltas
        + offsets
    )
    return struct.pack(">HHHH", 4, length, 0, seg_x2) + body


def _build_cmap_table(ranges: list[tuple[int, int, int]]) -> bytes:
    subtables: list[tuple[int, int, bytes]] = []
    format4 = _build_cmap_format4(ranges)
    if format4 is not None:
        subtables.append((0, 3, format4))
        subtables.append((3, 1, format4))
    format12 = _build_cmap_format12(ranges)
    subtables.append((0, 4, format12))
    subtables.append((3, 10, format12))

    offset = 4 + len(subtables) * 8
    records = b""
    data = b""
    for platform, encoding, subtable in subtables:
        records += struct.pack(">HHI", platform, encoding, offset)
        data += subtable
        offset += len(subtable)
    return struct.pack(">HH", 0, len(subtables)) + records + data


def filter_cmap(face: Face, blocked: set[int]) -> tuple[bytes, int]:
    """Return the face with *blocked* codepoints removed from its cmap."""

    if face.cmap is None:
        return extract_face(face), 0
    kept: list[tuple[int, int, int]] = []
    removed = 0
    for start, end, glyph in iter_cmap_ranges(face.cmap):
        run_start = None
        run_glyph = 0
        for codepoint in range(start, end + 1):
            current = glyph + (codepoint - start)
            if codepoint in blocked or current <= 0 or current > 0xFFFF:
                if run_start is not None:
                    kept.append((run_start, codepoint - 1, run_glyph))
                    run_start = None
                if codepoint in blocked:
                    removed += 1
                continue
            if run_start is None:
                run_start, run_glyph = codepoint, current
            elif current != run_glyph + (codepoint - run_start):
                kept.append((run_start, codepoint - 1, run_glyph))
                run_start, run_glyph = codepoint, current
        if run_start is not None:
            kept.append((run_start, end, run_glyph))

    tables = {}
    for tag in face.records:
        data = face.table(tag)
        if data is None:
            continue
        tables[tag] = data
    tables["cmap"] = _build_cmap_table(kept)
    return build_sfnt(face.version, tables), removed


def wrap_ttc(font: bytes, face_count: int) -> bytes:
    """Wrap one sfnt into a TTC whose faces all share the same table data."""

    if face_count < 1 or face_count > 64:
        raise FontPatchError(f"invalid TTC face count {face_count}")
    face = parse_face(font, 0)
    if font[:4] == b"ttcf":
        raise FontPatchError("cannot wrap an existing TTC")
    num_tables = len(face.records)
    directory_size = 12 + num_tables * 16
    data_start = 12 + 4 * face_count + face_count * directory_size

    header = bytearray(b"ttcf" + struct.pack(">II", 0x00010000, face_count))
    for index in range(face_count):
        header += struct.pack(">I", 12 + 4 * face_count + index * directory_size)

    source_header = font[:12]
    source_directory = font[12 : 12 + num_tables * 16]
    shifted_directory = bytearray()
    for index in range(num_tables):
        base = index * 16
        tag, checksum, offset, length = struct.unpack_from(
            ">4sIII", source_directory, base
        )
        shifted_directory += struct.pack(
            ">4sIII", tag, checksum, offset + data_start, length
        )

    output = bytearray(header)
    for _ in range(face_count):
        output += source_header
        output += shifted_directory
    output += font
    return bytes(output)


def _build_name_table(records: list[NameRecord]) -> bytes:
    # Last record wins for an identical key; the input order is kept stable.
    unique: dict[tuple[int, int, int, int], bytes] = {}
    for record in records:
        unique[(record.platform, record.encoding, record.language, record.name_id)] = (
            record.value
        )
    ordered = [
        NameRecord(platform, encoding, language, name_id, value)
        for (platform, encoding, language, name_id), value in sorted(unique.items())
    ]
    storage = b""
    offsets: dict[bytes, int] = {}
    entries = []
    for record in ordered:
        if record.value not in offsets:
            # UTF-16 records must stay two-byte aligned within the storage.
            if len(storage) % 2:
                storage += b"\0"
            offsets[record.value] = len(storage)
            storage += record.value
        entries.append((record, offsets[record.value]))
    string_offset = 6 + len(ordered) * 12
    output = bytearray(struct.pack(">HHH", 0, len(ordered), string_offset))
    for record, offset in entries:
        output += struct.pack(
            ">HHHHHH",
            record.platform,
            record.encoding,
            record.language,
            record.name_id,
            len(record.value),
            offset,
        )
    output += storage
    return bytes(output)


def merge_name(custom: Face, target: Face) -> bytes:
    """Copy target identity names into *custom* while keeping other records."""

    target_records = target.name_records()
    if not target_records:
        return extract_face(custom)
    target_identity = [
        record for record in target_records if record.name_id in _NAME_IDENTITY
    ]
    custom_other = [
        record
        for record in custom.name_records()
        if record.name_id not in _NAME_IDENTITY
    ]
    new_table = _build_name_table(target_identity + custom_other)
    tables = {
        tag: face_data
        for tag, face_data in (
            (tag, custom.table(tag)) for tag in custom.records
        )
        if face_data is not None
    }
    tables["name"] = new_table
    return build_sfnt(custom.version, tables)


def describe_axes(face: Face) -> str:
    if not face.axes:
        return "static"
    return ", ".join(
        f"{axis.tag} {axis.minimum:g}-{axis.maximum:g}"
        for axis in face.axes.values()
    )
