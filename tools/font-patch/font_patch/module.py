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
from dataclasses import dataclass, field
from pathlib import Path

from . import __version__
from .device import DeviceInfo
from .errors import FontPatchError
from .log import Log
from .patch import WriteReport
from .plan import Plan, Slot

_MODULE_ID = re.compile(r"^[a-zA-Z][a-zA-Z0-9._-]+$")
_PLACEHOLDER = "<owner>"
_FONT_LIST = "fonts.list"
_FONT_FILES = "fonts.files"
_FONT_SHA = "font.sha256"
_COMMON_SCRIPT = "common.sh"
_INSTALLER = "customize.sh"
_BOOT_SCRIPT = "post-fs-data.sh"
_INSTALLER_MULTI = "customize-multi.sh"
_BOOT_SCRIPT_MULTI = "post-fs-data-multi.sh"
_TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"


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
    common_script: bytes
    installer: bytes
    boot_script: bytes
    font_list: bytes
    fonts: list[ModuleFontPlan] = field(default_factory=list)
    multi_font: bool = False
    font_files: bytes = b""

    def planned_paths(self) -> list[str]:
        fonts = self.fonts or [self.font]
        paths = [
            "module.prop",
            "README.md",
            _COMMON_SCRIPT,
            _INSTALLER,
            _BOOT_SCRIPT,
            _FONT_LIST,
        ]
        if self.multi_font:
            paths.append(_FONT_FILES)
        paths += [font.path for font in fonts]
        paths += [entry.path for entry in self.configs]
        return paths

    def as_dict(self, dry_run: bool) -> dict[str, object]:
        fonts = self.fonts or [self.font]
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
            "fonts": [
                {"path": font.path, "source": font.logical}
                for font in fonts
            ],
            "targets": [
                {"path": target.path, "source": target.logical}
                for target in self.targets
            ],
        }
        data.update(self.metadata.as_dict())
        if dry_run:
            generated = [
                ("module.prop", self.module_prop),
                ("README.md", self.readme),
                (_COMMON_SCRIPT, self.common_script),
                (_INSTALLER, self.installer),
                (_BOOT_SCRIPT, self.boot_script),
                (_FONT_LIST, self.font_list),
            ]
            if self.multi_font:
                generated.append((_FONT_FILES, self.font_files))
            files: list[dict[str, object]] = [
                {
                    "path": name,
                    "source": None,
                    "generated": True,
                    "size": len(data_bytes),
                    "sha256": hashlib.sha256(data_bytes).hexdigest(),
                }
                for name, data_bytes in generated
            ]
            files += [
                {
                    "path": font.path,
                    "source": font.logical,
                    "generated": False,
                }
                for font in fonts
            ]
            files += [
                {
                    "path": entry.path,
                    "source": entry.logical,
                    "generated": False,
                }
                for entry in self.configs
            ]
            data["files"] = files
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


def derive_module_id(
    info: DeviceInfo | None,
    override: str | None,
    fallback: str = "device",
) -> str:
    if override is not None:
        return _validate_module_id(override)
    raw = ""
    if info is not None:
        raw = info.device or info.name or info.model or ""
    if not raw:
        raw = fallback or "device"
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


def _render_font_list_multi(
    targets: list[ModuleEntryPlan], mapping: dict[str, str]
) -> bytes:
    if not targets:
        raise FontPatchError("module has no font targets")
    lines: list[str] = []
    seen: set[str] = set()
    for target in targets:
        _validate_module_path(target.path)
        if target.path in seen:
            raise FontPatchError(f"duplicate font target: {target.path}")
        seen.add(target.path)
        package = mapping.get(target.path)
        if not package:
            raise FontPatchError(f"missing packaged font for target: {target.path}")
        _validate_module_path(package)
        lines.append(f"{target.path}\t{package}")
    return ("\n".join(lines) + "\n").encode("utf-8")


def _load_template(name: str) -> str:
    path = _TEMPLATES_DIR / name
    try:
        return path.read_text(encoding="utf-8")
    except OSError as error:
        raise FontPatchError(
            f"cannot read module script template {path}: {error}"
        ) from error


