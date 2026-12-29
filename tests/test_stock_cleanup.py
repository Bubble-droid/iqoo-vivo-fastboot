"""Tests for GSI stock-partition cleanup detection and merging."""

from __future__ import annotations

import io
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from ota2fastboot.cli import make_parser  # noqa: E402
from ota2fastboot.overrides import (  # noqa: E402
    OVERRIDE_PARTITIONS,
    OverridePlan,
    apply_overrides,
    load_overrides,
)
from ota2fastboot.report import render_build_md  # noqa: E402
from ota2fastboot.stock_cleanup import (  # noqa: E402
    ApkManifest,
    CleanupItem,
    StockCleanupPlan,
    _Detector,
    merge_cleanup_plan,
    parse_axml_manifest,
)


# ---------------------------------------------------------------------------
# Minimal binary AndroidManifest.xml builder


def _string_pool(strings: list[str]) -> bytes:
    data = bytearray()
    offsets: list[int] = []
    for value in strings:
        offsets.append(len(data))
        encoded = value.encode("utf-16-le")
        data += struct.pack("<H", len(value)) + encoded + b"\x00\x00"
    while len(data) % 4:
        data += b"\x00"
    header_size = 28
    strings_start = header_size + 4 * len(strings)
    size = strings_start + len(data)
    header = struct.pack(
        "<HHIIIIII",
        0x0001,
        header_size,
        size,
        len(strings),
        0,
        0,
        strings_start,
        0,
    )
    return header + b"".join(struct.pack("<I", item) for item in offsets) + bytes(data)


class _Pool:
    def __init__(self) -> None:
        self.strings: list[str] = []
        self.index: dict[str, int] = {}

    def get(self, value: str) -> int:
        if value not in self.index:
            self.index[value] = len(self.strings)
            self.strings.append(value)
        return self.index[value]


def _start_chunk(
    pool: _Pool,
    name: str,
    attrs: list[tuple[str, str | int | bool]],
) -> bytes:
    name_idx = pool.get(name)
    encoded_attrs: list[tuple[int, int, int, int, int, int]] = []
    for attr_name, value in attrs:
        attr_idx = pool.get(attr_name)
        if isinstance(value, str):
            raw = pool.get(value)
            data_type = 0x03
            data = raw
        elif isinstance(value, bool):
            raw = 0xFFFFFFFF
            data_type = 0x12
            data = 1 if value else 0
        else:
            raw = 0xFFFFFFFF
            data_type = 0x10
            data = value & 0xFFFFFFFF
        encoded_attrs.append((attr_idx, raw, data_type, data))
    attr_ext = struct.pack(
        "<IIHHHHHH",
        0xFFFFFFFF,
        name_idx,
        20,
        20,
        len(encoded_attrs),
        0,
        0,
        0,
    )
    body = bytearray(attr_ext)
    for attr_idx, raw, data_type, data in encoded_attrs:
        body += struct.pack(
            "<IIIHBBI",
            0xFFFFFFFF,
            attr_idx,
            raw,
            8,
            0,
            data_type,
            data,
        )
    size = 16 + len(body)
    header = struct.pack("<HHIII", 0x0102, 16, size, 0, 0)
    return header + bytes(body)


def _end_chunk(pool: _Pool, name: str) -> bytes:
    name_idx = pool.get(name)
    return struct.pack(
        "<HHIIIII", 0x0103, 16, 24, 0, 0, 0xFFFFFFFF, name_idx
    )


