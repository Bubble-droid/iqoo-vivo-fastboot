"""Tests for the replaceable recovery partition (no packages or devices)."""

from __future__ import annotations

import struct
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from ota2fastboot.errors import ToolError  # noqa: E402
from ota2fastboot.recovery import (  # noqa: E402
    RecoveryImage,
    inspect_recovery,
    prepare_recovery,
)


def _write_raw(path: Path, size: int) -> None:
    path.write_bytes(bytes(size))


def _write_avb_raw(path: Path, data_size: int, partition_size: int) -> None:
    data = bytearray(partition_size)
    footer = bytearray(64)
    footer[:4] = b"AVBf"
    struct.pack_into(">Q", footer, 12, data_size)
    data[partition_size - 64 :] = footer
    path.write_bytes(bytes(data))


def _write_sparse(path: Path, blocks: int = 2) -> None:
    header = bytearray(28)
    struct.pack_into("<I", header, 0, 0xED26FF3A)
    struct.pack_into("<H", header, 4, 1)  # major
    struct.pack_into("<H", header, 6, 0)  # minor
    struct.pack_into("<H", header, 8, 28)  # file header size
    struct.pack_into("<H", header, 10, 12)  # chunk header size
    struct.pack_into("<I", header, 12, 4096)  # block size
    struct.pack_into("<I", header, 16, blocks)  # total blocks
    struct.pack_into("<I", header, 20, 1)  # total chunks
    struct.pack_into("<I", header, 24, 0)  # checksum
    path.write_bytes(bytes(header))


class _Log:
    def __init__(self) -> None:
        self.lines: list[str] = []

    def __call__(self, message: str) -> None:
        self.lines.append(message)


class InspectRecoveryTests(unittest.TestCase):
    def test_accepts_a_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            image = Path(tmp) / "twrp.img"
            _write_raw(image, 4096)

            info = inspect_recovery(image, None, _Log())

            self.assertEqual(info.image, image.resolve())
            self.assertEqual(info.data_size, 4096)
            self.assertEqual(info.partition_size, 4096)
            self.assertFalse(info.sparse)

    def test_accepts_a_directory_with_recovery_img(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_raw(root / "recovery.img", 2048)

            info = inspect_recovery(root, None, _Log())

            self.assertEqual(info.image, (root / "recovery.img").resolve())

    def test_missing_directory_fails(self) -> None:
        with self.assertRaises(ToolError):
            inspect_recovery(Path("/nonexistent/recovery"), None, _Log())

    def test_directory_without_recovery_img_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ToolError):
                inspect_recovery(Path(tmp), None, _Log())

    def test_avb_footer_supplies_data_size(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            image = Path(tmp) / "recovery.img"
            _write_avb_raw(image, data_size=8192, partition_size=16384)

            info = inspect_recovery(image, None, _Log())

            self.assertTrue(info.signed)
            self.assertEqual(info.data_size, 8192)
            self.assertEqual(info.partition_size, 16384)

    def test_sparse_image_is_detected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            image = Path(tmp) / "recovery.img"
            _write_sparse(image, blocks=2)

            info = inspect_recovery(image, None, _Log())

            self.assertTrue(info.sparse)
            self.assertEqual(info.data_size, 8192)
            self.assertFalse(info.signed)

    def test_stock_image_defines_partition_size(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            image = root / "twrp.img"
            stock = root / "stock-recovery.img"
            _write_raw(image, 8192)
            _write_raw(stock, 16384)

            info = inspect_recovery(image, stock, _Log())

            self.assertEqual(info.partition_size, 16384)

    def test_image_larger_than_partition_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            image = root / "twrp.img"
            stock = root / "stock-recovery.img"
            _write_raw(image, 32768)
            _write_raw(stock, 16384)

            with self.assertRaises(ToolError):
                inspect_recovery(image, stock, _Log())

    def test_to_dict_uses_names(self) -> None:
        info = RecoveryImage(
            source=Path("/tmp/out"),
            image=Path("/tmp/out/recovery.img"),
            sparse=False,
            data_size=4096,
            partition_size=8192,
            signed=True,
        )

        data = info.to_dict()

        self.assertEqual(data["source"], "out")
        self.assertEqual(data["image"], "recovery.img")
        self.assertTrue(data["signed"])


class PrepareRecoveryTests(unittest.TestCase):
    def test_copies_raw_image_without_touching_the_input(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "twrp.img"
            target = root / "raw" / "recovery.img"
            _write_raw(source, 4096)
            info = inspect_recovery(source, None, _Log())

            prepare_recovery(info, target, _Log())

            self.assertEqual(target.read_bytes(), source.read_bytes())
            self.assertEqual(info.image, target)

    def test_refuses_to_overwrite_the_input(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "recovery.img"
            _write_raw(source, 4096)
            info = inspect_recovery(source, None, _Log())

            with self.assertRaises(ToolError):
                prepare_recovery(info, source, _Log())


if __name__ == "__main__":
    unittest.main()
