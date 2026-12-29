"""Load font profiles and resolve their roles to host font faces."""

from __future__ import annotations

import fnmatch
import json
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .config import FontRef
from .errors import FontPatchError
from .log import Log
from .sfnt import Face, parse_faces

PROFILE_DIR = Path(__file__).resolve().parent.parent / "profiles"
_ROLE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_STYLES = ("normal", "italic")

# CSS weight -> fontconfig pattern keyword.  Fontconfig uses its own numeric
# constants (regular=80, medium=100, bold=200), so keywords are more portable
# than passing CSS numbers directly to fc-match.
_FC_WEIGHT = {
    100: "thin",
    200: "extralight",
    300: "light",
    350: "demilight",
    400: "regular",
    500: "medium",
    600: "demibold",
    700: "bold",
    800: "extrabold",
    900: "black",
}
_FC_SLANT = {"normal": "normal", "italic": "italic"}


@dataclass(frozen=True)
class Rule:
    role: str
    family: str | None = None
    langs: tuple[str, ...] = ()
    fallback_for: str | None = None
    filenames: tuple[str, ...] = ()

    def matches(self, ref: FontRef) -> bool:
        if self.family is not None:
            candidate = ref.family_name or ref.family_list_name
            if not candidate:
                return False
            if not fnmatch.fnmatchcase(
                candidate.lower(), self.family.lower()
            ):
                return False
        if self.langs:
            tokens = [
                item.strip().lower()
                for item in (ref.family_lang or "").split(",")
                if item.strip()
            ]
            if not any(
                fnmatch.fnmatchcase(token, pattern.lower())
                for token in tokens
                for pattern in self.langs
            ):
                return False
        if self.fallback_for is None:
            if ref.fallback_for:
                return False
        elif self.fallback_for != "*":
            if not ref.fallback_for or not fnmatch.fnmatchcase(
                ref.fallback_for.lower(), self.fallback_for.lower()
            ):
                return False
        if self.filenames:
            candidates = [ref.filename.lower()]
            if candidates[0].startswith("font-patch-"):
                candidates.append(candidates[0][len("font-patch-") :])
            if not any(
                fnmatch.fnmatchcase(candidate, pattern.lower())
                for candidate in candidates
                for pattern in self.filenames
            ):
                return False
        return True


@dataclass(frozen=True)
class FallbackSpec:
    lang: str
    role: str
    fallback_for: str | None = None
    match_filenames: tuple[str, ...] = ()


@dataclass(frozen=True)
class AliasSpec:
    name: str
    to: str
    weight: str | None = None
    configs: tuple[str, ...] = ()


@dataclass(frozen=True)
class AddFamilySpec:
    name: str
    role: str
    configs: tuple[str, ...] = ()


@dataclass
class RoleSpec:
    name: str
    family: str | None
    weights: tuple[int, ...]
    styles: tuple[str, ...]
    faces: tuple[dict[str, Any], ...]


@dataclass
class Profile:
    name: str
    description: str
    directory: Path
    manifest: Path
    roles: dict[str, RoleSpec]
    rules: list[Rule]
    fallbacks: list[FallbackSpec]
    aliases: list[AliasSpec]
    add_families: list[AddFamilySpec] = field(default_factory=list)

    def role_face_count(self) -> int:
        return sum(
            len(role.faces)
            if role.family is None
            else len(role.weights) * len(role.styles)
            for role in self.roles.values()
        )


@dataclass
class RoleFace:
    role: str
    path: Path
    index: int
    weight: int
    style: str
    family: str | None
    style_name: str | None
    face: Face = field(repr=False, compare=False)
    is_ttc: bool = False
    face_count: int = 1


def list_profiles() -> list[str]:
    if not PROFILE_DIR.is_dir():
        return []
    return sorted(
        path.name
        for path in PROFILE_DIR.iterdir()
        if (path / "profile.json").is_file()
    )


