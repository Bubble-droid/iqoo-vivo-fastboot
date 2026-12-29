"""Parse and patch Android font configuration XML files."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

from .errors import FontPatchError

_WORD = re.compile(r"[,\s]+")


class NotAFontConfig(FontPatchError):
    """The XML is valid but is not a font ``familyset`` document."""


@dataclass
class FontRef:
    filename: str
    family_name: str | None
    family_lang: str | None
    customization_type: str | None
    family_list_name: str | None
    weight: str | None
    style: str | None
    index: int | None
    post_script_name: str | None
    supported_axes: str | None
    axes: list[tuple[str, str | None]]
    element: ET.Element = field(repr=False, compare=False)
    fallback_for: str | None = None
    hidden_mapping: bool = False


@dataclass
class ConfigFile:
    partition: str
    rel: str
    text: str
    root: ET.Element
    fonts: list[FontRef]
    family_count: int
    root_tag: str = "familyset"

    @property
    def logical_path(self) -> str:
        return f"{self.partition}/{self.rel}"


@dataclass
class PatchDecision:
    # ``None`` means the custom font is static; a set means these axes exist.
    axes: set[str] | None = None
    new_filename: str | None = None
    remove_index: bool = False
    face_count: int | None = None


@dataclass
class UpdatableFamily:
    """A hidden named family that maps updatable font names to a replacement."""

    config_key: str
    family_name: str
    font_filename: str
    post_script_names: list[str]


def parse_config(partition: str, rel: str, text: str) -> ConfigFile:
    parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
    try:
        root = ET.fromstring(text, parser=parser)
    except ET.ParseError as error:
        raise FontPatchError(f"{partition}/{rel}: invalid XML: {error}") from error
    if root.tag not in ("familyset", "fonts-modification"):
        raise NotAFontConfig(
            f"{partition}/{rel}: root is <{root.tag}>, not a font configuration"
        )

    parent: dict[ET.Element, ET.Element] = {}
    for element in root.iter():
        for child in element:
            parent[child] = element

    fonts: list[FontRef] = []
    for element in root.iter("font"):
        filename = (element.text or "").strip()
        if not filename or "\n" in filename:
            # Keep only a single filename; Android's format uses text content.
            filename = filename.splitlines()[0].strip()
        if not filename:
            continue
        family = parent.get(element)
        family_list = None
        while family is not None and family.tag != "family":
            if family.tag == "family-list":
                family_list = family
            family = parent.get(family)
        if family is None:
            continue
        if family_list is None:
            ancestor = parent.get(family)
            while ancestor is not None and ancestor.tag != "family-list":
                ancestor = parent.get(ancestor)
            family_list = ancestor
        index = None
        raw_index = element.get("index")
        if raw_index is not None:
            try:
                index = int(raw_index, 10)
            except ValueError:
                index = None
        axes = [
            (axis.get("tag") or "", axis.get("stylevalue"))
            for axis in element
            if axis.tag == "axis"
        ]
        post_script_name = element.get("postScriptName")
        hidden_mapping = False
        if post_script_name and family is not None and family.tag == "family":
            if not family.attrib:
                parent_of_family = parent.get(family)
                if (
                    parent_of_family is not None
                    and parent_of_family.tag == "family-list"
                    and parent_of_family.get("name")
                ):
                    hidden_mapping = True
        fonts.append(
            FontRef(
                filename=filename,
                family_name=family.get("name"),
                family_lang=family.get("lang"),
                customization_type=family.get("customizationType"),
                family_list_name=family_list.get("name") if family_list is not None else None,
                weight=element.get("weight"),
                style=element.get("style"),
                index=index,
                post_script_name=post_script_name,
                supported_axes=element.get("supportedAxes"),
                axes=axes,
                fallback_for=element.get("fallbackFor"),
                element=element,
                hidden_mapping=hidden_mapping,
            )
        )

    return ConfigFile(
        partition=partition,
        rel=rel,
        text=text,
        root=root,
        fonts=fonts,
        family_count=len(list(root.iter("family"))),
        root_tag=root.tag,
    )


def _split_axes(value: str | None) -> set[str]:
    if not value:
        return set()
    return {item for item in _WORD.split(value.strip()) if item}


def apply_patch(
    config: ConfigFile,
    decisions: dict[str, PatchDecision],
    updatable: UpdatableFamily | None = None,
) -> tuple[str, list[str]]:
    """Apply font decisions and return ``(new_text, changed_files)``."""

    changed: list[str] = []
    for ref in config.fonts:
        decision = decisions.get(ref.filename)
        if decision is None:
            continue
        element = ref.element
        new_name = decision.new_filename or ref.filename
        if ref.hidden_mapping:
            # Preserve an existing updatable-font mapping's PostScript names
            # and style attributes; only follow a renamed target font.
            if new_name != ref.filename:
                element.text = new_name
                changed.append(ref.filename)
            if decision.remove_index:
                element.attrib.pop("index", None)
            continue
        element.text = new_name
        if element.text != ref.filename:
            changed.append(ref.filename)

        element.attrib.pop("postScriptName", None)
        original_supported = _split_axes(element.get("supportedAxes"))
        element.attrib.pop("supportedAxes", None)

        axis_elements = [child for child in list(element) if child.tag == "axis"]
        for child in axis_elements:
            element.remove(child)

        if decision.axes is not None and axis_elements:
            kept = []
            for child in axis_elements:
                tag = child.get("tag")
                if tag in decision.axes:
                    element.append(child)
                    kept.append(tag)
            if kept and original_supported:
                element.set("supportedAxes", ",".join(kept))
        elif (
            decision.axes is not None
            and "wght" in decision.axes
            and not axis_elements
            and element.get("weight")
        ):
            # The target font is variable and the source slot was static: give
            # the slot the requested weight instead of relying on synthetic
            # bold.  Out-of-range values are clamped by the font stack.
            ET.SubElement(
                element, "axis", {"tag": "wght", "stylevalue": element.get("weight", "")}
            )
            element.set("supportedAxes", "wght")

        if decision.remove_index:
            element.attrib.pop("index", None)
        elif decision.face_count is not None and "index" in element.attrib:
            try:
                index = int(element.get("index", "0"), 10)
            except ValueError:
                index = 0
            if index >= decision.face_count:
                element.attrib.pop("index", None)

    if updatable is not None:
        _append_updatable_family(config, updatable)

    if (
        not changed
        and not _needs_serialisation(config, decisions)
        and updatable is None
    ):
        return config.text, []

    _indent(config.root)
    body = ET.tostring(config.root, encoding="unicode")
    return '<?xml version="1.0" encoding="utf-8"?>\n' + body + "\n", changed


def _append_updatable_family(config: ConfigFile, updatable: UpdatableFamily) -> None:
    if not updatable.font_filename or "/" in updatable.font_filename:
        raise FontPatchError(
            f"{config.logical_path}: invalid hidden family font filename"
        )
    if not updatable.post_script_names:
        raise FontPatchError(
            f"{config.logical_path}: updatable family has no font names"
        )
    seen: set[str] = set()
    for name in updatable.post_script_names:
        if not name or name in seen:
            raise FontPatchError(
                f"{config.logical_path}: updatable family has empty or "
                f"duplicate font name {name!r}"
            )
        seen.add(name)
    for element in config.root:
        if element.tag in ("family", "family-list", "alias") and (
            element.get("name") == updatable.family_name
        ):
            raise FontPatchError(
                f"{config.logical_path}: named family {updatable.family_name!r} "
                "already exists"
            )
    attrs: dict[str, str] = {}
    if config.root_tag == "fonts-modification":
        attrs["customizationType"] = "new-named-family"
    elif config.root_tag != "familyset":
        raise FontPatchError(
            f"{config.logical_path}: unsupported font config root "
            f"<{config.root_tag}>"
        )
    attrs["name"] = updatable.family_name
    family_list = ET.SubElement(config.root, "family-list", attrs)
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


def _needs_serialisation(
    config: ConfigFile, decisions: dict[str, PatchDecision]
) -> bool:
    # A decision can change attributes (axes / index / postScriptName) without
    # changing the filename, so check the elements directly.
    for ref in config.fonts:
        if ref.filename in decisions:
            return True
    return False


def _indent(element: ET.Element, level: int = 0) -> None:
    """Indent an ElementTree without touching meaningful text nodes."""

    padding = "\n" + "    " * level
    if len(element):
        if element.text is None or not element.text.strip():
            element.text = padding + "    "
        for child in element:
            _indent(child, level + 1)
        if element[-1].tail is None or not element[-1].tail.strip():
            element[-1].tail = padding
    if level and (element.tail is None or not element.tail.strip()):
        element.tail = padding
