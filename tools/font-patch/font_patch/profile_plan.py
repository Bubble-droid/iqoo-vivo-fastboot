"""Plan profile-driven font replacements and rewrite Android font XML."""

from __future__ import annotations

import copy
import fnmatch
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

from .config import ConfigFile, FontRef, UpdatableFamily, _indent, parse_config
from .errors import FontPatchError
from .log import Log
from .plan import (
    _SCOPE_CATEGORIES,
    _active_font_configs,
    _matches,
    _used_family_names,
    collect_fallback_codepoints,
    discover_configs,
    discover_slots,
)
from .profile import Profile, RoleFace
from .sfnt import Face
from .sources import Source
from .updatable import discover_updatable_font_names


@dataclass
class ProfileOutput:
    partition: str
    rel: str
    source_path: Path
    size: int
    is_ttc: bool
    face_count: int
    roles: set[str] = field(default_factory=set)
    face_indexes: set[int] = field(default_factory=set)
    selected: bool = True
    reason: str = "profile"

    @property
    def logical_path(self) -> str:
        return f"{self.partition}/{self.rel}"

    @property
    def basename(self) -> str:
        return self.rel.rsplit("/", 1)[-1]

    @property
    def output_rel(self) -> str:
        return self.rel

    @property
    def output_name(self) -> str:
        return self.basename


@dataclass
class ProfileReplacement:
    config: str
    action: str
    role: str
    family: str | None = None
    lang: str | None = None
    fallback_for: str | None = None
    old_filenames: list[str] = field(default_factory=list)
    new_fonts: list[dict[str, object]] = field(default_factory=list)

    def as_dict(self) -> dict[str, object]:
        return {
            "config": self.config,
            "action": self.action,
            "role": self.role,
            "family": self.family,
            "lang": self.lang,
            "fallback_for": self.fallback_for,
            "old_filenames": list(self.old_filenames),
            "new_fonts": list(self.new_fonts),
        }


@dataclass
class ProfilePlan:
    source: Source
    profile: Profile
    configs: list[ConfigFile]
    scope: str
    outputs: list[ProfileOutput]
    patched_texts: dict[str, str]
    replacements: list[ProfileReplacement]
    roles: dict[str, list[RoleFace]]
    skipped: dict[str, int] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    fallback_codepoints: set[int] = field(default_factory=set)
    updatable_names: list[str] = field(default_factory=list)
    updatable_family: UpdatableFamily | None = None
    theme_fonts: bool = False
    name_clone: bool = False
    ttc_mode: str = "profile"
    family_deltas: dict[str, int] = field(default_factory=dict)

    @property
    def selected(self) -> list[ProfileOutput]:
        return self.outputs

    @property
    def changed_configs(self) -> list[ConfigFile]:
        return [
            config
            for config in self.configs
            if config.logical_path in self.patched_texts
        ]

    @property
    def display_name(self) -> str:
        return self.profile.name


def _assign_output_names(roles: dict[str, list[RoleFace]]) -> dict[Path, str]:
    paths = sorted(
        {face.path for faces in roles.values() for face in faces},
        key=lambda path: str(path),
    )
    used: set[str] = set()
    mapping: dict[Path, str] = {}
    for path in paths:
        base = f"font-patch-{path.name}"
        candidate = base
        counter = 2
        while candidate.casefold() in used:
            suffix = Path(path.name).suffix
            stem = Path(path.name).stem
            candidate = f"font-patch-{stem}-{counter}{suffix}"
            counter += 1
        used.add(candidate.casefold())
        mapping[path] = candidate
    return mapping


def _parent_map(root: ET.Element) -> dict[ET.Element, ET.Element]:
    parent: dict[ET.Element, ET.Element] = {}
    for element in root.iter():
        for child in element:
            parent[child] = element
    return parent