def _render_script(template_name: str, font_path: str) -> bytes:
    _validate_module_path(font_path)
    template = _load_template(template_name)
    return (
        template.replace("@FONT_FILE@", shlex.quote(font_path))
        .replace("@FONT_LIST@", shlex.quote(_FONT_LIST))
        .replace("@FONT_SHA@", shlex.quote(_FONT_SHA))
        .replace("@COMMON_SCRIPT@", shlex.quote(_COMMON_SCRIPT))
        .encode("utf-8")
    )


def _load_common_script() -> bytes:
    return _load_template(_COMMON_SCRIPT).encode("utf-8")


def _render_installer(font_path: str) -> bytes:
    return _render_script(_INSTALLER + ".in", font_path)


def _render_boot_script(font_path: str) -> bytes:
    return _render_script(_BOOT_SCRIPT + ".in", font_path)


def _render_multi_script(template_name: str) -> bytes:
    template = _load_template(template_name)
    return (
        template.replace("@FONT_LIST@", shlex.quote(_FONT_LIST))
        .replace("@FONT_FILES@", shlex.quote(_FONT_FILES))
        .replace("@FONT_SHA@", shlex.quote(_FONT_SHA))
        .replace("@COMMON_SCRIPT@", shlex.quote(_COMMON_SCRIPT))
        .encode("utf-8")
    )


def _source_info(plan: Plan) -> DeviceInfo | None:
    return plan.source.device or plan.source.build_info


def _source_names(info: DeviceInfo | None) -> tuple[str, str]:
    if info is None:
        return "", ""
    model = _one_line(info.model or info.name or info.device or "")
    device = _one_line(info.device or info.name or "")
    if not model:
        return "", ""
    label = model if not device or device == model else f"{model} ({device})"
    return model, label


def _source_readme_line(plan: Plan) -> str:
    if plan.source.device is not None:
        _, label = _source_names(plan.source.device)
        return f"- 来源设备：{label or 'Android device'}"
    _, label = _source_names(plan.source.build_info)
    if label:
        return f"- 来源：{label}（离线来源）"
    return "- 来源：离线来源（本地 OTA / GSI / 分区树，未读取到设备属性）"


def _regenerate_hint(plan: Plan, command: str) -> str:
    if plan.source.device is not None:
        return (
            "- 换 ROM、分区布局或 GMS 字体更新后，请重新连接设备运行 "
            f"`{command}` 生成。"
        )
    return (
        "- 换 ROM、分区布局或字体配置更新后，请用新的 OTA / GSI / 本地来源"
        f"重新运行 `{command}` 生成。"
    )


def _render_readme(
    plan: Plan,
    metadata: ModuleMetadata,
    configs: list[ModuleEntryPlan],
    font: ModuleFontPlan,
    targets: list[ModuleEntryPlan],
    prefixes: dict[str, str],
) -> bytes:
    family = _one_line(
        plan.custom.family_name() or plan.custom_path.stem or "Custom"
    )
    lines = [
        f"# {metadata.name}",
        "",
        f"- 模块 ID：`{metadata.id}`",
        f"- 版本：`{metadata.version}`（versionCode {metadata.version_code}）",
        f"- 作者：{metadata.author}",
        _source_readme_line(plan),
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
        f"- `{_COMMON_SCRIPT}`（脚本共享的 sha256 与硬链接函数）",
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
        _regenerate_hint(plan, "font-patch --from-device --module-zip ...")
        if plan.source.device is not None
        else _regenerate_hint(
            plan, "font-patch --ota ... --gsi ... --module-zip ..."
        ),
        "",
    ]
    return "\n".join(lines).encode("utf-8")


