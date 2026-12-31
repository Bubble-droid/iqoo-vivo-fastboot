"""Tests for the generic resources overlay format and the added components."""

from __future__ import annotations

import argparse
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TOOL_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = TOOL_DIR.parents[1]
for path in (str(TOOL_DIR), str(REPO_ROOT)):
    if path not in sys.path:
        sys.path.insert(0, path)

from gsi_adapt import cli  # noqa: E402
from gsi_adapt import overlay_resources as resources  # noqa: E402
from gsi_adapt import rro  # noqa: E402
from gsi_adapt.profile import load_profile  # noqa: E402


def component(profile: dict, name: str) -> dict:
    for item in profile["components"]:
        if item["type"] == "overlay" and item["name"] == name:
            return item
    raise AssertionError(f"missing overlay {name!r}")


class OverlayResourcesTest(unittest.TestCase):
    DATA = {
        "values": {"config_showNavigationBar": True, "config_bluetooth_idle_cur_ma": 6},
        "strings": {
            "config_mainBuiltInDisplayCutout": "M -40,0 L -40,116 L 40,116 L 40,0 Z",
            "config_mainBuiltInDisplayCutoutRectApproximation": (
                "@string/config_mainBuiltInDisplayCutout"
            ),
        },
        "dimens": {"status_bar_height": "32dp", "rounded_corner_radius": "81px"},
        "arrays": {
            "config_defaultPinnerServiceFiles": ["/a.oat", "/b.so"],
            "config_ints": [1, 2],
        },
    }

    def test_validate_accepts_valid_sections(self) -> None:
        self.assertEqual(resources.validate(self.DATA), [])

    def test_validate_rejects_bad_sections_and_types(self) -> None:
        cases = [
            {"unknown": {}},
            {"values": {"x": 1.5}},
            {"values": {"x": True}, "strings": {"x": "y"}},
            {"strings": {"x": 1}},
            {"dimens": {"x": "32"}},
            {"arrays": {"x": []}},
            {"arrays": {"x": [True]}},
            {"arrays": {"bad key": ["x"]}},
        ]
        for data in cases:
            with self.subTest(data=data):
                self.assertTrue(resources.validate(data))

    def test_render_values_xml(self) -> None:
        text = resources.render_values_xml(self.DATA)
        self.assertIn(
            '<bool name="config_showNavigationBar">true</bool>', text
        )
        self.assertIn(
            '<integer name="config_bluetooth_idle_cur_ma">6</integer>', text
        )
        self.assertIn(
            '<string name="config_mainBuiltInDisplayCutout">'
            "M -40,0 L -40,116 L 40,116 L 40,0 Z</string>",
            text,
        )
        self.assertIn(
            '<string name="config_mainBuiltInDisplayCutoutRectApproximation">'
            "@string/config_mainBuiltInDisplayCutout</string>",
            text,
        )
        self.assertIn(
            '<dimen name="status_bar_height">32dp</dimen>', text
        )
        self.assertIn(
            '<dimen name="rounded_corner_radius">81px</dimen>', text
        )
        self.assertIn(
            '<array name="config_defaultPinnerServiceFiles">', text
        )
        self.assertIn("<item>/a.oat</item>", text)
        self.assertIn('<integer-array name="config_ints">', text)

    def test_render_escapes_xml_text(self) -> None:
        text = resources.render_values_xml(
            {"strings": {"x": "a<b&c>d"}}
        )
        self.assertIn(
            '<string name="x">a&lt;b&amp;c&gt;d</string>', text
        )

    def test_read_current_normalizes_quotes_and_arrays(self) -> None:
        raw = {
            "config_mainBuiltInDisplayCutout": '""',
            "config_defaultPinnerServiceFiles": "",
            "status_bar_height": "32.000000dp",
            "config_showNavigationBar": "true",
        }
        with mock.patch.object(resources, "read_values", return_value=raw):
            current = resources.read_current(Path("target.apk"), self.DATA)
        self.assertEqual(current["config_mainBuiltInDisplayCutout"], "")
        self.assertEqual(current["config_defaultPinnerServiceFiles"], "")
        self.assertEqual(current["status_bar_height"], "32.000000dp")
        self.assertEqual(current["config_showNavigationBar"], "true")

    def test_diff_uses_normalized_dimensions_and_strings(self) -> None:
        current = {
            "config_showNavigationBar": "false",
            "config_bluetooth_idle_cur_ma": "6",
            "config_mainBuiltInDisplayCutout": "M -40,0 L -40,116 L 40,116 L 40,0 Z",
            "config_mainBuiltInDisplayCutoutRectApproximation": (
                "@string/config_mainBuiltInDisplayCutout"
            ),
            "status_bar_height": "28.000000dp",
            "rounded_corner_radius": "81.000000px",
            "config_defaultPinnerServiceFiles": "/a.oat /b.so",
            "config_ints": "1 2",
        }
        changes = resources.diff(current, self.DATA)
        by_key = {change.key: change for change in changes}
        self.assertEqual(
            sorted(by_key),
            ["config_showNavigationBar", "status_bar_height"],
        )
        self.assertEqual(by_key["status_bar_height"].current, "28.000000dp")
        self.assertEqual(by_key["status_bar_height"].target, "32dp")

    def test_builtin_profile_adds_framework_and_wifi_resources(self) -> None:
        profile, _ = load_profile("pd2172f-a16-crdroid")
        framework = component(profile, "framework")
        self.assertEqual(framework["format"], "resources")
        self.assertIsNone(framework["target_package"])
        self.assertIsNone(framework["target_name"])
        values = framework["data"]["values"]
        self.assertIs(values["config_showNavigationBar"], True)
        self.assertIs(values["config_telephony5gStandalone"], True)
        self.assertEqual(values["config_bluetooth_operating_voltage_mv"], 3700)
        self.assertNotIn("config_dozeAlwaysOnEnabled", values)
        self.assertNotIn("config_useDevInputEventForAudioJack", values)
        self.assertNotIn("config_biometric_sensors", framework["data"].get("arrays", {}))
        pinner = framework["data"]["arrays"]["config_defaultPinnerServiceFiles"]
        self.assertEqual(len(pinner), 6)
        self.assertFalse(any("QPerformance" in path or "UxPerformance" in path for path in pinner))
        self.assertEqual(
            framework["data"]["strings"]["config_mainBuiltInDisplayCutout"],
            "M -40,0 L -40,116 L 40,116 L 40,0 Z",
        )
        self.assertEqual(framework["data"]["dimens"]["status_bar_height"], "32dp")
        self.assertEqual(
            framework["data"]["dimens"]["rounded_corner_radius"], "81px"
        )

        wifi = component(profile, "wifi")
        self.assertEqual(wifi["format"], "resources")
        self.assertEqual(wifi["target_package"], "com.android.wifi.resources")
        self.assertEqual(wifi["target_name"], "WifiCustomization")
        self.assertEqual(wifi["priority"], 500)
        wifi_values = wifi["data"]["values"]
        self.assertEqual(len(wifi_values), 10)
        self.assertIs(wifi_values["config_wifi6ghzSupport"], True)
        self.assertIs(wifi_values["config_wifiSaeH2eSupported"], True)
        self.assertEqual(
            wifi["data"]["strings"]["config_wifi_tcp_buffers"],
            "524288,1048576,2097152,524288,1048576,4194304",
        )
        for missing in (
            "config_vendor_softap_beacon_protection_supported",
            "config_vendor_softap_ocv_supported",
            "config_wifiConnectedFrequencyEnhancementEnabled",
            "config_wifi_framework_enable_quick_connect",
            "config_wifi_partial_scan_results_fetching_period_ms",
        ):
            self.assertNotIn(missing, wifi_values)
            self.assertNotIn(missing, wifi["data"]["strings"])


