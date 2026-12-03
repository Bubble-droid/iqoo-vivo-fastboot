"""Write the planned font files and patched XML into an overrides directory."""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, field
from pathlib import Path

from .config import apply_patch, parse_config
from .errors import FontPatchError
from .log import Log
from .plan import Plan, Slot, _resolve
from .sfnt import extract_face, filter_cmap, merge_name, parse_faces, wrap_ttc

_ALLOWED_PARTITIONS = {"system", "product", "system_ext"}


@dataclass
class WrittenFile:
    logical: str
    size: int
    sha256: str
    linked: bool = False


@dataclass
class WriteReport:
    files: list[WrittenFile] = field(default_factory=list)
    configs: list[str] = field(default_factory=list)
    unique_bytes: int = 0
    apparent_bytes: int = 0
    links: int = 0
    warnings: list[str] = field(default_factory=list)
    dropped_codepoints: int = 0


def _check_output(output: Path, force: bool) -> None:
    if output.is_symlink():
        raise FontPatchError("--output must not be a symbolic link")
    if output.exists() and not output.is_dir():
        raise FontPatchError(f"--output is not a directory: {output}")
    if output.is_dir():
        entries = list(output.iterdir())
        if entries and not force:
            raise FontPatchError(
                f"--output is not empty: {output}; pass --force to overwrite "
                "files written by this tool"
            )


def _safe_target(output: Path, relative: str) -> Path:
    """Build an output path without traversing an existing symbolic link."""

    current = output
    parts = Path(relative).parts
    for part in parts[:-1]:
        current = current / part
        if current.is_symlink():
            raise FontPatchError(
                f"refusing to write through a symbolic link: {current}"
            )
    return output / relative