def _string_list(value: Any, field_name: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list) or not all(
        isinstance(item, str) and item.strip() for item in value
    ):
        raise FontPatchError(
            f"profile field {field_name!r} must be a string or list of strings"
        )
    return tuple(item.strip() for item in value)


def _int_list(value: Any, field_name: str) -> tuple[int, ...]:
    if value is None:
        return (400, 700)
    if not isinstance(value, list) or not value:
        raise FontPatchError(
            f"profile field {field_name!r} must be a non-empty list"
        )
    result: list[int] = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, int):
            raise FontPatchError(
                f"profile field {field_name!r} must contain integers"
            )
        if item < 1 or item > 1000:
            raise FontPatchError(
                f"profile field {field_name!r} weight out of range: {item}"
            )
        result.append(item)
    return tuple(result)


def _styles(value: Any, field_name: str) -> tuple[str, ...]:
    styles = _string_list(value, field_name) or ("normal",)
    for style in styles:
        if style not in _STYLES:
            raise FontPatchError(
                f"profile field {field_name!r} has unsupported style {style!r}; "
                f"expected one of {_STYLES}"
            )
    return styles


def _require_dict(value: Any, what: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise FontPatchError(f"{what} must be an object")
    return value


def _load_role(name: str, raw: Any) -> RoleSpec:
    if not _ROLE_NAME.match(name):
        raise FontPatchError(f"invalid profile role name: {name!r}")
    data = _require_dict(raw, f"profile role {name!r}")
    family = data.get("family")
    faces = data.get("faces")
    if family is not None and faces is not None:
        raise FontPatchError(
            f"profile role {name!r} must use either 'family' or 'faces', not both"
        )
    if family is not None:
        if not isinstance(family, str) or not family.strip():
            raise FontPatchError(
                f"profile role {name!r} family must be a non-empty string"
            )
        return RoleSpec(
            name=name,
            family=family.strip(),
            weights=_int_list(data.get("weights"), f"roles.{name}.weights"),
            styles=_styles(data.get("styles"), f"roles.{name}.styles"),
            faces=(),
        )
    if faces is None:
        raise FontPatchError(
            f"profile role {name!r} needs a 'family' or 'faces' list"
        )
    if not isinstance(faces, list) or not faces:
        raise FontPatchError(
            f"profile role {name!r} 'faces' must be a non-empty list"
        )
    parsed: list[dict[str, Any]] = []
    for index, item in enumerate(faces):
        face = _require_dict(item, f"roles.{name}.faces[{index}]")
        path = face.get("path", face.get("file"))
        if not isinstance(path, str) or not path.strip():
            raise FontPatchError(
                f"roles.{name}.faces[{index}] needs a non-empty 'path'"
            )
        raw_index = face.get("face", face.get("index", 0))
        if isinstance(raw_index, bool) or not isinstance(raw_index, int) or raw_index < 0:
            raise FontPatchError(
                f"roles.{name}.faces[{index}] face index must be a non-negative integer"
            )
        weight = face.get("weight", 400)
        if isinstance(weight, bool) or not isinstance(weight, int) or not 1 <= weight <= 1000:
            raise FontPatchError(
                f"roles.{name}.faces[{index}] weight must be between 1 and 1000"
            )
        style = face.get("style", "normal")
        if style not in _STYLES:
            raise FontPatchError(
                f"roles.{name}.faces[{index}] style must be one of {_STYLES}"
            )
        parsed.append(
            {
                "path": path.strip(),
                "face": raw_index,
                "weight": weight,
                "style": style,
            }
        )
    return RoleSpec(
        name=name,
        family=None,
        weights=(),
        styles=(),
        faces=tuple(parsed),
    )


def load_profile(name_or_path: str | Path) -> Profile:
    candidate = Path(name_or_path)
    if not candidate.is_dir():
        built_in = PROFILE_DIR / str(name_or_path)
        if built_in.is_dir():
            candidate = built_in
    manifest = candidate / "profile.json"
    if not manifest.is_file():
        known = ", ".join(list_profiles()) or "(none)"
        raise FontPatchError(
            f"unknown profile '{name_or_path}'; built-in profiles: {known}"
        )
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise FontPatchError(f"cannot read profile {manifest}: {error}") from error
    data = _require_dict(data, f"profile {manifest}")
    name = data.get("name") or candidate.name
    if not isinstance(name, str) or not name.strip():
        raise FontPatchError(f"profile {manifest}: 'name' must be a non-empty string")
    description = data.get("description") or ""
    if not isinstance(description, str):
        raise FontPatchError(f"profile {manifest}: 'description' must be a string")
    raw_roles = _require_dict(data.get("roles"), f"profile {manifest} 'roles'")
    if not raw_roles:
        raise FontPatchError(f"profile {manifest}: 'roles' must not be empty")
    roles = {
        role_name: _load_role(role_name, raw_role)
        for role_name, raw_role in raw_roles.items()
    }

    raw_rules = data.get("rules", [])
    if not isinstance(raw_rules, list):
        raise FontPatchError(f"profile {manifest}: 'rules' must be a list")
    rules: list[Rule] = []
    for index, item in enumerate(raw_rules):
        rule = _require_dict(item, f"rules[{index}]")
        role = rule.get("role")
        if not isinstance(role, str) or role not in roles:
            raise FontPatchError(
                f"profile {manifest}: rules[{index}] references unknown role {role!r}"
            )
        family = rule.get("family")
        if family is not None and not isinstance(family, str):
            raise FontPatchError(
                f"profile {manifest}: rules[{index}].family must be a string"
            )
        fallback_for = rule.get("fallback_for")
        if fallback_for is not None and not isinstance(fallback_for, str):
            raise FontPatchError(
                f"profile {manifest}: rules[{index}].fallback_for must be a string"
            )
        rules.append(
            Rule(
                role=role,
                family=family.strip() if isinstance(family, str) else None,
                langs=_string_list(rule.get("lang", rule.get("langs")), f"rules[{index}].lang"),
                fallback_for=fallback_for.strip()
                if isinstance(fallback_for, str)
                else None,
                filenames=_string_list(
                    rule.get("filename", rule.get("filenames")),
                    f"rules[{index}].filename",
                ),
            )
        )

    raw_fallbacks = data.get("fallbacks", [])
    if not isinstance(raw_fallbacks, list):
        raise FontPatchError(f"profile {manifest}: 'fallbacks' must be a list")
    fallbacks: list[FallbackSpec] = []
    for index, item in enumerate(raw_fallbacks):
        fallback = _require_dict(item, f"fallbacks[{index}]")
        role = fallback.get("role")
        if not isinstance(role, str) or role not in roles:
            raise FontPatchError(
                f"profile {manifest}: fallbacks[{index}] references unknown role {role!r}"
            )
        lang = fallback.get("lang")
        if not isinstance(lang, str) or not lang.strip():
            raise FontPatchError(
                f"profile {manifest}: fallbacks[{index}].lang must be a non-empty string"
            )
        fallback_for = fallback.get("fallback_for")
        if fallback_for is not None and not isinstance(fallback_for, str):
            raise FontPatchError(
                f"profile {manifest}: fallbacks[{index}].fallback_for must be a string"
            )
        fallbacks.append(
            FallbackSpec(
                lang=lang.strip(),
                role=role,
                fallback_for=fallback_for.strip() if fallback_for else None,
                match_filenames=_string_list(
                    fallback.get("match_filename", fallback.get("match_filenames")),
                    f"fallbacks[{index}].match_filename",
                ),
            )
        )

    raw_aliases = data.get("aliases", [])
    if not isinstance(raw_aliases, list):
        raise FontPatchError(f"profile {manifest}: 'aliases' must be a list")
    aliases: list[AliasSpec] = []
    for index, item in enumerate(raw_aliases):
        alias = _require_dict(item, f"aliases[{index}]")
        alias_name = alias.get("name")
        target = alias.get("to")
        if not isinstance(alias_name, str) or not alias_name.strip():
            raise FontPatchError(
                f"profile {manifest}: aliases[{index}].name must be a non-empty string"
            )
        if not isinstance(target, str) or not target.strip():
            raise FontPatchError(
                f"profile {manifest}: aliases[{index}].to must be a non-empty string"
            )
        weight = alias.get("weight")
        if weight is not None and not isinstance(weight, (str, int)):
            raise FontPatchError(
                f"profile {manifest}: aliases[{index}].weight must be a string or integer"
            )
        aliases.append(
            AliasSpec(
                name=alias_name.strip(),
                to=target.strip(),
                weight=str(weight) if weight is not None else None,
                configs=_string_list(alias.get("config"), f"aliases[{index}].config"),
            )
        )

    raw_add_families = data.get("add_families", [])
    if not isinstance(raw_add_families, list):
        raise FontPatchError(
            f"profile {manifest}: 'add_families' must be a list"
        )
    add_families: list[AddFamilySpec] = []
    for index, item in enumerate(raw_add_families):
        entry = _require_dict(item, f"add_families[{index}]")
        family_name = entry.get("name")
        role = entry.get("role")
        if not isinstance(family_name, str) or not family_name.strip():
            raise FontPatchError(
                f"profile {manifest}: add_families[{index}].name must be a non-empty string"
            )
        if not isinstance(role, str) or role not in roles:
            raise FontPatchError(
                f"profile {manifest}: add_families[{index}] references unknown role {role!r}"
            )
        add_families.append(
            AddFamilySpec(
                name=family_name.strip(),
                role=role,
                configs=_string_list(
                    entry.get("config", entry.get("configs")),
                    f"add_families[{index}].config",
                ),
            )
        )

    return Profile(
        name=name.strip(),
        description=description,
        directory=candidate,
        manifest=manifest,
        roles=roles,
        rules=rules,
        fallbacks=fallbacks,
        aliases=aliases,
        add_families=add_families,
    )


def _nearest_fc_weight(weight: int) -> str:
    nearest = min(_FC_WEIGHT, key=lambda item: (abs(item - weight), item))
    return _FC_WEIGHT[nearest]


def _run_fc_match(family: str, weight: int, style: str) -> tuple[str, str, str, str, str, str]:
    pattern = (
        f"{family}:weight={_nearest_fc_weight(weight)}"
        f":slant={_FC_SLANT[style]}"
    )
    command = [
        "fc-match",
        "-f",
        "%{file}\n%{index}\n%{family}\n%{style}\n%{weight}\n%{slant}",
        pattern,
    ]
    try:
        proc = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=15,
        )
    except FileNotFoundError as error:
        raise FontPatchError(
            "fc-match not found; install fontconfig or use a profile with explicit "
            "role 'faces'"
        ) from error
    except subprocess.TimeoutExpired as error:
        raise FontPatchError(f"fc-match timed out for {pattern!r}") from error
    if proc.returncode != 0:
        raise FontPatchError(
            f"fc-match failed for {pattern!r}: {proc.stderr.strip()}"
        )
    lines = proc.stdout.splitlines()
    if len(lines) < 6:
        raise FontPatchError(
            f"fc-match returned an unexpected result for {pattern!r}"
        )
    return tuple(lines[:6])  # type: ignore[return-value]


