"""Profile loading and device / GSI matching."""

from __future__ import annotations

import fnmatch
import json
import re
from pathlib import Path
from typing import Any

from .errors import GsiAdaptError, ProfileMismatch
from .props import init_rc_path, read_properties, read_sections

PROFILE_DIR = Path(__file__).resolve().parent.parent / "profiles"
COMPONENT_TYPES = ("overlay", "props", "apk", "files")

_LEGACY_OVERLAYS = (
    ("power_profile", "power", "power"),
    ("display", "display", "display"),
    ("fod", "fod", "fod"),
)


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
    if not isinstance(profile, dict):
        raise GsiAdaptError(f"profile {manifest} must contain a JSON object")
    _normalize_profile(profile, candidate)
    return profile, candidate


def _resolve_profile_file(
    profile_dir: Path, reference: Any, label: str
) -> Path:
    """Resolve a profile-local file path and keep it inside the profile."""

    if not isinstance(reference, str) or not reference.strip():
        raise GsiAdaptError(f"{label} path must be a non-empty string")
    relative = Path(reference)
    if relative.is_absolute():
        raise GsiAdaptError(f"{label} path must be relative: {reference!r}")
    base = profile_dir.resolve()
    path = (base / relative).resolve()
    try:
        path.relative_to(base)
    except ValueError as exc:
        raise GsiAdaptError(
            f"{label} path escapes profile directory: {reference!r}"
        ) from exc
    if not path.is_file():
        raise GsiAdaptError(f"{label} file not found: {reference!r}")
    return path


def _load_json_object(
    profile_dir: Path, reference: Any, label: str
) -> dict[str, Any]:
    """Load a JSON object referenced relative to the profile directory."""

    path = _resolve_profile_file(profile_dir, reference, label)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise GsiAdaptError(f"cannot read {label} file {reference!r}: {exc}") from exc
    if not isinstance(data, dict):
        raise GsiAdaptError(
            f"{label} file {reference!r} must contain a JSON object"
        )
    return data


def _is_path_ref(value: Any) -> bool:
    return (
        isinstance(value, dict)
        and set(value) == {"path"}
        and isinstance(value["path"], str)
    )


def _resolve_section(
    value: Any, profile_dir: Path, label: str
) -> dict[str, Any]:
    if _is_path_ref(value):
        return _load_json_object(profile_dir, value["path"], label)
    if not isinstance(value, dict):
        raise GsiAdaptError(f"{label} section must be an object")
    return value


def _resolve_properties(
    section: dict[str, Any], profile_dir: Path, label: str
) -> None:
    """Replace ``{"path": ...}`` property references with loaded objects."""

    if "properties" not in section:
        return
    values = section["properties"]
    if isinstance(values, str):
        section["properties"] = _load_json_object(profile_dir, values, label)
        return
    if _is_path_ref(values):
        section["properties"] = _load_json_object(
            profile_dir, values["path"], label
        )
        return
    if not isinstance(values, dict):
        return
    for category, value in list(values.items()):
        if _is_path_ref(value):
            values[category] = _load_json_object(
                profile_dir, value["path"], f"{label}.{category}"
            )


def _resolve_props(section: dict[str, Any], profile_dir: Path) -> None:
    """Resolve property files in legacy and categorized ``props`` layouts."""

    if "properties" in section:
        _resolve_properties(section, profile_dir, "props")
        return
    for category, config in list(section.items()):
        if _is_path_ref(config):
            config = _load_json_object(
                profile_dir, config["path"], f"props.{category}"
            )
            section[category] = config
        if isinstance(config, dict):
            _resolve_properties(config, profile_dir, f"props.{category}")