def _manifest_bytes(
    *,
    package: str,
    version_code: int | None = None,
    min_sdk: int | None = None,
    shared_user_id: str | None = None,
    overlay_target: str | None = None,
    overlay_static: bool | None = None,
    uses_libraries: list[tuple[str, bool]] | None = None,
) -> bytes:
    pool = _Pool()
    chunks: list[bytes] = []
    manifest_attrs: list[tuple[str, str | int | bool]] = [("package", package)]
    if version_code is not None:
        manifest_attrs.append(("versionCode", version_code))
    if shared_user_id is not None:
        manifest_attrs.append(("sharedUserId", shared_user_id))
    chunks.append(_start_chunk(pool, "manifest", manifest_attrs))
    if min_sdk is not None:
        chunks.append(_start_chunk(pool, "uses-sdk", [("minSdkVersion", min_sdk)]))
        chunks.append(_end_chunk(pool, "uses-sdk"))
    if overlay_target is not None:
        overlay_attrs: list[tuple[str, str | int | bool]] = [
            ("targetPackage", overlay_target)
        ]
        if overlay_static is not None:
            overlay_attrs.append(("isStatic", overlay_static))
        chunks.append(_start_chunk(pool, "overlay", overlay_attrs))
        chunks.append(_end_chunk(pool, "overlay"))
    for library, required in uses_libraries or []:
        chunks.append(
            _start_chunk(
                pool,
                "uses-library",
                [("name", library), ("required", required)],
            )
        )
        chunks.append(_end_chunk(pool, "uses-library"))
    chunks.append(_end_chunk(pool, "manifest"))
    pool_chunk = _string_pool(pool.strings)
    size = 8 + len(pool_chunk) + sum(len(chunk) for chunk in chunks)
    header = struct.pack("<HHI", 0x0003, 8, size)
    return header + pool_chunk + b"".join(chunks)


def _apk_bytes(**kwargs: object) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("AndroidManifest.xml", _manifest_bytes(**kwargs))
    return buffer.getvalue()


class _FakeImage:
    def __init__(
        self,
        files: dict[str, bytes] | None = None,
        *,
        symlinks: dict[str, str] | None = None,
        extra_entries: list[tuple[str, str, int]] | None = None,
    ) -> None:
        self.files = files or {}
        self.symlinks = symlinks or {}
        self._entries: dict[str, tuple[str, int]] = {}
        for rel, data in self.files.items():
            self._entries[rel] = ("file", len(data))
        for rel, target in self.symlinks.items():
            self._entries[rel] = ("symlink", len(target))
        for rel, kind, size in extra_entries or []:
            self._entries[rel] = (kind, size)

    def entries(self) -> list[tuple[str, str, int]]:
        return sorted(
            (rel, kind, size) for rel, (kind, size) in self._entries.items()
        )

    def read_bytes(self, rel: str) -> bytes:
        return self.files[rel]

    def read_symlink(self, rel: str) -> str | None:
        return self.symlinks.get(rel)


def _detector(
    gsi: _FakeImage,
    stock: dict[str, _FakeImage],
    *,
    sdk: int | None = 37,
) -> tuple[_Detector, tempfile.TemporaryDirectory[str]]:
    temp = tempfile.TemporaryDirectory(prefix="stock-cleanup-test-")
    detector = _Detector(gsi, stock, Path(temp.name), lambda _message: None, sdk)
    return detector, temp


class ManifestParserTests(unittest.TestCase):
    def test_parses_manifest_fields(self) -> None:
        raw = _manifest_bytes(
            package="com.example.app",
            version_code=42,
            min_sdk=33,
            shared_user_id="android.uid.system",
            overlay_target="android",
            overlay_static=True,
            uses_libraries=[("org.example.lib", True), ("optional.lib", False)],
        )
        manifest = parse_axml_manifest(raw)
        self.assertEqual(manifest.package, "com.example.app")
        self.assertEqual(manifest.version_code, 42)
        self.assertEqual(manifest.min_sdk, 33)
        self.assertEqual(manifest.shared_user_id, "android.uid.system")
        self.assertEqual(manifest.overlay_target, "android")
        self.assertTrue(manifest.overlay_static)
        self.assertEqual(
            manifest.uses_libraries,
            [("org.example.lib", True), ("optional.lib", False)],
        )

    def test_rejects_non_axml(self) -> None:
        with self.assertRaises(ValueError):
            parse_axml_manifest(b"not binary xml")


