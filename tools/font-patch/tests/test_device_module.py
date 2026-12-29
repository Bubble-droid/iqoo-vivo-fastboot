"""Tests for device-backed font-patch sources and Magisk / KernelSU module output."""

from __future__ import annotations

import contextlib
import io
import json
import os
import posixpath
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
from font_patch import device as device_module  # noqa: E402
from font_patch import module as module_module  # noqa: E402
from font_patch import sources as sources_module  # noqa: E402
from font_patch.config import apply_patch, parse_config  # noqa: E402
from font_patch.device import (  # noqa: E402
    AdbClient,
    AdbDevice,
    AdbError,
    DeviceInfo,
    DeviceTree,
    parse_getprop,
)
from font_patch.errors import FontPatchError  # noqa: E402
from font_patch.patch import write_overrides  # noqa: E402
from font_patch.plan import make_plan  # noqa: E402
from font_patch.sfnt import (  # noqa: E402
    MAX_FONT_REVISION,
    parse_faces,
    read_font_revision,
)
from font_patch.sources import PartitionRoot, Source, open_source  # noqa: E402
from font_patch.tree import Entry, open_tree  # noqa: E402
from test_font_patch import (  # noqa: E402
    CUSTOMIZATION_XML,
    _EMPTY_LOG,
    TreeFixture,
    binary_manifest,
    make_font,
)


HIDDEN_XML = CUSTOMIZATION_XML.replace(
    "</fonts-modification>",
    """    <family-list customizationType="new-named-family" name="font-patch-updatable">
        <family>
            <font weight="400" style="normal" postScriptName="GoogleSans-Medium" index="1">GoogleSans-Regular.ttf</font>
        </family>
    </family-list>
</fonts-modification>""",
)


class HiddenMappingTest(unittest.TestCase):
    def test_hidden_mapping_detected_and_preserved_on_rename(self) -> None:
        from font_patch.config import PatchDecision

        config = parse_config(
            "product", "etc/fonts_customization.xml", HIDDEN_XML
        )
        hidden = [ref for ref in config.fonts if ref.hidden_mapping]
        self.assertEqual(len(hidden), 1)
        self.assertEqual(hidden[0].post_script_name, "GoogleSans-Medium")
        self.assertEqual(hidden[0].family_list_name, "font-patch-updatable")
        self.assertEqual(hidden[0].weight, "400")
        self.assertEqual(hidden[0].style, "normal")
        self.assertEqual(hidden[0].index, 1)
        self.assertEqual(
            len([ref for ref in config.fonts if not ref.hidden_mapping]), 2
        )

        text, changed = apply_patch(
            config,
            {
                "GoogleSans-Regular.ttf": PatchDecision(
                    axes=set(),
                    new_filename="Renamed.ttf",
                    remove_index=True,
                )
            },
        )
        self.assertIn("GoogleSans-Regular.ttf", changed)
        patched = parse_config(
            "product", "etc/fonts_customization.xml", text
        )
        hidden = [ref for ref in patched.fonts if ref.hidden_mapping]
        self.assertEqual(len(hidden), 1)
        self.assertEqual(hidden[0].filename, "Renamed.ttf")
        self.assertEqual(hidden[0].post_script_name, "GoogleSans-Medium")
        self.assertEqual(hidden[0].weight, "400")
        self.assertEqual(hidden[0].style, "normal")
        self.assertIsNone(hidden[0].index)
        self.assertEqual(hidden[0].element.text, "Renamed.ttf")

    def test_hidden_mapping_only_font_is_not_a_slot(self) -> None:
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        root = Path(temp_dir.name)
        fixture = TreeFixture(root / "source")
        fixture._write(
            "system/product/fonts/HiddenOnly.ttf", make_font("HiddenOnly")
        )
        fixture._write(
            "system/product/etc/fonts_customization.xml",
            CUSTOMIZATION_XML.replace(
                "</fonts-modification>",
                """    <family-list customizationType="new-named-family" name="font-patch-updatable">
        <family>
            <font weight="400" style="normal" postScriptName="HiddenOnly-Regular">HiddenOnly.ttf</font>
        </family>
    </family-list>
</fonts-modification>""",
            ),
        )
        work = root / "work"
        work.mkdir()
        source = open_source(
            fixture.root,
            None,
            None,
            {"system", "product", "system_ext"},
            work,
            _EMPTY_LOG,
        )
        self.addCleanup(source.close)
        plan = make_plan(
            source=source,
            custom=parse_faces(make_font("Porsche"))[0],
            custom_path=root / "custom.ttf",
            scope="main",
            ttc_mode="wrap",
            include=[],
            exclude=[],
            name_clone=False,
            theme_fonts=False,
            log=_EMPTY_LOG,
        )
        self.assertNotIn(
            "product/fonts/HiddenOnly.ttf",
            {slot.logical_path for slot in plan.slots},
        )


class HiddenMappingUpdatableTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.fixture = TreeFixture(self.root / "source")
        self.fixture.add_updatable_provider()
        self.custom = parse_faces(
            make_font("Porsche", axes=[("wght", 150, 400, 700)])
        )[0]

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _plan(self):
        work = self.root / "work"
        work.mkdir(exist_ok=True)
        source = open_source(
            self.fixture.root,
            None,
            None,
            {"system", "product", "system_ext"},
            work,
            _EMPTY_LOG,
        )
        self.addCleanup(source.close)
        return make_plan(
            source=source,
            custom=self.custom,
            custom_path=self.root / "custom.ttf",
            scope="main",
            ttc_mode="wrap",
            include=[],
            exclude=[],
            name_clone=False,
            theme_fonts=False,
            log=_EMPTY_LOG,
        )

    def _hidden_list(self, names: list[str], family_name: str = "font-patch-updatable") -> str:
        families = "".join(
            "        <family>\n"
            f'            <font weight="400" style="normal" postScriptName="{name}">'
            "GoogleSans-Regular.ttf</font>\n"
            "        </family>\n"
            for name in names
        )
        return (
            f'    <family-list customizationType="new-named-family" name="{family_name}">\n'
            f"{families}"
            "    </family-list>\n"
        )

    def test_existing_hidden_mapping_covers_all_names_idempotently(self) -> None:
        self.fixture._write(
            "system/product/etc/fonts_customization.xml",
            CUSTOMIZATION_XML.replace(
                "</fonts-modification>",
                self._hidden_list(
                    [
                        "Extra-Bold",
                        "GoogleSans-Medium",
                        "GoogleSans-Regular",
                    ]
                )
                + "</fonts-modification>",
            ),
        )
        plan = self._plan()
        self.assertIsNone(plan.updatable_family)
        self.assertEqual(
            plan.updatable_names,
            ["Extra-Bold", "GoogleSans-Medium", "GoogleSans-Regular"],
        )
        output = self.root / "overrides"
        write_overrides(plan, output, force=False, log=_EMPTY_LOG)
        text = (output / "product/etc/fonts_customization.xml").read_text(
            encoding="utf-8"
        )
        patched = parse_config(
            "product", "etc/fonts_customization.xml", text
        )
        hidden_lists = [
            element
            for element in patched.root
            if element.tag == "family-list"
            and element.get("name") == "font-patch-updatable"
        ]
        self.assertEqual(len(hidden_lists), 1)
        mapped = {
            ref.post_script_name: ref.filename
            for ref in patched.fonts
            if ref.hidden_mapping
        }
        self.assertEqual(
            mapped,
            {
                "Extra-Bold": "GoogleSans-Regular.ttf",
                "GoogleSans-Medium": "GoogleSans-Regular.ttf",
                "GoogleSans-Regular": "GoogleSans-Regular.ttf",
            },
        )
        self.assertEqual(
            [ref.post_script_name for ref in patched.fonts if ref.hidden_mapping],
            ["Extra-Bold", "GoogleSans-Medium", "GoogleSans-Regular"],
        )

    def test_existing_hidden_mapping_gets_suffixed_new_family(self) -> None:
        self.fixture._write(
            "system/product/etc/fonts_customization.xml",
            CUSTOMIZATION_XML.replace(
                "</fonts-modification>",
                self._hidden_list(["GoogleSans-Medium"])
                + "</fonts-modification>",
            ),
        )
        plan = self._plan()
        updatable = plan.updatable_family
        self.assertIsNotNone(updatable)
        assert updatable is not None
        self.assertEqual(updatable.family_name, "font-patch-updatable-2")
        self.assertEqual(updatable.post_script_names, ["Extra-Bold"])
        self.assertEqual(updatable.font_filename, "GoogleSans-Regular.ttf")
        output = self.root / "overrides"
        write_overrides(plan, output, force=False, log=_EMPTY_LOG)
        text = (output / "product/etc/fonts_customization.xml").read_text(
            encoding="utf-8"
        )
        patched = parse_config(
            "product", "etc/fonts_customization.xml", text
        )
        lists = {
            element.get("name"): element
            for element in patched.root
            if element.tag == "family-list"
        }
        self.assertIn("font-patch-updatable", lists)
        self.assertIn("font-patch-updatable-2", lists)
        mapped = {
            ref.post_script_name: ref.filename
            for ref in patched.fonts
            if ref.family_list_name == "font-patch-updatable-2"
        }
        self.assertEqual(mapped, {"Extra-Bold": "GoogleSans-Regular.ttf"})


