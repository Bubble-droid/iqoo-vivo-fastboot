"""Tests for dropping GSI skip_mount partitions from super."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from ota2fastboot.builder import _drop_skipped  # noqa: E402


class _Log:
    def __init__(self) -> None:
        self.lines: list[str] = []

    def __call__(self, message: str) -> None:
        self.lines.append(message)


class DropSkippedTests(unittest.TestCase):
    def test_oem_stays_in_super_for_repair(self) -> None:
        sizes = {"system": 1000, "oem": 900, "product": 2000, "system_ext": 300}
        groups = {name: "default" for name in sizes}
        log = _Log()

        dropped = _drop_skipped(sizes, groups, {"oem", "product", "system_ext"}, log)

        self.assertEqual(dropped, {"product": 2000, "system_ext": 300})
        self.assertEqual(sizes["system"], 3300)
        self.assertEqual(sizes["oem"], 900)
        self.assertNotIn("oem", dropped)
        self.assertIn("oem", groups)
        self.assertTrue(any("keeping /oem" in line for line in log.lines))

    def test_unknown_partitions_are_ignored(self) -> None:
        sizes = {"system": 1000}
        groups = {"system": "default"}
        log = _Log()

        dropped = _drop_skipped(sizes, groups, {"oem", "missing"}, log)

        self.assertEqual(dropped, {})
        self.assertEqual(sizes, {"system": 1000})
        self.assertEqual(log.lines, [])


if __name__ == "__main__":
    unittest.main()
