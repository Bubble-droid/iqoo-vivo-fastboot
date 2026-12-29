"""Tests for dev/prepare-inputs.sh upstream sources and archive fallback."""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "dev" / "prepare-inputs.sh"
EXTRACT_HELPER = (
    REPO_ROOT / "dev" / "helper" / "prepare-inputs" / "extract_zip_member.py"
)
ARCHIVE_TOOL = REPO_ROOT / "dev" / "helper" / "common" / "release-archive.py"

ASSETS = {
    "ims": "gsi-adapt/org.codeaurora.ims.apk",
    "donor": "recovery-patch/recovery-taro-20260906.img",
    "font": "font-patch/porsche-none.ttf",
    "fpui": "udfps-fix/fpui-dex-pd2172f-a15.dex",
    "ksuinit": "boot-patch/ksuinit-aarch64",
    "ksu_lkm": "boot-patch/lkm-aarch64-android12-5.10_kernelsu.ko",
}

FAKE_GH = r'''#!/usr/bin/env python3
import os
import shutil
import sys
import time
from pathlib import Path

args = sys.argv[1:]
if len(args) < 3 or args[0] != "release" or args[1] != "download":
    print("fake gh: unsupported command", file=sys.stderr)
    raise SystemExit(2)
tag = args[2]
rest = args[3:]
opts = {}
i = 0
while i < len(rest):
    if rest[i] in ("--repo", "--pattern", "--dir") and i + 1 < len(rest):
        opts[rest[i][2:]] = rest[i + 1]
        i += 2
    else:
        i += 1
repo = opts.get("repo") or os.environ.get("FAKE_GH_DEFAULT_REPO", "")
pattern = opts.get("pattern", "")
dest = Path(opts.get("dir", "."))
log = os.environ.get("FAKE_GH_LOG")
if log:
    with open(log, "a", encoding="utf-8") as handle:
        handle.write(f"{repo}\t{tag}\t{pattern}\n")
sleep = float(os.environ.get("FAKE_GH_SLEEP", "0"))
if sleep:
    time.sleep(sleep)
fails = [
    item
    for item in os.environ.get("FAKE_GH_FAIL_REPO", "").split(",")
    if item
]
if any(item == "*" or item == repo for item in fails):
    print(f"fake gh: simulated failure for {repo}", file=sys.stderr)
    raise SystemExit(1)
bad = [
    item
    for item in os.environ.get("FAKE_GH_BAD_REPO", "").split(",")
    if item
]
if any(item == "*" or item == repo for item in bad):
    names = [pattern] if not any(c in pattern for c in "*?[") else ["asset"]
    dest.mkdir(parents=True, exist_ok=True)
    for name in names:
        (dest / name).write_bytes(b"bad upstream content")
    raise SystemExit(0)
root = Path(os.environ["FAKE_GH_ROOT"]) / repo / tag
matches = sorted(root.glob(pattern))
if not matches:
    print(f"fake gh: no fixture for {repo}@{tag}/{pattern}", file=sys.stderr)
    raise SystemExit(1)
dest.mkdir(parents=True, exist_ok=True)
for path in matches:
    if path.is_file():
        shutil.copy2(path, dest / path.name)
'''


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def write_file(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


class PrepareInputsTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.input_dir = self.root / "input"
        self.tmp_dir = self.root / "tmp"
        self.ota_dir = self.root / "ota"
        self.ota_package = "test-ota"
        self.ota_recovery = (
            self.ota_dir
            / self.ota_package
            / "firmware-update"
            / "recovery.img"
        )
        write_file(self.ota_recovery, b"stock recovery")

        self.fake_bin = self.root / "bin"
        self.fake_bin.mkdir()
        fake_gh = self.fake_bin / "gh"
        fake_gh.write_text(FAKE_GH, encoding="utf-8")
        fake_gh.chmod(0o755)
        self.gh_log = self.root / "gh.log"
        self.fixture_root = self.root / "fixtures"
        self.mirror = self.root / "mirror"

        self.files = {
            "ims": b"ims apk fixture",
            "donor": b"donor twrp fixture",
            "font": b"font fixture",
            "fpui": b"fpui dex fixture",
            "ksuinit": b"ksuinit fixture",
            "ksu_lkm": b"ksu lkm fixture",
        }
        self.digests = {key: sha256_bytes(data) for key, data in self.files.items()}

        self.font_zip = self.root / "porsche-font-718-v4.6.0.1.zip"
        with zipfile.ZipFile(self.font_zip, "w") as archive:
            archive.writestr("builtin/none.ttf", self.files["font"])
            archive.writestr("builtin/other.ttf", b"other font")
        self.font_zip_sha = sha256_file(self.font_zip)

        self.add_fixture(
            "tiann/KernelSU",
            "v3.3.1",
            "ksuinit-aarch64",
            self.files["ksuinit"],
        )
        self.add_fixture(
            "tiann/KernelSU",
            "v3.3.1",
            "lkm-aarch64-android12-5.10_kernelsu.ko",
            self.files["ksu_lkm"],
        )
        self.add_fixture(
            "lingqiqi5211/twrp_device_xiaomi_taro",
            "v20260906",
            "recovery-taro-20260906.img",
            self.files["donor"],
        )
        self.add_fixture(
            "ayss2188/porsche-font",
            "v4.6.0.1",
            "porsche-font-718-v4.6.0.1.zip",
            self.font_zip.read_bytes(),
        )

        self.write_mirror()

        self.archive = self.root / "build-inputs.tar.gz"
        archive_assets = self.root / "archive-assets"
        for key, rel in ASSETS.items():
            write_file(
                archive_assets / "build" / "input" / rel,
                self.files[key],
            )
        subprocess.run(
            [
                sys.executable,
                str(ARCHIVE_TOOL),
                "create",
                str(archive_assets),
                str(self.archive),
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        self.archive_sha = sha256_file(self.archive)
        self.add_fixture(
            "test/project",
            "build-inputs",
            "build-inputs.tar.gz",
            self.archive.read_bytes(),
        )

        self.env = os.environ.copy()
        self.env.update(
            {
                "PATH": f"{self.fake_bin}:{self.env.get('PATH', '')}",
                "INPUT_DIR": str(self.input_dir),
                "TMP_DIR": str(self.tmp_dir),
                "OTA_DIR": str(self.ota_dir),
                "OTA_PACKAGE": self.ota_package,
                "GSI_IMAGE": str(self.root / "unused-gsi.img"),
                "LOCAL_RELEASE_MIRROR": str(self.mirror),
                "RELEASE_REPO": "test/project",
                "FAKE_GH_DEFAULT_REPO": "test/project",
                "FAKE_GH_ROOT": str(self.fixture_root),
                "FAKE_GH_LOG": str(self.gh_log),
                "ARCHIVE_SHA256": self.archive_sha,
                "IMS_APK_SHA256": self.digests["ims"],
                "DONOR_SHA256": self.digests["donor"],
                "FONT_ARCHIVE_SHA256": self.font_zip_sha,
                "FONT_SHA256": self.digests["font"],
                "FPUI_SHA256": self.digests["fpui"],
                "KSUINIT_SHA256": self.digests["ksuinit"],
                "KSU_LKM_SHA256": self.digests["ksu_lkm"],
            }
        )

    def add_fixture(self, repo: str, tag: str, name: str, data: bytes) -> None:
        write_file(self.fixture_root / repo / tag / name, data)

    def write_mirror(self, keys=None) -> None:
        selected = ASSETS if keys is None else keys
        for key in selected:
            write_file(
                self.mirror / "build" / "input" / ASSETS[key],
                self.files[key],
            )

    def input_asset(self, key: str) -> Path:
        return self.input_dir / ASSETS[key]

    def write_input_asset(self, key: str, data: bytes | None = None) -> None:
        write_file(
            self.input_asset(key),
            self.files[key] if data is None else data,
        )

    def setup_non_asset_inputs(self) -> None:
        write_file(self.input_dir / "gsi-adapt" / "framework-res.apk", b"framework")
        write_file(
            self.input_dir / "gsi-adapt" / "props-pd2172f-a17.txt",
            b"[ro.test]: [1]\n",
        )
        write_file(
            self.input_dir / "recovery-patch" / "props-pd2172-a15.txt",
            b"[ro.test]: [1]\n",
        )
        write_file(
            self.input_dir / "recovery-patch" / "aw8697_haptic.bin",
            b"haptic",
        )
        link = self.input_dir / "recovery-patch" / "recovery-stock.img"
        link.parent.mkdir(parents=True, exist_ok=True)
        if not link.exists() and not link.is_symlink():
            link.symlink_to(self.ota_recovery)

    def run_script(self, *args: str, env=None) -> subprocess.CompletedProcess:
        full_env = self.env.copy()
        if env:
            full_env.update(env)
        return subprocess.run(
            ["bash", str(SCRIPT), *args],
            cwd=REPO_ROOT,
            env=full_env,
            capture_output=True,
            text=True,
            timeout=60,
        )

    def gh_calls(self) -> list[tuple[str, str, str]]:
        if not self.gh_log.exists():
            return []
        calls = []
        for line in self.gh_log.read_text(encoding="utf-8").splitlines():
            if line.strip():
                calls.append(tuple(line.split("\t")))
        return calls

    def assert_ok(self, proc: subprocess.CompletedProcess) -> None:
        self.assertEqual(
            proc.returncode,
            0,
            msg=f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}",
        )

    def assert_assets(self, expected=None) -> None:
        expected = expected or self.files
        for key in ASSETS:
            self.assertEqual(
                self.input_asset(key).read_bytes(),
                expected[key],
                msg=f"unexpected content for {key}",
            )

    def test_upstream_success_uses_pinned_sources(self) -> None:
        self.setup_non_asset_inputs()
        self.write_input_asset("ims")
        self.write_input_asset("fpui")

        proc = self.run_script()

        self.assert_ok(proc)
        self.assertIn("staged from upstream", proc.stdout)
        self.assert_assets()
        calls = self.gh_calls()
        repos = [repo for repo, _, _ in calls]
        self.assertIn("tiann/KernelSU", repos)
        self.assertIn("lingqiqi5211/twrp_device_xiaomi_taro", repos)
        self.assertIn("ayss2188/porsche-font", repos)
        self.assertNotIn("test/project", repos)
        font_calls = [call for call in calls if call[0] == "ayss2188/porsche-font"]
        self.assertEqual(font_calls, [
            ("ayss2188/porsche-font", "v4.6.0.1", "porsche-font-718-v4.6.0.1.zip")
        ])
        self.assertNotIn("porsche-font-multi", proc.stdout)

    def test_upstream_failure_falls_back_to_local_mirror(self) -> None:
        self.setup_non_asset_inputs()

        proc = self.run_script(env={"FAKE_GH_FAIL_REPO": "*"})

        self.assert_ok(proc)
        self.assertIn("falling back to build-inputs backup", proc.stderr)
        self.assertIn("staged from local mirror", proc.stdout)
        self.assert_assets()
        self.assertNotIn("test/project", [repo for repo, _, _ in self.gh_calls()])

    def test_upstream_checksum_mismatch_falls_back_to_local_mirror(self) -> None:
        self.setup_non_asset_inputs()

        proc = self.run_script(env={"FAKE_GH_BAD_REPO": "*"})

        self.assert_ok(proc)
        self.assertIn("sha256 mismatch", proc.stderr)
        self.assertIn("falling back to build-inputs backup", proc.stderr)
        self.assertIn("staged from local mirror", proc.stdout)
        self.assert_assets()

    def test_upstream_timeout_falls_back_to_local_mirror(self) -> None:
        self.setup_non_asset_inputs()
        for key in ASSETS:
            if key != "ksuinit":
                self.write_input_asset(key)

        proc = self.run_script(
            env={"FAKE_GH_SLEEP": "5", "DOWNLOAD_TIMEOUT": "1"}
        )

        self.assert_ok(proc)
        self.assertIn("upstream download failed", proc.stderr)
        self.assertIn("staged from local mirror", proc.stdout)
        self.assert_assets()

    def test_font_unpack_failure_falls_back_to_local_mirror(self) -> None:
        self.setup_non_asset_inputs()
        for key in ASSETS:
            if key != "font":
                self.write_input_asset(key)
        bad_archive = b"not a zip archive"
        self.add_fixture(
            "ayss2188/porsche-font",
            "v4.6.0.1",
            "porsche-font-718-v4.6.0.1.zip",
            bad_archive,
        )

        proc = self.run_script(
            env={"FONT_ARCHIVE_SHA256": sha256_bytes(bad_archive)}
        )

        self.assert_ok(proc)
        self.assertIn("cannot extract builtin/none.ttf", proc.stderr)
        self.assertIn("staged from local mirror", proc.stdout)
        self.assert_assets()

    def test_falls_back_to_build_inputs_archive(self) -> None:
        self.setup_non_asset_inputs()
        missing_mirror = self.root / "missing-mirror"

        proc = self.run_script(
            env={
                "LOCAL_RELEASE_MIRROR": str(missing_mirror),
                "FAKE_GH_FAIL_REPO": (
                    "tiann/KernelSU,"
                    "lingqiqi5211/twrp_device_xiaomi_taro,"
                    "ayss2188/porsche-font"
                ),
            }
        )

        self.assert_ok(proc)
        self.assertIn("staged from build-inputs archive", proc.stdout)
        self.assert_assets()
        self.assertIn(
            ("test/project", "build-inputs", "build-inputs.tar.gz"),
            self.gh_calls(),
        )

    def test_archive_only_assets_do_not_use_upstream(self) -> None:
        self.setup_non_asset_inputs()
        self.write_mirror(keys=("ims", "fpui"))

        proc = self.run_script()

        self.assert_ok(proc)
        self.assert_assets()
        self.assertIn("IMS APK: staged from local mirror", proc.stdout)
        self.assertIn(
            "FingerprintUI dex (PD2172F_EX_A_15.3.19.0.W30.V000L1): "
            "staged from local mirror",
            proc.stdout,
        )
        calls = self.gh_calls()
        self.assertEqual(
            sorted(repo for repo, _, _ in calls),
            [
                "ayss2188/porsche-font",
                "lingqiqi5211/twrp_device_xiaomi_taro",
                "tiann/KernelSU",
                "tiann/KernelSU",
            ],
        )

    def test_check_does_not_use_network(self) -> None:
        self.setup_non_asset_inputs()
        for key in ASSETS:
            self.write_input_asset(key)

        proc = self.run_script("--check", env={"FAKE_GH_FAIL_REPO": "*"})

        self.assert_ok(proc)
        self.assertIn("present", proc.stdout)
        self.assertEqual(self.gh_calls(), [])
        self.assert_assets()

    def test_existing_corrupt_asset_is_replaced_from_upstream(self) -> None:
        self.setup_non_asset_inputs()
        for key in ASSETS:
            self.write_input_asset(key)
        self.write_input_asset("ksuinit", b"corrupt local file")

        proc = self.run_script()

        self.assert_ok(proc)
        self.assertIn("existing file has sha256 mismatch", proc.stderr)
        self.assert_assets()

    def _run_force_harness(self, env=None) -> subprocess.CompletedProcess:
        prefix = SCRIPT.read_text(encoding="utf-8").split("\nprepare_dirs\n", 1)[0]
        harness = self.root / "force-harness.sh"
        harness.write_text(
            prefix
            + "\nprepare_dirs\n"
            + "FORCE=1\n"
            + 'ensure_asset "build/input/boot-patch/ksuinit-aarch64" '
            + '"$KSUINIT" "$KSUINIT_SHA256" "KernelSU init stub" upstream_ksuinit\n',
            encoding="utf-8",
        )
        full_env = self.env.copy()
        if env:
            full_env.update(env)
        return subprocess.run(
            ["bash", str(harness)],
            cwd=REPO_ROOT,
            env=full_env,
            capture_output=True,
            text=True,
            timeout=60,
        )

    def test_force_refetches_existing_asset(self) -> None:
        self.setup_non_asset_inputs()
        self.write_input_asset("ksuinit", b"old but valid-looking content")
        self.env["KSUINIT_SHA256"] = self.digests["ksuinit"]

        proc = self._run_force_harness()

        self.assert_ok(proc)
        self.assertIn("staged from upstream", proc.stdout)
        self.assertEqual(
            self.input_asset("ksuinit").read_bytes(),
            self.files["ksuinit"],
        )

    def test_force_falls_back_when_upstream_fails(self) -> None:
        self.setup_non_asset_inputs()
        self.write_input_asset("ksuinit", b"old content")
        self.write_mirror(keys=("ksuinit",))

        proc = self._run_force_harness(env={"FAKE_GH_FAIL_REPO": "*"})

        self.assert_ok(proc)
        self.assertIn("staged from local mirror", proc.stdout)
        self.assertEqual(
            self.input_asset("ksuinit").read_bytes(),
            self.files["ksuinit"],
        )


class ExtractZipMemberTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.archive = self.root / "sample.zip"
        with zipfile.ZipFile(self.archive, "w") as zf:
            zf.writestr("builtin/none.ttf", b"font data")
            zf.writestr("builtin/", b"")
        self.output = self.root / "out.ttf"

    def run_helper(self, member: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [
                sys.executable,
                str(EXTRACT_HELPER),
                str(self.archive),
                member,
                str(self.output),
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )

    def test_extracts_one_member(self) -> None:
        proc = self.run_helper("builtin/none.ttf")
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertEqual(self.output.read_bytes(), b"font data")

    def test_missing_member_fails(self) -> None:
        proc = self.run_helper("builtin/missing.ttf")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("member not found", proc.stderr)
        self.assertFalse(self.output.exists())

    def test_rejects_unsafe_member_path(self) -> None:
        proc = self.run_helper("../escape.ttf")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("unsafe zip member path", proc.stderr)
        self.assertFalse(self.output.exists())


if __name__ == "__main__":
    unittest.main()
