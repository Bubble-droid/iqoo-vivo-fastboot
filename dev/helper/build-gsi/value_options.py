#!/usr/bin/env python3
"""Print ota2fastboot options that consume a value, one per line."""

import importlib.util
import sys
from pathlib import Path

COMMON = Path(__file__).resolve().parents[1] / "common" / "ota2fastboot_cli.py"
spec = importlib.util.spec_from_file_location("ota2fastboot_cli", COMMON)
ota_cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ota_cli)

for option in ota_cli.value_options():
    print(option)
