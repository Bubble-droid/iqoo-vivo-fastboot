#!/usr/bin/env python3
"""Extract one regular file member from a zip archive."""

import shutil
import sys
import zipfile


def main() -> int:
    if len(sys.argv) != 4:
        print(
            "usage: extract_zip_member.py ARCHIVE MEMBER OUTPUT",
            file=sys.stderr,
        )
        return 2
    archive, member, output = sys.argv[1:4]
    parts = member.split("/")
    if (
        not member
        or member.startswith("/")
        or "\\" in member
        or any(part in ("", ".", "..") for part in parts)
    ):
        print(f"unsafe zip member path: {member!r}", file=sys.stderr)
        return 1
    try:
        with zipfile.ZipFile(archive) as zf:
            try:
                info = zf.getinfo(member)
            except KeyError:
                print(f"member not found in archive: {member}", file=sys.stderr)
                return 1
            if info.is_dir():
                print(f"member is a directory: {member}", file=sys.stderr)
                return 1
            with zf.open(info) as source, open(output, "wb") as target:
                shutil.copyfileobj(source, target, 1024 * 1024)
    except (OSError, zipfile.BadZipFile) as exc:
        print(f"cannot extract {member}: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
