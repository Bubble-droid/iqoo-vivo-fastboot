"""Tests for the standalone font patch tool (no packages or devices needed)."""

from __future__ import annotations

import contextlib
import io
import os
import shutil
import struct
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

TOOL_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = TOOL_DIR.parents[1]
for path in (str(TOOL_DIR), str(REPO_ROOT)):
    if path not in sys.path:
        sys.path.insert(0, path)

from font_patch import cli  # noqa: E402
from font_patch import sources as sources_module  # noqa: E402
from font_patch.config import (  # noqa: E402
    UpdatableFamily,
    apply_patch,
    parse_config,
)
from font_patch.errors import FontPatchError  # noqa: E402
from font_patch.log import Log  # noqa: E402
from font_patch.patch import write_overrides  # noqa: E402
from font_patch.plan import make_plan  # noqa: E402
from font_patch.sfnt import (  # noqa: E402
    MAX_FONT_REVISION,
    _build_name_table,
    build_sfnt,
    extract_face,
    filter_cmap,
    merge_name,
    NameRecord,
    parse_faces,
    read_font_revision,
    set_font_revision,
    table_checksum,
    wrap_ttc,
)
from font_patch.sources import (  # noqa: E402
    PartitionRoot,
    Source,
    _gsi_owned_partitions,
    _gsi_skipped_mounts,
    detect_source,
    open_source,
)
from font_patch.tree import open_tree  # noqa: E402
from font_patch.updatable import (  # noqa: E402
    discover_updatable_font_names,
    read_manifest_package,
)

_EMPTY_LOG = Log(verbose=False)


def cmap_format12(groups: list[tuple[int, int, int]]) -> bytes:
    body = b"".join(struct.pack(">III", *group) for group in groups)
    subtable = struct.pack(">HHIII", 12, 0, 16 + len(body), 0, len(groups)) + body
    return struct.pack(">HH", 0, 1) + struct.pack(">HHI", 3, 10, 12) + subtable


def cmap_format4(segments: list[tuple[int, int, int]]) -> bytes:
    """Build a format 4 cmap from ``(start, end, first_glyph)`` segments."""

    entries = sorted(segments)
    entries.append((0xFFFF, 0xFFFF, 0))
    count = len(entries)
    ends = b"".join(struct.pack(">H", end) for _start, end, _glyph in entries)
    starts = b"".join(struct.pack(">H", start) for start, _end, _glyph in entries)
    deltas = b""
    ranges = b""
    for start, _end, glyph in entries:
        if start == 0xFFFF:
            delta = 1
        else:
            delta = glyph - start
            if delta > 0x7FFF:
                delta -= 0x10000
            elif delta < -0x8000:
                delta += 0x10000
        deltas += struct.pack(">h", delta)
        ranges += struct.pack(">H", 0)
    length = 16 + count * 8
    body = struct.pack(">HHHH", count * 2, 0, 0, 0) + ends
    body += struct.pack(">H", 0) + starts + deltas + ranges
    subtable = struct.pack(">HHHH", 4, length, 0, count * 2) + body
    return struct.pack(">HH", 0, 1) + struct.pack(">HHI", 3, 1, 12) + subtable


def name_table(family: str, extra: dict[int, str] | None = None) -> bytes:
    records = [
        NameRecord(3, 1, 0x409, 1, family.encode("utf-16-be")),
        NameRecord(3, 1, 0x409, 2, "Regular".encode("utf-16-be")),
        NameRecord(3, 1, 0x409, 4, family.encode("utf-16-be")),
        NameRecord(3, 1, 0x409, 6, (family + "-Regular").encode("utf-16-be")),
    ]
    for name_id, value in (extra or {}).items():
        records.append(NameRecord(3, 1, 0x409, name_id, value.encode("utf-16-be")))
    return _build_name_table(records)


def head_table(revision: int = 0x00010000) -> bytes:
    data = bytearray(54)
    struct.pack_into(">HH", data, 0, 1, 0)
    struct.pack_into(">I", data, 4, revision)
    struct.pack_into(">I", data, 12, 0x5F0F3CF5)
    return bytes(data)


