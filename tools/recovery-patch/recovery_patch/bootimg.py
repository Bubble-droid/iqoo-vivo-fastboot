"""Boot image unpack/repack helpers built on the AOSP host tools."""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
from pathlib import Path

from .errors import RecoveryPatchError


def _run(command: list[str], cwd: Path | None = None) -> str:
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
        raise RecoveryPatchError(f"required tool not found: {command[0]}") from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise RecoveryPatchError(f"{' '.join(command)} failed: {detail}")
    return result.stdout


def require_tools(*names: str) -> None:
    missing = [name for name in names if shutil.which(name) is None]
    if missing:
        raise RecoveryPatchError(
            "missing host tools: " + ", ".join(missing) + ". "
            "Install the AOSP mkbootimg/unpack_bootimg, avbtool, lz4 and cpio."
        )


def unpack(image: Path, outdir: Path) -> tuple[list[str], Path, Path]:
    """Unpack image and return (mkbootimg args, kernel, ramdisk)."""

    outdir.mkdir(parents=True, exist_ok=True)
    printed = _run(
        ["unpack_bootimg", "--boot_img", str(image), "--out", str(outdir), "--format", "mkbootimg"]
    ).strip()
    args = shlex.split(printed)
    kernel = outdir / "kernel"
    ramdisk = outdir / "ramdisk"
    if not kernel.exists():
        raise RecoveryPatchError(f"unpack_bootimg produced no kernel for {image}")
    if not ramdisk.exists():
        raise RecoveryPatchError(f"unpack_bootimg produced no ramdisk for {image}")
    return args, kernel, ramdisk


def _replace_option(args: list[str], option: str, value: str) -> list[str]:
    result = list(args)
    for index, token in enumerate(result):
        if token == option:
            if index + 1 >= len(result):
                raise RecoveryPatchError(f"malformed mkbootimg arguments: {option} has no value")
            result[index + 1] = value
            return result
        if token.startswith(option + "="):
            result[index] = f"{option}={value}"
            return result
    result.extend([option, value])
    return result


def repack(
    donor_args: list[str],
    kernel: Path,
    ramdisk: Path,
    output: Path,
) -> None:
    args = list(donor_args)
    args = _replace_option(args, "--kernel", str(kernel))
    args = _replace_option(args, "--ramdisk", str(ramdisk))
    # unpack_bootimg's mkbootimg format never prints -o, but be defensive.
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
    output.parent.mkdir(parents=True, exist_ok=True)
    _run(["mkbootimg", *cleaned, "--output", str(output)])


def avb_sign(
    image: Path,
    key: Path,
    partition_name: str,
    partition_size: int,
    algorithm: str,
    fingerprint: str,
) -> None:
    _run(
        [
            "avbtool",
            "add_hash_footer",
            "--image",
            str(image),
            "--partition_name",
            partition_name,
            "--partition_size",
            str(partition_size),
            "--key",
            str(key),
            "--algorithm",
            algorithm,
            "--prop",
            f"com.android.build.recovery.fingerprint:{fingerprint}",
        ]
    )


def avb_verify(image: Path, key: Path, partition_name: str = "recovery") -> None:
    # avbtool's verify_image resolves a hash descriptor's partition name to
    # <dir>/<partition>.img instead of the file passed to --image. Point a
    # symlink with that name at the output so the descriptor resolves to it.
    import tempfile

    with tempfile.TemporaryDirectory(dir=str(image.parent)) as temporary:
        link = Path(temporary) / f"{partition_name}.img"
        link.symlink_to(image.resolve())
        _run(["avbtool", "verify_image", "--image", str(link), "--key", str(key)])
