"""Tests for the standalone boot patch tool (no images or devices needed)."""

from __future__ import annotations

import shutil
import struct
import sys
import tempfile
import unittest
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = TOOL_DIR.parents[1]
for path in (str(TOOL_DIR), str(REPO_ROOT)):
    if path not in sys.path:
        sys.path.insert(0, path)

from boot_patch.bootimg import (  # noqa: E402
    SIGNATURE_SIZE_OFFSET,
    apply_boot_signature,
    parse_footer_props,
)
from boot_patch.cli import find_boot_image  # noqa: E402
from boot_patch.errors import BootPatchError, KernelMismatch  # noqa: E402
from boot_patch.kernel import (  # noqa: E402
    KernelInfo,
    check_compatible,
    kernel_info,
    parse_kmi,
)
from boot_patch.patch import patch_tree  # noqa: E402
from boot_patch.ramdisk import (  # noqa: E402
    FORMAT_FRAME,
    FORMAT_GZIP,
    FORMAT_LEGACY,
    FORMAT_NONE,
    compress,
    decompress,
    detect_format,
    extract,
    pack,
)

VERSION = "5.10.233-android12-9-00001-g3f8134695cb5-ab13232202"


def _kernel_image(root: Path, version: str = VERSION) -> Path:
    data = bytearray(0x100)
    data[0x38:0x3C] = b"ARMd"
    data[0x40 : 0x40 + len(version)] = version.encode()
    path = root / "Image"
    path.write_bytes(bytes(data))
    return path


def _tree(root: Path) -> Path:
    (root / "system" / "bin").mkdir(parents=True)
    (root / "init").write_bytes(b"stock init")
    return root