def _family_of(
    element: ET.Element, parent: dict[ET.Element, ET.Element]
) -> ET.Element | None:
    current: ET.Element | None = element
    while current is not None and current.tag != "family":
        current = parent.get(current)
    return current


def _font_filename(element: ET.Element) -> str:
    text = (element.text or "").strip()
    if "\n" in text:
        text = text.splitlines()[0].strip()
    return text


def _lang_tokens(family: ET.Element) -> list[str]:
    return [
        token.strip().lower()
        for token in (family.get("lang") or "").split(",")
        if token.strip()
    ]


def _make_font_element(
    face: RoleFace,
    output_name: str,
    fallback_for: str | None,
    original: FontRef | None = None,
) -> ET.Element:
    attrs: dict[str, str] = {
        "weight": str(face.weight),
        "style": face.style,
    }
    if face.is_ttc:
        attrs["index"] = str(face.index)
    if fallback_for:
        attrs["fallbackFor"] = fallback_for
    if face.face.axes:
        axis_tags = list(face.face.axes)
        attrs["supportedAxes"] = ",".join(axis_tags)
        element = ET.Element("font", attrs)
        element.text = output_name
        if original is not None:
            for child in original.element:
                if child.tag == "axis" and child.get("tag") in face.face.axes:
                    element.append(copy.deepcopy(child))
        if not len(element) and "wght" in face.face.axes:
            ET.SubElement(
                element,
                "axis",
                {"tag": "wght", "stylevalue": str(face.weight)},
            )
        return element
    element = ET.Element("font", attrs)
    element.text = output_name
    return element


def _font_report(face: RoleFace, output_name: str) -> dict[str, object]:
    return {
        "file": output_name,
        "index": face.index if face.is_ttc else None,
        "weight": face.weight,
        "style": face.style,
        "role": face.role,
        "source": str(face.path),
    }


def _register_output(
    outputs: dict[tuple[str, str], ProfileOutput],
    partition: str,
    face: RoleFace,
    output_names: dict[Path, str],
) -> ProfileOutput:
    name = output_names[face.path]
    rel = f"fonts/{name}"
    key = (partition, rel)
    output = outputs.get(key)
    if output is None:
        output = ProfileOutput(
            partition=partition,
            rel=rel,
            source_path=face.path,
            size=face.path.stat().st_size,
            is_ttc=face.is_ttc,
            face_count=face.face_count,
        )
        outputs[key] = output
    output.roles.add(face.role)
    output.face_indexes.add(face.index)
    return output


def _config_alias_matches(config: ConfigFile, patterns: tuple[str, ...]) -> bool:
    if not patterns:
        return config.root_tag == "familyset"
    return any(
        fnmatch.fnmatchcase(config.logical_path, pattern)
        or fnmatch.fnmatchcase(config.rel, pattern)
        or fnmatch.fnmatchcase(config.rel.rsplit("/", 1)[-1], pattern)
        for pattern in patterns
    )


def _append_updatable_to_root(
    root: ET.Element,
    root_tag: str,
    logical_path: str,
    updatable: UpdatableFamily,
) -> None:
    if not updatable.font_filename or "/" in updatable.font_filename:
        raise FontPatchError(
            f"{logical_path}: invalid hidden family font filename"
        )
    if not updatable.post_script_names:
        raise FontPatchError(f"{logical_path}: updatable family has no font names")
    seen: set[str] = set()
    for name in updatable.post_script_names:
        if not name or name in seen:
            raise FontPatchError(
                f"{logical_path}: updatable family has empty or duplicate font name {name!r}"
            )
        seen.add(name)
    for element in root:
        if element.tag in ("family", "family-list", "alias") and (
            element.get("name") == updatable.family_name
        ):
            raise FontPatchError(
                f"{logical_path}: named family {updatable.family_name!r} already exists"
            )
    attrs: dict[str, str] = {}
    if root_tag == "fonts-modification":
        attrs["customizationType"] = "new-named-family"
    elif root_tag != "familyset":
        raise FontPatchError(
            f"{logical_path}: unsupported font config root <{root_tag}>"
        )
    attrs["name"] = updatable.family_name
    family_list = ET.SubElement(root, "family-list", attrs)
    for name in updatable.post_script_names:
        family = ET.SubElement(family_list, "family")
        font = ET.SubElement(
            family,
            "font",
            {
                "weight": "400",
                "style": "normal",
                "postScriptName": name,
            },
        )
        font.text = updatable.font_filename