class DetectionTests(unittest.TestCase):
    def test_removes_oat_and_keeps_apk(self) -> None:
        apk = _apk_bytes(package="com.example.foo")
        gsi = _FakeImage({"system/bin/linker64": b"x"})
        vendor = _FakeImage(
            {"app/Foo/Foo.apk": apk},
            extra_entries=[
                ("app/Foo/oat", "dir", 0),
                ("app/Foo/oat/arm64", "dir", 0),
                ("app/Foo/oat/arm64/Foo.odex", "file", 100),
                ("app/Foo/oat/arm64/Foo.vdex", "file", 50),
            ],
        )
        detector, temp = _detector(gsi, {"vendor": vendor})
        try:
            plan = detector.run()
        finally:
            detector.close()
            temp.cleanup()
        self.assertEqual(plan.removals(), {"vendor": ["app/Foo/oat"]})
        self.assertEqual(plan.total_bytes(), 150)
        self.assertNotIn(
            "app/Foo/Foo.apk",
            [item.path for item in plan.items],
        )

    def test_overlay_target_missing_is_removed(self) -> None:
        overlay = _apk_bytes(
            package="com.example.overlay",
            overlay_target="com.missing.package",
            overlay_static=True,
        )
        gsi = _FakeImage({"system/bin/linker64": b"x"})
        vendor = _FakeImage({"overlay/Old/Old.apk": overlay})
        detector, temp = _detector(gsi, {"vendor": vendor})
        try:
            plan = detector.run()
        finally:
            detector.close()
            temp.cleanup()
        self.assertEqual(plan.removals(), {"vendor": ["overlay/Old/Old.apk"]})
        self.assertIn("com.missing.package", plan.items[0].reason)

    def test_overlay_resource_checks(self) -> None:
        framework = _apk_bytes(package="android")
        keep = _apk_bytes(
            package="com.example.keep",
            overlay_target="android",
            overlay_static=True,
        )
        drop = _apk_bytes(
            package="com.example.drop",
            overlay_target="android",
            overlay_static=True,
        )
        partial = _apk_bytes(
            package="com.example.partial",
            overlay_target="android",
            overlay_static=True,
        )
        gsi = _FakeImage(
            {"system/framework/framework-res.apk": framework},
        )
        vendor = _FakeImage(
            {
                "overlay/Keep/Keep.apk": keep,
                "overlay/Drop/Drop.apk": drop,
                "overlay/Partial/Partial.apk": partial,
            }
        )
        detector, temp = _detector(gsi, {"vendor": vendor})
        detector.aapt2 = "aapt2"
        resource_map = {
            "overlay/Keep/Keep.apk": {("bool", "present")},
            "overlay/Drop/Drop.apk": {("bool", "absent")},
            "overlay/Partial/Partial.apk": {
                ("bool", "present"),
                ("bool", "absent"),
            },
            "system/framework/framework-res.apk": {("bool", "present")},
        }
        detector.dump_resources = lambda info: resource_map.get(info.rel)  # type: ignore[method-assign]
        try:
            plan = detector.run()
        finally:
            detector.close()
            temp.cleanup()
        self.assertEqual(plan.removals(), {"vendor": ["overlay/Drop/Drop.apk"]})
        self.assertIn("all overlaid resources", plan.items[0].reason)

    def test_overlay_with_no_resources_parser_is_kept(self) -> None:
        framework = _apk_bytes(package="android")
        overlay = _apk_bytes(
            package="com.example.unknown",
            overlay_target="android",
            overlay_static=True,
        )
        gsi = _FakeImage({"system/framework/framework-res.apk": framework})
        vendor = _FakeImage({"overlay/Unknown/Unknown.apk": overlay})
        detector, temp = _detector(gsi, {"vendor": vendor})
        detector.aapt2 = "aapt2"
        detector.dump_resources = lambda info: None  # type: ignore[method-assign]
        try:
            plan = detector.run()
        finally:
            detector.close()
            temp.cleanup()
        self.assertEqual(plan.removals(), {})

    def test_unusable_apks(self) -> None:
        framework = _apk_bytes(package="android")
        too_new = _apk_bytes(package="com.example.new", min_sdk=99)
        missing_lib = _apk_bytes(
            package="com.example.lib",
            uses_libraries=[("org.example.missing", True)],
        )
        platform_uid = _apk_bytes(
            package="com.example.platform",
            shared_user_id="android.uid.system",
        )
        gsi = _FakeImage(
            {
                "system/framework/framework-res.apk": framework,
                "system/etc/permissions/platform.xml": b"<permissions/>",
            }
        )
        vendor = _FakeImage(
            {
                "app/New/New.apk": too_new,
                "app/Lib/Lib.apk": missing_lib,
                "app/Platform/Platform.apk": platform_uid,
            }
        )
        detector, temp = _detector(gsi, {"vendor": vendor})
        certs = {
            "system:system/framework/framework-res.apk": "platform",
            "vendor:app/Platform/Platform.apk": "other",
        }
        detector.apk_cert = lambda info: certs.get(  # type: ignore[method-assign]
            f"{info.partition}:{info.rel}"
        )
        try:
            plan = detector.run()
        finally:
            detector.close()
            temp.cleanup()
        removed = set(plan.removals().get("vendor", []))
        self.assertEqual(
            removed,
            {
                "app/New/New.apk",
                "app/Lib/Lib.apk",
                "app/Platform/Platform.apk",
            },
        )

    def test_provided_library_is_not_removed(self) -> None:
        apk = _apk_bytes(
            package="com.example.lib",
            uses_libraries=[("org.example.present", True)],
        )
        gsi = _FakeImage(
            {
                "system/etc/permissions/platform.xml": (
                    b'<permissions><library name="org.example.present"/></permissions>'
                )
            }
        )
        vendor = _FakeImage({"app/Lib/Lib.apk": apk})
        detector, temp = _detector(gsi, {"vendor": vendor})
        try:
            plan = detector.run()
        finally:
            detector.close()
            temp.cleanup()
        self.assertEqual(plan.removals(), {})

    def test_shadowed_package_version_rules(self) -> None:
        gsi_app = _apk_bytes(package="com.example.same", version_code=10)
        older = _apk_bytes(package="com.example.same", version_code=9)
        newer = _apk_bytes(package="com.example.same", version_code=11)
        gsi = _FakeImage({"system/app/Same/Same.apk": gsi_app})
        vendor = _FakeImage(
            {
                "app/Older/Older.apk": older,
                "app/Newer/Newer.apk": newer,
            }
        )
        detector, temp = _detector(gsi, {"vendor": vendor})
        certs = {
            "system:system/app/Same/Same.apk": "gsi",
            "vendor:app/Older/Older.apk": "stock",
            "vendor:app/Newer/Newer.apk": "stock",
        }
        detector.apk_cert = lambda info: certs.get(  # type: ignore[method-assign]
            f"{info.partition}:{info.rel}"
        )
        try:
            plan = detector.run()
        finally:
            detector.close()
            temp.cleanup()
        self.assertEqual(
            plan.removals().get("vendor"),
            ["app/Older/Older.apk"],
        )

    def test_lib_bin_is_report_only(self) -> None:
        gsi = _FakeImage({"system/lib64/libc.so": b"not elf"})
        vendor = _FakeImage(
            {},
            symlinks={"lib64/libgone.so": "/vendor/lib64/missing.so"},
            extra_entries=[
                ("lib64/libfoo.so", "file", 10),
            ],
        )
        vendor.files["lib64/libfoo.so"] = b"not elf"
        detector, temp = _detector(gsi, {"vendor": vendor})
        try:
            plan = detector.run()
        finally:
            detector.close()
            temp.cleanup()
        self.assertEqual(plan.removals(), {})
        reasons = [item.reason for item in plan.candidates]
        self.assertTrue(any("dangling internal symlink" in reason for reason in reasons))
        self.assertIn("lib_bin", plan.scanned)
        self.assertGreaterEqual(plan.scanned["lib_bin"]["files"], 1)


