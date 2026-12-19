"""Discover font slots and decide which ones the custom font replaces."""

from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass, field
from pathlib import Path

from .config import (
    ConfigFile,
    NotAFontConfig,
    PatchDecision,
    UpdatableFamily,
    parse_config,
)
from .errors import FontPatchError
from .log import Log
from .sfnt import Face, iter_cmap_codepoints, parse_faces
from .sources import PartitionRoot, Source
from .updatable import discover_updatable_font_names

_PROTECTED = re.compile(
    r"emoji|symbols?|math|clock|digit", re.IGNORECASE
)
_FALLBACK_FONT = re.compile(r"emoji|symbols?|math", re.IGNORECASE)
# Codepoints that should stay on the dedicated emoji / symbol fallback fonts.
# They are only dropped from the custom font when such a fallback font actually
# provides them; ASCII is deliberately excluded so digits and spaces keep the
# custom face.
_FALLBACK_RANGES = (
    (0x200D, 0x200D),
    (0x20E3, 0x20E3),
    (0x2600, 0x27BF),
    (0x2B00, 0x2BFF),
    (0x1F000, 0x1FAFF),
    (0xFE0F, 0xFE0F),
)
_CJK_NAME = re.compile(
    r"cjk|notosans(?:sc|tc|jp|kr)|notoserif(?:sc|tc|jp|kr)|kana|hangul|"
    r"droidsansfallback",
    re.IGNORECASE,
)
_LATIN_NAME = re.compile(
    r"roboto|googlesans|notosans|droidsans|sourcesans|opensans|"
    r"ibmplexsans|carrois|comingsoon|cutive|dancingscript",
    re.IGNORECASE,
)
_LATIN_LANGS = {"en", "und", "und-latn"}
_CJK_PREFIXES = ("zh", "ja", "ko")
_DEFAULT_UI_PREFIXES = ("google-sans", "variable-")

_SCOPE_CATEGORIES = {
    "main": {"latin", "cjk"},
    "latin": {"latin"},
    "cjk": {"cjk"},
    "all": {"latin", "cjk", "other"},
}

_SCRIPT_PROBES: dict[str, list[int]] = {
    "latin": [0x41, 0x61, 0x30],
    "zh": [0x4F60, 0x597D, 0x4E16, 0x754C],
    "ja": [0x3042, 0x30A2],
    "ko": [0xAC00, 0xD55C],
    "ar": [0x0627],
    "fa": [0x0627],
    "ur": [0x0627],
    "he": [0x05D0],
    "th": [0x0E01],
    "hi": [0x0905],
    "mr": [0x0905],
    "ne": [0x0905],
    "bn": [0x0985],
    "ta": [0x0B85],
    "te": [0x0C05],
    "gu": [0x0A85],
    "kn": [0x0C85],
    "ml": [0x0D05],
    "pa": [0x0A05],
    "or": [0x0B05],
    "si": [0x0D85],
    "ka": [0x10D0],
    "hy": [0x0561],
    "el": [0x03B1],
    "ru": [0x0410],
    "uk": [0x0410],
    "bg": [0x0410],
    "sr": [0x0410],
    "am": [0x1200],
    "km": [0x1780],
    "lo": [0x0E81],
    "my": [0x1000],
}


@dataclass
class SlotRef:
    config_partition: str
    config_rel: str
    filename: str
    family_name: str | None
    family_list_name: str | None
    family_lang: str | None
    index: int | None


@dataclass
class Slot:
    partition: str
    rel: str
    size: int
    is_ttc: bool
    refs: list[SlotRef] = field(default_factory=list)
    categories: set[str] = field(default_factory=set)
    protected: bool = False
    theme_only: bool = False
    selected: bool = False
    reason: str = ""
    face_count: int = 1
    output_rel: str | None = None
    output_name: str | None = None

    @property
    def category(self) -> str:
        if self.protected:
            return "protected"
        for name in ("other", "cjk", "latin"):
            if name in self.categories:
                return name
        return "latin"

    @property
    def logical_path(self) -> str:
        return f"{self.partition}/{self.rel}"

    @property
    def basename(self) -> str:
        return self.rel.rsplit("/", 1)[-1]

    @property
    def langs(self) -> set[str]:
        result: set[str] = set()
        for ref in self.refs:
            if not ref.family_lang:
                continue
            for lang in ref.family_lang.split(","):
                result.add(lang.strip().lower())
        return result