def _read_file_map(
    raw_files: Any,
    profile_dir: Path,
    label: str,
    field: str,
    mode: int,
) -> list[dict[str, Any]]:
    """Validate a map of overrides target path to profile-local source."""

    if raw_files is None:
        return []
    if not isinstance(raw_files, dict) or not raw_files:
        raise GsiAdaptError(f"{label} `{field}` must be a non-empty object")
    files: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw_target, raw_source in raw_files.items():
        target = str(raw_target).strip().strip("/")
        if (
            not target
            or Path(target).is_absolute()
            or ".." in Path(target).parts
        ):
            raise GsiAdaptError(
                f"{label} {field} target must stay inside overrides: "
                f"{raw_target!r}"
            )
        if target in seen:
            raise GsiAdaptError(f"duplicate {label} {field} {target!r}")
        seen.add(target)
        path = _resolve_profile_file(
            profile_dir, raw_source, f"{label}.{field}[{target}]"
        )
        files.append(
            {"relative": target, "path": str(path), "mode": mode}
        )
    return files


def _read_scripts(
    raw_scripts: Any, profile_dir: Path, label: str
) -> list[dict[str, Any]]:
    """Validate a ``scripts`` map of target path to profile-local source."""

    return _read_file_map(raw_scripts, profile_dir, label, "scripts", 0o755)


def _read_files(
    raw_files: Any, profile_dir: Path, label: str
) -> list[dict[str, Any]]:
    """Validate a ``files`` map of target path to profile-local source."""

    return _read_file_map(raw_files, profile_dir, label, "files", 0o644)


def _validate_name(value: Any, kind: str, label: str) -> str:
    if (
        not isinstance(value, str)
        or not value
        or any(char.isspace() for char in value)
        or any(char in value for char in "/\\=")
    ):
        raise GsiAdaptError(f"invalid {kind} component name in {label}: {value!r}")
    return value


