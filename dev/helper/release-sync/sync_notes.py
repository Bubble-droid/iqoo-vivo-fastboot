#!/usr/bin/env python3
"""Sync the archive sha256 row in a release notes table."""

import re
import sys

notes, archive_sha = sys.argv[1], sys.argv[2]
write = "--write" in sys.argv[3:]
line_re = re.compile(r"^(\|\s*`([^`]+)`\s*\|\s*`)([0-9a-f]{64})(`\s*\|)")
changed = []
out = []
with open(notes, encoding="utf-8") as handle:
    for line in handle.read().split("\n"):
        m = line_re.match(line)
        if m:
            name = m.group(2)
            new = archive_sha if name.endswith(".tar.gz") else None
            if new and m.group(3) != new:
                changed.append((name, m.group(3), new))
                line = line_re.sub(lambda x: x.group(1) + new + x.group(4), line, count=1)
        out.append(line)

for name, old, new in changed:
    print(f"  ~ {name}: {old} -> {new}", file=sys.stderr)
if not changed:
    print("  = notes sha256 already in sync", file=sys.stderr)

if write and changed:
    with open(notes, "w", encoding="utf-8") as handle:
        handle.write("\n".join(out))
