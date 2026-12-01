"""Tests for the replaceable vendor blob partitions (no packages or devices)."""

from __future__ import annotations

import struct
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from ota2fastboot.blobs import (  # noqa: E402
    BlobImage,
    inspect_blobs,
    required_blob_size,
)
from ota2fastboot.errors import ToolError  # noqa: E402


def _write_erofs(path: Path, payload: int = 8192) -> int:
    data = bytearray(payload)
    struct.pack_into("<I", data, 1024, 0xE0F5E1E2)
    path.write_bytes(bytes(data))
    return payload


def _write_avb_erofs(path: Path, data_size: int, partition_size: int) -> None:
    data = bytearray(partition_size)
    struct.pack_into("<I", data, 1024, 0xE0F5E1E2)
    footer = bytearray(64)
    footer[:4] = b"AVBf"
    struct.pack_into(">Q", footer, 12, data_size)
    data[partition_size - 64 :] = footer
    path.write_bytes(bytes(data))


def _write_sparse(path: Path) -> None:
    header = bytearray(28)
    struct.pack_into("<I", header, 0, 0xED26FF3A)
    struct.pack_into("<H", header, 4, 1)  # major
    struct.pack_into("<H", header, 6, 0)  # minor
    struct.pack_into("<H", header, 8, 28)  # file header size
    struct.pack_into("<H", header, 10, 12)  # chunk header size
    struct.pack_into("<I", header, 12, 4096)  # block size
    struct.pack_into("<I", header, 16, 2)  # total blocks
    struct.pack_into("<I", header, 20, 1)  # total chunks
    struct.pack_into("<I", header, 24, 0)  # checksum
    path.write_bytes(bytes(header))


class _Log:
    def __init__(self) -> None:
        self.lines: list[str] = []

    def __call__(self, message: str) -> None:
        self.lines.append(message)


class InspectBlobsTests(unittest.TestCase):
    def test_reads_every_present_image(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_erofs(root / "vendor.img", payload=16384)
            _write_erofs(root / "vendor_dlkm.img", payload=4096)
            _write_erofs(root / "odm.img", payload=2048)

            log = _Log()
            blobs = inspect_blobs(root, log)

            self.assertEqual(sorted(blobs), ["odm", "vendor", "vendor_dlkm"])
            self.assertEqual(blobs["vendor"].filesystem, "erofs")
            self.assertFalse(blobs["vendor"].sparse)
            self.assertEqual(blobs["vendor"].data_size, 16384)

    def test_missing_images_are_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_erofs(root / "vendor.img")

            blobs = inspect_blobs(root, _Log())

            self.assertEqual(list(blobs), ["vendor"])

    def test_avb_footer_supplies_data_size(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_avb_erofs(root / "vendor.img", data_size=8192, partition_size=16384)

            blobs = inspect_blobs(root, _Log())

            self.assertEqual(blobs["vendor"].data_size, 8192)

    def test_sparse_image_is_detected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_sparse(root / "vendor_dlkm.img")

            blobs = inspect_blobs(root, _Log())

            self.assertTrue(blobs["vendor_dlkm"].sparse)
            self.assertIsNone(blobs["vendor_dlkm"].filesystem)

    def test_empty_directory_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ToolError):
                inspect_blobs(Path(tmp), _Log())

    def test_missing_directory_fails(self) -> None:
        with self.assertRaises(ToolError):
            inspect_blobs(Path("/nonexistent/vendor-blobs"), _Log())


class RequiredSizeTests(unittest.TestCase):
    def test_fits_in_original_partition(self) -> None:


        blob = BlobImage(
            name="vendor",
            source=Path("/tmp"),
            image=Path("/tmp/vendor.img"),
            sparse=False,
            data_size=16 * 1024 * 1024,
            filesystem="erofs",
        )
        needed = required_blob_size(blob)

        self.assertGreater(needed, blob.data_size)
        self.assertLess(needed, blob.data_size + 4 * 1024 * 1024)

    def test_aligned_to_block(self) -> None:


        blob = BlobImage(
            name="odm",
            source=Path("/tmp"),
            image=Path("/tmp/odm.img"),
            sparse=False,
            data_size=1000,
            filesystem="erofs",
        )

        self.assertEqual(required_blob_size(blob) % 4096, 0)


if __name__ == "__main__":
    unittest.main()