class OverlayPlanResourcesTest(unittest.TestCase):
    NS = cli.detect_namespace(repo=TOOL_DIR.parents[1])

    def test_framework_and_wifi_plans(self) -> None:
        profile, _ = load_profile("pd2172f-a16-crdroid")
        with tempfile.TemporaryDirectory() as tmp:
            args = argparse.Namespace(
                output=Path(tmp) / "overrides",
                runtime=False,
                framework_res=Path(tmp) / "framework-res.apk",
            )
            with mock.patch.object(
                cli, "read_overlay_resources_current", return_value={}
            ):
                framework = cli._plan_component(
                    component(profile, "framework"), args, self.NS, {}
                )
                wifi = cli._plan_component(
                    component(profile, "wifi"), args, self.NS, {}
                )
        self.assertEqual(
            framework["package"],
            "io.github.bubbledroid.iqoo_vivo_fastboot.overlay.framework.pd2172f",
        )
        self.assertEqual(framework["target_package"], "android")
        self.assertIsNone(framework["target_name"])
        self.assertIn(
            '<string name="config_mainBuiltInDisplayCutout">',
            framework["values_xml"],
        )
        self.assertIn(
            '<array name="config_defaultPinnerServiceFiles">',
            framework["values_xml"],
        )
        self.assertEqual(
            wifi["package"],
            "io.github.bubbledroid.iqoo_vivo_fastboot.overlay.wifi.pd2172f",
        )
        self.assertEqual(wifi["target_package"], "com.android.wifi.resources")
        self.assertEqual(wifi["target_name"], "WifiCustomization")
        self.assertIn(
            '<bool name="config_wifi6ghzSupport">true</bool>',
            wifi["values_xml"],
        )
        self.assertIn(
            '<string name="config_wifi_tcp_buffers">'
            "524288,1048576,2097152,524288,1048576,4194304</string>",
            wifi["values_xml"],
        )

    def test_runtime_keeps_explicit_target_name(self) -> None:
        profile, _ = load_profile("pd2172f-a16-crdroid")
        with tempfile.TemporaryDirectory() as tmp:
            args = argparse.Namespace(
                output=Path(tmp) / "overrides",
                runtime=True,
                framework_res=Path(tmp) / "framework-res.apk",
            )
            with mock.patch.object(
                cli, "read_overlay_resources_current", return_value={}
            ):
                wifi = cli._plan_component(
                    component(profile, "wifi"), args, self.NS, {}
                )
        self.assertEqual(
            wifi["package"],
            "io.github.bubbledroid.iqoo_vivo_fastboot.overlay.wifi.pd2172f.runtime",
        )
        self.assertEqual(wifi["target_name"], "WifiCustomization")