class KernelTests(unittest.TestCase):
    def test_parse_kmi(self) -> None:
        self.assertEqual(parse_kmi(VERSION), "android12-5.10")

    def test_kernel_info(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            info = kernel_info(_kernel_image(Path(temporary)))
        self.assertEqual(info.version, VERSION)
        self.assertEqual(info.kmi, "android12-5.10")
        self.assertEqual(info.arch, "aarch64")

    def test_same_kmi_is_compatible_with_patch_warning(self) -> None:
        old = KernelInfo("5.10.233-android12-9", "android12-5.10", "aarch64")
        new = KernelInfo("5.10.272-android12-9", "android12-5.10", "aarch64")
        warnings = check_compatible(old, new)
        self.assertEqual(len(warnings), 1)
        self.assertIn("5.10.272", warnings[0])

    def test_different_kmi_is_rejected(self) -> None:
        old = KernelInfo("5.10.233-android12-9", "android12-5.10", "aarch64")
        new = KernelInfo("5.15.100-android13-8", "android13-5.15", "aarch64")
        with self.assertRaises(KernelMismatch):
            check_compatible(old, new)
        warnings = check_compatible(old, new, allow_mismatch=True)
        self.assertTrue(any("mismatch" in warning for warning in warnings))


class PatchTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.tree = _tree(self.root / "ramdisk")
        self.ksuinit = self.root / "ksuinit"
        self.module = self.root / "kernelsu.ko"
        self.ksuinit.write_bytes(b"ksuinit")
        self.module.write_bytes(b"module")

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_installs_kernelsu_layout(self) -> None:
        actions = patch_tree(self.tree, self.ksuinit, self.module)

        self.assertEqual((self.tree / "init").read_bytes(), b"ksuinit")
        self.assertEqual((self.tree / "init.real").read_bytes(), b"stock init")
        self.assertEqual((self.tree / "kernelsu.ko").read_bytes(), b"module")
        self.assertEqual((self.tree / "ksu_config").read_text(), "bundled=1")
        self.assertEqual((self.tree / "init").stat().st_mode & 0o777, 0o755)
        self.assertIn("init -> init.real", actions)

    def test_repatch_keeps_init_real_and_config_flags(self) -> None:
        patch_tree(self.tree, self.ksuinit, self.module)
        (self.tree / "ksu_config").write_text("foo=1 bundled=1")
        self.ksuinit.write_bytes(b"new ksuinit")
        self.module.write_bytes(b"new module")

        patch_tree(self.tree, self.ksuinit, self.module)

        self.assertEqual((self.tree / "init").read_bytes(), b"new ksuinit")
        self.assertEqual((self.tree / "init.real").read_bytes(), b"stock init")
        self.assertEqual((self.tree / "kernelsu.ko").read_bytes(), b"new module")
        self.assertEqual(
            (self.tree / "ksu_config").read_text(), "foo=1 bundled=1"
        )

    def test_magisk_ramdisk_is_rejected(self) -> None:
        (self.tree / "init.magisk.rc").write_text("")
        with self.assertRaises(BootPatchError):
            patch_tree(self.tree, self.ksuinit, self.module)

    def test_missing_init_is_rejected(self) -> None:
        (self.tree / "init").unlink()
        with self.assertRaises(BootPatchError):
            patch_tree(self.tree, self.ksuinit, self.module)


class RamdiskTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_detect_format(self) -> None:
        cases = {
            FORMAT_LEGACY: b"\x02\x21\x4c\x18rest",
            FORMAT_FRAME: b"\x04\x22\x4d\x18rest",
            FORMAT_GZIP: b"\x1f\x8brest",
            FORMAT_NONE: b"070701rest",
        }
        for expected, data in cases.items():
            path = self.root / expected
            path.write_bytes(data)
            self.assertEqual(detect_format(path), expected)

    @unittest.skipIf(shutil.which("cpio") is None, "cpio is not installed")
    def test_pack_and_extract_roundtrip(self) -> None:
        tree = _tree(self.root / "tree")
        (tree / "system" / "bin" / "tool").write_bytes(b"\x7fELF")
        (tree / "system" / "bin" / "link").symlink_to("tool")

        archive = self.root / "ramdisk.cpio"
        pack(tree, archive)
        out = self.root / "out"
        extract(archive, out)

        self.assertEqual((out / "system/bin/tool").read_bytes(), b"\x7fELF")
        self.assertEqual((out / "system/bin/link").readlink(), Path("tool"))

    @unittest.skipIf(shutil.which("lz4") is None, "lz4 is not installed")
    def test_lz4_roundtrip_keeps_format(self) -> None:
        archive = self.root / "ramdisk.cpio"
        archive.write_bytes(b"070701" + b"payload" * 100)
        for fmt in (FORMAT_LEGACY, FORMAT_FRAME):
            compressed = self.root / f"{fmt}.lz4"
            compress(archive, compressed, fmt)
            self.assertEqual(detect_format(compressed), fmt)
            output = self.root / f"{fmt}.cpio"
            decompress(compressed, output)
            self.assertEqual(output.read_bytes(), archive.read_bytes())


class BootSignatureTests(unittest.TestCase):
    def _image(self, root: Path, existing: bytes = b"") -> Path:
        data = bytearray(0x1000)
        data[:8] = b"ANDROID!"
        struct.pack_into("<I", data, 40, 4)
        if existing:
            struct.pack_into("<I", data, SIGNATURE_SIZE_OFFSET, len(existing))
            data += existing
        path = root / "boot.img"
        path.write_bytes(bytes(data))
        return path

    def test_appends_signature_and_updates_header(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            image = self._image(Path(temporary))
            signature = b"AVB0" + b"\x00" * 4092

            apply_boot_signature(image, signature)

            data = image.read_bytes()
            self.assertEqual(
                struct.unpack_from("<I", data, SIGNATURE_SIZE_OFFSET)[0],
                len(signature),
            )
            self.assertEqual(data[-len(signature) :], signature)

    def test_replaces_an_existing_signature(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            old = b"AVB0" + b"\x00" * 4092
            image = self._image(Path(temporary), existing=old)
            new = b"AVB0" + b"\x01" * 4092

            apply_boot_signature(image, new)

            data = image.read_bytes()
            self.assertEqual(
                struct.unpack_from("<I", data, SIGNATURE_SIZE_OFFSET)[0],
                len(new),
            )
            self.assertEqual(data[-len(new) :], new)


class FooterPropsTests(unittest.TestCase):
    def test_reads_boot_props_and_keeps_duplicates_out(self) -> None:
        text = """
    Prop: com.android.build.boot.fingerprint -> 'iQOO/2022i/2022:12/SP2A.220305.013/compiler250809163527:user/release-keys'
    Prop: com.android.build.boot.os_version -> '12'
    Prop: com.android.build.boot.security_patch -> '2025-02-01'
    Prop: com.android.build.boot.security_patch -> '2025-02-01'
"""
        self.assertEqual(
            parse_footer_props(text),
            [
                (
                    "com.android.build.boot.fingerprint",
                    "iQOO/2022i/2022:12/SP2A.220305.013/compiler250809163527:user/release-keys",
                ),
                ("com.android.build.boot.os_version", "12"),
                ("com.android.build.boot.security_patch", "2025-02-01"),
            ],
        )

    def test_ignores_unrelated_lines(self) -> None:
        text = "  Salt: abc\n  Prop: something\n  Prop: key -> value\n"
        self.assertEqual(parse_footer_props(text), [("key", "value")])


class CliTests(unittest.TestCase):
    def test_find_boot_image_file_and_ota_directory(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            direct = root / "boot.img"
            direct.write_bytes(b"ANDROID!")
            self.assertEqual(find_boot_image(direct), direct)

            ota = root / "ota"
            (ota / "firmware-update").mkdir(parents=True)
            nested = ota / "firmware-update" / "boot.img"
            nested.write_bytes(b"ANDROID!")
            self.assertEqual(find_boot_image(ota), nested)

            with self.assertRaises(BootPatchError):
                find_boot_image(root / "missing")


if __name__ == "__main__":
    unittest.main()
