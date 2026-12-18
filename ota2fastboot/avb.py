"""Keep dm-verity and re-sign the AVB chain with a custom key.

This device's bootloader rejects the AVB disable flags: fstab ``avb=`` cannot
be removed, and both ``flags=1`` and ``flags=3`` fall back to fastboot.  The
build therefore keeps ``flags=0``, removes only the force-encryption flags
from the fstab files, recomputes the hash / hashtree footers of the modified
images, and re-signs the whole chain with the private key given by the
caller.

Three image groups are handled in place:

* ``boot.img`` / ``dtbo.img``: content untouched, vbmeta footer re-signed
  (a modified boot ramdisk would invalidate the boot header v4 signature);
* ``vendor_boot.img`` / ``vendor.img``: the newc cpio inside the LZ4 legacy
  ramdisk, or the file system (ext4 data blocks / compressed EROFS inode),
  is patched, then a new hash footer / dm-verity hashtree is computed;
* ``vbmeta_system`` / ``vbmeta_vgc`` / ``vbmeta``: rebuilt or re-signed with
  the custom key; the top-level chain descriptors keep the original rollback
  slots and only swap in the new public key for partitions we re-signed.

The fstab patch keeps every file size unchanged.  Removed flags are replaced
by spaces on the same line, so the cpio member size and the EROFS inode size
stay valid and no metadata has to be recomputed.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import re
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path

from .constants import AVB_FOOTER_MAGIC, AVB_FOOTER_SIZE
from .errors import ToolError
from .log import Log

LZ4_MAGIC = b"\x02\x21\x4c\x18"
LZ4_BLOCK = 8 * 1024 * 1024

# fstab flags that ask Android to verify a partition or to force encryption.
# ``keepverity`` / ``keepforceencrypt`` are the Magisk-style names that may
# appear when an image was already touched by a patcher.
REMOVE_EXACT = frozenset(
    {
        "avb",
        "avb_keys",
        "verify",
        "verity",
        "vverify",
        "verifyatboot",
        "keepverity",
        "keepforceencrypt",
        "forceencrypt",
        "forcefdeorfbe",
        "fileencryption",
        "keydirectory",
        "metadata_encryption",
    }
)
REMOVE_PREFIX = (
    "avb=",
    "avb_keys=",
    "fileencryption=",
    "forceencrypt=",
    "forcefdeorfbe=",
    "keydirectory=",
    "metadata_encryption=",
)

# When AVB is kept (custom-key re-signing) only the encryption flags may be
# removed: dropping ``avb=`` makes first-stage init fail to mount the logical
# partitions, which the bootloader turns into a fastboot reboot.
ENCRYPT_EXACT = frozenset(
    {
        "forceencrypt",
        "forcefdeorfbe",
        "fileencryption",
        "keydirectory",
        "metadata_encryption",
        "keepforceencrypt",
    }
)
ENCRYPT_PREFIX = (
    "fileencryption=",
    "forceencrypt=",
    "forcefdeorfbe=",
    "keydirectory=",
    "metadata_encryption=",
)
FSTAB_FIELDS = re.compile(
    r"^(\s*)(\S+)(\s+)(\S+)(\s+)(\S+)(\s+)(\S+)(\s+)(\S+)(.*)$"
)

_EROFS_MAGIC = 0xE0F5E1E2
_EROFS_SUPER_OFFSET = 1024

_EXT4_MAGIC = 0xEF53
_EXT4_SUPER_OFFSET = 1024
_EXT4_EXTENTS_FL = 0x00080000
_EXT4_INDEX_FL = 0x00001000
_EXT4_INCOMPAT_64BIT = 0x0080
_EXT4_INCOMPAT_EXTENTS = 0x0040
_EXT4_INCOMPAT_BIGALLOC = 0x0200
_EXT4_INCOMPAT_INLINE_DATA = 0x8000
_EXT4_EXTENT_MAGIC = 0xF30A

_LAYOUT_FLAT_PLAIN = 0
_LAYOUT_COMPRESSED_FULL = 1
_LAYOUT_FLAT_INLINE = 2
_LAYOUT_COMPRESSED_COMPACT = 3
_LAYOUT_CHUNK_BASED = 4

_TYPE_PLAIN = 0
_TYPE_HEAD1 = 1
_TYPE_NONHEAD = 2
_TYPE_HEAD2 = 3

_ADVISE_COMPACTED_2B = 0x0001
_ADVISE_BIG_PCLUSTER_1 = 0x0002
_ADVISE_INLINE_PCLUSTER = 0x0008
_FEATURE_INCOMPAT_LZ4_0PADDING = 0x00000001
_LI_D0_CBLKCNT = 1 << 11

_lz4_library: ctypes.CDLL | None = None


def _lz4() -> ctypes.CDLL:
    global _lz4_library
    if _lz4_library is None:
        name = ctypes.util.find_library("lz4")
        if not name:
            raise ToolError(
                "liblz4 not found; install liblz4 (for example "
                "`apt install liblz4-1`) or rebuild with --keep-avb"
            )
        library = ctypes.CDLL(name)
        library.LZ4_decompress_safe.argtypes = [
            ctypes.c_char_p,
            ctypes.c_char_p,
            ctypes.c_int,
            ctypes.c_int,
        ]
        library.LZ4_decompress_safe.restype = ctypes.c_int
        library.LZ4_compress_HC.argtypes = [
            ctypes.c_char_p,
            ctypes.c_char_p,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
        ]
        library.LZ4_compress_HC.restype = ctypes.c_int
        library.LZ4_compressBound.argtypes = [ctypes.c_int]
        library.LZ4_compressBound.restype = ctypes.c_int
        _lz4_library = library
    return _lz4_library


def _lz4_decompress(block: bytes, capacity: int) -> bytes:
    library = _lz4()
    destination = ctypes.create_string_buffer(capacity)
    size = library.LZ4_decompress_safe(block, destination, len(block), capacity)
    if size < 0:
        raise ToolError(f"LZ4 decompression failed ({size})")
    return destination.raw[:size]


def _lz4_decompress_auto(block: bytes) -> bytes:
    """Decompress one legacy-frame block without knowing its plain size."""
    for capacity in (LZ4_BLOCK, 32 * 1024 * 1024, 128 * 1024 * 1024):
        try:
            return _lz4_decompress(block, capacity)
        except ToolError:
            continue
    raise ToolError("LZ4 ramdisk block is larger than 128 MiB or corrupt")


def _lz4_compress(data: bytes, level: int = 12) -> bytes:
    library = _lz4()
    bound = library.LZ4_compressBound(len(data))
    destination = ctypes.create_string_buffer(bound)
    size = library.LZ4_compress_HC(
        data, destination, len(data), bound, level
    )
    if size <= 0:
        raise ToolError("LZ4 compression failed")
    return destination.raw[:size]


def _lz4_compress_best(data: bytes, limit: int) -> bytes:
    """Compress with decreasing effort until the result fits *limit*."""

    smallest: bytes | None = None
    for level in (12, 9, 6, 3):
        compressed = _lz4_compress(data, level)
        if smallest is None or len(compressed) < len(smallest):
            smallest = compressed
        if len(compressed) <= limit:
            return compressed
    raise ToolError(
        f"compressed data needs {len(smallest or b'')} bytes "
        f"but only {limit} are available"
    )


def _round_up(value: int, align: int) -> int:
    return (value + align - 1) // align * align


def strip_fstab_flags(
    data: bytes, remove_verity: bool = True
) -> tuple[bytes, list[str]]:
    """Remove AVB/verity/encryption flags while preserving the file length.

    Only the fifth fstab field (the fs_mgr flags) is edited.  The removed
    text is replaced with spaces on the same line, so the returned buffer
    always has the same size as *data*.  This keeps cpio member sizes and
    EROFS inode sizes unchanged.

    With *remove_verity* false only the force-encryption flags are removed.
    This is the mode used when the images are re-signed with a custom AVB
    key: the ``avb=``/``verify`` flags must stay or first-stage init cannot
    mount the logical partitions.
    """

    if remove_verity:
        exact, prefix = REMOVE_EXACT, REMOVE_PREFIX
    else:
        exact, prefix = ENCRYPT_EXACT, ENCRYPT_PREFIX
    text = data.decode("utf-8", "surrogateescape")
    output: list[str] = []
    removed: list[str] = []
    for line in text.splitlines(keepends=True):
        if line.endswith("\r\n"):
            body, newline = line[:-2], "\r\n"
        elif line.endswith("\n"):
            body, newline = line[:-1], "\n"
        elif line.endswith("\r"):
            body, newline = line[:-1], "\r"
        else:
            body, newline = line, ""

        stripped = body.strip()
        if not stripped or stripped.startswith("#"):
            output.append(line)
            continue

        match = FSTAB_FIELDS.match(body)
        if match is None:
            output.append(line)
            continue

        flags = match.group(10).split(",")
        kept: list[str] = []
        for flag in flags:
            if flag in exact or flag.startswith(prefix):
                removed.append(flag)
            else:
                kept.append(flag)
        if len(kept) == len(flags):
            output.append(line)
            continue

        if kept:
            new_body = "".join(match.groups()[:9]) + ",".join(kept) + match.group(11)
        else:
            new_body = "".join(match.groups()[:8]) + match.group(11)
        if len(new_body) > len(body):
            raise ToolError("fstab line grew while removing flags")
        new_body += " " * (len(body) - len(new_body))
        output.append(new_body + newline)

    patched = "".join(output).encode("utf-8", "surrogateescape")
    if len(patched) != len(data):
        raise ToolError("fstab patch changed the file size")
    return patched, removed


def _frame_blocks(frame: bytes) -> list[bytes]:
    if frame[:4] != LZ4_MAGIC:
        raise ToolError(f"unsupported ramdisk compression ({frame[:4].hex()})")
    blocks: list[bytes] = []
    position = 4
    while position + 4 <= len(frame):
        size = struct.unpack_from("<I", frame, position)[0]
        position += 4
        if size == 0:
            break
        if position + size > len(frame):
            raise ToolError("truncated LZ4 ramdisk frame")
        blocks.append(frame[position : position + size])
        position += size
    return blocks


def _build_frame(blocks: list[bytes]) -> bytes:
    output = bytearray(LZ4_MAGIC)
    for block in blocks:
        output += struct.pack("<I", len(block)) + block
    output += b"\0\0\0\0"
    return bytes(output)


def _ramdisk_layout(image: bytes) -> tuple[int, int, int, int, int]:
    """Return (ramdisk offset, ramdisk size, page, old pages, size field)."""
    if image[:8] == b"ANDROID!":
        header_version = struct.unpack_from("<I", image, 40)[0]
        if header_version < 3:
            raise ToolError(
                f"boot image header v{header_version} is not supported"
            )
        kernel_size, ramdisk_size = struct.unpack_from("<II", image, 8)
        header_size = struct.unpack_from("<I", image, 20)[0]
        page = 4096
        header_pages = _round_up(header_size, page) // page
        kernel_pages = _round_up(kernel_size, page) // page
        offset = (header_pages + kernel_pages) * page
        return offset, ramdisk_size, page, _round_up(ramdisk_size, page) // page, 12
    if image[:8] == b"VNDRBOOT":
        header_version = struct.unpack_from("<I", image, 8)[0]
        if header_version < 3:
            raise ToolError(
                f"vendor_boot image header v{header_version} is not supported"
            )
        page = struct.unpack_from("<I", image, 12)[0]
        ramdisk_size = struct.unpack_from("<I", image, 24)[0]
        header_size = struct.unpack_from("<I", image, 2096)[0]
        header_pages = _round_up(header_size, page) // page
        offset = header_pages * page
        return offset, ramdisk_size, page, _round_up(ramdisk_size, page) // page, 24
    raise ToolError("unknown boot image magic")


def _vendor_boot_table(
    image: bytes,
) -> tuple[int, int, int] | None:
    """Return (table offset, entry count, entry size) for vendor_boot v4."""

    if image[:8] != b"VNDRBOOT":
        return None
    header_version = struct.unpack_from("<I", image, 8)[0]
    if header_version < 4:
        return None
    page = struct.unpack_from("<I", image, 12)[0]
    ramdisk_size = struct.unpack_from("<I", image, 24)[0]
    header_size = struct.unpack_from("<I", image, 2096)[0]
    dtb_size = struct.unpack_from("<I", image, 2100)[0]
    entry_num, entry_size = struct.unpack_from("<II", image, 2116)
    if not entry_num or not entry_size:
        return None
    header_pages = _round_up(header_size, page) // page
    table_offset = (
        header_pages * page
        + _round_up(ramdisk_size, page)
        + _round_up(dtb_size, page)
    )
    if table_offset + entry_num * entry_size > len(image):
        raise ToolError("truncated vendor ramdisk table")
    return table_offset, entry_num, entry_size


def _vendor_boot_table_entry(image: bytes, old_size: int) -> int | None:
    """Return the file offset of the whole-ramdisk table entry, if any."""

    table = _vendor_boot_table(image)
    if table is None:
        return None
    table_offset, entry_num, entry_size = table
    entries = []
    for index in range(entry_num):
        base = table_offset + index * entry_size
        ramdisk_size, ramdisk_offset = struct.unpack_from("<II", image, base)
        entries.append((base, ramdisk_offset, ramdisk_size))
    if len(entries) != 1 or entries[0][1] != 0 or entries[0][2] != old_size:
        raise ToolError(
            "multi-fragment vendor ramdisk tables are not supported; rebuild "
            "with --keep-avb"
        )
    return entries[0][0]


def _patch_cpio(
    plain: bytearray, removed: list[str], remove_verity: bool = True
) -> list[str]:
    """Patch every ``fstab.qcom`` member in a newc cpio archive in place."""

    position = 0
    changed: list[str] = []
    while True:
        if plain[position : position + 6] != b"070701":
            raise ToolError(f"bad cpio magic at offset {position}")
        fields = [
            int(
                plain[position + 6 + index * 8 : position + 6 + (index + 1) * 8],
                16,
            )
            for index in range(13)
        ]
        name_size = fields[11]
        file_size = fields[6]
        mode = fields[1]
        name_start = position + 110
        name = bytes(plain[name_start : name_start + name_size - 1])
        position = _round_up(name_start + name_size, 4)
        body_start = position
        body = bytes(plain[body_start : body_start + file_size])
        position = _round_up(body_start + file_size, 4)

        basename = name.rsplit(b"/", 1)[-1]
        is_regular = (mode & 0o170000) == 0o100000
        is_fstab = basename == b"fstab" or basename.startswith(b"fstab.")
        if is_fstab and is_regular and file_size:
            patched, flags = strip_fstab_flags(body, remove_verity)
            if flags:
                plain[body_start : body_start + file_size] = patched
                changed.append(name.decode("utf-8", "replace"))
                removed.extend(flags)
        if name == b"TRAILER!!!":
            break
    return changed


def patch_ramdisk_image(
    path: Path, log: Log, remove_verity: bool = True
) -> dict | None:
    """Patch ``boot.img`` or ``vendor_boot.img`` in place."""

    image = path.read_bytes()
    try:
        offset, size, page, old_pages, size_field = _ramdisk_layout(image)
    except ToolError as error:
        raise ToolError(f"{path.name}: {error}; rebuild with --keep-avb") from error
    if not size:
        log(f"  {path.name}: skipped (empty ramdisk)")
        return None

    frame = image[offset : offset + size]
    try:
        blocks = _frame_blocks(frame)
    except ToolError as error:
        raise ToolError(f"{path.name}: {error}; rebuild with --keep-avb") from error
    plains = [_lz4_decompress_auto(block) for block in blocks]
    plain = bytearray(b"".join(plains))

    removed: list[str] = []
    changed = _patch_cpio(plain, removed, remove_verity)
    if not changed:
        log(f"  {path.name}: no fstab flags to remove")
        return None

    new_plain = bytes(plain)
    old_plain = b"".join(plains)
    differences = [
        index for index, (before, after) in enumerate(zip(old_plain, new_plain))
        if before != after
    ]
    if not differences:
        log(f"  {path.name}: no fstab flags to remove")
        return None
    first, last = min(differences), max(differences) + 1

    new_blocks: list[bytes] = []
    start = 0
    for block, plain_block in zip(blocks, plains):
        end = start + len(plain_block)
        if first < end and last > start:
            new_blocks.append(_lz4_compress(new_plain[start:end]))
        else:
            new_blocks.append(block)
        start = end
    new_frame = _build_frame(new_blocks)

    capacity = old_pages * page
    if len(new_frame) > capacity:
        # Recompressing every block with the same 8 MiB input size is the
        # fallback when the original block boundaries are unlucky.
        fallback: list[bytes] = []
        for start in range(0, len(new_plain), LZ4_BLOCK):
            fallback.append(_lz4_compress(new_plain[start : start + LZ4_BLOCK]))
        new_frame = _build_frame(fallback)
    if len(new_frame) > capacity:
        raise ToolError(
            f"{path.name}: patched ramdisk needs {len(new_frame)} bytes but "
            f"only {capacity} are reserved"
        )

    signature_size = 0
    if image[:8] == b"ANDROID!":
        header_version = struct.unpack_from("<I", image, 40)[0]
        if header_version >= 4 and len(image) >= 1584:
            signature_size = struct.unpack_from("<I", image, 1580)[0]
    if signature_size:
        # The boot signature starts at the page boundary after the ramdisk.
        # A frame that still fits in the same page count keeps the signature
        # where it is; only crossing that boundary would move it.
        new_pages = _round_up(len(new_frame), page) // page
        if new_pages > old_pages:
            raise ToolError(
                f"{path.name}: patched ramdisk needs {len(new_frame)} bytes "
                f"but the signed ramdisk area is only {capacity}"
            )
        header_size = len(new_frame) if new_pages == old_pages else capacity
        zero_to = capacity
    else:
        # Keep the following sections (vendor_boot dtb/table) at their
        # original offsets if the ramdisk shrinks by more than one page.
        new_pages = _round_up(len(new_frame), page) // page
        header_size = len(new_frame) if new_pages == old_pages else capacity
        zero_to = capacity

    table_entry = (
        _vendor_boot_table_entry(image, size)
        if image[:8] == b"VNDRBOOT"
        else None
    )

    with path.open("r+b") as stream:
        stream.seek(offset)
        stream.write(new_frame)
        stream.write(b"\0" * (zero_to - len(new_frame)))
        stream.seek(size_field)
        stream.write(struct.pack("<I", header_size))
        if table_entry is not None:
            stream.seek(table_entry)
            stream.write(struct.pack("<I", len(new_frame)))

    log(
        f"  {path.name}: {', '.join(changed)} "
        f"({len(removed)} flags removed, ramdisk {size} -> {len(new_frame)} bytes)"
    )
    return {
        "file": path.name,
        "entries": changed,
        "flags": removed,
        "ramdisk_size": len(new_frame),
        "ramdisk_capacity": capacity,
    }


class ErofsImage:
    """Minimal read/write EROFS accessor for fstab patching."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.stream = path.open("r+b")
        self.stream.seek(_EROFS_SUPER_OFFSET)
        superblock = self.stream.read(128)
        if len(superblock) < 128:
            raise ToolError("truncated EROFS superblock")
        (
            magic,
            _checksum,
            _feature_compat,
            block_size_bits,
            _superblock_extslots,
            root_nid,
            _inodes,
            _epoch,
            _fixed_nsec,
            _blocks,
            meta_block,
            _xattr_block,
            _uuid,
            _volume_name,
            feature_incompat,
            _u1,
            _extra_devices,
            _device_slot_offset,
            directory_block_bits,
            _xattr_prefix_count,
            _xattr_prefix_start,
            _packed_nid,
            _xattr_filter_reserved,
            _reserved,
        ) = struct.unpack("<IIIBBHQQIIII16s16sIHHHBBIQB23s", superblock)
        if magic != _EROFS_MAGIC:
            raise ToolError(f"not an EROFS image (magic 0x{magic:08x})")
        self.block_size = 1 << block_size_bits
        self.root_nid = root_nid
        self.meta_block = meta_block
        self.xattr_block = _xattr_block
        self.feature_incompat = feature_incompat
        self.directory_block_size = 1 << (directory_block_bits or block_size_bits)
        self.lz4_zero_padding = bool(
            feature_incompat & _FEATURE_INCOMPAT_LZ4_0PADDING
        )

    def close(self) -> None:
        self.stream.close()

    def __enter__(self) -> "ErofsImage":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def _read_at(self, offset: int, size: int) -> bytes:
        self.stream.seek(offset)
        return self.stream.read(size)

    def _write_at(self, offset: int, data: bytes) -> None:
        self.stream.seek(offset)
        self.stream.write(data)

    def inode(self, nid: int) -> dict:
        location = self.meta_block * self.block_size + nid * 32
        raw = self._read_at(location, 64)
        if len(raw) < 32:
            raise ToolError(f"truncated inode {nid}")
        fmt, xattr_icount, mode = struct.unpack_from("<HHH", raw, 0)
        version = fmt & 1
        layout = (fmt >> 1) & 7
        xattr_size = 12 + (xattr_icount - 1) * 4 if xattr_icount else 0
        if version == 0:
            size = struct.unpack_from("<I", raw, 8)[0]
            inode_size = 32
        else:
            size = struct.unpack_from("<Q", raw, 8)[0]
            inode_size = 64
        block_address = struct.unpack_from("<I", raw, 16)[0]
        return {
            "nid": nid,
            "location": location,
            "format": fmt,
            "version": version,
            "layout": layout,
            "mode": mode,
            "size": size,
            "block_address": block_address,
            "inode_size": inode_size,
            "xattr_size": xattr_size,
            "inline_offset": location + inode_size + xattr_size,
        }

    def read_data(self, inode: dict) -> bytes:
        layout = inode["layout"]
        size = inode["size"]
        if layout == _LAYOUT_FLAT_PLAIN:
            return self._read_at(inode["block_address"] * self.block_size, size)
        if layout == _LAYOUT_FLAT_INLINE:
            full = (size // self.block_size) * self.block_size
            tail = size - full
            data = b""
            if full:
                data = self._read_at(inode["block_address"] * self.block_size, full)
            if tail:
                data += self._read_at(inode["inline_offset"], tail)
            return data
        if layout == _LAYOUT_COMPRESSED_COMPACT:
            info = self.compact_pcluster(inode)
            if info["type"] not in (_TYPE_HEAD1, _TYPE_HEAD2):
                raise ToolError(
                    f"unsupported EROFS lcluster type {info['type']} "
                    f"for nid {inode['nid']}"
                )
            if (info["algorithm"] & 0x0F) != 0:
                raise ToolError(
                    f"unsupported EROFS compression algorithm "
                    f"{info['algorithm'] & 0x0F}"
                )
            pcluster_size = info["compressed_blocks"] * self.block_size
            block = self._read_at(info["pblk"] * self.block_size, pcluster_size)
            if self.lz4_zero_padding:
                start = 0
                while start < len(block) and block[start] == 0:
                    start += 1
                if start == len(block):
                    raise ToolError(
                        f"empty EROFS pcluster for nid {inode['nid']}"
                    )
            else:
                start = 0
            # One compressed cluster can cover several logical clusters.  The
            # buffer is slightly larger than the file so a tail lcluster that
            # decompresses past i_size still validates.
            lcluster = 1 << info["lcluster_bits"]
            capacity = _round_up(size, lcluster) + lcluster
            decompressed = _lz4_decompress(block[start:], capacity)
            if len(decompressed) < size:
                raise ToolError(
                    f"EROFS pcluster for nid {inode['nid']} is too short"
                )
            return decompressed[:size]
        raise ToolError(
            f"unsupported EROFS data layout {layout} for nid {inode['nid']}"
        )

    def write_data(self, inode: dict, data: bytes) -> None:
        if len(data) != inode["size"]:
            raise ToolError("EROFS fstab patch changed the file size")
        layout = inode["layout"]
        if layout == _LAYOUT_FLAT_PLAIN:
            self._write_at(inode["block_address"] * self.block_size, data)
            return
        if layout == _LAYOUT_FLAT_INLINE:
            full = (len(data) // self.block_size) * self.block_size
            if full:
                self._write_at(inode["block_address"] * self.block_size, data[:full])
            if full < len(data):
                self._write_at(inode["inline_offset"], data[full:])
            return
        if layout == _LAYOUT_COMPRESSED_COMPACT:
            info = self.compact_pcluster(inode)
            if info["type"] not in (_TYPE_HEAD1, _TYPE_HEAD2) or (
                info["algorithm"] & 0x0F
            ) != 0:
                raise ToolError(
                    f"unsupported EROFS compressed fstab inode {inode['nid']}"
                )
            pcluster_size = info["compressed_blocks"] * self.block_size
            compressed = _lz4_compress_best(data, pcluster_size)
            if self.lz4_zero_padding:
                payload = b"\0" * (pcluster_size - len(compressed)) + compressed
            else:
                payload = compressed + b"\0" * (pcluster_size - len(compressed))
            self._write_at(info["pblk"] * self.block_size, payload)
            return
        raise ToolError(
            f"unsupported EROFS data layout {layout} for nid {inode['nid']}"
        )

    def list_directory(self, nid: int) -> dict[str, tuple[int, int]]:
        inode = self.inode(nid)
        data = self.read_data(inode)
        entries: dict[str, tuple[int, int]] = {}
        block_size = self.directory_block_size
        for start in range(0, len(data), block_size):
            block = data[start : start + block_size]
            if len(block) < 12:
                continue
            name_offset = struct.unpack_from("<H", block, 8)[0]
            if name_offset == 0 or name_offset % 12:
                continue
            count = name_offset // 12
            for index in range(count):
                entry_nid, entry_name_offset, file_type, _ = struct.unpack_from(
                    "<QHBB", block, index * 12
                )
                if index + 1 < count:
                    next_offset = struct.unpack_from(
                        "<H", block, (index + 1) * 12 + 8
                    )[0]
                else:
                    next_offset = len(block)
                if entry_name_offset >= len(block):
                    continue
                name = block[entry_name_offset:next_offset].split(b"\0", 1)[0].decode(
                    "utf-8", "replace"
                )
                entries[name] = (entry_nid, file_type)
        return entries

    def find(self, path: str) -> int:
        nid = self.root_nid
        for component in [part for part in path.split("/") if part]:
            entries = self.list_directory(nid)
            if component not in entries:
                raise KeyError(component)
            nid = entries[component][0]
        return nid

    def compact_pcluster(self, inode: dict) -> dict:
        """Decode the first lcluster of a compacted-index EROFS inode.

        The compacted index bit-packs lcluster entries into 8-byte (two 4-byte
        entries) or 32-byte (sixteen 2-byte entries) packs.  Only the first
        lcluster is needed: it carries the pcluster address used by the whole
        file.
        """

        location = inode["location"]
        header_offset = _round_up(
            location + inode["inode_size"] + inode["xattr_size"], 8
        )
        header = self._read_at(header_offset, 8)
        if len(header) < 8:
            raise ToolError(f"truncated EROFS map header for nid {inode['nid']}")
        advise = struct.unpack_from("<H", header, 4)[0]
        algorithm = header[6]
        cluster_bits = header[7] & 0x07
        if advise & _ADVISE_INLINE_PCLUSTER:
            raise ToolError(
                f"inline EROFS pcluster is not supported (nid {inode['nid']})"
            )

        block_bits = self.block_size.bit_length() - 1
        lcluster_bits = block_bits + cluster_bits
        lcluster_size = 1 << lcluster_bits
        total_index = (inode["size"] + lcluster_size - 1) >> lcluster_bits
        ebase = header_offset + 8

        compacted_4b_initial = ((32 - ebase % 32) // 4) & 7
        compacted_2b = 0
        if advise & _ADVISE_COMPACTED_2B and compacted_4b_initial < total_index:
            compacted_2b = ((total_index - compacted_4b_initial) // 16) * 16

        position = ebase
        shift = 2
        index = 0
        if index >= compacted_4b_initial:
            position += compacted_4b_initial * 4
            index -= compacted_4b_initial
            if index < compacted_2b:
                shift = 1
            else:
                position += compacted_2b * 2
                index -= compacted_2b
        position += index * (1 << shift)

        if shift == 2:
            count = 2
        elif lcluster_bits <= 12:
            count = 16
        else:
            raise ToolError("unsupported EROFS compacted index")
        pack_size = count << shift
        pack_start = position & ~(pack_size - 1)
        entry_index = (position - pack_start) >> shift
        low_bits = max(lcluster_bits, 12)
        encode_bits = ((pack_size - 4) * 8) >> (count.bit_length() - 1)

        def entry_at(entry: int) -> tuple[int, int]:
            bit = entry * encode_bits
            word = int.from_bytes(
                self._read_at(pack_start + bit // 8, 4), "little"
            ) >> (bit % 8)
            return word & ((1 << low_bits) - 1), (word >> low_bits) & 3

        cluster_offset, entry_type = entry_at(entry_index)
        pblk = 0
        if entry_type in (_TYPE_HEAD1, _TYPE_HEAD2):
            big_pcluster = bool(advise & _ADVISE_BIG_PCLUSTER_1)
            blocks = 0 if big_pcluster else 1
            cursor = entry_index
            while cursor > 0:
                cursor -= 1
                value, kind = entry_at(cursor)
                if kind == _TYPE_NONHEAD:
                    if big_pcluster:
                        if value & _LI_D0_CBLKCNT:
                            cursor -= 1
                            blocks += value & ~_LI_D0_CBLKCNT
                            continue
                        if value <= 1:
                            raise ToolError("corrupt EROFS pcluster chain")
                        cursor -= value - 2
                        continue
                    cursor -= value
                if cursor >= 0:
                    blocks += 1
            pblk = (
                struct.unpack(
                    "<I", self._read_at(pack_start + pack_size - 4, 4)
                )[0]
                + blocks
            )
        return {
            "type": entry_type,
            "cluster_offset": cluster_offset,
            "pblk": pblk,
            "lcluster_bits": lcluster_bits,
            "total_index": total_index,
            "compressed_blocks": inode["block_address"],
            "advise": advise,
            "algorithm": algorithm,
        }


class Ext4Image:
    """Minimal in-place accessor for an ext4 vendor image.

    Only the data blocks of a regular file are rewritten.  The inode, extent
    tree, xattrs, timestamps and checksums are left untouched, so a same-size
    fstab replacement does not require journal or metadata updates.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self.stream = path.open("r+b")
        self.stream.seek(_EXT4_SUPER_OFFSET)
        superblock = self.stream.read(1024)
        if len(superblock) < 1024:
            self.close()
            raise ToolError("truncated ext4 superblock")
        magic = struct.unpack_from("<H", superblock, 56)[0]
        if magic != _EXT4_MAGIC:
            self.close()
            raise ToolError(f"not an ext4 image (magic 0x{magic:04x})")
        feature_incompat = struct.unpack_from("<I", superblock, 96)[0]
        if feature_incompat & _EXT4_INCOMPAT_BIGALLOC:
            self.close()
            raise ToolError("ext4 bigalloc is not supported")
        if feature_incompat & _EXT4_INCOMPAT_INLINE_DATA:
            self.close()
            raise ToolError("ext4 inline_data is not supported")
        if not feature_incompat & _EXT4_INCOMPAT_EXTENTS:
            self.close()
            raise ToolError("ext4 without extents is not supported")
        self.block_size = 1024 << struct.unpack_from("<I", superblock, 24)[0]
        self.first_data_block = struct.unpack_from("<I", superblock, 20)[0]
        self.inodes_per_group = struct.unpack_from("<I", superblock, 40)[0]
        self.inode_size = struct.unpack_from("<H", superblock, 88)[0] or 128
        self.is_64bit = bool(feature_incompat & _EXT4_INCOMPAT_64BIT)
        if self.is_64bit:
            self.desc_size = max(
                struct.unpack_from("<H", superblock, 254)[0], 64
            )
        else:
            self.desc_size = 32

    def close(self) -> None:
        self.stream.close()

    def __enter__(self) -> "Ext4Image":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def _read_at(self, offset: int, size: int) -> bytes:
        self.stream.seek(offset)
        return self.stream.read(size)

    def _write_at(self, offset: int, data: bytes) -> None:
        self.stream.seek(offset)
        self.stream.write(data)

    def inode(self, ino: int) -> dict:
        if ino < 1 or not self.inodes_per_group:
            raise ToolError(f"invalid ext4 inode {ino}")
        group = (ino - 1) // self.inodes_per_group
        index = (ino - 1) % self.inodes_per_group
        descriptor_offset = (
            (self.first_data_block + 1) * self.block_size
            + group * self.desc_size
        )
        descriptor = self._read_at(descriptor_offset, self.desc_size)
        if len(descriptor) < 32:
            raise ToolError(f"truncated ext4 group descriptor {group}")
        table = struct.unpack_from("<I", descriptor, 8)[0]
        if self.is_64bit and len(descriptor) >= 44:
            table |= struct.unpack_from("<I", descriptor, 40)[0] << 32
        location = table * self.block_size + index * self.inode_size
        raw = self._read_at(location, self.inode_size)
        if len(raw) < 32:
            raise ToolError(f"truncated ext4 inode {ino}")
        mode = struct.unpack_from("<H", raw, 0)[0]
        size = struct.unpack_from("<I", raw, 4)[0]
        if self.inode_size >= 112:
            size |= struct.unpack_from("<I", raw, 108)[0] << 32
        flags = struct.unpack_from("<I", raw, 32)[0]
        return {
            "ino": ino,
            "location": location,
            "mode": mode,
            "size": size,
            "flags": flags,
        }

    def _extent_tree(self, node: bytes) -> list[tuple[int, int, int, bool]]:
        if len(node) < 12:
            raise ToolError("truncated ext4 extent header")
        magic = struct.unpack_from("<H", node, 0)[0]
        if magic != _EXT4_EXTENT_MAGIC:
            raise ToolError(f"bad ext4 extent magic 0x{magic:04x}")
        entries = struct.unpack_from("<H", node, 2)[0]
        depth = struct.unpack_from("<H", node, 6)[0]
        if entries > (len(node) - 12) // 12:
            raise ToolError("corrupt ext4 extent header")
        result: list[tuple[int, int, int, bool]] = []
        if depth == 0:
            for index in range(entries):
                base = 12 + index * 12
                logical = struct.unpack_from("<I", node, base)[0]
                raw_length = struct.unpack_from("<H", node, base + 4)[0]
                start_hi = struct.unpack_from("<H", node, base + 6)[0]
                start_lo = struct.unpack_from("<I", node, base + 8)[0]
                physical = start_lo | (start_hi << 32)
                unwritten = raw_length > 32768
                length = raw_length - 32768 if unwritten else raw_length
                if length <= 0:
                    raise ToolError("corrupt ext4 extent length")
                result.append((logical, length, physical, unwritten))
            return result

        for index in range(entries):
            base = 12 + index * 12
            leaf_lo = struct.unpack_from("<I", node, base + 4)[0]
            leaf_hi = struct.unpack_from("<H", node, base + 8)[0]
            leaf = self._read_at(
                (leaf_lo | (leaf_hi << 32)) * self.block_size,
                self.block_size,
            )
            result.extend(self._extent_tree(leaf))
        return result

    def extents(self, inode: dict) -> list[tuple[int, int, int, bool]]:
        if not inode["flags"] & _EXT4_EXTENTS_FL:
            raise ToolError(f"ext4 inode {inode['ino']} has no extent tree")
        root = self._read_at(inode["location"] + 40, 60)
        return self._extent_tree(root)

    def read_data(self, inode: dict) -> bytes:
        size = inode["size"]
        data = bytearray(size)
        for logical, length, physical, unwritten in self.extents(inode):
            offset = logical * self.block_size
            if offset >= size:
                continue
            count = min(length * self.block_size, size - offset)
            if unwritten:
                continue
            data[offset : offset + count] = self._read_at(
                physical * self.block_size, count
            )
        return bytes(data)

    def write_data(self, inode: dict, data: bytes) -> None:
        size = inode["size"]
        if len(data) != size:
            raise ToolError("ext4 fstab patch changed the file size")
        extents = self.extents(inode)
        covered = 0
        for logical, length, _physical, _unwritten in sorted(extents):
            start = logical * self.block_size
            if start > covered:
                raise ToolError(
                    f"ext4 inode {inode['ino']} has a hole before offset {start}"
                )
            covered = max(covered, min((logical + length) * self.block_size, size))
        if covered < size:
            raise ToolError(
                f"ext4 inode {inode['ino']} has a hole at offset {covered}"
            )
        for logical, length, physical, unwritten in extents:
            if unwritten:
                continue
            offset = logical * self.block_size
            if offset >= size:
                continue
            count = min(length * self.block_size, size - offset)
            self._write_at(physical * self.block_size, data[offset : offset + count])

    def list_directory(self, ino: int) -> dict[str, tuple[int, int]]:
        inode = self.inode(ino)
        if (inode["mode"] & 0xF000) != 0x4000:
            raise ToolError(f"ext4 inode {ino} is not a directory")
        data = self.read_data(inode)
        indexed = bool(inode["flags"] & _EXT4_INDEX_FL)
        entries: dict[str, tuple[int, int]] = {}
        for block_index, start in enumerate(
            range(0, len(data), self.block_size)
        ):
            if indexed and block_index == 0:
                # The htree root holds the index, not directory entries.
                continue
            block = data[start : start + self.block_size]
            position = 0
            while position + 8 <= len(block):
                entry_ino = struct.unpack_from("<I", block, position)[0]
                record_size = struct.unpack_from("<H", block, position + 4)[0]
                name_size = block[position + 6]
                file_type = block[position + 7]
                if record_size < 8 or position + record_size > len(block):
                    break
                if (
                    entry_ino
                    and name_size
                    and position + 8 + name_size <= len(block)
                ):
                    name = block[
                        position + 8 : position + 8 + name_size
                    ].decode("utf-8", "replace")
                    entries[name] = (entry_ino, file_type)
                position += record_size
        return entries

    def find(self, path: str) -> int:
        ino = 2
        for component in [part for part in path.split("/") if part]:
            entries = self.list_directory(ino)
            if component not in entries:
                raise KeyError(component)
            ino = entries[component][0]
        return ino


def patch_ext4_image(
    path: Path, log: Log, remove_verity: bool = True
) -> dict | None:
    """Patch the ``/etc/fstab.*`` files inside an ext4 vendor image."""

    try:
        image = Ext4Image(path)
    except ToolError as error:
        raise ToolError(f"{path.name}: {error}; rebuild with --keep-avb") from error

    changed: list[str] = []
    removed: list[str] = []
    try:
        try:
            etc_nid = image.find("/etc")
        except KeyError:
            log(f"  {path.name}: no /etc directory")
            return None
        entries = image.list_directory(etc_nid)
        for name, (nid, _file_type) in sorted(entries.items()):
            if not name.startswith("fstab."):
                continue
            inode = image.inode(nid)
            if (inode["mode"] & 0xF000) != 0x8000:
                continue
            data = image.read_data(inode)
            patched, flags = strip_fstab_flags(data, remove_verity)
            if not flags:
                continue
            image.write_data(inode, patched)
            _, remaining = strip_fstab_flags(image.read_data(inode), remove_verity)
            if remaining:
                raise ToolError(
                    f"{path.name}: /etc/{name} still has removable flags"
                )
            changed.append(f"/etc/{name}")
            removed.extend(flags)
        if not changed:
            log(f"  {path.name}: no fstab flags to remove")
            return None
    finally:
        image.close()

    log(
        f"  {path.name}: {', '.join(changed)} "
        f"({len(removed)} flags removed)"
    )
    return {
        "file": path.name,
        "entries": changed,
        "flags": removed,
        "fs": "ext4",
    }


def patch_erofs_image(
    path: Path, log: Log, remove_verity: bool = True
) -> dict | None:
    """Patch the ``/etc/fstab.*`` files inside an EROFS vendor image."""

    try:
        image = ErofsImage(path)
    except ToolError as error:
        raise ToolError(f"{path.name}: {error}; rebuild with --keep-avb") from error

    changed: list[str] = []
    removed: list[str] = []
    try:
        try:
            etc_nid = image.find("/etc")
        except KeyError:
            log(f"  {path.name}: no /etc directory")
            return None
        entries = image.list_directory(etc_nid)
        for name, (nid, file_type) in sorted(entries.items()):
            if not name.startswith("fstab.") or file_type != 1:
                continue
            inode = image.inode(nid)
            data = image.read_data(inode)
            patched, flags = strip_fstab_flags(data, remove_verity)
            if not flags:
                continue
            image.write_data(inode, patched)
            changed.append(f"/etc/{name}")
            removed.extend(flags)
        if not changed:
            log(f"  {path.name}: no fstab flags to remove")
            return None
    finally:
        image.close()

    log(
        f"  {path.name}: {', '.join(changed)} "
        f"({len(removed)} flags removed)"
    )
    return {
        "file": path.name,
        "entries": changed,
        "flags": removed,
        "fs": "erofs",
    }


def _vendor_filesystem(path: Path) -> str | None:
    """Return ``ext4`` or ``erofs`` by magic, or ``None`` when unsupported."""

    with path.open("rb") as stream:
        head = stream.read(2048)
    if len(head) >= _EXT4_SUPER_OFFSET + 58:
        magic = struct.unpack_from("<H", head, _EXT4_SUPER_OFFSET + 56)[0]
        if magic == _EXT4_MAGIC:
            return "ext4"
    if len(head) >= _EROFS_SUPER_OFFSET + 4:
        magic = struct.unpack_from("<I", head, _EROFS_SUPER_OFFSET)[0]
        if magic == _EROFS_MAGIC:
            return "erofs"
    return None


AVB_MAGIC = b"AVB0"


def patch_images(
    out_fw: Path,
    raw_parts: dict[str, Path],
    log: Log,
    include_vendor: bool = True,
    include_boot: bool = True,
    remove_verity: bool = True,
) -> dict[str, dict | None]:
    """Patch boot, vendor_boot and vendor.  Returns a report per image.

    With *remove_verity* false only the force-encryption flags are removed,
    for builds that keep AVB and re-sign the chain with a custom key.
    """

    report: dict[str, dict | None] = {}
    for name in ("boot", "vendor_boot"):
        if name == "boot" and not include_boot:
            log("  boot.img: content kept, AVB footer re-signed later")
            report[name] = None
            continue
        path = out_fw / f"{name}.img"
        if not path.is_file():
            log(f"  {name}.img: not present")
            report[name] = None
            continue
        report[name] = patch_ramdisk_image(path, log, remove_verity)
    if include_vendor:
        vendor = raw_parts.get("vendor")
        if vendor is None or not vendor.is_file():
            log("  vendor.img: not present")
            report["vendor"] = None
        else:
            filesystem = _vendor_filesystem(vendor)
            if filesystem == "ext4":
                report["vendor"] = patch_ext4_image(vendor, log, remove_verity)
            elif filesystem == "erofs":
                report["vendor"] = patch_erofs_image(vendor, log, remove_verity)
            else:
                raise ToolError(
                    f"{vendor.name}: unsupported file system for fstab "
                    "patching; rebuild with --keep-avb"
                )
    else:
        log("  vendor.img: skipped (--no-super)")
        report["vendor"] = None
    return report


# ---------------------------------------------------------------------------
# Custom AVB key re-signing
# ---------------------------------------------------------------------------

AVB_DEFAULT_SALT = (
    "aee087a5be3b982978c923f566a94613496b417f2af592639bc80d141e34dfe7"
)
AVB_DESCRIPTOR_TAG_HASHTREE = 1
AVB_DESCRIPTOR_TAG_HASH = 2
AVB_DESCRIPTOR_TAG_CHAIN = 4
AVB_ALGORITHM = "SHA256_RSA2048"


def _avbtool(args: list[str], log: Log) -> str:
    """Run ``avbtool`` and return its stdout, raising on failure."""

    if shutil.which("avbtool") is None:
        raise ToolError(
            "avbtool not found; install android-sdk-libsparse-utils or rebuild "
            "with --keep-avb"
        )
    result = subprocess.run(
        ["avbtool", *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise ToolError(
            f"avbtool {args[0]} failed: {detail[-1500:] or 'no output'}"
        )
    if result.stdout.strip():
        log.raw(result.stdout.rstrip())
    return result.stdout


def _be32(data: bytes, offset: int) -> int:
    return int.from_bytes(data[offset : offset + 4], "big")


def _be64(data: bytes, offset: int) -> int:
    return int.from_bytes(data[offset : offset + 8], "big")


def _vbmeta_header(data: bytes) -> dict:
    """Return the fields of an AVB vbmeta header (all big-endian)."""

    if len(data) < 256 or data[:4] != AVB_MAGIC:
        raise ToolError("not an AVB vbmeta image")
    return {
        "auth_size": _be64(data, 12),
        "aux_size": _be64(data, 20),
        "algorithm_type": _be32(data, 28),
        "rollback_index": _be64(data, 112),
        "flags": _be32(data, 120),
        "rollback_index_location": _be32(data, 124),
        "descriptors_offset": _be64(data, 96),
        "descriptors_size": _be64(data, 104),
    }


def _vbmeta_descriptors(data: bytes) -> list[dict]:
    """Parse the descriptors of an AVB vbmeta image.

    Only chain, hash and hashtree descriptors are decoded; every descriptor
    is returned with its tag and partition name so the caller can rebuild a
    chained image without losing unknown entries.
    """

    header = _vbmeta_header(data)
    base = 256 + header["auth_size"] + header["descriptors_offset"]
    end = base + header["descriptors_size"]
    if end > len(data):
        raise ToolError("truncated vbmeta descriptor block")
    result: list[dict] = []
    position = base
    while position + 16 <= end:
        tag = _be64(data, position)
        following = _be64(data, position + 8)
        body = position + 16
        descriptor: dict = {"tag": tag, "raw": data[position : body + following]}
        if tag == AVB_DESCRIPTOR_TAG_CHAIN:
            name_len = _be32(data, body + 4)
            key_len = _be32(data, body + 8)
            name_start = body + 76
            key_start = name_start + name_len
            descriptor.update(
                {
                    "partition_name": data[name_start : name_start + name_len].decode(
                        "utf-8", "replace"
                    ),
                    "rollback_index_location": _be32(data, body),
                    "public_key": data[key_start : key_start + key_len],
                    "flags": _be32(data, body + 12),
                }
            )
        elif tag == AVB_DESCRIPTOR_TAG_HASHTREE:
            name_len = _be32(data, body + 88)
            descriptor.update(
                {
                    "partition_name": data[
                        body + 164 : body + 164 + name_len
                    ].decode("utf-8", "replace"),
                }
            )
        elif tag == AVB_DESCRIPTOR_TAG_HASH:
            name_len = _be32(data, body + 40)
            descriptor.update(
                {
                    "partition_name": data[
                        body + 116 : body + 116 + name_len
                    ].decode("utf-8", "replace"),
                }
            )
        result.append(descriptor)
        position = body + following
    return result


def _partition_size(path: Path, sizes: dict[str, int] | None, name: str) -> int:
    if sizes and name in sizes:
        return sizes[name]
    return path.stat().st_size


def _has_avb_footer(path: Path) -> bool:
    """Return True when the image ends with an AVB footer."""

    try:
        with path.open("rb") as stream:
            stream.seek(-AVB_FOOTER_SIZE, 2)
            return stream.read(4) == AVB_FOOTER_MAGIC
    except OSError:
        return False


def _resign_image(
    path: Path, key: Path, log: Log, check_signature: bool = True
) -> bool:
    """Re-sign a signed image; optionally leave unsigned vbmeta untouched.

    ``check_signature`` is only valid for standalone vbmeta images, whose
    header starts at offset 0.  ``boot``/``dtbo`` carry the vbmeta struct in a
    footer, so they are passed to avbtool unconditionally.
    """

    if check_signature:
        with path.open("rb") as stream:
            magic = stream.read(256)
        header = _vbmeta_header(magic)
        if header["algorithm_type"] == 0:
            log(f"  {path.name}: unsigned vbmeta, left untouched")
            return False
    log(f"  {path.name}: re-signing with the custom key")
    _avbtool(
        [
            "resign_image",
            "--image",
            str(path),
            "--key",
            str(key),
            "--algorithm",
            AVB_ALGORITHM,
        ],
        log,
    )
    return True


def _footer_props(path: Path) -> list[tuple[str, str]]:
    """Read AVB footer properties so a re-sign can copy them unchanged.

    They are boot image metadata (fingerprint, OS version, security patch
    level) that firmware and KeyMint may consume; dropping them still boots,
    but can break credential handling such as KeyMint keyblob upgrades.
    """

    if not _has_avb_footer(path):
        return []
    result = subprocess.run(
        ["avbtool", "info_image", "--image", str(path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    if result.returncode != 0:
        return []
    props: list[tuple[str, str]] = []
    for line in result.stdout.splitlines():
        stripped = line.strip()
        if not stripped.startswith("Prop: "):
            continue
        rest = stripped[len("Prop: ") :]
        if " -> " not in rest:
            continue
        key, value = rest.rsplit(" -> ", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == "'" and value[-1] == "'":
            value = value[1:-1]
        pair = (key.strip(), value)
        if pair[0] and pair not in props:
            props.append(pair)
    return props


def _resign_hash_image(
    path: Path, name: str, partition_size: int, key: Path, log: Log
) -> None:
    """Recompute the hash footer of a boot/dtbo style image."""

    log(f"  {path.name}: recomputing hash footer")
    props = _footer_props(path)
    if _has_avb_footer(path):
        _avbtool(["erase_footer", "--image", str(path)], log)
    command = [
        "add_hash_footer",
        "--image",
        str(path),
        "--partition_name",
        name,
        "--partition_size",
        str(partition_size),
        "--hash_algorithm",
        "sha256",
        "--salt",
        AVB_DEFAULT_SALT,
        "--key",
        str(key),
        "--algorithm",
        AVB_ALGORITHM,
    ]
    for prop_key, prop_value in props:
        command.extend(["--prop", f"{prop_key}:{prop_value}"])
    _avbtool(command, log)


def _resign_hashtree_image(
    path: Path, name: str, partition_size: int, key: Path, log: Log
) -> None:
    """Recompute the dm-verity hashtree of a modified logical partition."""

    log(f"  {path.name}: recomputing hashtree")
    if _has_avb_footer(path):
        _avbtool(["erase_footer", "--image", str(path)], log)
    _avbtool(
        [
            "add_hashtree_footer",
            "--image",
            str(path),
            "--partition_name",
            name,
            "--partition_size",
            str(partition_size),
            "--hash_algorithm",
            "sha256",
            "--salt",
            AVB_DEFAULT_SALT,
            "--do_not_generate_fec",
            "--key",
            str(key),
            "--algorithm",
            AVB_ALGORITHM,
        ],
        log,
    )


def resign_chain(
    out_fw: Path,
    raw_parts: dict[str, Path],
    sizes: dict[str, int] | None,
    key: Path,
    log: Log,
    modified: set[str] | None = None,
    recovery: bool = False,
    recovery_size: int | None = None,
    boot: bool = False,
    boot_size: int | None = None,
    temp_dir: Path | None = None,
) -> dict:
    """Re-sign the AVB chain with *key*, keeping verity enabled.

    The bootloader of this device rejects the AVB disable flags, so the only
    way to boot modified images is to keep ``flags=0`` and sign every piece
    with a key the bootloader accepts.  ``boot``/``dtbo`` keep their content
    and are only re-signed (this preserves the boot header v4 signature);
    ``vendor_boot`` and the modified logical partitions get new hash or
    hashtree footers with correct digests.  With ``recovery`` the replaced
    physical recovery image gets a fresh hash footer as well; ``boot`` does the
    same for a replacement boot image.
    """

    key = key.resolve()
    if not key.is_file():
        raise ToolError(f"AVB key not found: {key}")
    out = out_fw.parent
    temp_dir = temp_dir or out
    avb_dir = out / "avb"
    avb_dir.mkdir(exist_ok=True)
    public_key = avb_dir / "custom.avbpubkey"
    _avbtool(
        [
            "extract_public_key",
            "--key",
            str(key),
            "--output",
            str(public_key),
        ],
        log,
    )

    modified = set(modified or ())
    report: dict[str, object] = {
        "key": public_key.relative_to(out).as_posix(),
        "signed": [],
    }

    # Physical images.
    for name in ("boot", "dtbo"):
        path = out_fw / f"{name}.img"
        if not path.is_file():
            continue
        if name == "boot" and boot:
            size = boot_size or path.stat().st_size
            _resign_hash_image(path, "boot", size, key, log)
            report["signed"].append(name)  # type: ignore[union-attr]
            continue
        if _resign_image(path, key, log, check_signature=False):
            report["signed"].append(name)  # type: ignore[union-attr]
    vendor_boot = out_fw / "vendor_boot.img"
    if vendor_boot.is_file():
        size = _partition_size(vendor_boot, sizes, "vendor_boot")
        _resign_hash_image(vendor_boot, "vendor_boot", size, key, log)
        report["signed"].append("vendor_boot")  # type: ignore[union-attr]

    # --recovery replaces the physical image; give it a fresh footer so the
    # content, signature and declared partition size agree.  The top-level
    # vbmeta chain is rebuilt below and picks up the custom key when this OTA
    # happens to chain recovery.
    recovery_image = out_fw / "recovery.img"
    if recovery and recovery_image.is_file():
        size = recovery_size or recovery_image.stat().st_size
        _resign_hash_image(recovery_image, "recovery", size, key, log)
        report["signed"].append("recovery")  # type: ignore[union-attr]

    # Logical partitions whose content changed need a fresh hashtree.
    for name in sorted(modified):
        path = raw_parts.get(name)
        if path is None or not path.is_file():
            continue
        size = _partition_size(path, sizes, name)
        _resign_hashtree_image(path, name, size, key, log)
        report["signed"].append(name)  # type: ignore[union-attr]

    # vbmeta_system: rebuild from the partition images when one changed,
    # otherwise the original descriptors can simply be re-signed.
    vbmeta_system = out_fw / "vbmeta_system.img"
    if vbmeta_system.is_file():
        original = _vbmeta_descriptors(vbmeta_system.read_bytes())
        names = [
            descriptor["partition_name"]
            for descriptor in original
            if descriptor["tag"] in (AVB_DESCRIPTOR_TAG_HASHTREE, AVB_DESCRIPTOR_TAG_HASH)
        ]
        present = [
            name
            for name in names
            if raw_parts.get(name) is not None and raw_parts[name].is_file()
        ]
        missing = [name for name in names if name not in present]
        if missing:
            log(
                "  vbmeta_system.img: dropping descriptors for partitions "
                "not in this build: " + ", ".join(missing)
            )
        if modified & set(present):
            args = [
                "make_vbmeta_image",
                "--output",
                str(vbmeta_system),
                "--flags",
                "0",
                "--key",
                str(key),
                "--algorithm",
                AVB_ALGORITHM,
                "--padding_size",
                "4096",
            ]
            for name in present:
                path = raw_parts.get(name)
                if path is None or not path.is_file():
                    raise ToolError(
                        f"cannot rebuild vbmeta_system: {name} image missing"
                    )
                args.extend(["--include_descriptors_from_image", str(path)])
            log("  vbmeta_system.img: rebuilding descriptors with the custom key")
            _avbtool(args, log)
            report["signed"].append("vbmeta_system")  # type: ignore[union-attr]
        elif _resign_image(vbmeta_system, key, log):
            report["signed"].append("vbmeta_system")  # type: ignore[union-attr]

    vbmeta_vgc = out_fw / "vbmeta_vgc.img"
    if vbmeta_vgc.is_file():
        if _resign_image(vbmeta_vgc, key, log):
            report["signed"].append("vbmeta_vgc")  # type: ignore[union-attr]

    # Top-level vbmeta: keep the same chain slots, replace the public keys of
    # every partition we re-signed with our own.
    vbmeta = out_fw / "vbmeta.img"
    if not vbmeta.is_file():
        raise ToolError("vbmeta.img not found")
    stock = vbmeta.read_bytes()
    header = _vbmeta_header(stock)
    chains = [
        descriptor
        for descriptor in _vbmeta_descriptors(stock)
        if descriptor["tag"] == AVB_DESCRIPTOR_TAG_CHAIN
    ]
    if not chains:
        raise ToolError("vbmeta.img has no chain descriptors")
    with tempfile.TemporaryDirectory(
        prefix="avb-keys-", dir=str(temp_dir) if temp_dir else str(out)
    ) as tmp:
        args = [
            "make_vbmeta_image",
            "--output",
            str(vbmeta),
            "--flags",
            str(header["flags"]),
            "--rollback_index",
            str(header["rollback_index"]),
            "--rollback_index_location",
            str(header["rollback_index_location"]),
            "--key",
            str(key),
            "--algorithm",
            AVB_ALGORITHM,
            "--padding_size",
            "4096",
        ]
        for descriptor in chains:
            name = descriptor["partition_name"]
            rollback = descriptor["rollback_index_location"]
            if name in report["signed"]:  # type: ignore[operator]
                key_path = public_key
            else:
                key_path = Path(tmp) / f"{name}.avbpubkey"
                key_path.write_bytes(descriptor["public_key"])
            args.extend(
                ["--chain_partition", f"{name}:{rollback}:{key_path}"]
            )
        log("  vbmeta.img: rebuilding chain descriptors with the custom key")
        _avbtool(args, log)
    report["chained"] = [descriptor["partition_name"] for descriptor in chains]

    # Verify what we produced.  avbtool resolves chained images by name in the
    # directory of the top-level vbmeta, so stage symlinks for the firmware
    # images and for the logical partitions extracted from super.
    with tempfile.TemporaryDirectory(
        prefix="avb-verify-", dir=str(temp_dir) if temp_dir else str(out)
    ) as stage:
        stage_path = Path(stage)
        for path in out_fw.glob("*.img"):
            link = stage_path / path.name
            if not link.exists():
                link.symlink_to(path.resolve())
        for name, path in raw_parts.items():
            link = stage_path / f"{name}.img"
            if not link.exists() and path.is_file():
                link.symlink_to(path.resolve())
        try:
            _avbtool(
                [
                    "verify_image",
                    "--image",
                    str(stage_path / "vbmeta.img"),
                    "--follow_chain_partitions",
                ],
                log,
            )
            report["verified"] = True
        except ToolError as error:
            log(f"  warning: custom AVB chain did not verify: {error}")
            report["verified"] = False
    return report
