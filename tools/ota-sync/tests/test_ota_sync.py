"""Tests for the OTA rescue tool (no device required)."""

from __future__ import annotations

import argparse
import contextlib
import io
import sqlite3
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = TOOL_DIR.parents[1]
for path in (str(TOOL_DIR), str(REPO_ROOT)):
    if path not in sys.path:
        sys.path.insert(0, path)

from common.util import parse_size  # noqa: E402
from ota_sync import detect  # noqa: E402
from ota_sync.adb import AdbError, RemoteStat  # noqa: E402
from ota_sync.cli import make_parser  # noqa: E402
from ota_sync.session import (  # noqa: E402
    SyncSession,
    keep_candidates,
    safe_bound,
    segments_complete,
)
from ota_sync.state import SyncState, load_state, save_state  # noqa: E402


class SegmentLayoutTest(unittest.TestCase):
    def test_observed_five_segment_layout(self) -> None:
        total = 5_568_031_751
        segments = detect.derive_segments(total, 5)
        self.assertEqual(
            [(segment.start, segment.end) for segment in segments],
            [
                (0, 1_113_606_351),
                (1_113_606_351, 2_227_212_702),
                (2_227_212_702, 3_340_819_053),
                (3_340_819_053, 4_454_425_404),
                (4_454_425_404, 5_568_031_751),
            ],
        )

    def test_single_segment(self) -> None:
        segments = detect.derive_segments(100, 1)
        self.assertEqual([(s.start, s.end) for s in segments], [(0, 100)])

    def test_equal_segments(self) -> None:
        segments = detect.derive_segments(90, 3)
        self.assertEqual(
            [(s.start, s.end) for s in segments],
            [(0, 31), (31, 62), (62, 90)],
        )

    def test_zero_total_rejected(self) -> None:
        with self.assertRaises(ValueError):
            detect.derive_segments(0, 5)


class SelectionTest(unittest.TestCase):
    def test_total_priority(self) -> None:
        self.assertEqual(
            detect.pick_total(7, 100, 200, 300, 400), (7, "--total")
        )
        self.assertEqual(
            detect.pick_total(None, -1, 200, 300, 400),
            (200, "remote.xml totalBytes"),
        )
        self.assertEqual(
            detect.pick_total(None, -1, None, None, 400),
            (400, "HTTP Content-Length"),
        )
        self.assertEqual(detect.pick_total(None, -1, None, None, None), (0, ""))

    def test_segment_count(self) -> None:
        self.assertEqual(
            detect.pick_segment_count(7, 5, 100)[0], 7
        )
        self.assertEqual(
            detect.pick_segment_count(None, 5, 100)[0], 5
        )
        self.assertEqual(
            detect.pick_segment_count(None, 0, 2 << 20)[0],
            detect.DEFAULT_CORE_SIZE,
        )
        self.assertEqual(detect.pick_segment_count(None, 0, 1000)[0], 1)

    def test_md5_and_sha256(self) -> None:
        md5 = "8d8da289ee627b52c4a315a703ed5b7b"
        self.assertEqual(
            detect.pick_md5(md5, None, None), (md5, "--md5")
        )
        self.assertEqual(
            detect.pick_md5(None, md5, None),
            (md5, "HTTP x-kss-meta-md5"),
        )
        self.assertEqual(detect.pick_md5(None, "not-a-md5", None), (None, ""))

        sha = "a" * 64
        self.assertEqual(
            detect.pick_sha256(sha, None), (sha, "--sha256")
        )

    def test_path_helpers(self) -> None:
        self.assertEqual(
            detect.package_from_path(
                "/data/user_de/0/com.bbk.updater/databases/downloads.db"
            ),
            "com.bbk.updater",
        )
        self.assertEqual(
            detect.package_from_path(
                "/data/vivo-updater/com.bbk.updater/OTAPackage/x.zip"
            ),
            "com.bbk.updater",
        )
        self.assertEqual(
            detect.keep_basename("20240101abc.zip"),
            "ota-keep-20240101abc.zip",
        )
        self.assertEqual(
            detect.keep_basename("ota-keep-20240101abc.zip"),
            "ota-keep-20240101abc.zip",
        )

    def test_final_basename_strips_temp(self) -> None:
        self.assertEqual(
            detect.final_basename(
                "/data/vivo-updater/com.bbk.updater/OTAPackage/abc.zip.temp"
            ),
            "abc.zip",
        )
        self.assertEqual(
            detect.final_basename("ota-keep-abc.zip.temp"), "abc.zip"
        )
        self.assertEqual(detect.final_basename(None), "ota.zip")

    def test_path_candidates_include_temp(self) -> None:
        candidates = detect.path_candidates(
            {
                "_data": "/data/vivo-updater/com.bbk.updater/OTAPackage/abc.zip",
                "actual_path": (
                    "/data/vivo-updater/com.bbk.updater/OTAPackage/abc.zip.temp"
                ),
            },
            {"fullFilePath": "/data/vivo-updater/com.bbk.updater/OTAPackage/abc.zip"},
        )
        self.assertEqual(
            candidates,
            [
                "/data/vivo-updater/com.bbk.updater/OTAPackage/abc.zip",
                "/data/vivo-updater/com.bbk.updater/OTAPackage/abc.zip.temp",
            ],
        )

    def test_parse_size_is_reused(self) -> None:
        self.assertEqual(parse_size("5284163108"), 5_284_163_108)
        self.assertEqual(parse_size("5GiB"), 5 * 1024 ** 3)


