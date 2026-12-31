"""Tests for the standalone GSI adaptation tool (no device needed)."""

from __future__ import annotations

import argparse
import contextlib
import io
import json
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

from gsi_adapt import apk  # noqa: E402
from gsi_adapt import cli  # noqa: E402
from gsi_adapt.errors import GsiAdaptError  # noqa: E402
from gsi_adapt.fod import diff as diff_fod  # noqa: E402
from gsi_adapt.fod import validate as validate_fod  # noqa: E402
from gsi_adapt.apk import plan as plan_apk  # noqa: E402
from gsi_adapt.props import diff as diff_props  # noqa: E402
from gsi_adapt.props import diff_component as diff_props_component  # noqa: E402
from gsi_adapt.props import plan as plan_props  # noqa: E402
from gsi_adapt.props import plan_component as plan_props_component  # noqa: E402
from gsi_adapt.props import render_rc as render_props_rc  # noqa: E402
from gsi_adapt.patch import write_bytes, write_overrides  # noqa: E402
from gsi_adapt.power import (  # noqa: E402
    PowerProfile,
    apply,
    parse_aapt2_xmltree,
    render_xml,
)
from gsi_adapt.probe import (  # noqa: E402
    battery_report,
    diff_power_profile,
    parse_uevent,
)
from gsi_adapt.display import (  # noqa: E402
    diff as diff_display,
    render_values_xml,
    validate as validate_display,
)
from gsi_adapt.resources import parse_aapt2_resources  # noqa: E402
from gsi_adapt.profile import (  # noqa: E402
    check_device,
    check_gsi,
    list_profiles,
    load_profile,
    parse_props,
)

XMLTREE = """\
E: device (line=20)
  A: name="Android" (Raw: "Android")
    E: item (line=30)
      A: name="screen.on.display0" (Raw: "screen.on.display0")
        T: '0.1'
    E: array (line=40)
      A: name="radio.on" (Raw: "radio.on")
        E: value (line=41)
            T: '0.2'
        E: value (line=42)
            T: '0.1'
    E: item (line=50)
      A: name="battery.capacity" (Raw: "battery.capacity")
        T: '1000'
    E: modem (line=60)
        E: sleep (line=61)
            T: '0'
        E: active (line=62)
          A: rat="DEFAULT" (Raw: "DEFAULT")
            E: receive (line=63)
                T: '0'
            E: transmit (line=64)
              A: level=0
                T: '0'
    E: item (line=70)
      A: name="gps.on" (Raw: "gps.on")
        T: '0.1'
"""

from _fixtures import PROPS  # noqa: E402


class PowerProfileTest(unittest.TestCase):
    def test_parse_items_and_arrays(self) -> None:
        profile = parse_aapt2_xmltree(XMLTREE)
        self.assertEqual(profile.values["battery.capacity"], 1000)
        self.assertEqual(profile.values["screen.on.display0"], 0.1)
        self.assertEqual(profile.values["gps.on"], 0.1)
        self.assertEqual(profile.arrays["radio.on"], [0.2, 0.1])
        self.assertNotIn("Android", profile.values)

    def test_modem_values_do_not_leak_into_arrays(self) -> None:
        profile = parse_aapt2_xmltree(XMLTREE)
        self.assertEqual(profile.arrays["radio.on"], [0.2, 0.1])
        self.assertNotIn("wifi.batchedscan", profile.arrays)

    def test_apply_overrides_arrays_and_remove(self) -> None:
        base = parse_aapt2_xmltree(XMLTREE)
        merged = apply(
            base,
            values={"battery.capacity": 4700},
            arrays={"radio.on": [5, 4.5]},
            remove=["gps.on"],
        )
        self.assertEqual(merged.values["battery.capacity"], 4700)
        self.assertEqual(merged.arrays["radio.on"], [5, 4.5])
        self.assertNotIn("gps.on", merged.values)
        # The base object is not modified.
        self.assertEqual(base.values["battery.capacity"], 1000)

    def test_apply_rejects_unsafe_keys(self) -> None:
        base = PowerProfile()
        with self.assertRaises(GsiAdaptError):
            apply(base, values={"bad key": 1}, arrays={}, remove=[])

    def test_apply_rejects_empty_array(self) -> None:
        with self.assertRaises(GsiAdaptError):
            apply(PowerProfile(), values={}, arrays={"radio.on": []}, remove=[])

    def test_render_xml_round_trip(self) -> None:
        profile = PowerProfile(
            values={"battery.capacity": 4700, "wifi.on": 4.7},
            arrays={"radio.on": [5, 4.5]},
        )
        text = render_xml(profile)
        self.assertIn('<item name="battery.capacity">4700</item>', text)
        self.assertIn('<item name="wifi.on">4.7</item>', text)
        self.assertIn('<array name="radio.on">', text)
        self.assertIn("<value>4.5</value>", text)

    def test_diff_lists_only_changed_keys(self) -> None:
        base = parse_aapt2_xmltree(XMLTREE)
        changes = diff_power_profile(
            base,
            values={"battery.capacity": 4700, "gps.on": 0.1},
            arrays={},
            remove=["screen.on.display0"],
        )
        by_key = {change.key: change for change in changes}
        self.assertEqual(sorted(by_key), ["battery.capacity", "screen.on.display0"])
        self.assertEqual(by_key["battery.capacity"].target, "4700")
        self.assertEqual(by_key["screen.on.display0"].target, "(removed)")


class ResourcesTest(unittest.TestCase):
    DUMP = """\
    resource 0x010e0140 integer/config_screenBrightnessSettingMinimum
      () 10
    resource 0x0107001b array/config_autoBrightnessLcdBacklightValues
      () (array) size=3
        [30, 40, 50]
    resource 0x0107001d array/config_autoBrightnessLevels
      () (array) size=0
        []
    resource 0x0111003f bool/config_automatic_brightness_available
      () false
"""

    def test_reads_scalars_arrays_and_empty_arrays(self) -> None:
        values = parse_aapt2_resources(
            self.DUMP,
            {
                "config_screenBrightnessSettingMinimum",
                "config_autoBrightnessLcdBacklightValues",
                "config_autoBrightnessLevels",
                "config_automatic_brightness_available",
            },
        )
        self.assertEqual(values["config_screenBrightnessSettingMinimum"], "10")
        self.assertEqual(values["config_autoBrightnessLcdBacklightValues"], "30 40 50")
        self.assertEqual(values["config_autoBrightnessLevels"], "")
        self.assertEqual(values["config_automatic_brightness_available"], "false")

    def test_ignores_unrequested_resources(self) -> None:
        values = parse_aapt2_resources(
            self.DUMP, {"config_autoBrightnessLevels"}
        )
        self.assertEqual(set(values), {"config_autoBrightnessLevels"})


DISPLAY_CURRENT = {
    "config_screenBrightnessSettingMinimum": "10",
    "config_screenBrightnessSettingMinimumFloat": "-2",
    "config_screenBrightnessSettingMaximum": "255",
    "config_screenBrightnessSettingMaximumFloat": "-2",
    "config_screenBrightnessDozeFloat": "0.000000e+00",
}

FOD_CURRENT = {
    "config_udfps_sensor_props": "",
    "config_screen_off_udfps_default_on": "false",
    "config_screen_off_udfps_enabled": "false",
}

DISPLAY_VALUES = {"config_automatic_brightness_available": True}
DISPLAY_ARRAYS = {
    "config_autoBrightnessLevels": [16, 32, 50],
    "config_autoBrightnessLcdBacklightValues": [30, 40, 80, 255],
    "config_screenBrightnessBacklight": [10, 255],
    "config_screenBrightnessNits": [2.0, 800.0],
}
DISPLAY_DIMENS = {"config_screenBrightnessDozeFloat": 0.062992}


