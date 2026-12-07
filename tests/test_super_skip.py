"""Tests for dropping GSI skip_mount partitions from super."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from ota2fastboot.builder import _drop_skipped, plan_super  # noqa: E402
from ota2fastboot.gsi import GsiInfo, required_partition_size  # noqa: E402


class _Log:
    def __init__(self) -> None:
        self.lines: list[str] = []

    def __call__(self, message: str) -> None:
        self.lines.append(message)


def _write_op_list(path: Path, positions: dict[str, int]) -> None:
    path.write_text(
        "".join(
            f"add {name} qti_dynamic_partitions\n"
            f"resize {name} {size}\n"
            for name, size in positions.items()
        ),
        encoding="utf-8",
    )


def _gsi(data_size: int) -> GsiInfo:
    return GsiInfo(
        source=Path("system.img"),
        image=Path("system.img"),
        sparse=False,
        data_size=data_size,
        filesystem="ext4",
    )


class DropSkippedTests(unittest.TestCase):
    def test_oem_stays_in_super_for_repair(self) -> None:
        sizes = {"system": 1000, "oem": 900, "product": 2000, "system_ext": 300}
        groups = {name: "default" for name in sizes}
        log = _Log()

        dropped = _drop_skipped(sizes, groups, {"oem", "product", "system_ext"}, log)

        self.assertEqual(dropped, {"product": 2000, "system_ext": 300})
        self.assertEqual(sizes["system"], 1000)
        self.assertEqual(sizes["oem"], 900)
        self.assertNotIn("oem", dropped)
        self.assertIn("oem", groups)
        self.assertTrue(any("keeping /oem" in line for line in log.lines))

    def test_dropped_space_is_not_added_to_system(self) -> None:
        sizes = {"system": 1000, "product": 2000}
        groups = {name: "default" for name in sizes}
        log = _Log()

        _drop_skipped(sizes, groups, {"product"}, log)

        self.assertEqual(sizes, {"system": 1000})
        self.assertFalse(any("grown" in line for line in log.lines))

    def test_unknown_partitions_are_ignored(self) -> None:
        sizes = {"system": 1000}
        groups = {"system": "default"}
        log = _Log()

        dropped = _drop_skipped(sizes, groups, {"oem", "missing"}, log)

        self.assertEqual(dropped, {})
        self.assertEqual(sizes, {"system": 1000})
        self.assertEqual(log.lines, [])


class SystemSizeTests(unittest.TestCase):
    def _plan(self, system: int, data_size: int, skipped: set[str]):
        with tempfile.TemporaryDirectory() as tmp:
            package = Path(tmp)
            _write_op_list(
                package / "dynamic_partitions_op_list",
                {"system": system, "product": system // 4},
            )
            gsi = _gsi(data_size)
            return plan_super(
                package,
                {},
                "none",
                "none",
                1 << 40,
                None,
                _Log(),
                gsi=gsi,
                skipped=skipped,
            )

    def test_system_shrinks_to_the_gsi_size(self) -> None:
        plan = self._plan(system=7 << 30, data_size=1 << 20, skipped=set())

        self.assertEqual(plan.sizes["system"], required_partition_size(_gsi(1 << 20)))
        self.assertLess(plan.sizes["system"], 7 << 30)

    def test_system_grows_when_the_gsi_needs_more(self) -> None:
        plan = self._plan(system=4096, data_size=8 << 20, skipped=set())

        self.assertEqual(plan.sizes["system"], required_partition_size(_gsi(8 << 20)))
        self.assertGreater(plan.sizes["system"], 4096)

    def test_skipped_partition_does_not_grow_system(self) -> None:
        plan = self._plan(
            system=7 << 30, data_size=1 << 20, skipped={"product"}
        )

        self.assertEqual(plan.sizes["system"], required_partition_size(_gsi(1 << 20)))
        self.assertNotIn("product", plan.sizes)


if __name__ == "__main__":
    unittest.main()
