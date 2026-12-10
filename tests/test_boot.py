"""Tests for the replaceable boot partition (no packages or devices)."""

from __future__ import annotations

import struct
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from ota2fastboot.boot import BootImage, inspect_boot, prepare_boot  # noqa: E402
from ota2fastboot.errors import ToolError  # noqa: E402


def _write_raw(path: Path, size: int) -> None:
    data = bytearray(size)
    data[:8] = b"ANDROID!"
    path.write_bytes(bytes(data))


def _write_avb_raw(path: Path, data_size: int, partition_size: int) -> None:
    data = bytearray(partition_size)
    data[:8] = b"ANDROID!"
    footer = bytearray(64)
    footer[:4] = b"AVBf"
    struct.pack_into(">Q", footer, 12, data_size)
    data[partition_size - 64 :] = footer
    path.write_bytes(bytes(data))


def _write_sparse(path: Path) -> None:
    header = bytearray(28)
    struct.pack_into("<I", header, 0, 0xED26FF3A)
    struct.pack_into("<H", header, 4, 1)
    struct.pack_into("<H", header, 6, 0)
    struct.pack_into("<H", header, 8, 28)
    struct.pack_into("<H", header, 10, 12)
    struct.pack_into("<I", header, 12, 4096)
    struct.pack_into("<I", header, 16, 2)
    struct.pack_into("<I", header, 20, 1)
    path.write_bytes(bytes(header))


class _Log:
    def __init__(self) -> None:
        self.lines: list[str] = []

    def __call__(self, message: str) -> None:
        self.lines.append(message)


class InspectBootTests(unittest.TestCase):
    def test_accepts_a_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            image = Path(tmp) / "boot-patched.img"
            _write_raw(image, 4096)

            info = inspect_boot(image, None, _Log())

            self.assertEqual(info.image, image.resolve())
            self.assertEqual(info.data_size, 4096)
            self.assertEqual(info.partition_size, 4096)
            self.assertFalse(info.signed)

    def test_accepts_ota_directory_layouts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_raw(root / "boot.img", 2048)
            self.assertEqual(
                inspect_boot(root, None, _Log()).image,
                (root / "boot.img").resolve(),
            )

            nested = root / "ota"
            (nested / "firmware-update").mkdir(parents=True)
            _write_raw(nested / "firmware-update" / "boot.img", 2048)
            self.assertEqual(
                inspect_boot(nested, None, _Log()).image,
                (nested / "firmware-update" / "boot.img").resolve(),
            )

    def test_directory_without_boot_img_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ToolError):
                inspect_boot(Path(tmp), None, _Log())

    def test_non_boot_image_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            image = Path(tmp) / "boot.img"
            image.write_bytes(b"not a boot image")
            with self.assertRaises(ToolError):
                inspect_boot(image, None, _Log())

    def test_sparse_image_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            image = Path(tmp) / "boot.img"
            _write_sparse(image)
            with self.assertRaises(ToolError):
                inspect_boot(image, None, _Log())

    def test_avb_footer_supplies_data_size(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            image = Path(tmp) / "boot.img"
            _write_avb_raw(image, data_size=8192, partition_size=16384)

            info = inspect_boot(image, None, _Log())

            self.assertTrue(info.signed)
            self.assertEqual(info.data_size, 8192)
            self.assertEqual(info.partition_size, 16384)

    def test_stock_image_defines_partition_size(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            image = root / "boot-patched.img"
            stock = root / "stock-boot.img"
            _write_raw(image, 8192)
            _write_raw(stock, 16384)

            info = inspect_boot(image, stock, _Log())

            self.assertEqual(info.partition_size, 16384)

    def test_image_larger_than_partition_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            image = root / "boot-patched.img"
            stock = root / "stock-boot.img"
            _write_raw(image, 32768)
            _write_raw(stock, 16384)

            with self.assertRaises(ToolError):
                inspect_boot(image, stock, _Log())

    def test_to_dict_uses_names(self) -> None:
        info = BootImage(
            source=Path("/tmp/out"),
            image=Path("/tmp/out/boot.img"),
            data_size=4096,
            partition_size=8192,
            signed=True,
        )

        data = info.to_dict()

        self.assertEqual(data["source"], "out")
        self.assertEqual(data["image"], "boot.img")
        self.assertTrue(data["signed"])


class PrepareBootTests(unittest.TestCase):
    def test_copies_raw_image_without_touching_the_input(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "boot-patched.img"
            target = root / "raw" / "boot.img"
            _write_raw(source, 4096)
            info = inspect_boot(source, None, _Log())

            prepare_boot(info, target, _Log())

            self.assertEqual(target.read_bytes(), source.read_bytes())
            self.assertEqual(info.image, target)

    def test_refuses_to_overwrite_the_input(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "boot.img"
            _write_raw(source, 4096)
            info = inspect_boot(source, None, _Log())

            with self.assertRaises(ToolError):
                prepare_boot(info, source, _Log())


if __name__ == "__main__":
    unittest.main()
