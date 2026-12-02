"""Replace the physical ``recovery`` partition with a custom image.

``--recovery IMG`` swaps the OTA ``recovery.img`` for a third-party recovery
(TWRP, OrangeFox, ...) before the package is signed.  Unlike ``--gsi`` and
``--vendor`` the image does not live in ``super``: it is a physical partition
that the flash scripts already write, so the build only has to validate the
size, expand a sparse image and give the result a fresh AVB hash footer.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path

from common.util import command_missing, fmt_size

from .errors import ToolError
from .gsi import _footer_data_size, _is_sparse
from .log import Log
from .sparse import probe_sparse_device_size
from .util import run


@dataclass
class RecoveryImage:
    """A replacement recovery selected with ``--recovery``."""

    source: Path
    image: Path
    sparse: bool
    data_size: int
    partition_size: int
    signed: bool

    def to_dict(self) -> dict:
        return {
            "source": self.source.name,
            "image": self.image.name,
            "sparse": self.sparse,
            "data_size": self.data_size,
            "partition_size": self.partition_size,
            "signed": self.signed,
        }


def _find_image(path: Path) -> Path:
    if path.is_file():
        return path
    if not path.is_dir():
        raise ToolError(f"recovery path not found: {path}")
    candidate = path / "recovery.img"
    if candidate.is_file():
        return candidate
    raise ToolError(f"recovery directory has no recovery.img: {path}")


def inspect_recovery(
    path: Path, stock: Path | None, log: Log
) -> RecoveryImage:
    """Describe a replacement recovery without modifying it."""

    source = path.resolve()
    image = _find_image(source)
    if not image.is_file():
        raise ToolError(f"recovery image not found: {image}")

    sparse = _is_sparse(image)
    if sparse:
        expanded = probe_sparse_device_size(image)
        if expanded is None:
            raise ToolError(f"cannot read the sparse recovery header: {image}")
        data_size = expanded
        signed = False
    else:
        footer_size = _footer_data_size(image)
        data_size = footer_size or image.stat().st_size
        signed = footer_size is not None

    if stock is not None and stock.is_file():
        partition_size = stock.stat().st_size
        source_note = f"OTA {stock.name}"
    else:
        partition_size = image.stat().st_size if not sparse else data_size
        source_note = "recovery image"

    if data_size > partition_size:
        raise ToolError(
            f"recovery image is {fmt_size(data_size)} but the "
            f"{source_note} partition is only {fmt_size(partition_size)}"
        )

    info = RecoveryImage(
        source=source,
        image=image,
        sparse=sparse,
        data_size=data_size,
        partition_size=partition_size,
        signed=signed,
    )

    log("=== recovery ===")
    log(f"  source: {source.name}")
    kind = "sparse" if sparse else "raw"
    log(
        f"  image: {image.name} ({kind}, {fmt_size(data_size)} data, "
        f"partition {fmt_size(partition_size)})"
    )
    log(f"  AVB footer: {'present' if signed else 'none'}")
    if not signed and data_size < partition_size:
        log(
            f"  note: the image is {fmt_size(partition_size - data_size)} "
            "smaller than the partition; the AVB footer pads it"
        )
    return info


def prepare_recovery(info: RecoveryImage, target: Path, log: Log) -> Path:
    """Copy or expand the replacement so the input stays untouched."""

    target.parent.mkdir(parents=True, exist_ok=True)
    if info.image.resolve() == target.resolve():
        raise ToolError("--recovery points into the build's raw image directory")

    if info.sparse:
        if command_missing("simg2img"):
            raise ToolError(
                "simg2img not found; install android-sdk-libsparse-utils "
                "or pass an already expanded recovery.img"
            )
        log(f"  converting sparse recovery: {info.image.name} -> {target}")
        run(["simg2img", str(info.image), str(target)], log)
    else:
        log(f"  copying recovery image: {info.image.name} -> {target}")
        shutil.copyfile(info.image, target)

    info.image = target
    return target