class DisplayTest(unittest.TestCase):
    def test_render_values_xml_types(self) -> None:
        text = render_values_xml(DISPLAY_VALUES, DISPLAY_ARRAYS)
        self.assertIn(
            '<bool name="config_automatic_brightness_available">true</bool>', text
        )
        self.assertIn('<integer-array name="config_autoBrightnessLevels">', text)
        self.assertIn('<array name="config_screenBrightnessNits">', text)
        self.assertIn("<item>2.0</item>", text)

    def test_diff_reports_only_changed_resources(self) -> None:
        current = dict(DISPLAY_CURRENT)
        current["config_automatic_brightness_available"] = "true"
        changes = diff_display(current, DISPLAY_VALUES, DISPLAY_ARRAYS)
        by_key = {change.key: change for change in changes}
        self.assertNotIn("config_automatic_brightness_available", by_key)
        self.assertEqual(
            by_key["config_screenBrightnessBacklight"].target, "10 255"
        )

    def test_validate_accepts_consistent_floor(self) -> None:
        self.assertEqual(
            validate_display(DISPLAY_VALUES, DISPLAY_ARRAYS, DISPLAY_CURRENT), []
        )

    def test_validate_rejects_floor_above_framework_minimum(self) -> None:
        arrays = dict(DISPLAY_ARRAYS)
        arrays["config_screenBrightnessBacklight"] = [11, 255]
        problems = validate_display(DISPLAY_VALUES, arrays, DISPLAY_CURRENT)
        self.assertTrue(any("above the framework minimum" in p for p in problems))

    def test_validate_rejects_auto_brightness_length_mismatch(self) -> None:
        arrays = dict(DISPLAY_ARRAYS)
        arrays["config_autoBrightnessLcdBacklightValues"] = [30, 40, 255]
        problems = validate_display(DISPLAY_VALUES, arrays, DISPLAY_CURRENT)
        self.assertTrue(any("one more entry" in p for p in problems))

    def test_render_values_xml_integer(self) -> None:
        text = render_values_xml({"config_brightness_ramp_rate_slow": 150}, {})
        self.assertIn('<integer name="config_brightness_ramp_rate_slow">150</integer>', text)

    def test_render_values_xml_fraction(self) -> None:
        text = render_values_xml(
            {}, {}, {"config_autoBrightnessAdjustmentMaxGamma": "100%"}
        )
        self.assertIn(
            '<fraction name="config_autoBrightnessAdjustmentMaxGamma">100%</fraction>',
            text,
        )

    def test_render_values_xml_rejects_bad_fraction(self) -> None:
        with self.assertRaises(GsiAdaptError):
            render_values_xml({}, {}, {"config_autoBrightnessAdjustmentMaxGamma": "1/2"})

    def test_diff_reports_fraction(self) -> None:
        changes = diff_display(
            DISPLAY_CURRENT,
            DISPLAY_VALUES,
            DISPLAY_ARRAYS,
            {"config_autoBrightnessAdjustmentMaxGamma": "100%"},
        )
        by_key = {change.key: change for change in changes}
        self.assertEqual(
            by_key["config_autoBrightnessAdjustmentMaxGamma"].target, "100%"
        )

    def test_render_values_xml_dimen(self) -> None:
        text = render_values_xml({}, {}, {}, DISPLAY_DIMENS)
        self.assertIn(
            '<dimen name="config_screenBrightnessDozeFloat">0.062992</dimen>',
            text,
        )

    def test_render_values_xml_rejects_bad_dimen(self) -> None:
        for value in (True, "0.062992", float("nan"), float("inf")):
            with self.subTest(value=value), self.assertRaises(GsiAdaptError):
                render_values_xml(
                    {}, {}, {}, {"config_screenBrightnessDozeFloat": value}
                )

    def test_diff_reports_dimen_and_skips_equal_number(self) -> None:
        changes = diff_display(
            DISPLAY_CURRENT, DISPLAY_VALUES, DISPLAY_ARRAYS, {}, DISPLAY_DIMENS
        )
        by_key = {change.key: change for change in changes}
        self.assertEqual(
            by_key["config_screenBrightnessDozeFloat"].kind, "dimen"
        )
        self.assertEqual(
            by_key["config_screenBrightnessDozeFloat"].current,
            "0.000000e+00",
        )
        self.assertEqual(
            by_key["config_screenBrightnessDozeFloat"].target, "0.062992"
        )
        current = dict(DISPLAY_CURRENT)
        current["config_screenBrightnessDozeFloat"] = "0.0629920"
        changes = diff_display(
            current, {}, {}, {}, DISPLAY_DIMENS
        )
        self.assertEqual(changes, [])

    def test_validate_dimens(self) -> None:
        self.assertEqual(
            validate_display(
                {}, {}, DISPLAY_CURRENT, {}, DISPLAY_DIMENS
            ),
            [],
        )
        problems = validate_display(
            {}, {}, DISPLAY_CURRENT, {}, {"config_screenBrightnessDozeFloat": 1.5}
        )
        self.assertTrue(any("between 0.0 and 1.0" in p for p in problems))
        problems = validate_display(
            {},
            {},
            DISPLAY_CURRENT,
            {},
            {"config_screenBrightnessDozeFloat": "0.5"},
        )
        self.assertTrue(any("must be a number" in p for p in problems))
        problems = validate_display(
            {"config_screenBrightnessDozeFloat": 0.5},
            {},
            DISPLAY_CURRENT,
            {},
            DISPLAY_DIMENS,
        )
        self.assertTrue(any("more than one display section" in p for p in problems))

    def test_validate_uses_overridden_minimum(self) -> None:
        values = dict(DISPLAY_VALUES)
        values["config_screenBrightnessSettingMinimum"] = 4
        arrays = dict(DISPLAY_ARRAYS)
        arrays["config_screenBrightnessBacklight"] = [4, 255]
        self.assertEqual(
            validate_display(values, arrays, DISPLAY_CURRENT), []
        )
        arrays["config_screenBrightnessBacklight"] = [5, 255]
        problems = validate_display(values, arrays, DISPLAY_CURRENT)
        self.assertTrue(any("above the framework minimum" in p for p in problems))


class FodTest(unittest.TestCase):
    def test_diff_reports_geometry(self) -> None:
        changes = diff_fod(
            FOD_CURRENT, {}, {"config_udfps_sensor_props": [720, 2500, 127]}
        )
        self.assertEqual(len(changes), 1)
        self.assertEqual(changes[0].target, "720 2500 127")
        self.assertEqual(changes[0].kind, "array")

    def test_diff_reports_value_changes(self) -> None:
        values = {
            "config_screen_off_udfps_enabled": True,
            "config_screen_off_udfps_default_on": True,
        }
        changes = diff_fod(FOD_CURRENT, values, {})
        by_key = {change.key: change for change in changes}
        self.assertEqual(
            set(by_key),
            {"config_screen_off_udfps_enabled", "config_screen_off_udfps_default_on"},
        )
        self.assertEqual(by_key["config_screen_off_udfps_enabled"].kind, "item")
        self.assertEqual(by_key["config_screen_off_udfps_enabled"].target, "true")
        self.assertEqual(by_key["config_screen_off_udfps_enabled"].current, "false")

    def test_validate_accepts_triplet(self) -> None:
        self.assertEqual(
            validate_fod({}, {"config_udfps_sensor_props": [720, 2500, 127]}), []
        )

    def test_validate_accepts_bool_values(self) -> None:
        values = {
            "config_screen_off_udfps_enabled": True,
            "config_screen_off_udfps_default_on": False,
        }
        self.assertEqual(
            validate_fod(
                values, {"config_udfps_sensor_props": [720, 2500, 127]}
            ),
            [],
        )

    def test_validate_rejects_non_bool_screen_off_flag(self) -> None:
        problems = validate_fod({"config_screen_off_udfps_enabled": 1}, {})
        self.assertTrue(any("must be a boolean" in item for item in problems))

    def test_validate_rejects_unsupported_value_type(self) -> None:
        problems = validate_fod({"config_screen_off_udfps_default_on": 0}, {})
        self.assertTrue(any("must be a boolean" in item for item in problems))
        problems = validate_fod({"config_other_flag": "true"}, {})
        self.assertTrue(any("boolean or an integer" in item for item in problems))

    def test_validate_rejects_unsafe_and_duplicate_keys(self) -> None:
        problems = validate_fod({"bad key": True}, {})
        self.assertTrue(any("unsafe fod resource name" in item for item in problems))
        problems = validate_fod(
            {"config_udfps_sensor_props": True},
            {"config_udfps_sensor_props": [720, 2500, 127]},
        )
        self.assertTrue(any("both values and arrays" in item for item in problems))

    def test_validate_rejects_wrong_length(self) -> None:
        problems = validate_fod({}, {"config_udfps_sensor_props": [720, 2500]})
        self.assertTrue(any("exactly 3" in item for item in problems))

    def test_validate_rejects_non_positive_radius(self) -> None:
        problems = validate_fod({}, {"config_udfps_sensor_props": [720, 2500, 0]})
        self.assertTrue(any("radius must be positive" in item for item in problems))


def component(profile: dict, kind: str, name: str) -> dict:
    for item in profile.get("components", []):
        if item["type"] == kind and item["name"] == name:
            return item
    raise AssertionError(f"missing {kind} component {name!r}")