@dataclass
class Plan:
    source: Source
    configs: list[ConfigFile]
    slots: list[Slot]
    custom: Face
    custom_path: Path
    scope: str
    ttc_mode: str
    name_clone: bool
    theme_fonts: bool = False
    decisions: dict[str, dict[str, PatchDecision]] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    fallback_codepoints: set[int] = field(default_factory=set)
    updatable_names: list[str] = field(default_factory=list)
    updatable_family: UpdatableFamily | None = None

    @property
    def selected(self) -> list[Slot]:
        return [slot for slot in self.slots if slot.selected]

    @property
    def changed_configs(self) -> list[ConfigFile]:
        return [
            config
            for config in self.configs
            if config.logical_path in self.decisions
            or (
                self.updatable_family is not None
                and config.logical_path == self.updatable_family.config_key
            )
        ]


def _config_key(config: ConfigFile) -> str:
    return config.logical_path


def discover_configs(source: Source, log: Log) -> list[ConfigFile]:
    configs: list[ConfigFile] = []
    seen: set[tuple[str, str]] = set()
    for partition in source.partitions.values():
        etc = partition.path("etc")
        if not partition.tree.is_dir(etc):
            continue
        for name in sorted(partition.tree.listdir(etc)):
            lower = name.lower()
            if not lower.endswith(".xml"):
                continue
            if "font" not in lower:
                continue
            rel = f"etc/{name}"
            key = (partition.name, rel)
            if key in seen:
                continue
            seen.add(key)
            try:
                raw = partition.tree.read_file(partition.path(rel))
            except (OSError, KeyError, FontPatchError) as error:
                log.warn(f"cannot read {partition.name}/{rel}: {error}")
                continue
            text = raw.decode("utf-8", "replace")
            if "<font" not in text:
                continue
            try:
                configs.append(parse_config(partition.name, rel, text))
            except NotAFontConfig:
                continue
            except FontPatchError as error:
                log.warn(f"skipping {partition.name}/{rel}: {error}")
    return configs


def _resolve(
    source: Source, config: ConfigFile, filename: str
) -> tuple[PartitionRoot, str] | None:
    order = [config.partition, "system", "product", "system_ext"]
    seen: set[str] = set()
    for name in order:
        if name in seen:
            continue
        seen.add(name)
        partition = source.partitions.get(name)
        if partition is None:
            continue
        rel = f"fonts/{filename}"
        path = partition.path(rel)
        if partition.tree.is_file(path):
            return partition, rel
    return None


def _classify(refs: list[SlotRef], filename: str) -> tuple[set[str], bool]:
    categories: set[str] = set()
    protected = bool(_PROTECTED.search(filename))
    for ref in refs:
        lang_set = {
            lang.strip().lower()
            for lang in (ref.family_lang or "").split(",")
            if lang.strip()
        }
        if not lang_set:
            if _CJK_NAME.search(filename):
                categories.add("cjk")
            elif _LATIN_NAME.search(filename) or ref.family_name:
                categories.add("latin")
            else:
                categories.add("latin")
            continue
        for lang in lang_set:
            if lang.startswith(_CJK_PREFIXES):
                categories.add("cjk")
            elif lang in _LATIN_LANGS or lang.startswith("en-"):
                categories.add("latin")
            else:
                categories.add("other")
    if not categories:
        categories.add("latin")
    return categories, protected


