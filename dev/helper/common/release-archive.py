#!/usr/bin/env python3
"""Create or verify the deterministic resources release archive.

The release mirror keeps its inputs as an editable tree rooted at the project
directory (``releases/<tag>/assets/build/input/...``).  ``create`` packs that
tree into a single tarball whose members are exactly ``build/input/...`` paths;
a user downloads the tarball and extracts it at the project root.

Subcommands:
  create  <assets-dir> <archive-path>   write the archive deterministically
  sha256  <archive-path>                print the archive sha256
  members <archive-path>                print "<sha256>  <member>" per member
  verify  <archive-path> <sha256> ...   verify archive sha256 and member digests

Member digests are given as "<sha256>  <member>" pairs as extra arguments to
``verify``; it checks both the archive digest and every listed member.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import sys
import tarfile
from pathlib import Path

BLOCK = 1 << 20


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(BLOCK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def create(assets_dir: Path, archive_path: Path) -> None:
    if not assets_dir.is_dir():
        raise SystemExit(f"assets directory not found: {assets_dir}")
    members = sorted(
        (p for p in assets_dir.rglob("*") if p.is_file()),
        key=lambda p: p.relative_to(assets_dir).as_posix(),
    )
    if not members:
        raise SystemExit(f"no files under {assets_dir}")

    archive_path.parent.mkdir(parents=True, exist_ok=True)
    # Deterministic gzip: mtime=0, fixed filename field, fixed compression level.
    with archive_path.open("wb") as raw:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as gz:
            with tarfile.open(fileobj=gz, mode="w", format=tarfile.GNU_FORMAT) as tar:
                for path in members:
                    rel = path.relative_to(assets_dir).as_posix()
                    info = tarfile.TarInfo(rel)
                    info.size = path.stat().st_size
                    info.mtime = 0
                    info.mode = 0o644
                    info.uid = 0
                    info.gid = 0
                    info.uname = ""
                    info.gname = ""
                    with path.open("rb") as handle:
                        tar.addfile(info, handle)


def members(archive_path: Path) -> None:
    with tarfile.open(archive_path, "r:*") as tar:
        for info in sorted(tar.getmembers(), key=lambda m: m.name):
            if not info.isfile():
                continue
            handle = tar.extractfile(info)
            if handle is None:
                continue
            digest = hashlib.sha256()
            for chunk in iter(lambda: handle.read(BLOCK), b""):
                digest.update(chunk)
            print(f"{digest.hexdigest()}  {info.name}")


def verify(archive_path: Path, archive_sha: str, pairs: list[str]) -> None:
    actual = _sha256_file(archive_path)
    if archive_sha and actual != archive_sha:
        raise SystemExit(
            f"archive sha256 mismatch: {actual} != {archive_sha}"
        )

    expected: dict[str, str] = {}
    for entry in pairs:
        sha, sep, name = entry.partition("  ")
        if not sep:
            sha, sep, name = entry.partition(" ")
        if not sep or not sha or not name:
            raise SystemExit(f"invalid member digest entry: {entry!r}")
        expected[name] = sha.lower()

    found: dict[str, str] = {}
    with tarfile.open(archive_path, "r:*") as tar:
        for info in tar.getmembers():
            if not info.isfile():
                continue
            handle = tar.extractfile(info)
            if handle is None:
                continue
            digest = hashlib.sha256()
            for chunk in iter(lambda: handle.read(BLOCK), b""):
                digest.update(chunk)
            found[info.name] = digest.hexdigest()

    problems: list[str] = []
    for name, sha in sorted(expected.items()):
        if name not in found:
            problems.append(f"missing member: {name}")
        elif found[name] != sha:
            problems.append(f"{name} sha256 mismatch: {found[name]} != {sha}")
    for name in sorted(found):
        if name not in expected:
            problems.append(f"unexpected member: {name}")
    if problems:
        raise SystemExit("archive verification failed:\n  " + "\n  ".join(problems))
    print(f"archive ok: {actual} ({len(found)} members)")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)

    p_create = sub.add_parser("create", help="pack an assets tree deterministically")
    p_create.add_argument("assets_dir", type=Path)
    p_create.add_argument("archive_path", type=Path)

    p_sha = sub.add_parser("sha256", help="print the archive sha256")
    p_sha.add_argument("archive_path", type=Path)

    p_members = sub.add_parser("members", help="print per-member sha256 and path")
    p_members.add_argument("archive_path", type=Path)

    p_verify = sub.add_parser("verify", help="verify archive and member digests")
    p_verify.add_argument("archive_path", type=Path)
    p_verify.add_argument("archive_sha256", nargs="?", default="")
    p_verify.add_argument("pairs", nargs="*")
    return parser


def main() -> None:
    args = _parser().parse_args()
    if args.command == "create":
        create(args.assets_dir, args.archive_path)
    elif args.command == "sha256":
        print(_sha256_file(args.archive_path))
    elif args.command == "members":
        members(args.archive_path)
    elif args.command == "verify":
        verify(args.archive_path, args.archive_sha256, args.pairs)


if __name__ == "__main__":
    main()
