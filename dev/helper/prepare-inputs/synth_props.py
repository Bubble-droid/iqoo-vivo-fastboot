#!/usr/bin/env python3
"""Synthesise a property snapshot from vendor, GSI and bootconfig inputs."""

import sys

vendor_path, gsi_path, hardware_path, out_path = sys.argv[1:5]


def parse(path):
    values = {}
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            text = handle.read()
    except OSError:
        return values
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip()
    return values


vendor = parse(vendor_path)
gsi = parse(gsi_path)

values = {}
for key in (
    "ro.board.platform",
    "ro.vndk.version",
    "ro.vendor.build.fingerprint",
    "ro.product.vendor.device",
    "ro.product.vendor.model",
    "ro.product.vendor.name",
):
    if key in vendor:
        values[key] = vendor[key]

# On a Treble device the system properties mirror the vendor ones.
for source, target in (
    ("ro.product.vendor.device", "ro.product.device"),
    ("ro.product.vendor.model", "ro.product.model"),
    ("ro.product.vendor.name", "ro.product.name"),
):
    if source in values:
        values[target] = values[source]

try:
    with open(hardware_path, encoding="utf-8", errors="replace") as handle:
        hardware = handle.read().strip()
except OSError:
    hardware = ""
if hardware:
    values["ro.boot.hardware"] = hardware

for key in (
    "ro.build.version.release",
    "ro.build.version.sdk",
    "ro.crdroid.version",
    "ro.crdroid.build.version",
):
    if key in gsi:
        values[key] = gsi[key]

with open(out_path, "w", encoding="utf-8") as dst:
    for key in sorted(values):
        dst.write(f"[{key}]: [{values[key]}]\n")
