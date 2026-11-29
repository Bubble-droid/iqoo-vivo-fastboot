"""Constants shared by the converter modules."""

from __future__ import annotations

BLOCK = 4096
SPARSE_MAGIC = 0xED26FF3A

# Default size of the physical ``super`` partition.  14 GiB is the layout used
# by iQOO 9 / 9 Pro (PD2171 / PD2172).  When an ADB device is connected the
# converter reads the real size, rebooting it to the bootloader when ADB cannot
# provide it; otherwise other devices must pass --device-size.  A clean
# checkout never contains an installed package to inspect.
DEFAULT_DEVICE_SIZE = 0x380000000
METADATA_SIZE = 65536
METADATA_SLOTS = 3
SUPER_GROUP = "qti_dynamic_partitions"

EXT4_MAGIC_OFFSET = 0x438
EXT4_MAGIC = b"\x53\xef"

# AVB footer: 64 bytes at the end of the image, starting with this magic.
AVB_FOOTER_MAGIC = b"AVBf"
AVB_FOOTER_SIZE = 64
AVB_FOOTER_ORIGINAL_SIZE_OFFSET = 12
