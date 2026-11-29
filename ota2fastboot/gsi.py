"""Generic System Image (GSI) support for the ``super`` build."""

from __future__ import annotations

import re
import shutil
import struct
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from common.util import command_missing, fmt_size

from .constants import (
    AVB_FOOTER_MAGIC,
    AVB_FOOTER_ORIGINAL_SIZE_OFFSET,
    AVB_FOOTER_SIZE,
    BLOCK,
    EXT4_MAGIC,
    EXT4_MAGIC_OFFSET,
    SPARSE_MAGIC,
)
from .errors import ToolError
from .log import Log
from .sparse import probe_sparse_device_size
from .util import run

EROFS_MAGIC = 0xE0F5E1E2
EROFS_SUPER_OFFSET = 1024

# Minimum kernel baseline expected by a GSI.  Android 17 moved the GSI
# baseline to 5.15; Android 15 and 16 still boot on 5.10.  Older releases are
# left alone: the check only warns when the GSI asks for more than the OTA
# firmware provides.
GSI_KERNEL_BASELINES: tuple[tuple[int, tuple[int, int]], ...] = (
    (37, (5, 15)),
    (36, (5, 10)),
    (35, (5, 10)),
    (34, (5, 10)),
    (33, (4, 19)),
)

_KERNEL_VERSION = re.compile(rb"Linux version (\d+\.\d+(?:\.\d+)?)")


@dataclass
class GsiInfo:
    """A GSI selected with ``--gsi`` and the facts needed by the build."""

    source: Path
    image: Path
    sparse: bool
    data_size: int
    filesystem: str | None
    props: dict[str, str] = field(default_factory=dict)

    @property
    def fingerprint(self) -> str:
        return (
            self.props.get("ro.system.build.fingerprint")
            or self.props.get("ro.build.fingerprint")
            or "unknown"
        )

    @property
    def release(self) -> str:
        return (
            self.props.get("ro.system.build.version.release")
            or self.props.get("ro.build.version.release")
            or "unknown"
        )

    @property
    def sdk(self) -> int | None:
        raw = (
            self.props.get("ro.system.build.version.sdk")
            or self.props.get("ro.build.version.sdk")
        )
        try:
            return int(raw) if raw else None
        except ValueError:
            return None

    @property
    def required_kernel(self) -> tuple[int, int] | None:
        sdk = self.sdk
        if sdk is None:
            return None
        for threshold, version in GSI_KERNEL_BASELINES:
            if sdk >= threshold:
                return version
        return None

    def to_dict(self) -> dict:
        required = self.required_kernel
        return {
            "source": self.source.name,
            "image": self.image.name,
            "sparse": self.sparse,
            "data_size": self.data_size,
            "filesystem": self.filesystem,
            "fingerprint": self.fingerprint,
            "android_release": self.release,
            "sdk": self.sdk,
            "required_kernel": (
                ".".join(str(part) for part in required) if required else None
            ),
        }


def _find_image(path: Path) -> Path:
    if path.is_file():
        return path
    if not path.is_dir():
        raise ToolError(f"GSI path not found: {path}")
    candidate = path / "system.img"
    if candidate.is_file():
        return candidate
    images = sorted(path.glob("*.img"))
    if len(images) == 1:
        return images[0]
    raise ToolError(f"GSI directory has no system.img: {path}")


def _is_sparse(path: Path) -> bool:
    try:
        with path.open("rb") as stream:
            magic = struct.unpack("<I", stream.read(4))[0]
    except (OSError, struct.error):
        return False
    return magic == SPARSE_MAGIC


def _footer_data_size(path: Path) -> int | None:
    """Return the AVB footer's ``original_image_size`` when present."""

    try:
        with path.open("rb") as stream:
            stream.seek(-AVB_FOOTER_SIZE, 2)
            footer = stream.read(AVB_FOOTER_SIZE)
    except OSError:
        return None
    if len(footer) != AVB_FOOTER_SIZE or footer[:4] != AVB_FOOTER_MAGIC:
        return None
    start = AVB_FOOTER_ORIGINAL_SIZE_OFFSET
    return int.from_bytes(footer[start : start + 8], "big")


def _filesystem(path: Path) -> str | None:
    try:
        with path.open("rb") as stream:
            head = stream.read(2048)
    except OSError:
        return None
    if len(head) >= EXT4_MAGIC_OFFSET + len(EXT4_MAGIC):
        if head[EXT4_MAGIC_OFFSET : EXT4_MAGIC_OFFSET + len(EXT4_MAGIC)] == EXT4_MAGIC:
            return "ext4"
    if len(head) >= EROFS_SUPER_OFFSET + 4:
        magic = struct.unpack_from("<I", head, EROFS_SUPER_OFFSET)[0]
        if magic == EROFS_MAGIC:
            return "erofs"
    return None


def _parse_props(text: str) -> dict[str, str]:
    props: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        props[key.strip()] = value.strip()
    return props