def _write_file(path: Path, data: bytes, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() or path.is_symlink():
        if path.is_dir() and not path.is_symlink():
            raise FontPatchError(f"refusing to replace a directory: {path}")
        path.unlink()
    path.write_bytes(data)
    os.chmod(path, mode)


def _target_font_bytes(
    plan: Plan,
    slot: Slot,
    base: bytes,
    custom_face,
    ttc_cache: dict[int, bytes],
    log: Log,
) -> bytes:
    name_clone = plan.name_clone
    face_count = slot.face_count if slot.is_ttc and plan.ttc_mode == "wrap" else 0
    if not name_clone:
        return _wrapped(base, face_count, ttc_cache)

    partition = plan.source.partitions.get(slot.partition)
    if partition is None:
        log.warn(f"{slot.logical_path}: cannot name-clone without a source partition")
        return _wrapped(base, face_count, ttc_cache)
    try:
        target_bytes = partition.tree.read_file(partition.path(slot.rel))
        target_faces = parse_faces(target_bytes)
    except (OSError, KeyError, FontPatchError) as error:
        log.warn(f"{slot.logical_path}: cannot read target name table: {error}")
        return _wrapped(base, face_count, ttc_cache)

    face_index = 0
    for ref in slot.refs:
        if ref.index is not None:
            face_index = ref.index
            break
    if face_index >= len(target_faces):
        face_index = 0
    try:
        cloned = merge_name(custom_face, target_faces[face_index])
    except FontPatchError as error:
        log.warn(f"{slot.logical_path}: name clone failed: {error}")
        cloned = base
    return wrap_ttc(cloned, face_count) if face_count else cloned


def _wrapped(base: bytes, face_count: int, cache: dict[int, bytes]) -> bytes:
    if not face_count:
        return base
    wrapped = cache.get(face_count)
    if wrapped is None:
        wrapped = wrap_ttc(base, face_count)
        cache[face_count] = wrapped
    return wrapped


def write_overrides(
    plan: Plan,
    output: Path,
    force: bool,
    log: Log,
) -> WriteReport:
    _check_output(output, force)
    output.mkdir(parents=True, exist_ok=True)
    report = WriteReport()

    first_by_hash: dict[str, Path] = {}
    seen_sizes: dict[str, int] = {}
    if plan.fallback_codepoints:
        base, report.dropped_codepoints = filter_cmap(
            plan.custom, plan.fallback_codepoints
        )
        custom_face = parse_faces(base)[0]
        if report.dropped_codepoints:
            log.info(
                f"  moved {report.dropped_codepoints} emoji / symbol "
                "codepoints to the system fallback fonts"
            )
    else:
        base = extract_face(plan.custom)
        custom_face = plan.custom
    ttc_cache: dict[int, bytes] = {}

    for slot in plan.selected:
        data = _target_font_bytes(plan, slot, base, custom_face, ttc_cache, log)
        digest = hashlib.sha256(data).hexdigest()
        target = _safe_target(
            output, f"{slot.partition}/{slot.output_rel or slot.rel}"
        )
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists() or target.is_symlink():
            if target.is_dir() and not target.is_symlink():
                raise FontPatchError(f"refusing to replace a directory: {target}")
            target.unlink()

        first = first_by_hash.get(digest)
        linked = False
        if first is not None:
            try:
                os.link(first, target)
                linked = True
                report.links += 1
            except OSError:
                _write_file(target, data)
        else:
            _write_file(target, data)
            first_by_hash[digest] = target

        seen_sizes.setdefault(digest, len(data))
        report.files.append(
            WrittenFile(
                logical=f"{slot.partition}/{slot.output_rel or slot.rel}",
                size=len(data),
                sha256=digest,
                linked=linked,
            )
        )
        report.apparent_bytes += len(data)

    for config in plan.changed_configs:
        key = config.logical_path
        decisions = plan.decisions.get(key, {})
        text, _changed = apply_patch(config, decisions)
        target = _safe_target(output, f"{config.partition}/{config.rel}")
        _write_file(target, text.encode("utf-8"))
        report.configs.append(key)
        report.files.append(
            WrittenFile(
                logical=key,
                size=len(text.encode("utf-8")),
                sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
            )
        )

    report.unique_bytes = sum(seen_sizes.values())
    _verify_output(plan, output, report, log)
    return report


def _verify_output(plan: Plan, output: Path, report: WriteReport, log: Log) -> None:
    directories = {entry.name for entry in output.iterdir() if entry.is_dir()}
    unknown = directories - _ALLOWED_PARTITIONS
    if unknown:
        raise FontPatchError(
            "output contains unexpected top-level directories: "
            + ", ".join(sorted(unknown))
        )
    extra = [
        entry.name
        for entry in output.iterdir()
        if not entry.is_dir() or entry.name not in _ALLOWED_PARTITIONS
    ]
    if extra:
        raise FontPatchError(
            "output contains unexpected top-level items: "
            + ", ".join(sorted(extra))
        )

    output_names: dict[str, set[str]] = {}
    for slot in plan.selected:
        name = slot.output_name or slot.basename
        output_names.setdefault(slot.partition, set()).add(name)

    for config in plan.changed_configs:
        target = output / config.partition / config.rel
        try:
            patched = parse_config(
                config.partition, config.rel, target.read_text(encoding="utf-8")
            )
        except FontPatchError as error:
            raise FontPatchError(f"generated XML is invalid: {target}: {error}") from error
        if patched.family_count != config.family_count:
            raise FontPatchError(
                f"{target}: family count changed from {config.family_count} "
                f"to {patched.family_count}"
            )
        decisions = plan.decisions.get(config.logical_path, {})
        replaced_names = set(decisions)
        replaced_names.update(
            decision.new_filename
            for decision in decisions.values()
            if decision.new_filename
        )
        for ref in patched.fonts:
            filename = ref.filename.strip()
            if filename in replaced_names:
                if filename not in output_names.get(config.partition, set()):
                    raise FontPatchError(
                        f"{target}: replaced font {filename} is not in the output"
                    )
                continue
            if _resolve(plan.source, config, filename) is None:
                report.warnings.append(
                    f"{target}: reference {filename} was not found in the source"
                )
                log.warn(f"{target}: reference {filename} was not found in the source")