def _load_components(
    raw_components: Any, profile_dir: Path
) -> list[dict[str, Any]]:
    """Load the declarative component list of a profile."""

    if not isinstance(raw_components, list):
        raise GsiAdaptError("profile `components` must be a list")
    components: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for index, entry in enumerate(raw_components):
        label = f"components[{index}]"
        if not isinstance(entry, dict):
            raise GsiAdaptError(f"{label} must be an object")
        kind = entry.get("type")
        if kind not in COMPONENT_TYPES:
            raise GsiAdaptError(
                f"{label} type must be one of {', '.join(COMPONENT_TYPES)}"
            )
        name = _validate_name(entry.get("name"), kind, label)
        key = (kind, name)
        if key in seen:
            raise GsiAdaptError(f"duplicate {kind} component {name!r}")
        seen.add(key)

        if kind == "overlay":
            source = entry.get("source")
            if not isinstance(source, str) or not source.strip():
                raise GsiAdaptError(f"overlay {name!r} needs a `source` path")
            data = _load_json_object(profile_dir, source, f"overlay.{name}")
            fmt = entry.get("format", name)
            if not isinstance(fmt, str) or not fmt.strip():
                raise GsiAdaptError(f"overlay {name!r} needs a valid `format`")
            try:
                priority = int(entry.get("priority", 500))
            except (TypeError, ValueError) as exc:
                raise GsiAdaptError(
                    f"overlay {name!r} priority must be an integer"
                ) from exc
            package = entry.get("package")
            if package is not None and (
                not isinstance(package, str) or not package.strip()
            ):
                raise GsiAdaptError(
                    f"overlay {name!r} package must be a non-empty string"
                )
            target_package = entry.get("target_package")
            target_name = entry.get("target_name")
            for label, value in (
                ("target_package", target_package),
                ("target_name", target_name),
            ):
                if value is not None and (
                    not isinstance(value, str)
                    or not re.match(r"^[A-Za-z0-9_.]+$", value.strip())
                ):
                    raise GsiAdaptError(
                        f"overlay {name!r} {label} must be a package/name "
                        "with letters, digits, dots or underscores"
                    )
            components.append(
                {
                    "type": "overlay",
                    "name": name,
                    "format": fmt.strip(),
                    "source": source.strip(),
                    "data": data,
                    "priority": priority,
                    "package": package.strip() if package else None,
                    "target_package": (
                        target_package.strip() if target_package else None
                    ),
                    "target_name": (
                        target_name.strip() if target_name else None
                    ),
                }
            )
            continue

        if kind == "props":
            source = entry.get("source")
            if not isinstance(source, str) or not source.strip():
                raise GsiAdaptError(f"props {name!r} needs a `source` path")
            data = _load_json_object(profile_dir, source, f"props.{name}")
            properties = read_properties({"properties": data}, f"props.{name}")
            restore = entry.get("restore", {})
            if not isinstance(restore, dict):
                raise GsiAdaptError(f"props {name!r} `restore` must be an object")
            component: dict[str, Any] = {
                "type": "props",
                "name": name,
                "source": source.strip(),
                "properties": properties,
                "restore": restore,
                "boot_completed": entry.get("boot_completed", []),
                "scripts": _read_scripts(
                    entry.get("scripts"), profile_dir, f"props.{name}"
                ),
            }
            init_rc = entry.get("init_rc")
            if init_rc is not None:
                if not isinstance(init_rc, str) or not init_rc.strip():
                    raise GsiAdaptError(
                        f"props {name!r} `init_rc` must be a non-empty string"
                    )
                component["init_rc"] = init_rc.strip().strip("/")
            components.append(component)
            continue

        if kind == "files":
            raw_files = entry.get("files")
            if not isinstance(raw_files, dict) or not raw_files:
                raise GsiAdaptError(
                    f"files {name!r} needs a non-empty `files` object"
                )
            components.append(
                {
                    "type": "files",
                    "name": name,
                    "files": _read_files(
                        raw_files, profile_dir, f"files.{name}"
                    ),
                }
            )
            continue

        source = entry.get("source")
        target = entry.get("target")
        if not isinstance(source, str) or not source.strip():
            raise GsiAdaptError(f"apk {name!r} needs a `source` path")
        if not isinstance(target, str) or not target.strip():
            raise GsiAdaptError(f"apk {name!r} needs a `target` directory")
        clean_target = target.strip().strip("/")
        if (
            not clean_target
            or Path(clean_target).is_absolute()
            or ".." in Path(clean_target).parts
        ):
            raise GsiAdaptError(
                f"apk {name!r} target must stay inside overrides: {target!r}"
            )
        components.append(
            {
                "type": "apk",
                "name": name,
                "source": source.strip(),
                "target": clean_target,
            }
        )
    return components


