"""Source detection and read-only access to OTA, GSI and directory sources."""

from __future__ import annotations

import fnmatch
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from ota2fastboot import gsi as gsi_module
from ota2fastboot.constants import SPARSE_MAGIC
from ota2fastboot.ota import parse_op_list
from ota2fastboot.stream import extract_partition

from .device import DeviceInfo, open_device
from .errors import FontPatchError
from .log import Log
from .tree import Tree, image_kind, open_tree

DEFAULT_PARTITIONS = ("system", "product", "system_ext")


@dataclass
class PartitionRoot:
    name: str
    tree: Tree
    prefix: str = ""

    def path(self, rel: str) -> str:
        rel = rel.strip("/")
        if not rel:
            return self.prefix or "/"
        if self.prefix:
            return f"/{self.prefix.strip('/')}/{rel}"
        return f"/{rel}"

    def close(self) -> None:
        close = getattr(self.tree, "close", None)
        if close is not None:
            close()


@dataclass
class Source:
    kind: str
    partitions: dict[str, PartitionRoot]
    work: Path | None = None
    notes: list[str] = field(default_factory=list)
    device: DeviceInfo | None = None
    build_info: DeviceInfo | None = None

    def close(self) -> None:
        closed: set[int] = set()
        for partition in self.partitions.values():
            if id(partition.tree) in closed:
                continue
            closed.add(id(partition.tree))
            partition.close()

    def describe(self) -> list[str]:
        lines = [f"source: {self.kind}"]
        if self.device is not None:
            device = self.device
            details = [device.label]
            if device.release or device.sdk:
                version = device.release or "?"
                if device.sdk:
                    version += f" (SDK {device.sdk})"
                details.append(f"Android {version}")
            if device.build_id:
                details.append(device.build_id)
            lines.append("  device: " + ", ".join(details))
        for name in DEFAULT_PARTITIONS:
            partition = self.partitions.get(name)
            if partition is None:
                continue
            root = partition.path("")
            lines.append(f"  {name}: {root}")
        lines.extend(f"  note: {note}" for note in self.notes)
        return lines


def _is_sparse(path: Path) -> bool:
    try:
        with path.open("rb") as stream:
            magic = int.from_bytes(stream.read(4), "little")
    except OSError:
        return False
    return magic == SPARSE_MAGIC


def _is_ota_dir(path: Path) -> bool:
    if (path / "META-INF" / "com" / "android" / "metadata").is_file():
        return True
    return any(path.glob("*.transfer.list"))


def _is_gsi_dir(path: Path) -> bool:
    return (path / "system.img").is_file()


def _is_image_set(path: Path) -> bool:
    return any(
        (path / f"{name}.img").is_file() for name in DEFAULT_PARTITIONS
    )


def _is_multi_image_set(path: Path) -> bool:
    # A directory with system.img plus product/system_ext is a set of raw
    # partition images, not a GSI that only carries system.
    return _is_image_set(path) and (
        (path / "product.img").is_file() or (path / "system_ext.img").is_file()
    )


def _is_tree(path: Path) -> bool:
    if (path / "system" / "etc").is_dir():
        return True
    if (path / "system" / "fonts").is_dir():
        return True
    return (path / "etc").is_dir() and (path / "fonts").is_dir()


def _parse_props_text(text: str) -> dict[str, str]:
    props: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        props[key.strip()] = value.strip()
    return props


def _read_tree_props(tree: Tree, path: str) -> dict[str, str]:
    try:
        if not tree.is_file(path):
            return {}
        return _parse_props_text(
            tree.read_file(path).decode("utf-8", "replace")
        )
    except (OSError, KeyError, FontPatchError):
        return {}


def _props_from_partitions(
    partitions: dict[str, PartitionRoot],
) -> dict[str, str]:
    props: dict[str, str] = {}
    for name in DEFAULT_PARTITIONS:
        partition = partitions.get(name)
        if partition is None:
            continue
        for rel in ("build.prop", "etc/build.prop", "system/build.prop"):
            candidate = _read_tree_props(partition.tree, partition.path(rel))
            if candidate:
                for key, value in candidate.items():
                    props.setdefault(key, value)
                break
    return props


def _ota_metadata_props(path: Path) -> dict[str, str]:
    metadata = path / "META-INF" / "com" / "android" / "metadata"
    try:
        text = metadata.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    raw = _parse_props_text(text)
    props: dict[str, str] = {}
    if raw.get("pre-device"):
        props["ro.product.device"] = raw["pre-device"]
    if raw.get("post-build"):
        props["ro.build.fingerprint"] = raw["post-build"]
    if raw.get("post-sdk-level"):
        props["ro.build.version.sdk"] = raw["post-sdk-level"]
    return props


