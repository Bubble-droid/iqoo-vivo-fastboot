"""Read the version, KMI and architecture of a kernel Image.

GKI kernels embed their release string in the image.  The KMI is the pair that
must match for a vendor module to load and for a replacement kernel to stay
compatible: the Android release (``android12``) and the kernel base version
(``5.10``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .errors import BootPatchError, KernelMismatch

# An arm64 Image is a flat binary with the magic "ARMd" at offset 0x38.
ARM64_MAGIC_OFFSET = 0x38
ARM64_MAGIC = b"ARMd"

_VERSION_RE = re.compile(
    rb"(\d+\.\d+\.\d+[-\w.+]*android\d+[-\w.+]*)"
)
_KMI_RE = re.compile(r"(\d+\.\d+)[^\s]*?(android\d+)")


@dataclass(frozen=True)
class KernelInfo:
    version: str
    kmi: str
    arch: str | None

    def to_dict(self) -> dict[str, str | None]:
        return {"version": self.version, "kmi": self.kmi, "arch": self.arch}


def parse_version(text: str) -> str:
    """Return the first GKI version string in *text*."""

    match = _VERSION_RE.search(text.encode())
    if not match:
        raise BootPatchError(f"cannot find a GKI version string in: {text!r}")
    return match.group(1).decode()


def parse_kmi(version: str) -> str:
    """Return ``android12-5.10`` from ``5.10.233-android12-9-...``."""

    match = _KMI_RE.search(version)
    if not match:
        raise BootPatchError(
            f"cannot derive a KMI from {version!r}; pass --kmi explicitly"
        )
    return f"{match.group(2)}-{match.group(1)}"


def arch_from_image(data: bytes) -> str | None:
    if len(data) >= ARM64_MAGIC_OFFSET + 4 and data[
        ARM64_MAGIC_OFFSET : ARM64_MAGIC_OFFSET + 4
    ] == ARM64_MAGIC:
        return "aarch64"
    return None


def kernel_info(path: Path) -> KernelInfo:
    """Inspect a kernel Image without unpacking or booting it."""

    data = path.read_bytes()
    match = _VERSION_RE.search(data)
    if not match:
        raise BootPatchError(
            f"{path}: no GKI version string found; is this a kernel Image?"
        )
    version = match.group(1).decode()
    return KernelInfo(
        version=version,
        kmi=parse_kmi(version),
        arch=arch_from_image(data),
    )


def check_compatible(
    image_kernel: KernelInfo,
    replacement: KernelInfo,
    allow_mismatch: bool = False,
) -> list[str]:
    """Validate a replacement kernel against the kernel already in the image.

    Returns warnings.  Raises :class:`KernelMismatch` for a different KMI or
    architecture unless *allow_mismatch* is set.
    """

    warnings: list[str] = []
    problems: list[str] = []
    if image_kernel.arch and replacement.arch and image_kernel.arch != replacement.arch:
        problems.append(
            f"architecture {replacement.arch} does not match {image_kernel.arch}"
        )
    if image_kernel.kmi != replacement.kmi:
        problems.append(
            f"KMI {replacement.kmi} does not match the image KMI {image_kernel.kmi}"
        )
    if problems and not allow_mismatch:
        raise KernelMismatch("; ".join(problems))
    if problems:
        warnings.append(
            "replacement kernel accepted despite mismatch: " + "; ".join(problems)
        )

    image_parts = image_kernel.version.split("-")[0].split(".")
    replacement_parts = replacement.version.split("-")[0].split(".")
    if len(image_parts) >= 3 and len(replacement_parts) >= 3:
        try:
            image_patch = int(image_parts[2])
            replacement_patch = int(replacement_parts[2])
        except ValueError:
            pass
        else:
            if replacement_patch != image_patch:
                warnings.append(
                    f"kernel patch level {'.'.join(replacement_parts[:3])} "
                    f"differs from the image {'.'.join(image_parts[:3])}; "
                    "the KMI still matches"
                )
    return warnings


def validate_image(path: Path, arch: str) -> KernelInfo:
    """Check that *path* looks like an Image for *arch*."""

    info = kernel_info(path)
    if info.arch is None:
        raise BootPatchError(
            f"{path}: not an uncompressed arm64 Image (magic {ARM64_MAGIC!r} "
            f"at 0x{ARM64_MAGIC_OFFSET:x} is missing)"
        )
    if info.arch != arch:
        raise BootPatchError(
            f"{path}: kernel architecture is {info.arch}, expected {arch}"
        )
    return info