class FakeAdbClient:
    """In-memory read-only ADB transport for device source tests."""

    def __init__(self) -> None:
        self.dirs: set[str] = {"/"}
        self.files: dict[str, bytes] = {}
        self.links: dict[str, str] = {}
        self.archives: dict[str, dict[str, bytes]] = {}
        self.apk_paths: dict[str, list[str]] = {}
        self.listdir_calls: list[str] = []
        self.read_calls: list[str] = []

    @staticmethod
    def _norm(path: str) -> str:
        value = posixpath.normpath(path)
        return value if value.startswith("/") else "/" + value

    def _ensure_parent(self, path: str) -> None:
        parent = posixpath.dirname(path)
        if parent and parent != "/" and parent not in self.dirs:
            self._ensure_parent(parent)
            self.dirs.add(parent)

    def add_dir(self, path: str) -> None:
        path = self._norm(path)
        self._ensure_parent(path)
        self.dirs.add(path)

    def add_file(self, path: str, data: bytes) -> None:
        path = self._norm(path)
        self._ensure_parent(path)
        self.files[path] = bytes(data)

    def add_link(self, path: str, target: str) -> None:
        path = self._norm(path)
        self._ensure_parent(path)
        self.links[path] = target

    def add_archive(self, path: str, members: dict[str, bytes]) -> None:
        self.archives[self._norm(path)] = dict(members)

    def add_package(self, package: str, paths: list[str]) -> None:
        self.apk_paths[package] = list(paths)

    def sync_tree(self, root: Path) -> None:
        for entry in sorted(root.rglob("*")):
            rel = entry.relative_to(root).as_posix()
            path = "/" + rel
            if entry.is_dir():
                self.add_dir(path)
            else:
                self.add_file(path, entry.read_bytes())

    def _follow_link(self, path: str) -> str:
        seen = 0
        while path in self.links:
            seen += 1
            if seen > 40:
                raise FontPatchError("too many symlinks")
            target = self.links[path]
            if target.startswith("/"):
                path = self._norm(target)
            else:
                path = self._norm(
                    posixpath.join(posixpath.dirname(path), target)
                )
        return path

    def listdir(self, path: str) -> dict[str, Entry]:
        path = self._norm(path)
        while path in self.links:
            target = self.links[path]
            next_path = (
                self._norm(target)
                if target.startswith("/")
                else self._norm(posixpath.join(posixpath.dirname(path), target))
            )
            if next_path == path:
                break
            path = next_path
        if path in self.files:
            raise NotADirectoryError(path)
        if path not in self.dirs:
            raise FileNotFoundError(path)
        self.listdir_calls.append(path)
        entries: dict[str, Entry] = {}
        for candidate in (
            set(self.dirs) | set(self.files) | set(self.links)
        ):
            if candidate == "/":
                continue
            if posixpath.dirname(candidate) != path:
                continue
            name = posixpath.basename(candidate)
            if candidate in self.dirs:
                entries[name] = Entry(kind="dir", size=0, mode=0x41ED)
            elif candidate in self.links:
                entries[name] = Entry(
                    kind="symlink", size=0, mode=0xA1FF
                )
            else:
                entries[name] = Entry(
                    kind="file",
                    size=len(self.files[candidate]),
                    mode=0x81A4,
                )
        return entries

    def read_file(self, path: str) -> bytes:
        path = self._follow_link(self._norm(path))
        if path not in self.files:
            raise FileNotFoundError(path)
        self.read_calls.append(path)
        return self.files[path]

    def readlink(self, path: str) -> str | None:
        return self.links.get(self._norm(path))

    def package_apks(self, package: str) -> list[str]:
        return list(self.apk_paths.get(package, []))

    def zip_entries(self, path: str) -> list[str]:
        archive = self.archives.get(self._norm(path))
        if archive is None:
            raise AdbError(f"cannot list APK: {path}")
        return list(archive)

    def zip_member(self, path: str, member: str) -> bytes:
        archive = self.archives.get(self._norm(path))
        if archive is None or member not in archive:
            raise AdbError(f"cannot read APK member: {path}:{member}")
        return archive[member]


def device_source_from_fixture(
    root: Path,
    *,
    info: DeviceInfo | None = None,
    include_product_prefix: str = "system/product",
) -> Source:
    tree = open_tree(root)
    partitions = {
        "system": PartitionRoot("system", tree, "system"),
        "product": PartitionRoot("product", tree, include_product_prefix),
    }
    if info is None:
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
        partitions=partitions,
        device=info,
    )


class DeviceClientTest(unittest.TestCase):
    def test_parse_getprop_and_devices(self) -> None:
        props = parse_getprop(
            "[ro.product.model]: [I2022]\n"
            "[ro.build.version.sdk]: [37]\n"
            "ignored\n"
        )
        self.assertEqual(
            props, {"ro.product.model": "I2022", "ro.build.version.sdk": "37"}
        )
        info = DeviceInfo.from_props(props)
        self.assertEqual(info.label, "I2022")
        self.assertNotIn("serial", info.as_dict())
        self.assertEqual(
            device_module._parse_devices(
                "List of devices attached\n"
                "AAA device usb:1-1 product:x model:I2022 device:2022 transport_id:1\n"
                "BBB offline transport_id:2\n"
            ),
            [
                AdbDevice("AAA", "device", "I2022"),
                AdbDevice("BBB", "offline", ""),
            ],
        )

    def test_select_adb_device(self) -> None:
        usable_a = AdbDevice("AAA", "device", "I2022")
        usable_b = AdbDevice("BBB", "device", "I2022")
        offline = AdbDevice("CCC", "offline", "")
        with mock.patch.dict(os.environ, {}, clear=True):
            with mock.patch.object(
                device_module, "list_adb_devices", return_value=[usable_a]
            ):
                self.assertEqual(device_module.select_adb_device().serial, "AAA")
            with mock.patch.object(
                device_module,
                "list_adb_devices",
                return_value=[usable_a, usable_b],
            ):
                with mock.patch.dict(
                    os.environ, {"ANDROID_SERIAL": "BBB"}
                ) as _env:
                    self.assertEqual(
                        device_module.select_adb_device().serial, "BBB"
                    )
                with self.assertRaises(AdbError) as context:
                    device_module.select_adb_device()
                self.assertIn("multiple adb devices", str(context.exception))
                self.assertEqual(
                    device_module.select_adb_device("AAA").serial, "AAA"
                )
                with self.assertRaises(AdbError):
                    device_module.select_adb_device("NOPE")
            with mock.patch.object(
                device_module, "list_adb_devices", return_value=[offline]
            ):
                with self.assertRaises(AdbError) as context:
                    device_module.select_adb_device()
                self.assertIn("no usable adb device", str(context.exception))
                with self.assertRaises(AdbError) as context:
                    device_module.select_adb_device("CCC")
                self.assertIn("offline", str(context.exception))
            with mock.patch.object(
                device_module, "list_adb_devices", return_value=[]
            ):
                with self.assertRaises(AdbError) as context:
                    device_module.select_adb_device()
                self.assertIn("no online adb device", str(context.exception))

    def _proc(self, code: int = 0, out: bytes = b"", err: bytes = b""):
        return subprocess.CompletedProcess([], code, out, err)

    def test_adb_client_root_probe_and_fallbacks(self) -> None:
        calls: list[str] = []

        def root_run(command: str, timeout: float):
            calls.append(command)
            if command == "id -u":
                return self._proc(0, b"1000\n")
            if command == "su -c 'id -u'":
                return self._proc(0, b"0\n")
            if command.startswith("su -c "):
                return self._proc(0, b"root")
            return self._proc(0, b"direct")

        client = AdbClient("SERIAL")
        with mock.patch.object(client, "_run_adb", side_effect=root_run):
            self.assertEqual(client.shell("echo hi"), b"root")
            self.assertTrue(client.uses_root)
        self.assertEqual(
            calls, ["id -u", "su -c 'id -u'", "su -c 'echo hi'"]
        )

        calls.clear()

        def nonroot_run(command: str, timeout: float):
            calls.append(command)
            if command == "id -u":
                return self._proc(0, b"1000\n")
            if command == "su -c 'id -u'":
                return self._proc(1, b"", b"su: not found")
            return self._proc(0, b"direct")

        client = AdbClient("SERIAL")
        with mock.patch.object(client, "_run_adb", side_effect=nonroot_run):
            self.assertEqual(client.shell("echo hi"), b"direct")
            self.assertFalse(client.uses_root)
        self.assertEqual(
            calls, ["id -u", "su -c 'id -u'", "echo hi"]
        )

        calls.clear()

        def timeout_su(command: str, timeout: float):
            calls.append(command)
            if command == "id -u":
                return self._proc(0, b"1000\n")
            if command == "su -c 'id -u'":
                raise AdbError("adb shell timed out")
            return self._proc(0, b"direct")

        client = AdbClient("SERIAL")
        with mock.patch.object(client, "_run_adb", side_effect=timeout_su):
            self.assertEqual(client.shell("echo hi"), b"direct")
            self.assertFalse(client.uses_root)

        calls.clear()

        def direct_root(command: str, timeout: float):
            calls.append(command)
            if command == "id -u":
                return self._proc(0, b"0\n")
            return self._proc(0, b"direct-root")

        client = AdbClient("SERIAL")
        with mock.patch.object(client, "_run_adb", side_effect=direct_root):
            self.assertEqual(client.shell("echo hi"), b"direct-root")
            self.assertFalse(client.uses_root)
        self.assertEqual(calls, ["id -u", "echo hi"])

    def test_adb_client_error_mapping(self) -> None:
        client = AdbClient("SERIAL")
        client._prepared = True
        with mock.patch.object(
            client,
            "_run_adb",
            return_value=self._proc(
                1, b"", b"cat: /x: No such file or directory"
            ),
        ):
            with self.assertRaises(FileNotFoundError):
                client.read_file("/x")
        with mock.patch.object(
            client,
            "_run_adb",
            return_value=self._proc(1, b"", b"cat: /x: Permission denied"),
        ):
            with self.assertRaises(AdbError):
                client.read_file("/x")
        with mock.patch.object(
            client, "_run_adb", return_value=self._proc(0, b"")
        ):
            self.assertIsNone(client.readlink("/not-a-link"))
        with mock.patch.object(
            client,
            "_run_adb",
            return_value=self._proc(0, b"target\n"),
        ):
            self.assertEqual(client.readlink("/link"), "target")