class RroManifestTest(unittest.TestCase):
    def _build_manifest(
        self,
        *,
        static: bool,
        target_package: str = "android",
        target_name: str | None = None,
    ) -> str:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            framework = root / "framework-res.apk"
            framework.write_bytes(b"stub")
            keystore = root / "key.p12"
            keystore.write_bytes(b"key")
            keystore.with_name("key.p12.pass").write_text("pw\n", encoding="utf-8")

            def fake_run(command: list[str]) -> None:
                if command[0] == "apksigner":
                    output = command[command.index("--out") + 1]
                    Path(output).write_bytes(b"apk")

            with mock.patch.object(rro, "require_tools"), mock.patch.object(
                rro, "ensure_keystore", return_value=keystore
            ), mock.patch.object(rro, "_run", side_effect=fake_run):
                workdir = root / "work"
                workdir.mkdir()
                rro.build_rro(
                    "test.overlay",
                    500,
                    framework,
                    workdir,
                    keystore,
                    values_xml="<resources/>",
                    static=static,
                    target_sdk=37,
                    target_package=target_package,
                    target_name=target_name,
                )
            return (workdir / "AndroidManifest.xml").read_text(encoding="utf-8")

    def test_static_wifi_manifest_has_target_package_and_name(self) -> None:
        text = self._build_manifest(
            static=True,
            target_package="com.android.wifi.resources",
            target_name="WifiCustomization",
        )
        self.assertIn('android:targetPackage="com.android.wifi.resources"', text)
        self.assertIn('android:targetName="WifiCustomization"', text)
        self.assertIn('android:isStatic="true"', text)

    def test_runtime_defaults_to_public_target_name(self) -> None:
        text = self._build_manifest(static=False)
        self.assertIn('android:targetPackage="android"', text)
        self.assertIn('android:targetName="public"', text)
        self.assertIn('android:isStatic="false"', text)

    def test_static_framework_manifest_has_no_target_name(self) -> None:
        text = self._build_manifest(static=True)
        self.assertIn('android:targetPackage="android"', text)
        self.assertNotIn("targetName", text)


if __name__ == "__main__":
    unittest.main()