class PrefsTest(unittest.TestCase):
    def test_element_text_and_attribute(self) -> None:
        raw = (
            b'<?xml version="1.0" encoding="utf-8" standalone="yes" ?>\n'
            b"<map>\n"
            b'  <string name="download_info">{"fileName":"abc.zip"}</string>\n'
            b'  <string name="legacy" value="x" />\n'
            b'  <int name="n" value="3" />\n'
            b"</map>\n"
        )
        values = detect.parse_pref_values(raw)
        self.assertEqual(values["download_info"], '{"fileName":"abc.zip"}')
        self.assertEqual(values["legacy"], "x")
        self.assertEqual(values["n"], "3")

    def test_broken_xml_is_ignored(self) -> None:
        self.assertEqual(detect.parse_pref_values(b"<map><string"), {})


class DatabaseTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "downloads.db"

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _create(self, schema: str, insert: str) -> None:
        connection = sqlite3.connect(self.db_path)
        try:
            connection.executescript(schema + insert)
            connection.commit()
        finally:
            connection.close()

    def test_downloads_table(self) -> None:
        self._create(
            """
            create table downloads(
                _id integer primary key autoincrement,
                uri text, _data text, status integer,
                total_bytes integer, current_bytes integer,
                complete_threads integer, download_type integer,
                check_sum text
            );
            """,
            """
            insert into downloads(
                uri, _data, status, total_bytes, current_bytes,
                complete_threads, download_type, check_sum
            ) values(
                'https://example/ota.zip',
                '/data/vivo-updater/com.bbk.updater/OTAPackage/ota.zip',
                193, -1, 0, 0, 5, null
            );
            """,
        )
        analysis = detect.analyze_db(str(self.db_path))
        self.assertEqual(analysis["table"], "downloads")
        self.assertEqual(analysis["row"]["download_type"], 5)
        self.assertEqual(analysis["row"]["status"], 193)
        self.assertEqual(
            analysis["row"]["_data"],
            "/data/vivo-updater/com.bbk.updater/OTAPackage/ota.zip",
        )

    def test_fallback_table(self) -> None:
        self._create(
            """
            create table download_tasks(
                id integer primary key,
                total_bytes integer,
                current_bytes integer,
                data text
            );
            """,
            "insert into download_tasks values(1, 100, 40, '/x.zip');",
        )
        analysis = detect.analyze_db(str(self.db_path))
        self.assertEqual(analysis["table"], "download_tasks")
        self.assertEqual(analysis["row"]["total_bytes"], 100)


