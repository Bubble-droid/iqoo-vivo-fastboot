"""Tests for the standalone recovery patch tool (no images or devices needed)."""

from __future__ import annotations

import contextlib
import io
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = TOOL_DIR.parents[1]
for path in (str(TOOL_DIR), str(REPO_ROOT)):
    if path not in sys.path:
        sys.path.insert(0, path)

from recovery_patch import cli  # noqa: E402
from recovery_patch.errors import ProfileMismatch, RecoveryPatchError  # noqa: E402
from recovery_patch.patch import (  # noqa: E402
    apply_binary_patch,
    apply_renames,
    copy_overlay,
    install_haptic,
    remove_paths,
)
from recovery_patch.profile import (  # noqa: E402
    check_device,
    list_profiles,
    load_profile,
    parse_props,
    sha256_file,
)
from recovery_patch.ramdisk import compress, decompress, extract, pack  # noqa: E402


def _tree(root: Path) -> Path:
    (root / "system" / "bin").mkdir(parents=True)
    (root / "vendor" / "lib" / "modules").mkdir(parents=True)
    return root


class PropTests(unittest.TestCase):
    def test_parses_getprop_and_key_value(self) -> None:
        text = "[ro.board.platform]: [ukee]\nro.product.device=2022\n\n[ro.build.version.release]: [15]\n"
        props = parse_props(text)
        self.assertEqual(props["ro.board.platform"], "ukee")
        self.assertEqual(props["ro.product.device"], "2022")
        self.assertEqual(props["ro.build.version.release"], "15")

    def test_missing_identity_is_only_a_warning(self) -> None:
        profile = {
            "device": {
                "platforms": ["ukee"],
                "hardware": "qcom",
                "project_codes": ["PD2172"],
                "models": ["iQOO 9 Pro"],
                "codename": "2022",
            }
        }
        warnings, errors = check_device(profile, {"ro.board.platform": "ukee", "ro.boot.hardware": "qcom"})
        self.assertEqual(errors, [])
        self.assertEqual(len(warnings), 1)

    def test_wrong_platform_is_rejected(self) -> None:
        profile = {"device": {"platforms": ["ukee"], "hardware": "qcom"}}
        _warnings, errors = check_device(profile, {"ro.board.platform": "taro"})
        self.assertTrue(errors)
        self.assertIn("taro", errors[0])

    def test_identity_is_matched(self) -> None:
        profile = {
            "device": {
                "platforms": ["ukee"],
                "hardware": "qcom",
                "project_codes": ["PD2172"],
                "models": ["iQOO 9 Pro"],
                "codename": "2022",
            }
        }
        warnings, errors = check_device(
            profile,
            {
                "ro.board.platform": "ukee",
                "ro.boot.hardware": "qcom",
                "ro.product.device": "2022",
            },
        )
        self.assertEqual(errors, [])
        self.assertEqual(warnings, [])


