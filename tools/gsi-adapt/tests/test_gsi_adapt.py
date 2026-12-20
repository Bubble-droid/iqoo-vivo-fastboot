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

from gsi_adapt import cli  # noqa: E402
from gsi_adapt import ims  # noqa: E402
from gsi_adapt.errors import GsiAdaptError  # noqa: E402
from gsi_adapt.fod import diff as diff_fod  # noqa: E402
from gsi_adapt.fod import validate as validate_fod  # noqa: E402
from gsi_adapt.ims import diff as diff_ims  # noqa: E402
from gsi_adapt.ims import plan, properties, render_rc  # noqa: E402
from gsi_adapt.props import diff as diff_props  # noqa: E402
from gsi_adapt.props import plan as plan_props  # noqa: E402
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

PROPS = """\
[ro.board.platform]: [taro]
[ro.vndk.version]: [32]
[ro.build.version.release]: [16]
[ro.build.version.sdk]: [36]
[ro.crdroid.version]: [16.0]
[ro.crdroid.build.version]: [12.12]
[ro.product.vendor.device]: [2022]
[ro.product.model]: [I2022]
[ro.vendor.build.fingerprint]: [iQOO/2022i/2022:12/SP2A.220305.013/compiler250809163527:user/release-keys]
"""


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
}

FOD_CURRENT = {"config_udfps_sensor_props": ""}

DISPLAY_VALUES = {"config_automatic_brightness_available": True}
DISPLAY_ARRAYS = {
    "config_autoBrightnessLevels": [16, 32, 50],
    "config_autoBrightnessLcdBacklightValues": [30, 40, 80, 255],
    "config_screenBrightnessBacklight": [10, 255],
    "config_screenBrightnessNits": [2.0, 800.0],
}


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
            FOD_CURRENT, {"config_udfps_sensor_props": [720, 2500, 127]}
        )
        self.assertEqual(len(changes), 1)
        self.assertEqual(changes[0].target, "720 2500 127")

    def test_validate_accepts_triplet(self) -> None:
        self.assertEqual(
            validate_fod({"config_udfps_sensor_props": [720, 2500, 127]}), []
        )

    def test_validate_rejects_wrong_length(self) -> None:
        problems = validate_fod({"config_udfps_sensor_props": [720, 2500]})
        self.assertTrue(any("exactly 3" in item for item in problems))

    def test_validate_rejects_non_positive_radius(self) -> None:
        problems = validate_fod({"config_udfps_sensor_props": [720, 2500, 0]})
        self.assertTrue(any("radius must be positive" in item for item in problems))