class SafeBoundTest(unittest.TestCase):
    def test_aligned_segment(self) -> None:
        segment = detect.Segment(0, 4 * 65536)
        self.assertEqual(safe_bound(segment, 1), 0)
        self.assertEqual(safe_bound(segment, 2), 65536)
        self.assertEqual(safe_bound(segment, 4), 3 * 65536)
        # A complete segment still reports within one block of its end, which
        # is what the completion check expects.
        self.assertGreaterEqual(
            safe_bound(segment, 4), segment.end - 65536
        )

    def test_unaligned_start_is_not_trusted_early(self) -> None:
        segment = detect.Segment(100, 10 * 65536)
        # ceil(100 / 65536) == 1, so the first checked block is 1.
        self.assertEqual(safe_bound(segment, 1), 100)
        self.assertEqual(safe_bound(segment, 2), 65536)
        self.assertEqual(safe_bound(segment, 3), 2 * 65536)

    def test_clamped_to_segment_end(self) -> None:
        segment = detect.Segment(0, 1000)
        self.assertEqual(safe_bound(segment, 99), 1000)


class KeepCandidatesTest(unittest.TestCase):
    def test_prefers_source_tree(self) -> None:
        source = (
            "/data/vivo-updater/com.bbk.updater/OTAPackage/"
            "20231016abc.zip"
        )
        candidates = keep_candidates(source, "20231016abc.zip")
        self.assertEqual(
            candidates[0],
            "/data/vivo-updater/com.bbk.updater/OTAPackage/"
            ".ota-keep/ota-keep-20231016abc.zip",
        )
        self.assertIn(
            "/data/vivo-updater/.ota-keep/ota-keep-20231016abc.zip",
            candidates,
        )
        self.assertIn(
            "/data/local/tmp/ota-keep-20231016abc.zip", candidates
        )
        self.assertEqual(len(candidates), len(set(candidates)))

    def test_explicit_path_wins(self) -> None:
        self.assertEqual(
            keep_candidates("x", "x.zip", "/custom/keep.zip"),
            ["/custom/keep.zip"],
        )

    def test_no_source_uses_local_dirs(self) -> None:
        candidates = keep_candidates(None, "x.zip")
        self.assertEqual(
            candidates,
            ["/data/local/tmp/ota-keep-x.zip", "/data/local/ota-keep-x.zip"],
        )


class CliTest(unittest.TestCase):
    def test_no_keep_flag(self) -> None:
        args = make_parser().parse_args(["--no-keep"])
        self.assertTrue(args.no_keep)
        self.assertIsNone(args.keep)

    def test_keep_conflicts_with_no_keep(self) -> None:
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                make_parser().parse_args(["--keep", "/x", "--no-keep"])


