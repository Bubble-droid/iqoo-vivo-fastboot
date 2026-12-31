"""Tests for the shared KernelSU service.sh renderer."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
RENDERER = REPO_ROOT / "modules" / "common" / "render_service.py"


class RenderServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def run_renderer(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(RENDERER), "--output", str(self.root / "service.sh"), *args],
            capture_output=True,
            text=True,
            check=False,
        )

    def render(self, *args: str) -> str:
        result = self.run_renderer(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        script = self.root / "service.sh"
        self.assertEqual(script.stat().st_mode & 0o777, 0o755)
        return script.read_text(encoding="utf-8")

    def test_renders_common_supervisor_without_optional_blocks(self) -> None:
        text = self.render(
            "--label",
            "pd2172f-display-color",
            "--class-name",
            "DisplayColor",
            "--file",
            "dex/displaycolor.jar",
        )
        self.assertIn("for rel in dex/displaycolor.jar; do", text)
        self.assertIn("LOG_MAX_KB=\"${LOG_MAX_KB:-256}\"", text)
        self.assertIn("grep -q 'DisplayColor'", text)
        self.assertIn("app_process /system/bin DisplayColor 0", text)
        self.assertIn("busybox flock -n", text)
        self.assertIn("restarted x", text)
        self.assertNotIn("restore_state_on_exit", text)
        self.assertNotIn("seq 1", text)
        self.assertNotIn("@", text)

    def test_renders_udfps_options_in_order(self) -> None:
        text = self.render(
            "--label",
            "pd2172f-udfps",
            "--class-name",
            "AutoEnroll",
            "--file",
            "dex/autoenroll.jar",
            "--file",
            "dex/fpui.dex",
            "--log-max-kb",
            "1024",
            "--wait-path",
            "/dev/input/event4",
            "--wait-seconds",
            "60",
            "--restore",
            "/sys/class/vts/vivo_ts/status/lcd_on=1",
            "--restore",
            "/sys/class/vts/vivo_ts/status/gesture=0",
        )
        self.assertIn("for rel in dex/autoenroll.jar dex/fpui.dex; do", text)
        self.assertIn("LOG_MAX_KB=\"${LOG_MAX_KB:-1024}\"", text)
        self.assertIn("for i in $(seq 1 60); do", text)
        self.assertIn("[ -e /dev/input/event4 ] && break", text)
        lcd = text.index("echo 1 >/sys/class/vts/vivo_ts/status/lcd_on")
        gesture = text.index("echo 0 >/sys/class/vts/vivo_ts/status/gesture")
        self.assertLess(lcd, gesture)
        self.assertNotIn("@", text)

    def test_rejects_invalid_paths_and_missing_wait_path(self) -> None:
        bad_file = self.run_renderer(
            "--label",
            "pd2172f-test",
            "--class-name",
            "TestDaemon",
            "--file",
            "../escape.jar",
        )
        self.assertNotEqual(bad_file.returncode, 0)
        self.assertIn("invalid module file path", bad_file.stderr)

        bad_wait = self.run_renderer(
            "--label",
            "pd2172f-test",
            "--class-name",
            "TestDaemon",
            "--file",
            "dex/test.jar",
            "--wait-seconds",
            "10",
        )
        self.assertNotEqual(bad_wait.returncode, 0)
        self.assertIn("--wait-seconds requires --wait-path", bad_wait.stderr)


if __name__ == "__main__":
    unittest.main()
