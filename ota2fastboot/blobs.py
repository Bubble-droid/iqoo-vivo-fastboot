"""Replaceable vendor blob partitions (``vendor`` / ``vendor_dlkm`` / ``odm``).

``--vendor DIR`` swaps whole logical partitions instead of overlaying single
files the way ``--overrides`` does.  The detection helpers are shared with the
GSI code because both paths face the same image shapes (raw or sparse, ext4 or
erofs, optional AVB footer).
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path

from common.util import avb_hashtree_size, command_missing, fmt_size

from .constants import BLOCK
from .errors import ToolError
from .gsi import _filesystem, _footer_data_size, _is_sparse
from .log import Log
from .sparse import probe_sparse_device_size
from .util import run

BLOB_PARTITIONS: tuple[str, ...] = ("vendor", "vendor_dlkm", "odm")

# The vbmeta footer plus alignment slack; the hashtree is counted separately.
_SIZE_HEADROOM = 4096


@dataclass
class BlobImage:
    """One replacement image selected with ``--vendor``."""

    name: str
    source: Path
    image: Path
    sparse: bool
    data_size: int
    filesystem: str | None

    def to_dict(self) -> dict:
        return {
            "source": self.source.name,
            "image": self.image.name,
            "sparse": self.sparse,
            "data_size": self.data_size,
            "filesystem": self.filesystem,
        }


def required_blob_size(blob: BlobImage) -> int:
    """Minimum logical partition size for this blob, footer included."""

    overhead = avb_hashtree_size(blob.data_size, BLOCK) + _SIZE_HEADROOM
    return ((blob.data_size + overhead + BLOCK - 1) // BLOCK) * BLOCK


def _find_blob_image(root: Path, name: str) -> Path | None:
    candidate = root / f"{name}.img"
    return candidate if candidate.is_file() else None


def prepare_blobs(
    blobs: dict[str, BlobImage], raw_dir: Path, log: Log
) -> None:
    """Copy or expand the replacement images so the inputs stay untouched."""

    raw_dir.mkdir(parents=True, exist_ok=True)
    for name, blob in blobs.items():
        target = raw_dir / f"{name}.img"
        if blob.image.resolve() == target.resolve():
            raise ToolError(f"--vendor points into the build's raw image directory")
        if blob.sparse:
            if command_missing("simg2img"):
                raise ToolError(
                    "simg2img not found; install android-sdk-libsparse-utils "
                    f"or pass an expanded {name}.img"
                )
            log(f"  converting sparse {name}: {blob.image.name} -> {target}")
            run(["simg2img", str(blob.image), str(target)], log)
        else:
            log(f"  copying {name} image: {blob.image.name} -> {target}")
            shutil.copyfile(blob.image, target)
        blob.image = target
        blob.filesystem = _filesystem(target)


def inspect_blobs(path: Path, log: Log) -> dict[str, BlobImage]:
    """Describe the images in *path* without modifying anything."""

    root = path.resolve()
    if not root.is_dir():
        raise ToolError(f"--vendor directory not found: {path}")

    blobs: dict[str, BlobImage] = {}
    for name in BLOB_PARTITIONS:
        image = _find_blob_image(root, name)
        if image is None:
            continue

        sparse = _is_sparse(image)
        if sparse:
            expanded = probe_sparse_device_size(image)
            if expanded is None:
                raise ToolError(f"cannot read the sparse image header: {image}")
            data_size = expanded
            filesystem = None
        else:
            data_size = _footer_data_size(image) or image.stat().st_size
            filesystem = _filesystem(image)

        blobs[name] = BlobImage(
            name=name,
            source=root,
            image=image,
            sparse=sparse,
            data_size=data_size,
            filesystem=filesystem,
        )

    if not blobs:
        raise ToolError(
            f"--vendor directory has none of "
            f"{', '.join(f'{name}.img' for name in BLOB_PARTITIONS)}: {path}"
        )

    log("=== vendor blobs ===")
    log(f"  source: {root.name}")
    for name in BLOB_PARTITIONS:
        blob = blobs.get(name)
        if blob is None:
            log(f"  {name}: keeping the OTA image")
            continue
        kind = "sparse" if blob.sparse else "raw"
        log(
            f"  {name}: {blob.image.name} ({kind}, "
            f"{blob.filesystem or 'unknown'}, {fmt_size(blob.data_size)} data)"
        )
    return blobs