def resolve_roles(profile: Profile, log: Log) -> dict[str, list[RoleFace]]:
    """Resolve every role to concrete host faces (using fc-match or files)."""

    face_cache: dict[Path, tuple[list[Face], bool]] = {}
    fc_cache: dict[tuple[str, int, str], RoleFace] = {}

    def load_path(path: Path) -> tuple[list[Face], bool]:
        resolved = path.resolve()
        cached = face_cache.get(resolved)
        if cached is not None:
            return cached
        try:
            data = resolved.read_bytes()
        except OSError as error:
            raise FontPatchError(f"cannot read font file {resolved}: {error}") from error
        is_ttc = data[:4] == b"ttcf"
        try:
            faces = parse_faces(data)
        except FontPatchError as error:
            raise FontPatchError(f"{resolved}: invalid font: {error}") from error
        face_cache[resolved] = (faces, is_ttc)
        return faces, is_ttc

    def host_face(family: str, weight: int, style: str) -> RoleFace:
        key = (family.casefold(), weight, style)
        cached = fc_cache.get(key)
        if cached is not None:
            return cached
        file_name, raw_index, raw_family, raw_style, raw_weight, raw_slant = _run_fc_match(
            family, weight, style
        )
        returned_families = {
            item.strip().casefold()
            for item in raw_family.split(",")
            if item.strip()
        }
        if family.casefold() not in returned_families:
            raise FontPatchError(
                f"fontconfig substituted family {raw_family!r} for requested "
                f"family {family!r} (weight {weight}, style {style})"
            )
        try:
            index = int(raw_index or "0", 10)
        except ValueError as error:
            raise FontPatchError(
                f"fc-match returned an invalid face index {raw_index!r} for {family!r}"
            ) from error
        if style == "italic":
            try:
                slant = int(float(raw_slant or "0"))
            except ValueError:
                slant = 0
            if slant <= 0 and "italic" not in raw_style.lower() and "oblique" not in raw_style.lower():
                raise FontPatchError(
                    f"family {family!r} has no italic face (fontconfig returned "
                    f"{raw_style!r}, slant {raw_slant!r})"
                )
        path = Path(file_name).resolve()
        if not path.is_file():
            raise FontPatchError(
                f"fontconfig returned a missing font file for {family!r}: {path}"
            )
        faces, is_ttc = load_path(path)
        if index < 0 or index >= len(faces):
            raise FontPatchError(
                f"{path}: face {index} from fc-match does not exist "
                f"(file has {len(faces)})"
            )
        face = RoleFace(
            role="",
            path=path,
            index=index,
            weight=weight,
            style=style,
            family=raw_family,
            style_name=raw_style,
            face=faces[index],
            is_ttc=is_ttc,
            face_count=len(faces),
        )
        fc_cache[key] = face
        return face

    result: dict[str, list[RoleFace]] = {}
    for role_name, role in profile.roles.items():
        faces: list[RoleFace] = []
        if role.family is not None:
            for weight in role.weights:
                for style in role.styles:
                    template = host_face(role.family, weight, style)
                    faces.append(
                        RoleFace(
                            role=role_name,
                            path=template.path,
                            index=template.index,
                            weight=weight,
                            style=style,
                            family=template.family,
                            style_name=template.style_name,
                            face=template.face,
                            is_ttc=template.is_ttc,
                            face_count=template.face_count,
                        )
                    )
        else:
            for item in role.faces:
                raw_path = Path(item["path"])
                path = (
                    raw_path
                    if raw_path.is_absolute()
                    else profile.directory / raw_path
                ).resolve()
                if not path.is_file():
                    raise FontPatchError(
                        f"profile role {role_name!r}: font file not found: {path}"
                    )
                faces_data, is_ttc = load_path(path)
                index = item["face"]
                if index < 0 or index >= len(faces_data):
                    raise FontPatchError(
                        f"profile role {role_name!r}: {path}: face {index} does not "
                        f"exist (file has {len(faces_data)})"
                    )
                faces.append(
                    RoleFace(
                        role=role_name,
                        path=path,
                        index=index,
                        weight=item["weight"],
                        style=item["style"],
                        family=faces_data[index].family_name(),
                        style_name=None,
                        face=faces_data[index],
                        is_ttc=is_ttc,
                        face_count=len(faces_data),
                    )
                )
        faces.sort(key=lambda face: (face.weight, 0 if face.style == "normal" else 1, face.index, str(face.path)))
        result[role_name] = faces
        log.debug(
            f"  profile role {role_name}: {len(faces)} face(s) from "
            + ", ".join(sorted({str(face.path) for face in faces}))
        )
    return result
