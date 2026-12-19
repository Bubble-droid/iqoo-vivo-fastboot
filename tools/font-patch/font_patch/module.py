"""Build a compact Magisk / KernelSU font module zip.

The module ships patched XML configs, one copy of the replacement font, a
target list and an install-time script.  The script runs while Magisk /
KernelSU installs the module and hardlinks every target font path to the
packaged font, so the zip does not duplicate the large font per slot.
"""

from __future__ import annotations

import hashlib
import os
import re
import shlex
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
from .plan import Plan, Slot

_MODULE_ID = re.compile(r"^[a-zA-Z][a-zA-Z0-9._-]+$")
_PLACEHOLDER = "<owner>"
_FONT_LIST = "fonts.list"
_FONT_SHA = "font.sha256"
_INSTALLER = "customize.sh"
_BOOT_SCRIPT = "post-fs-data.sh"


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


@dataclass(frozen=True)
class ModuleFontPlan:
    logical: str
    path: str


@dataclass
class ModulePlan:
    target: Path
    metadata: ModuleMetadata
    configs: list[ModuleEntryPlan]
    font: ModuleFontPlan
    targets: list[ModuleEntryPlan]
    prefixes: dict[str, str]
    module_prop: bytes
    readme: bytes
    installer: bytes
    boot_script: bytes
    font_list: bytes

    def planned_paths(self) -> list[str]:
        return [
            "module.prop",
            "README.md",
            _INSTALLER,
            _BOOT_SCRIPT,
            _FONT_LIST,
            self.font.path,
        ] + [entry.path for entry in self.configs]

    def as_dict(self, dry_run: bool) -> dict[str, object]:
        data: dict[str, object] = {
            "path": str(self.target),
            "dry_run": dry_run,
            "partitions": {
                name: f"/{prefix}" for name, prefix in sorted(self.prefixes.items())
            },
            "font": {
                "path": self.font.path,
                "source": self.font.logical,
            },
            "targets": [
                {"path": target.path, "source": target.logical}
                for target in self.targets
            ],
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
                {
                    "path": _INSTALLER,
                    "source": None,
                    "generated": True,
                    "size": len(self.installer),
                    "sha256": hashlib.sha256(self.installer).hexdigest(),
                },
                {
                    "path": _BOOT_SCRIPT,
                    "source": None,
                    "generated": True,
                    "size": len(self.boot_script),
                    "sha256": hashlib.sha256(self.boot_script).hexdigest(),
                },
                {
                    "path": _FONT_LIST,
                    "source": None,
                    "generated": True,
                    "size": len(self.font_list),
                    "sha256": hashlib.sha256(self.font_list).hexdigest(),
                },
                {
                    "path": self.font.path,
                    "source": self.font.logical,
                    "generated": False,
                },
            ] + [
                {
                    "path": entry.path,
                    "source": entry.logical,
                    "generated": False,
                }
                for entry in self.configs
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
        or "\n" in path
        or "\r" in path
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


def _slot_output_logical(slot: Slot) -> str:
    return f"{slot.partition}/{slot.output_rel or slot.rel}"


def _planned_config_entries(
    plan: Plan, prefixes: dict[str, str]
) -> list[ModuleEntryPlan]:
    entries = [
        ModuleEntryPlan(
            logical=config.logical_path,
            path=_map_logical(prefixes, config.logical_path),
        )
        for config in plan.changed_configs
    ]
    return sorted(entries, key=lambda item: item.path)


def _planned_font_targets(
    plan: Plan, prefixes: dict[str, str]
) -> list[ModuleEntryPlan]:
    targets: dict[str, ModuleEntryPlan] = {}
    for slot in plan.selected:
        logical = _slot_output_logical(slot)
        path = _map_logical(prefixes, logical)
        existing = targets.get(path)
        if existing is not None:
            if existing.logical != logical:
                raise FontPatchError(
                    f"module font target collision: {path} "
                    f"({existing.logical} vs {logical})"
                )
            continue
        targets[path] = ModuleEntryPlan(logical=logical, path=path)
    return [targets[path] for path in sorted(targets)]


def _select_module_font(plan: Plan) -> tuple[Slot, str]:
    if plan.name_clone:
        raise FontPatchError(
            "--module-zip cannot be combined with --name-clone: "
            "name cloning creates a separate font per target"
        )
    if not plan.selected:
        raise FontPatchError(
            "module generation requires at least one replaced font"
        )
    chosen = plan.selected[0]
    if plan.ttc_mode == "wrap":
        ttc_slots = [slot for slot in plan.selected if slot.is_ttc]
        if ttc_slots:
            chosen = max(
                ttc_slots,
                key=lambda slot: (slot.face_count, _slot_output_logical(slot)),
            )
    if plan.ttc_mode == "wrap" and chosen.is_ttc:
        extension = ".ttc"
    elif plan.custom.version == b"OTTO":
        extension = ".otf"
    else:
        extension = ".ttf"
    return chosen, f"font-patch{extension}"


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


def _render_font_list(targets: list[ModuleEntryPlan]) -> bytes:
    if not targets:
        raise FontPatchError("module has no font targets")
    lines: list[str] = []
    seen: set[str] = set()
    for target in targets:
        _validate_module_path(target.path)
        if target.path in seen:
            raise FontPatchError(f"duplicate font target: {target.path}")
        seen.add(target.path)
        lines.append(target.path)
    return ("\n".join(lines) + "\n").encode("utf-8")



_SHELL_HELPERS = r'''
sha256_file() {
    if command -v sha256sum >/dev/null 2>&1; then
        out=$(sha256sum "$1" 2>/dev/null) || return 1
    elif [ -x /system/bin/sha256sum ]; then
        out=$(/system/bin/sha256sum "$1" 2>/dev/null) || return 1
    else
        return 1
    fi
    printf '%s\n' "${out%% *}"
}

link_font_targets() {
    root="$1"
    font_rel="$2"
    list_rel="$3"
    font_src="$root/$font_rel"
    list_path="$root/$list_rel"
    [ -f "$font_src" ] || return 1
    [ -f "$list_path" ] || return 1
    count=0
    while IFS= read -r target || [ -n "$target" ]; do
        [ -n "$target" ] || continue
        case "$target" in
            /*|..|../*|*/..|*/../*|*//*|*\\*)
                return 1
                ;;
        esac
        dest="$root/$target"
        dir="${dest%/*}"
        mkdir -p "$dir" || return 1
        if [ -e "$dest" ] || [ -L "$dest" ]; then
            rm -f "$dest" || return 1
        fi
        ln "$font_src" "$dest" || return 1
        count=$((count + 1))
    done < "$list_path"
    [ "$count" -gt 0 ] || return 1
    LINK_COUNT=$count
    return 0
}
'''

_INSTALLER_TEMPLATE = r'''#!/system/bin/sh
# Generated by font-patch; runs during Magisk / KernelSU module installation.

FONT_FILE=@FONT_FILE@
FONT_LIST=@FONT_LIST@
FONT_SHA=@FONT_SHA@
@HELPERS@

if ! type abort >/dev/null 2>&1; then
    abort() {
        echo "font-patch: $*" >&2
        exit 1
    }
fi
if ! type ui_print >/dev/null 2>&1; then
    ui_print() {
        echo "$*"
    }
fi

if [ -z "${MODPATH:-}" ] || [ ! -d "$MODPATH" ]; then
    abort "MODPATH is not set"
fi

FONT_SRC="$MODPATH/$FONT_FILE"
if [ ! -f "$FONT_SRC" ]; then
    abort "packaged font file is missing: $FONT_FILE"
fi
if [ ! -f "$MODPATH/$FONT_LIST" ]; then
    abort "font target list is missing: $FONT_LIST"
fi

if ! link_font_targets "$MODPATH" "$FONT_FILE" "$FONT_LIST"; then
    abort "cannot create font hardlinks from $FONT_LIST"
fi

if sum=$(sha256_file "$FONT_SRC"); then
    tmp="$MODPATH/$FONT_SHA.tmp.$$"
    if printf '%s\n' "$sum" > "$tmp" 2>/dev/null; then
        mv -f "$tmp" "$MODPATH/$FONT_SHA" 2>/dev/null || rm -f "$tmp"
    else
        rm -f "$tmp"
    fi
else
    ui_print "- font-patch: warning: sha256sum unavailable; font change check deferred to boot"
fi

ui_print "- font-patch: created $LINK_COUNT font hardlink(s)"
'''

_BOOT_TEMPLATE = r'''#!/system/bin/sh
# Generated by font-patch; runs in post-fs-data before module files are mounted.

case "$0" in
    */*) MODDIR="${0%/*}" ;;
    *) MODDIR="${MODDIR:-$(pwd)}" ;;
esac
FONT_FILE=@FONT_FILE@
FONT_LIST=@FONT_LIST@
FONT_SHA=@FONT_SHA@
@HELPERS@

FONT_SRC="$MODDIR/$FONT_FILE"
LIST_PATH="$MODDIR/$FONT_LIST"
SUM_FILE="$MODDIR/$FONT_SHA"

[ -f "$FONT_SRC" ] || exit 0
[ -f "$LIST_PATH" ] || exit 0

current=$(sha256_file "$FONT_SRC") || exit 0
saved=""
if [ -f "$SUM_FILE" ]; then
    saved=$(cat "$SUM_FILE" 2>/dev/null) || saved=""
fi
if [ -n "$saved" ] && [ "$current" = "$saved" ]; then
    exit 0
fi

if link_font_targets "$MODDIR" "$FONT_FILE" "$FONT_LIST"; then
    tmp="$SUM_FILE.tmp.$$"
    if printf '%s\n' "$current" > "$tmp" 2>/dev/null; then
        mv -f "$tmp" "$SUM_FILE" 2>/dev/null || rm -f "$tmp"
    else
        rm -f "$tmp"
    fi
fi
exit 0
'''


def _render_script(template: str, font_path: str) -> bytes:
    _validate_module_path(font_path)
    return (
        template.replace("@FONT_FILE@", shlex.quote(font_path))
        .replace("@FONT_LIST@", shlex.quote(_FONT_LIST))
        .replace("@FONT_SHA@", shlex.quote(_FONT_SHA))
        .replace("@HELPERS@", _SHELL_HELPERS.strip())
        .encode("utf-8")
    )


def _render_installer(font_path: str) -> bytes:
    return _render_script(_INSTALLER_TEMPLATE, font_path)


def _render_boot_script(font_path: str) -> bytes:
    return _render_script(_BOOT_TEMPLATE, font_path)


def _render_readme(
    plan: Plan,
    metadata: ModuleMetadata,
    configs: list[ModuleEntryPlan],
    font: ModuleFontPlan,
    targets: list[ModuleEntryPlan],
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
        f"- `{_INSTALLER}`（安装时创建字体硬链接并记录字体 sha256）",
        f"- `{_BOOT_SCRIPT}`（开机挂载前校验字体 sha256，变化时重建硬链接）",
        f"- `{_FONT_LIST}`（要替换的字体文件清单）",
        f"- `{font.path}`（唯一打包的字体文件，来自 `{font.logical}`）",
    ]
    for entry in configs:
        lines.append(f"- `{entry.path}`（修补后的字体配置，来自 `{entry.logical}`）")
    lines += [
        "",
        "## 替换目标（安装时创建硬链接）",
        "",
    ]
    for target in targets:
        lines.append(f"- `{target.path}`（来自 `{target.logical}`）")
    lines += [
        "",
        "## 安装",
        "",
        "1. 在 Magisk Manager 或 KernelSU Manager 中选择从存储安装该 zip。",
        "2. 安装器执行 `customize.sh`，按 `fonts.list` 为每个目标字体路径创建"
        "指向打包字体文件的硬链接（`/data` 文件系统需支持硬链接）。",
        "3. 重启设备使模块生效。",
        "4. 回滚：在 Manager 中禁用或卸载该模块后重启。",
        "",
        "请通过 Manager 安装，不要只手工解压 zip，否则不会创建目标字体硬链接。",
        "",
        "## 说明",
        "",
        "- 模块只打包一份字体文件，不为每个目标字体重复打包；安装时通过硬链接"
        "覆盖所有目标路径。",
        f"- 安装时 `customize.sh` 将打包字体的 sha256 记录到 `{_FONT_SHA}`；"
        f"每次开机 `{_BOOT_SCRIPT}` 在模块挂载前比较该值，若不一致（例如替换了"
        "打包字体文件），按 `fonts.list` 重新创建硬链接并更新记录。",
        f"- 更换字体：将模块目录中的 `{font.path}` 替换为兼容的新字体文件"
        "（保持文件名不变）后重启；若新字体格式或 face 数不兼容，需重新用 "
        "`font-patch` 生成模块。",
    ]
    if font.path.endswith(".ttc"):
        lines.append(
            "- 打包字体为多 face TTC 包装，供 `fonts.list` 中所有目标路径共用。"
        )
    lines += [
        "- 模块不包含 `service.sh`、Xposed 或运行时 hook，也不使用 `/data/fonts`。",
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
    if plan.name_clone:
        raise FontPatchError(
            "--module-zip cannot be combined with --name-clone: "
            "name cloning creates a separate font per target"
        )
    if not plan.selected:
        raise FontPatchError(
            "module generation requires at least one replaced font"
        )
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
    configs = _planned_config_entries(plan, prefixes)
    targets = _planned_font_targets(plan, prefixes)
    chosen, font_path = _select_module_font(plan)
    font = ModuleFontPlan(
        logical=_slot_output_logical(chosen),
        path=_validate_module_path(font_path),
    )
    font_list = _render_font_list(targets)
    installer = _render_installer(font.path)
    boot_script = _render_boot_script(font.path)

    planned = (
        [
            "module.prop",
            "README.md",
            _INSTALLER,
            _BOOT_SCRIPT,
            _FONT_LIST,
            font.path,
        ]
        + [entry.path for entry in configs]
    )
    if len(planned) != len(set(planned)):
        raise FontPatchError("module zip contains duplicate paths")
    for path in planned:
        _validate_module_path(path)
    target_paths = {entry.path for entry in targets}
    if target_paths & set(planned):
        raise FontPatchError("module font target collides with a module file")

    module_prop = _render_prop(metadata)
    readme = _render_readme(
        plan, metadata, configs, font, targets, prefixes
    )
    return ModulePlan(
        target=target,
        metadata=metadata,
        configs=configs,
        font=font,
        targets=targets,
        prefixes=prefixes,
        module_prop=module_prop,
        readme=readme,
        installer=installer,
        boot_script=boot_script,
        font_list=font_list,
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


def _zip_info(name: str, mode: int = 0o644) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    info.create_system = 3
    info.external_attr = (stat.S_IFREG | mode) << 16
    return info


def _zip_bytes(
    archive: zipfile.ZipFile, name: str, data: bytes, mode: int = 0o644
) -> None:
    archive.writestr(_zip_info(name, mode), data)


def _zip_file(archive: zipfile.ZipFile, name: str, source: Path) -> None:
    with source.open("rb") as src, archive.open(_zip_info(name), "w") as dst:
        shutil.copyfileobj(src, dst, 1024 * 1024)


def _write_archive(
    path: Path, module_plan: ModulePlan, outputs: dict[str, Path]
) -> list[ModuleFile]:
    files: list[ModuleFile] = []

    def add_bytes(
        name: str,
        data: bytes,
        mode: int = 0o644,
        *,
        generated: bool = True,
        source: str | None = None,
    ) -> None:
        _zip_bytes(archive, name, data, mode)
        files.append(
            ModuleFile(
                path=name,
                size=len(data),
                sha256=hashlib.sha256(data).hexdigest(),
                source=source,
                generated=generated,
            )
        )

    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        add_bytes("module.prop", module_plan.module_prop)
        add_bytes("README.md", module_plan.readme)
        add_bytes(_INSTALLER, module_plan.installer, 0o755)
        add_bytes(_BOOT_SCRIPT, module_plan.boot_script, 0o755)
        add_bytes(_FONT_LIST, module_plan.font_list)
        font_source = outputs[module_plan.font.logical]
        _zip_file(archive, module_plan.font.path, font_source)
        files.append(
            ModuleFile(
                path=module_plan.font.path,
                size=font_source.stat().st_size,
                sha256=_sha256_file(font_source),
                source=module_plan.font.logical,
            )
        )
        for entry in module_plan.configs:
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
        _INSTALLER,
        _BOOT_SCRIPT,
        _FONT_LIST,
        module_plan.font.path,
        *(entry.path for entry in module_plan.configs),
    }
    if set(expected) != planned or len(expected) != len(files):
        raise FontPatchError("module zip entry plan is inconsistent")
    if set(planned) != set(module_plan.planned_paths()):
        raise FontPatchError("module zip planned paths are inconsistent")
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
            if archive.read(_INSTALLER) != module_plan.installer:
                raise FontPatchError("customize.sh was not archived intact")
            if archive.read(_BOOT_SCRIPT) != module_plan.boot_script:
                raise FontPatchError("post-fs-data.sh was not archived intact")
            if archive.read(_FONT_LIST) != module_plan.font_list:
                raise FontPatchError("fonts.list was not archived intact")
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
    expected_logicals = {
        entry.logical for entry in module_plan.configs
    } | {
        entry.logical for entry in module_plan.targets
    }
    if module_plan.font.logical not in expected_logicals:
        raise FontPatchError("module font source is not a planned font target")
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
    for logical in sorted(expected_logicals):
        source_path = output / logical
        if not _is_inside(source_path, output) or source_path.is_symlink():
            raise FontPatchError(
                f"overrides path is not a regular output file: {logical}"
            )
        if not source_path.is_file():
            raise FontPatchError(
                f"overrides file missing for module: {logical}"
            )
        report_item = written[logical]
        if source_path.stat().st_size != report_item.size:
            raise FontPatchError(
                f"overrides file changed after writing: {logical}"
            )
        if _sha256_file(source_path) != report_item.sha256:
            raise FontPatchError(
                f"overrides file checksum changed after writing: {logical}"
            )
        outputs[logical] = source_path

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