def binary_manifest(package: str) -> bytes:
    """Build a minimal compiled AndroidManifest.xml with a package name."""

    strings = ["package", package, "manifest"]
    offsets = []
    storage = b""
    for value in strings:
        offsets.append(len(storage))
        encoded = value.encode("utf-16-le")
        storage += struct.pack("<H", len(encoded) // 2) + encoded
        if len(storage) % 4:
            storage += b"\0" * (4 - len(storage) % 4)
    strings_start = 28 + len(strings) * 4
    pool_size = strings_start + len(storage)
    pool = struct.pack(
        "<HHIIIIII",
        0x0001,
        28,
        pool_size,
        len(strings),
        0,
        0,
        strings_start,
        0,
    )
    pool += b"".join(struct.pack("<I", offset) for offset in offsets) + storage
    element = struct.pack(
        "<HHIIIIIHHHHHH",
        0x0102,
        16,
        56,
        0,
        0xFFFFFFFF,
        0xFFFFFFFF,
        2,
        20,
        20,
        1,
        0,
        0,
        0,
    )
    attribute = struct.pack(
        "<IIIHBBI", 0xFFFFFFFF, 0, 1, 8, 0, 0x03, 0
    )
    total_size = 8 + len(pool) + len(element) + len(attribute)
    return (
        struct.pack("<HHI", 0x0003, 8, total_size)
        + pool
        + element
        + attribute
    )


def make_apk(package: str, assets: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("AndroidManifest.xml", binary_manifest(package))
        for name, data in assets.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def fvar_table(axes: list[tuple[str, float, float, float]]) -> bytes:
    header = struct.pack(">IHHHHHH", 0x00010000, 16, 2, len(axes), 20, 0, 0)
    body = b""
    for tag, minimum, default, maximum in axes:
        body += struct.pack(
            ">4siiiHH",
            tag.encode("latin-1"),
            int(minimum * 65536),
            int(default * 65536),
            int(maximum * 65536),
            0,
            256,
        )
    return header + body


def make_font(
    family: str = "Custom",
    *,
    axes: list[tuple[str, float, float, float]] | None = None,
    extra_names: dict[int, str] | None = None,
    cjk: bool = True,
    groups: list[tuple[int, int, int]] | None = None,
) -> bytes:
    if groups is None:
        groups = [
            (0x41, 0x5A, 3),
            (0x61, 0x7A, 30),
            (0x30, 0x39, 60),
        ]
        if cjk:
            groups += [
                (0x4E00, 0x9FFF, 100),
                (0x3040, 0x30FF, 200),
                (0xAC00, 0xD7A3, 300),
            ]
    tables = {
        "head": head_table(),
        "name": name_table(family, extra_names),
        "cmap": cmap_format12(groups),
    }
    if axes:
        tables["fvar"] = fvar_table(axes)
    return build_sfnt(b"\x00\x01\x00\x00", tables)


class SfntTest(unittest.TestCase):
    def test_parse_and_checksum(self) -> None:
        data = make_font(extra_names={13: "license text"})
        self.assertEqual(table_checksum(data), 0xB1B0AFBA)
        faces = parse_faces(data)
        self.assertEqual(len(faces), 1)
        face = faces[0]
        self.assertEqual(face.family_name(), "Custom")
        self.assertEqual(face.post_script_names(), ["Custom-Regular"])
        self.assertEqual(face.font_revision(), 0x00010000)
        self.assertTrue(face.has_codepoint(0x4E16))
        self.assertTrue(face.has_codepoint(0x3042))
        self.assertFalse(face.has_codepoint(0x1F600))
        self.assertEqual(face.axes, {})

    def test_set_font_revision_updates_checksums(self) -> None:
        data = make_font("Revision")
        self.assertEqual(read_font_revision(data), 0x00010000)
        updated = set_font_revision(data)
        self.assertEqual(table_checksum(updated), 0xB1B0AFBA)
        self.assertEqual(read_font_revision(updated), MAX_FONT_REVISION)
        self.assertEqual(
            parse_faces(updated)[0].font_revision(), MAX_FONT_REVISION
        )
        custom = set_font_revision(data, 0x00020000)
        self.assertEqual(read_font_revision(custom), 0x00020000)
        self.assertEqual(table_checksum(custom), 0xB1B0AFBA)
        wrapped = wrap_ttc(updated, 2)
        self.assertEqual(read_font_revision(wrapped), MAX_FONT_REVISION)
        face = parse_faces(updated)[0]
        filtered, removed = filter_cmap(face, {0x41})
        self.assertEqual(removed, 1)
        self.assertEqual(read_font_revision(filtered), MAX_FONT_REVISION)
        self.assertEqual(table_checksum(filtered), 0xB1B0AFBA)
        target = parse_faces(make_font("Target"))[0]
        merged = merge_name(face, target)
        self.assertEqual(read_font_revision(merged), MAX_FONT_REVISION)
        self.assertEqual(table_checksum(merged), 0xB1B0AFBA)
        with self.assertRaises(FontPatchError):
            set_font_revision(wrapped)
        with self.assertRaises(FontPatchError):
            set_font_revision(b"not a font")
        with self.assertRaises(FontPatchError):
            set_font_revision(data, -1)
        with self.assertRaises(FontPatchError):
            read_font_revision(b"\x00\x01\x00\x00\x00")
        no_head = build_sfnt(
            b"\x00\x01\x00\x00", {"name": name_table("NoHead")}
        )
        with self.assertRaises(FontPatchError):
            read_font_revision(no_head)
        with self.assertRaises(FontPatchError):
            set_font_revision(no_head)

    def test_parse_format4_cmap(self) -> None:
        tables = {
            "head": head_table(),
            "name": name_table("Small"),
            "cmap": cmap_format4([(0x41, 0x5A, 3), (0x4E00, 0x4E10, 40)]),
        }
        face = parse_faces(build_sfnt(b"\x00\x01\x00\x00", tables))[0]
        self.assertTrue(face.has_codepoint(0x41))
        self.assertTrue(face.has_codepoint(0x4E05))
        self.assertFalse(face.has_codepoint(0x61))
        self.assertFalse(face.has_codepoint(0x4E20))

    def test_filter_cmap_removes_only_blocked_codepoints(self) -> None:
        data = make_font(
            groups=[
                (0x41, 0x5A, 3),
                (0x30, 0x39, 60),
                (0x1F1E6, 0x1F1FF, 100),
            ]
        )
        filtered, removed = filter_cmap(
            parse_faces(data)[0], {0x41, 0x1F1E6, 0x1F1E7}
        )
        self.assertEqual(removed, 3)
        self.assertEqual(table_checksum(filtered), 0xB1B0AFBA)
        face = parse_faces(filtered)[0]
        self.assertFalse(face.has_codepoint(0x41))
        self.assertTrue(face.has_codepoint(0x42))
        self.assertFalse(face.has_codepoint(0x1F1E6))
        self.assertFalse(face.has_codepoint(0x1F1E7))
        self.assertTrue(face.has_codepoint(0x1F1E8))
        self.assertTrue(face.has_codepoint(0x30))
        self.assertFalse(face.has_codepoint(0x7A))

    def test_format4_cmap_with_glyph_array(self) -> None:
        # One segment A-C whose glyphs live in the shared glyphIdArray.
        seg_count = 2
        body = (
            struct.pack(">HH", 0x43, 0xFFFF)
            + struct.pack(">H", 0)
            + struct.pack(">HH", 0x41, 0xFFFF)
            + struct.pack(">hh", 0, 1)
            + struct.pack(">HH", 4, 0)
            + struct.pack(">HHH", 5, 6, 7)
        )
        length = 14 + len(body)
        data = struct.pack(">HHHHHHH", 4, length, 0, seg_count * 2, 4, 1, 0) + body
        face = parse_faces(
            build_sfnt(
                b"\x00\x01\x00\x00",
                {
                    "head": head_table(),
                    "name": name_table("Range"),
                    "cmap": struct.pack(">HH", 0, 1)
                    + struct.pack(">HHI", 3, 1, 12)
                    + data,
                },
            )
        )[0]
        self.assertTrue(face.has_codepoint(0x41))
        self.assertTrue(face.has_codepoint(0x43))
        self.assertFalse(face.has_codepoint(0x44))

    def test_variable_axes(self) -> None:
        data = make_font(axes=[("wght", 150, 400, 700), ("wdth", 75, 100, 125)])
        face = parse_faces(data)[0]
        self.assertEqual(sorted(face.axes), ["wdth", "wght"])
        self.assertAlmostEqual(face.axes["wght"].minimum, 150)
        self.assertAlmostEqual(face.axes["wght"].maximum, 700)

    def test_extract_face_from_ttc(self) -> None:
        single = make_font("Wrapped", extra_names={13: "shared"})
        ttc = wrap_ttc(single, 3)
        self.assertEqual(ttc[:4], b"ttcf")
        faces = parse_faces(ttc)
        self.assertEqual(len(faces), 3)
        self.assertEqual([face.family_name() for face in faces], ["Wrapped"] * 3)
        extracted = extract_face(faces[2])
        self.assertEqual(table_checksum(extracted), 0xB1B0AFBA)
        self.assertEqual(parse_faces(extracted)[0].family_name(), "Wrapped")

    def test_merge_name_keeps_identity_and_other_records(self) -> None:
        custom = parse_faces(
            make_font("Custom", extra_names={13: "custom license", 19: "sample"})
        )[0]
        target = parse_faces(
            make_font("Roboto", extra_names={13: "target license"})
        )[0]
        merged = parse_faces(merge_name(custom, target))[0]
        self.assertEqual(merged.family_name(), "Roboto")
        names = {
            (record.name_id, record.value.decode("utf-16-be"))
            for record in merged.name_records()
        }
        self.assertIn((13, "custom license"), names)
        self.assertNotIn((13, "target license"), names)

    def test_rejects_truncated_font(self) -> None:
        with self.assertRaises(FontPatchError):
            parse_faces(b"\x00\x01\x00\x00\x00")


FONTS_XML = """<?xml version="1.0" encoding="utf-8"?>
<familyset version="23">
    <family name="sans-serif">
        <font weight="400" style="normal">Roboto-Regular.ttf</font>
        <font weight="400" style="normal">NotoSansCJK-Regular.ttc
            <axis tag="wght" stylevalue="400"/>
        </font>
    </family>
    <family name="sans-serif-italic">
        <font weight="400" style="italic" postScriptName="Roboto-Italic">Roboto-Italic.ttf</font>
    </family>
    <family name="emoji" lang="und-Zsym">
        <font weight="400" style="normal">NotoColorEmoji.ttf</font>
    </family>
    <family name="serif">
        <font weight="400" style="normal">NotoSerif-Regular.ttf</font>
    </family>
    <family name="serif-zh" lang="zh-Hans">
        <font weight="400" style="normal" index="1">NotoSansCJK-Regular.ttc
            <axis tag="wght" stylevalue="700"/>
            <axis tag="wdth" stylevalue="100"/>
        </font>
    </family>
    <family name="body" lang="ar">
        <font weight="400" style="normal">NotoNaskhArabic.ttf</font>
        <font weight="700" style="normal">NotoNaskhArabic-Bold.ttf</font>
    </family>
</familyset>
"""

CUSTOMIZATION_XML = """<?xml version="1.0" encoding="utf-8"?>
<fonts-modification version="1">
    <family customizationType="new-named-family" name="fancy">
        <font weight="400" style="normal">FancyDisplay.ttf</font>
    </family>
    <family customizationType="new-named-family" name="google-sans">
        <font weight="400" style="normal">GoogleSans-Regular.ttf</font>
    </family>
</fonts-modification>
"""


class SourceDetectTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_ota_directory(self) -> None:
        (self.root / "META-INF/com/android/metadata").parent.mkdir(parents=True)
        (self.root / "META-INF/com/android/metadata").write_text("x")
        (self.root / "system.transfer.list").write_text("x")
        self.assertEqual(detect_source(self.root), "ota")

    def test_gsi_directory(self) -> None:
        (self.root / "system.img").write_bytes(b"")
        self.assertEqual(detect_source(self.root), "gsi")

    def test_raw_image_set(self) -> None:
        (self.root / "product.img").write_bytes(b"")
        self.assertEqual(detect_source(self.root), "images")

    def test_full_image_set_is_not_a_gsi(self) -> None:
        (self.root / "system.img").write_bytes(b"")
        (self.root / "product.img").write_bytes(b"")
        self.assertEqual(detect_source(self.root), "images")

    def test_extracted_tree(self) -> None:
        (self.root / "system/etc").mkdir(parents=True)
        self.assertEqual(detect_source(self.root), "tree")

    def test_unknown_directory_is_an_error(self) -> None:
        from font_patch.errors import FontPatchError

        with self.assertRaises(FontPatchError):
            detect_source(self.root)


class MixedSourceTest(unittest.TestCase):
    """GSI skip_mount.cfg decides which embedded partitions win."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _gsi(
        self,
        skip: str | None = None,
        embedded: set[str] | None = None,
    ) -> Source:
        embedded = embedded if embedded is not None else {"product", "system_ext"}
        root = self.root / "gsi"
        (root / "system/fonts").mkdir(parents=True, exist_ok=True)
        for name in sorted(embedded):
            (root / "system" / name / "fonts").mkdir(parents=True, exist_ok=True)
        if skip is not None:
            cfg = root / "system/system_ext/etc/init/config/skip_mount.cfg"
            cfg.parent.mkdir(parents=True, exist_ok=True)
            cfg.write_text(skip, encoding="utf-8")
        tree = open_tree(root)
        partitions = {"system": PartitionRoot("system", tree, "system")}
        for name in ("product", "system_ext"):
            if (root / "system" / name).is_dir():
                partitions[name] = PartitionRoot(name, tree, f"system/{name}")
        return Source(kind="GSI (test)", partitions=partitions)

    def _ota(self) -> Source:
        root = self.root / "ota"
        (root / "etc").mkdir(parents=True, exist_ok=True)
        (root / "fonts").mkdir(parents=True, exist_ok=True)
        tree = open_tree(root)
        return Source(
            kind="OTA (test)",
            partitions={
                "product": PartitionRoot("product", tree, ""),
                "system_ext": PartitionRoot("system_ext", tree, ""),
            },
        )

    def test_skip_mount_parses_only_top_level_entries(self) -> None:
        gsi = self._gsi(
            skip=(
                "# comment\n"
                "/oem\n"
                "/product\n"
                "/system_ext\n"
                "/product/*\n"
                "  /system_ext/*  \n"
                "/system/*\n"
            )
        )
        self.assertEqual(_gsi_skipped_mounts(gsi), {"product", "system_ext"})

    def test_skip_mount_honours_glob_patterns(self) -> None:
        gsi = self._gsi(skip="/prod*\n/system_ext\n")
        self.assertEqual(_gsi_skipped_mounts(gsi), {"product", "system_ext"})

    def test_skip_mount_missing_is_empty(self) -> None:
        self.assertEqual(_gsi_skipped_mounts(self._gsi()), set())

    def test_owned_requires_skip_and_embedded_copy(self) -> None:
        gsi = self._gsi(skip="/product\n/system_ext\n", embedded={"system_ext"})
        self.assertEqual(_gsi_owned_partitions(gsi), {"system_ext"})

    def test_mixed_source_uses_ota_when_not_skipped(self) -> None:
        gsi = self._gsi()  # embeds product / system_ext but has no skip cfg
        gsi_system = gsi.partitions["system"]
        ota = self._ota()
        with mock.patch.object(
            sources_module, "_open_gsi", return_value=gsi
        ), mock.patch.object(
            sources_module, "_open_ota", return_value=ota
        ) as ota_mock:
            result = open_source(
                None,
                self.root / "ota",
                self.root / "gsi",
                {"system", "product", "system_ext"},
                self.root / "work",
                _EMPTY_LOG,
            )
        self.assertEqual(ota_mock.call_args.args[1], {"product", "system_ext"})
        self.assertIs(result.partitions["product"], ota.partitions["product"])
        self.assertIs(result.partitions["system"], gsi_system)

    def test_mixed_source_uses_gsi_copy_when_skipped(self) -> None:
        gsi = self._gsi(skip="/product\n/system_ext\n")
        with mock.patch.object(
            sources_module, "_open_gsi", return_value=gsi
        ), mock.patch.object(
            sources_module, "_open_ota", return_value=self._ota()
        ) as ota_mock:
            result = open_source(
                None,
                self.root / "ota",
                self.root / "gsi",
                {"system", "product", "system_ext"},
                self.root / "work",
                _EMPTY_LOG,
            )
        ota_mock.assert_not_called()
        self.assertIs(result, gsi)
        self.assertIs(result.partitions["product"], gsi.partitions["product"])
        self.assertIs(
            result.partitions["system_ext"], gsi.partitions["system_ext"]
        )
        self.assertTrue(any("skip_mount.cfg" in note for note in result.notes))

    def test_mixed_source_partial_skip(self) -> None:
        gsi = self._gsi(skip="/product\n", embedded={"product", "system_ext"})
        ota = self._ota()
        with mock.patch.object(
            sources_module, "_open_gsi", return_value=gsi
        ), mock.patch.object(
            sources_module, "_open_ota", return_value=ota
        ) as ota_mock:
            result = open_source(
                None,
                self.root / "ota",
                self.root / "gsi",
                {"system", "product", "system_ext"},
                self.root / "work",
                _EMPTY_LOG,
            )
        self.assertEqual(ota_mock.call_args.args[1], {"system_ext"})
        self.assertIs(result.partitions["product"], gsi.partitions["product"])
        self.assertIs(
            result.partitions["system_ext"], ota.partitions["system_ext"]
        )

    def test_mixed_source_merges_ota_identity_and_gsi_build_info(self) -> None:
        from font_patch.device import DeviceInfo

        gsi = self._gsi(skip="/product\n/system_ext\n")
        gsi.build_info = DeviceInfo(
            release="17",
            sdk="37",
            build_id="GSI-BUILD",
            fingerprint="vendor/gsi:17/GSI-BUILD",
        )
        ota_root = self.root / "ota-meta"
        metadata = ota_root / "META-INF" / "com" / "android" / "metadata"
        metadata.parent.mkdir(parents=True)
        metadata.write_text(
            "pre-device=2022\npost-sdk-level=35\npost-build=OEM/2022:15/BUILD\n",
            encoding="utf-8",
        )
        with mock.patch.object(
            sources_module, "_open_gsi", return_value=gsi
        ), mock.patch.object(
            sources_module, "_open_ota", side_effect=AssertionError("no OTA partitions")
        ):
            result = open_source(
                None,
                ota_root,
                self.root / "gsi",
                {"system", "product", "system_ext"},
                self.root / "work",
                _EMPTY_LOG,
            )
        self.assertIs(result, gsi)
        self.assertIsNotNone(result.build_info)
        assert result.build_info is not None
        self.assertEqual(result.build_info.device, "2022")
        self.assertEqual(result.build_info.release, "17")
        self.assertEqual(result.build_info.sdk, "37")
        self.assertEqual(result.build_info.build_id, "GSI-BUILD")


class ConfigTest(unittest.TestCase):
    def test_parse_counts(self) -> None:
        config = parse_config("system", "etc/fonts.xml", FONTS_XML)
        self.assertEqual(config.family_count, 6)
        self.assertEqual(len(config.fonts), 8)
        self.assertEqual(config.root_tag, "familyset")
        cjk = [ref for ref in config.fonts if ref.filename.endswith(".ttc")]
        self.assertEqual(cjk[0].index, None)
        self.assertEqual(cjk[1].index, 1)

    def test_patch_removes_unsupported_axes(self) -> None:
        config = parse_config("system", "etc/fonts.xml", FONTS_XML)
        from font_patch.config import PatchDecision

        decisions = {
            "Roboto-Regular.ttf": PatchDecision(axes={"wght"}),
            "Roboto-Italic.ttf": PatchDecision(axes=set(), remove_index=True),
            "NotoSansCJK-Regular.ttc": PatchDecision(axes={"wght"}, face_count=5),
        }
        text, _changed = apply_patch(config, decisions)
        self.assertNotIn("postScriptName", text)
        self.assertNotIn('tag="wdth"', text)
        self.assertIn('tag="wght" stylevalue="400"', text)
        self.assertIn('index="1"', text)
        self.assertNotIn("<!--", text)  # the sample has no comments

    def test_patch_static_font_strips_all_axes_and_index(self) -> None:
        config = parse_config("system", "etc/fonts.xml", FONTS_XML)
        from font_patch.config import PatchDecision

        decisions = {
            "NotoSansCJK-Regular.ttc": PatchDecision(
                axes=None, remove_index=True
            )
        }
        text, _changed = apply_patch(config, decisions)
        self.assertNotIn("<axis", text)
        self.assertNotIn('index="1"', text)

    def test_variable_font_adds_weight_axis_to_static_slots(self) -> None:
        from font_patch.config import PatchDecision

        config = parse_config("system", "etc/fonts.xml", FONTS_XML)
        text, _changed = apply_patch(
            config, {"NotoSerif-Regular.ttf": PatchDecision(axes={"wght"})}
        )
        patched = parse_config("system", "etc/fonts.xml", text)
        ref = next(
            item for item in patched.fonts if item.filename == "NotoSerif-Regular.ttf"
        )
        self.assertEqual(ref.axes, [("wght", "400")])
        self.assertEqual(ref.supported_axes, "wght")

    def test_rejects_non_font_xml(self) -> None:
        from font_patch.config import NotAFontConfig

        with self.assertRaises(NotAFontConfig):
            parse_config("system", "etc/other.xml", "<other/>")

    def test_append_updatable_family_to_modification(self) -> None:
        config = parse_config(
            "product", "etc/fonts_customization.xml", CUSTOMIZATION_XML
        )
        updatable = UpdatableFamily(
            "product/etc/fonts_customization.xml",
            "font-patch-updatable",
            "GoogleSans-Regular.ttf",
            ["GoogleSans-Medium", "GoogleSansText-Bold"],
        )
        text, changed = apply_patch(config, {}, updatable)
        self.assertEqual(changed, [])
        patched = parse_config(
            "product", "etc/fonts_customization.xml", text
        )
        self.assertEqual(patched.family_count, config.family_count + 2)
        hidden = [
            element
            for element in patched.root
            if element.tag == "family-list"
            and element.get("name") == "font-patch-updatable"
        ]
        self.assertEqual(len(hidden), 1)
        self.assertEqual(hidden[0].get("customizationType"), "new-named-family")
        mapped = {
            ref.post_script_name: ref.filename
            for ref in patched.fonts
            if ref.family_list_name == "font-patch-updatable"
        }
        self.assertEqual(
            mapped,
            {
                "GoogleSans-Medium": "GoogleSans-Regular.ttf",
                "GoogleSansText-Bold": "GoogleSans-Regular.ttf",
            },
        )

    def test_append_updatable_family_to_familyset(self) -> None:
        config = parse_config("system", "etc/fonts.xml", FONTS_XML)
        updatable = UpdatableFamily(
            "system/etc/fonts.xml",
            "font-patch-updatable",
            "Roboto-Regular.ttf",
            ["GoogleSans-Medium"],
        )
        text, _changed = apply_patch(config, {}, updatable)
        patched = parse_config("system", "etc/fonts.xml", text)
        self.assertEqual(patched.family_count, config.family_count + 1)
        hidden = [
            element
            for element in patched.root
            if element.tag == "family-list"
            and element.get("name") == "font-patch-updatable"
        ]
        self.assertEqual(len(hidden), 1)
        self.assertIsNone(hidden[0].get("customizationType"))
        ref = next(
            item
            for item in patched.fonts
            if item.post_script_name == "GoogleSans-Medium"
        )
        self.assertEqual(ref.filename, "Roboto-Regular.ttf")
        self.assertEqual(ref.family_list_name, "font-patch-updatable")

    def test_updatable_family_rejects_existing_name(self) -> None:
        config = parse_config(
            "product", "etc/fonts_customization.xml", CUSTOMIZATION_XML
        )
        updatable = UpdatableFamily(
            "product/etc/fonts_customization.xml",
            "google-sans",
            "GoogleSans-Regular.ttf",
            ["GoogleSans-Medium"],
        )
        with self.assertRaises(FontPatchError):
            apply_patch(config, {}, updatable)

    def test_updatable_family_rejects_empty_names(self) -> None:
        config = parse_config(
            "product", "etc/fonts_customization.xml", CUSTOMIZATION_XML
        )
        updatable = UpdatableFamily(
            "product/etc/fonts_customization.xml",
            "font-patch-updatable",
            "GoogleSans-Regular.ttf",
            [],
        )
        with self.assertRaises(FontPatchError):
            apply_patch(config, {}, updatable)

    def test_updatable_family_rejects_duplicate_names(self) -> None:
        config = parse_config(
            "product", "etc/fonts_customization.xml", CUSTOMIZATION_XML
        )
        updatable = UpdatableFamily(
            "product/etc/fonts_customization.xml",
            "font-patch-updatable",
            "GoogleSans-Regular.ttf",
            ["GoogleSans-Medium", "GoogleSans-Medium"],
        )
        with self.assertRaises(FontPatchError):
            apply_patch(config, {}, updatable)

    def test_updatable_family_rejects_alias_collision(self) -> None:
        config = parse_config(
            "product",
            "etc/fonts_customization.xml",
            CUSTOMIZATION_XML.replace(
                "</fonts-modification>",
                '    <alias name="font-patch-updatable" to="sans-serif"/>\n'
                "</fonts-modification>",
            ),
        )
        updatable = UpdatableFamily(
            "product/etc/fonts_customization.xml",
            "font-patch-updatable",
            "GoogleSans-Regular.ttf",
            ["GoogleSans-Medium"],
        )
        with self.assertRaises(FontPatchError):
            apply_patch(config, {}, updatable)


class TreeFixture:
    def __init__(self, root: Path) -> None:
        self.root = root
        self._write("system/etc/fonts.xml", FONTS_XML)
        self._write("system/product/etc/fonts_customization.xml", CUSTOMIZATION_XML)
        fonts = {
            "Roboto-Regular.ttf": make_font(
                "Roboto", axes=[("wght", 100, 400, 900), ("wdth", 75, 100, 100)]
            ),
            "Roboto-Italic.ttf": make_font("Roboto", axes=[("wght", 100, 400, 900)]),
            "NotoSansCJK-Regular.ttc": wrap_ttc(make_font("Noto Sans CJK JP"), 5),
            "NotoColorEmoji.ttf": make_font(
                "Noto Color Emoji",
                groups=[
                    (0x20, 0x20, 1),
                    (0x30, 0x39, 2),
                    (0x1F1E6, 0x1F1FF, 20),
                    (0x1F600, 0x1F64F, 40),
                ],
            ),
            "NotoNaskhArabic.ttf": make_font("Noto Naskh Arabic"),
            "NotoNaskhArabic-Bold.ttf": make_font("Noto Naskh Arabic"),
            "NotoSerif-Regular.ttf": make_font("Noto Serif"),
        }
        for name, data in fonts.items():
            self._write(f"system/fonts/{name}", data)
        for name in ("FancyDisplay.ttf", "GoogleSans-Regular.ttf"):
            self._write(f"system/product/fonts/{name}", make_font(name))

    def _write(self, rel: str, text: str | bytes) -> None:
        target = self.root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(text, bytes):
            target.write_bytes(text)
        else:
            target.write_text(text, encoding="utf-8")

    def add_updatable_provider(self) -> None:
        self._write(
            "system/etc/permissions/privapp-permissions-test.xml",
            """<?xml version="1.0" encoding="utf-8"?>
<permissions>
    <privapp-permissions package="com.example.updater">
        <permission name="android.permission.UPDATE_FONTS"/>
    </privapp-permissions>
</permissions>
""",
        )
        self._write(
            "system/priv-app/Updater/Updater.apk",
            make_apk(
                "com.example.updater",
                {
                    "assets/GoogleSans-Regular.ttf": make_font("GoogleSans"),
                    "assets/GoogleSans-Medium.ttf": make_font(
                        "GoogleSans", extra_names={6: "GoogleSans-Medium"}
                    ),
                    "assets/Extra-Bold.ttf": make_font(
                        "Extra", extra_names={6: "Extra-Bold"}
                    ),
                },
            ),
        )
        self._write(
            "system/priv-app/Other/Other.apk",
            make_apk(
                "com.example.other",
                {
                    "assets/Ignored-Regular.ttf": make_font(
                        "Ignored", extra_names={6: "Ignored-Regular"}
                    )
                },
            ),
        )


class UpdatableTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.fixture = TreeFixture(self.root / "source")
        self.custom = parse_faces(
            make_font("Porsche", axes=[("wght", 150, 400, 700)])
        )[0]

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _plan(self, **overrides):
        work = self.root / "work"
        work.mkdir(exist_ok=True)
        source = open_source(
            self.fixture.root,
            None,
            None,
            {"system", "product", "system_ext"},
            work,
            _EMPTY_LOG,
        )
        self.addCleanup(source.close)
        options = dict(
            scope="main",
            ttc_mode="wrap",
            include=[],
            exclude=[],
            name_clone=False,
            theme_fonts=False,
        )
        options.update(overrides)
        return make_plan(
            source=source,
            custom=self.custom,
            custom_path=self.root / "custom.ttf",
            log=_EMPTY_LOG,
            **options,
        )

    def test_binary_manifest_and_updatable_discovery(self) -> None:
        self.assertEqual(
            read_manifest_package(binary_manifest("com.example.test")),
            "com.example.test",
        )
        self.assertIsNone(read_manifest_package(b"not compiled xml"))
        self.fixture.add_updatable_provider()
        plan = self._plan()
        self.assertEqual(
            plan.updatable_names,
            ["Extra-Bold", "GoogleSans-Medium", "GoogleSans-Regular"],
        )

    def test_plan_and_write_hidden_updatable_family(self) -> None:
        self.fixture.add_updatable_provider()
        plan = self._plan()
        updatable = plan.updatable_family
        self.assertIsNotNone(updatable)
        assert updatable is not None
        self.assertEqual(
            updatable.config_key, "product/etc/fonts_customization.xml"
        )
        self.assertEqual(updatable.family_name, "font-patch-updatable")
        self.assertEqual(updatable.font_filename, "GoogleSans-Regular.ttf")
        self.assertEqual(
            updatable.post_script_names, ["Extra-Bold", "GoogleSans-Medium"]
        )
        output = self.root / "overrides"
        write_overrides(plan, output, force=False, log=_EMPTY_LOG)
        target = output / "product/etc/fonts_customization.xml"
        patched = parse_config(
            "product",
            "etc/fonts_customization.xml",
            target.read_text(encoding="utf-8"),
        )
        hidden = [
            element
            for element in patched.root
            if element.tag == "family-list"
            and element.get("name") == updatable.family_name
        ]
        self.assertEqual(len(hidden), 1)
        self.assertEqual(hidden[0].get("customizationType"), "new-named-family")
        mapped = {
            ref.post_script_name: ref.filename
            for ref in patched.fonts
            if ref.family_list_name == updatable.family_name
        }
        self.assertEqual(
            mapped,
            {
                "Extra-Bold": "GoogleSans-Regular.ttf",
                "GoogleSans-Medium": "GoogleSans-Regular.ttf",
            },
        )
        hidden_font = output / "product/fonts/GoogleSans-Regular.ttf"
        self.assertTrue(hidden_font.is_file())
        self.assertEqual(
            read_font_revision(hidden_font.read_bytes()), MAX_FONT_REVISION
        )
        for path in output.rglob("*"):
            if path.suffix.lower() in (".ttf", ".otf", ".ttc"):
                self.assertEqual(
                    read_font_revision(path.read_bytes()),
                    MAX_FONT_REVISION,
                    path,
                )

    def test_updatable_family_name_avoids_collision(self) -> None:
        self.fixture._write(
            "system/product/etc/fonts_customization.xml",
            CUSTOMIZATION_XML.replace(
                "</fonts-modification>",
                """    <family-list customizationType="new-named-family" name="font-patch-updatable">
        <family><font weight="400" style="normal">FancyDisplay.ttf</font></family>
    </family-list>
</fonts-modification>""",
            ),
        )
        self.fixture.add_updatable_provider()
        plan = self._plan()
        self.assertIsNotNone(plan.updatable_family)
        assert plan.updatable_family is not None
        self.assertEqual(
            plan.updatable_family.family_name, "font-patch-updatable-2"
        )

    def test_mapping_uses_active_system_config_and_skips_italic(self) -> None:
        self.fixture._write(
            "system/product/fonts/GoogleSans-Italic.ttf",
            make_font("GoogleSansItalic"),
        )
        self.fixture._write(
            "system/product/etc/fonts_customization.xml",
            CUSTOMIZATION_XML.replace(
                "</fonts-modification>",
                """    <family customizationType="new-named-family" name="google-sans-italic">
        <font weight="400" style="italic">GoogleSans-Italic.ttf</font>
    </family>
</fonts-modification>""",
            ),
        )
        self.fixture.add_updatable_provider()
        plan = self._plan()
        updatable = plan.updatable_family
        self.assertIsNotNone(updatable)
        assert updatable is not None
        self.assertEqual(updatable.font_filename, "GoogleSans-Regular.ttf")

        self.fixture._write("system/etc/font_fallback.xml", FONTS_XML)
        self.fixture._write(
            "system/etc/fonts.xml",
            FONTS_XML.replace(
                "</familyset>",
                """    <family name="legacy-only">
        <font weight="400" style="normal" postScriptName="GoogleSans-Medium">Roboto-Regular.ttf</font>
    </family>
</familyset>""",
            ),
        )
        (self.fixture.root / "system/product/etc/fonts_customization.xml").unlink()
        plan = self._plan()
        updatable = plan.updatable_family
        self.assertIsNotNone(updatable)
        assert updatable is not None
        self.assertEqual(updatable.config_key, "system/etc/font_fallback.xml")
        self.assertEqual(updatable.font_filename, "Roboto-Regular.ttf")
        self.assertIn("GoogleSans-Medium", updatable.post_script_names)

    def test_missing_active_font_file_does_not_cover_name(self) -> None:
        self.fixture._write(
            "system/product/etc/fonts_customization.xml",
            CUSTOMIZATION_XML.replace(
                "</fonts-modification>",
                """    <family customizationType="new-named-family" name="missing">
        <font weight="400" style="normal" postScriptName="GoogleSans-Medium">Missing.ttf</font>
    </family>
</fonts-modification>""",
            ),
        )
        self.fixture.add_updatable_provider()
        updatable = self._plan().updatable_family
        self.assertIsNotNone(updatable)
        assert updatable is not None
        self.assertEqual(
            updatable.post_script_names, ["Extra-Bold", "GoogleSans-Medium"]
        )

    def test_mapping_uses_legacy_system_config_without_fallback(self) -> None:
        (self.fixture.root / "system/product/etc/fonts_customization.xml").unlink()
        self.fixture._write(
            "system/etc/fonts.xml",
            FONTS_XML.replace(
                "</familyset>",
                """    <family name="legacy-only">
        <font weight="400" style="normal" postScriptName="GoogleSans-Medium">Roboto-Regular.ttf</font>
    </family>
</familyset>""",
            ),
        )
        self.fixture.add_updatable_provider()
        updatable = self._plan().updatable_family
        self.assertIsNotNone(updatable)
        assert updatable is not None
        self.assertEqual(updatable.config_key, "system/etc/fonts.xml")
        self.assertEqual(updatable.font_filename, "Roboto-Regular.ttf")
        self.assertNotIn("GoogleSans-Medium", updatable.post_script_names)
        self.assertEqual(
            updatable.post_script_names, ["Extra-Bold", "GoogleSans-Regular"]
        )

    def test_all_updatable_names_existing_skips_hidden_family(self) -> None:
        self.fixture.add_updatable_provider()
        self.fixture._write(
            "system/priv-app/Updater/Updater.apk",
            make_apk(
                "com.example.updater",
                {"assets/GoogleSans-Regular.ttf": make_font("GoogleSans")},
            ),
        )
        plan = self._plan()
        self.assertEqual(plan.updatable_names, ["GoogleSans-Regular"])
        self.assertIsNone(plan.updatable_family)

    def test_no_replaced_fonts_skips_hidden_family(self) -> None:
        self.fixture.add_updatable_provider()
        plan = self._plan(scope="latin", exclude=["*"])
        self.assertTrue(plan.updatable_names)
        self.assertIsNone(plan.updatable_family)

    def test_permission_file_requires_privapp_permissions_shape(self) -> None:
        self.fixture._write(
            "system/etc/permissions/privapp-permissions-fake.xml",
            """<?xml version="1.0" encoding="utf-8"?>
<permissions>
    <wrapper package="com.example.fake">
        <permission name="android.permission.UPDATE_FONTS"/>
    </wrapper>
</permissions>
""",
        )
        self.fixture._write(
            "system/priv-app/Fake/Fake.apk",
            make_apk(
                "com.example.fake",
                {"assets/Fake-Regular.ttf": make_font("Fake")},
            ),
        )
        self.assertEqual(self._plan().updatable_names, [])

    def test_discovery_ignores_non_font_and_broken_assets(self) -> None:
        self.fixture._write(
            "system/etc/permissions/privapp-permissions-test.xml",
            """<?xml version="1.0" encoding="utf-8"?>
<permissions>
    <privapp-permissions package="com.example.updater">
        <permission name="android.permission.UPDATE_FONTS"/>
    </privapp-permissions>
</permissions>
""",
        )
        self.fixture._write(
            "system/priv-app/Updater/Updater.apk",
            make_apk(
                "com.example.updater",
                {
                    "assets/notes.txt": b"not a font",
                    "assets/Broken.ttf": b"not a font either",
                    "assets/GoogleSans-Medium.ttf": make_font(
                        "GoogleSans", extra_names={6: "GoogleSans-Medium"}
                    ),
                },
            ),
        )
        plan = self._plan()
        self.assertEqual(plan.updatable_names, ["GoogleSans-Medium"])

    def test_write_rejects_unmapped_hidden_font(self) -> None:
        self.fixture.add_updatable_provider()
        plan = self._plan()
        updatable = plan.updatable_family
        self.assertIsNotNone(updatable)
        assert updatable is not None
        plan.updatable_family = UpdatableFamily(
            updatable.config_key,
            updatable.family_name,
            "Missing.ttf",
            updatable.post_script_names,
        )
        with self.assertRaises(FontPatchError):
            write_overrides(
                plan, self.root / "overrides", force=False, log=_EMPTY_LOG
            )


class PlanTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.fixture = TreeFixture(self.root / "source")
        self.custom = parse_faces(make_font("Porsche", axes=[("wght", 150, 400, 700)]))[0]

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def plan(self, **overrides):
        work = self.root / "work"
        work.mkdir(exist_ok=True)
        source = open_source(
            self.fixture.root,
            None,
            None,
            {"system", "product", "system_ext"},
            work,
            _EMPTY_LOG,
        )
        custom = overrides.pop("custom_face", self.custom)
        options = dict(
            scope="main",
            ttc_mode="wrap",
            include=[],
            exclude=[],
            name_clone=False,
            theme_fonts=False,
            log=_EMPTY_LOG,
        )
        options.update(overrides)
        plan = make_plan(
            source=source,
            custom=custom,
            custom_path=self.root / "custom.ttf",
            **options,
        )
        self.addCleanup(source.close)
        return plan

    def selected(self, plan) -> set[str]:
        return {slot.logical_path for slot in plan.selected}

    def test_main_scope_replaces_latin_and_cjk(self) -> None:
        plan = self.plan()
        selected = self.selected(plan)
        self.assertIn("system/fonts/Roboto-Regular.ttf", selected)
        self.assertIn("system/fonts/Roboto-Italic.ttf", selected)
        self.assertIn("system/fonts/NotoSansCJK-Regular.ttc", selected)
        self.assertIn("system/fonts/NotoSerif-Regular.ttf", selected)
        self.assertIn("product/fonts/GoogleSans-Regular.ttf", selected)
        # Arabic and emoji are kept.
        self.assertNotIn("system/fonts/NotoNaskhArabic.ttf", selected)
        self.assertNotIn("system/fonts/NotoColorEmoji.ttf", selected)
        # Theme catalog fonts are opt-in.
        self.assertNotIn("product/fonts/FancyDisplay.ttf", selected)

    def test_theme_fonts_opt_in(self) -> None:
        plan = self.plan(theme_fonts=True)
        self.assertIn("product/fonts/FancyDisplay.ttf", self.selected(plan))

    def test_include_overrides_scope(self) -> None:
        plan = self.plan(include=["NotoNaskhArabic*"])
        selected = self.selected(plan)
        self.assertIn("system/fonts/NotoNaskhArabic.ttf", selected)
        self.assertIn("system/fonts/NotoNaskhArabic-Bold.ttf", selected)

    def test_exclude_wins(self) -> None:
        plan = self.plan(exclude=["Roboto-Italic.ttf"])
        self.assertNotIn(
            "system/fonts/Roboto-Italic.ttf", self.selected(plan)
        )

    def test_ttc_reference_mode_renames(self) -> None:
        plan = self.plan(ttc_mode="reference")
        slot = next(
            item
            for item in plan.slots
            if item.basename == "NotoSansCJK-Regular.ttc"
        )
        self.assertEqual(slot.output_rel, "fonts/NotoSansCJK-Regular.ttf")
        config = next(
            item for item in plan.configs if item.logical_path == "system/etc/fonts.xml"
        )
        decision = plan.decisions[config.logical_path]["NotoSansCJK-Regular.ttc"]
        self.assertEqual(decision.new_filename, "NotoSansCJK-Regular.ttf")
        self.assertTrue(decision.remove_index)

    def test_missing_glyphs_skip_slot(self) -> None:
        latin_only = parse_faces(make_font("Latin", cjk=False))[0]
        plan = self.plan(custom_face=latin_only)
        self.assertNotIn(
            "system/fonts/NotoSansCJK-Regular.ttc", self.selected(plan)
        )


class WriteTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.fixture = TreeFixture(self.root / "source")
        self.custom = parse_faces(make_font("Porsche", axes=[("wght", 150, 400, 700)]))[0]

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def build(self, **overrides):
        work = self.root / "work"
        work.mkdir(exist_ok=True)
        source = open_source(
            self.fixture.root,
            None,
            None,
            {"system", "product", "system_ext"},
            work,
            _EMPTY_LOG,
        )
        self.addCleanup(source.close)
        custom = overrides.pop("custom_face", self.custom)
        options = dict(
            scope="main",
            ttc_mode="wrap",
            include=[],
            exclude=[],
            name_clone=False,
            theme_fonts=False,
            log=_EMPTY_LOG,
        )
        options.update(overrides)
        return make_plan(
            source=source,
            custom=custom,
            custom_path=self.root / "custom.ttf",
            **options,
        )

    def test_writes_partitions_and_hardlinks(self) -> None:
        plan = self.build()
        output = self.root / "overrides"
        report = write_overrides(plan, output, force=False, log=_EMPTY_LOG)
        self.assertEqual(
            {entry.name for entry in output.iterdir()},
            {"system", "product"},
        )
        self.assertTrue((output / "system/fonts/Roboto-Regular.ttf").is_file())
        self.assertTrue((output / "system/fonts/NotoSansCJK-Regular.ttc").is_file())
        self.assertTrue((output / "system/etc/fonts.xml").is_file())
        self.assertTrue(
            (output / "product/etc/fonts_customization.xml").is_file()
        )
        self.assertFalse((output / "system/fonts/NotoColorEmoji.ttf").exists())
        self.assertFalse((output / "system/fonts/NotoNaskhArabic.ttf").exists())

        roboto = output / "system/fonts/Roboto-Regular.ttf"
        italic = output / "system/fonts/Roboto-Italic.ttf"
        self.assertEqual(roboto.stat().st_ino, italic.stat().st_ino)
        # Every .ttf slot receives the same bytes, so they share one inode.
        ttf_slots = [
            item
            for item in plan.selected
            if not item.is_ttc
        ]
        self.assertEqual(roboto.stat().st_nlink, len(ttf_slots))
        self.assertEqual(report.links, len(ttf_slots) - 1)

        ttc = parse_faces(
            (output / "system/fonts/NotoSansCJK-Regular.ttc").read_bytes()
        )
        self.assertEqual(len(ttc), 2)
        self.assertEqual(ttc[0].family_name(), "Porsche")

        patched = (output / "system/etc/fonts.xml").read_text(encoding="utf-8")
        self.assertNotIn('tag="wdth"', patched)
        self.assertIn('tag="wght"', patched)
        for path in output.rglob("*"):
            if path.suffix.lower() in (".ttf", ".otf", ".ttc"):
                self.assertEqual(
                    read_font_revision(path.read_bytes()),
                    MAX_FONT_REVISION,
                    path,
                )

    def test_keeps_emoji_codepoints_on_fallback_fonts(self) -> None:
        custom = parse_faces(
            make_font(
                "Porsche",
                groups=[
                    (0x41, 0x5A, 3),
                    (0x30, 0x39, 60),
                    (0x1F1E6, 0x1F1FF, 100),
                ],
            )
        )[0]
        plan = self.build(custom_face=custom)
        self.assertIn(0x1F1E6, plan.fallback_codepoints)
        self.assertIn(0x1F600, plan.fallback_codepoints)
        # ASCII digits / space are covered by the emoji font for keycaps, but
        # must stay on the custom face.
        self.assertNotIn(0x30, plan.fallback_codepoints)
        self.assertNotIn(0x20, plan.fallback_codepoints)

        output = self.root / "overrides"
        report = write_overrides(plan, output, force=False, log=_EMPTY_LOG)
        self.assertGreater(report.dropped_codepoints, 0)

        patched = parse_faces(
            (output / "system/fonts/Roboto-Regular.ttf").read_bytes()
        )[0]
        self.assertFalse(patched.has_codepoint(0x1F1E6))
        self.assertFalse(patched.has_codepoint(0x1F600))
        self.assertTrue(patched.has_codepoint(0x41))
        self.assertTrue(patched.has_codepoint(0x30))

    def test_ttc_reference_mode_rewrites_config(self) -> None:
        plan = self.build(ttc_mode="reference")
        output = self.root / "overrides"
        write_overrides(plan, output, force=False, log=_EMPTY_LOG)
        self.assertTrue(
            (output / "system/fonts/NotoSansCJK-Regular.ttf").is_file()
        )
        self.assertFalse(
            (output / "system/fonts/NotoSansCJK-Regular.ttc").exists()
        )
        patched = (output / "system/etc/fonts.xml").read_text(encoding="utf-8")
        self.assertIn("NotoSansCJK-Regular.ttf", patched)
        self.assertNotIn("NotoSansCJK-Regular.ttc", patched)

    def test_name_clone_produces_separate_copies(self) -> None:
        plan = self.build(name_clone=True)
        output = self.root / "overrides"
        write_overrides(plan, output, force=False, log=_EMPTY_LOG)
        roboto = parse_faces(
            (output / "system/fonts/Roboto-Regular.ttf").read_bytes()
        )[0]
        serif = parse_faces(
            (output / "system/fonts/NotoSerif-Regular.ttf").read_bytes()
        )[0]
        self.assertEqual(roboto.family_name(), "Roboto")
        self.assertEqual(serif.family_name(), "Noto Serif")
        self.assertNotEqual(
            (output / "system/fonts/Roboto-Regular.ttf").stat().st_ino,
            (output / "system/fonts/NotoSerif-Regular.ttf").stat().st_ino,
        )
        self.assertEqual(
            read_font_revision(
                (output / "system/fonts/Roboto-Regular.ttf").read_bytes()
            ),
            MAX_FONT_REVISION,
        )
        self.assertEqual(
            read_font_revision(
                (output / "system/fonts/NotoSerif-Regular.ttf").read_bytes()
            ),
            MAX_FONT_REVISION,
        )

    def test_refuses_non_empty_output_without_force(self) -> None:
        plan = self.build()
        output = self.root / "overrides"
        output.mkdir()
        (output / "system").mkdir()
        (output / "system/old.txt").write_text("x")
        with self.assertRaises(FontPatchError):
            write_overrides(plan, output, force=False, log=_EMPTY_LOG)
        write_overrides(plan, output, force=True, log=_EMPTY_LOG)
        self.assertTrue((output / "system/etc/fonts.xml").is_file())
        self.assertTrue((output / "system/old.txt").is_file())

    def test_rejects_unknown_top_level_items(self) -> None:
        plan = self.build()
        output = self.root / "overrides"
        output.mkdir()
        (output / "report.json").write_text("{}")
        with self.assertRaises(FontPatchError):
            write_overrides(plan, output, force=True, log=_EMPTY_LOG)

    def test_refuses_symlinked_subdirectory(self) -> None:
        plan = self.build()
        output = self.root / "overrides"
        outside = self.root / "outside"
        outside.mkdir()
        output.mkdir()
        (output / "system").symlink_to(outside, target_is_directory=True)
        with self.assertRaises(FontPatchError):
            write_overrides(plan, output, force=True, log=_EMPTY_LOG)
        self.assertEqual(list(outside.iterdir()), [])


class CliTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.fixture = TreeFixture(self.root / "source")
        self.font = self.root / "custom.ttf"
        self.font.write_bytes(make_font("Porsche", axes=[("wght", 150, 400, 700)]))
        self.output = self.root / "overrides"

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def run_cli(self, *args: str) -> tuple[int, str]:
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            code = cli.main(list(args))
        return code, output.getvalue()

    def test_default_work_dir_lives_in_build_tmp(self) -> None:
        from common.util import prune_empty_dirs
        from font_patch.cli import _default_work_dir

        path = _default_work_dir()
        self.assertEqual(
            path.parent.parts[-3:],
            ("build", "tmp", "font-patch"),
        )
        shutil.rmtree(path, ignore_errors=True)
        prune_empty_dirs(path.parent, REPO_ROOT / "build")

    def test_dry_run_writes_nothing(self) -> None:
        code, text = self.run_cli(
            "--font",
            str(self.font),
            "--source",
            str(self.fixture.root),
            "--output",
            str(self.output),
            "--work-dir",
            str(self.root / "work"),
            "--dry-run",
        )
        self.assertEqual(code, 0, text)
        self.assertIn("selected:", text)
        self.assertFalse(self.output.exists())

    def test_json_report(self) -> None:
        report = self.root / "report.json"
        code, text = self.run_cli(
            "--font",
            str(self.font),
            "--source",
            str(self.fixture.root),
            "--output",
            str(self.output),
            "--work-dir",
            str(self.root / "work"),
            "--json",
            "--report",
            str(report),
        )
        self.assertEqual(code, 0, text)
        import json

        payload = json.loads(report.read_text(encoding="utf-8"))
        self.assertEqual(payload["scope"], "main")
        self.assertFalse(payload["dry_run"])
        self.assertTrue(payload["output"]["files"])

    def test_updatable_mapping_in_plan_and_json(self) -> None:
        import json

        self.fixture.add_updatable_provider()
        report = self.root / "report.json"
        code, text = self.run_cli(
            "--font",
            str(self.font),
            "--source",
            str(self.fixture.root),
            "--output",
            str(self.output),
            "--work-dir",
            str(self.root / "work"),
            "--json",
            "--report",
            str(report),
        )
        self.assertEqual(code, 0, text)
        payload = json.loads(report.read_text(encoding="utf-8"))
        self.assertEqual(payload["updatable"]["detected"], [
            "Extra-Bold",
            "GoogleSans-Medium",
            "GoogleSans-Regular",
        ])
        self.assertEqual(
            payload["updatable"]["config"],
            "product/etc/fonts_customization.xml",
        )
        self.assertEqual(
            payload["updatable"]["family"], "font-patch-updatable"
        )
        self.assertEqual(
            payload["updatable"]["font"], "GoogleSans-Regular.ttf"
        )
        self.assertEqual(
            payload["updatable"]["mapped"],
            ["Extra-Bold", "GoogleSans-Medium"],
        )

        code, text = self.run_cli(
            "--font",
            str(self.font),
            "--source",
            str(self.fixture.root),
            "--output",
            str(self.root / "dry-output"),
            "--work-dir",
            str(self.root / "work"),
            "--dry-run",
        )
        self.assertEqual(code, 0, text)
        self.assertIn("=== updatable fonts ===", text)
        self.assertIn(
            "hidden family: font-patch-updatable in "
            "product/etc/fonts_customization.xml -> GoogleSans-Regular.ttf",
            text,
        )

    def test_explicit_work_dir_is_not_deleted(self) -> None:
        work = self.root / "work"
        work.mkdir()
        (work / "keep.txt").write_text("x")
        code, text = self.run_cli(
            "--font",
            str(self.font),
            "--source",
            str(self.fixture.root),
            "--output",
            str(self.output),
            "--work-dir",
            str(work),
            "--dry-run",
        )
        self.assertEqual(code, 0, text)
        self.assertTrue((work / "keep.txt").is_file())

    def test_output_inside_source_is_rejected(self) -> None:
        code, text = self.run_cli(
            "--font",
            str(self.font),
            "--source",
            str(self.fixture.root),
            "--output",
            str(self.fixture.root / "overrides"),
            "--work-dir",
            str(self.root / "work"),
        )
        self.assertEqual(code, 2)
        self.assertIn("must not be inside", text)
        self.assertFalse((self.fixture.root / "overrides").exists())

    def test_missing_face_is_an_error(self) -> None:
        code, text = self.run_cli(
            "--font",
            str(self.font),
            "--source",
            str(self.fixture.root),
            "--output",
            str(self.output),
            "--work-dir",
            str(self.root / "work"),
            "--face",
            "5",
        )
        self.assertEqual(code, 2)
        self.assertIn("does not exist", text)

    def test_source_required(self) -> None:
        code, text = self.run_cli(
            "--font",
            str(self.font),
            "--output",
            str(self.output),
            "--work-dir",
            str(self.root / "work"),
        )
        self.assertEqual(code, 2)
        self.assertIn("pass --source", text)


if __name__ == "__main__":
    unittest.main()
