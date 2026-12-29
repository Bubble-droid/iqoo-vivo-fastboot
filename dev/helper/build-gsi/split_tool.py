#!/usr/bin/env python3
"""Split a --tool command string into NUL-separated expanded tokens."""

import os
import shlex
import sys

try:
    parts = shlex.split(sys.argv[1])
except ValueError as exc:
    sys.stderr.write(f"build.sh: cannot parse --tool string: {exc}\n")
    sys.exit(2)
sys.stdout.write("\0".join(os.path.expanduser(a) for a in parts))