class ProfileTest(unittest.TestCase):
    def test_builtin_profile_is_listed(self) -> None:
        self.assertIn("pd2172f-a16-crdroid", list_profiles())

    def test_load_builtin_profile(self) -> None:
        profile, directory = load_profile("pd2172f-a16-crdroid")
        self.assertEqual(profile["name"], "pd2172f-a16-crdroid")
        self.assertTrue((directory / "profile.json").is_file())
        self.assertIn("battery.capacity", profile["power_profile"]["values"])

    def test_builtin_profile_has_shared_priority(self) -> None:
        profile, _ = load_profile("pd2172f-a16-crdroid")
        self.assertEqual(profile["overlay"]["priority"], 500)
        self.assertNotIn("package", profile["overlay"])
        for section in ("power_profile", "display", "fod"):
            self.assertNotIn("package", profile[section])
            self.assertNotIn("priority", profile[section])

    def test_builtin_profile_groups_overlay_and_static(self) -> None:
        profile, _ = load_profile("pd2172f-a16-crdroid")
        self.assertIn("overlay", profile)
        self.assertIn("static", profile)
        self.assertIn("power_profile", profile["overlay"]["resources"])
        self.assertIn("fod", profile["overlay"]["resources"])
        self.assertIn("ims", profile["static"])
        self.assertIn("props", profile["static"])
        # Flattened view stays available for the rest of the tool.
        self.assertIn("battery.capacity", profile["power_profile"]["values"])
        self.assertIn(
            "ro.vivo.os.version", profile["props"]["properties"]["camera"]
        )

    def test_flat_profile_still_loads(self) -> None:
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "profile.json"
            p.write_text(
                json.dumps(
                    {
                        "name": "legacy-a15",
                        "power_profile": {"values": {"battery.capacity": 4000}},
                        "ims": {},
                    }
                ),
                encoding="utf-8",
            )
            legacy, _ = load_profile(str(Path(tmp)))
        self.assertIn("battery.capacity", legacy["power_profile"]["values"])
        self.assertIn("ims", legacy)

    def test_builtin_profile_references_property_files(self) -> None:
        profile, directory = load_profile("pd2172f-a16-crdroid")
        raw = json.loads(
            (directory / "profile.json").read_text(encoding="utf-8")
        )
        self.assertEqual(
            raw["static"]["ims"]["properties"],
            {"path": "props/ims.json"},
        )
        self.assertEqual(
            raw["static"]["props"]["properties"],
            {
                "camera": {"path": "props/camera.json"},
                "stock": {"path": "props/stock.json"},
            },
        )
        for name in ("ims.json", "camera.json", "stock.json"):
            self.assertTrue((directory / "props" / name).is_file())
        self.assertEqual(len(profile["ims"]["properties"]), 3)
        self.assertEqual(len(profile["props"]["properties"]["camera"]), 33)
        self.assertEqual(len(profile["props"]["properties"]["stock"]), 334)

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
                        "props": {
                            "properties": {
                                "camera": {"path": "props/camera.json"}
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )
            profile, _ = load_profile(root)
        self.assertEqual(
            profile["props"]["properties"], {"camera": {"ro.a": "1"}}
        )

    def test_profile_rejects_bad_property_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cases = [
                {"path": "props/missing.json"},
                {"path": "../outside.json"},
                {"path": "/etc/passwd"},
            ]
            for index, properties in enumerate(cases):
                case = root / f"case{index}"
                case.mkdir()
                (case / "profile.json").write_text(
                    json.dumps(
                        {
                            "name": "bad-path",
                            "props": {"properties": properties},
                        }
                    ),
                    encoding="utf-8",
                )
                with self.assertRaises(GsiAdaptError, msg=repr(properties)):
                    load_profile(case)

    def test_builtin_display_profile_floor(self) -> None:
        profile, _ = load_profile("pd2172f-a16-crdroid")
        display = profile["display"]
        minimum = display["values"]["config_screenBrightnessSettingMinimum"]
        mapping = display["arrays"]["config_screenBrightnessBacklight"]
        self.assertGreaterEqual(minimum, 1)
        self.assertEqual(mapping[0], minimum)
        self.assertEqual(mapping[-1], 255)
        self.assertEqual(
            display["fractions"]["config_autoBrightnessAdjustmentMaxGamma"], "100%"
        )
        self.assertEqual(display["values"]["config_autoBrightnessShortTermModelTimeout"], 0)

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
        profile, _ = load_profile("pd2172f-a16-crdroid")
        props = profile["props"]
        self.assertEqual(
            props["init_rc"], "product/etc/init/gsi-adapt-props.rc"
        )
        self.assertEqual(
            set(props["properties"]), {"camera", "stock"}
        )
        camera = props["properties"]["camera"]
        stock = props["properties"]["stock"]
        self.assertEqual(len(camera), 33)
        self.assertEqual(len(stock), 334)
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
                    "org.codeaurora.snapcam,com.android.camera"
                ),
                "persist.vendor.camera.privapp.list": "org.codeaurora.snapcam",
                "persist.vendor.camera.vivop3.support": "1",
                "persist.vendor.engcam.dumpenable": "false",
                "ro.vivo.camera.livephoto.support": "1",
                "ro.vivo.camera.support_third_app_beauty": "1",
                "ro.vivo.ozo_camera_enable": "true",
                "vendor.camera.aux.packagelist": (
                    "org.codeaurora.snapcam,com.android.camera,"
                    "com.vivo.bsptest,com.iqoo.engineermode"
                ),
                "vendor.camera.fullsize.extrapackagelist": "com.finalwire.aida64",
                "vendor.camera.fullsize.packagelist": (
                    "com.antutu.ABenchMark,com.ludashi.benchmark,"
                    "com.feisu.cpujkds,com.xsoftstudio.androtics"
                ),
            },
        )
        self.assertEqual(stock["persist.debug.wfd.enable"], "1")
        self.assertEqual(stock["persist.vendor.data.mode"], "concurrent")
        self.assertEqual(stock["ro.telephony.default_network"], "33,33")
        self.assertEqual(stock["ro.vivo.os.build.display.id"], "Funtouch OS 15")
        self.assertEqual(stock["ro.build.oem.projects"], "PD2172F_EX PD2172BF_EX")
        self.assertEqual(stock["persist.operator.sv.number"], "80")
        self.assertEqual(stock["persist.vivo.charge.version"], "1")
        self.assertEqual(stock["ro.vivo.fist.os.version"], "3.0")
        self.assertEqual(stock["persist.vendor.vivo.nfc.function"], "11010000")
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
            set(profile["ims"]["properties"]),
            {
                "persist.dbg.volte_avail_ovr",
                "persist.dbg.wfc_avail_ovr",
                "persist.dbg.allow_ims_off",
            },
        )
        self.assertEqual(
            props["restore"],
            {"persist.sys.phh.include_all_cameras": ["false"]},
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


class ImsTest(unittest.TestCase):
    SECTION = {
        "apk_dir": "product/app",
        "init_rc": "product/etc/init/gsi-adapt-ims.rc",
        "properties": {
            "persist.dbg.volte_avail_ovr": "1",
            "persist.dbg.wfc_avail_ovr": "1",
        },
    }

    def test_render_rc_runs_after_persist_props(self) -> None:
        text = render_rc(self.SECTION)
        self.assertIn("on load_persist_props_action", text)
        self.assertIn("    setprop persist.dbg.volte_avail_ovr 1", text)
        self.assertNotIn("vendor_init", text.split("on load_persist_props_action")[1])

    def test_properties_reject_unsafe_names(self) -> None:
        for name in ("bad name", "with=equals", ""):
            with self.assertRaises(GsiAdaptError):
                properties({"properties": {name: "1"}})
        with self.assertRaises(GsiAdaptError):
            properties({"properties": {}})
        with self.assertRaises(GsiAdaptError):
            properties({"properties": {"persist.a": "1\n2"}})

    def test_plan_without_apk_warns_but_writes_rc(self) -> None:
        result = plan(self.SECTION, None, {})
        self.assertEqual(len(result["outputs"]), 1)
        self.assertEqual(result["outputs"][0]["relative"], self.SECTION["init_rc"])
        self.assertIsNone(result["outputs"][0]["path"])
        self.assertEqual(len(result["warnings"]), 1)
        self.assertIn("--ims-apk", result["warnings"][0])

    def test_plan_with_apk_uses_its_package_name(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            apk = Path(tmp) / "ims.apk"
            apk.write_bytes(b"apk")
            with mock.patch.object(ims, "read_package_name", return_value="org.codeaurora.ims"):
                result = plan(self.SECTION, apk, {})
        relative = [item["relative"] for item in result["outputs"]]
        self.assertIn("product/app/org.codeaurora.ims/org.codeaurora.ims.apk", relative)
        self.assertIn("product/etc/init/gsi-adapt-ims.rc", relative)
        self.assertEqual(result["changes"][0].kind, "apk")

    def test_diff_reports_only_changed_properties(self) -> None:
        props = {"persist.dbg.volte_avail_ovr": "1"}
        changes = diff_ims(props, self.SECTION)
        keys = {change.key for change in changes}
        self.assertNotIn("persist.dbg.volte_avail_ovr", keys)
        self.assertIn("persist.dbg.wfc_avail_ovr", keys)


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

    def test_diff_reports_only_changed_properties(self) -> None:
        props = {"ro.vivo.os.version": "6.0"}
        changes = diff_props(props, self.SECTION)
        self.assertEqual(
            [change.key for change in changes],
            ["persist.sys.phh.include_all_cameras"],
        )


class OverlayPlanTest(unittest.TestCase):
    NS = cli.detect_namespace(repo=TOOL_DIR.parents[1])

    def _plan(
        self, profile: dict, args: argparse.Namespace, features: tuple[str, ...]
    ) -> list[dict]:
        with mock.patch.object(
            cli, "read_power_profile", return_value=parse_aapt2_xmltree(XMLTREE)
        ):
            with mock.patch.object(
                cli, "read_display_current", return_value=DISPLAY_CURRENT
            ):
                with mock.patch.object(
                    cli, "read_fod_current", return_value=FOD_CURRENT
                ):
                    return cli._plan_overlays(profile, args, self.NS, features)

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
        self.assertIn("config_udfps_sensor_props", plans[2]["values_xml"])

    def test_single_domain_builds_only_that_apk(self) -> None:
        profile, _ = load_profile("pd2172f-a16-crdroid")
        for domain in ("power", "display", "overlay"):
            with tempfile.TemporaryDirectory() as tmp:
                args = self._args(Path(tmp))
                features = ("power", "display", "fod") if domain == "overlay" else (domain,)
                plans = self._plan(profile, args, features)
            names = [p["domain"] for p in plans]
            if domain == "overlay":
                self.assertEqual(names, ["power", "display", "fod"])
            else:
                self.assertEqual(names, [domain])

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
        profile["overlay"] = dict(profile["overlay"], package="dev.gsiadapt.override")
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
            rc = output / "product/etc/init/gsi-adapt-props.rc"
            self.assertTrue(rc.is_file())
            text = rc.read_text(encoding="utf-8")
            self.assertIn("setprop ro.vivo.os.version 6.0", text)
            self.assertIn(
                "setprop persist.sys.phh.include_all_cameras true", text
            )
            self.assertIn("setprop persist.debug.wfd.enable 1", text)
            self.assertIn("setprop persist.vendor.data.mode concurrent", text)
            self.assertIn("setprop ro.telephony.default_network 33,33", text)
            self.assertIn(
                'setprop ro.vivo.product.release.name "iQOO 9 Pro"', text
            )
            self.assertIn(
                'setprop ro.vivo.camera.watermark "iQOO 9 Pro"', text
            )
            self.assertIn(
                "on property:persist.sys.phh.include_all_cameras=false",
                text,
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
            changes = {
                change["key"]: change["target"]
                for change in result["props"]["changes"]
            }
            self.assertEqual(len(changes), 367)
            self.assertEqual(changes["ro.vivo.os.version"], "6.0")
            self.assertEqual(
                changes["persist.sys.phh.include_all_cameras"], "true"
            )
            self.assertEqual(changes["persist.debug.wfd.enable"], "1")
            self.assertEqual(
                changes["ro.build.oem.projects"], "PD2172F_EX PD2172BF_EX"
            )
            self.assertEqual(changes["persist.operator.sv.number"], "80")
            self.assertEqual(changes["ro.vivo.ozo_camera_enable"], "true")
            self.assertNotIn("persist.sys.force_sw_gles", changes)
            self.assertNotIn("ro.bluetooth.library_name", changes)

    def test_props_domain_rejects_missing_section(self) -> None:
        profile, _ = load_profile("pd2172f-a16-crdroid")
        profile = dict(profile)
        profile.pop("props")
        with self.assertRaises(GsiAdaptError):
            cli._selected_parts("props", profile)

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