def discover_slots(source: Source, configs: list[ConfigFile], log: Log) -> list[Slot]:
    slots: dict[tuple[str, str], Slot] = {}
    for config in configs:
        for ref in config.fonts:
            if ref.hidden_mapping:
                continue
            filename = ref.filename.strip()
            if "/" in filename or "\\" in filename:
                log.warn(
                    f"skipping non-basename font reference in "
                    f"{config.logical_path}: {filename}"
                )
                continue
            resolved = _resolve(source, config, filename)
            if resolved is None:
                log.debug(f"  missing font: {config.logical_path}: {filename}")
                continue
            partition, rel = resolved
            key = (partition.name, rel)
            slot = slots.get(key)
            if slot is None:
                entry = partition.tree.stat(partition.path(rel))
                slot = Slot(
                    partition=partition.name,
                    rel=rel,
                    size=entry.size,
                    is_ttc=filename.lower().endswith(".ttc"),
                )
                slots[key] = slot
            slot.refs.append(
                SlotRef(
                    config_partition=config.partition,
                    config_rel=config.rel,
                    filename=filename,
                    family_name=ref.family_name,
                    family_list_name=ref.family_list_name,
                    family_lang=ref.family_lang,
                    index=ref.index,
                )
            )

    config_by_path = {config.logical_path: config for config in configs}
    for slot in slots.values():
        slot.categories, slot.protected = _classify(slot.refs, slot.basename)
        in_customization = all(
            config_by_path.get(
                f"{ref.config_partition}/{ref.config_rel}"
            ).root_tag
            == "fonts-modification"
            for ref in slot.refs
            if f"{ref.config_partition}/{ref.config_rel}" in config_by_path
        )
        if in_customization and slot.refs:
            def is_default_ui(ref: SlotRef) -> bool:
                name = ref.family_name or ""
                family_list = ref.family_list_name or ""
                return any(
                    name.startswith(prefix) or family_list.startswith(prefix)
                    for prefix in _DEFAULT_UI_PREFIXES
                )

            slot.theme_only = not any(is_default_ui(ref) for ref in slot.refs)
        indexes = [ref.index for ref in slot.refs if ref.index is not None]
        slot.face_count = max(1, max(indexes, default=0) + 1)
        if slot.is_ttc:
            slot.face_count = min(slot.face_count, 64)
    return sorted(slots.values(), key=lambda item: item.logical_path)


def _probe_languages(slot: Slot) -> list[tuple[str, list[int]]]:
    groups: list[tuple[str, list[int]]] = []
    langs = slot.langs
    if not langs:
        if slot.category == "cjk":
            groups.append(("zh", _SCRIPT_PROBES["zh"]))
        else:
            groups.append(("latin", _SCRIPT_PROBES["latin"]))
        return groups
    for lang in sorted(langs):
        prefix = lang.split("-", 1)[0]
        probes = _SCRIPT_PROBES.get(prefix)
        if probes:
            groups.append((prefix, probes))
        elif prefix in ("zh", "ja", "ko"):
            groups.append((prefix, _SCRIPT_PROBES[prefix]))
        else:
            groups.append((prefix, []))
    return groups


def coverage(slot: Slot, custom: Face, log: Log) -> tuple[bool, str]:
    unknown = False
    for label, probes in _probe_languages(slot):
        if not probes:
            unknown = True
            continue
        results = [custom.has_codepoint(codepoint) for codepoint in probes]
        if any(result is None for result in results):
            unknown = True
            continue
        if not any(results):
            return False, f"missing {label} glyphs"
    if unknown:
        return True, "coverage unknown"
    return True, ""


def _matches(patterns: list[str], path: str, basename: str) -> bool:
    return any(
        fnmatch.fnmatch(path, pattern) or fnmatch.fnmatch(basename, pattern)
        for pattern in patterns
    )


def select_slots(
    slots: list[Slot],
    scope: str,
    custom: Face,
    include: list[str],
    exclude: list[str],
    ttc_mode: str,
    theme_fonts: bool,
    log: Log,
) -> None:
    allowed = _SCOPE_CATEGORIES[scope]
    for slot in slots:
        slot.reason = ""
        if slot.protected:
            slot.reason = "protected"
            continue
        forced = _matches(include, slot.logical_path, slot.basename)
        if _matches(exclude, slot.logical_path, slot.basename):
            slot.reason = "excluded"
            continue
        if slot.theme_only and not theme_fonts and not forced:
            slot.reason = "theme catalog"
            continue
        if slot.category not in allowed and not forced:
            slot.reason = f"scope {slot.category}"
            continue
        covered, detail = coverage(slot, custom, log)
        if not covered and not forced:
            slot.reason = detail
            continue
        slot.selected = True
        slot.reason = "forced" if forced else "selected"
        if slot.is_ttc and ttc_mode == "reference":
            stem = slot.basename[:-4] if slot.basename.lower().endswith(".ttc") else slot.basename
            slot.output_name = f"{stem}.ttf"
            slot.output_rel = f"fonts/{slot.output_name}"
        else:
            slot.output_name = slot.basename
            slot.output_rel = slot.rel