def _render_profile_readme(
    plan,
    metadata: ModuleMetadata,
    configs: list[ModuleEntryPlan],
    fonts: list[ModuleFontPlan],
    targets: list[ModuleEntryPlan],
    prefixes: dict[str, str],
) -> bytes:
    profile = _one_line(plan.profile.name)
    lines = [
        f"# {metadata.name}",
        "",
        f"- 模块 ID：`{metadata.id}`",
        f"- 版本：`{metadata.version}`（versionCode {metadata.version_code}）",
        f"- 作者：{metadata.author}",
        _source_readme_line(plan),
        f"- 字体方案：{profile}",
        f"- 打包字体数：{len(fonts)}",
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
        f"- `{_COMMON_SCRIPT}`（脚本共享的 sha256 与硬链接函数）",
        f"- `{_INSTALLER}`（安装时按映射创建字体硬链接并记录字体 sha256）",
        f"- `{_BOOT_SCRIPT}`（开机挂载前校验打包字体 sha256，变化时重建硬链接）",
        f"- `{_FONT_LIST}`（目标字体路径与打包字体的对应表）",
        f"- `{_FONT_FILES}`（打包字体文件清单）",
        f"- `{_FONT_SHA}`（打包字体 sha256 记录，安装时生成）",
    ]
    for font in fonts:
        lines.append(f"- `{font.path}`（打包字体，来自 `{font.logical}`）")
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
        "指向对应打包字体文件的硬链接（`/data` 文件系统需支持硬链接）。",
        "3. 重启设备使模块生效。",
        "4. 回滚：在 Manager 中禁用或卸载该模块后重启。",
        "",
        "请通过 Manager 安装，不要只手工解压 zip，否则不会创建目标字体硬链接。",
        "",
        "## 说明",
        "",
        "- 模块按字体去重打包，每个打包字体按 `fonts.list` 映射到目标路径，"
        "安装时通过硬链接覆盖目标。",
        f"- 安装时 `customize.sh` 将每个打包字体的 sha256 记录到 `{_FONT_SHA}`；"
        f"每次开机 `{_BOOT_SCRIPT}` 在模块挂载前比较记录，若不一致（例如替换了"
        "打包字体文件），按 `fonts.list` 重新创建硬链接并更新记录。",
        f"- 更换字体：替换 `fonts/` 下对应文件（保持文件名不变）后重启；"
        "若新字体格式、face 数或配置引用不兼容，需重新用 `font-patch` 生成模块。",
        "- 模块不包含 `service.sh`、Xposed 或运行时 hook，也不使用 `/data/fonts`。",
        _regenerate_hint(
            plan, "font-patch --profile ... --from-device --module-zip ..."
        )
        if plan.source.device is not None
        else _regenerate_hint(
            plan,
            "font-patch --profile ... --ota ... --gsi ... --module-zip ...",
        ),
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

    if plan.name_clone:
        raise FontPatchError(
            "--module-zip cannot be combined with --name-clone: "
            "name cloning creates a separate font per target"
        )
    if not plan.selected:
        raise FontPatchError(
            "module generation requires at least one replaced font"
        )
    is_profile = hasattr(plan, "profile")
    if is_profile:
        family = _one_line(plan.profile.name)
    else:
        family = _one_line(
            plan.custom.family_name() or plan.custom_path.stem or "Custom"
        )
    info = _source_info(plan)
    metadata_id = derive_module_id(
        info, module_id, fallback=family or "offline"
    )
    metadata_author = derive_module_author(repo_root, module_author)

    model, label = _source_names(info)
    if plan.source.device is not None:
        model = model or "Android device"
        label = label or "Android device"
        name = _one_line(f"Font Patch: {family} ({model})")
        description = _one_line(
            f"Replaces system fonts on {label} with {family}; "
            "generated from the connected device and its physical partition layout."
        )
    else:
        name = _one_line(
            f"Font Patch: {family}" + (f" ({model})" if model else "")
        )
        description = _one_line(
            f"Replaces system fonts with {family}; generated offline from "
            "local OTA / GSI / partition sources."
            + (f" Target build: {label}." if label else "")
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
    common_script = _load_common_script()
    if is_profile:
        mapping: dict[str, str] = {}
        font_by_path: dict[str, ModuleFontPlan] = {}
        for target_entry in targets:
            basename = target_entry.logical.rsplit("/", 1)[-1]
            package = _validate_module_path(f"fonts/{basename}")
            mapping[target_entry.path] = package
            if package not in font_by_path:
                font_by_path[package] = ModuleFontPlan(
                    logical=target_entry.logical,
                    path=package,
                )
        fonts = [font_by_path[key] for key in sorted(font_by_path)]
        if not fonts:
            raise FontPatchError(
                "module generation requires at least one replaced font"
            )
        font = fonts[0]
        font_list = _render_font_list_multi(targets, mapping)
        font_files = (
            "\n".join(item.path for item in fonts) + "\n"
        ).encode("utf-8")
        installer = _render_multi_script(_INSTALLER_MULTI + ".in")
        boot_script = _render_multi_script(_BOOT_SCRIPT_MULTI + ".in")
        planned = (
            [
                "module.prop",
                "README.md",
                _COMMON_SCRIPT,
                _INSTALLER,
                _BOOT_SCRIPT,
                _FONT_LIST,
                _FONT_FILES,
            ]
            + [item.path for item in fonts]
            + [entry.path for entry in configs]
        )
        readme = _render_profile_readme(
            plan, metadata, configs, fonts, targets, prefixes
        )
        multi_font = True
    else:
        chosen, font_path = _select_module_font(plan)
        font = ModuleFontPlan(
            logical=_slot_output_logical(chosen),
            path=_validate_module_path(font_path),
        )
        fonts = [font]
        font_list = _render_font_list(targets)
        font_files = b""
        installer = _render_installer(font.path)
        boot_script = _render_boot_script(font.path)
        planned = (
            [
                "module.prop",
                "README.md",
                _COMMON_SCRIPT,
                _INSTALLER,
                _BOOT_SCRIPT,
                _FONT_LIST,
                font.path,
            ]
            + [entry.path for entry in configs]
        )
        readme = _render_readme(
            plan, metadata, configs, font, targets, prefixes
        )
        multi_font = False
    if len(planned) != len(set(planned)):
        raise FontPatchError("module zip contains duplicate paths")
    for path in planned:
        _validate_module_path(path)
    target_paths = {entry.path for entry in targets}
    if target_paths & set(planned):
        raise FontPatchError("module font target collides with a module file")

    module_prop = _render_prop(metadata)
    return ModulePlan(
        target=target,
        metadata=metadata,
        configs=configs,
        font=font,
        targets=targets,
        prefixes=prefixes,
        module_prop=module_prop,
        readme=readme,
        common_script=common_script,
        installer=installer,
        boot_script=boot_script,
        font_list=font_list,
        fonts=fonts,
        multi_font=multi_font,
        font_files=font_files,
    )


def _is_inside(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
    except ValueError:
        return False
    return True


def check_module_target(
    target: Path, output: Path | None, force: bool, dry_run: bool
) -> None:
    if target.is_symlink():
        raise FontPatchError(f"--module-zip must not be a symbolic link: {target}")
    if target.exists() and not target.is_file():
        raise FontPatchError(f"--module-zip is not a file: {target}")
    if output is not None and _is_inside(target, output):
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
        add_bytes(_COMMON_SCRIPT, module_plan.common_script, 0o755)
        add_bytes(_INSTALLER, module_plan.installer, 0o755)
        add_bytes(_BOOT_SCRIPT, module_plan.boot_script, 0o755)
        add_bytes(_FONT_LIST, module_plan.font_list)
        if module_plan.multi_font:
            add_bytes(_FONT_FILES, module_plan.font_files)
        for font in module_plan.fonts or [module_plan.font]:
            font_source = outputs[font.logical]
            _zip_file(archive, font.path, font_source)
            files.append(
                ModuleFile(
                    path=font.path,
                    size=font_source.stat().st_size,
                    sha256=_sha256_file(font_source),
                    source=font.logical,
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
        _COMMON_SCRIPT,
        _INSTALLER,
        _BOOT_SCRIPT,
        _FONT_LIST,
        *(font.path for font in (module_plan.fonts or [module_plan.font])),
        *(entry.path for entry in module_plan.configs),
    }
    if module_plan.multi_font:
        planned.add(_FONT_FILES)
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
            if archive.read(_COMMON_SCRIPT) != module_plan.common_script:
                raise FontPatchError("common.sh was not archived intact")
            if archive.read(_INSTALLER) != module_plan.installer:
                raise FontPatchError("customize.sh was not archived intact")
            if archive.read(_BOOT_SCRIPT) != module_plan.boot_script:
                raise FontPatchError("post-fs-data.sh was not archived intact")
            if archive.read(_FONT_LIST) != module_plan.font_list:
                raise FontPatchError("fonts.list was not archived intact")
            if module_plan.multi_font and archive.read(_FONT_FILES) != module_plan.font_files:
                raise FontPatchError("fonts.files was not archived intact")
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