class MergeTests(unittest.TestCase):
    def test_user_removal_and_file_take_priority(self) -> None:
        with tempfile.TemporaryDirectory(prefix="stock-merge-test-") as tmp:
            root = Path(tmp)
            (root / "vendor" / "app" / "Foo").mkdir(parents=True)
            (root / "vendor" / "app" / "Foo" / "Foo.apk").write_bytes(b"apk")
            (root / "remove.txt").write_text(
                "vendor/app/Bar/oat\n",
                encoding="utf-8",
            )
            plan = load_overrides(root, {"vendor"})
            cleanup = StockCleanupPlan(
                items=[
                    CleanupItem(
                        partition="vendor",
                        path="app/Bar/oat",
                        category="art",
                        reason="art",
                    ),
                    CleanupItem(
                        partition="vendor",
                        path="app/Foo/Foo.apk",
                        category="apk",
                        reason="apk",
                    ),
                    CleanupItem(
                        partition="vendor",
                        path="overlay/Old/Old.apk",
                        category="overlay",
                        reason="overlay",
                    ),
                ]
            )
            merged, accepted = merge_cleanup_plan(
                plan,
                cleanup,
                {"vendor"},
                lambda _message: None,
            )
            assert merged is not None
            self.assertEqual(
                [item.path for item in accepted],
                ["overlay/Old/Old.apk"],
            )
            self.assertIn("app/Bar/oat", merged.removals["vendor"])
            self.assertIn("overlay/Old/Old.apk", merged.removals["vendor"])

    def test_creates_plan_when_none(self) -> None:
        cleanup = StockCleanupPlan(
            items=[
                CleanupItem(
                    partition="vendor",
                    path="overlay/Old/Old.apk",
                    category="overlay",
                    reason="overlay",
                )
            ]
        )
        merged, accepted = merge_cleanup_plan(
            None,
            cleanup,
            {"vendor"},
            lambda _message: None,
        )
        assert merged is not None
        self.assertEqual(merged.removals["vendor"], ["overlay/Old/Old.apk"])
        self.assertEqual(len(accepted), 1)
        for partition in OVERRIDE_PARTITIONS:
            self.assertIn(partition, merged.removals)