class ProfileTest(unittest.TestCase):
    def test_builtin_profile_is_listed(self) -> None:
        self.assertIn("pd2172f-a16-crdroid", list_profiles())

    def test_load_builtin_profile(self) -> None:
        profile, directory = load_profile("pd2172f-a16-crdroid")
        self.assertEqual(profile["name"], "pd2172f-a16-crdroid")
        self.assertTrue((directory / "profile.json").is_file())
        power = component(profile, "overlay", "power")
        self.assertIn("battery.capacity", power["data"]["values"])

    def test_builtin_profile_has_shared_priority(self) -> None:
        profile, _ = load_profile("pd2172f-a16-crdroid")
        overlays = [
            item for item in profile["components"] if item["type"] == "overlay"
        ]
        self.assertEqual(
            [item["name"] for item in overlays],
            ["power", "display", "fod", "framework", "wifi"],
        )
        for item in overlays:
            self.assertEqual(item["priority"], 500)
            self.assertIsNone(item["package"])
            expected_format = (
                "resources"
                if item["name"] in ("framework", "wifi")
                else item["name"]
            )
            self.assertEqual(item["format"], expected_format)
        wifi = component(profile, "overlay", "wifi")
        self.assertEqual(wifi["target_package"], "com.android.wifi.resources")
        self.assertEqual(wifi["target_name"], "WifiCustomization")

    def test_builtin_profile_uses_typed_components(self) -> None:
        profile, directory = load_profile("pd2172f-a16-crdroid")
        raw = json.loads(
            (directory / "profile.json").read_text(encoding="utf-8")
        )
        self.assertIn("components", raw)
        for key in ("overlay", "power_profile", "display", "fod", "ims", "props", "static"):
            self.assertNotIn(key, raw)
        self.assertEqual(
            [(item["type"], item["name"]) for item in raw["components"]],
            [
                ("overlay", "power"),
                ("overlay", "display"),
                ("overlay", "fod"),
                ("overlay", "framework"),
                ("overlay", "wifi"),
                ("props", "ims"),
                ("props", "camera"),
                ("props", "blur"),
                ("props", "stock"),
                ("props", "nfc"),
                ("files", "nfc"),
                ("apk", "ims"),
            ],
        )
        for item in raw["components"]:
            if item["type"] != "files":
                self.assertIn("source", item)
            self.assertNotIn("init_rc", item)
        self.assertEqual(
            component(profile, "overlay", "power")["source"], "overlay/power.json"
        )
        for relative in (
            "overlay/power.json",
            "overlay/display.json",
            "overlay/fod.json",
            "overlay/framework.json",
            "overlay/wifi.json",
            "props/ims.json",
            "props/camera.json",
            "props/blur.json",
            "props/stock.json",
            "props/nfc.json",
            "scripts/nfc-unfreeze.sh",
            "configs/libnfc-nxp.conf",
            "permissions/android.hardware.nfc.xml",
            "permissions/android.hardware.nfc.hce.xml",
            "permissions/android.hardware.nfc.hcef.xml",
            "permissions/android.hardware.nfc.ese.xml",
            "permissions/android.hardware.nfc.uicc.xml",
            "permissions/android.software.nfc.beam.xml",
            "permissions/com.nxp.mifare.xml",
        ):
            self.assertTrue((directory / relative).is_file(), relative)
        nfc_files = component(profile, "files", "nfc")["files"]
        self.assertEqual(len(nfc_files), 8)
        self.assertIn(
            {
                "relative": "system/etc/permissions/android.hardware.nfc.xml",
                "path": str(
                    (
                        directory
                        / "permissions"
                        / "android.hardware.nfc.xml"
                    ).resolve()
                ),
                "mode": 0o644,
            },
            nfc_files,
        )
        self.assertIn(
            {
                "relative": "vendor/etc/libnfc-nxp.conf",
                "path": str(
                    (directory / "configs" / "libnfc-nxp.conf").resolve()
                ),
                "mode": 0o644,
            },
            nfc_files,
        )
        vendor_conf = (
            directory / "configs" / "libnfc-nxp.conf"
        ).read_text(encoding="utf-8")
        self.assertIn("MIFARE_READER_ENABLE=0x00\n", vendor_conf)
        self.assertFalse((directory / "overlay" / "power_profile.json").exists())
        self.assertFalse((directory / "ims").exists())
        self.assertIn("battery.capacity", component(profile, "overlay", "power")["data"]["values"])
        self.assertEqual(
            component(profile, "props", "camera")["properties"]["ro.vivo.os.version"],
            "6.0",
        )
        self.assertEqual(
            component(profile, "props", "blur")["properties"],
            {"persist.sys.phh.sf.background_blur": "disabled"},
        )
        ims_apk = component(profile, "apk", "ims")
        self.assertEqual(
            ims_apk["source"], "build/input/gsi-adapt/org.codeaurora.ims.apk"
        )
        self.assertEqual(ims_apk["target"], "product/app")

    def test_flat_profile_still_loads(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "profile.json"
            p.write_text(
                json.dumps(
                    {
                        "name": "legacy-a15",
                        "power_profile": {"values": {"battery.capacity": 4000}},
                        "ims": {"properties": {"persist.dbg.volta_avail_ovr": "1"}},
                    }
                ),
                encoding="utf-8",
            )
            legacy, _ = load_profile(str(Path(tmp)))
        self.assertEqual(
            component(legacy, "overlay", "power")["data"]["values"]["battery.capacity"],
            4000,
        )
        self.assertEqual(
            component(legacy, "props", "ims")["properties"]["persist.dbg.volta_avail_ovr"],
            "1",
        )
        self.assertEqual(component(legacy, "apk", "ims")["target"], "product/app")

    def test_legacy_grouped_profile_still_loads(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "props").mkdir()
            (root / "props" / "camera.json").write_text(
                json.dumps({"ro.a": "1"}), encoding="utf-8"
            )
            (root / "profile.json").write_text(
                json.dumps(
                    {
                        "name": "legacy-grouped",
                        "overlay": {
                            "priority": 500,
                            "resources": {
                                "fod": {
                                    "arrays": {
                                        "config_udfps_sensor_props": [1, 2, 3]
                                    }
                                }
                            },
                        },
                        "static": {
                            "props": {
                                "init_rc": "product/etc/init/gsi-adapt-props.rc",
                                "properties": {
                                    "camera": {"path": "props/camera.json"}
                                },
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )
            legacy, _ = load_profile(root)
        self.assertEqual(
            component(legacy, "overlay", "fod")["data"]["arrays"][
                "config_udfps_sensor_props"
            ],
            [1, 2, 3],
        )
        legacy_props = component(legacy, "props", "props")
        self.assertEqual(legacy_props["properties"], {"ro.a": "1"})
        self.assertEqual(
            legacy_props["init_rc"], "product/etc/init/gsi-adapt-props.rc"
        )

    def test_legacy_categorized_props_still_loads(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "props").mkdir()
            (root / "overlay").mkdir()
            (root / "overlay" / "power.json").write_text(
                json.dumps({"values": {"battery.capacity": 4700}}),
                encoding="utf-8",
            )
            (root / "props" / "camera.json").write_text(
                json.dumps({"ro.camera": "1"}), encoding="utf-8"
            )
            (root / "props" / "stock.json").write_text(
                json.dumps({"ro.stock": "2"}), encoding="utf-8"
            )
            (root / "profile.json").write_text(
                json.dumps(
                    {
                        "name": "legacy-categorized",
                        "overlay": {"priority": 500},
                        "power_profile": {"path": "overlay/power.json"},
                        "props": {
                            "camera": {
                                "properties": {"path": "props/camera.json"},
                                "restore": {"ro.camera": ["0"]},
                            },
                            "stock": {
                                "properties": {"path": "props/stock.json"}
                            },
                        },
                    }
                ),
                encoding="utf-8",
            )
            legacy, _ = load_profile(root)
        self.assertEqual(
            component(legacy, "overlay", "power")["priority"], 500
        )
        camera = component(legacy, "props", "camera")
        stock = component(legacy, "props", "stock")
        self.assertEqual(camera["properties"], {"ro.camera": "1"})
        self.assertEqual(camera["restore"], {"ro.camera": ["0"]})
        self.assertEqual(stock["properties"], {"ro.stock": "2"})
        self.assertEqual(
            camera["init_rc"], "product/etc/init/gsi-adapt-camera.rc"
        )
        self.assertEqual(
            stock["init_rc"], "product/etc/init/gsi-adapt-stock.rc"
        )

    def test_builtin_profile_references_property_files(self) -> None:
        profile, directory = load_profile("pd2172f-a16-crdroid")
        raw = json.loads(
            (directory / "profile.json").read_text(encoding="utf-8")
        )
        sources = {
            item["name"]: item["source"]
            for item in raw["components"]
            if item["type"] == "props"
        }
        self.assertEqual(
            sources,
            {
                "ims": "props/ims.json",
                "camera": "props/camera.json",
                "blur": "props/blur.json",
                "stock": "props/stock.json",
                "nfc": "props/nfc.json",
            },
        )
        self.assertEqual(
            len(component(profile, "props", "ims")["properties"]), 12
        )
        self.assertEqual(
            len(component(profile, "props", "camera")["properties"]), 33
        )
        self.assertEqual(
            len(component(profile, "props", "blur")["properties"]), 1
        )
        self.assertEqual(
            len(component(profile, "props", "stock")["properties"]), 292
        )
        self.assertEqual(
            len(component(profile, "props", "nfc")["properties"]), 12
        )

    def test_profile_resolves_relative_property_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "props").mkdir()
            (root / "props" / "camera.json").write_text(
                json.dumps({"ro.a": "1"}), encoding="utf-8"
            )
            (root / "profile.json").write_text(
                json.dumps(
                    {
                        "name": "path-ref",
                        "components": [
                            {
                                "type": "props",
                                "name": "camera",
                                "source": "props/camera.json",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            profile, _ = load_profile(root)
        self.assertEqual(
            component(profile, "props", "camera")["properties"], {"ro.a": "1"}
        )

    def test_profile_resolves_props_scripts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "props").mkdir()
            (root / "scripts").mkdir()
            (root / "props" / "camera.json").write_text(
                json.dumps({"ro.a": "1"}), encoding="utf-8"
            )
            helper = root / "scripts" / "helper.sh"
            helper.write_text("#!/system/bin/sh\n", encoding="utf-8")
            (root / "profile.json").write_text(
                json.dumps(
                    {
                        "name": "script-ref",
                        "components": [
                            {
                                "type": "props",
                                "name": "camera",
                                "source": "props/camera.json",
                                "scripts": {
                                    "product/bin/helper.sh": "scripts/helper.sh"
                                },
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            profile, _ = load_profile(root)
        scripts = component(profile, "props", "camera")["scripts"]
        self.assertEqual(
            scripts,
            [
                {
                    "relative": "product/bin/helper.sh",
                    "path": str(helper.resolve()),
                    "mode": 0o755,
                }
            ],
        )

    def test_profile_rejects_bad_props_scripts(self) -> None:
        cases = [
            "x.sh",
            {},
            [],
            {"product/bin/x.sh": "missing.sh"},
            {"product/bin/x.sh": "../escape.sh"},
            {"product/bin/x.sh": "/etc/passwd"},
            {"../x.sh": "helper.sh"},
            {"product/etc/init/gsi-adapt-camera.rc": "helper.sh"},
        ]
        for scripts in cases:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / "props").mkdir()
                (root / "props" / "camera.json").write_text(
                    json.dumps({"ro.a": "1"}), encoding="utf-8"
                )
                (root / "helper.sh").write_text(
                    "#!/system/bin/sh\n", encoding="utf-8"
                )
                (root / "profile.json").write_text(
                    json.dumps(
                        {
                            "name": "bad-script",
                            "components": [
                                {
                                    "type": "props",
                                    "name": "camera",
                                    "source": "props/camera.json",
                                    "scripts": scripts,
                                }
                            ],
                        }
                    ),
                    encoding="utf-8",
                )
                with self.assertRaises(GsiAdaptError, msg=repr(scripts)):
                    load_profile(root)

    def test_profile_resolves_resource_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "overlay").mkdir()
            (root / "overlay" / "fod.json").write_text(
                json.dumps(
                    {"arrays": {"config_udfps_sensor_props": [1, 2, 3]}}
                ),
                encoding="utf-8",
            )
            (root / "profile.json").write_text(
                json.dumps(
                    {
                        "name": "resource-ref",
                        "components": [
                            {
                                "type": "overlay",
                                "name": "fod",
                                "format": "fod",
                                "source": "overlay/fod.json",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            profile, _ = load_profile(root)
        self.assertEqual(
            component(profile, "overlay", "fod")["data"]["arrays"][
                "config_udfps_sensor_props"
            ],
            [1, 2, 3],
        )

    def test_profile_rejects_bad_property_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cases = [
                "props/missing.json",
                "../outside.json",
                "/etc/passwd",
            ]
            for index, source in enumerate(cases):
                case = root / f"case{index}"
                case.mkdir()
                (case / "profile.json").write_text(
                    json.dumps(
                        {
                            "name": "bad-path",
                            "components": [
                                {
                                    "type": "props",
                                    "name": "camera",
                                    "source": source,
                                }
                            ],
                        }
                    ),
                    encoding="utf-8",
                )
                with self.assertRaises(GsiAdaptError, msg=repr(source)):
                    load_profile(case)

    def test_profile_rejects_bad_resource_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cases = [
                "overlay/missing.json",
                "../outside.json",
                "/etc/passwd",
            ]
            for index, source in enumerate(cases):
                case = root / f"case{index}"
                case.mkdir()
                (case / "profile.json").write_text(
                    json.dumps(
                        {
                            "name": "bad-path",
                            "components": [
                                {
                                    "type": "overlay",
                                    "name": "fod",
                                    "format": "fod",
                                    "source": source,
                                }
                            ],
                        }
                    ),
                    encoding="utf-8",
                )
                with self.assertRaises(GsiAdaptError, msg=repr(source)):
                    load_profile(case)

    def test_profile_rejects_bad_components(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "props.json").write_text(
                json.dumps({"ro.a": "1"}), encoding="utf-8"
            )
            bad_components = [
                [{"type": "unknown", "name": "x"}],
                [
                    {"type": "props", "name": "a", "source": "props.json"},
                    {"type": "props", "name": "a", "source": "props.json"},
                ],
                [{"type": "apk", "name": "ims", "source": "x.apk"}],
                [
                    {
                        "type": "apk",
                        "name": "ims",
                        "source": "x.apk",
                        "target": "../outside",
                    }
                ],
                [{"type": "props", "name": "bad name", "source": "props.json"}],
                [
                    {"type": "props", "name": "a", "source": "props.json"},
                    {"type": "props", "name": "b", "source": "props.json"},
                ],
            ]
            for index, components in enumerate(bad_components):
                case = root / f"case{index}"
                case.mkdir()
                (case / "props.json").write_text(
                    json.dumps({"ro.a": "1"}), encoding="utf-8"
                )
                (case / "profile.json").write_text(
                    json.dumps({"name": "bad", "components": components}),
                    encoding="utf-8",
                )
                with self.assertRaises(GsiAdaptError, msg=repr(components)):
                    load_profile(case)

    def test_builtin_display_profile_floor(self) -> None:
        profile, _ = load_profile("pd2172f-a16-crdroid")
        display = component(profile, "overlay", "display")["data"]
        minimum = display["values"]["config_screenBrightnessSettingMinimum"]
        mapping = display["arrays"]["config_screenBrightnessBacklight"]
        self.assertGreaterEqual(minimum, 1)
        self.assertEqual(mapping[0], minimum)
        self.assertEqual(mapping[-1], 255)
        self.assertEqual(
            display["fractions"]["config_autoBrightnessAdjustmentMaxGamma"], "100%"
        )
        self.assertEqual(display["values"]["config_autoBrightnessShortTermModelTimeout"], 0)
        self.assertIs(display["values"]["config_dozeAlwaysOnDisplayAvailable"], True)
        self.assertAlmostEqual(
            display["dimens"]["config_screenBrightnessDozeFloat"],
            (17 - 1) / 254.0,
            places=6,
        )

    def test_parse_props_accepts_both_formats(self) -> None:
        props = parse_props("[ro.a]: [1]\nro.b=2\n\n")
        self.assertEqual(props, {"ro.a": "1", "ro.b": "2"})

    def test_profile_matches_this_device(self) -> None:
        profile, _ = load_profile("pd2172f-a16-crdroid")
        props = parse_props(PROPS)
        self.assertEqual(check_device(profile, props), ([], []))
        self.assertEqual(check_gsi(profile, props), ([], []))

    def test_profile_rejects_other_device(self) -> None:
        profile, _ = load_profile("pd2172f-a16-crdroid")
        props = parse_props(PROPS)
        props["ro.vendor.build.fingerprint"] = "google/oriole/oriole:16/1/2:user/release-keys"
        props["ro.board.platform"] = "gs101"
        warnings, errors = check_device(profile, props)
        self.assertEqual(warnings, [])
        self.assertEqual(len(errors), 2)

    def test_profile_has_categorized_properties(self) -> None:
        profile, directory = load_profile("pd2172f-a16-crdroid")
        props = {
            item["name"]: item
            for item in profile["components"]
            if item["type"] == "props"
        }
        self.assertEqual(set(props), {"ims", "camera", "blur", "stock", "nfc"})
        camera = props["camera"]["properties"]
        stock = props["stock"]["properties"]
        nfc = props["nfc"]["properties"]
        self.assertEqual(len(camera), 33)
        self.assertEqual(len(stock), 292)
        self.assertEqual(len(nfc), 12)
        self.assertEqual(
            camera,
            {
                "persist.sys.phh.include_all_cameras": "true",
                "ro.product.country.region": "IN",
                "ro.product.customize.bbk": "IN",
                "ro.product.customize.comercial": "BMW",
                "ro.product.model.bbk": "PD2172F_EX",
                "ro.vivo.board.version": "MA",
                "ro.vivo.camera.watermark": "iQOO 9 Pro",
                "ro.vivo.device.type": "phone",
                "ro.vivo.hardware.version": "PD2172F_EXMA",
                "ro.vivo.net.entry": "no",
                "ro.vivo.oem.name": "PD2172F_EX_IN_NULL_BMW",
                "ro.vivo.os.name": "vos",
                "ro.vivo.os.version": "6.0",
                "ro.vivo.product.model": "PD2172F_EX",
                "ro.vivo.product.overseas": "yes",
                "ro.vivo.product.platform": "SM8450",
                "ro.vivo.product.release.name": "iQOO 9 Pro",
                "ro.vivo.product.series": "IQOO",
                "ro.vivo.product.solution": "QCOM",
                "ro.vivo.system.hardware.version": "PD2172F_EXMA",
                "ro.vivo.system.product.model": "PD2172F_EX",
                "ro.vivo.system.product.version": "PD2172F_EX_A_15.3.19.0.W30",
                "ro.vivo.system.region.version": "W30",
                "persist.camera.privapp.list": (
                    "org.codeaurora.snapcam,com.android.camera,"
                    "org.lineageos.aperture"
                ),
                "persist.vendor.camera.privapp.list": (
                    "org.codeaurora.snapcam,com.android.camera,"
                    "org.lineageos.aperture"
                ),
                "persist.vendor.camera.vivop3.support": "1",
                "persist.vendor.engcam.dumpenable": "false",
                "ro.vivo.camera.livephoto.support": "1",
                "ro.vivo.camera.support_third_app_beauty": "1",
                "ro.vivo.ozo_camera_enable": "true",
                "vendor.camera.aux.packagelist": (
                    "org.codeaurora.snapcam,com.android.camera,"
                    "org.lineageos.aperture,com.vivo.bsptest"
                ),
                "vendor.camera.fullsize.extrapackagelist": (
                    "com.finalwire.aida64,org.lineageos.aperture,"
                    "org.codeaurora.snapcam,com.android.camera"
                ),
                "vendor.camera.fullsize.packagelist": (
                    "com.antutu.ABenchMark,org.lineageos.aperture,"
                    "org.codeaurora.snapcam,com.android.camera"
                ),
            },
        )
        self.assertEqual(stock["persist.debug.wfd.enable"], "1")
        self.assertEqual(stock["persist.vendor.data.mode"], "concurrent")
        self.assertEqual(stock["ro.telephony.default_network"], "33,33")
        self.assertEqual(stock["ro.vivo.os.build.display.id"], "Funtouch OS 15")
        self.assertEqual(stock["ro.build.oem.projects"], "PD2172F_EX PD2172BF_EX")
        self.assertEqual(stock["persist.operator.sv.number"], "80")
        self.assertEqual(stock["persist.vivo.charge.version"], "3")
        self.assertEqual(stock["persist.sys.vivo.support.double.lra"], "1")
        self.assertEqual(stock["ro.vivo.fist.os.version"], "3.0")
        self.assertEqual(nfc["persist.vendor.vivo.nfc.function"], "11010000")
        self.assertEqual(nfc["persist.vendor.vivo.support.ese"], "true")
        self.assertEqual(nfc["ro.nfc.port"], "I2C")
        self.assertEqual(nfc["ro.vivo.nfc.function"], "11010000")
        self.assertNotIn("persist.vendor.vivo.nfc.function", stock)
        self.assertNotIn("ro.hardware.nfc_share", stock)
        self.assertEqual(stock["persist.vivo.charging_power_max"], "120")
        self.assertEqual(stock["persist.vivo.enable_equalizing_charge"], "1")
        self.assertEqual(stock["persist.vivo.hdr.full_gamut"], "true")
        self.assertEqual(stock["persist.vivo.panel.calibration"], "4")
        self.assertEqual(stock["persist.vendor.qcom.bluetooth.enable.swb"], "true")
        self.assertEqual(stock["persist.vendor.qcom.bluetooth.enable.swbpm"], "true")
        self.assertEqual(stock["bluetooth.profile.avrcp.controller.enabled"], "true")
        self.assertEqual(stock["bluetooth.profile.pbap.sim.enabled"], "true")
        self.assertEqual(stock["ro.media.recorder-max-base-layer-fps"], "120")
        self.assertEqual(stock["arm64.memtag.process.system_server"], "off")
        for key in (
            "persist.vendor.vivo.ssr.enable_ramdumps",
            "persist.vendor.vivo.qmi.fw.log",
            "persist.vendor.sensors.logger.enabled",
            "persist.debug.coresight.config",
            "persist.vendor.bluetooth.haltest",
            "persist.vivo.usbdbgd",
            "ro.product.dmtklog",
            "perist.vivo.gamecube.kpl.support",
            "log.tag.ModernMediaScanner",
            "log.tag.SQLiteQueryBuilder",
            "persist.log.ratelimit",
            "persist.log.tag.QMI_FW",
            "ro.logd.size.main",
            "ro.logd.size.radio",
            "ro.logd.size.system",
            "persist.bluetooth.hwerr.code",
            "persist.bluetooth.hwerr.occur",
            "persist.bluetooth.hwerr.state",
            "persist.bluetooth.name",
            "persist.vivo.bluetooth.turnon_by",
            "persist.vivo.bluetooth.turnon_package",
            "persist.cellbroadcast.roaming_plmn_supported",
            "debug.hwui.skia_atrace_enabled",
            "debug.stability.layerLeak",
            "debug.stability.offScreenLayerLeak",
        ):
            self.assertNotIn(key, stock)
        for key in (
            "DEVICE_PROVISIONED",
            "persist.sys.force_sw_gles",
            "media.settings.xml",
            "rild.libpath",
            "ro.audio.ihaladaptervendorextension_enabled",
            "ro.bluetooth.library_name",
            "ro.build.use_legacy_signer",
            "ro.product.property_source_order",
            "ro.vendor.qti.va_aosp.support",
            "ro.com.google.clientidbase.ms",
        ):
            self.assertNotIn(key, camera)
            self.assertNotIn(key, stock)
        self.assertEqual(
            set(props["ims"]["properties"]),
            {
                "persist.dbg.volte_avail_ovr",
                "persist.dbg.wfc_avail_ovr",
                "persist.dbg.allow_ims_off",
                "persist.vendor.ims.disableADBLogs",
                "persist.vendor.ims.disableDebugLogs",
                "persist.vendor.ims.disableIMSLogs",
                "persist.vendor.ims.disableQXDMLogs",
                "persist.vendor.ims.dropset_feature",
                "persist.vendor.ims.playout_delay",
                "persist.radio.vivo.support.ims_expire",
                "persist.vendor.vivo.wfc.delay_wifi",
                "ro.vivo.lte.voice.type",
            },
        )
        for key in (
            "persist.vendor.ims.disableADBLogs",
            "persist.vendor.ims.dropset_feature",
            "persist.vendor.ims.playout_delay",
            "persist.radio.vivo.support.ims_expire",
            "persist.vendor.vivo.wfc.delay_wifi",
            "ro.vivo.lte.voice.type",
        ):
            self.assertNotIn(key, stock)
        helper = str(directory / "scripts" / "treble-pref.sh")
        self.assertEqual(
            props["ims"]["boot_completed"],
            [
                {
                    "seclabel": "u:r:phhsu_daemon:s0",
                    "user": "root",
                    "args": [
                        "/product/bin/gsi-adapt-ims-prefs.sh",
                        "boolean",
                        "key_ims_force_enable_setting",
                        "true",
                    ],
                }
            ],
        )
        self.assertEqual(
            props["ims"]["scripts"],
            [
                {
                    "relative": "product/bin/gsi-adapt-ims-prefs.sh",
                    "path": helper,
                    "mode": 0o755,
                }
            ],
        )
        self.assertEqual(props["camera"]["restore"], {})
        self.assertEqual(
            props["camera"]["boot_completed"],
            [
                {
                    "seclabel": "u:r:phhsu_daemon:s0",
                    "user": "root",
                    "args": [
                        "/product/bin/gsi-adapt-camera-prefs.sh",
                        "boolean",
                        "key_misc_multi_camera",
                        "true",
                    ],
                }
            ],
        )
        self.assertEqual(
            props["camera"]["scripts"],
            [
                {
                    "relative": "product/bin/gsi-adapt-camera-prefs.sh",
                    "path": helper,
                    "mode": 0o755,
                }
            ],
        )
        self.assertEqual(
            props["blur"]["properties"],
            {"persist.sys.phh.sf.background_blur": "disabled"},
        )
        self.assertEqual(
            props["blur"]["restore"],
            {
                "persist.sys.phh.sf.background_blur": [
                    "gaussian",
                    "kawase",
                    "kawase2",
                    "kawase2_fix_aliasing",
                ]
            },
        )
        self.assertEqual(props["stock"]["restore"], {})
        self.assertEqual(
            props["nfc"]["properties"],
            {
                "persist.vendor.vivo.nfc.autoswitch": "1",
                "persist.vendor.vivo.nfc.cardreadft": "1",
                "persist.vendor.vivo.nfc.function": "11010000",
                "persist.vendor.vivo.nfc.passivelisten": "1",
                "persist.vendor.vivo.nfc.readerevents": "1",
                "persist.vendor.vivo.nfc.repeat": "true",
                "persist.vendor.vivo.nfc.share": "1",
                "persist.vendor.vivo.support.ese": "true",
                "persist.vendor.vivo.wallet.nfc.channel": "1",
                "ro.hardware.nfc_share": "1",
                "ro.nfc.port": "I2C",
                "ro.vivo.nfc.function": "11010000",
            },
        )
        self.assertEqual(
            props["nfc"]["boot_completed"],
            [
                {
                    "seclabel": "u:r:phhsu_daemon:s0",
                    "user": "root",
                    "args": ["/product/bin/gsi-adapt-nfc-unfreeze.sh"],
                }
            ],
        )
        self.assertEqual(
            props["nfc"]["scripts"],
            [
                {
                    "relative": "product/bin/gsi-adapt-nfc-unfreeze.sh",
                    "path": str(directory / "scripts" / "nfc-unfreeze.sh"),
                    "mode": 0o755,
                }
            ],
        )
        self.assertEqual(
            props["blur"]["boot_completed"],
            [
                {
                    "seclabel": "u:r:phhsu_daemon:s0",
                    "user": "root",
                    "args": [
                        "/system/bin/phh-prop-handler.sh",
                        "persist.sys.phh.sf.background_blur",
                    ],
                },
                {
                    "seclabel": "u:r:phhsu_daemon:s0",
                    "user": "root",
                    "args": [
                        "/product/bin/gsi-adapt-blur-prefs.sh",
                        "string",
                        "key_display_sf_blur_algorithm",
                        "disabled",
                    ],
                },
            ],
        )
        self.assertEqual(
            props["blur"]["scripts"],
            [
                {
                    "relative": "product/bin/gsi-adapt-blur-prefs.sh",
                    "path": helper,
                    "mode": 0o755,
                }
            ],
        )

    def test_profile_rejects_other_gsi(self) -> None:
        profile, _ = load_profile("pd2172f-a16-crdroid")
        props = parse_props(PROPS)
        props["ro.build.version.release"] = "15"
        props["ro.build.version.sdk"] = "35"
        props["ro.crdroid.build.version"] = "11.2"
        warnings, errors = check_gsi(profile, props)
        self.assertEqual(warnings, [])
        self.assertEqual(len(errors), 3)


class BatteryTest(unittest.TestCase):
    def test_battery_report_computes_ratio(self) -> None:
        uevent = "\n".join(
            [
                "POWER_SUPPLY_NAME=battery",
                "POWER_SUPPLY_STATUS=Discharging",
                "POWER_SUPPLY_CAPACITY=64",
                "POWER_SUPPLY_CHARGE_FULL=1966000",
                "POWER_SUPPLY_CHARGE_FULL_DESIGN=2290000",
                "POWER_SUPPLY_CYCLE_COUNT=949",
                "POWER_SUPPLY_TEMP=252",
            ]
        )
        self.assertEqual(parse_uevent(uevent)["POWER_SUPPLY_CAPACITY"], "64")
        report = battery_report(uevent)
        assert report is not None
        self.assertEqual(report["capacity"], 64)
        self.assertEqual(report["charge_full_ratio"], 85.9)
        self.assertEqual(report["temperature"], 25.2)

    def test_battery_report_without_input(self) -> None:
        self.assertIsNone(battery_report(None))


class OverridesTest(unittest.TestCase):
    def test_write_overrides_layout_and_force(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            apk = root / "power.apk"
            apk.write_bytes(b"apk")
            output = root / "overrides"
            relative = "product/overlay/dev.gsiadapt.test.apk"
            written = write_overrides(apk, relative, output, force=False)
            self.assertEqual(written.logical, "product/overlay/dev.gsiadapt.test.apk")
            self.assertTrue((output / written.logical).is_file())
            with self.assertRaises(GsiAdaptError):
                write_overrides(apk, relative, output, force=False)
            write_overrides(apk, relative, output, force=True)

    def test_write_bytes_rejects_existing_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "overrides"
            relative = "product/etc/init/gsi-adapt-ims.rc"
            written = write_bytes(b"on boot\n", relative, output, force=False)
            self.assertEqual(written.size, 8)
            self.assertEqual(
                (output / relative).read_bytes(), b"on boot\n"
            )
            with self.assertRaises(GsiAdaptError):
                write_bytes(b"other\n", relative, output, force=False)
            write_bytes(b"other\n", relative, output, force=True)

    def test_write_bytes_sets_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "overrides"
            relative = "product/bin/gsi-adapt-camera-prefs.sh"
            write_bytes(b"#!/system/bin/sh\n", relative, output, False, 0o755)
            mode = (output / relative).stat().st_mode & 0o777
            self.assertEqual(mode, 0o755)


class ApkTest(unittest.TestCase):
    COMPONENT = {
        "type": "apk",
        "name": "ims",
        "source": "build/input/gsi-adapt/org.codeaurora.ims.apk",
        "target": "product/app",
    }

    def test_plan_without_source_warns(self) -> None:
        result = plan_apk(self.COMPONENT, None)
        self.assertEqual(result["outputs"], [])
        self.assertEqual(len(result["warnings"]), 1)
        self.assertIn("--ims-apk", result["warnings"][0])

    def test_plan_with_apk_uses_its_package_name(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            apk_path = Path(tmp) / "ims.apk"
            apk_path.write_bytes(b"apk")
            with mock.patch.object(
                apk, "read_package_name", return_value="org.codeaurora.ims"
            ):
                result = plan_apk(self.COMPONENT, apk_path)
        relative = [item["relative"] for item in result["outputs"]]
        self.assertEqual(
            relative, ["product/app/org.codeaurora.ims/org.codeaurora.ims.apk"]
        )
        self.assertEqual(result["changes"][0].kind, "apk")
        self.assertEqual(result["warnings"], [])

    def test_plan_uses_target_directory(self) -> None:
        component = dict(self.COMPONENT, target="product/priv-app")
        with tempfile.TemporaryDirectory() as tmp:
            apk_path = Path(tmp) / "ims.apk"
            apk_path.write_bytes(b"apk")
            with mock.patch.object(
                apk, "read_package_name", return_value="org.codeaurora.ims"
            ):
                result = plan_apk(component, apk_path)
        self.assertEqual(
            result["outputs"][0]["relative"],
            "product/priv-app/org.codeaurora.ims/org.codeaurora.ims.apk",
        )

    def test_plan_missing_profile_source_warns(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "missing.apk"
            result = plan_apk(self.COMPONENT, source)
        self.assertEqual(result["outputs"], [])
        self.assertIn("source not found", result["warnings"][0])

    def test_plan_missing_explicit_source_raises(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "missing.apk"
            with self.assertRaises(GsiAdaptError):
                plan_apk(self.COMPONENT, source, explicit=True)

    def test_resolve_source_uses_repo_root_and_override(self) -> None:
        path, explicit = apk.resolve_source(self.COMPONENT)
        self.assertFalse(explicit)
        self.assertEqual(
            path, REPO_ROOT / "build/input/gsi-adapt/org.codeaurora.ims.apk"
        )
        override = Path("/tmp/override.apk")
        path, explicit = apk.resolve_source(self.COMPONENT, override)
        self.assertTrue(explicit)
        self.assertEqual(path, override)


class PropsTest(unittest.TestCase):
    SECTION = {
        "init_rc": "product/etc/init/gsi-adapt-camera.rc",
        "properties": {
            "ro.vivo.os.version": "6.0",
            "persist.sys.phh.include_all_cameras": "true",
        },
        "restore": {
            "persist.sys.phh.include_all_cameras": ["false"],
        },
    }

    def test_render_rc_sets_properties_before_hal(self) -> None:
        text = render_props_rc(self.SECTION)
        self.assertIn("on load_persist_props_action", text)
        self.assertIn("    setprop ro.vivo.os.version 6.0", text)
        self.assertIn(
            "    setprop persist.sys.phh.include_all_cameras true", text
        )
        self.assertIn("before `class_start hal`", text)

    def test_render_rc_restores_overwritten_property(self) -> None:
        text = render_props_rc(self.SECTION)
        self.assertIn(
            "on property:persist.sys.phh.include_all_cameras=false\n"
            "    setprop persist.sys.phh.include_all_cameras true\n",
            text,
        )

    def test_render_rc_without_restore_has_no_triggers(self) -> None:
        text = render_props_rc(
            {"properties": {"ro.vivo.os.version": "6.0"}}
        )
        self.assertNotIn("on property:", text)

    def test_render_rc_quotes_and_escapes_values(self) -> None:
        text = render_props_rc(
            {
                "properties": {
                    "ro.vivo.camera.watermark": "iQOO 9 Pro",
                    "ro.test.empty": "",
                    "ro.test.special": 'a"b\\c d',
                    "ro.test.tab": "a\tb",
                    "ro.test.hash": "#tag",
                },
                "restore": {"ro.vivo.camera.watermark": ["none"]},
            }
        )
        self.assertIn(
            '    setprop ro.vivo.camera.watermark "iQOO 9 Pro"', text
        )
        self.assertIn('    setprop ro.test.empty ""', text)
        self.assertIn('    setprop ro.test.special a\\"b\\\\c\\ d', text)
        self.assertIn("    setprop ro.test.tab a\\tb", text)
        self.assertIn('    setprop ro.test.hash "#tag"', text)
        self.assertIn(
            "on property:ro.vivo.camera.watermark=none\n"
            '    setprop ro.vivo.camera.watermark "iQOO 9 Pro"\n',
            text,
        )

    def test_render_rc_flattens_property_categories(self) -> None:
        text = render_props_rc(
            {
                "properties": {
                    "camera": {
                        "ro.vivo.os.version": "6.0",
                        "persist.sys.phh.include_all_cameras": "true",
                    },
                    "stock": {
                        "ro.vivo.os.name": "vos",
                        "ro.vivo.camera.watermark": "iQOO 9 Pro",
                    },
                },
                "restore": {
                    "persist.sys.phh.include_all_cameras": ["false"],
                },
            }
        )
        self.assertIn("    setprop ro.vivo.os.version 6.0", text)
        self.assertIn(
            "    setprop persist.sys.phh.include_all_cameras true", text
        )
        self.assertIn("    setprop ro.vivo.os.name vos", text)
        self.assertIn(
            '    setprop ro.vivo.camera.watermark "iQOO 9 Pro"', text
        )
        self.assertIn(
            "on property:persist.sys.phh.include_all_cameras=false", text
        )
        self.assertNotIn("setprop camera.", text)
        self.assertNotIn("setprop stock.", text)

    def test_properties_reject_duplicate_across_categories(self) -> None:
        with self.assertRaises(GsiAdaptError):
            render_props_rc(
                {
                    "properties": {
                        "camera": {"ro.vivo.os.version": "6.0"},
                        "stock": {"ro.vivo.os.version": "6.0"},
                    }
                }
            )

    def test_properties_reject_empty_category(self) -> None:
        with self.assertRaises(GsiAdaptError):
            render_props_rc({"properties": {"camera": {}}})

    def test_render_rc_runs_boot_completed_commands(self) -> None:
        text = render_props_rc(
            {
                "properties": {
                    "persist.sys.phh.sf.background_blur": "disabled"
                },
                "boot_completed": [
                    {
                        "seclabel": "u:r:phhsu_daemon:s0",
                        "user": "root",
                        "args": [
                            "/system/bin/phh-prop-handler.sh",
                            "persist.sys.phh.sf.background_blur",
                        ],
                    },
                    {"args": ["/system/bin/true"]},
                ],
            }
        )
        self.assertIn(
            "on property:sys.boot_completed=1\n"
            "    exec u:r:phhsu_daemon:s0 root -- "
            "/system/bin/phh-prop-handler.sh "
            "persist.sys.phh.sf.background_blur\n"
            "    exec -- /system/bin/true\n",
            text,
        )

    def test_boot_completed_rejects_bad_entries(self) -> None:
        base = {"properties": {"ro.a": "1"}}
        bad_actions = [
            "x",
            [{}],
            [{"args": []}],
            [{"args": ["relative/path"]}],
            [{"args": [""]}],
            [{"args": ["/bin/sh\n"]}],
            [{"args": ["/bin/sh"], "extra": "x"}],
            [{"args": ["/bin/sh"], "user": "root"}],
            [
                {
                    "args": ["/bin/sh"],
                    "seclabel": "u:r:x:s0",
                    "group": "root",
                }
            ],
            [{"args": ["/bin/sh"], "seclabel": "bad label"}],
        ]
        for action in bad_actions:
            with self.assertRaises(GsiAdaptError, msg=repr(action)):
                render_props_rc({**base, "boot_completed": action})

    def test_restore_rejects_bad_entries(self) -> None:
        base = {
            "properties": {
                "ro.vivo.os.version": "6.0",
                "persist.sys.phh.include_all_cameras": "true",
            }
        }
        bad_restores = [
            "false",
            {"missing": ["false"]},
            {"persist.sys.phh.include_all_cameras": []},
            {"persist.sys.phh.include_all_cameras": ["true"]},
            {"persist.sys.phh.include_all_cameras": ["bad value"]},
            {"persist.sys.phh.include_all_cameras": ["*"]},
        ]
        for restore in bad_restores:
            with self.assertRaises(GsiAdaptError, msg=repr(restore)):
                render_props_rc({**base, "restore": restore})

    def test_render_rc_rejects_unsafe_values(self) -> None:
        for name in ("bad name", "with=equals", ""):
            with self.assertRaises(GsiAdaptError):
                render_props_rc({"properties": {name: "1"}})
        with self.assertRaises(GsiAdaptError):
            render_props_rc({"properties": {"ro.a": "1\n2"}})
        with self.assertRaises(GsiAdaptError):
            render_props_rc({"properties": {"ro.a": "x" * 92}})
        self.assertIn(
            "    setprop ro.a " + "x" * 91 + "\n",
            render_props_rc({"properties": {"ro.a": "x" * 91}}),
        )
        with self.assertRaises(GsiAdaptError):
            render_props_rc({"properties": {}})

    def test_plan_uses_profile_init_rc(self) -> None:
        result = plan_props(self.SECTION, {})
        self.assertEqual(len(result["outputs"]), 1)
        self.assertEqual(
            result["outputs"][0]["relative"],
            "product/etc/init/gsi-adapt-camera.rc",
        )
        self.assertIsNone(result["outputs"][0]["path"])
        self.assertEqual(
            {change.key for change in result["changes"]},
            {"ro.vivo.os.version", "persist.sys.phh.include_all_cameras"},
        )

    def test_plan_defaults_init_rc_and_skips_matching_props(self) -> None:
        section = {"properties": {"ro.vivo.os.version": "6.0"}}
        result = plan_props(section, {"ro.vivo.os.version": "6.0"})
        self.assertEqual(
            result["outputs"][0]["relative"],
            "product/etc/init/gsi-adapt-props.rc",
        )
        self.assertEqual(result["changes"], [])

    def test_plan_emits_one_rc_per_category(self) -> None:
        section = {
            "camera": {
                "init_rc": "product/etc/init/gsi-adapt-camera.rc",
                "properties": {
                    "persist.sys.phh.include_all_cameras": "true",
                },
                "restore": {
                    "persist.sys.phh.include_all_cameras": ["false"],
                },
            },
            "stock": {
                "init_rc": "product/etc/init/gsi-adapt-stock.rc",
                "properties": {"persist.debug.wfd.enable": "1"},
            },
        }
        result = plan_props(section, {})
        by_relative = {
            item["relative"]: item["text"] for item in result["outputs"]
        }
        self.assertEqual(
            set(by_relative),
            {
                "product/etc/init/gsi-adapt-camera.rc",
                "product/etc/init/gsi-adapt-stock.rc",
            },
        )
        camera = by_relative["product/etc/init/gsi-adapt-camera.rc"]
        stock = by_relative["product/etc/init/gsi-adapt-stock.rc"]
        self.assertIn(
            "    setprop persist.sys.phh.include_all_cameras true", camera
        )
        self.assertIn(
            "on property:persist.sys.phh.include_all_cameras=false", camera
        )
        self.assertNotIn("persist.debug.wfd.enable", camera)
        self.assertIn("    setprop persist.debug.wfd.enable 1", stock)
        self.assertNotIn("on property:", stock)
        self.assertEqual(
            [change.key for change in result["changes"]],
            ["persist.sys.phh.include_all_cameras", "persist.debug.wfd.enable"],
        )

    def test_category_plan_uses_default_init_rc(self) -> None:
        section = {"camera": {"properties": {"ro.vivo.os.version": "6.0"}}}
        result = plan_props(section, {})
        self.assertEqual(
            [item["relative"] for item in result["outputs"]],
            ["product/etc/init/gsi-adapt-camera.rc"],
        )

    def test_category_plan_rejects_bad_sections(self) -> None:
        bad_sections = [
            {},
            {"camera": {}},
            {"camera": {"properties": {}}},
            {"bad name": {"properties": {"ro.a": "1"}}},
            {
                "camera": {
                    "init_rc": "product/etc/init/same.rc",
                    "properties": {"ro.a": "1"},
                },
                "stock": {
                    "init_rc": "product/etc/init/same.rc",
                    "properties": {"ro.b": "1"},
                },
            },
        ]
        for section in bad_sections:
            with self.assertRaises(GsiAdaptError, msg=repr(section)):
                plan_props(section, {})

    def test_diff_reports_only_changed_properties(self) -> None:
        props = {"ro.vivo.os.version": "6.0"}
        changes = diff_props(props, self.SECTION)
        self.assertEqual(
            [change.key for change in changes],
            ["persist.sys.phh.include_all_cameras"],
        )


    def test_plan_component_uses_dynamic_init_rc(self) -> None:
        component = {
            "type": "props",
            "name": "camera",
            "properties": {
                "ro.vivo.os.version": "6.0",
                "persist.sys.phh.include_all_cameras": "true",
            },
            "restore": {"persist.sys.phh.include_all_cameras": ["false"]},
        }
        result = plan_props_component(component, {})
        self.assertEqual(
            result["outputs"][0]["relative"],
            "product/etc/init/gsi-adapt-camera.rc",
        )
        text = result["outputs"][0]["text"]
        self.assertIn("setprop ro.vivo.os.version 6.0", text)
        self.assertIn(
            "on property:persist.sys.phh.include_all_cameras=false", text
        )
        self.assertEqual(
            {change.key for change in result["changes"]},
            {"ro.vivo.os.version", "persist.sys.phh.include_all_cameras"},
        )

    def test_plan_component_copies_scripts_with_mode(self) -> None:
        component = {
            "type": "props",
            "name": "camera",
            "properties": {"ro.a": "1"},
            "scripts": [
                {
                    "relative": "product/bin/helper.sh",
                    "path": "/tmp/helper.sh",
                    "mode": 0o755,
                }
            ],
        }
        result = plan_props_component(component, {})
        self.assertEqual(
            [item["relative"] for item in result["outputs"]],
            [
                "product/etc/init/gsi-adapt-camera.rc",
                "product/bin/helper.sh",
            ],
        )
        script = result["outputs"][1]
        self.assertIsNone(script["text"])
        self.assertEqual(script["path"], Path("/tmp/helper.sh"))
        self.assertEqual(script["mode"], 0o755)

    def test_diff_component_reports_only_changed_properties(self) -> None:
        component = {
            "type": "props",
            "name": "stock",
            "properties": {"ro.a": "1", "ro.b": "2"},
        }
        changes = diff_props_component({"ro.a": "1"}, component)
        self.assertEqual([change.key for change in changes], ["ro.b"])


class OverlayPlanTest(unittest.TestCase):
    NS = cli.detect_namespace(repo=TOOL_DIR.parents[1])

    def _plan(
        self, profile: dict, args: argparse.Namespace, names: tuple[str, ...]
    ) -> list[dict]:
        by_name = {
            item["name"]: item
            for item in profile["components"]
            if item["type"] == "overlay"
        }
        with mock.patch.object(
            cli, "read_power_profile", return_value=parse_aapt2_xmltree(XMLTREE)
        ):
            with mock.patch.object(
                cli, "read_display_current", return_value=DISPLAY_CURRENT
            ):
                with mock.patch.object(
                    cli, "read_fod_current", return_value=FOD_CURRENT
                ):
                    with mock.patch.object(
                        cli, "read_overlay_resources_current", return_value={}
                    ):
                        return [
                            cli._plan_component(by_name[name], args, self.NS, {})
                            for name in names
                        ]

    def _args(self, root: Path) -> argparse.Namespace:
        return argparse.Namespace(
            output=root / "overrides",
            runtime=False,
            framework_res=root / "framework-res.apk",
        )

    def test_each_domain_builds_its_own_apk(self) -> None:
        profile, _ = load_profile("pd2172f-a16-crdroid")
        with tempfile.TemporaryDirectory() as tmp:
            plans = self._plan(profile, self._args(Path(tmp)), ("power", "display", "fod"))
        self.assertEqual([p["domain"] for p in plans], ["power", "display", "fod"])
        prefix = "io.github.bubbledroid.iqoo_vivo_fastboot.overlay"
        self.assertEqual(plans[0]["package"], f"{prefix}.power.pd2172f")
        self.assertEqual(plans[1]["package"], f"{prefix}.display.pd2172f")
        self.assertEqual(plans[2]["package"], f"{prefix}.fod.pd2172f")
        for plan in plans:
            self.assertEqual(len(plan["outputs"]), 1)
        self.assertIn("xml/power_profile.xml", plans[0]["files"])
        self.assertIn("config_autoBrightnessLevels", plans[1]["values_xml"])
        self.assertIn(
            '<dimen name="config_screenBrightnessDozeFloat">0.062992</dimen>',
            plans[1]["values_xml"],
        )
        self.assertIn(
            '<bool name="config_dozeAlwaysOnDisplayAvailable">true</bool>',
            plans[1]["values_xml"],
        )
        self.assertIn("config_udfps_sensor_props", plans[2]["values_xml"])
        self.assertIn(
            '<bool name="config_screen_off_udfps_enabled">true</bool>',
            plans[2]["values_xml"],
        )
        self.assertIn(
            '<bool name="config_screen_off_udfps_default_on">true</bool>',
            plans[2]["values_xml"],
        )

    def test_single_domain_builds_only_that_apk(self) -> None:
        profile, _ = load_profile("pd2172f-a16-crdroid")
        for selector in ("power", "display", "overlay"):
            with tempfile.TemporaryDirectory() as tmp:
                args = self._args(Path(tmp))
                selected = cli._select_components(profile, selector)
                with mock.patch.object(
                    cli,
                    "read_power_profile",
                    return_value=parse_aapt2_xmltree(XMLTREE),
                ):
                    with mock.patch.object(
                        cli,
                        "read_display_current",
                        return_value=DISPLAY_CURRENT,
                    ):
                        with mock.patch.object(
                            cli, "read_fod_current", return_value=FOD_CURRENT
                        ):
                            with mock.patch.object(
                                cli,
                                "read_overlay_resources_current",
                                return_value={},
                            ):
                                plans = [
                                    cli._plan_component(item, args, self.NS, {})
                                    for item in selected
                                ]
            names = [p["domain"] for p in plans]
            if selector == "overlay":
                self.assertEqual(
                    names,
                    ["power", "display", "fod", "framework", "wifi"],
                )
            else:
                self.assertEqual(names, [selector])

    def test_select_components_by_type_and_shared_name(self) -> None:
        profile, _ = load_profile("pd2172f-a16-crdroid")
        overlays = cli._select_components(profile, "overlay")
        self.assertEqual(
            [item["name"] for item in overlays],
            ["power", "display", "fod", "framework", "wifi"],
        )
        props = cli._select_components(profile, "props")
        self.assertEqual(
            [item["name"] for item in props],
            ["ims", "camera", "blur", "stock", "nfc"],
        )
        files = cli._select_components(profile, "files")
        self.assertEqual([item["name"] for item in files], ["nfc"])
        nfc = cli._select_components(profile, "nfc")
        self.assertEqual(
            [(item["type"], item["name"]) for item in nfc],
            [("props", "nfc"), ("files", "nfc")],
        )
        ims = cli._select_components(profile, "ims")
        self.assertEqual(
            [(item["type"], item["name"]) for item in ims],
            [("props", "ims"), ("apk", "ims")],
        )
        with self.assertRaises(GsiAdaptError):
            cli._select_components(profile, "missing")

    def test_runtime_suffix_on_each_apk(self) -> None:
        profile, _ = load_profile("pd2172f-a16-crdroid")
        with tempfile.TemporaryDirectory() as tmp:
            args = self._args(Path(tmp))
            args.runtime = True
            plans = self._plan(profile, args, ("power",))
        self.assertEqual(
            plans[0]["package"],
            "io.github.bubbledroid.iqoo_vivo_fastboot.overlay.power.pd2172f.runtime",
        )
        self.assertEqual(
            plans[0]["relative"],
            "io.github.bubbledroid.iqoo_vivo_fastboot.overlay.power.pd2172f.runtime.apk",
        )

    def test_explicit_package_override(self) -> None:
        profile, _ = load_profile("pd2172f-a16-crdroid")
        profile = dict(profile)
        profile["components"] = [
            dict(item, package="dev.gsiadapt.override")
            if item["type"] == "overlay" and item["name"] == "power"
            else item
            for item in profile["components"]
        ]
        with tempfile.TemporaryDirectory() as tmp:
            plans = self._plan(profile, self._args(Path(tmp)), ("power",))
        self.assertEqual(plans[0]["package"], "dev.gsiadapt.override")

    def test_stale_legacy_apks_are_reported(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "overrides"
            overlay = output / "product" / "overlay"
            overlay.mkdir(parents=True)
            for name in (
                "dev.gsiadapt.pd2172f.apk",
                "dev.gsiadapt.pd2172f.power.apk",
                "io.github.bubbledroid.iqoo_vivo_fastboot.overlay.power.pd2172f.apk",
            ):
                (overlay / name).write_bytes(b"apk")
            stale = cli._stale_overlays(
                output,
                ["io.github.bubbledroid.iqoo_vivo_fastboot.overlay.power.pd2172f"],
            )
        self.assertEqual(
            [Path(item).name for item in stale],
            ["dev.gsiadapt.pd2172f.apk", "dev.gsiadapt.pd2172f.power.apk"],
        )

    def test_stale_init_scripts_are_reported(self) -> None:
        profile, _ = load_profile("pd2172f-a16-crdroid")
        expected = cli._profile_init_rcs(profile)
        self.assertEqual(
            expected,
            {
                "product/etc/init/gsi-adapt-ims.rc",
                "product/etc/init/gsi-adapt-camera.rc",
                "product/etc/init/gsi-adapt-blur.rc",
                "product/etc/init/gsi-adapt-stock.rc",
                "product/etc/init/gsi-adapt-nfc.rc",
            },
        )
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "overrides"
            init = output / "product" / "etc" / "init"
            init.mkdir(parents=True)
            for name in (
                "gsi-adapt-ims.rc",
                "gsi-adapt-camera.rc",
                "gsi-adapt-props.rc",
            ):
                (init / name).write_text("on boot\n", encoding="utf-8")
            stale = cli._stale_init_scripts(output, expected)
        self.assertEqual([Path(item).name for item in stale], ["gsi-adapt-props.rc"])


class CliTest(unittest.TestCase):
    def test_dry_run_prints_plan_without_writing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            props = root / "props.txt"
            props.write_text(PROPS, encoding="utf-8")
            framework = root / "framework-res.apk"
            framework.write_bytes(b"stub")
            output = root / "overrides"
            base = parse_aapt2_xmltree(XMLTREE)
            buffer = io.StringIO()
            with mock.patch.object(cli, "read_power_profile", return_value=base):
                with mock.patch.object(
                    cli, "read_display_current", return_value=DISPLAY_CURRENT
                ):
                    with mock.patch.object(
                        cli, "read_fod_current", return_value=FOD_CURRENT
                    ):
                        with mock.patch.object(
                            cli,
                            "read_overlay_resources_current",
                            return_value={},
                        ):
                            with mock.patch(
                                "gsi_adapt.apk.read_package_name",
                                return_value="org.codeaurora.ims",
                            ):
                                with contextlib.redirect_stdout(buffer):
                                    code = cli.main(
                                        [
                                            "build",
                                            "--profile",
                                            "pd2172f-a16-crdroid",
                                            "--device-props",
                                            str(props),
                                            "--framework-res",
                                            str(framework),
                                            "--output",
                                            str(output),
                                            "--dry-run",
                                        ]
                                    )
            self.assertEqual(code, 0)
            self.assertFalse(output.exists())
            self.assertIn("battery.capacity", buffer.getvalue())

    def test_props_domain_builds_without_framework(self) -> None:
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
                    "props",
                    "--output",
                    str(output),
                ]
            )
            self.assertEqual(code, 0)
            camera_rc = output / "product/etc/init/gsi-adapt-camera.rc"
            blur_rc = output / "product/etc/init/gsi-adapt-blur.rc"
            stock_rc = output / "product/etc/init/gsi-adapt-stock.rc"
            ims_rc = output / "product/etc/init/gsi-adapt-ims.rc"
            nfc_rc = output / "product/etc/init/gsi-adapt-nfc.rc"
            self.assertTrue(camera_rc.is_file())
            self.assertTrue(blur_rc.is_file())
            self.assertTrue(stock_rc.is_file())
            self.assertTrue(ims_rc.is_file())
            self.assertTrue(nfc_rc.is_file())
            self.assertFalse(
                (output / "product/etc/init/gsi-adapt-props.rc").exists()
            )
            camera = camera_rc.read_text(encoding="utf-8")
            blur = blur_rc.read_text(encoding="utf-8")
            stock = stock_rc.read_text(encoding="utf-8")
            ims = ims_rc.read_text(encoding="utf-8")
            nfc = nfc_rc.read_text(encoding="utf-8")
            self.assertIn("setprop persist.dbg.volte_avail_ovr 1", ims)
            self.assertIn("setprop persist.dbg.allow_ims_off 1", ims)
            self.assertNotIn("persist.debug.wfd.enable", ims)
            self.assertIn("setprop ro.vivo.os.version 6.0", camera)
            self.assertIn(
                "setprop persist.sys.phh.include_all_cameras true", camera
            )
            self.assertIn(
                'setprop ro.vivo.camera.watermark "iQOO 9 Pro"', camera
            )
            self.assertIn(
                'setprop ro.vivo.product.release.name "iQOO 9 Pro"', camera
            )
            self.assertIn(
                "on property:sys.boot_completed=1\n"
                "    exec u:r:phhsu_daemon:s0 root -- "
                "/product/bin/gsi-adapt-camera-prefs.sh "
                "boolean key_misc_multi_camera true\n",
                camera,
            )
            self.assertNotIn(
                "on property:persist.sys.phh.include_all_cameras=false",
                camera,
            )
            self.assertIn(
                "on property:sys.boot_completed=1\n"
                "    exec u:r:phhsu_daemon:s0 root -- "
                "/product/bin/gsi-adapt-ims-prefs.sh "
                "boolean key_ims_force_enable_setting true\n",
                ims,
            )
            for name in ("camera", "blur", "ims"):
                script = output / f"product/bin/gsi-adapt-{name}-prefs.sh"
                self.assertTrue(script.is_file())
                self.assertTrue(script.stat().st_mode & 0o111)
                text = script.read_text(encoding="utf-8")
                self.assertIn("<boolean|string> <key> <value>", text)
            nfc_script = output / "product/bin/gsi-adapt-nfc-unfreeze.sh"
            self.assertTrue(nfc_script.is_file())
            self.assertTrue(nfc_script.stat().st_mode & 0o111)
            nfc_script_text = nfc_script.read_text(encoding="utf-8")
            self.assertIn('"$pm" enable --user 0', nfc_script_text)
            self.assertIn("/data/system/package_cache/*", nfc_script_text)
            self.assertIn(".NfcBootCompletedReceiver", nfc_script_text)
            self.assertIn(
                "setprop persist.vendor.vivo.nfc.function 11010000", nfc
            )
            self.assertIn(
                "setprop ro.nfc.port I2C", nfc
            )
            self.assertIn(
                "on property:sys.boot_completed=1\n"
                "    exec u:r:phhsu_daemon:s0 root -- "
                "/product/bin/gsi-adapt-nfc-unfreeze.sh\n",
                nfc,
            )
            self.assertIn(
                "setprop persist.sys.phh.sf.background_blur disabled", blur
            )
            self.assertIn(
                "on property:sys.boot_completed=1\n"
                "    exec u:r:phhsu_daemon:s0 root -- "
                "/system/bin/phh-prop-handler.sh "
                "persist.sys.phh.sf.background_blur\n"
                "    exec u:r:phhsu_daemon:s0 root -- "
                "/product/bin/gsi-adapt-blur-prefs.sh "
                "string key_display_sf_blur_algorithm disabled\n",
                blur,
            )
            for value in (
                "gaussian",
                "kawase",
                "kawase2",
                "kawase2_fix_aliasing",
            ):
                self.assertIn(
                    "on property:persist.sys.phh.sf.background_blur="
                    f"{value}",
                    blur,
                )
            self.assertNotIn("persist.debug.wfd.enable", camera)
            self.assertIn("setprop persist.debug.wfd.enable 1", stock)
            self.assertIn("setprop persist.vendor.data.mode concurrent", stock)
            self.assertIn("setprop ro.telephony.default_network 33,33", stock)
            self.assertNotIn("persist.vendor.vivo.nfc.function", stock)
            self.assertNotIn("on property:", stock)
            self.assertFalse((output / "product/overlay").exists())
            self.assertFalse((output / "product/app").exists())
            self.assertFalse((output / "system").exists())

    def test_ims_domain_builds_props_and_apk(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            props = root / "props.txt"
            props.write_text(PROPS, encoding="utf-8")
            apk_path = root / "ims.apk"
            apk_path.write_bytes(b"apk")
            output = root / "overrides"
            with mock.patch(
                "gsi_adapt.apk.read_package_name",
                return_value="org.codeaurora.ims",
            ):
                code = cli.main(
                    [
                        "build",
                        "--profile",
                        "pd2172f-a16-crdroid",
                        "--device-props",
                        str(props),
                        "--domain",
                        "ims",
                        "--ims-apk",
                        str(apk_path),
                        "--output",
                        str(output),
                    ]
                )
            self.assertEqual(code, 0)
            self.assertTrue(
                (output / "product/etc/init/gsi-adapt-ims.rc").is_file()
            )
            self.assertTrue(
                (
                    output
                    / "product/app/org.codeaurora.ims/org.codeaurora.ims.apk"
                ).is_file()
            )
            self.assertFalse(
                (output / "product/etc/init/gsi-adapt-camera.rc").exists()
            )
            self.assertFalse((output / "product/overlay").exists())

    def test_probe_reports_props_changes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            props = root / "props.txt"
            props.write_text(PROPS, encoding="utf-8")
            framework = root / "framework-res.apk"
            framework.write_bytes(b"stub")
            buffer = io.StringIO()
            with mock.patch(
                "gsi_adapt.probe.read_power_profile", return_value=PowerProfile()
            ):
                with mock.patch(
                    "gsi_adapt.probe.read_display_current",
                    return_value=DISPLAY_CURRENT,
                ):
                    with mock.patch(
                        "gsi_adapt.probe.read_fod_current",
                        return_value=FOD_CURRENT,
                    ):
                        with mock.patch(
                            "gsi_adapt.probe.read_overlay_resources_current",
                            return_value={},
                        ):
                            with contextlib.redirect_stdout(buffer):
                                code = cli.main(
                                    [
                                        "probe",
                                        "--profile",
                                        "pd2172f-a16-crdroid",
                                        "--device-props",
                                        str(props),
                                        "--framework-res",
                                        str(framework),
                                        "--json",
                                    ]
                                )
            self.assertEqual(code, 0)
            result = json.loads(buffer.getvalue())
            self.assertEqual(
                set(result["overlays"]),
                {"power", "display", "fod", "framework", "wifi"},
            )
            fod_changes = {
                change["key"]: change["target"]
                for change in result["overlays"]["fod"]["changes"]
            }
            self.assertEqual(
                fod_changes["config_screen_off_udfps_enabled"], "true"
            )
            self.assertEqual(
                fod_changes["config_screen_off_udfps_default_on"], "true"
            )
            self.assertEqual(
                fod_changes["config_udfps_sensor_props"], "720 2500 127"
            )
            display_changes = {
                change["key"]: change["target"]
                for change in result["overlays"]["display"]["changes"]
            }
            self.assertEqual(
                display_changes["config_screenBrightnessDozeFloat"],
                "0.062992",
            )
            self.assertEqual(
                display_changes["config_dozeAlwaysOnDisplayAvailable"], "true"
            )
            self.assertEqual(
                set(result["props"]),
                {"ims", "camera", "blur", "stock", "nfc"},
            )
            changes = {
                change["key"]: change["target"]
                for item in result["props"].values()
                for change in item["changes"]
            }
            self.assertEqual(len(changes), 350)
            self.assertEqual(changes["ro.vivo.os.version"], "6.0")
            self.assertEqual(
                changes["persist.sys.phh.include_all_cameras"], "true"
            )
            self.assertEqual(
                changes["persist.sys.phh.sf.background_blur"], "disabled"
            )
            self.assertEqual(changes["persist.debug.wfd.enable"], "1")
            self.assertEqual(
                changes["ro.build.oem.projects"], "PD2172F_EX PD2172BF_EX"
            )
            self.assertEqual(changes["persist.operator.sv.number"], "80")
            self.assertEqual(changes["ro.vivo.ozo_camera_enable"], "true")
            self.assertEqual(changes["persist.dbg.volte_avail_ovr"], "1")
            self.assertNotIn("persist.sys.force_sw_gles", changes)
            self.assertNotIn("ro.bluetooth.library_name", changes)

    def test_props_domain_rejects_missing_components(self) -> None:
        profile, _ = load_profile("pd2172f-a16-crdroid")
        profile = dict(profile)
        profile["components"] = [
            item
            for item in profile["components"]
            if item["type"] != "props"
        ]
        with self.assertRaises(GsiAdaptError):
            cli._select_components(profile, "props")

    def test_mismatch_fails_without_allow_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            props = root / "props.txt"
            props.write_text(PROPS.replace("[taro]", "[gs101]"), encoding="utf-8")
            framework = root / "framework-res.apk"
            framework.write_bytes(b"stub")
            with mock.patch(
                "gsi_adapt.probe.read_power_profile", return_value=PowerProfile()
            ):
                with mock.patch(
                    "gsi_adapt.probe.read_display_current",
                    return_value=DISPLAY_CURRENT,
                ):
                    with mock.patch(
                        "gsi_adapt.probe.read_fod_current",
                        return_value=FOD_CURRENT,
                    ):
                        code = cli.main(
                            [
                                "probe",
                                "--profile",
                                "pd2172f-a16-crdroid",
                                "--device-props",
                                str(props),
                                "--framework-res",
                                str(framework),
                            ]
                        )
            self.assertEqual(code, 1)

    def test_unknown_profile_is_an_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            props = root / "props.txt"
            props.write_text(PROPS, encoding="utf-8")
            with self.assertRaises(GsiAdaptError):
                cli._run(
                    cli._parser().parse_args(
                        [
                            "probe",
                            "--profile",
                            "nope",
                            "--device-props",
                            str(props),
                            "--framework-res",
                            str(root / "x.apk"),
                        ]
                    ),
                    cli.Log(quiet=True),
                )


if __name__ == "__main__":
    unittest.main()