class DeviceTreeTest(unittest.TestCase):
    def setUp(self) -> None:
        self.client = FakeAdbClient()
        self.client.add_dir("/system/product/fonts")
        self.client.add_dir("/system/fonts")
        self.client.add_file("/system/fonts/Roboto.ttf", b"font-bytes")
        self.client.add_file("/system/etc/fonts.xml", b"<familyset/>")
        self.client.add_link("/product", "/system/product")
        self.tree = DeviceTree(self.client)

    def test_listdir_cache_and_symlinks(self) -> None:
        entries = self.tree.listdir("/system/fonts")
        self.assertIn("Roboto.ttf", entries)
        self.assertEqual(entries["Roboto.ttf"].kind, "file")
        self.assertEqual(entries["Roboto.ttf"].size, len(b"font-bytes"))
        calls = len(self.client.listdir_calls)
        self.assertIs(self.tree.listdir("/system/fonts"), entries)
        self.assertEqual(len(self.client.listdir_calls), calls)

        self.assertTrue(self.tree.is_dir("/product"))
        self.assertEqual(self.tree.stat("/product").kind, "dir")
        self.assertEqual(self.tree.readlink("/product"), "/system/product")
        self.assertIsNone(self.tree.readlink("/system/product"))
        self.assertTrue(self.tree.is_file("/system/fonts/Roboto.ttf"))
        self.assertEqual(
            self.tree.read_file("/system/fonts/Roboto.ttf"), b"font-bytes"
        )
        self.assertFalse(self.tree.exists("/system/missing"))
        with self.assertRaises(FileNotFoundError):
            self.tree.listdir("/system/missing")
        with self.assertRaises(NotADirectoryError):
            self.tree.listdir("/system/fonts/Roboto.ttf")
        self.assertFalse(self.tree.is_file("/system/fonts/Roboto.ttf/child"))
        self.assertFalse(self.tree.is_dir("/system/fonts/Roboto.ttf"))

    def test_symlink_loop_is_rejected(self) -> None:
        self.client.add_link("/system/a", "/system/b")
        self.client.add_link("/system/b", "/system/a")
        with self.assertRaises(FontPatchError):
            self.tree.stat("/system/a")


class DeviceSourceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.fixture = TreeFixture(self.root / "source")

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _client_from_fixture(self) -> FakeAdbClient:
        client = FakeAdbClient()
        client.sync_tree(self.fixture.root)
        client.add_link("/product", "/system/product")
        client.add_link("/system_ext", "/system/system_ext")
        client.add_dir("/system/system_ext/etc")
        client.add_dir("/system/system_ext/fonts")
        return client

    def _device(self, client: FakeAdbClient):
        info = DeviceInfo.from_props(
            {
                "ro.product.model": "I2022",
                "ro.product.device": "2022",
                "ro.product.name": "2022i",
                "ro.build.version.release": "17",
                "ro.build.version.sdk": "37",
                "ro.build.id": "BUILD",
            }
        )
        return DeviceTree(client), info

    def test_open_device_source_maps_symlinked_partitions(self) -> None:
        client = self._client_from_fixture()
        with mock.patch.object(
            sources_module, "open_device", return_value=self._device(client)
        ) as opened:
            source = sources_module.open_device_source(
                "SERIAL", {"system", "product", "system_ext"}, _EMPTY_LOG
            )
        opened.assert_called_once_with("SERIAL")
        self.assertEqual(set(source.partitions), {"system", "product", "system_ext"})
        self.assertEqual(source.partitions["system"].prefix, "system")
        self.assertEqual(source.partitions["product"].prefix, "system/product")
        self.assertEqual(
            source.partitions["system_ext"].prefix, "system/system_ext"
        )
        self.assertIsNotNone(source.device)
        assert source.device is not None
        self.assertEqual(source.device.model, "I2022")
        self.assertFalse(hasattr(source.device, "serial"))
        described = "\n".join(source.describe())
        self.assertIn("connected device", described)
        self.assertIn("I2022 (2022)", described)
        self.assertIn("Android 17 (SDK 37)", described)
        self.assertNotIn("SERIAL", described)

    def test_open_device_source_real_top_level_partitions(self) -> None:
        client = FakeAdbClient()
        client.add_dir("/system/etc")
        client.add_dir("/system/fonts")
        client.add_dir("/product/fonts")
        client.add_dir("/system_ext/fonts")
        with mock.patch.object(
            sources_module, "open_device", return_value=self._device(client)
        ):
            source = sources_module.open_device_source(
                None, {"system", "product", "system_ext"}, _EMPTY_LOG
            )
        self.assertEqual(source.partitions["product"].prefix, "product")
        self.assertEqual(source.partitions["system_ext"].prefix, "system_ext")

    def test_open_device_source_validates_partitions_and_system(self) -> None:
        with mock.patch.object(sources_module, "open_device") as opened:
            with self.assertRaises(FontPatchError):
                sources_module.open_device_source(
                    None, {"product"}, _EMPTY_LOG
                )
        opened.assert_not_called()
        client = FakeAdbClient()
        with mock.patch.object(
            sources_module, "open_device", return_value=self._device(client)
        ):
            with self.assertRaises(FontPatchError) as context:
                sources_module.open_device_source(None, {"system"}, _EMPTY_LOG)
        self.assertIn("/system", str(context.exception))

    def test_device_updatable_and_plan_end_to_end(self) -> None:
        self.fixture.add_updatable_provider()
        client = self._client_from_fixture()
        apk = "/data/app/~~hash/com.example.updater==/base.apk"
        client.add_package("com.example.updater", [apk])
        client.add_archive(
            apk,
            {
                "AndroidManifest.xml": binary_manifest("com.example.updater"),
                "assets/GoogleSans-Regular.ttf": make_font("GoogleSans"),
                "assets/GoogleSans-Medium.ttf": make_font(
                    "GoogleSans", extra_names={6: "GoogleSans-Medium"}
                ),
                "assets/Extra-Bold.ttf": make_font(
                    "Extra", extra_names={6: "Extra-Bold"}
                ),
                "assets/Broken.ttf": b"not a font",
            },
        )
        client.add_package("com.example.other", [])
        with mock.patch.object(
            sources_module, "open_device", return_value=self._device(client)
        ):
            source = sources_module.open_device_source(
                None, {"system", "product", "system_ext"}, _EMPTY_LOG
            )
        self.addCleanup(source.close)
        custom = parse_faces(
            make_font("Porsche", axes=[("wght", 150, 400, 700)])
        )[0]
        plan = make_plan(
            source=source,
            custom=custom,
            custom_path=self.root / "custom.ttf",
            scope="main",
            ttc_mode="wrap",
            include=[],
            exclude=[],
            name_clone=False,
            theme_fonts=False,
            log=_EMPTY_LOG,
        )
        self.assertEqual(
            plan.updatable_names,
            ["Extra-Bold", "GoogleSans-Medium", "GoogleSans-Regular"],
        )
        self.assertIsNotNone(plan.updatable_family)
        assert plan.updatable_family is not None
        self.assertEqual(
            plan.updatable_family.config_key,
            "product/etc/fonts_customization.xml",
        )
        self.assertEqual(
            plan.updatable_family.post_script_names,
            ["Extra-Bold", "GoogleSans-Medium"],
        )
        self.assertIn(
            "assets/Extra-Bold.ttf", client.zip_entries(apk)
        )
        output = self.root / "overrides"
        write_overrides(plan, output, force=False, log=_EMPTY_LOG)
        text = (output / "product/etc/fonts_customization.xml").read_text(
            encoding="utf-8"
        )
        self.assertIn('name="font-patch-updatable"', text)
        self.assertIn('postScriptName="Extra-Bold"', text)

    def test_device_updatable_warns_on_missing_apk_paths(self) -> None:
        self.fixture._write(
            "system/etc/permissions/privapp-permissions-test.xml",
            """<?xml version="1.0" encoding="utf-8"?>
<permissions>
    <privapp-permissions package="com.example.missing">
        <permission name="android.permission.UPDATE_FONTS"/>
    </privapp-permissions>
    <privapp-permissions package="com.example.updater">
        <permission name="android.permission.UPDATE_FONTS"/>
    </privapp-permissions>
</permissions>
""",
        )
        client = self._client_from_fixture()
        apk = "/data/app/updater/base.apk"
        client.add_package("com.example.missing", ["/data/app/missing/base.apk"])
        client.add_package("com.example.updater", [apk])
        client.add_archive(
            apk,
            {
                "assets/GoogleSans-Medium.ttf": make_font(
                    "GoogleSans", extra_names={6: "GoogleSans-Medium"}
                )
            },
        )
        tree = DeviceTree(client)
        info = self._device(client)[1]
        source = Source(
            kind="connected device (test)",
            partitions={
                "system": PartitionRoot("system", tree, "system"),
                "product": PartitionRoot("product", tree, "system/product"),
            },
            device=info,
        )
        from font_patch.updatable import discover_updatable_font_names

        log = mock.MagicMock()
        names = discover_updatable_font_names(source, log)
        self.assertEqual(names, ["GoogleSans-Medium"])
        log.warn.assert_called()



class ModuleTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.fixture = TreeFixture(self.root / "source")
        self.custom = parse_faces(
            make_font("Porsche", axes=[("wght", 150, 400, 700)])
        )[0]

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _plan(self, custom=None, ttc_mode="wrap"):
        source = device_source_from_fixture(self.fixture.root)
        self.addCleanup(source.close)
        return make_plan(
            source=source,
            custom=custom or self.custom,
            custom_path=self.root / "custom.ttf",
            scope="main",
            ttc_mode=ttc_mode,
            include=[],
            exclude=[],
            name_clone=False,
            theme_fonts=False,
            log=_EMPTY_LOG,
        )

    def _module_plan(self, plan, target=None, module_id=None, author="Test Author"):
        return module_module.plan_module(
            plan,
            target or self.root / "out" / "font-module.zip",
            module_id,
            author,
            REPO_ROOT,
        )

    def test_plan_module_metadata_and_paths(self) -> None:
        plan = self._plan()
        module_plan = self._module_plan(plan, module_id="custom_id-1")
        metadata = module_plan.metadata
        self.assertEqual(metadata.id, "custom_id-1")
        self.assertEqual(metadata.name, "Font Patch: Porsche (I2022)")
        self.assertEqual(metadata.version, "0.1.0")
        self.assertEqual(metadata.version_code, 100)
        self.assertEqual(metadata.author, "Test Author")
        self.assertIn("I2022 (2022)", metadata.description)
        self.assertNotIn("<owner>", metadata.description)
        self.assertEqual(
            module_plan.prefixes,
            {"system": "system", "product": "system/product"},
        )
        config_paths = {
            entry.logical: entry.path for entry in module_plan.configs
        }
        target_paths = {
            entry.logical: entry.path for entry in module_plan.targets
        }
        self.assertEqual(
            target_paths["system/fonts/Roboto-Regular.ttf"],
            "system/fonts/Roboto-Regular.ttf",
        )
        self.assertEqual(
            target_paths["product/fonts/GoogleSans-Regular.ttf"],
            "system/product/fonts/GoogleSans-Regular.ttf",
        )
        self.assertEqual(
            config_paths["product/etc/fonts_customization.xml"],
            "system/product/etc/fonts_customization.xml",
        )
        self.assertEqual(
            module_plan.font.logical, "system/fonts/NotoSansCJK-Regular.ttc"
        )
        self.assertEqual(module_plan.font.path, "font-patch.ttc")
        self.assertEqual(
            module_plan.font_list.decode().splitlines(),
            sorted(target.path for target in module_plan.targets),
        )
        self.assertIn(
            'ln "$_fp_font_src" "$_fp_dest"',
            module_plan.common_script.decode(),
        )
        self.assertIn("sha256_file", module_plan.common_script.decode())
        self.assertIn(
            'COMMON_SCRIPT=common.sh',
            module_plan.installer.decode(),
        )
        self.assertIn(
            '. "$MODPATH/$COMMON_SCRIPT"',
            module_plan.installer.decode(),
        )
        self.assertIn(
            '. "$MODDIR/$COMMON_SCRIPT"',
            module_plan.boot_script.decode(),
        )
        self.assertIn(
            "sha256_file",
            module_plan.boot_script.decode(),
        )
        self.assertIn(
            "link_font_targets",
            module_plan.boot_script.decode(),
        )
        self.assertIn("id=custom_id-1\n", module_plan.module_prop.decode())
        self.assertIn(
            "author=Test Author\n", module_plan.module_prop.decode()
        )
        self.assertNotIn("<owner>", module_plan.module_prop.decode())
        readme = module_plan.readme.decode()
        self.assertIn("custom_id-1", readme)
        self.assertIn("system/product", readme)
        self.assertIn("Magisk", readme)
        self.assertIn("KernelSU", readme)
        self.assertIn("/system/product", readme)
        self.assertIn("common.sh", readme)
        self.assertIn("customize.sh", readme)
        self.assertIn("post-fs-data.sh", readme)
        self.assertIn("fonts.list", readme)
        self.assertIn("font.sha256", readme)
        self.assertIn("硬链接", readme)
        self.assertIn("更换字体", readme)
        self.assertIn("font-patch.ttc", readme)
        self.assertNotIn("<owner>", readme)
        dry = module_plan.as_dict(True)
        self.assertTrue(dry["dry_run"])
        self.assertEqual(dry["id"], "custom_id-1")
        self.assertEqual(
            dry["partitions"], {"product": "/system/product", "system": "/system"}
        )
        self.assertEqual(dry["font"]["path"], "font-patch.ttc")
        self.assertEqual(
            {item["path"] for item in dry["targets"]},
            set(target_paths.values()),
        )
        planned = {item["path"] for item in dry["files"]}
        self.assertEqual(planned, set(module_plan.planned_paths()))
        self.assertIn("module.prop", planned)
        self.assertIn("README.md", planned)
        self.assertIn("common.sh", planned)
        self.assertIn("customize.sh", planned)
        self.assertIn("post-fs-data.sh", planned)
        self.assertIn("fonts.list", planned)
        self.assertIn("font-patch.ttc", planned)
        self.assertNotIn("system/fonts/Roboto-Regular.ttf", planned)

    def test_write_module_zip_and_force(self) -> None:
        import hashlib
        import stat as stat_module

        plan = self._plan()
        module_plan = self._module_plan(plan)
        output = self.root / "overrides"
        report = write_overrides(plan, output, force=False, log=_EMPTY_LOG)
        result = module_module.write_module(
            module_plan, output, report, force=False, log=_EMPTY_LOG
        )
        target = module_plan.target
        self.assertTrue(target.is_file())
        self.assertEqual(stat_module.S_IMODE(target.stat().st_mode), 0o644)
        self.assertEqual(
            result.sha256,
            hashlib.sha256(target.read_bytes()).hexdigest(),
        )
        with zipfile.ZipFile(target) as archive:
            names = archive.namelist()
            self.assertEqual(names[:2], ["module.prop", "README.md"])
            self.assertEqual(set(names), set(module_plan.planned_paths()))
            self.assertEqual(len(names), len(set(names)))
            self.assertIsNone(archive.testzip())
            self.assertEqual(archive.read("module.prop"), module_plan.module_prop)
            self.assertEqual(archive.read("README.md"), module_plan.readme)
            self.assertEqual(
                archive.read("common.sh"), module_plan.common_script
            )
            self.assertEqual(archive.read("customize.sh"), module_plan.installer)
            self.assertEqual(
                archive.read("post-fs-data.sh"), module_plan.boot_script
            )
            self.assertEqual(archive.read("fonts.list"), module_plan.font_list)
            for script_name in ("common.sh", "customize.sh", "post-fs-data.sh"):
                self.assertEqual(
                    (archive.getinfo(script_name).external_attr >> 16) & 0o777,
                    0o755,
                )
            font_data = archive.read(module_plan.font.path)
            self.assertEqual(
                font_data, (output / module_plan.font.logical).read_bytes()
            )
            self.assertEqual(
                read_font_revision(font_data), MAX_FONT_REVISION
            )
            self.assertGreaterEqual(len(parse_faces(font_data)), 2)
            font_entries = [
                name
                for name in names
                if name.lower().endswith((".ttf", ".otf", ".ttc"))
            ]
            self.assertEqual(font_entries, [module_plan.font.path])
            for entry in module_plan.configs:
                self.assertEqual(
                    archive.read(entry.path),
                    (output / entry.logical).read_bytes(),
                )
            for target_entry in module_plan.targets:
                self.assertNotIn(target_entry.path, names)
        payload = result.as_dict()
        self.assertFalse(payload["dry_run"])
        self.assertEqual(payload["sha256"], result.sha256)
        self.assertEqual(
            len(payload["files"]), len(module_plan.planned_paths())
        )
        self.assertTrue(all(item["sha256"] for item in payload["files"]))

        # Simulate Magisk / KernelSU running customize.sh with MODPATH set.
        install_dir = self.root / "installed-module"
        install_dir.mkdir()
        with zipfile.ZipFile(target) as archive:
            for name in (
                "common.sh",
                "customize.sh",
                "post-fs-data.sh",
                "fonts.list",
                module_plan.font.path,
            ):
                destination = install_dir / name
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(archive.read(name))
        shell = shutil.which("sh")
        if shell:
            env = {**os.environ, "MODPATH": str(install_dir)}
            proc = subprocess.run(
                [shell, str(install_dir / "customize.sh")],
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn(
                f"created {len(module_plan.targets)} font hardlink(s)",
                proc.stdout,
            )
            source_font = install_dir / module_plan.font.path
            source_inode = source_font.stat().st_ino
            for target_entry in module_plan.targets:
                installed = install_dir / target_entry.path
                self.assertTrue(installed.is_file(), target_entry.path)
                self.assertEqual(installed.stat().st_ino, source_inode)
                self.assertEqual(installed.read_bytes(), font_data)
            checksum_file = install_dir / "font.sha256"
            self.assertEqual(
                checksum_file.read_text().strip(),
                hashlib.sha256(font_data).hexdigest(),
            )

            # Unchanged packaged font: post-fs-data.sh leaves links untouched.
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

            # Replace the single packaged font by rename, breaking hardlinks.
            new_data = make_font("Replacement")
            replacement = install_dir / "replacement.tmp"
            replacement.write_bytes(new_data)
            os.replace(replacement, source_font)
            first_target.unlink()
            proc = subprocess.run(
                [shell, str(install_dir / "post-fs-data.sh")],
                env=boot_env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            new_inode = source_font.stat().st_ino
            self.assertNotEqual(new_inode, source_inode)
            for target_entry in module_plan.targets:
                installed = install_dir / target_entry.path
                self.assertTrue(installed.is_file(), target_entry.path)
                self.assertEqual(installed.stat().st_ino, new_inode)
                self.assertEqual(installed.read_bytes(), new_data)
            self.assertEqual(
                checksum_file.read_text().strip(),
                hashlib.sha256(new_data).hexdigest(),
            )

        with self.assertRaises(FontPatchError) as context:
            module_module.write_module(
                module_plan, output, report, force=False, log=_EMPTY_LOG
            )
        self.assertIn("already exists", str(context.exception))
        result_again = module_module.write_module(
            module_plan, output, report, force=True, log=_EMPTY_LOG
        )
        self.assertEqual(result_again.sha256, result.sha256)

    def test_module_ttc_reference_packages_single_sfnt(self) -> None:
        plan = self._plan(ttc_mode="reference")
        module_plan = self._module_plan(plan)
        self.assertEqual(module_plan.font.path, "font-patch.ttf")
        target_logicals = {target.logical for target in module_plan.targets}
        self.assertIn("system/fonts/NotoSansCJK-Regular.ttf", target_logicals)
        self.assertFalse(any(item.endswith(".ttc") for item in target_logicals))
        output = self.root / "overrides-reference"
        report = write_overrides(plan, output, force=False, log=_EMPTY_LOG)
        module_module.write_module(
            module_plan, output, report, force=False, log=_EMPTY_LOG
        )
        with zipfile.ZipFile(module_plan.target) as archive:
            font_entries = [
                name
                for name in archive.namelist()
                if name.lower().endswith((".ttf", ".otf", ".ttc"))
            ]
            self.assertEqual(font_entries, ["font-patch.ttf"])
            data = archive.read("font-patch.ttf")
            self.assertEqual(read_font_revision(data), MAX_FONT_REVISION)
            self.assertEqual(len(parse_faces(data)), 1)

    def test_write_module_rejects_mismatched_or_changed_overrides(self) -> None:
        from font_patch.patch import WriteReport

        plan = self._plan()
        module_plan = self._module_plan(plan)
        output = self.root / "overrides"
        report = write_overrides(plan, output, force=False, log=_EMPTY_LOG)
        with self.assertRaises(FontPatchError) as context:
            module_module.write_module(
                module_plan, output, WriteReport(), force=False, log=_EMPTY_LOG
            )
        self.assertIn("does not match", str(context.exception))
        self.assertFalse(module_plan.target.exists())

        font_path = output / "system/fonts/Roboto-Regular.ttf"
        font_path.write_bytes(font_path.read_bytes() + b"tamper")
        with self.assertRaises(FontPatchError) as context:
            module_module.write_module(
                module_plan, output, report, force=False, log=_EMPTY_LOG
            )
        self.assertIn("changed after writing", str(context.exception))
        self.assertFalse(module_plan.target.exists())
        if module_plan.target.parent.exists():
            self.assertEqual(
                list(module_plan.target.parent.glob(".*.tmp")), []
            )

    def test_check_module_target(self) -> None:
        root = self.root / "targets"
        root.mkdir()
        output = self.root / "overrides"
        output.mkdir()
        target = root / "module.zip"
        target.write_bytes(b"old")
        module_module.check_module_target(target, output, False, dry_run=True)
        with self.assertRaises(FontPatchError) as context:
            module_module.check_module_target(target, output, False, dry_run=False)
        self.assertIn("already exists", str(context.exception))
        module_module.check_module_target(target, output, True, dry_run=False)
        module_module.check_module_target(target, None, True, dry_run=False)
        with self.assertRaises(FontPatchError) as context:
            module_module.check_module_target(target, None, False, dry_run=False)
        self.assertIn("already exists", str(context.exception))
        with self.assertRaises(FontPatchError) as context:
            module_module.check_module_target(
                output / "module.zip", output, False, dry_run=True
            )
        self.assertIn("outside --output", str(context.exception))
        link = root / "link.zip"
        link.symlink_to(target)
        with self.assertRaises(FontPatchError):
            module_module.check_module_target(link, output, True, dry_run=True)
        directory = root / "directory.zip"
        directory.mkdir()
        with self.assertRaises(FontPatchError):
            module_module.check_module_target(directory, output, True, dry_run=True)

    def test_plan_module_rejects_bad_inputs(self) -> None:
        plan = self._plan()
        with self.assertRaises(FontPatchError) as context:
            self._module_plan(plan, module_id="1bad")
        self.assertIn("invalid module id", str(context.exception))
        with self.assertRaises(FontPatchError):
            self._module_plan(plan, module_id="a")
        with self.assertRaises(FontPatchError) as context:
            self._module_plan(plan, author="<owner>")
        self.assertIn("<owner>", str(context.exception))
        owner_plan = self._plan(custom=parse_faces(make_font("<owner>"))[0])
        with self.assertRaises(FontPatchError) as context:
            self._module_plan(owner_plan)
        self.assertIn("<owner>", str(context.exception))
        clone_plan = self._plan()
        clone_plan.name_clone = True
        with self.assertRaises(FontPatchError) as context:
            self._module_plan(clone_plan)
        self.assertIn("--name-clone", str(context.exception))
        plan.source.device = None
        offline_plan = self._module_plan(plan)
        self.assertEqual(offline_plan.metadata.id, "fontpatch_porsche")
        self.assertEqual(offline_plan.metadata.name, "Font Patch: Porsche")
        self.assertIn("generated offline", offline_plan.metadata.description)
        readme = offline_plan.readme.decode()
        self.assertIn("离线来源", readme)
        self.assertNotIn("--from-device", readme)

    def test_module_helpers(self) -> None:
        self.assertEqual(module_module._version_code("0.1.0"), 100)
        self.assertEqual(module_module._version_code("1.2.3"), 10203)
        info = DeviceInfo.from_props({"ro.product.device": "2022"})
        self.assertEqual(module_module.derive_module_id(info, None), "fontpatch_2022")
        self.assertEqual(
            module_module.derive_module_id(
                DeviceInfo(device="PD-2172F"), None
            ),
            "fontpatch_pd-2172f",
        )
        self.assertEqual(
            module_module.derive_module_id(
                DeviceInfo(device="BAD SPACE!"), None
            ),
            "fontpatch_bad_space",
        )
        self.assertEqual(
            module_module.derive_module_id(
                DeviceInfo(device="2022"), "My.Id_1-x"
            ),
            "My.Id_1-x",
        )
        for invalid in ("1abc", "a", "bad space", ""):
            with self.assertRaises(FontPatchError):
                module_module.derive_module_id(DeviceInfo(device="2022"), invalid)
        self.assertEqual(
            module_module._map_logical(
                {"product": "system/product"}, "product/etc/fonts.xml"
            ),
            "system/product/etc/fonts.xml",
        )
        self.assertEqual(
            module_module._map_logical(
                {"product": "product"}, "product/etc/fonts.xml"
            ),
            "product/etc/fonts.xml",
        )
        with self.assertRaises(FontPatchError):
            module_module._map_logical({"product": "product"}, "vendor/etc/fonts.xml")
        for bad in ("/abs", "a/../b", "a//b", "a/b/", "a\\b"):
            with self.assertRaises(FontPatchError):
                module_module._validate_module_path(bad)
        for url, expected in (
            ("git@github.com:Owner/repo.git", "Owner"),
            ("https://github.com/Owner/repo.git/", "Owner"),
            ("ssh://git@host/Owner/repo", "Owner"),
        ):
            self.assertEqual(module_module._owner_from_remote(url), expected)

    def test_derive_module_author(self) -> None:
        def fake_git(remote: str, user: str):
            def run(_root, *args):
                if args[-1] == "remote.origin.url":
                    return remote
                if args[-1] == "user.name":
                    return user
                return ""

            return run

        with mock.patch.object(
            module_module,
            "_git_output",
            side_effect=fake_git("git@github.com:Owner/repo.git", "User Name"),
        ) as git_mock:
            self.assertEqual(
                module_module.derive_module_author(REPO_ROOT, None), "Owner"
            )
            git_mock.assert_called()
        with mock.patch.object(
            module_module,
            "_git_output",
            side_effect=fake_git("", " User Name "),
        ) as git_mock:
            self.assertEqual(
                module_module.derive_module_author(REPO_ROOT, None), "User Name"
            )
        with mock.patch.object(
            module_module, "_git_output", side_effect=AssertionError("no git")
        ):
            self.assertEqual(
                module_module.derive_module_author(REPO_ROOT, "Override"), "Override"
            )
        with mock.patch.object(
            module_module, "_git_output", return_value="<owner>"
        ):
            with self.assertRaises(FontPatchError):
                module_module.derive_module_author(REPO_ROOT, "<owner>")
        with mock.patch.object(module_module, "_git_output", return_value=""):
            with self.assertRaises(FontPatchError) as context:
                module_module.derive_module_author(REPO_ROOT, None)
            self.assertIn("--module-author", str(context.exception))


class OfflineModuleTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.fixture = TreeFixture(self.root / "source")
        self.custom = parse_faces(
            make_font("Porsche", axes=[("wght", 150, 400, 700)])
        )[0]

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _plan(self):
        work = self.root / "work"
        work.mkdir(exist_ok=True)
        source = open_source(
            self.fixture.root,
            None,
            None,
            {"system", "product", "system_ext"},
            work,
            _EMPTY_LOG,
        )
        self.addCleanup(source.close)
        return source, make_plan(
            source=source,
            custom=self.custom,
            custom_path=self.root / "custom.ttf",
            scope="main",
            ttc_mode="wrap",
            include=[],
            exclude=[],
            name_clone=False,
            theme_fonts=False,
            log=_EMPTY_LOG,
        )

    def test_offline_tree_metadata_zip_and_scripts(self) -> None:
        import hashlib

        self.fixture._write(
            "system/build.prop",
            "\n".join(
                [
                    "ro.product.model=I2022",
                    "ro.product.device=2022",
                    "ro.product.name=2022i",
                    "ro.product.manufacturer=vivo",
                    "ro.product.brand=iQOO",
                    "ro.build.version.release=17",
                    "ro.build.version.sdk=37",
                    "ro.build.id=CP2A.260605.016",
                    "ro.build.display.id=CP2A.260605.016 release-keys",
                ]
            )
            + "\n",
        )
        source, plan = self._plan()
        self.assertIsNone(source.device)
        self.assertIsNotNone(source.build_info)
        assert source.build_info is not None
        self.assertEqual(source.build_info.model, "I2022")
        self.assertEqual(source.build_info.device, "2022")
        target = self.root / "out" / "font-module.zip"
        module_plan = module_module.plan_module(
            plan, target, None, "Test Author", REPO_ROOT
        )
        metadata = module_plan.metadata
        self.assertEqual(metadata.id, "fontpatch_2022")
        self.assertEqual(metadata.name, "Font Patch: Porsche (I2022)")
        self.assertIn("I2022 (2022)", metadata.description)
        self.assertIn("generated offline", metadata.description)
        self.assertNotIn("connected device", metadata.description)
        readme = module_plan.readme.decode()
        self.assertIn("- 来源：I2022 (2022)（离线来源）", readme)
        self.assertIn("--ota ... --gsi ... --module-zip", readme)
        self.assertNotIn("--from-device", readme)

        output = self.root / "overrides"
        report = write_overrides(plan, output, force=False, log=_EMPTY_LOG)
        result = module_module.write_module(
            module_plan, output, report, force=False, log=_EMPTY_LOG
        )
        self.assertEqual(
            result.sha256, hashlib.sha256(target.read_bytes()).hexdigest()
        )
        with zipfile.ZipFile(target) as archive:
            self.assertEqual(set(archive.namelist()), set(module_plan.planned_paths()))
            self.assertIsNone(archive.testzip())
            prop = archive.read("module.prop").decode()
            self.assertIn("id=fontpatch_2022\n", prop)
            self.assertIn("name=Font Patch: Porsche (I2022)\n", prop)
            self.assertIn("author=Test Author\n", prop)
            self.assertIn("generated offline", prop)
            self.assertEqual(
                archive.read("fonts.list"), module_plan.font_list
            )
            self.assertNotIn("system/fonts/Roboto-Regular.ttf", archive.namelist())
            self.assertEqual(
                archive.getinfo("customize.sh").external_attr >> 16 & 0o777,
                0o755,
            )
            for name in ("common.sh", "customize.sh", "post-fs-data.sh", "fonts.list"):
                self.assertEqual(
                    archive.getinfo(name).external_attr >> 16 & 0o777,
                    0o755 if name.endswith(".sh") else 0o644,
                )

        shell = shutil.which("sh")
        if shell:
            install_dir = self.root / "installed-module"
            install_dir.mkdir()
            with zipfile.ZipFile(target) as archive:
                for name in (
                    "common.sh",
                    "customize.sh",
                    "post-fs-data.sh",
                    "fonts.list",
                    module_plan.font.path,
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
            source_font = install_dir / module_plan.font.path
            for entry in module_plan.targets:
                installed = install_dir / entry.path
                self.assertTrue(installed.is_file(), entry.path)
                self.assertEqual(
                    installed.stat().st_ino, source_font.stat().st_ino
                )

    def test_offline_without_props_fallback_and_overrides(self) -> None:
        source, plan = self._plan()
        self.assertIsNone(source.device)
        self.assertIsNone(source.build_info)
        target = self.root / "out" / "font-module.zip"
        fallback = module_module.plan_module(
            plan, target, None, "Test Author", REPO_ROOT
        )
        self.assertEqual(fallback.metadata.id, "fontpatch_porsche")
        self.assertEqual(fallback.metadata.name, "Font Patch: Porsche")
        self.assertIn("generated offline", fallback.metadata.description)
        self.assertNotIn("Android device", fallback.metadata.description)
        fallback_readme = fallback.readme.decode()
        self.assertIn("未读取到设备属性", fallback_readme)
        self.assertNotIn("Android device", fallback_readme)
        self.assertNotIn("--from-device", fallback_readme)

        override = module_module.plan_module(
            plan, target, "custom_offline", "Someone Else", REPO_ROOT
        )
        self.assertEqual(override.metadata.id, "custom_offline")
        self.assertEqual(override.metadata.author, "Someone Else")
        self.assertIn("id=custom_offline\n", override.module_prop.decode())
        self.assertIn("author=Someone Else\n", override.module_prop.decode())


class CliDeviceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.fixture = TreeFixture(self.root / "source")
        self.font = self.root / "custom.ttf"
        self.font.write_bytes(make_font("Porsche", axes=[("wght", 150, 400, 700)]))
        self.output = self.root / "overrides"
        self.work = self.root / "work"
        self.module_zip = self.root / "out" / "font-module.zip"
        self.report = self.root / "report.json"

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def run_cli_split(self, *args: str) -> tuple[int, str, str]:
        stdout = io.StringIO()
        stderr = io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = cli.main(list(args))
        return code, stdout.getvalue(), stderr.getvalue()

    def _fake_open_device(self, calls: list[dict]):
        def opener(serial, partitions, log):
            calls.append({"serial": serial, "partitions": set(partitions)})
            log.info("  inspecting mock device")
            source = device_source_from_fixture(self.fixture.root)
            if "product" not in partitions:
                source.partitions.pop("product", None)
            return source

        return opener

    def _base_args(self) -> list[str]:
        return [
            "--font",
            str(self.font),
            "--output",
            str(self.output),
            "--work-dir",
            str(self.work),
        ]

    def test_option_validation(self) -> None:
        self.fixture_bad = self.fixture.root
        cases = [
            (
                ["--from-device", "--source", str(self.fixture.root)],
                "--from-device cannot",
            ),
            (
                ["--from-device", "--ota", str(self.fixture.root)],
                "--from-device cannot",
            ),
            (
                ["--from-device", "--name-clone", "--module-zip", str(self.module_zip)],
                "cannot be combined with --name-clone",
            ),
            (
                ["--from-device", "--module-id", "foo"],
                "require --module-zip",
            ),
            (
                ["--from-device", "--module-author", "Someone"],
                "require --module-zip",
            ),
            (
                [
                    "--from-device",
                    "--module-zip",
                    str(self.output / "module.zip"),
                ],
                "outside --output",
            ),
            (
                [
                    "--from-device",
                    "--module-zip",
                    str(self.module_zip),
                    "--report",
                    str(self.module_zip),
                ],
                "same file",
            ),
        ]
        for extra, expected in cases:
            with self.subTest(expected=expected):
                with mock.patch.object(
                    cli,
                    "open_device_source",
                    side_effect=AssertionError("device should not be opened"),
                ):
                    code, stdout, stderr = self.run_cli_split(
                        *self._base_args(), *extra
                    )
                self.assertEqual(code, 2, stdout + stderr)
                self.assertIn(expected, stderr)
        with mock.patch.object(
            cli,
            "open_device_source",
            side_effect=AssertionError("device should not be opened"),
        ):
            code, stdout, stderr = self.run_cli_split(
                "--font", str(self.font), "--from-device"
            )
        self.assertEqual(code, 2, stdout + stderr)
        self.assertIn(
            "--output is required unless --module-zip is given", stderr
        )
        self.assertFalse(self.output.exists())
        self.assertFalse(self.module_zip.exists())

    def test_device_dry_run_json_with_module(self) -> None:
        calls: list[dict] = []
        with mock.patch.object(
            cli,
            "open_device_source",
            side_effect=self._fake_open_device(calls),
        ):
            code, stdout, stderr = self.run_cli_split(
                *self._base_args(),
                "--from-device",
                "--dry-run",
                "--json",
                "--module-zip",
                str(self.module_zip),
                "--module-id",
                "custom_id",
                "--module-author",
                "Test Author",
                "--report",
                str(self.report),
            )
        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(calls[0]["serial"], None)
        self.assertIn("inspecting mock device", stderr)
        payload = json.loads(stdout)
        self.assertTrue(payload["dry_run"])
        self.assertNotIn("SERIAL", stdout)
        self.assertNotIn("serial", json.dumps(payload))
        self.assertEqual(payload["source"]["device"]["model"], "I2022")
        self.assertEqual(payload["source"]["device"]["device"], "2022")
        self.assertEqual(
            payload["source"]["partitions"], ["product", "system"]
        )
        module = payload["module"]
        self.assertTrue(module["dry_run"])
        self.assertEqual(module["id"], "custom_id")
        self.assertEqual(module["author"], "Test Author")
        self.assertEqual(module["version"], "0.1.0")
        self.assertEqual(module["version_code"], 100)
        self.assertEqual(
            module["partitions"],
            {"system": "/system", "product": "/system/product"},
        )
        paths = {item["path"] for item in module["files"]}
        self.assertIn("module.prop", paths)
        self.assertIn("README.md", paths)
        self.assertIn("common.sh", paths)
        self.assertIn("customize.sh", paths)
        self.assertIn("post-fs-data.sh", paths)
        self.assertIn("fonts.list", paths)
        self.assertIn("font-patch.ttc", paths)
        self.assertIn("system/product/etc/fonts_customization.xml", paths)
        self.assertNotIn("system/product/fonts/GoogleSans-Regular.ttf", paths)
        target_paths = {item["path"] for item in module["targets"]}
        self.assertIn("system/product/fonts/GoogleSans-Regular.ttf", target_paths)
        self.assertEqual(module["font"]["path"], "font-patch.ttc")
        self.assertFalse(any(path.startswith("product/") for path in paths))
        self.assertFalse(self.output.exists())
        self.assertFalse(self.module_zip.exists())
        self.assertTrue(self.report.is_file())
        self.assertEqual(json.loads(self.report.read_text()), payload)

    def test_device_module_write_and_force(self) -> None:
        import hashlib

        self.fixture.add_updatable_provider()
        calls: list[dict] = []
        serial = "FAKE-SERIAL-999"
        with mock.patch.object(
            cli,
            "open_device_source",
            side_effect=self._fake_open_device(calls),
        ):
            code, stdout, stderr = self.run_cli_split(
                *self._base_args(),
                "--from-device",
                serial,
                "--module-zip",
                str(self.module_zip),
                "--module-author",
                "Test Author",
                "--report",
                str(self.report),
            )
        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(calls[0]["serial"], serial)
        self.assertIn("=== output ===", stdout)
        self.assertIn("=== module ===", stdout)
        self.assertIn("fontpatch_2022", stdout)
        self.assertIn("install: Magisk Manager / KernelSU Manager", stdout)
        self.assertTrue(self.output.is_dir())
        self.assertTrue(self.module_zip.is_file())
        payload = json.loads(self.report.read_text())
        self.assertFalse(payload["dry_run"])
        self.assertEqual(payload["source"]["device"]["model"], "I2022")
        self.assertNotIn(serial, self.report.read_text())
        self.assertEqual(payload["module"]["id"], "fontpatch_2022")
        self.assertEqual(payload["module"]["author"], "Test Author")
        self.assertFalse(payload["module"]["dry_run"])
        self.assertEqual(
            payload["module"]["sha256"],
            hashlib.sha256(self.module_zip.read_bytes()).hexdigest(),
        )
        module_files = {
            item["path"]: item for item in payload["module"]["files"]
        }
        with zipfile.ZipFile(self.module_zip) as archive:
            names = archive.namelist()
            self.assertEqual(names[:2], ["module.prop", "README.md"])
            self.assertEqual(set(names), set(module_files))
            self.assertIsNone(archive.testzip())
            font_path = payload["module"]["font"]["path"]
            root_names = {
                "module.prop",
                "README.md",
                "common.sh",
                "customize.sh",
                "post-fs-data.sh",
                "fonts.list",
                font_path,
            }
            self.assertTrue(
                all(name in root_names or name.startswith("system/") for name in names)
            )
            font_entries = [
                name
                for name in names
                if name.lower().endswith((".ttf", ".otf", ".ttc"))
            ]
            self.assertEqual(font_entries, [font_path])
            prop = archive.read("module.prop").decode("utf-8")
            self.assertIn("id=fontpatch_2022\n", prop)
            self.assertIn("name=Font Patch: Porsche (I2022)\n", prop)
            self.assertIn("version=0.1.0\n", prop)
            self.assertIn("versionCode=100\n", prop)
            self.assertIn("author=Test Author\n", prop)
            self.assertIn("I2022 (2022)", prop)
            self.assertNotIn("<owner>", prop)
            self.assertNotIn(serial, prop)
            readme = archive.read("README.md").decode("utf-8")
            self.assertIn("fontpatch_2022", readme)
            self.assertIn("Magisk", readme)
            self.assertIn("KernelSU", readme)
            self.assertIn("/system/product", readme)
            self.assertIn("common.sh", readme)
            self.assertIn("customize.sh", readme)
            self.assertIn("post-fs-data.sh", readme)
            self.assertIn("fonts.list", readme)
            self.assertIn("font.sha256", readme)
            self.assertIn("硬链接", readme)
            self.assertNotIn("<owner>", readme)
            self.assertNotIn(serial, readme)
            self.assertIn(
                "system/product/etc/fonts_customization.xml", names
            )
            config_text = archive.read(
                "system/product/etc/fonts_customization.xml"
            ).decode("utf-8")
            parsed = parse_config(
                "product", "etc/fonts_customization.xml", config_text
            )
            families = {
                element.get("name")
                for element in parsed.root
                if element.tag == "family-list"
            }
            self.assertIn("font-patch-updatable", families)
            for name in names:
                if name.lower().endswith((".ttf", ".otf", ".ttc")):
                    self.assertEqual(
                        read_font_revision(archive.read(name)),
                        MAX_FONT_REVISION,
                        name,
                    )
            for item in payload["module"]["files"]:
                if item["generated"]:
                    continue
                self.assertEqual(
                    archive.read(item["path"]),
                    (self.output / item["source"]).read_bytes(),
                )
                self.assertEqual(
                    hashlib.sha256(archive.read(item["path"])).hexdigest(),
                    item["sha256"],
                )
            self.assertIn(
                "system/product/fonts/GoogleSans-Regular.ttf",
                archive.read("fonts.list").decode("utf-8").splitlines(),
            )
            self.assertNotIn(
                "system/product/fonts/GoogleSans-Regular.ttf", names
            )
            self.assertIn(
                'ln "$_fp_font_src" "$_fp_dest"',
                archive.read("common.sh").decode("utf-8"),
            )
            self.assertIn(
                '. "$MODPATH/$COMMON_SCRIPT"',
                archive.read("customize.sh").decode("utf-8"),
            )
            self.assertIn(
                "post-fs-data.sh",
                archive.read("README.md").decode("utf-8"),
            )
        # Existing module zip is only replaced with --force.
        self.module_zip.write_bytes(b"existing")
        fresh_output = self.root / "fresh-overrides"
        with mock.patch.object(
            cli,
            "open_device_source",
            side_effect=self._fake_open_device([]),
        ):
            code, stdout, stderr = self.run_cli_split(
                "--font",
                str(self.font),
                "--output",
                str(fresh_output),
                "--work-dir",
                str(self.work),
                "--from-device",
                serial,
                "--module-zip",
                str(self.module_zip),
                "--module-author",
                "Test Author",
            )
        self.assertEqual(code, 2, stdout + stderr)
        self.assertIn("already exists", stderr)
        self.assertEqual(self.module_zip.read_bytes(), b"existing")
        self.assertFalse(fresh_output.exists())
        with mock.patch.object(
            cli,
            "open_device_source",
            side_effect=self._fake_open_device([]),
        ):
            code, stdout, stderr = self.run_cli_split(
                "--font",
                str(self.font),
                "--output",
                str(fresh_output),
                "--work-dir",
                str(self.work),
                "--from-device",
                serial,
                "--module-zip",
                str(self.module_zip),
                "--module-author",
                "Test Author",
                "--force",
            )
        self.assertEqual(code, 0, stdout + stderr)
        with zipfile.ZipFile(self.module_zip) as archive:
            self.assertIn("module.prop", archive.namelist())
            self.assertIsNone(archive.testzip())

    def test_device_module_without_output(self) -> None:
        import hashlib

        calls: list[dict] = []
        with mock.patch.object(
            cli,
            "open_device_source",
            side_effect=self._fake_open_device(calls),
        ):
            code, stdout, stderr = self.run_cli_split(
                "--font",
                str(self.font),
                "--work-dir",
                str(self.work),
                "--from-device",
                "--module-zip",
                str(self.module_zip),
                "--module-author",
                "Test Author",
                "--report",
                str(self.report),
            )
        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(len(calls), 1)
        self.assertIn("=== module ===", stdout)
        self.assertNotIn("=== output ===", stdout)
        self.assertNotIn("ota2fastboot --overrides", stdout)
        self.assertFalse(self.output.exists())
        self.assertTrue(self.module_zip.is_file())
        payload = json.loads(self.report.read_text())
        self.assertFalse(payload["dry_run"])
        self.assertNotIn("output", payload)
        self.assertEqual(payload["module"]["id"], "fontpatch_2022")
        self.assertEqual(payload["module"]["author"], "Test Author")
        self.assertEqual(
            payload["module"]["sha256"],
            hashlib.sha256(self.module_zip.read_bytes()).hexdigest(),
        )
        with zipfile.ZipFile(self.module_zip) as archive:
            self.assertIn("module.prop", archive.namelist())
            self.assertIn("font-patch.ttc", archive.namelist())
            self.assertIsNone(archive.testzip())
        self.assertEqual(list(self.work.glob("overrides-*")), [])

    def test_device_module_without_output_dry_run(self) -> None:
        calls: list[dict] = []
        with mock.patch.object(
            cli,
            "open_device_source",
            side_effect=self._fake_open_device(calls),
        ):
            code, stdout, stderr = self.run_cli_split(
                "--font",
                str(self.font),
                "--work-dir",
                str(self.work),
                "--from-device",
                "--dry-run",
                "--json",
                "--module-zip",
                str(self.module_zip),
                "--module-author",
                "Test Author",
                "--report",
                str(self.report),
            )
        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(len(calls), 1)
        payload = json.loads(stdout)
        self.assertTrue(payload["dry_run"])
        self.assertNotIn("output", payload)
        self.assertTrue(payload["module"]["dry_run"])
        self.assertFalse(self.output.exists())
        self.assertFalse(self.module_zip.exists())
        self.assertEqual(json.loads(self.report.read_text()), payload)
        self.assertEqual(list(self.work.glob("overrides-*")), [])

    def test_device_module_rejects_invalid_metadata_before_writing(self) -> None:
        cases = [
            (["--module-zip", str(self.module_zip), "--module-id", "1bad", "--module-author", "A"], "invalid module id"),
            (["--module-zip", str(self.module_zip), "--module-author", "<owner>"], "<owner>"),
        ]
        for extra, expected in cases:
            with self.subTest(expected=expected):
                with mock.patch.object(
                    cli,
                    "open_device_source",
                    side_effect=self._fake_open_device([]),
                ):
                    code, stdout, stderr = self.run_cli_split(
                        *self._base_args(), "--from-device", *extra
                    )
                self.assertEqual(code, 2, stdout + stderr)
                self.assertIn(expected, stderr)
                self.assertFalse(self.output.exists())
                self.assertFalse(self.module_zip.exists())

    def test_device_json_stdout_stays_clean_when_device_fails(self) -> None:
        with mock.patch.object(
            cli,
            "open_device_source",
            side_effect=AdbError("no online adb device"),
        ):
            code, stdout, stderr = self.run_cli_split(
                *self._base_args(),
                "--from-device",
                "--dry-run",
                "--json",
            )
        self.assertEqual(code, 2, stdout + stderr)
        self.assertEqual(stdout, "")
        self.assertIn("no online adb device", stderr)


class CliOfflineModuleTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.fixture = TreeFixture(self.root / "source")
        self.fixture._write(
            "system/build.prop",
            "ro.product.model=I2022\nro.product.device=2022\n"
            "ro.build.version.release=17\nro.build.version.sdk=37\n",
        )
        self.font = self.root / "custom.ttf"
        self.font.write_bytes(make_font("Porsche", axes=[("wght", 150, 400, 700)]))
        self.work = self.root / "work"
        self.module_zip = self.root / "out" / "font-module.zip"
        self.report = self.root / "report.json"

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def run_cli(self, *args: str) -> tuple[int, str, str]:
        stdout = io.StringIO()
        stderr = io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = cli.main(list(args))
        return code, stdout.getvalue(), stderr.getvalue()

    def test_offline_source_module_dry_run_and_write(self) -> None:
        base = [
            "--font",
            str(self.font),
            "--source",
            str(self.fixture.root),
            "--work-dir",
            str(self.work),
            "--module-zip",
            str(self.module_zip),
            "--module-author",
            "Test Author",
        ]
        code, stdout, stderr = self.run_cli(
            *base,
            "--dry-run",
            "--json",
            "--report",
            str(self.report),
        )
        self.assertEqual(code, 0, stdout + stderr)
        payload = json.loads(stdout)
        self.assertTrue(payload["dry_run"])
        self.assertIsNone(payload["source"]["device"])
        self.assertEqual(payload["module"]["id"], "fontpatch_2022")
        self.assertEqual(payload["module"]["name"], "Font Patch: Porsche (I2022)")
        self.assertIn("generated offline", payload["module"]["description"])
        self.assertTrue(payload["module"]["dry_run"])
        self.assertFalse(self.module_zip.exists())
        self.assertEqual(json.loads(self.report.read_text()), payload)

        code, stdout, stderr = self.run_cli(*base, "--json")
        self.assertEqual(code, 0, stdout + stderr)
        payload = json.loads(stdout)
        self.assertFalse(payload["dry_run"])
        self.assertNotIn("output", payload)
        self.assertEqual(payload["module"]["id"], "fontpatch_2022")
        self.assertIn(
            "fonts.list",
            {item["path"] for item in payload["module"]["files"]},
        )
        self.assertTrue(self.module_zip.is_file())
        self.assertEqual(list(self.work.glob("overrides-*")), [])
        with zipfile.ZipFile(self.module_zip) as archive:
            self.assertIsNone(archive.testzip())
            self.assertIn(
                "id=fontpatch_2022\n", archive.read("module.prop").decode()
            )
            readme = archive.read("README.md").decode()
            self.assertIn("离线来源", readme)
            self.assertNotIn("--from-device", readme)
        self.assertTrue(self.report.is_file())


if __name__ == "__main__":
    unittest.main()
