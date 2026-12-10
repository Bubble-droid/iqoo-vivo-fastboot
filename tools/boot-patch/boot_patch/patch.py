"""Inject the KernelSU LKM into an extracted boot ramdisk tree."""

from __future__ import annotations

import shutil
from pathlib import Path

from .errors import BootPatchError

INIT = "init"
INIT_REAL = "init.real"
KERNELSU_KO = "kernelsu.ko"
KSU_CONFIG = "ksu_config"

_MAGISK_MARKERS = ("init.magisk.rc", "overlay.d", ".backup")


def _write(path: Path, data: bytes, mode: int) -> None:
    path.write_bytes(data)
    path.chmod(mode)


def _merge_config(path: Path) -> list[str]:
    tokens = path.read_text(encoding="utf-8").split() if path.is_file() else []
    if "bundled=1" not in tokens:
        tokens.append("bundled=1")
    path.write_text(" ".join(tokens), encoding="utf-8")
    path.chmod(0o644)
    return tokens


def patch_tree(tree: Path, ksuinit: Path, module: Path) -> list[str]:
    """Turn a stock boot ramdisk into a KernelSU LKM ramdisk.

    The layout matches ``ksud boot-patch``: the stock ``init`` becomes
    ``init.real``, ``init`` is the KernelSU init stub, and ``kernelsu.ko`` is
    loaded by it at boot.  ``ksu_config`` gets ``bundled=1`` because the module
    ships in the ramdisk instead of being loaded from ``/data``.
    """

    for name in _MAGISK_MARKERS:
        if (tree / name).exists():
            raise BootPatchError(
                f"ramdisk is already patched by Magisk ({name} present); "
                "boot-patch only supports a stock or KernelSU-patched ramdisk"
            )

    init = tree / INIT
    init_real = tree / INIT_REAL
    actions: list[str] = []

    if init_real.exists():
        if not init.exists():
            raise BootPatchError("ramdisk has init.real but no init")
        actions.append("reuse existing init.real")
    else:
        if not init.is_file():
            raise BootPatchError("ramdisk has no init to replace")
        init.rename(init_real)
        actions.append("init -> init.real")

    _write(init, ksuinit.read_bytes(), 0o755)
    actions.append(f"init <- {ksuinit.name}")

    _write(tree / KERNELSU_KO, module.read_bytes(), 0o755)
    actions.append(f"{KERNELSU_KO} <- {module.name}")

    tokens = _merge_config(tree / KSU_CONFIG)
    actions.append("ksu_config: " + " ".join(tokens))
    return actions


def validate_asset(path: Path, label: str, arch: str) -> None:
    """Reject a missing or obviously wrong KernelSU asset before packing."""

    if not path.is_file():
        raise BootPatchError(f"{label} not found: {path}")
    head = path.read_bytes()[:20]
    if head[:4] != b"\x7fELF":
        raise BootPatchError(f"{label} is not an ELF file: {path}")
    if arch == "aarch64":
        # ELF e_machine (EM_AARCH64 = 183) is little-endian in this header.
        if len(head) < 20 or int.from_bytes(head[18:20], "little") != 183:
            raise BootPatchError(f"{label} is not an aarch64 ELF file: {path}")


def copy_asset(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, destination)