def _props_from_image(path: Path, filesystem: str | None) -> dict[str, str]:
    """Read ``/system/build.prop`` from a raw ext4 system image."""

    if filesystem != "ext4" or command_missing("debugfs"):
        return {}
    for member in ("/system/build.prop", "/build.prop"):
        result = subprocess.run(
            ["debugfs", "-R", f"cat {member}", str(path)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
        )
        if result.returncode == 0 and "ro." in result.stdout:
            return _parse_props(result.stdout)
    return {}


def inspect_gsi(path: Path, log: Log) -> GsiInfo:
    """Describe a GSI without modifying it."""

    source = path.resolve()
    image = _find_image(source)
    if not image.is_file():
        raise ToolError(f"GSI image not found: {image}")

    sparse = _is_sparse(image)
    if sparse:
        expanded = probe_sparse_device_size(image)
        if expanded is None:
            raise ToolError(f"cannot read the sparse GSI header: {image}")
        data_size = expanded
        filesystem = None
    else:
        data_size = _footer_data_size(image) or image.stat().st_size
        filesystem = _filesystem(image)

    props: dict[str, str] = {}
    if source.is_dir():
        build_prop = source / "build.prop"
        if build_prop.is_file():
            props = _parse_props(
                build_prop.read_text(encoding="utf-8", errors="replace")
            )
    if not props and not sparse:
        props = _props_from_image(image, filesystem)

    info = GsiInfo(
        source=source,
        image=image,
        sparse=sparse,
        data_size=data_size,
        filesystem=filesystem,
        props=props,
    )

    log("=== GSI ===")
    log(f"  source: {source.name}")
    kind = "sparse" if sparse else "raw"
    log(
        f"  image: {image.name} ({kind}, {filesystem or 'unknown'}, "
        f"{fmt_size(data_size)} data)"
    )
    if info.fingerprint != "unknown":
        log(f"  fingerprint: {info.fingerprint}")
    log(f"  Android: {info.release} "
        f"(SDK {info.sdk if info.sdk is not None else 'unknown'})")
    required = info.required_kernel
    if required:
        log(f"  required kernel: {'.'.join(str(part) for part in required)}")
    else:
        log("  required kernel: unknown")
    if sparse and not props:
        log(
            "  note: build.prop is inside the sparse image; "
            "it is read after conversion"
        )
    return info


def _hashtree_size(data_size: int) -> int:
    """Approximate the dm-verity hashtree size (no FEC)."""

    blocks = (data_size + BLOCK - 1) // BLOCK
    total = 0
    while blocks > 1:
        level_bytes = blocks * 32
        level_blocks = (level_bytes + BLOCK - 1) // BLOCK
        total += level_blocks * BLOCK
        blocks = level_blocks
    return total


def required_partition_size(info: GsiInfo) -> int:
    """Minimum logical ``system`` size for this GSI, footer included."""

    data = info.data_size
    # The hashtree plus the vbmeta footer; keep a little headroom for padding.
    overhead = _hashtree_size(data) + 4 * 1024 * 1024
    return ((data + overhead + BLOCK - 1) // BLOCK) * BLOCK


def prepare_gsi(info: GsiInfo, target: Path, log: Log) -> Path:
    """Copy or expand the GSI to *target* so the build never edits the input."""

    target.parent.mkdir(parents=True, exist_ok=True)
    if info.image.resolve() == target.resolve():
        raise ToolError("--gsi points into the build's raw image directory")

    if info.sparse:
        if command_missing("simg2img"):
            raise ToolError(
                "simg2img not found; install android-sdk-libsparse-utils "
                "or pass an already expanded system.img"
            )
        log(f"  converting sparse GSI: {info.image.name} -> {target}")
        run(["simg2img", str(info.image), str(target)], log)
    else:
        log(f"  copying GSI system image: {info.image.name} -> {target}")
        shutil.copyfile(info.image, target)

    info.filesystem = _filesystem(target)
    if not info.props:
        info.props = _props_from_image(target, info.filesystem)
    return target


def kernel_version_from_boot(path: Path) -> str | None:
    """Extract the ``Linux version`` string from a boot image."""

    try:
        data = path.read_bytes()
    except OSError:
        return None
    match = _KERNEL_VERSION.search(data)
    return match.group(1).decode("ascii") if match else None


def check_kernel(info: GsiInfo, boot_image: Path | None, log: Log) -> dict:
    """Compare the GSI's kernel baseline with the OTA's boot image."""

    firmware = (
        kernel_version_from_boot(boot_image)
        if boot_image is not None and boot_image.is_file()
        else None
    )
    required = info.required_kernel
    compatible: bool | None = None

    if firmware is None:
        log("  kernel check: unknown (cannot read the OTA boot.img)")
    elif required is None:
        log(f"  kernel check: firmware {firmware}, GSI requirement unknown")
    else:
        firmware_version = tuple(int(part) for part in firmware.split(".")[:2])
        compatible = firmware_version >= required
        required_text = ".".join(str(part) for part in required)
        if compatible:
            log(
                f"  kernel check: ok (firmware {firmware} >= required "
                f"{required_text})"
            )
        else:
            log(
                f"  warning: the GSI requires kernel >= {required_text}, but "
                f"the OTA boot.img is {firmware}; the GSI may fail at bpfloader"
            )

    return {
        "firmware": firmware,
        "required": (
            ".".join(str(part) for part in required) if required else None
        ),
        "compatible": compatible,
    }