def _device_info_from_props(
    props: dict[str, str],
    partitions: dict[str, PartitionRoot] | None = None,
) -> DeviceInfo | None:
    merged = dict(props)
    if partitions:
        for key, value in _props_from_partitions(partitions).items():
            merged.setdefault(key, value)
    info = DeviceInfo.from_props(merged)
    if not any(info.as_dict().values()):
        return None
    return info


def _merge_mixed_info(
    ota_info: DeviceInfo | None, gsi_info: DeviceInfo | None
) -> DeviceInfo | None:
    if ota_info is None:
        return gsi_info
    if gsi_info is None:
        return ota_info
    return DeviceInfo(
        model=ota_info.model or gsi_info.model,
        device=ota_info.device or gsi_info.device,
        name=ota_info.name or gsi_info.name,
        manufacturer=ota_info.manufacturer or gsi_info.manufacturer,
        brand=ota_info.brand or gsi_info.brand,
        release=gsi_info.release or ota_info.release,
        sdk=gsi_info.sdk or ota_info.sdk,
        build_id=gsi_info.build_id or ota_info.build_id,
        display_id=gsi_info.display_id or ota_info.display_id,
        fingerprint=gsi_info.fingerprint or ota_info.fingerprint,
    )


def _root_prefix(tree: Tree, partition: str) -> str:
    """Return the in-image prefix of the partition's logical root."""

    if partition == "system":
        if tree.is_dir("/system/fonts") or tree.is_file("/system/build.prop"):
            return "system"
        return ""
    # A product / system_ext image normally has /etc and /fonts at its root,
    # but tolerate an image that kept the system-as-root wrapper.
    if tree.is_dir("/system/fonts"):
        return "system"
    return ""


def _open_partition_image(path: Path, name: str) -> PartitionRoot:
    tree = open_tree(path)
    return PartitionRoot(name=name, tree=tree, prefix=_root_prefix(tree, name))


def _open_tree_source(path: Path) -> Source:
    tree = open_tree(path)
    if (path / "system" / "etc").is_dir() or (path / "system" / "fonts").is_dir():
        partitions = {
            "system": PartitionRoot("system", tree, "system"),
        }
        if tree.is_dir("/system/product"):
            partitions["product"] = PartitionRoot("product", tree, "system/product")
        if tree.is_dir("/system/system_ext"):
            partitions["system_ext"] = PartitionRoot(
                "system_ext", tree, "system/system_ext"
            )
        return Source(
            kind=f"directory tree ({path})",
            partitions=partitions,
            build_info=_device_info_from_props({}, partitions),
        )

    partitions = {"system": PartitionRoot("system", tree, "")}
    if tree.is_dir("/product"):
        partitions["product"] = PartitionRoot("product", tree, "product")
    if tree.is_dir("/system_ext"):
        partitions["system_ext"] = PartitionRoot("system_ext", tree, "system_ext")
    return Source(
        kind=f"system partition tree ({path})",
        partitions=partitions,
        build_info=_device_info_from_props({}, partitions),
    )


def _extract_ota_partitions(
    path: Path,
    wanted: set[str],
    work: Path,
    log: Log,
) -> dict[str, Path]:
    op_list = path / "dynamic_partitions_op_list"
    sizes: dict[str, int] = {}
    if op_list.is_file():
        sizes, _groups = parse_op_list(op_list)

    parts_dir = work / "parts"
    parts_dir.mkdir(parents=True, exist_ok=True)
    extracted: dict[str, Path] = {}
    for name in DEFAULT_PARTITIONS:
        if name not in wanted:
            continue
        transfer = path / f"{name}.transfer.list"
        if not transfer.is_file():
            log.debug(f"  {name}: no transfer list, skipped")
            continue
        target = parts_dir / f"{name}.img"
        log.info(f"  extracting {name}.img")
        extract_partition(name, transfer, target, sizes.get(name, 0), log)
        extracted[name] = target
    return extracted


def _open_ota(
    path: Path,
    wanted: set[str],
    work: Path,
    log: Log,
    require_system: bool = True,
) -> Source:
    extracted = _extract_ota_partitions(path, wanted, work, log)
    if require_system and "system" not in extracted:
        raise FontPatchError(
            "the OTA source has no system transfer list; pass --gsi or use a "
            "different source"
        )
    partitions = {}
    for name, image in extracted.items():
        partitions[name] = _open_partition_image(image, name)
    return Source(
        kind=f"update-full OTA ({path.name})",
        partitions=partitions,
        build_info=_device_info_from_props(
            _ota_metadata_props(path), partitions
        ),
    )