def _choose_updatable_output(
    replacements: list[ProfileReplacement],
    outputs: list[ProfileOutput],
) -> ProfileOutput | None:
    # Prefer the normal Latin sans-serif face, then the closest to 400.
    preferred: list[tuple[int, int, str]] = []
    order = 0
    for replacement in replacements:
        if replacement.action != "replace" or replacement.family != "sans-serif":
            continue
        for item in replacement.new_fonts:
            if item.get("style") != "normal":
                continue
            weight = item.get("weight")
            if not isinstance(weight, int):
                continue
            preferred.append(
                (abs(weight - 400), order, str(item.get("file")))
            )
            order += 1
    preferred_names = [name for _distance, _order, name in sorted(preferred)]
    candidates = [
        output
        for output in outputs
        if not output.is_ttc
        and "italic" not in output.basename.lower()
        and "oblique" not in output.basename.lower()
    ]
    if not candidates:
        return None
    for name in preferred_names:
        for output in candidates:
            if output.basename == name:
                return output
    return sorted(candidates, key=lambda item: item.logical_path)[0]


def make_profile_plan(
    source: Source,
    profile: Profile,
    roles: dict[str, list[RoleFace]],
    scope: str,
    include: list[str],
    exclude: list[str],
    theme_fonts: bool,
    log: Log,
) -> ProfilePlan:
    configs = discover_configs(source, log)
    slots = discover_slots(source, configs, log)
    output_names = _assign_output_names(roles)
    slot_by_ref: dict[tuple[str, str], object] = {}
    for slot in slots:
        for ref in slot.refs:
            slot_by_ref[(f"{ref.config_partition}/{ref.config_rel}", ref.filename)] = slot
    allowed = _SCOPE_CATEGORIES[scope]
    outputs: dict[tuple[str, str], ProfileOutput] = {}
    patched_texts: dict[str, str] = {}
    replacements: list[ProfileReplacement] = []
    skipped: dict[str, int] = {}
    family_deltas: dict[str, int] = {}
    active_fallback_keys = {
        config.logical_path
        for config in _active_font_configs(configs)
        if config.root_tag == "familyset"
    }

    def skip(reason: str) -> None:
        skipped[reason] = skipped.get(reason, 0) + 1

    for config in configs:
        config_key = config.logical_path
        parent = _parent_map(config.root)
        groups: dict[tuple[int, str | None], list[tuple[FontRef, object, object, ET.Element]]] = {}
        for ref in config.fonts:
            if ref.hidden_mapping:
                continue
            slot = slot_by_ref.get((config_key, ref.filename))
            if slot is None:
                continue
            rule = next((item for item in profile.rules if item.matches(ref)), None)
            if rule is None:
                continue
            if getattr(slot, "protected", False):
                skip("protected")
                continue
            forced = _matches(include, slot.logical_path, slot.basename)
            if _matches(exclude, slot.logical_path, slot.basename):
                skip("excluded")
                continue
            if getattr(slot, "theme_only", False) and not theme_fonts and not forced:
                skip("theme catalog")
                continue
            if getattr(slot, "category", "latin") not in allowed and not forced:
                skip(f"scope {getattr(slot, 'category', 'other')}")
                continue
            family = _family_of(ref.element, parent)
            if family is None:
                continue
            fallback_for = (ref.fallback_for or "").strip().lower() or None
            key = (id(family), fallback_for)
            groups.setdefault(key, []).append((ref, slot, rule, family))

        # Only copy the XML tree if something actually changes in this config.
        needs_aliases = [
            alias
            for alias in profile.aliases
            if _config_alias_matches(config, alias.configs)
        ]
        needs_fallbacks = (
            config_key in active_fallback_keys
            and config.root_tag == "familyset"
            and bool(profile.fallbacks)
        )
        needs_add_families = [
            spec
            for spec in profile.add_families
            if _config_alias_matches(config, spec.configs)
        ]
        if (
            not groups
            and not needs_aliases
            and not needs_fallbacks
            and not needs_add_families
        ):
            continue

        copy_root = copy.deepcopy(config.root)
        orig_elements = list(config.root.iter())
        copy_elements = list(copy_root.iter())
        if len(orig_elements) != len(copy_elements):
            raise FontPatchError(
                f"{config_key}: cannot map copied XML elements for profile patch"
            )
        element_map = {
            id(original): cloned
            for original, cloned in zip(orig_elements, copy_elements)
        }
        copy_parent = _parent_map(copy_root)
        touched = False

        # Replace each (family, fallbackFor) group once with the role's faces.
        for group_items in groups.values():
            role_names = {item[2].role for item in group_items}
            if len(role_names) > 1:
                log.warn(
                    f"{config_key}: {group_items[0][0].filename} matches multiple "
                    f"profile roles {sorted(role_names)}; keeping "
                    f"{group_items[0][2].role}"
                )
            role_name = group_items[0][2].role
            role_faces = roles.get(role_name, [])
            if not role_faces:
                continue
            first_ref, first_slot, first_rule, first_family = group_items[0]
            copy_family = _family_of(
                element_map[id(first_ref.element)], copy_parent
            )
            if copy_family is None:
                continue
            old_elements = [
                element_map[id(ref.element)] for ref, _slot, _rule, _family in group_items
            ]
            if not old_elements:
                continue
            insertion = list(copy_family).index(old_elements[0])
            for element in old_elements:
                owner = copy_parent.get(element)
                if owner is not None and element in list(owner):
                    owner.remove(element)
            new_elements: list[ET.Element] = []
            new_report: list[dict[str, object]] = []
            fallback_for = first_ref.fallback_for
            for face in role_faces:
                output_name = output_names[face.path]
                element = _make_font_element(face, output_name, fallback_for, first_ref)
                new_elements.append(element)
                new_report.append(_font_report(face, output_name))
                for partition in sorted(
                    {
                        getattr(slot, "partition")
                        for _ref, slot, _rule, _family in group_items
                    }
                ):
                    _register_output(outputs, partition, face, output_names)
            for offset, element in enumerate(new_elements):
                copy_family.insert(insertion + offset, element)
            touched = True
            replacements.append(
                ProfileReplacement(
                    config=config_key,
                    action="replace",
                    role=role_name,
                    family=first_ref.family_name or first_ref.family_list_name,
                    lang=first_ref.family_lang,
                    fallback_for=fallback_for,
                    old_filenames=sorted(
                        {ref.filename for ref, _slot, _rule, _family in group_items}
                    ),
                    new_fonts=new_report,
                )
            )

        # Add missing language fallback entries (for example CJK monospace).
        if needs_fallbacks:
            for spec in profile.fallbacks:
                candidates = []
                for family in copy_root.iter("family"):
                    if family.get("name"):
                        continue
                    if not any(
                        fnmatch.fnmatchcase(token, spec.lang.lower())
                        for token in _lang_tokens(family)
                    ):
                        continue
                    candidates.append(family)
                if not candidates:
                    log.debug(
                        f"  {config_key}: no family for fallback lang {spec.lang!r}"
                    )
                    continue
                target = None
                if spec.match_filenames:
                    for family in candidates:
                        for font in family:
                            if font.tag != "font":
                                continue
                            filename = _font_filename(font).lower()
                            if any(
                                fnmatch.fnmatchcase(filename, pattern.lower())
                                for pattern in spec.match_filenames
                            ):
                                target = family
                                break
                        if target is not None:
                            break
                if target is None:
                    target = candidates[0]
                exists = False
                for font in target:
                    if font.tag != "font":
                        continue
                    current = (font.get("fallbackFor") or "").strip()
                    if spec.fallback_for is None:
                        if not current:
                            exists = True
                            break
                    elif current and current.lower() == spec.fallback_for.lower():
                        exists = True
                        break
                if exists:
                    continue
                role_faces = roles.get(spec.role, [])
                if not role_faces:
                    continue
                new_report = []
                for face in role_faces:
                    output_name = output_names[face.path]
                    element = _make_font_element(
                        face, output_name, spec.fallback_for, None
                    )
                    target.append(element)
                    new_report.append(_font_report(face, output_name))
                    _register_output(outputs, config.partition, face, output_names)
                touched = True
                replacements.append(
                    ProfileReplacement(
                        config=config_key,
                        action="add-fallback",
                        role=spec.role,
                        lang=spec.lang,
                        fallback_for=spec.fallback_for,
                        new_fonts=new_report,
                    )
                )

        # Add extra named families (for example system-ui -> Noto Sans CJK SC).
        for spec in needs_add_families:
            exists = any(
                element.tag in ("family", "family-list")
                and element.get("name") == spec.name
                for element in copy_root.iter()
            )
            if exists:
                continue
            role_faces = roles.get(spec.role, [])
            if not role_faces:
                continue
            new_family_attrs = {"name": spec.name}
            if config.root_tag == "fonts-modification":
                new_family_attrs["customizationType"] = "new-named-family"
            new_family = ET.Element("family", new_family_attrs)
            new_report = []
            for face in role_faces:
                output_name = output_names[face.path]
                element = _make_font_element(face, output_name, None, None)
                new_family.append(element)
                new_report.append(_font_report(face, output_name))
                _register_output(outputs, config.partition, face, output_names)
            alias_index = next(
                (
                    index
                    for index, child in enumerate(list(copy_root))
                    if child.tag == "alias"
                ),
                len(copy_root),
            )
            copy_root.insert(alias_index, new_family)
            family_deltas[config_key] = family_deltas.get(config_key, 0) + 1
            touched = True
            replacements.append(
                ProfileReplacement(
                    config=config_key,
                    action="add-family",
                    role=spec.role,
                    family=spec.name,
                    new_fonts=new_report,
                )
            )

        # Add profile aliases when the target name is not already used.
        for alias in needs_aliases:
            used = False
            for element in copy_root.iter():
                if element.tag not in ("alias", "family", "family-list"):
                    continue
                if element.get("name") == alias.name:
                    used = True
                    break
            if used:
                continue
            attrs = {"name": alias.name, "to": alias.to}
            if alias.weight is not None:
                attrs["weight"] = alias.weight
            ET.SubElement(copy_root, "alias", attrs)
            touched = True
            replacements.append(
                ProfileReplacement(
                    config=config_key,
                    action="add-alias",
                    role="",
                    family=alias.to,
                )
            )

        if not touched:
            continue
        _indent(copy_root)
        body = ET.tostring(copy_root, encoding="unicode")
        patched_texts[config_key] = (
            '<?xml version="1.0" encoding="utf-8"?>\n' + body + "\n"
        )

    output_list = sorted(outputs.values(), key=lambda item: item.logical_path)
    plan = ProfilePlan(
        source=source,
        profile=profile,
        configs=configs,
        scope=scope,
        outputs=output_list,
        patched_texts=patched_texts,
        replacements=replacements,
        roles=roles,
        skipped=skipped,
        theme_fonts=theme_fonts,
        family_deltas=family_deltas,
    )
    plan.fallback_codepoints = collect_fallback_codepoints(source, slots, log)
    plan.updatable_names = discover_updatable_font_names(source, log)
    plan.updatable_family = _build_profile_updatable_family(plan, output_names, log)
    if plan.updatable_family is not None:
        _append_profile_updatable(plan, log)
    return plan