def build_decisions(
    plan: Plan,
    log: Log,
) -> dict[str, dict[str, PatchDecision]]:
    slot_by_ref: dict[tuple[str, str], Slot] = {}
    for slot in plan.slots:
        for ref in slot.refs:
            key = (f"{ref.config_partition}/{ref.config_rel}", ref.filename)
            slot_by_ref.setdefault(key, slot)

    axes = set(plan.custom.axes) if plan.custom.axes else None
    decisions: dict[str, dict[str, PatchDecision]] = {}
    for config in plan.configs:
        config_key = _config_key(config)
        mapping: dict[str, PatchDecision] = {}
        for ref in config.fonts:
            if ref.hidden_mapping:
                continue
            slot = slot_by_ref.get((config_key, ref.filename))
            if slot is None or not slot.selected:
                continue
            decision = PatchDecision(
                axes=axes,
                new_filename=slot_new_name(slot),
                remove_index=not slot.is_ttc or plan.ttc_mode == "reference",
                face_count=slot.face_count if slot.is_ttc else None,
            )
            existing = mapping.get(ref.filename)
            if existing is not None and existing != decision:
                log.warn(
                    f"{config_key}: {ref.filename} resolves to more than one "
                    "slot; keeping the first decision"
                )
                continue
            mapping[ref.filename] = decision
        if mapping:
            decisions[config_key] = mapping
    return decisions


def slot_new_name(slot: Slot) -> str | None:
    if slot.output_name and slot.output_name != slot.basename:
        return slot.output_name
    return None


def _in_fallback_ranges(codepoint: int) -> bool:
    return any(start <= codepoint <= end for start, end in _FALLBACK_RANGES)


def collect_fallback_codepoints(
    source: Source, slots: list[Slot], log: Log
) -> set[int]:
    """Codepoints provided by the protected emoji / symbol fallback fonts."""

    result: set[int] = set()
    for slot in slots:
        if not slot.protected or not _FALLBACK_FONT.search(slot.basename):
            continue
        partition = source.partitions.get(slot.partition)
        if partition is None:
            continue
        try:
            data = partition.tree.read_file(partition.path(slot.rel))
            faces = parse_faces(data)
        except (OSError, KeyError, FontPatchError) as error:
            log.warn(f"cannot read fallback font {slot.logical_path}: {error}")
            continue
        for face in faces:
            if face.cmap is None:
                continue
            for codepoint in iter_cmap_codepoints(face.cmap):
                if codepoint > 0x7F and _in_fallback_ranges(codepoint):
                    result.add(codepoint)
    return result


def _existing_postscript_names(
    source: Source, configs: list[ConfigFile]
) -> set[str]:
    names: set[str] = set()
    for config in configs:
        partition = source.partitions.get(config.partition)
        if partition is None:
            continue
        for ref in config.fonts:
            filename = ref.filename.strip()
            if not filename or "/" in filename or "\\" in filename:
                continue
            try:
                if not partition.tree.is_file(partition.path(f"fonts/{filename}")):
                    continue
            except (OSError, KeyError, FontPatchError):
                continue
            if ref.post_script_name:
                names.add(ref.post_script_name)
            elif len(filename) > 4:
                names.add(filename[:-4])
    return names


def _used_family_names(configs: list[ConfigFile]) -> set[str]:
    used: set[str] = set()
    for config in configs:
        for element in config.root.iter():
            if element.tag not in ("family", "family-list", "alias"):
                continue
            name = element.get("name")
            if name:
                used.add(name)
    return used


_SYSTEM_FONT_FALLBACK = "system/etc/font_fallback.xml"
_SYSTEM_FONT_LEGACY = "system/etc/fonts.xml"
_PRODUCT_FONT_CUSTOMIZATION = "product/etc/fonts_customization.xml"
_ITALIC_FONT = re.compile(r"italic|oblique", re.IGNORECASE)


