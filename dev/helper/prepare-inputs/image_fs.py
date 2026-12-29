#!/usr/bin/env python3
"""Print the filesystem type of an image: ext4, erofs or unknown."""

import struct
import sys

with open(sys.argv[1], "rb") as handle:
    head = handle.read(4096)
if len(head) >= 1082 and struct.unpack_from("<H", head, 1080)[0] == 0xEF53:
    print("ext4")
elif len(head) >= 1028 and struct.unpack_from("<I", head, 1024)[0] == 0xE0F5E1E2:
    print("erofs")
else:
    print("unknown")
