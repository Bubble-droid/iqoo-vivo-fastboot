"""Tests for static files components and NFC profile additions."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = TOOL_DIR.parents[1]
for path in (str(TOOL_DIR), str(REPO_ROOT)):
    if path not in sys.path:
        sys.path.insert(0, path)

from _fixtures import PROPS  # noqa: E402
from gsi_adapt import cli  # noqa: E402
from gsi_adapt.errors import GsiAdaptError  # noqa: E402
from gsi_adapt.files import plan_component as plan_files_component  # noqa: E402
from gsi_adapt.profile import load_profile  # noqa: E402


def component(profile: dict, kind: str, name: str) -> dict:
    for item in profile.get("components", []):
        if item["type"] == kind and item["name"] == name:
            return item
    raise AssertionError(f"missing {kind} component {name!r}")


class FilesTest(unittest.TestCase):
    COMPONENT = {
        "type": "files",
        "name": "nfc",
        "files": [
            {
                "relative": "system/etc/permissions/android.hardware.nfc.xml",
                "path": "/tmp/android.hardware.nfc.xml",
                "mode": 0o644,
            }
        ],
    }

    def test_plan_copies_files_with_mode(self) -> None:
        result = plan_files_component(self.COMPONENT)
        self.assertEqual(
            result["outputs"],
            [
                {
                    "relative": (
                        "system/etc/permissions/android.hardware.nfc.xml"
                    ),
                    "path": Path("/tmp/android.hardware.nfc.xml"),
                    "text": None,
                    "mode": 0o644,
                }
            ],
        )
        self.assertEqual(
            [change.key for change in result["changes"]],
            ["system/etc/permissions/android.hardware.nfc.xml"],
        )
        self.assertEqual(result["changes"][0].kind, "file")
        self.assertEqual(result["warnings"], [])


class FilesProfileTest(unittest.TestCase):
    def test_profile_resolves_files_component(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "permissions").mkdir()
            source = root / "permissions" / "feature.xml"
            source.write_text("<permissions />\n", encoding="utf-8")
            (root / "profile.json").write_text(
                json.dumps(
                    {
                        "name": "files-ref",
                        "components": [
                            {
                                "type": "files",
                                "name": "nfc",
                                "files": {
                                    "system/etc/permissions/feature.xml": (
                                        "permissions/feature.xml"
                                    )
                                },
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            profile, _ = load_profile(root)
        files = component(profile, "files", "nfc")["files"]
        self.assertEqual(
            files,
            [
                {
                    "relative": "system/etc/permissions/feature.xml",
                    "path": str(source.resolve()),
                    "mode": 0o644,
                }
            ],
        )

    def test_profile_rejects_bad_files_component(self) -> None:
        cases = [
            None,
            {},
            [],
            {"system/etc/permissions/x.xml": "missing.xml"},
            {"system/etc/permissions/x.xml": "../escape.xml"},
            {"../x.xml": "feature.xml"},
            {
                "system/etc/permissions/x.xml": "feature.xml",
                "system/etc/permissions/x.xml/": "feature.xml",
            },
        ]
        for files in cases:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / "feature.xml").write_text(
                    "<permissions />\n", encoding="utf-8"
                )
                (root / "profile.json").write_text(
                    json.dumps(
                        {
                            "name": "bad-files",
                            "components": [
                                {
                                    "type": "files",
                                    "name": "nfc",
                                    "files": files,
                                }
                            ],
                        }
                    ),
                    encoding="utf-8",
                )
                with self.assertRaises(GsiAdaptError, msg=repr(files)):
                    load_profile(root)

    def test_profile_rejects_files_output_conflict(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "props.json").write_text(
                json.dumps({"ro.a": "1"}), encoding="utf-8"
            )
            (root / "feature.xml").write_text(
                "<permissions />\n", encoding="utf-8"
            )
            (root / "profile.json").write_text(
                json.dumps(
                    {
                        "name": "conflict",
                        "components": [
                            {
                                "type": "props",
                                "name": "camera",
                                "source": "props.json",
                                "scripts": {
                                    "product/bin/helper.sh": "feature.xml"
                                },
                            },
                            {
                                "type": "files",
                                "name": "nfc",
                                "files": {
                                    "product/bin/helper.sh": "feature.xml"
                                },
                            },
                        ],
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaises(GsiAdaptError):
                load_profile(root)

    def test_files_domain_builds_without_framework(self) -> None:
        profile, _ = load_profile("pd2172f-a16-crdroid")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            props = root / "props.txt"
            props.write_text(PROPS, encoding="utf-8")
            output = root / "overrides"
            code = cli.main(
                [
                    "build",
                    "--profile",
                    "pd2172f-a16-crdroid",
                    "--device-props",
                    str(props),
                    "--domain",
                    "files",
                    "--output",
                    str(output),
                ]
            )
            self.assertEqual(code, 0)
            for item in component(profile, "files", "nfc")["files"]:
                path = output / item["relative"]
                self.assertTrue(path.is_file(), item["relative"])
                self.assertEqual(path.stat().st_mode & 0o777, 0o644)
                self.assertEqual(
                    path.read_bytes(), Path(item["path"]).read_bytes()
                )
            self.assertFalse((output / "product").exists())


if __name__ == "__main__":
    unittest.main()