def _open_image_set(path: Path, wanted: set[str]) -> Source:
    partitions = {}
    for name in DEFAULT_PARTITIONS:
        if name not in wanted:
            continue
        image = path / f"{name}.img"
        if image.is_file():
            partitions[name] = _open_partition_image(image, name)
    if "system" not in partitions:
        raise FontPatchError(f"no system.img in {path}")
    return Source(
        kind=f"raw partition images ({path})",
        partitions=partitions,
        build_info=_device_info_from_props({}, partitions),
    )


def _open_gsi(
    path: Path,
    work: Path,
    log: Log,
) -> Source:
    log.info(f"  inspecting GSI: {path.name}")
    info = gsi_module.inspect_gsi(path, log)
    if info.sparse:
        target = work / "gsi-system.img"
        log.info("  expanding sparse GSI")
        gsi_module.prepare_gsi(info, target, log)
        image = target
    else:
        image = info.image

    system = _open_partition_image(image, "system")
    partitions = {"system": system}
    if system.prefix == "system":
        if system.tree.is_dir("/system/product"):
            partitions["product"] = PartitionRoot(
                "product", system.tree, "system/product"
            )
        if system.tree.is_dir("/system/system_ext"):
            partitions["system_ext"] = PartitionRoot(
                "system_ext", system.tree, "system/system_ext"
            )
    else:
        if system.tree.is_dir("/product"):
            partitions["product"] = PartitionRoot("product", system.tree, "product")
        if system.tree.is_dir("/system_ext"):
            partitions["system_ext"] = PartitionRoot(
                "system_ext", system.tree, "system_ext"
            )
    return Source(
        kind=f"GSI ({path.name})",
        partitions=partitions,
        build_info=_device_info_from_props(info.props, partitions),
    )


def _gsi_skipped_mounts(source: Source) -> set[str]:
    """Top-level mount points the GSI asks first-stage init to skip.

    A GSI that embeds ``product`` / ``system_ext`` under ``/system`` ships a
    ``skip_mount.cfg`` so the device's own logical partitions are not mounted
    on top.  Entries are glob patterns matched against the mount point, the
    same way AOSP's ``SkipMountWithConfig`` does it.
    """

    partition = source.partitions.get("system_ext")
    if partition is None:
        return set()
    path = partition.path("etc/init/config/skip_mount.cfg")
    if not partition.tree.is_file(path):
        return set()
    try:
        text = partition.tree.read_file(path).decode("utf-8", "replace")
    except (OSError, KeyError, FontPatchError):
        return set()
    patterns = [
        entry
        for entry in (line.strip() for line in text.splitlines())
        if entry and not entry.startswith("#")
    ]
    skipped: set[str] = set()
    for mount in ("/product", "/system_ext"):
        if any(fnmatch.fnmatchcase(mount, pattern) for pattern in patterns):
            skipped.add(mount.lstrip("/"))
    return skipped


def _gsi_owned_partitions(source: Source) -> set[str]:
    """Partitions the GSI provides itself at runtime."""

    skipped = _gsi_skipped_mounts(source)
    return {
        name
        for name in ("product", "system_ext")
        if name in skipped and name in source.partitions
    }


def detect_source(path: Path) -> str:
    if path.is_file():
        if _is_sparse(path) or image_kind(path):
            return "gsi"
        raise FontPatchError(
            f"unsupported source file: {path} (expected an ext4 / EROFS / "
            "sparse system image)"
        )
    if not path.is_dir():
        raise FontPatchError(f"source not found: {path}")
    if _is_ota_dir(path):
        return "ota"
    if _is_multi_image_set(path):
        return "images"
    if _is_gsi_dir(path):
        return "gsi"
    if _is_image_set(path):
        return "images"
    if _is_tree(path):
        return "tree"
    raise FontPatchError(
        f"cannot recognise source {path}; expected an update-full directory, "
        "a GSI image/directory, raw system.img/product.img files, or an "
        "extracted system tree"
    )


