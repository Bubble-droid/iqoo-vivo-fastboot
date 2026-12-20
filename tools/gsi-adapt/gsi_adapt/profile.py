"""Profile loading and device / GSI matching."""

from __future__ import annotations

import fnmatch
import json
import re
from pathlib import Path
from typing import Any

from .errors import GsiAdaptError, ProfileMismatch

PROFILE_DIR = Path(__file__).resolve().parent.parent / "profiles"


def list_profiles() -> list[str]:
    if not PROFILE_DIR.is_dir():
        return []
    return sorted(
        path.name
        for path in PROFILE_DIR.iterdir()
        if (path / "profile.json").is_file()
    )


def load_profile(name_or_path: str | Path) -> tuple[dict[str, Any], Path]:
    candidate = Path(name_or_path)
    if not candidate.is_dir():
        candidate = PROFILE_DIR / str(name_or_path)
    manifest = candidate / "profile.json"
    if not manifest.is_file():
        known = ", ".join(list_profiles()) or "(none)"
        raise GsiAdaptError(
            f"unknown profile '{name_or_path}'; built-in profiles: {known}"
        )
    try:
        profile = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise GsiAdaptError(f"cannot read profile {manifest}: {exc}") from exc
    profile["_dir"] = str(candidate)
    _normalize_layout(profile, candidate)
    return profile, candidate


def _load_property_object(
    profile_dir: Path, reference: Any, label: str
) -> dict[str, Any]:
    """Load a property object referenced relative to the profile directory."""

    if not isinstance(reference, str) or not reference.strip():
        raise GsiAdaptError(f"{label} property path must be a non-empty string")
    relative = Path(reference)
    if relative.is_absolute():
        raise GsiAdaptError(
            f"{label} property path must be relative: {reference!r}"
        )
    base = profile_dir.resolve()
    path = (base / relative).resolve()
    try:
        path.relative_to(base)
    except ValueError as exc:
        raise GsiAdaptError(
            f"{label} property path escapes profile directory: {reference!r}"
        ) from exc
    if not path.is_file():
        raise GsiAdaptError(
            f"{label} property file not found: {reference!r}"
        )
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise GsiAdaptError(
            f"cannot read {label} property file {reference!r}: {exc}"
        ) from exc
    if not isinstance(data, dict):
        raise GsiAdaptError(
            f"{label} property file {reference!r} must contain a JSON object"
        )
    return data


def _is_property_path_ref(value: Any) -> bool:
    return (
        isinstance(value, dict)
        and set(value) == {"path"}
        and isinstance(value["path"], str)
    )


def _resolve_properties(
    section: dict[str, Any], profile_dir: Path, label: str
) -> None:
    """Replace ``{"path": ...}`` property references with loaded objects."""

    if "properties" not in section:
        return
    values = section["properties"]
    if isinstance(values, str):
        section["properties"] = _load_property_object(
            profile_dir, values, label
        )
        return
    if not isinstance(values, dict):
        return
    if _is_property_path_ref(values):
        section["properties"] = _load_property_object(
            profile_dir, values["path"], label
        )
        return
    for category, value in list(values.items()):
        if _is_property_path_ref(value):
            values[category] = _load_property_object(
                profile_dir, value["path"], f"{label}.{category}"
            )


def _normalize_layout(profile: dict[str, Any], profile_dir: Path) -> None:
    """Flatten the grouped layout into the legacy flat view.

    New profiles group resource overlays under ``overlay.resources`` and
    static-property outputs under ``static``.  The rest of the tool reads the
    flat keys, so copy them up in place.  Explicit flat keys always win, which
    keeps old profiles working unchanged.  Property files referenced from the
    profile are loaded before the sections are copied.
    """

    overlay = profile.get("overlay")
    if isinstance(overlay, dict):
        resources = overlay.get("resources")
        if isinstance(resources, dict):
            for key, value in resources.items():
                if key in ("power_profile", "display", "fod"):
                    profile.setdefault(key, value)
    static = profile.get("static")
    if isinstance(static, dict):
        for key, value in static.items():
            if key in ("ims", "props"):
                if isinstance(value, dict):
                    _resolve_properties(value, profile_dir, f"static.{key}")
                profile.setdefault(key, value)
    for key in ("ims", "props"):
        section = profile.get(key)
        if isinstance(section, dict):
            _resolve_properties(section, profile_dir, key)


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
        raise GsiAdaptError(f"cannot read device properties {path}: {exc}") from exc


def _any_glob(value: str, patterns: list[str]) -> bool:
    return any(fnmatch.fnmatchcase(value, pattern) for pattern in patterns)


def check_device(
    profile: dict[str, Any], props: dict[str, str]
) -> tuple[list[str], list[str]]:
    """Return (warnings, errors) for the device properties."""

    device = profile.get("device", {})
    warnings: list[str] = []
    errors: list[str] = []

    platform = props.get("ro.board.platform", "")
    platforms = [str(item) for item in device.get("platforms", [])]
    if platforms and platform not in platforms:
        errors.append(
            f"ro.board.platform='{platform}' is not one of {sorted(platforms)}"
        )

    vndk = props.get("ro.vndk.version", "")
    expected_vndk = device.get("vndk")
    if expected_vndk and vndk != str(expected_vndk):
        errors.append(f"ro.vndk.version='{vndk}' does not match profile '{expected_vndk}'")

    fingerprints = [str(item) for item in device.get("fingerprints", [])]
    fingerprint = props.get("ro.vendor.build.fingerprint", "")
    if fingerprints and not _any_glob(fingerprint, fingerprints):
        errors.append(
            f"ro.vendor.build.fingerprint='{fingerprint}' does not match "
            f"{fingerprints}"
        )

    identity = " ".join(
        props.get(key, "")
        for key in ("ro.product.vendor.device", "ro.product.device", "ro.product.model")
    )
    tokens = [str(item) for item in device.get("models", [])]
    if tokens and not any(token and token in identity for token in tokens):
        errors.append(
            f"device properties do not mention any of {sorted(set(tokens))}: "
            f"{identity.strip()}"
        )
    if not identity.strip():
        warnings.append("device properties have no ro.product.* identity")

    return warnings, errors


def check_gsi(
    profile: dict[str, Any], props: dict[str, str]
) -> tuple[list[str], list[str]]:
    """Return (warnings, errors) for the GSI properties."""

    gsi = profile.get("gsi", {})
    warnings: list[str] = []
    errors: list[str] = []

    release = props.get("ro.build.version.release", "")
    releases = [str(item) for item in gsi.get("releases", [])]
    if releases and release not in releases:
        errors.append(f"GSI release '{release}' is not one of {releases}")

    sdk = props.get("ro.build.version.sdk", "")
    sdks = [str(item) for item in gsi.get("sdks", [])]
    if sdks and sdk not in sdks:
        errors.append(f"GSI SDK '{sdk}' is not one of {sdks}")

    for key, prefixes in (
        ("ro.crdroid.version", gsi.get("crdroid_versions", [])),
        ("ro.crdroid.build.version", gsi.get("crdroid_build_versions", [])),
    ):
        value = props.get(key, "")
        allowed = [str(item) for item in prefixes]
        if allowed and value and not any(value.startswith(item) for item in allowed):
            errors.append(f"{key}='{value}' does not start with {allowed}")
        if allowed and not value:
            warnings.append(f"{key} is missing; cannot verify the GSI build")

    return warnings, errors