class ProfileTests(unittest.TestCase):
    def test_builtin_profile_loads(self) -> None:
        self.assertIn("pd2172-a15-taro-qiqi", list_profiles())
        profile, directory = load_profile("pd2172-a15-taro-qiqi")
        self.assertEqual(profile["device"]["codename"], "2022")
        self.assertTrue((directory / "overlay" / "system" / "bin" / "variant-script.sh").is_file())

    def test_unknown_profile_reports_known_names(self) -> None:
        with self.assertRaises(RecoveryPatchError) as caught:
            load_profile("does-not-exist")
        self.assertIn("pd2172-a15-taro-qiqi", str(caught.exception))

    def test_sha256_file(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "data"
            path.write_bytes(b"abc")
            self.assertEqual(
                sha256_file(path),
                "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
            )


class PatchTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.tree = _tree(self.root / "ramdisk")
        self.overlay = self.root / "overlay"

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_binary_patch_pads_with_nul(self) -> None:
        binary = self.tree / "system" / "bin" / "recovery"
        binary.write_bytes(b"prefix adsp_loader suffix")
        message = apply_binary_patch(
            self.tree,
            {"file": "system/bin/recovery", "find": "adsp_loader", "replace": "vivo_ts.ko"},
        )
        self.assertIn("vivo_ts.ko", message)
        self.assertEqual(binary.read_bytes(), b"prefix vivo_ts.ko\x00 suffix")

    def test_binary_patch_rejects_missing_or_ambiguous_match(self) -> None:
        binary = self.tree / "system" / "bin" / "recovery"
        patch = {"file": "system/bin/recovery", "find": "adsp_loader", "replace": "vivo_ts.ko"}
        binary.write_bytes(b"no match here")
        with self.assertRaises(RecoveryPatchError):
            apply_binary_patch(self.tree, patch)
        binary.write_bytes(b"adsp_loader adsp_loader")
        with self.assertRaises(RecoveryPatchError):
            apply_binary_patch(self.tree, patch)

    def test_binary_patch_rejects_longer_replacement(self) -> None:
        binary = self.tree / "system" / "bin" / "recovery"
        binary.write_bytes(b"short")
        with self.assertRaises(RecoveryPatchError):
            apply_binary_patch(
                self.tree,
                {"file": "system/bin/recovery", "find": "short", "replace": "much longer"},
            )

    def test_overlay_copies_nested_files(self) -> None:
        source = self.overlay / "system" / "bin" / "variant-script.sh"
        source.parent.mkdir(parents=True)
        source.write_text("#!/system/bin/sh\n", encoding="utf-8")
        copied = copy_overlay(self.overlay, self.tree)
        self.assertEqual(copied, ["system/bin/variant-script.sh"])
        self.assertEqual((self.tree / copied[0]).read_text(encoding="utf-8"), "#!/system/bin/sh\n")

    def test_renames_remove_and_haptic(self) -> None:
        wpa = self.tree / "system" / "bin" / "wpa_cli"
        wpa.write_bytes(b"binary")
        done = apply_renames(self.tree, [{"from": "system/bin/wpa_cli", "to": "system/bin/wpa_cli.real"}])
        self.assertEqual(done, ["system/bin/wpa_cli -> system/bin/wpa_cli.real"])
        self.assertFalse(wpa.exists())

        module = self.tree / "vendor" / "lib" / "modules" / "1.1"
        module.mkdir()
        removed = remove_paths(self.tree, ["vendor/lib/modules/1.1", "vendor/lib/modules/missing"])
        self.assertEqual(removed, ["vendor/lib/modules/1.1"])
        self.assertFalse(module.exists())

        firmware = self.root / "aw8697_haptic.bin"
        firmware.write_bytes(b"waveform")
        message = install_haptic(self.tree, firmware, "vendor/firmware/aw8697_haptic.bin")
        self.assertIn("vendor/firmware/aw8697_haptic.bin", message)
        self.assertEqual((self.tree / "vendor/firmware/aw8697_haptic.bin").read_bytes(), b"waveform")


class RamdiskTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_pack_and_extract_roundtrip(self) -> None:
        tree = _tree(self.root / "tree")
        (tree / "system" / "bin" / "tool").write_bytes(b"\x7fELF")
        (tree / "etc").mkdir()
        (tree / "etc" / "config").write_text("key=value\n", encoding="utf-8")
        (tree / "system" / "bin" / "link").symlink_to("tool")

        archive = self.root / "ramdisk.cpio"
        pack(tree, archive)
        out = self.root / "out"
        extract(archive, out)

        self.assertEqual((out / "system/bin/tool").read_bytes(), b"\x7fELF")
        self.assertEqual((out / "etc/config").read_text(encoding="utf-8"), "key=value\n")
        self.assertEqual((out / "system/bin/link").readlink(), Path("tool"))

    @unittest.skipIf(shutil.which("lz4") is None, "lz4 is not installed")
    def test_decompress_handles_double_wrapped_lz4(self) -> None:
        tree = _tree(self.root / "tree")
        (tree / "system" / "bin" / "tool").write_bytes(b"payload")
        archive = self.root / "ramdisk.cpio"
        pack(tree, archive)

        inner = self.root / "inner.lz4"
        compress(archive, inner)
        outer = self.root / "outer.lz4"
        compress(inner, outer)

        output = self.root / "result.cpio"
        decompress(outer, output)
        self.assertEqual(output.read_bytes(), archive.read_bytes())


class CliTests(unittest.TestCase):
    def test_list_profiles(self) -> None:
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = cli.main(["--list-profiles"])
        self.assertEqual(code, 0)
        self.assertIn("pd2172-a15-taro-qiqi", buffer.getvalue())

    def test_missing_required_argument_errors(self) -> None:
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                cli.main(["--donor", "x"])

    def test_default_work_dir_is_under_the_repo(self) -> None:
        from common.util import prune_empty_dirs

        path = cli._default_work_dir()
        try:
            self.assertEqual(path.parent, REPO_ROOT / "build/tmp/recovery-patch")
        finally:
            shutil.rmtree(path, ignore_errors=True)
            prune_empty_dirs(path.parent, REPO_ROOT / "build")


if __name__ == "__main__":
    unittest.main()