def open_device_source(
    serial: str | None,
    partitions: set[str],
    log: Log,
) -> Source:
    """Open a connected device as a read-only source."""

    if "system" not in partitions:
        raise FontPatchError("device source requires `system` in --partitions")
    log.info("  inspecting connected device")
    tree, info = open_device(serial)
    try:
        if not tree.is_dir("/system"):
            raise FontPatchError(
                "the connected device has no readable /system partition"
            )
        # A real top-level directory is a separate mount (module prefix keeps
        # /product or /system_ext); a symlink (e.g. /product -> /system/product)
        # is overlaid through its physical /system target.
        def is_real_dir(path: str) -> bool:
            try:
                return tree.is_dir(path) and tree.readlink(path) is None
            except (OSError, KeyError, FontPatchError):
                return False

        prefixes: dict[str, str] = {"system": "system"}
        if "product" in partitions:
            if is_real_dir("/product"):
                prefixes["product"] = "product"
            elif tree.is_dir("/system/product"):
                prefixes["product"] = "system/product"
        if "system_ext" in partitions:
            if is_real_dir("/system_ext"):
                prefixes["system_ext"] = "system_ext"
            elif tree.is_dir("/system/system_ext"):
                prefixes["system_ext"] = "system/system_ext"
        source = Source(
            kind=f"connected device ({info.label})",
            partitions={
                name: PartitionRoot(name, tree, prefix)
                for name, prefix in prefixes.items()
            },
            device=info,
        )
        for name in ("product", "system_ext"):
            if name not in source.partitions:
                if name in partitions:
                    log.debug(f"  {name}: not present on device")
        log.info(
            "  device: "
            + ", ".join(
                f"{name}={source.partitions[name].path('')}"
                for name in ("system", "product", "system_ext")
                if name in source.partitions
            )
        )
        log.debug(
            "  shell: "
            + ("root" if getattr(tree.client, "uses_root", False) else "adb shell")
        )
        return source
    except Exception:
        tree.close()
        raise


def open_source(
    source: Path | None,
    ota: Path | None,
    gsi: Path | None,
    partitions: set[str],
    work: Path,
    log: Log,
) -> Source:
    if source is not None and (ota is not None or gsi is not None):
        raise FontPatchError("--source cannot be combined with --ota / --gsi")
    if source is None and ota is None and gsi is None:
        raise FontPatchError("pass --source, --ota or --gsi")

    if source is not None:
        kind = detect_source(source)
        if kind == "ota":
            return _open_ota(source, partitions, work, log)
        if kind == "gsi":
            return _open_gsi(source, work, log)
        if kind == "images":
            return _open_image_set(source, partitions)
        return _open_tree_source(source)

    # ``--ota`` and ``--gsi`` mirror the converter: the GSI supplies system.
    # product / system_ext normally come from the OTA, but a GSI that embeds
    # them under /system also ships skip_mount.cfg so init does not mount the
    # device's own logical partitions.  In that case the embedded copies are
    # what the running system actually sees, so take them from the GSI.
    source_result: Source | None = None
    if ota is not None and gsi is not None:
        gsi_result = _open_gsi(gsi, work, log)
        owned = _gsi_owned_partitions(gsi_result)
        requested = set(partitions) - {"system"}
        ota_partitions = requested - owned

        if ota_partitions:
            source_result = _open_ota(
                ota, ota_partitions, work, log, require_system=False
            )
            ota_info = source_result.build_info
            source_result.partitions["system"] = gsi_result.partitions["system"]
            for name in owned:
                source_result.partitions[name] = gsi_result.partitions[name]
            for name in ("product", "system_ext"):
                if name not in source_result.partitions:
                    part = gsi_result.partitions.get(name)
                    if part is not None:
                        source_result.partitions[name] = part
            source_result.kind += " + GSI system"
            gsi_result.partitions.pop("system", None)
            used = {id(part) for part in source_result.partitions.values()}
            for part in gsi_result.partitions.values():
                if id(part) not in used:
                    part.close()
        else:
            source_result = gsi_result
            ota_info = _device_info_from_props(_ota_metadata_props(ota), None)

        if owned & requested:
            source_result.notes.append(
                "GSI skip_mount.cfg skips "
                + ", ".join("/" + name for name in sorted(owned & requested))
                + "; those partitions come from the GSI, not the OTA"
            )
        source_result.build_info = _merge_mixed_info(
            ota_info, gsi_result.build_info
        )
    elif ota is not None:
        source_result = _open_ota(ota, set(partitions), work, log)
    elif gsi is not None:
        source_result = _open_gsi(gsi, work, log)
    assert source_result is not None
    return source_result


def cleanup_work(work: Path) -> None:
    if work.is_dir():
        shutil.rmtree(work, ignore_errors=True)
