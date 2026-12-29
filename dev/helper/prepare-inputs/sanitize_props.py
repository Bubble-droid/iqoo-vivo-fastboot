#!/usr/bin/env python3
"""Sanitise a property snapshot read from adb or a file."""

import re
import subprocess
import sys

SENSITIVE = {
    "ro.boot.serialno",
    "ro.serialno",
    "ro.build.uuid",
    "ro.product.build.uuid",
    "ro.system.build.uuid",
    "ro.system_ext.build.uuid",
    "ro.vendor.build.uuid",
    "ro.odm.build.uuid",
    "ro.boot.vbmeta.device",
    "ro.boot.vbmeta.digest",
    "gsm.sim.operator.alpha",
    "gsm.sim.operator.numeric",
    "gsm.sim.operator.iso-country",
    "gsm.sim.state",
}

line_re = re.compile(r"^\[(?P<key>[^\]]+)\]:\s*\[(?P<value>.*)\]\s*$")

if sys.argv[1] == "adb":
    result = subprocess.run(
        ["adb", "shell", "getprop"], capture_output=True, text=True
    )
    if result.returncode != 0:
        sys.stderr.write(result.stderr)
        sys.exit(result.returncode)
    text = result.stdout
else:
    with open(sys.argv[1], encoding="utf-8", errors="replace") as src:
        text = src.read()

out = []
for line in text.splitlines():
    match = line_re.match(line)
    if match and match.group("key") in SENSITIVE:
        out.append(f"[{match.group('key')}]: []")
    else:
        out.append(line)

with open(sys.argv[2], "w", encoding="utf-8") as dst:
    dst.write("\n".join(out) + "\n")
