"""Tests for font profiles, host font resolution, and multi-font modules."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

TOOL_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = TOOL_DIR.parents[1]
for path in (str(TOOL_DIR), str(REPO_ROOT)):
    if path not in sys.path:
        sys.path.insert(0, path)

from font_patch import cli  # noqa: E402
from font_patch import module as module_module  # noqa: E402
from font_patch import profile as profile_module  # noqa: E402
from font_patch.config import parse_config  # noqa: E402
from font_patch.device import DeviceInfo  # noqa: E402
from font_patch.errors import FontPatchError  # noqa: E402
from font_patch.log import Log  # noqa: E402
from font_patch.patch import write_overrides  # noqa: E402
from font_patch.plan import _active_font_configs, discover_configs  # noqa: E402
from font_patch.profile import list_profiles, load_profile, resolve_roles  # noqa: E402
from font_patch.profile_plan import make_profile_plan  # noqa: E402
from font_patch.sfnt import MAX_FONT_REVISION, parse_faces, wrap_ttc  # noqa: E402
from font_patch.sources import PartitionRoot, Source, open_source  # noqa: E402
from font_patch.tree import open_tree  # noqa: E402
from test_font_patch import _EMPTY_LOG, make_apk, make_font  # noqa: E402


PROFILE_XML = """<?xml version="1.0" encoding="utf-8"?>
<familyset>
    <family name="sans-serif">
        <font supportedAxes="wght">Roboto-Regular.ttf</font>
    </family>
    <family name="serif">
        <font weight="400" style="normal" postScriptName="NotoSerif">NotoSerif-Regular.ttf</font>
    </family>
    <family name="monospace">
        <font weight="400" style="normal">DroidSansMono.ttf</font>
    </family>
    <family lang="zh-Hans">
        <font weight="400" style="normal" index="1" supportedAxes="wght">NotoSansCJK-Regular.ttc</font>
        <font weight="400" style="normal" index="1" fallbackFor="serif">NotoSerifCJK-Regular.ttc</font>
    </family>
    <family lang="ja">
        <font supportedAxes="wght" postScriptName="NotoSerifHentaigana-ExtraLight">NotoSerifHentaigana.ttf</font>
    </family>
    <family lang="und-Zsye">
        <font weight="400" style="normal">NotoColorEmoji.ttf</font>
    </family>
</familyset>
"""


PRODUCT_CUSTOMIZATION_XML = """<?xml version="1.0" encoding="utf-8"?>
<fonts-modification version="1">
    <family customizationType="new-named-family" name="google-sans">
        <font weight="400" style="normal">GoogleSans-Regular.ttf</font>
        <font weight="700" style="normal">GoogleSans-Regular.ttf</font>
    </family>
    <family-list customizationType="new-named-family" name="google-sans-flex" fallback="google-sans">
        <family>
            <font weight="400" style="normal">GoogleSansFlex-Regular.ttf</font>
        </family>
    </family-list>
    <family customizationType="new-named-family" name="variable-body-large" fallback="google-sans">
        <font weight="400" style="normal">GoogleSansFlex-Regular.ttf</font>
    </family>
    <family customizationType="new-named-family" name="google-sans-clock">
        <font weight="400" style="normal">GoogleSansClock-Regular.ttf</font>
    </family>
    <family customizationType="new-named-family" name="fancy">
        <font weight="400" style="normal">Fancy.ttf</font>
    </family>
</fonts-modification>
"""


class ProfileFixture:
    """Synthetic source tree plus a profile with explicit face files."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.source = root / "source"
        self.profile_dir = root / "profile"
        self._write(
            self.source / "system/etc/font_fallback.xml", PROFILE_XML
        )
        source_fonts = {
            "Roboto-Regular.ttf": make_font("Roboto"),
            "NotoSerif-Regular.ttf": make_font("Noto Serif"),
            "DroidSansMono.ttf": make_font("Droid Sans Mono"),
            "NotoSansCJK-Regular.ttc": wrap_ttc(make_font("Noto Sans CJK"), 5),
            "NotoSerifCJK-Regular.ttc": wrap_ttc(
                make_font("Noto Serif CJK"), 3
            ),
            "NotoSerifHentaigana.ttf": make_font("Noto Serif Hentaigana"),
            "NotoColorEmoji.ttf": make_font(
                "Noto Color Emoji",
                groups=[(0x20, 0x20, 1), (0x1F600, 0x1F64F, 40)],
            ),
        }
        for name, data in source_fonts.items():
            self._write(self.source / "system/fonts" / name, data)

        profile_fonts = {
            "sans-regular.ttf": make_font(
                "Sans Regular",
                groups=[(0x41, 0x5A, 3), (0x1F600, 0x1F600, 40)],
            ),
            "sans-bold.ttf": make_font("Sans Bold"),
            "sans-italic.ttf": make_font("Sans Italic"),
            "serif.ttf": make_font("Serif Medium"),
            "mono.ttf": make_font("Mono Bold"),
            "cjk.ttc": wrap_ttc(make_font("CJK"), 5),
        }
        for name, data in profile_fonts.items():
            self._write(self.profile_dir / "fonts" / name, data)

        self.manifest = {
            "name": "test-profile",
            "description": "Synthetic profile",
            "roles": {
                "sans": {
                    "faces": [
                        {
                            "path": "fonts/sans-regular.ttf",
                            "weight": 400,
                            "style": "normal",
                        },
                        {
                            "path": "fonts/sans-bold.ttf",
                            "weight": 700,
                            "style": "normal",
                        },
                        {
                            "path": "fonts/sans-italic.ttf",
                            "weight": 400,
                            "style": "italic",
                        },
                    ]
                },
                "serif": {
                    "faces": [
                        {
                            "path": "fonts/serif.ttf",
                            "weight": 500,
                            "style": "normal",
                        }
                    ]
                },
                "mono": {
                    "faces": [
                        {
                            "path": "fonts/mono.ttf",
                            "weight": 700,
                            "style": "normal",
                        }
                    ]
                },
                "cjk": {
                    "faces": [
                        {
                            "path": "fonts/cjk.ttc",
                            "face": 1,
                            "weight": 500,
                            "style": "normal",
                        }
                    ]
                },
                "cjk_mono": {
                    "faces": [
                        {
                            "path": "fonts/cjk.ttc",
                            "face": 2,
                            "weight": 700,
                            "style": "normal",
                        }
                    ]
                },
            },
            "rules": [
                {"role": "sans", "family": "sans-serif"},
                {"role": "serif", "family": "serif"},
                {"role": "mono", "family": "monospace"},
                {
                    "role": "cjk",
                    "lang": ["zh-Hans"],
                    "fallback_for": "*",
                    "filename": ["NotoSansCJK*"],
                },
            ],
            "fallbacks": [
                {
                    "lang": "zh-Hans",
                    "role": "cjk_mono",
                    "fallback_for": "monospace",
                    "match_filename": ["NotoSansCJK*"],
                }
            ],
            "add_families": [{"name": "system-ui", "role": "cjk"}],
            "aliases": [
                {"name": "ui-sans-serif", "to": "system-ui"},
                {"name": "serif-bold", "to": "serif", "weight": "700"},
            ],
        }
        self._write_manifest(self.manifest)

    def _write(self, path: Path, data: str | bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, bytes):
            path.write_bytes(data)
        else:
            path.write_text(data, encoding="utf-8")

    def _write_manifest(self, data: dict) -> None:
        self._write(
            self.profile_dir / "profile.json",
            json.dumps(data, ensure_ascii=False, indent=2),
        )

    def write_product_customization(self) -> None:
        self._write(
            self.source / "system/product/etc/fonts_customization.xml",
            PRODUCT_CUSTOMIZATION_XML,
        )
        fonts = {
            "GoogleSans-Regular.ttf": "Google Sans",
            "GoogleSansFlex-Regular.ttf": "Google Sans Flex",
            "GoogleSansClock-Regular.ttf": "Google Sans Clock",
            "Fancy.ttf": "Fancy",
        }
        for name, family in fonts.items():
            self._write(
                self.source / "system/product/fonts" / name,
                make_font(family),
            )

    def add_updatable_provider(self, assets: dict[str, bytes]) -> None:
        self._write(
            self.source / "system/etc/permissions/privapp-permissions-test.xml",
            """<?xml version="1.0" encoding="utf-8"?>
<permissions>
    <privapp-permissions package="com.example.updater">
        <permission name="android.permission.UPDATE_FONTS"/>
    </privapp-permissions>
</permissions>
""",
        )
        self._write(
            self.source / "system/priv-app/Updater/Updater.apk",
            make_apk(
                "com.example.updater",
                {f"assets/{name}": data for name, data in assets.items()},
            ),
        )


class ProfileLoadTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.fixture = ProfileFixture(self.root)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_builtin_profile_lists_and_loads(self) -> None:
        names = list_profiles()
        self.assertIn("linux-fontconfig", names)
        profile = load_profile("linux-fontconfig")
        self.assertEqual(profile.name, "linux-fontconfig")
        self.assertEqual(profile.roles["sans"].weights, (700,))
        self.assertEqual(profile.roles["serif"].weights, (700,))
        self.assertEqual(profile.roles["mono"].weights, (700,))
        self.assertEqual(profile.roles["cjk_sans_zh_hans"].weights, (700,))
        self.assertEqual(profile.roles["cjk_mono_zh_hans"].weights, (700,))
        self.assertTrue(profile.fallbacks)
        self.assertTrue(profile.aliases)
        self.assertTrue(profile.add_families)
        self.assertTrue(
            any(
                rule.role == "sans" and rule.family == "google-sans*"
                for rule in profile.rules
            )
        )
        self.assertTrue(
            any(
                rule.role == "sans" and rule.family == "variable-*"
                for rule in profile.rules
            )
        )

    def test_explicit_profile_loads(self) -> None:
        profile = load_profile(self.fixture.profile_dir)
        self.assertEqual(profile.name, "test-profile")
        self.assertEqual(len(profile.roles), 5)
        self.assertEqual(len(profile.rules), 4)
        self.assertEqual(len(profile.fallbacks), 1)
        self.assertEqual(len(profile.aliases), 2)
        self.assertEqual(len(profile.add_families), 1)

    def test_rejects_invalid_profiles(self) -> None:
        cases = [
            (
                {"roles": {}},
                "roles",
            ),
            (
                {"roles": {"bad role": {"faces": [{"path": "a.ttf"}]}}},
                "invalid profile role name",
            ),
            (
                {"roles": {"sans": {"family": "Roboto", "faces": [{"path": "a.ttf"}]}}},
                "not both",
            ),
            (
                {"roles": {"sans": {"family": "Roboto", "styles": ["oblique"]}}},
                "unsupported style",
            ),
            (
                {"roles": {"sans": {"family": "Roboto"}}, "rules": [{"role": "missing"}]},
                "unknown role",
            ),
            (
                {"roles": {"sans": {"family": "Roboto"}}, "aliases": [{"name": "x"}]},
                "aliases[0].to",
            ),
            (
                {
                    "roles": {"sans": {"family": "Roboto"}},
                    "add_families": [{"name": "system-ui", "role": "missing"}],
                },
                "unknown role",
            ),
        ]
        for data, expected in cases:
            with self.subTest(expected=expected):
                self.fixture._write_manifest(data)
                with self.assertRaises(FontPatchError) as context:
                    load_profile(self.fixture.profile_dir)
                self.assertIn(expected, str(context.exception))

    def test_rejects_unknown_profile_and_missing_face(self) -> None:
        with self.assertRaises(FontPatchError) as context:
            load_profile("does-not-exist")
        self.assertIn("unknown profile", str(context.exception))

        self.fixture._write_manifest(
            {
                "roles": {
                    "sans": {
                        "faces": [{"path": "fonts/missing.ttf"}]
                    }
                }
            }
        )
        profile = load_profile(self.fixture.profile_dir)
        with self.assertRaises(FontPatchError) as context:
            resolve_roles(profile, _EMPTY_LOG)
        self.assertIn("font file not found", str(context.exception))


class FcMatchTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.normal = self.root / "normal.ttf"
        self.italic = self.root / "italic.ttf"
        self.normal.write_bytes(make_font("Roboto"))
        self.italic.write_bytes(make_font("Roboto", extra_names={2: "Italic"}))
        self.profile_dir = self.root / "profile"
        self.profile_dir.mkdir()
        self._write_profile(
            {
                "name": "fc-profile",
                "roles": {
                    "sans": {
                        "family": "Roboto",
                        "weights": [400, 700],
                        "styles": ["normal", "italic"],
                    }
                },
            }
        )

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _write_profile(self, data: dict) -> None:
        (self.profile_dir / "profile.json").write_text(
            json.dumps(data), encoding="utf-8"
        )

    def _fake_run(self, italic_family="Roboto", italic_style="Italic", italic_slant="100", family="Roboto"):
        def run(command, capture_output, text, timeout):
            pattern = command[-1]
            if "slant=italic" in pattern:
                stdout = "\n".join(
                    [
                        str(self.italic),
                        "0",
                        italic_family,
                        italic_style,
                        "80",
                        italic_slant,
                    ]
                )
            else:
                stdout = "\n".join(
                    [str(self.normal), "0", family, "Regular", "80", "0"]
                )
            return subprocess.CompletedProcess(command, 0, stdout, "")

        return run

    def test_resolves_weights_and_styles_with_fc_match(self) -> None:
        profile = load_profile(self.profile_dir)
        with mock.patch.object(
            profile_module.subprocess, "run", side_effect=self._fake_run()
        ) as run:
            roles = resolve_roles(profile, _EMPTY_LOG)
        self.assertEqual(len(run.call_args_list), 4)
        faces = roles["sans"]
        self.assertEqual(
            [(face.weight, face.style, face.path) for face in faces],
            [
                (400, "normal", self.normal),
                (400, "italic", self.italic),
                (700, "normal", self.normal),
                (700, "italic", self.italic),
            ],
        )
        self.assertIn("Roboto:weight=regular:slant=normal", run.call_args_list[0].args[0][-1])

    def test_rejects_substituted_family(self) -> None:
        profile = load_profile(self.profile_dir)
        with mock.patch.object(
            profile_module.subprocess,
            "run",
            side_effect=self._fake_run(family="DejaVu Sans"),
        ):
            with self.assertRaises(FontPatchError) as context:
                resolve_roles(profile, _EMPTY_LOG)
        self.assertIn("substituted family", str(context.exception))

    def test_rejects_missing_italic_face(self) -> None:
        profile = load_profile(self.profile_dir)
        with mock.patch.object(
            profile_module.subprocess,
            "run",
            side_effect=self._fake_run(
                italic_style="Regular", italic_slant="0"
            ),
        ):
            with self.assertRaises(FontPatchError) as context:
                resolve_roles(profile, _EMPTY_LOG)
        self.assertIn("has no italic face", str(context.exception))

    def test_missing_fc_match_reports_error(self) -> None:
        profile = load_profile(self.profile_dir)
        with mock.patch.object(
            profile_module.subprocess,
            "run",
            side_effect=FileNotFoundError("fc-match"),
        ):
            with self.assertRaises(FontPatchError) as context:
                resolve_roles(profile, _EMPTY_LOG)
        self.assertIn("fc-match not found", str(context.exception))


class ProfilePlanTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.fixture = ProfileFixture(self.root)
        self.profile = load_profile(self.fixture.profile_dir)
        self.roles = resolve_roles(self.profile, _EMPTY_LOG)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _plan(self, source_path: Path | None = None):
        source = open_source(
            source_path or self.fixture.source,
            None,
            None,
            {"system", "product", "system_ext"},
            self.root / "work",
            _EMPTY_LOG,
        )
        self.addCleanup(source.close)
        return make_profile_plan(
            source=source,
            profile=self.profile,
            roles=self.roles,
            scope="main",
            include=[],
            exclude=[],
            theme_fonts=False,
            log=_EMPTY_LOG,
        )

    def _load_profile_with_rules(self, *rules: dict) -> tuple[profile_module.Profile, dict]:
        self.fixture.manifest["rules"].extend(rules)
        self.fixture._write_manifest(self.fixture.manifest)
        profile = load_profile(self.fixture.profile_dir)
        return profile, resolve_roles(profile, _EMPTY_LOG)

    def _plan_product(
        self,
        profile: profile_module.Profile,
        roles: dict,
        theme_fonts: bool = False,
    ):
        source = open_source(
            self.fixture.source,
            None,
            None,
            {"system", "product", "system_ext"},
            self.root / "work-product",
            _EMPTY_LOG,
        )
        self.addCleanup(source.close)
        return make_profile_plan(
            source=source,
            profile=profile,
            roles=roles,
            scope="main",
            include=[],
            exclude=[],
            theme_fonts=theme_fonts,
            log=_EMPTY_LOG,
        )

    def test_plan_matches_roles_and_adds_fallbacks(self) -> None:
        plan = self._plan()
        actions = [
            (item.action, item.role, item.family, item.lang, item.fallback_for)
            for item in plan.replacements
        ]
        self.assertIn(("replace", "sans", "sans-serif", None, None), actions)
        self.assertIn(("replace", "serif", "serif", None, None), actions)
        self.assertIn(("replace", "mono", "monospace", None, None), actions)
        self.assertIn(
            ("replace", "cjk", None, "zh-Hans", None), actions
        )
        self.assertIn(
            ("add-fallback", "cjk_mono", None, "zh-Hans", "monospace"),
            actions,
        )
        self.assertIn(("add-family", "cjk", "system-ui", None, None), actions)
        aliases = [item for item in plan.replacements if item.action == "add-alias"]
        self.assertEqual(len(aliases), 2)
        self.assertEqual(
            sorted(output.basename for output in plan.outputs),
            [
                "font-patch-cjk.ttc",
                "font-patch-mono.ttf",
                "font-patch-sans-bold.ttf",
                "font-patch-sans-italic.ttf",
                "font-patch-sans-regular.ttf",
                "font-patch-serif.ttf",
            ],
        )
        self.assertIn(0x1F600, plan.fallback_codepoints)
        config = next(
            item for item in plan.configs if item.rel == "etc/font_fallback.xml"
        )
        self.assertEqual(
            _active_font_configs([config]), [config]
        )

    def test_write_profile_overrides(self) -> None:
        plan = self._plan()
        output = self.root / "overrides"
        report = write_overrides(plan, output, force=False, log=_EMPTY_LOG)
        self.assertEqual(report.dropped_codepoints, 1)
        self.assertEqual(report.configs, ["system/etc/font_fallback.xml"])
        for output_file in plan.outputs:
            data = (output / output_file.logical_path).read_bytes()
            faces = parse_faces(data)
            self.assertTrue(faces)
            self.assertTrue(
                all(face.font_revision() == MAX_FONT_REVISION for face in faces),
                output_file.logical_path,
            )
        sans = parse_faces(
            (output / "system/fonts/font-patch-sans-regular.ttf").read_bytes()
        )[0]
        self.assertFalse(sans.has_codepoint(0x1F600))
        self.assertTrue(sans.has_codepoint(0x41))
        cjk = parse_faces(
            (output / "system/fonts/font-patch-cjk.ttc").read_bytes()
        )
        self.assertEqual(len(cjk), 5)
        self.assertEqual(cjk[1].family_name(), "CJK")

        patched = parse_config(
            "system",
            "etc/font_fallback.xml",
            (output / "system/etc/font_fallback.xml").read_text(
                encoding="utf-8"
            ),
        )
        by_family: dict[str, list] = {}
        for ref in patched.fonts:
            by_family.setdefault(ref.family_name or ref.family_lang or "", []).append(ref)
        self.assertEqual(
            [
                (ref.weight, ref.style, ref.filename)
                for ref in by_family["sans-serif"]
            ],
            [
                ("400", "normal", "font-patch-sans-regular.ttf"),
                ("400", "italic", "font-patch-sans-italic.ttf"),
                ("700", "normal", "font-patch-sans-bold.ttf"),
            ],
        )
        self.assertEqual(
            [
                (ref.weight, ref.style, ref.filename)
                for ref in by_family["serif"]
            ],
            [("500", "normal", "font-patch-serif.ttf")],
        )
        self.assertEqual(
            [
                (ref.weight, ref.style, ref.filename)
                for ref in by_family["monospace"]
            ],
            [("700", "normal", "font-patch-mono.ttf")],
        )
        zh = by_family["zh-Hans"]
        self.assertEqual(len(zh), 3)
        self.assertEqual(
            (zh[0].filename, zh[0].index, zh[0].fallback_for),
            ("font-patch-cjk.ttc", 1, None),
        )
        self.assertEqual(
            (zh[1].filename, zh[1].fallback_for),
            ("NotoSerifCJK-Regular.ttc", "serif"),
        )
        self.assertEqual(
            (zh[2].filename, zh[2].index, zh[2].fallback_for, zh[2].weight),
            ("font-patch-cjk.ttc", 2, "monospace", "700"),
        )
        self.assertEqual(
            [ref.filename for ref in by_family["ja"]],
            ["NotoSerifHentaigana.ttf"],
        )
        system_ui = [
            element
            for element in patched.root
            if element.tag == "family" and element.get("name") == "system-ui"
        ]
        self.assertEqual(len(system_ui), 1)
        system_fonts = [
            ref
            for ref in patched.fonts
            if ref.family_name == "system-ui"
        ]
        self.assertEqual(
            [
                (ref.filename, ref.index, ref.weight, ref.style)
                for ref in system_fonts
            ],
            [("font-patch-cjk.ttc", 1, "500", "normal")],
        )
        aliases = {
            element.get("name"): (element.get("to"), element.get("weight"))
            for element in patched.root
            if element.tag == "alias"
        }
        self.assertEqual(aliases["ui-sans-serif"], ("system-ui", None))
        self.assertEqual(aliases["serif-bold"], ("serif", "700"))
        for ref in patched.fonts:
            if ref.family_name in ("sans-serif", "serif", "monospace"):
                self.assertIsNone(ref.post_script_name)

    def test_replan_on_output_is_idempotent(self) -> None:
        output = self.root / "overrides"
        write_overrides(self._plan(), output, force=False, log=_EMPTY_LOG)
        plan = self._plan(output)
        actions = {item.action for item in plan.replacements}
        self.assertNotIn("add-fallback", actions)
        self.assertNotIn("add-family", actions)
        self.assertNotIn("add-alias", actions)
        self.assertIn("replace", actions)
        second = self.root / "overrides2"
        write_overrides(plan, second, force=False, log=_EMPTY_LOG)
        first_text = (output / "system/etc/font_fallback.xml").read_text(
            encoding="utf-8"
        )
        second_text = (second / "system/etc/font_fallback.xml").read_text(
            encoding="utf-8"
        )
        self.assertEqual(first_text, second_text)

    def test_scope_and_exclude_filters(self) -> None:
        source = open_source(
            self.fixture.source,
            None,
            None,
            {"system", "product", "system_ext"},
            self.root / "work",
            _EMPTY_LOG,
        )
        self.addCleanup(source.close)
        plan = make_profile_plan(
            source=source,
            profile=self.profile,
            roles=self.roles,
            scope="latin",
            include=[],
            exclude=["NotoSerif-Regular.ttf"],
            theme_fonts=False,
            log=_EMPTY_LOG,
        )
        replaced = {item.family for item in plan.replacements if item.action == "replace"}
        self.assertEqual(replaced, {"sans-serif", "monospace"})
        self.assertIn("excluded", plan.skipped)
        self.assertIn("scope cjk", plan.skipped)

    def test_profile_replaces_product_default_ui_and_skips_theme_fonts(self) -> None:
        self.fixture.write_product_customization()
        profile, roles = self._load_profile_with_rules(
            {"role": "sans", "family": "*"}
        )
        plan = self._plan_product(profile, roles)
        replaced = {
            item.family
            for item in plan.replacements
            if item.action == "replace"
        }
        self.assertIn("google-sans", replaced)
        self.assertIn("google-sans-flex", replaced)
        self.assertIn("variable-body-large", replaced)
        self.assertNotIn("fancy", replaced)
        self.assertNotIn("google-sans-clock", replaced)
        self.assertIn("protected", plan.skipped)
        self.assertIn("theme catalog", plan.skipped)

        output = self.root / "overrides-product"
        report = write_overrides(plan, output, force=False, log=_EMPTY_LOG)
        self.assertIn("product/etc/fonts_customization.xml", report.configs)
        patched = parse_config(
            "product",
            "etc/fonts_customization.xml",
            (
                output / "product/etc/fonts_customization.xml"
            ).read_text(encoding="utf-8"),
        )
        by_family: dict[str, list] = {}
        by_family_list: dict[str, list] = {}
        for ref in patched.fonts:
            if ref.family_name is not None:
                by_family.setdefault(ref.family_name, []).append(ref)
            if ref.family_list_name is not None:
                by_family_list.setdefault(ref.family_list_name, []).append(ref)
        self.assertTrue(
            all(
                ref.filename.startswith("font-patch-")
                for ref in by_family["google-sans"]
            )
        )
        self.assertTrue(
            all(
                ref.filename.startswith("font-patch-")
                for ref in by_family["variable-body-large"]
            )
        )
        self.assertTrue(
            all(
                ref.filename.startswith("font-patch-")
                for ref in by_family_list["google-sans-flex"]
            )
        )
        self.assertEqual(
            [ref.filename for ref in by_family["fancy"]], ["Fancy.ttf"]
        )
        self.assertEqual(
            [ref.filename for ref in by_family["google-sans-clock"]],
            ["GoogleSansClock-Regular.ttf"],
        )

    def test_profile_theme_fonts_opt_in_replaces_product_theme_family(self) -> None:
        self.fixture.write_product_customization()
        profile, roles = self._load_profile_with_rules(
            {"role": "sans", "family": "*"}
        )
        plan = self._plan_product(profile, roles, theme_fonts=True)
        replaced = {
            item.family
            for item in plan.replacements
            if item.action == "replace"
        }
        self.assertIn("fancy", replaced)
        self.assertNotIn("google-sans-clock", replaced)
        self.assertIn("protected", plan.skipped)

    def test_profile_add_families_on_fonts_modification_sets_customization_type(
        self,
    ) -> None:
        self.fixture.write_product_customization()
        self.fixture.manifest["add_families"].append(
            {
                "name": "product-ui",
                "role": "sans",
                "config": "product/etc/fonts_customization.xml",
            }
        )
        self.fixture.manifest["aliases"].append(
            {
                "name": "product-ui-alias",
                "to": "product-ui",
                "config": "product/etc/fonts_customization.xml",
            }
        )
        self.fixture._write_manifest(self.fixture.manifest)
        profile = load_profile(self.fixture.profile_dir)
        roles = resolve_roles(profile, _EMPTY_LOG)
        plan = self._plan_product(profile, roles)
        output = self.root / "overrides-add-family"
        report = write_overrides(plan, output, force=False, log=_EMPTY_LOG)
        self.assertIn("product/etc/fonts_customization.xml", report.configs)
        patched = parse_config(
            "product",
            "etc/fonts_customization.xml",
            (
                output / "product/etc/fonts_customization.xml"
            ).read_text(encoding="utf-8"),
        )
        families = [
            element
            for element in patched.root
            if element.tag == "family" and element.get("name") == "product-ui"
        ]
        self.assertEqual(len(families), 1)
        self.assertEqual(
            families[0].get("customizationType"), "new-named-family"
        )
        aliases = {
            element.get("name"): element.get("to")
            for element in patched.root
            if element.tag == "alias"
        }
        self.assertEqual(aliases.get("product-ui-alias"), "product-ui")

    def test_profile_updatable_mapping_covers_rewritten_source_names(
        self,
    ) -> None:
        self.fixture.write_product_customization()
        profile, roles = self._load_profile_with_rules(
            {"role": "sans", "family": "*"}
        )
        self.fixture.add_updatable_provider(
            {
                "GoogleSans-Regular.ttf": make_font("GoogleSans"),
                "GoogleSansFlex-Regular.ttf": make_font("GoogleSansFlex"),
                "GoogleSansClock-Regular.ttf": make_font("GoogleSansClock"),
                "Extra-Bold.ttf": make_font(
                    "Extra", extra_names={6: "Extra-Bold"}
                ),
            }
        )
        plan = self._plan_product(profile, roles)
        self.assertEqual(
            plan.updatable_names,
            [
                "Extra-Bold",
                "GoogleSans-Regular",
                "GoogleSansClock-Regular",
                "GoogleSansFlex-Regular",
            ],
        )
        updatable = plan.updatable_family
        self.assertIsNotNone(updatable)
        assert updatable is not None
        self.assertEqual(
            updatable.config_key, "product/etc/fonts_customization.xml"
        )
        self.assertEqual(updatable.family_name, "font-patch-updatable")
        self.assertEqual(
            updatable.font_filename, "font-patch-sans-regular.ttf"
        )
        self.assertEqual(
            updatable.post_script_names,
            [
                "Extra-Bold",
                "GoogleSans-Regular",
                "GoogleSansFlex-Regular",
            ],
        )

        output = self.root / "overrides-updatable"
        write_overrides(plan, output, force=False, log=_EMPTY_LOG)
        patched = parse_config(
            "product",
            "etc/fonts_customization.xml",
            (
                output / "product/etc/fonts_customization.xml"
            ).read_text(encoding="utf-8"),
        )
        hidden_lists = [
            element
            for element in patched.root
            if element.tag == "family-list"
            and element.get("name") == "font-patch-updatable"
        ]
        self.assertEqual(len(hidden_lists), 1)
        self.assertEqual(
            hidden_lists[0].get("customizationType"), "new-named-family"
        )
        mapped = {
            ref.post_script_name: ref.filename
            for ref in patched.fonts
            if ref.hidden_mapping
        }
        self.assertEqual(mapped, {
            "Extra-Bold": "font-patch-sans-regular.ttf",
            "GoogleSans-Regular": "font-patch-sans-regular.ttf",
            "GoogleSansFlex-Regular": "font-patch-sans-regular.ttf",
        })


class ProfileCliTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.fixture = ProfileFixture(self.root)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def run_cli(self, *args: str) -> tuple[int, str, str]:
        stdout = io.StringIO()
        stderr = io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = cli.main(list(args))
        return code, stdout.getvalue(), stderr.getvalue()

    def test_list_profiles_text_and_json(self) -> None:
        code, stdout, stderr = self.run_cli("--list-profiles")
        self.assertEqual(code, 0, stderr)
        self.assertIn("linux-fontconfig", stdout)
        code, stdout, stderr = self.run_cli("--list-profiles", "--json")
        self.assertEqual(code, 0, stderr)
        self.assertIn("linux-fontconfig", json.loads(stdout)["profiles"])

    def test_profile_option_validation(self) -> None:
        output = self.root / "overrides"
        cases = [
            ([], "pass --font or --profile"),
            (
                [
                    "--font",
                    str(self.root / "a.ttf"),
                    "--profile",
                    str(self.fixture.profile_dir),
                ],
                "mutually exclusive",
            ),
            (
                [
                    "--profile",
                    str(self.fixture.profile_dir),
                    "--name-clone",
                ],
                "cannot be combined with --name-clone",
            ),
            (
                [
                    "--profile",
                    str(self.fixture.profile_dir),
                    "--face",
                    "1",
                ],
                "--face only applies to --font",
            ),
            (
                [
                    "--profile",
                    str(self.fixture.profile_dir),
                    "--ttc",
                    "reference",
                ],
                "--ttc only applies to --font",
            ),
            (
                [
                    "--profile",
                    str(self.fixture.profile_dir),
                    "--source",
                    str(self.fixture.source),
                ],
                "--output is required",
            ),
        ]
        for extra, expected in cases:
            with self.subTest(expected=expected):
                code, stdout, stderr = self.run_cli(*extra)
                self.assertEqual(code, 2, stdout + stderr)
                self.assertIn(expected, stderr)
        self.assertFalse(output.exists())

    def test_profile_from_device_module_dry_run(self) -> None:
        output = self.root / "overrides"
        module_zip = self.root / "out" / "font-module.zip"

        def fake_open_device(serial, partitions, log):
            tree = open_tree(self.fixture.source)
            info = DeviceInfo.from_props(
                {
                    "ro.product.model": "I2022",
                    "ro.product.device": "2022",
                    "ro.product.name": "2022i",
                    "ro.product.manufacturer": "vivo",
                    "ro.product.brand": "iQOO",
                    "ro.build.version.release": "17",
                    "ro.build.version.sdk": "37",
                    "ro.build.id": "CP2A.260605.016",
                    "ro.build.display.id": "CP2A.260605.016 release-keys",
                }
            )
            return Source(
                kind=f"connected device ({info.label})",
                partitions={
                    "system": PartitionRoot("system", tree, "system")
                },
                device=info,
            )

        with mock.patch.object(
            cli, "open_device_source", side_effect=fake_open_device
        ):
            code, stdout, stderr = self.run_cli(
                "--profile",
                str(self.fixture.profile_dir),
                "--from-device",
                "--output",
                str(output),
                "--module-zip",
                str(module_zip),
                "--dry-run",
                "--json",
            )
        self.assertEqual(code, 0, stdout + stderr)
        payload = json.loads(stdout)
        module = payload["module"]
        self.assertTrue(module["dry_run"])
        self.assertEqual(len(module["fonts"]), 6)
        self.assertIn("fonts.files", {item["path"] for item in module["files"]})
        self.assertIn(
            "fonts/font-patch-cjk.ttc",
            {item["path"] for item in module["fonts"]},
        )
        self.assertFalse(output.exists())
        self.assertFalse(module_zip.exists())

    def test_profile_offline_module_dry_run(self) -> None:
        self.fixture._write(
            self.fixture.source / "system/build.prop",
            "ro.product.model=I2022\nro.product.device=2022\n"
            "ro.build.version.release=17\nro.build.version.sdk=37\n",
        )
        module_zip = self.root / "out" / "font-module.zip"
        code, stdout, stderr = self.run_cli(
            "--profile",
            str(self.fixture.profile_dir),
            "--source",
            str(self.fixture.source),
            "--module-zip",
            str(module_zip),
            "--module-author",
            "Test Author",
            "--dry-run",
            "--json",
        )
        self.assertEqual(code, 0, stdout + stderr)
        payload = json.loads(stdout)
        self.assertIsNone(payload["source"]["device"])
        module = payload["module"]
        self.assertTrue(module["dry_run"])
        self.assertEqual(module["id"], "fontpatch_2022")
        self.assertEqual(module["name"], "Font Patch: test-profile (I2022)")
        self.assertIn("generated offline", module["description"])
        self.assertEqual(len(module["fonts"]), 6)
        self.assertIn("fonts.files", {item["path"] for item in module["files"]})
        self.assertFalse(module_zip.exists())

    def test_profile_dry_run_and_write(self) -> None:
        output = self.root / "overrides"
        report = self.root / "report.json"
        base = [
            "--profile",
            str(self.fixture.profile_dir),
            "--source",
            str(self.fixture.source),
            "--output",
            str(output),
            "--work-dir",
            str(self.root / "work"),
        ]
        code, stdout, stderr = self.run_cli(
            *base, "--dry-run", "--json", "--report", str(report)
        )
        self.assertEqual(code, 0, stdout + stderr)
        payload = json.loads(stdout)
        self.assertEqual(payload["profile"]["name"], "test-profile")
        self.assertEqual(len(payload["outputs"]), 6)
        self.assertEqual(payload["fallback_codepoints"], 80)
        self.assertFalse(output.exists())
        self.assertTrue(report.is_file())

        code, stdout, stderr = self.run_cli(*base, "--json")
        self.assertEqual(code, 0, stdout + stderr)
        payload = json.loads(stdout)
        self.assertEqual(payload["output"]["configs"], ["system/etc/font_fallback.xml"])
        self.assertTrue(
            (output / "system/fonts/font-patch-cjk.ttc").is_file()
        )
        self.assertTrue((output / "system/etc/font_fallback.xml").is_file())


class ProfileModuleTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.fixture = ProfileFixture(self.root)
        self.profile = load_profile(self.fixture.profile_dir)
        self.roles = resolve_roles(self.profile, _EMPTY_LOG)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _source(self) -> Source:
        tree = open_tree(self.fixture.source)
        info = DeviceInfo.from_props(
            {
                "ro.product.model": "I2022",
                "ro.product.device": "2022",
                "ro.product.name": "2022i",
                "ro.product.manufacturer": "vivo",
                "ro.product.brand": "iQOO",
                "ro.build.version.release": "17",
                "ro.build.version.sdk": "37",
                "ro.build.id": "CP2A.260605.016",
                "ro.build.display.id": "CP2A.260605.016 release-keys",
            }
        )
        return Source(
            kind=f"connected device ({info.label})",
            partitions={"system": PartitionRoot("system", tree, "system")},
            device=info,
        )

    def test_multi_font_module_zip_and_scripts(self) -> None:
        source = self._source()
        self.addCleanup(source.close)
        plan = make_profile_plan(
            source=source,
            profile=self.profile,
            roles=self.roles,
            scope="main",
            include=[],
            exclude=[],
            theme_fonts=False,
            log=_EMPTY_LOG,
        )
        target = self.root / "out" / "font-module.zip"
        module_plan = module_module.plan_module(
            plan, target, "profile_module", "Test Author", REPO_ROOT
        )
        self.assertTrue(module_plan.multi_font)
        self.assertEqual(len(module_plan.fonts), 6)
        self.assertEqual(module_plan.font.path, module_plan.fonts[0].path)
        self.assertEqual(
            module_plan.font_list.decode().splitlines(),
            [
                f"{entry.path}\tfonts/{entry.logical.rsplit('/', 1)[-1]}"
                for entry in module_plan.targets
            ],
        )
        self.assertEqual(
            module_plan.font_files.decode().splitlines(),
            [font.path for font in module_plan.fonts],
        )
        self.assertIn("fonts.files", module_plan.planned_paths())
        self.assertTrue(
            (TOOL_DIR / "templates" / "customize-multi.sh.in").is_file()
        )

        output = self.root / "overrides"
        report = write_overrides(plan, output, force=False, log=_EMPTY_LOG)
        result = module_module.write_module(
            module_plan, output, report, force=False, log=_EMPTY_LOG
        )
        with zipfile.ZipFile(target) as archive:
            names = set(archive.namelist())
            self.assertEqual(names, set(module_plan.planned_paths()))
            self.assertIn("fonts.files", names)
            self.assertIn("fonts/font-patch-cjk.ttc", names)
            self.assertIsNone(archive.testzip())
            self.assertEqual(archive.read("fonts.files"), module_plan.font_files)
            self.assertEqual(archive.read("fonts.list"), module_plan.font_list)
        self.assertEqual(
            result.sha256,
            hashlib.sha256(target.read_bytes()).hexdigest(),
        )

        shell = shutil.which("sh")
        if not shell:
            return
        install_dir = self.root / "installed-module"
        install_dir.mkdir()
        with zipfile.ZipFile(target) as archive:
            for name in (
                "common.sh",
                "customize.sh",
                "post-fs-data.sh",
                "fonts.list",
                "fonts.files",
                *(font.path for font in module_plan.fonts),
            ):
                destination = install_dir / name
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(archive.read(name))
        proc = subprocess.run(
            [shell, str(install_dir / "customize.sh")],
            env={**os.environ, "MODPATH": str(install_dir)},
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn(
            f"created {len(module_plan.targets)} font hardlink(s)",
            proc.stdout,
        )
        for entry in module_plan.targets:
            installed = install_dir / entry.path
            self.assertTrue(installed.is_file(), entry.path)
            packaged = next(
                install_dir / line.split("\t", 1)[1]
                for line in module_plan.font_list.decode().splitlines()
                if line.split("\t", 1)[0] == entry.path
            )
            self.assertEqual(installed.stat().st_ino, packaged.stat().st_ino)
        checksum_lines = (
            install_dir / "font.sha256"
        ).read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(checksum_lines), len(module_plan.fonts))
        for line in checksum_lines:
            digest, rel = line.split("\t", 1)
            self.assertEqual(
                digest,
                hashlib.sha256((install_dir / rel).read_bytes()).hexdigest(),
            )

        boot_env = {
            key: value
            for key, value in os.environ.items()
            if key != "MODDIR"
        }
        first_target = install_dir / module_plan.targets[0].path
        inode_before = first_target.stat().st_ino
        proc = subprocess.run(
            [shell, str(install_dir / "post-fs-data.sh")],
            env=boot_env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(first_target.stat().st_ino, inode_before)

        packaged_font = install_dir / module_plan.fonts[0].path
        replacement = install_dir / "replacement.tmp"
        replacement.write_bytes(make_font("Replacement"))
        os.replace(replacement, packaged_font)
        first_target.unlink()
        proc = subprocess.run(
            [shell, str(install_dir / "post-fs-data.sh")],
            env=boot_env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(
            first_target.stat().st_ino, packaged_font.stat().st_ino
        )

    def test_offline_profile_module_zip_and_scripts(self) -> None:
        self.fixture._write(
            self.fixture.source / "system/build.prop",
            "ro.product.model=I2022\nro.product.device=2022\n"
            "ro.build.version.release=17\nro.build.version.sdk=37\n",
        )
        work = self.root / "work"
        work.mkdir()
        source = open_source(
            self.fixture.source,
            None,
            None,
            {"system", "product", "system_ext"},
            work,
            _EMPTY_LOG,
        )
        self.addCleanup(source.close)
        self.assertIsNone(source.device)
        self.assertIsNotNone(source.build_info)
        assert source.build_info is not None
        self.assertEqual(source.build_info.device, "2022")
        plan = make_profile_plan(
            source=source,
            profile=self.profile,
            roles=self.roles,
            scope="main",
            include=[],
            exclude=[],
            theme_fonts=False,
            log=_EMPTY_LOG,
        )
        target = self.root / "out" / "font-module.zip"
        module_plan = module_module.plan_module(
            plan, target, None, "Test Author", REPO_ROOT
        )
        self.assertTrue(module_plan.multi_font)
        self.assertEqual(module_plan.metadata.id, "fontpatch_2022")
        self.assertEqual(
            module_plan.metadata.name, "Font Patch: test-profile (I2022)"
        )
        self.assertIn("generated offline", module_plan.metadata.description)
        readme = module_plan.readme.decode()
        self.assertIn("- 来源：I2022 (2022)（离线来源）", readme)
        self.assertIn(
            "--profile ... --ota ... --gsi ... --module-zip", readme
        )
        self.assertNotIn("--from-device", readme)
        self.assertEqual(
            module_plan.font_list.decode().splitlines(),
            [
                f"{entry.path}\tfonts/{entry.logical.rsplit('/', 1)[-1]}"
                for entry in module_plan.targets
            ],
        )
        self.assertEqual(
            module_plan.font_files.decode().splitlines(),
            [font.path for font in module_plan.fonts],
        )
        self.assertIn("fonts.files", module_plan.planned_paths())

        output = self.root / "overrides"
        report = write_overrides(plan, output, force=False, log=_EMPTY_LOG)
        result = module_module.write_module(
            module_plan, output, report, force=False, log=_EMPTY_LOG
        )
        with zipfile.ZipFile(target) as archive:
            names = set(archive.namelist())
            self.assertEqual(names, set(module_plan.planned_paths()))
            self.assertIn("fonts.files", names)
            self.assertIsNone(archive.testzip())
            self.assertEqual(archive.read("fonts.list"), module_plan.font_list)
            self.assertEqual(archive.read("fonts.files"), module_plan.font_files)
            self.assertIn(
                "id=fontpatch_2022\n", archive.read("module.prop").decode()
            )
        self.assertEqual(
            result.sha256,
            hashlib.sha256(target.read_bytes()).hexdigest(),
        )

        shell = shutil.which("sh")
        if not shell:
            return
        install_dir = self.root / "installed-module"
        install_dir.mkdir()
        with zipfile.ZipFile(target) as archive:
            for name in (
                "common.sh",
                "customize.sh",
                "post-fs-data.sh",
                "fonts.list",
                "fonts.files",
                *(font.path for font in module_plan.fonts),
            ):
                destination = install_dir / name
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(archive.read(name))
        proc = subprocess.run(
            [shell, str(install_dir / "customize.sh")],
            env={**os.environ, "MODPATH": str(install_dir)},
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn(
            f"created {len(module_plan.targets)} font hardlink(s)",
            proc.stdout,
        )
        for entry in module_plan.targets:
            installed = install_dir / entry.path
            self.assertTrue(installed.is_file(), entry.path)
            packaged = next(
                install_dir / line.split("\t", 1)[1]
                for line in module_plan.font_list.decode().splitlines()
                if line.split("\t", 1)[0] == entry.path
            )
            self.assertEqual(installed.stat().st_ino, packaged.stat().st_ino)
        self.assertEqual(
            len((install_dir / "font.sha256").read_text().splitlines()),
            len(module_plan.fonts),
        )

    def test_profile_module_includes_product_customization_targets(self) -> None:
        self.fixture.write_product_customization()
        self.fixture.manifest["rules"].append(
            {"role": "sans", "family": "*"}
        )
        self.fixture._write_manifest(self.fixture.manifest)
        profile = load_profile(self.fixture.profile_dir)
        roles = resolve_roles(profile, _EMPTY_LOG)
        work = self.root / "work-product-module"
        work.mkdir()
        source = open_source(
            self.fixture.source,
            None,
            None,
            {"system", "product", "system_ext"},
            work,
            _EMPTY_LOG,
        )
        self.addCleanup(source.close)
        plan = make_profile_plan(
            source=source,
            profile=profile,
            roles=roles,
            scope="main",
            include=[],
            exclude=[],
            theme_fonts=False,
            log=_EMPTY_LOG,
        )
        target = self.root / "out" / "font-product-module.zip"
        module_plan = module_module.plan_module(
            plan, target, None, "Test Author", REPO_ROOT
        )
        self.assertIn(
            "system/product/etc/fonts_customization.xml",
            [entry.path for entry in module_plan.configs],
        )
        product_targets = [
            entry
            for entry in module_plan.targets
            if entry.path.startswith("system/product/fonts/")
        ]
        self.assertEqual(len(product_targets), 3)
        font_list = module_plan.font_list.decode()
        self.assertTrue(all(entry.path in font_list for entry in product_targets))
        output = self.root / "overrides-product-module"
        report = write_overrides(plan, output, force=False, log=_EMPTY_LOG)
        module_module.write_module(
            module_plan, output, report, force=False, log=_EMPTY_LOG
        )
        with zipfile.ZipFile(target) as archive:
            names = set(archive.namelist())
            self.assertIn(
                "system/product/etc/fonts_customization.xml", names
            )
            self.assertIsNone(archive.testzip())
            xml = archive.read(
                "system/product/etc/fonts_customization.xml"
            ).decode("utf-8")
            self.assertIn("font-patch-", xml)
            self.assertIn("Fancy.ttf", xml)
            self.assertIn("GoogleSansClock-Regular.ttf", xml)
            self.assertNotIn("GoogleSans-Regular.ttf", xml)

    def test_offline_profile_without_props_id_fallback(self) -> None:
        work = self.root / "work-fallback"
        work.mkdir()
        source = open_source(
            self.fixture.source,
            None,
            None,
            {"system", "product", "system_ext"},
            work,
            _EMPTY_LOG,
        )
        self.addCleanup(source.close)
        self.assertIsNone(source.build_info)
        plan = make_profile_plan(
            source=source,
            profile=self.profile,
            roles=self.roles,
            scope="main",
            include=[],
            exclude=[],
            theme_fonts=False,
            log=_EMPTY_LOG,
        )
        target = self.root / "out" / "font-module.zip"
        module_plan = module_module.plan_module(
            plan, target, None, "Test Author", REPO_ROOT
        )
        self.assertEqual(module_plan.metadata.id, "fontpatch_test-profile")
        self.assertEqual(module_plan.metadata.name, "Font Patch: test-profile")
        self.assertIn("generated offline", module_plan.metadata.description)
        self.assertIn("未读取到设备属性", module_plan.readme.decode())


if __name__ == "__main__":
    unittest.main()
