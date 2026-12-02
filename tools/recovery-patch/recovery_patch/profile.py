"""Profile loading and input validation."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from .errors import ProfileMismatch, RecoveryPatchError

PROFILE_DIR = Path(__file__).resolve().parent.parent / "profiles"


def sha256_file(path: Path, chunk: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            data = handle.read(chunk)
            if not data:
                break
            digest.update(data)
    return digest.hexdigest()


def list_profiles() -> list[str]:
    if not PROFILE_DIR.is_dir():
        return []
    return sorted(path.name for path in PROFILE_DIR.iterdir() if (path / "profile.json").is_file())


def load_profile(name_or_path: str | Path) -> tuple[dict[str, Any], Path]:
    candidate = Path(name_or_path)
    if not candidate.is_dir():
        candidate = PROFILE_DIR / str(name_or_path)
    manifest = candidate / "profile.json"
    if not manifest.is_file():
        known = ", ".join(list_profiles()) or "(none)"
        raise RecoveryPatchError(f"unknown profile '{name_or_path}'; built-in profiles: {known}")
    try:
        profile = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RecoveryPatchError(f"cannot read profile {manifest}: {exc}") from exc
    profile["_dir"] = str(candidate)
    return profile, candidate


_PROP_LINE = re.compile(r"^\[(?P<key>[^\]]+)\]:\s*\[(?P<value>.*)\]\s*$")


def parse_props(text: str) -> dict[str, str]:
    props: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        match = _PROP_LINE.match(line)
        if match:
            props[match.group("key")] = match.group("value")
            continue
        if "=" in line:
            key, value = line.split("=", 1)
            props[key.strip()] = value.strip()
    return props


def read_props(path: Path) -> dict[str, str]:
    try:
        return parse_props(path.read_text(encoding="utf-8", errors="replace"))
    except OSError as exc:
        raise RecoveryPatchError(f"cannot read device properties {path}: {exc}") from exc


def check_device(profile: dict[str, Any], props: dict[str, str]) -> tuple[list[str], list[str]]:
    """Return (warnings, errors) for the device-properties snapshot.

    The recovery environment often reports donor values for ro.product.* before
    the port runs, so these checks are a sanity filter, not the primary guard.
    The image hashes and the stock kernel hash are authoritative.
    """

    device = profile.get("device", {})
    warnings: list[str] = []
    errors: list[str] = []

    platform = props.get("ro.board.platform", "")
    platforms = {item.lower() for item in device.get("platforms", [])}
    if platform and platforms and platform.lower() not in platforms:
        errors.append(
            f"ro.board.platform='{platform}' is not one of {sorted(platforms)}"
        )

    hardware = props.get("ro.boot.hardware", "")
    expected_hardware = device.get("hardware")
    if hardware and expected_hardware and hardware.lower() != str(expected_hardware).lower():
        errors.append(
            f"ro.boot.hardware='{hardware}' does not match profile '{expected_hardware}'"
        )

    identity = " ".join(
        props.get(key, "")
        for key in (
            "ro.product.device",
            "ro.product.model",
            "ro.product.name",
            "ro.boot.product.vendor.sku",
        )
    )
    allowed = [str(item) for item in device.get("project_codes", [])]
    allowed += [str(item) for item in device.get("models", [])]
    codename = device.get("codename")
    if codename:
        allowed.append(str(codename))
    if identity.strip() and not any(token and token in identity for token in allowed):
        errors.append(
            "device properties do not mention any of "
            f"{sorted(set(allowed))}: {identity.strip()}"
        )
    if not identity.strip():
        warnings.append("device properties have no ro.product.* identity; relying on image hashes")

    return warnings, errors


def check_donor(profile: dict[str, Any], donor: Path, allow_mismatch: bool = False) -> str:
    expected = profile.get("donor", {}).get("sha256")
    actual = sha256_file(donor)
    if expected and actual != expected and not allow_mismatch:
        raise ProfileMismatch(
            f"donor image sha256 {actual} does not match profile {expected}. "
            "This profile was built for one exact donor; use --allow-mismatch only "
            "if you have verified the ramdisk layout yourself."
        )
    return actual


def check_stock(profile: dict[str, Any], stock: Path, allow_mismatch: bool = False) -> str:
    expected = profile.get("stock", {}).get("sha256")
    actual = sha256_file(stock)
    if expected and actual != expected and not allow_mismatch:
        raise ProfileMismatch(
            f"stock image sha256 {actual} does not match profile {expected}. "
            "A different firmware build can have a different kernel, fstab or AVB "
            "chain; use --allow-mismatch only after checking those differences."
        )
    return actual
