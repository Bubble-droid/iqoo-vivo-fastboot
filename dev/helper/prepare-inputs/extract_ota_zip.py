#!/usr/bin/env python3
"""Safely extract an OTA zip archive into a destination directory."""

import os
import shutil
import stat
import sys
import zipfile

archive, dest = sys.argv[1], sys.argv[2]
root = os.path.realpath(dest)
os.makedirs(root, exist_ok=True)
extracted = 0
with zipfile.ZipFile(archive) as bundle:
    for info in bundle.infolist():
        name = info.filename
        parts = [part for part in name.split("/") if part]
        if not parts or name.startswith("/") or any(part in (".", "..") for part in parts):
            raise SystemExit(f"unsafe member in {archive}: {name!r}")
        target = os.path.realpath(os.path.join(root, *parts))
        if os.path.commonpath([root, target]) != root:
            raise SystemExit(f"member escapes extraction root: {name!r}")
        mode = (info.external_attr >> 16) & 0xFFFF
        if name.endswith("/") or stat.S_ISDIR(mode):
            os.makedirs(target, exist_ok=True)
            continue
        if stat.S_ISLNK(mode):
            raise SystemExit(f"symlink not supported in OTA archive: {name!r}")
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with bundle.open(info) as src, open(target, "wb") as dst:
            shutil.copyfileobj(src, dst, 1 << 20)
        if mode:
            os.chmod(target, stat.S_IMODE(mode))
        extracted += 1
if not extracted:
    raise SystemExit(f"empty archive: {archive}")