class KeepFallbackTest(unittest.TestCase):
    """Old systems may refuse ``link()``; reads must fall back to the source."""

    class _Adb:
        def __init__(self) -> None:
            self.commands: list[str] = []

        def stat(self, path: str):
            if path == "/data/ota/x.zip":
                return RemoteStat(size=1000, allocated=1000, inode=9)
            return None

        def shell(self, command: str, timeout: float = 120) -> str:
            self.commands.append(command)
            if command.startswith("ln -f"):
                raise AdbError("link failed: EXDEV")
            return ""

    def test_link_failure_keeps_source_path(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            detection = detect.Detection(
                remote_path="/data/ota/x.zip",
                total=1000,
                segments=[detect.Segment(0, 1000)],
                package="com.bbk.updater",
            )
            args = argparse.Namespace(
                dest=temp_dir,
                keep=None,
                no_keep=False,
                no_watch=True,
                no_freeze=True,
                yes=True,
            )
            session = SyncSession(self._Adb(), detection, args)
            self.assertEqual(session.ensure_links(), 9)
            self.assertEqual(session.keep_path, "/data/ota/x.zip")


class CleanupTest(unittest.TestCase):
    class _Adb:
        def __init__(self) -> None:
            self.commands: list[str] = []

        def shell(self, command: str, timeout: float = 120) -> str:
            self.commands.append(command)
            return ""

    def _session(self, temp_dir: str):
        detection = detect.Detection(
            remote_path="/data/vivo-updater/com.bbk.updater/OTAPackage/x.zip",
            total=1000,
            segments=[detect.Segment(0, 1000)],
            package="com.bbk.updater",
        )
        args = argparse.Namespace(
            dest=temp_dir,
            keep=None,
            no_keep=False,
            no_watch=True,
            no_freeze=True,
            yes=True,
        )
        return SyncSession(self._Adb(), detection, args)

    def test_paths_exclude_source_and_are_unique(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            session = self._session(temp_dir)
            session.keep_path = (
                "/data/vivo-updater/com.bbk.updater/OTAPackage/.ota-keep/"
                "ota-keep-x.zip"
            )
            session.backup_path = (
                "/data/vivo-updater/com.bbk.updater/.ota-keep/ota-keep-x.zip"
            )
            paths = session.cleanup_paths()
            self.assertIn(session.keep_path, paths)
            self.assertIn(session.backup_path, paths)
            self.assertIn(session.mark, paths)
            self.assertIn(session.clean_path, paths)
            self.assertIn(session.done_path, paths)
            self.assertNotIn(session.source_path, paths)
            self.assertEqual(len(paths), len(set(paths)))

    def test_cleanup_removes_local_scratch(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            session = self._session(temp_dir)
            session.part.write_bytes(b"x")
            session.state_path.write_text("{}")
            session.cleanup()
            self.assertFalse(session.part.exists())
            self.assertFalse(session.state_path.exists())
            self.assertTrue(
                any("rm -f" in command for command in session.adb.commands)
            )


class SegmentsCompleteTest(unittest.TestCase):
    def test_frontier_block_is_slack(self) -> None:
        segments = [detect.Segment(0, 200_000), detect.Segment(200_000, 400_000)]
        self.assertFalse(segments_complete([100_000, 400_000], segments))
        self.assertTrue(segments_complete([199_000, 400_000], segments))

    def test_count_mismatch_is_incomplete(self) -> None:
        segments = [detect.Segment(0, 200_000)]
        self.assertFalse(segments_complete([], segments))
        self.assertFalse(segments_complete([0, 200_000], segments))


class AbortTest(unittest.TestCase):
    class _Adb:
        def __init__(self) -> None:
            self.commands: list[str] = []

        def shell(self, command: str, timeout: float = 120) -> str:
            self.commands.append(command)
            return ""

        def pids_of(self, package: str) -> list[int]:
            return [4242]

    def _session(self, temp_dir: str):
        detection = detect.Detection(
            remote_path="/data/vivo-updater/com.bbk.updater/OTAPackage/x.zip",
            total=1000,
            segments=[detect.Segment(0, 1000)],
            package="com.bbk.updater",
        )
        args = argparse.Namespace(
            dest=temp_dir,
            keep=None,
            no_keep=False,
            no_watch=False,
            no_freeze=False,
            yes=True,
        )
        session = SyncSession(self._Adb(), detection, args)
        session.keep_path = (
            "/data/vivo-updater/com.bbk.updater/OTAPackage/.ota-keep/ota-keep-x.zip"
        )
        session.part.write_bytes(b"x" * 1000)
        session.state_path.write_text("{}")
        return session

    def test_unfinished_abort_thaws_and_keeps_resume_files(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            session = self._session(temp_dir)
            session.abort()

            self.assertTrue(session.part.exists())
            self.assertTrue(session.state_path.exists())
            self.assertFalse(
                any(
                    session.keep_path in command
                    and command.startswith("rm -f")
                    for command in session.adb.commands
                )
            )
            self.assertTrue(
                any("kill -CONT 4242" in c for c in session.adb.commands)
            )
            mark_rm = next(
                i
                for i, c in enumerate(session.adb.commands)
                if c.startswith("rm -f") and session.mark in c
            )
            watchdog_kill = next(
                i
                for i, c in enumerate(session.adb.commands)
                if c.startswith("kill ")
            )
            self.assertLess(mark_rm, watchdog_kill)

    def test_finished_abort_removes_rescue_files(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            session = self._session(temp_dir)
            session.dest.write_bytes(b"x" * 1000)
            session.verified = True
            session.abort()

            self.assertFalse(session.part.exists())
            self.assertFalse(session.state_path.exists())
            self.assertTrue(
                any(
                    command.startswith("rm -f")
                    and session.keep_path in command
                    for command in session.adb.commands
                )
            )

    def test_stale_destination_keeps_resume_files(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            session = self._session(temp_dir)
            session.dest.write_bytes(b"old")
            session.abort()

            self.assertTrue(session.part.exists())
            self.assertTrue(session.state_path.exists())


class CatchUpTest(unittest.TestCase):
    class _Adb:
        def __init__(self, stat: RemoteStat) -> None:
            self._stat = stat

        def stat(self, path: str) -> RemoteStat:
            return self._stat

    def test_copies_current_physical_progress(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            detection = detect.Detection(
                remote_path="/data/ota/x.zip",
                total=1000,
                segments=[detect.Segment(0, 500), detect.Segment(500, 1000)],
                package="com.bbk.updater",
            )
            args = argparse.Namespace(
                dest=temp_dir,
                keep=None,
                no_keep=False,
                no_watch=True,
                no_freeze=True,
                yes=True,
            )
            session = SyncSession(
                self._Adb(RemoteStat(size=1000, allocated=1000, inode=7)),
                detection,
                args,
            )
            session.part.write_bytes(b"\0" * 1000)
            session.state = SyncState.fresh(
                7, 1000, [(0, 500), (500, 1000)]
            )
            session.probe_bounds = lambda copied: [300, 700]

            def fake_copy(handle, offset: int, length: int) -> int:
                handle.seek(offset)
                handle.write(b"x" * length)
                return length

            session.copy_range = fake_copy
            session.catch_up()

            self.assertEqual(session.state.copied, [300, 700])
            data = session.part.read_bytes()
            self.assertEqual(data[:300], b"x" * 300)
            self.assertEqual(data[300:500], b"\0" * 200)
            self.assertEqual(data[500:700], b"x" * 200)


class StateTest(unittest.TestCase):
    def test_roundtrip_and_inode_guard(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "state.json"
            segments = [(0, 100), (100, 200)]
            state = SyncState.fresh(42, 200, segments)
            state.copied = [50, 120]
            save_state(path, state)

            loaded = load_state(path, 42, 200, segments)
            self.assertIsNotNone(loaded)
            assert loaded is not None
            self.assertEqual(loaded.copied, [50, 120])

            self.assertIsNone(load_state(path, 43, 200, segments))
            self.assertIsNone(load_state(path, 42, 201, segments))

    def test_clamp(self) -> None:
        state = SyncState(
            inode=1,
            total=100,
            segments=[(0, 50), (50, 100)],
            copied=[-10, 200],
        )
        state.clamp()
        self.assertEqual(state.copied, [0, 100])


class ZipTest(unittest.TestCase):
    def test_zip_crc(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            good = Path(temp_dir) / "good.zip"
            with zipfile.ZipFile(good, "w", zipfile.ZIP_STORED) as archive:
                archive.writestr("a.txt", "hello")
            self.assertTrue(SyncSession.zip_test(good))

            bad = Path(temp_dir) / "bad.zip"
            bad.write_bytes(good.read_bytes()[:-8])
            self.assertFalse(SyncSession.zip_test(bad))


if __name__ == "__main__":
    unittest.main()