def _existing_profile_postscript_names(
    plan: ProfilePlan,
    active_configs: list[ConfigFile],
) -> set[str]:
    """Return updatable names still covered after profile rewriting."""

    output_files = {
        (output.partition, output.basename) for output in plan.outputs
    }
    names: set[str] = set()
    for original in active_configs:
        text = plan.patched_texts.get(original.logical_path)
        config = (
            original
            if text is None
            else parse_config(original.partition, original.rel, text)
        )
        partition = plan.source.partitions.get(config.partition)
        if partition is None:
            continue
        for ref in config.fonts:
            filename = ref.filename.strip()
            if not filename or "/" in filename or "\\" in filename:
                continue
            if (config.partition, filename) in output_files:
                if ref.post_script_name:
                    names.add(ref.post_script_name)
                continue
            try:
                exists = partition.tree.is_file(
                    partition.path(f"fonts/{filename}")
                )
            except (OSError, KeyError, FontPatchError):
                continue
            if not exists:
                continue
            if ref.post_script_name:
                names.add(ref.post_script_name)
            elif len(filename) > 4:
                names.add(filename[:-4])
    return names


def _build_profile_updatable_family(
    plan: ProfilePlan, output_names: dict[Path, str], log: Log
) -> UpdatableFamily | None:
    if not plan.updatable_names:
        return None
    active_configs = _active_font_configs(plan.configs)
    existing = _existing_profile_postscript_names(plan, active_configs)
    missing = sorted(name for name in plan.updatable_names if name not in existing)
    if not missing:
        return None
    output = _choose_updatable_output(plan.replacements, plan.outputs)
    if output is None:
        log.warn(
            "profile has no standalone font output for updatable font mapping"
        )
        return None
    active = next(
        (
            config
            for config in active_configs
            if config.partition == output.partition
            and config.root_tag in ("familyset", "fonts-modification")
        ),
        None,
    )
    if active is None:
        active = next(
            (
                config
                for config in active_configs
                if config.root_tag in ("familyset", "fonts-modification")
            ),
            None,
        )
    if active is None:
        log.warn("cannot add hidden updatable font mapping: no suitable font config")
        return None
    if active.partition != output.partition:
        log.warn(
            "cannot add hidden updatable font mapping: active config partition "
            "differs from the selected replacement font"
        )
        return None
    used_names = _used_family_names(plan.configs)
    family_name = "font-patch-updatable"
    suffix = 2
    while family_name in used_names:
        family_name = f"font-patch-updatable-{suffix}"
        suffix += 1
    return UpdatableFamily(
        config_key=active.logical_path,
        family_name=family_name,
        font_filename=output.basename,
        post_script_names=missing,
    )


def _append_profile_updatable(plan: ProfilePlan, log: Log) -> None:
    updatable = plan.updatable_family
    if updatable is None:
        return
    config = next(
        item for item in plan.configs if item.logical_path == updatable.config_key
    )
    text = plan.patched_texts.get(config.logical_path, config.text)
    parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
    root = ET.fromstring(text, parser=parser)
    _append_updatable_to_root(
        root,
        config.root_tag,
        config.logical_path,
        updatable,
    )
    _indent(root)
    body = ET.tostring(root, encoding="unicode")
    plan.patched_texts[config.logical_path] = (
        '<?xml version="1.0" encoding="utf-8"?>\n' + body + "\n"
    )
    log.debug(
        f"  updatable fonts mapped in {config.logical_path}: "
        f"{len(updatable.post_script_names)} names -> {updatable.font_filename} "
        f"({updatable.family_name})"
    )