def _legacy_components(
    profile: dict[str, Any], profile_dir: Path
) -> list[dict[str, Any]]:
    """Convert older grouped/flat profile layouts into components."""

    overlay = profile.get("overlay")
    if isinstance(overlay, dict):
        resources = overlay.get("resources")
        if isinstance(resources, dict):
            for key in ("power_profile", "display", "fod"):
                if key in resources:
                    profile.setdefault(key, resources[key])
    static = profile.get("static")
    if isinstance(static, dict):
        for key in ("ims", "props"):
            if key in static:
                profile.setdefault(key, static[key])

    shared_priority: int | None = None
    shared_package: str | None = None
    if isinstance(overlay, dict):
        if "priority" in overlay:
            try:
                shared_priority = int(overlay["priority"])
            except (TypeError, ValueError) as exc:
                raise GsiAdaptError(
                    "overlay priority must be an integer"
                ) from exc
        if overlay.get("package"):
            shared_package = str(overlay["package"]).strip()

    components: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()

    def add(component: dict[str, Any]) -> None:
        key = (component["type"], component["name"])
        if key in seen:
            raise GsiAdaptError(
                f"duplicate {component['type']} component {component['name']!r}"
            )
        seen.add(key)
        components.append(component)

    for raw_key, name, fmt in _LEGACY_OVERLAYS:
        if raw_key not in profile:
            continue
        section = _resolve_section(profile[raw_key], profile_dir, raw_key)
        if shared_priority is not None:
            priority = shared_priority
        else:
            try:
                priority = int(section.get("priority", 500))
            except (TypeError, ValueError) as exc:
                raise GsiAdaptError(
                    f"{raw_key} priority must be an integer"
                ) from exc
        package = shared_package
        if package is None and section.get("package"):
            package = str(section["package"]).strip()
        data = {
            key: value
            for key, value in section.items()
            if key not in ("priority", "package")
        }
        add(
            {
                "type": "overlay",
                "name": name,
                "format": fmt,
                "source": raw_key,
                "data": data,
                "priority": priority,
                "package": package,
            }
        )

    if "ims" in profile:
        ims = _resolve_section(profile["ims"], profile_dir, "ims")
        _resolve_properties(ims, profile_dir, "ims")
        if "properties" in ims:
            component: dict[str, Any] = {
                "type": "props",
                "name": "ims",
                "source": "ims",
                "properties": read_properties(ims, "ims"),
                "restore": ims.get("restore", {}),
                "boot_completed": ims.get("boot_completed", []),
            }
            init_rc = ims.get("init_rc")
            if isinstance(init_rc, str) and init_rc.strip():
                component["init_rc"] = init_rc.strip().strip("/")
            add(component)
        target = str(ims.get("apk_dir") or "product/app").strip().strip("/")
        add(
            {
                "type": "apk",
                "name": "ims",
                "source": None,
                "target": target or "product/app",
            }
        )

    if "props" in profile:
        section = _resolve_section(profile["props"], profile_dir, "props")
        _resolve_props(section, profile_dir)
        for category, config, init_rc in read_sections(section):
            label = f"props.{category}" if category else "props"
            name = str(category) if category else "props"
            component = {
                "type": "props",
                "name": name,
                "source": "props",
                "properties": read_properties(config, label),
                "restore": config.get("restore", {}),
                "boot_completed": config.get("boot_completed", []),
                "scripts": _read_scripts(
                    config.get("scripts"), profile_dir, label
                ),
                "init_rc": init_rc,
            }
            add(component)

    return components


def _check_component_conflicts(components: list[dict[str, Any]]) -> None:
    """Reject duplicate generated outputs and property names."""

    seen_files: dict[str, str] = {}
    seen_props: dict[str, str] = {}
    for component in components:
        kind = component["type"]
        name = component["name"]
        if kind == "props":
            init_rc = str(
                component.get("init_rc") or init_rc_path(name)
            ).strip("/")
            outputs = [init_rc] + [
                script["relative"] for script in component.get("scripts", [])
            ]
        elif kind == "files":
            outputs = [
                item["relative"] for item in component.get("files", [])
            ]
        else:
            continue
        for relative in outputs:
            if relative in seen_files:
                raise GsiAdaptError(
                    f"duplicate output {relative!r} for "
                    f"{seen_files[relative]!r} and {name!r}"
                )
            seen_files[relative] = name
        if kind == "props":
            for key in component["properties"]:
                if key in seen_props:
                    raise GsiAdaptError(
                        f"duplicate props property {key!r} in "
                        f"{seen_props[key]!r} and {name!r}"
                    )
                seen_props[key] = name


def _normalize_profile(profile: dict[str, Any], profile_dir: Path) -> None:
    """Normalize new and legacy profile layouts into a component list.

    New profiles declare ``components`` with an explicit ``type`` (overlay,
    props or apk) and ``name``.  Older top-level domain sections,
    ``overlay.resources`` / ``static`` wrappers, flat profiles and property
    files referenced from disk are converted to the same component list.
    """

    if "components" in profile:
        profile["components"] = _load_components(profile["components"], profile_dir)
    else:
        profile["components"] = _legacy_components(profile, profile_dir)
    _check_component_conflicts(profile["components"])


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
