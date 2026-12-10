"""Replace the physical ``boot`` partition with a prepared image.

``--boot IMG`` swaps the OTA ``boot.img`` for an image patched by an external
tool (for example ``tools/boot-patch``).  The build checks the image against the
OTA boot partition, replaces the firmware payload, and gives it a fresh AVB hash
footer signed with ``--avb-key``.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path

from common.util import fmt_size

from .errors import ToolError
from .gsi import _footer_data_size, _is_sparse
from .log import Log

BOOT_MAGIC = b"ANDROID!"


@dataclass
class BootImage:
    """A replacement boot image selected with ``--boot``."""

    source: Path
    image: Path
    data_size: int
    partition_size: int
    signed: bool

    def to_dict(self) -> dict:
        return {
            "source": self.source.name,
            "image": self.image.name,
            "data_size": self.data_size,
            "partition_size": self.partition_size,
            "signed": self.signed,
        }


def _find_image(path: Path) -> Path:
    if path.is_file():
        return path
    if not path.is_dir():
        raise ToolError(f"boot path not found: {path}")
    for relative in ("boot.img", "firmware-update/boot.img"):
        candidate = path / relative
        if candidate.is_file():
            return candidate
    raise ToolError(f"boot directory has no boot.img: {path}")


def _is_android_boot(path: Path) -> bool:
    try:
        with path.open("rb") as stream:
            return stream.read(8) == BOOT_MAGIC
    except OSError:
        return False


def inspect_boot(path: Path, stock: Path | None, log: Log) -> BootImage:
    """Describe a replacement boot image without modifying it."""

    source = path.resolve()
    image = _find_image(source)
    if not image.is_file():
        raise ToolError(f"boot image not found: {image}")
    if not _is_android_boot(image):
        raise ToolError(f"{image} is not an Android boot image")
    if _is_sparse(image):
        raise ToolError(
            f"{image} is a sparse image; the boot partition must be a raw image"
        )

    footer_size = _footer_data_size(image)
    data_size = footer_size or image.stat().st_size
    signed = footer_size is not None

    if stock is not None and stock.is_file():
        partition_size = stock.stat().st_size
        source_note = f"OTA {stock.name}"
    else:
        partition_size = image.stat().st_size
        source_note = "boot image"

    if data_size > partition_size:
        raise ToolError(
            f"boot image is {fmt_size(data_size)} but the {source_note} "
            f"partition is only {fmt_size(partition_size)}"
        )

    info = BootImage(
        source=source,
        image=image,
        data_size=data_size,
        partition_size=partition_size,
        signed=signed,
    )

    log("=== boot ===")
    log(f"  source: {source.name}")
    log(
        f"  image: {image.name} ({fmt_size(data_size)} data, "
        f"partition {fmt_size(partition_size)})"
    )
    log(f"  AVB footer: {'present' if signed else 'none'}")
    if not signed:
        log("  note: the image is unsigned; the build adds a fresh AVB hash footer")
    return info


def prepare_boot(info: BootImage, target: Path, log: Log) -> Path:
    """Copy the replacement so the input stays untouched."""

    target.parent.mkdir(parents=True, exist_ok=True)
    if info.image.resolve() == target.resolve():
        raise ToolError("--boot points into the build's raw image directory")
    log(f"  copying boot image: {info.image.name} -> {target}")
    shutil.copyfile(info.image, target)
    info.image = target
    return target
