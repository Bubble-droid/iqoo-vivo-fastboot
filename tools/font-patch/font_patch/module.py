"""Build a self-contained Magisk / KernelSU font module zip.

The module is generated from a device-backed font plan and the overrides
already written for it.  Files keep their logical layout relative to the
device's physical partition prefixes, so the same zip can be installed by
Magisk or KernelSU without a service script or runtime hooks.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import stat
import subprocess
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path

from . import __version__
from .errors import FontPatchError
from .log import Log
from .patch import WriteReport
from .plan import Plan

_MODULE_ID = re.compile(r"^[a-zA-Z][a-zA-Z0-9._-]+$")
_PLACEHOLDER = "<owner>"


@dataclass(frozen=True)
class ModuleMetadata:
    id: str
    name: str
    version: str
    version_code: int
    author: str
    description: str

    def as_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "name": self.name,
            "version": self.version,
            "version_code": self.version_code,
            "author": self.author,
            "description": self.description,
        }


@dataclass(frozen=True)
class ModuleEntryPlan:
    logical: str
    path: str


@dataclass
class ModulePlan:
    target: Path
    metadata: ModuleMetadata
    entries: list[ModuleEntryPlan]
    prefixes: dict[str, str]
    module_prop: bytes
    readme: bytes

    def planned_paths(self) -> list[str]:
        return ["module.prop", "README.md"] + [entry.path for entry in self.entries]

    def as_dict(self, dry_run: bool) -> dict[str, object]:
        data: dict[str, object] = {
            "path": str(self.target),
            "dry_run": dry_run,
            "partitions": {
                name: f"/{prefix}" for name, prefix in sorted(self.prefixes.items())
            },
        }
        data.update(self.metadata.as_dict())
        if dry_run:
            data["files"] = [
                {
                    "path": "module.prop",
                    "source": None,
                    "generated": True,
                    "size": len(self.module_prop),
                    "sha256": hashlib.sha256(self.module_prop).hexdigest(),
                },
                {
                    "path": "README.md",
                    "source": None,
                    "generated": True,
                    "size": len(self.readme),
                    "sha256": hashlib.sha256(self.readme).hexdigest(),
                },
            ] + [
                {
                    "path": entry.path,
                    "source": entry.logical,
                    "generated": False,
                }
                for entry in self.entries
            ]
        return data


@dataclass(frozen=True)
class ModuleFile:
    path: str
    size: int
    sha256: str
    source: str | None = None
    generated: bool = False

    def as_dict(self) -> dict[str, object]:
        return {
            "path": self.path,
            "source": self.source,
            "generated": self.generated,
            "size": self.size,
            "sha256": self.sha256,
        }


@dataclass
class ModuleResult:
    plan: ModulePlan
    files: list[ModuleFile]
    sha256: str

    def as_dict(self) -> dict[str, object]:
        data = self.plan.as_dict(dry_run=False)
        data["files"] = [entry.as_dict() for entry in self.files]
        data["sha256"] = self.sha256
        return data


def _one_line(value: str) -> str:
    return " ".join(value.replace("\x00", " ").split())


def _version_code(version: str) -> int:
    numbers = [int(item) for item in re.findall(r"\d+", version)[:3]]
    while len(numbers) < 3:
        numbers.append(0)
    code = numbers[0] * 10000 + numbers[1] * 100 + numbers[2]
    return max(1, code)


def _validate_module_id(value: str) -> str:
    ident = _one_line(value)
    if not _MODULE_ID.match(ident):
        raise FontPatchError(
            f"invalid module id {ident!r}; expected at least two characters, "
            "a leading letter and letters, digits, '.', '_' or '-'"
        )
    return ident


def derive_module_id(info, override: str | None) -> str:
    if override is not None:
        return _validate_module_id(override)
    raw = info.device or info.name or info.model or "device"
    token = re.sub(r"[^a-z0-9._-]+", "_", _one_line(raw).lower())
    token = token.strip("._-") or "device"
    return _validate_module_id(f"fontpatch_{token}")


def _git_output(repo_root: Path, *args: str) -> str:
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo_root), *args],
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (FileNotFoundError, OSError, subprocess.TimeoutExpired):
        return ""
    if proc.returncode != 0:
        return ""
    return proc.stdout.strip()


def _owner_from_remote(url: str) -> str:
    value = url.strip().rstrip("/")
    if value.lower().endswith(".git"):
        value = value[:-4]
    parts = [part for part in re.split(r"[/:]", value) if part]
    if len(parts) >= 2:
        return parts[-2]
    return ""


def derive_module_author(repo_root: Path, override: str | None) -> str:
    if override is not None:
        author = _one_line(override)
    else:
        remote = _git_output(repo_root, "config", "--get", "remote.origin.url")
        author = _one_line(_owner_from_remote(remote)) if remote else ""
        if not author:
            author = _one_line(_git_output(repo_root, "config", "--get", "user.name"))
    if not author:
        raise FontPatchError(
            "cannot determine module author; pass --module-author"
        )
    if _PLACEHOLDER in author.lower():
        raise FontPatchError("module author must not contain <owner>")
    return author


def _validate_module_path(path: str) -> str:
    if (
        not path
        or path.startswith("/")
        or path.endswith("/")
        or "\\" in path
        or "\x00" in path
    ):
        raise FontPatchError(f"unsafe module path: {path!r}")
    parts = path.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise FontPatchError(f"unsafe module path: {path!r}")
    return path


def _module_prefix(partition) -> str:
    prefix = partition.prefix.strip("/")
    _validate_module_path(prefix + "/placeholder")
    return prefix


def _map_logical(prefixes: dict[str, str], logical: str) -> str:
    if "/" not in logical:
        raise FontPatchError(f"invalid override path: {logical!r}")
    partition, rel = logical.split("/", 1)
    prefix = prefixes.get(partition)
    if not prefix:
        raise FontPatchError(
            f"cannot map {logical!r}: no device partition prefix"
        )
    _validate_module_path(rel)
    return _validate_module_path(f"{prefix}/{rel}")


def _planned_logicals(plan: Plan) -> list[str]:
    logicals = {
        f"{slot.partition}/{slot.output_rel or slot.rel}"
        for slot in plan.selected
    }
    logicals.update(config.logical_path for config in plan.changed_configs)
    return sorted(logicals)


def _render_prop(metadata: ModuleMetadata) -> bytes:
    lines = [
        f"id={metadata.id}",
        f"name={metadata.name}",
        f"version={metadata.version}",
        f"versionCode={metadata.version_code}",
        f"author={metadata.author}",
        f"description={metadata.description}",
    ]
    return ("\n".join(lines) + "\n").encode("utf-8")


def _render_readme(
    plan: Plan,
    metadata: ModuleMetadata,
    entries: list[ModuleEntryPlan],
    prefixes: dict[str, str],
) -> bytes:
    info = plan.source.device
    model = _one_line(
        (info.model if info else "")
        or (info.name if info else "")
        or (info.device if info else "")
        or "Android device"
    )
    device = _one_line((info.device or info.name) if info else "")
    label = model if not device or device == model else f"{model} ({device})"
    family = _one_line(
        plan.custom.family_name() or plan.custom_path.stem or "Custom"
    )
    lines = [
        f"# {metadata.name}",
        "",
        f"- 模块 ID：`{metadata.id}`",
        f"- 版本：`{metadata.version}`（versionCode {metadata.version_code}）",
        f"- 作者：{metadata.author}",
        f"- 来源设备：{label}",
        f"- 替换字体：{family}",
        "",
        "## 分区映射",
        "",
    ]
    for name in sorted(prefixes):
        prefix = prefixes[name]
        lines.append(f"- `{name}` → `/{prefix}`（模块内 `{prefix}/`）")
    lines += [
        "",
        "## 包含文件",
        "",
        "- `module.prop`",
        "- `README.md`",
    ]
    for entry in entries:
        lines.append(f"- `{entry.path}`（来自 `{entry.logical}`）")
    lines += [
        "",
        "## 安装",
        "",
        "1. 在 Magisk Manager 或 KernelSU Manager 中选择从存储安装该 zip。",
        "2. 重启设备使模块生效。",
        "3. 回滚：在 Manager 中禁用或卸载该模块后重启。",
        "",
        "## 说明",
        "",
        "- 模块只包含按设备实际分区布局排列的字体文件与字体配置，"
        "不包含 service.sh、Xposed 或运行时 hook。",
        "- 换 ROM、分区布局或 GMS 字体更新后，请重新连接设备运行 "
        "`font-patch --from-device --module-zip ...` 生成。",
        "",
    ]
    return "\n".join(lines).encode("utf-8")


def plan_module(
    plan: Plan,
    target: Path,
    module_id: str | None,
    module_author: str | None,
    repo_root: Path,
) -> ModulePlan:
    """Validate metadata and plan every module zip entry."""

    if plan.source.device is None:
        raise FontPatchError("module generation requires --from-device")
    metadata_id = derive_module_id(plan.source.device, module_id)
    metadata_author = derive_module_author(repo_root, module_author)

    info = plan.source.device
    family = _one_line(
        plan.custom.family_name() or plan.custom_path.stem or "Custom"
    )
    model = _one_line(info.model or info.name or info.device or "Android device")
    device = _one_line(info.device or info.name)
    label = model if not device or device == model else f"{model} ({device})"
    name = _one_line(f"Font Patch: {family} ({model})")
    description = _one_line(
        f"Replaces system fonts on {label} with {family}; "
        "generated from the connected device and its physical partition layout."
    )
    metadata = ModuleMetadata(
        id=metadata_id,
        name=name,
        version=__version__,
        version_code=_version_code(__version__),
        author=metadata_author,
        description=description,
    )
    for field_name, value in (
        ("id", metadata.id),
        ("name", metadata.name),
        ("author", metadata.author),
        ("description", metadata.description),
    ):
        if _PLACEHOLDER in value.lower():
            raise FontPatchError(
                f"module {field_name} must not contain <owner>"
            )

    prefixes = {
        name: _module_prefix(partition)
        for name, partition in sorted(plan.source.partitions.items())
    }
    entries = [
        ModuleEntryPlan(logical=logical, path=_map_logical(prefixes, logical))
        for logical in _planned_logicals(plan)
    ]
    paths = ["module.prop", "README.md"] + [entry.path for entry in entries]
    if len(paths) != len(set(paths)):
        raise FontPatchError("module zip contains duplicate paths")
    for path in paths:
        _validate_module_path(path)

    module_prop = _render_prop(metadata)
    readme = _render_readme(plan, metadata, entries, prefixes)
    return ModulePlan(
        target=target,
        metadata=metadata,
        entries=entries,
        prefixes=prefixes,
        module_prop=module_prop,
        readme=readme,
    )


def _is_inside(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
    except ValueError:
        return False
    return True


def check_module_target(
    target: Path, output: Path, force: bool, dry_run: bool
) -> None:
    if target.is_symlink():
        raise FontPatchError(f"--module-zip must not be a symbolic link: {target}")
    if target.exists() and not target.is_file():
        raise FontPatchError(f"--module-zip is not a file: {target}")
    if _is_inside(target, output):
        raise FontPatchError("--module-zip must be outside --output")
    if not dry_run and target.exists() and not force:
        raise FontPatchError(
            f"--module-zip already exists: {target}; pass --force to overwrite"
        )


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _zip_info(name: str) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    info.create_system = 3
    info.external_attr = (stat.S_IFREG | 0o644) << 16
    return info


def _zip_bytes(archive: zipfile.ZipFile, name: str, data: bytes) -> None:
    archive.writestr(_zip_info(name), data)


def _zip_file(
    archive: zipfile.ZipFile, name: str, source: Path
) -> None:
    with source.open("rb") as src, archive.open(_zip_info(name), "w") as dst:
        shutil.copyfileobj(src, dst, 1024 * 1024)


def _write_archive(
    path: Path, module_plan: ModulePlan, outputs: dict[str, Path]
) -> list[ModuleFile]:
    files: list[ModuleFile] = []
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        _zip_bytes(archive, "module.prop", module_plan.module_prop)
        files.append(
            ModuleFile(
                path="module.prop",
                size=len(module_plan.module_prop),
                sha256=hashlib.sha256(module_plan.module_prop).hexdigest(),
                generated=True,
            )
        )
        _zip_bytes(archive, "README.md", module_plan.readme)
        files.append(
            ModuleFile(
                path="README.md",
                size=len(module_plan.readme),
                sha256=hashlib.sha256(module_plan.readme).hexdigest(),
                generated=True,
            )
        )
        for entry in sorted(module_plan.entries, key=lambda item: item.path):
            source_path = outputs[entry.logical]
            _zip_file(archive, entry.path, source_path)
            files.append(
                ModuleFile(
                    path=entry.path,
                    size=source_path.stat().st_size,
                    sha256=_sha256_file(source_path),
                    source=entry.logical,
                )
            )
    return files


def _verify_archive(
    path: Path, module_plan: ModulePlan, files: list[ModuleFile]
) -> None:
    expected = {item.path: item for item in files}
    planned = {
        "module.prop",
        "README.md",
        *(entry.path for entry in module_plan.entries),
    }
    if set(expected) != planned or len(expected) != len(files):
        raise FontPatchError("module zip entry plan is inconsistent")
    try:
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            if len(names) != len(set(names)):
                raise FontPatchError("module zip has duplicate entries")
            if set(names) != planned:
                raise FontPatchError(
                    "module zip entries do not match the planned files"
                )
            if archive.read("module.prop") != module_plan.module_prop:
                raise FontPatchError("module.prop was not archived intact")
            if archive.read("README.md") != module_plan.readme:
                raise FontPatchError("README.md was not archived intact")
            for info in archive.infolist():
                item = expected[info.filename]
                if info.is_dir() or info.file_size != item.size:
                    raise FontPatchError(
                        f"module zip entry is inconsistent: {info.filename}"
                    )
            bad = archive.testzip()
            if bad is not None:
                raise FontPatchError(f"module zip CRC check failed: {bad}")
    except (OSError, zipfile.BadZipFile) as error:
        raise FontPatchError(f"module zip verification failed: {error}") from error


def write_module(
    module_plan: ModulePlan,
    output: Path,
    overrides: WriteReport,
    force: bool,
    log: Log,
) -> ModuleResult:
    target = module_plan.target
    check_module_target(target, output, force, dry_run=False)
    written = {item.logical: item for item in overrides.files}
    expected_logicals = {entry.logical for entry in module_plan.entries}
    if set(written) != expected_logicals:
        missing = sorted(expected_logicals - set(written))
        extra = sorted(set(written) - expected_logicals)
        details = []
        if missing:
            details.append("missing " + ", ".join(missing))
        if extra:
            details.append("unexpected " + ", ".join(extra))
        raise FontPatchError(
            "overrides report does not match the module plan: "
            + "; ".join(details)
        )

    outputs: dict[str, Path] = {}
    for entry in module_plan.entries:
        source_path = output / entry.logical
        if not _is_inside(source_path, output) or source_path.is_symlink():
            raise FontPatchError(
                f"overrides path is not a regular output file: {entry.logical}"
            )
        if not source_path.is_file():
            raise FontPatchError(
                f"overrides file missing for module: {entry.logical}"
            )
        report_item = written[entry.logical]
        if source_path.stat().st_size != report_item.size:
            raise FontPatchError(
                f"overrides file changed after writing: {entry.logical}"
            )
        if _sha256_file(source_path) != report_item.sha256:
            raise FontPatchError(
                f"overrides file checksum changed after writing: {entry.logical}"
            )
        outputs[entry.logical] = source_path

    try:
        target.parent.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        raise FontPatchError(
            f"cannot create module output directory {target.parent}: {error}"
        ) from error
    fd, temp_name = tempfile.mkstemp(
        prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent)
    )
    os.fchmod(fd, 0o644)
    os.close(fd)
    temp_path = Path(temp_name)
    try:
        files = _write_archive(temp_path, module_plan, outputs)
        _verify_archive(temp_path, module_plan, files)
        if target.exists() and not force:
            raise FontPatchError(
                f"--module-zip already exists: {target}; pass --force to overwrite"
            )
        if target.is_symlink():
            raise FontPatchError(
                f"--module-zip must not be a symbolic link: {target}"
            )
        os.replace(temp_path, target)
        digest = _sha256_file(target)
    except FontPatchError:
        temp_path.unlink(missing_ok=True)
        raise
    except OSError as error:
        temp_path.unlink(missing_ok=True)
        raise FontPatchError(f"cannot write module zip {target}: {error}") from error
    log.debug(f"  module zip: {target} ({len(files)} files, sha256 {digest})")
    return ModuleResult(plan=module_plan, files=files, sha256=digest)
