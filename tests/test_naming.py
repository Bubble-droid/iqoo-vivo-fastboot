"""Tests for git-derived package namespace helpers."""

from __future__ import annotations

import unittest

from common.naming import Namespace, detect_model, detect_namespace, valid_package


class NamingTest(unittest.TestCase):
    def test_detect_from_git_remote(self) -> None:
        ns = detect_namespace(repo=".")
        self.assertEqual(ns.owner, "bubbledroid")
        self.assertEqual(ns.project, "iqoo_vivo_fastboot")
        self.assertEqual(ns.model, "pd2172f")
        self.assertEqual(ns.prefix, "io.github.bubbledroid.iqoo_vivo_fastboot")

    def test_overlay_and_xposed_packages(self) -> None:
        ns = Namespace(owner="acme", project="my_project", model="pdx")
        self.assertEqual(ns.overlay_package("power"), "io.github.acme.my_project.overlay.power.pdx")
        self.assertEqual(
            ns.xposed_package("battery"), "io.github.acme.my_project.xposed.batteryfix.pdx"
        )

    def test_overrides_are_normalized(self) -> None:
        ns = detect_namespace(
            repo=".", owner="Foo-Bar", project="My.Project", model="PD-1234"
        )
        self.assertEqual(ns.owner, "foobar")
        self.assertEqual(ns.project, "my_project")
        self.assertEqual(ns.model, "pd_1234")

    def test_detect_model(self) -> None:
        self.assertEqual(detect_model("pd2172f-a16-crdroid"), "pd2172f")
        self.assertEqual(detect_model(""), "pd2172f")
        self.assertEqual(detect_model(None), "pd2172f")

    def test_valid_package(self) -> None:
        self.assertTrue(valid_package("io.github.bubbledroid.test.overlay.power.pd2172f"))
        self.assertFalse(valid_package("io.github.bubbledroid.test-overlay"))
        self.assertFalse(valid_package("dev"))


if __name__ == "__main__":
    unittest.main()
