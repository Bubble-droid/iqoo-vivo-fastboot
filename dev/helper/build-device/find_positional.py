#!/usr/bin/env python3
"""Print the first positional argument passed to build-device.sh, if any."""

import importlib.util
import sys
from pathlib import Path

COMMON = Path(__file__).resolve().parents[1] / "common" / "ota2fastboot_cli.py"
spec = importlib.util.spec_from_file_location("ota2fastboot_cli", COMMON)
ota_cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ota_cli)

result = ota_cli.find_positional(
    sys.argv[1:],
    extra_value_options=("--tool", "--skip", "--gsi-variant"),
)
if result is None:
    sys.exit(1)
print(result)
