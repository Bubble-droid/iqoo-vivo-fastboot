#!/usr/bin/env python3
"""Assemble the vendor image from an extracted OTA tree."""

import sys
from pathlib import Path

from ota2fastboot.log import Log
from ota2fastboot.stream import extract_partition

ota = Path(sys.argv[1])
out = Path(sys.argv[2])
extract_partition(
    "vendor",
    ota / "vendor.transfer.list",
    out,
    0,
    Log(out.with_suffix(".log")),
)