class ReportTests(unittest.TestCase):
    def test_cleanup_report_shows_exact_partition_sizes(self) -> None:
        text = render_build_md(
            package=Path("ota"),
            props={"pre-device": "device", "post-build": "build", "post-version": "v"},
            device_size=14 * 1024**3,
            device_size_source="built-in default",
            super_parts={"vendor": 1665556480},
            oem_name="oem",
            oem_note="",
            vgc_name="vgc",
            vgc_note="",
            records=[],
            log=lambda _message: None,
            stock_cleanup={
                "removed": {
                    "items": 1,
                    "bytes": 10,
                    "partitions": {
                        "vendor": {
                            "items": 1,
                            "bytes": 10,
                            "categories": {"overlay": 1},
                        }
                    },
                },
                "size_changes": {
                    "grown": [],
                    "shrunk": [
                        {
                            "partition": "vendor",
                            "from": 1704067072,
                            "to": 1665556480,
                            "fs": 1652367360,
                        }
                    ],
                },
            },
        )
        self.assertIn("1704067072", text)
        self.assertIn("1665556480", text)
        self.assertIn("1652367360", text)


class CliTests(unittest.TestCase):
    def test_keep_stock_files_flag(self) -> None:
        parser = make_parser()
        args = parser.parse_args(["ota", "--gsi", "gsi.img", "--avb-key", "key"])
        self.assertFalse(args.keep_stock_files)
        args = parser.parse_args(
            ["ota", "--gsi", "gsi.img", "--keep-stock-files"]
        )
        self.assertTrue(args.keep_stock_files)


@unittest.skipUnless(
    all(
        shutil.which(tool)
        for tool in ("mke2fs", "debugfs", "e2fsck", "resize2fs", "dumpe2fs")
    ),
    "e2fsprogs tools are required for the ext4 shrink test",
)
class Ext4ShrinkTests(unittest.TestCase):
    def test_cleanup_shrinks_ext4_partition(self) -> None:
        with tempfile.TemporaryDirectory(prefix="stock-ext4-test-") as tmp:
            root = Path(tmp)
            tree = root / "tree"
            (tree / "app" / "Foo" / "oat").mkdir(parents=True)
            (tree / "app" / "Foo" / "oat" / "Foo.odex").write_bytes(b"x" * 1024)
            (tree / "app" / "Foo" / "Foo.apk").write_bytes(b"apk")
            image = root / "vendor.img"
            subprocess.run(
                [
                    "mke2fs",
                    "-q",
                    "-t",
                    "ext4",
                    "-F",
                    "-b",
                    "4096",
                    "-d",
                    str(tree),
                    str(image),
                    "32768",
                ],
                check=True,
            )
            sizes = {"vendor": 32768 * 4096}
            plan = OverridePlan(
                root=root,
                partitions={},
                removals={name: [] for name in OVERRIDE_PARTITIONS},
                replacements={name: set() for name in OVERRIDE_PARTITIONS},
            )
            plan.removals["vendor"].append("app/Foo/oat")
            report = apply_overrides(
                plan,
                {"vendor": image},
                sizes,
                root / "work",
                lambda _message: None,
                shrink={"vendor"},
            )
            self.assertEqual(report["partitions"]["vendor"]["removed"], 1)
            self.assertEqual(len(report["shrunk"]), 1)
            self.assertLess(sizes["vendor"], 32768 * 4096)
            self.assertLessEqual(image.stat().st_size, sizes["vendor"])
            check = subprocess.run(
                ["e2fsck", "-fn", str(image)],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            self.assertEqual(check.returncode, 0, check.stderr.decode())


if __name__ == "__main__":
    unittest.main()
