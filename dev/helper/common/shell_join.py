#!/usr/bin/env python3
"""Print arguments joined into a single shell-quoted command line."""

import shlex
import sys

print(shlex.join(sys.argv[1:]))