def _active_font_configs(configs: list[ConfigFile]) -> list[ConfigFile]:
    """Return the configs SystemFonts parses for the preinstalled FontConfig."""

    by_key = {config.logical_path: config for config in configs}
    active: list[ConfigFile] = []
    product = by_key.get(_PRODUCT_FONT_CUSTOMIZATION)
    if product is not None and product.root_tag == "fonts-modification":
        active.append(product)
    fallback = by_key.get(_SYSTEM_FONT_FALLBACK)
    if fallback is not None and fallback.root_tag == "familyset":
        active.append(fallback)
    else:
        legacy = by_key.get(_SYSTEM_FONT_LEGACY)
        if legacy is not None and legacy.root_tag == "familyset":
            active.append(legacy)
    return active


def _mapping_font_name(
    decisions: dict[str, PatchDecision], names: set[str]
) -> str:
    ordered: list[str] = []
    seen: set[str] = set()
    for filename, decision in decisions.items():
        candidate = decision.new_filename or filename
        if candidate in names and candidate not in seen:
            ordered.append(candidate)
            seen.add(candidate)
    if not ordered:
        ordered = sorted(names)
    regular = [name for name in ordered if not _ITALIC_FONT.search(name)]
    pool = regular or ordered
    standalone = [name for name in pool if not name.lower().endswith(".ttc")]
    return (standalone or pool)[0]


def build_updatable_family(plan: Plan, log: Log) -> UpdatableFamily | None:
    """Create a hidden named family covering updatable font PostScript names."""

    if not plan.updatable_names:
        return None
    active_configs = _active_font_configs(plan.configs)
    existing = _existing_postscript_names(plan.source, active_configs)
    missing = sorted(name for name in plan.updatable_names if name not in existing)
    if not missing:
        log.debug("  all updatable font names already exist in font configs")
        return None

    selected_by_partition: dict[str, set[str]] = {}
    for slot in plan.selected:
        name = slot.output_name or slot.basename
        selected_by_partition.setdefault(slot.partition, set()).add(name)
    if not selected_by_partition:
        log.warn(
            "cannot map updatable font names without a replaced font file"
        )
        return None

    used_names = _used_family_names(plan.configs)
    base_name = "font-patch-updatable"
    family_name = base_name
    suffix = 2
    while family_name in used_names:
        family_name = f"{base_name}-{suffix}"
        suffix += 1

    for config in active_configs:
        if config.root_tag not in ("fonts-modification", "familyset"):
            continue
        names = selected_by_partition.get(config.partition)
        if not names:
            continue
        decisions = plan.decisions.get(config.logical_path, {})
        filename = _mapping_font_name(decisions, names)
        mapping = UpdatableFamily(
            config_key=config.logical_path,
            family_name=family_name,
            font_filename=filename,
            post_script_names=missing,
        )
        log.debug(
            f"  updatable fonts mapped in {config.logical_path}: "
            f"{len(missing)} names -> {filename} ({family_name})"
        )
        return mapping
    log.warn("cannot add hidden updatable font mapping: no suitable font config")
    return None


def make_plan(
    source: Source,
    custom: Face,
    custom_path: Path,
    scope: str,
    ttc_mode: str,
    include: list[str],
    exclude: list[str],
    name_clone: bool,
    theme_fonts: bool,
    log: Log,
) -> Plan:
    configs = discover_configs(source, log)
    slots = discover_slots(source, configs, log)
    select_slots(
        slots, scope, custom, include, exclude, ttc_mode, theme_fonts, log
    )
    plan = Plan(
        source=source,
        configs=configs,
        slots=slots,
        custom=custom,
        custom_path=custom_path,
        scope=scope,
        ttc_mode=ttc_mode,
        name_clone=name_clone,
        theme_fonts=theme_fonts,
    )
    plan.decisions = build_decisions(plan, log)
    plan.fallback_codepoints = collect_fallback_codepoints(source, slots, log)
    plan.updatable_names = discover_updatable_font_names(source, log)
    plan.updatable_family = build_updatable_family(plan, log)
    return plan
