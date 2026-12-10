"""Boot image unpack/repack helpers built on the AOSP host tools."""

from __future__ import annotations

import shlex
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path

from .errors import BootPatchError

BOOT_MAGIC = b"ANDROID!"
HEADER_VERSION_OFFSET = 40
SIGNATURE_SIZE_OFFSET = 1580
AVB_FOOTER_MAGIC = b"AVBf"


def _run(command: list[str], cwd: Path | None = None, check: bool = True) -> subprocess.CompletedProcess:
    try:
        result = subprocess.run(
            command,
            cwd=str(cwd) if cwd else None,
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
    except FileNotFoundError as exc:
        raise BootPatchError(f"required tool not found: {command[0]}") from exc
    if result.returncode != 0 and check:
        detail = (result.stderr or result.stdout).strip()
        raise BootPatchError(f"{' '.join(command)} failed: {detail}")
    return result


def require_tools(*names: str) -> None:
    missing = [name for name in names if shutil.which(name) is None]
    if missing:
        raise BootPatchError(
            "missing host tools: " + ", ".join(missing) + ". "
            "Install the AOSP mkbootimg/unpack_bootimg, avbtool, lz4 and cpio."
        )


def unpack(image: Path, outdir: Path) -> tuple[list[str], Path, Path, Path | None]:
    """Unpack image and return (mkbootimg args, kernel, ramdisk, signature)."""

    outdir.mkdir(parents=True, exist_ok=True)
    printed = _run(
        ["unpack_bootimg", "--boot_img", str(image), "--out", str(outdir), "--format", "mkbootimg"]
    ).stdout.strip()
    args = shlex.split(printed)
    kernel = outdir / "kernel"
    ramdisk = outdir / "ramdisk"
    signature = outdir / "boot_signature"
    if not kernel.exists():
        raise BootPatchError(f"unpack_bootimg produced no kernel for {image}")
    if not ramdisk.exists():
        raise BootPatchError(f"unpack_bootimg produced no ramdisk for {image}")
    return args, kernel, ramdisk, signature if signature.is_file() else None


def _replace_option(args: list[str], option: str, value: str) -> list[str]:
    result = list(args)
    for index, token in enumerate(result):
        if token == option:
            if index + 1 >= len(result):
                raise BootPatchError(f"malformed mkbootimg arguments: {option} has no value")
            result[index + 1] = value
            return result
        if token.startswith(option + "="):
            result[index] = f"{option}={value}"
            return result
    result.extend([option, value])
    return result


def _strip_output_options(args: list[str]) -> list[str]:
    cleaned: list[str] = []
    skip_next = False
    for token in args:
        if skip_next:
            skip_next = False
            continue
        if token in ("-o", "--output"):
            skip_next = True
            continue
        if token.startswith("--output="):
            continue
        cleaned.append(token)
    return cleaned


def apply_boot_signature(image: Path, signature: bytes) -> None:
    """Append a boot header v4 signature and update its size field.

    The signature is copied from the input image unchanged.  AOSP's mkbootimg
    documents that this block is only verified by VTS, not by the bootloader;
    the AVB footer is what the bootloader checks.
    """

    data = image.read_bytes()
    if len(data) < SIGNATURE_SIZE_OFFSET + 4 or data[:8] != BOOT_MAGIC:
        raise BootPatchError(f"{image}: not an Android boot image")
    version = struct.unpack_from("<I", data, HEADER_VERSION_OFFSET)[0]
    if version < 4:
        raise BootPatchError(
            f"{image}: header version {version} has no boot signature block"
        )
    old_size = struct.unpack_from("<I", data, SIGNATURE_SIZE_OFFSET)[0]
    if old_size:
        if old_size > len(data):
            raise BootPatchError(f"{image}: invalid existing signature_size {old_size}")
        data = data[:-old_size]
    data += signature
    data = (
        data[:SIGNATURE_SIZE_OFFSET]
        + struct.pack("<I", len(signature))
        + data[SIGNATURE_SIZE_OFFSET + 4 :]
    )
    image.write_bytes(data)


def repack(
    donor_args: list[str],
    kernel: Path,
    ramdisk: Path,
    output: Path,
    signature: bytes | None = None,
) -> None:
    args = list(donor_args)
    args = _replace_option(args, "--kernel", str(kernel))
    args = _replace_option(args, "--ramdisk", str(ramdisk))
    output.parent.mkdir(parents=True, exist_ok=True)
    output.unlink(missing_ok=True)
    _run(["mkbootimg", *_strip_output_options(args), "--output", str(output)])
    if signature:
        apply_boot_signature(output, signature)


def has_avb_footer(path: Path) -> bool:
    try:
        with path.open("rb") as stream:
            stream.seek(-64, 2)
            return stream.read(4) == AVB_FOOTER_MAGIC
    except OSError:
        return False


def parse_footer_props(text: str) -> list[tuple[str, str]]:
    """Extract ``Prop: key -> 'value'`` lines from ``avbtool info_image``.

    These properties are boot image metadata (fingerprint, OS version, security
    patch level) that firmware and KeyMint may consume.  A re-sign must copy
    them unchanged: dropping them still boots, but can break credential
    handling such as KeyMint keyblob upgrades.
    """

    props: list[tuple[str, str]] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped.startswith("Prop: "):
            continue
        rest = stripped[len("Prop: ") :]
        if " -> " not in rest:
            continue
        key, value = rest.rsplit(" -> ", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == "'" and value[-1] == "'":
            value = value[1:-1]
        pair = (key.strip(), value)
        if pair[0] and pair not in props:
            props.append(pair)
    return props


def avb_info(path: Path) -> dict[str, str]:
    """Read the AVB footer fields that a repack must preserve."""

    result = _run(["avbtool", "info_image", "--image", str(path)], check=False)
    if result.returncode != 0:
        return {}
    info: dict[str, str] = {}
    section = ""
    for line in result.stdout.splitlines():
        stripped = line.strip()
        if stripped.startswith("Hash descriptor:"):
            section = "hash"
            continue
        if stripped.startswith("Chain Partition descriptor:"):
            section = "chain"
            continue
        if stripped.startswith("Prop: "):
            continue
        if ":" not in stripped:
            continue
        key, value = stripped.split(":", 1)
        key = key.strip()
        value = value.strip()
        if section == "hash" and key in {
            "Partition Name",
            "Hash Algorithm",
            "Salt",
            "Flags",
            "Rollback Index",
            "Rollback Index Location",
        }:
            info.setdefault(key, value)
        elif section == "" and key in {
            "Image size",
            "VBMeta offset",
            "Algorithm",
            "Flags",
            "Rollback Index",
            "Rollback Index Location",
            "Public key (sha1)",
        }:
            info.setdefault(key, value)
    return info


def footer_props(path: Path) -> list[tuple[str, str]]:
    """Return the AVB footer properties of *path* (empty when unsigned)."""

    result = _run(["avbtool", "info_image", "--image", str(path)], check=False)
    if result.returncode != 0:
        return []
    return parse_footer_props(result.stdout)


def sign_hash_footer(
    image: Path,
    key: Path,
    partition_name: str,
    partition_size: int,
    algorithm: str,
    salt: str,
    props: list[tuple[str, str]] | None = None,
    rollback_index: int = 0,
    rollback_index_location: int = 0,
    flags: int = 0,
) -> None:
    if image.stat().st_size > partition_size:
        raise BootPatchError(
            f"patched image is {image.stat().st_size} bytes but the partition is "
            f"only {partition_size}; pass a larger --partition-size"
        )
    command = [
        "avbtool",
        "add_hash_footer",
        "--image",
        str(image),
        "--partition_name",
        partition_name,
        "--partition_size",
        str(partition_size),
        "--hash_algorithm",
        "sha256",
        "--salt",
        salt,
        "--key",
        str(key),
        "--algorithm",
        algorithm,
        "--flags",
        str(flags),
        "--rollback_index",
        str(rollback_index),
        "--rollback_index_location",
        str(rollback_index_location),
    ]
    for prop_key, prop_value in props or []:
        command.extend(["--prop", f"{prop_key}:{prop_value}"])
    _run(command)


def verify(image: Path, key: Path, partition_name: str = "boot") -> str:
    # avbtool resolves a hash descriptor's partition name to
    # <dir>/<partition>.img instead of the file passed to --image. Stage a
    # symlink with that name so a differently named output still verifies.
    with tempfile.TemporaryDirectory(dir=str(image.parent)) as temporary:
        link = Path(temporary) / f"{partition_name}.img"
        link.symlink_to(image.resolve())
        return _run(
            ["avbtool", "verify_image", "--image", str(link), "--key", str(key)]
        ).stdout.strip()
