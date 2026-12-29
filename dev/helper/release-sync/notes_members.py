#!/usr/bin/env python3
"""Print member digest pairs from a release notes table."""

import re
import sys

line_re = re.compile(r"^\|\s*`([^`]+)`\s*\|\s*`([0-9a-f]{64})`\s*\|")
with open(sys.argv[1], encoding="utf-8") as handle:
    for line in handle:
        m = line_re.match(line.rstrip("\n"))
        if m and m.group(1).startswith("build/input/"):
            print(f"{m.group(2)}  {m.group(1)}")
