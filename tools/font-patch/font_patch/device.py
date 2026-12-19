"""Read-only ADB access to a connected Android device.

The font patch tool treats a running device like any other read-only source:
it lists font directories, reads font configuration XML and inspects
updatable-font provider APKs through ``adb shell``.  Nothing is pushed or
modified on the device.  When the device offers a non-interactive ``su``
(KernelSU / Magisk / adb root), reads run through it so SELinux-protected
font configs such as ``font_fallback.xml`` are visible as well.
"""

from __future__ import annotations

import os
import re
import shlex
import subprocess
from dataclasses import dataclass
from typing import Optional

from .errors import FontPatchError
from .tree import Entry, Tree, _normalise

ADB_TIMEOUT = 120
_LONG_TIMEOUT = 300
_ROOT_PROBE_TIMEOUT = 10
_STAT_SCRIPT = (
    'd=$1; '
    'if [ ! -d "$d" ]; then '
    '  if [ -e "$d" ]; then exit 44; fi; '
    '  exit 43; '
    'fi; '
    'if [ "$d" = "/" ]; then '
    '  set -- /* /.[!.]* /..?*; '
    'else '
    '  set -- "$d"/* "$d"/.[!.]* "$d"/..?*; '
    'fi; '
    'for p do '
    '  if [ -e "$p" ] || [ -L "$p" ]; then '
    '    stat -c "%f|%s|%n" "$p" 2>/dev/null || true; '
    '  fi; '
    'done'
)
_SHELL_COMMAND_RE = re.compile(r"^\[([^\]]+)\]: \[(.*)\]$")
_PROP_KEYS = (
    "ro.product.model",
    "ro.product.device",
    "ro.product.name",
    "ro.product.manufacturer",
    "ro.product.brand",
    "ro.build.version.release",
    "ro.build.version.sdk",
    "ro.build.id",
    "ro.build.display.id",
    "ro.build.fingerprint",
)


class AdbError(FontPatchError):
    """An ADB discovery or read command failed."""


@dataclass
class AdbDevice:
    serial: str
    state: str
    model: str = ""


@dataclass
class DeviceInfo:
    """Device metadata used by module.prop and reports (never serials)."""

    model: str = ""
    device: str = ""
    name: str = ""
    manufacturer: str = ""
    brand: str = ""
    release: str = ""
    sdk: str = ""
    build_id: str = ""
    display_id: str = ""
    fingerprint: str = ""

    @classmethod
    def from_props(cls, props: dict[str, str]) -> "DeviceInfo":
        def value(key: str) -> str:
            return (props.get(key) or "").strip()

        return cls(
            model=value("ro.product.model"),
            device=value("ro.product.device"),
            name=value("ro.product.name"),
            manufacturer=value("ro.product.manufacturer"),
            brand=value("ro.product.brand"),
            release=value("ro.build.version.release"),
            sdk=value("ro.build.version.sdk"),
            build_id=value("ro.build.id"),
            display_id=value("ro.build.display.id"),
            fingerprint=value("ro.build.fingerprint"),
        )

    @property
    def label(self) -> str:
        model = self.model or self.name or self.device or "unknown device"
        device = self.device or self.name
        if device and device != model:
            return f"{model} ({device})"
        return model

    def as_dict(self) -> dict[str, str]:
        return {
            "model": self.model,
            "device": self.device,
            "name": self.name,
            "manufacturer": self.manufacturer,
            "brand": self.brand,
            "release": self.release,
            "sdk": self.sdk,
            "build_id": self.build_id,
            "display_id": self.display_id,
        }


def _parse_devices(text: str) -> list[AdbDevice]:
    devices: list[AdbDevice] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("List of devices"):
            continue
        parts = stripped.split()
        if len(parts) < 2:
            continue
        model = ""
        for item in parts[2:]:
            if item.startswith("model:"):
                model = item.split(":", 1)[1]
                break
        devices.append(AdbDevice(parts[0], parts[1], model))
    return devices


def list_adb_devices() -> list[AdbDevice]:
    try:
        proc = subprocess.run(
            ["adb", "devices", "-l"],
            capture_output=True,
            text=True,
            timeout=30,
        )
    except FileNotFoundError as error:
        raise AdbError(
            "adb not found; install platform-tools and put adb on PATH"
        ) from error
    except subprocess.TimeoutExpired as error:
        raise AdbError("adb devices timed out") from error
    if proc.returncode != 0:
        raise AdbError(proc.stderr.strip() or "adb devices failed")
    return _parse_devices(proc.stdout)


def select_adb_device(serial: Optional[str] = None) -> AdbDevice:
    wanted = serial or os.environ.get("ANDROID_SERIAL") or None
    devices = list_adb_devices()
    if wanted is not None:
        for device in devices:
            if device.serial == wanted:
                if device.state != "device":
                    raise AdbError(
                        f"device {device.serial} is {device.state}; "
                        "authorize USB debugging and retry"
                    )
                return device
        raise AdbError(f"no adb device with serial {wanted}")

    usable = [device for device in devices if device.state == "device"]
    if len(usable) == 1:
        return usable[0]
    if not usable:
        if not devices:
            raise AdbError(
                "no online adb device; connect USB or enable wireless debugging"
            )
        lines = [f"  {item.serial}  {item.state}" for item in devices]
        raise AdbError("no usable adb device (state is not device):\n" + "\n".join(lines))
    lines = [
        f"  {item.serial}  {item.state}" + (f"  {item.model}" if item.model else "")
        for item in usable
    ]
    raise AdbError(
        "multiple adb devices found; pass --from-device SERIAL:\n"
        + "\n".join(lines)
    )


def parse_getprop(text: str) -> dict[str, str]:
    props: dict[str, str] = {}
    for line in text.splitlines():
        match = _SHELL_COMMAND_RE.match(line.strip())
        if match:
            props[match.group(1)] = match.group(2)
    return props


def _normalise_path(path: str) -> str:
    parts = _normalise(path)
    return "/" + "/".join(parts)


def _child_path(directory: str, name: str) -> str:
    return "/" + name if directory == "/" else f"{directory}/{name}"


def _shell_command(script: str, *args: str) -> str:
    words = ["sh", "-c", script, "sh"]
    words.extend(args)
    return " ".join(shlex.quote(word) for word in words)


class AdbClient:
    """A single selected adb device with read-only file primitives."""

    def __init__(self, serial: str, adb_bin: str = "adb") -> None:
        self.serial = serial
        self.adb_bin = adb_bin
        self._prepared = False
        self._use_root = False

    @property
    def uses_root(self) -> bool:
        self._prepare()
        return self._use_root

    def _run_adb(
        self, command: str, timeout: float
    ) -> subprocess.CompletedProcess[bytes]:
        try:
            return subprocess.run(
                [self.adb_bin, "-s", self.serial, "shell", command],
                capture_output=True,
                timeout=timeout,
            )
        except FileNotFoundError as error:
            raise AdbError(
                "adb not found; install platform-tools and put adb on PATH"
            ) from error
        except subprocess.TimeoutExpired as error:
            raise AdbError(f"adb shell timed out: {command[:80]}") from error

    @staticmethod
    def _probe_succeeded(
        proc: subprocess.CompletedProcess[bytes],
    ) -> bool:
        if proc.returncode != 0:
            return False
        lines = [
            line.strip()
            for line in proc.stdout.decode("utf-8", "replace").splitlines()
            if line.strip()
        ]
        return bool(lines) and lines[-1] == "0"

    def _prepare(self) -> None:
        if self._prepared:
            return
        self._prepared = True
        try:
            proc = self._run_adb("id -u", _ROOT_PROBE_TIMEOUT)
        except AdbError:
            proc = None
        if proc is not None and self._probe_succeeded(proc):
            return
        try:
            proc = self._run_adb(
                "su -c " + shlex.quote("id -u"), _ROOT_PROBE_TIMEOUT
            )
        except AdbError:
            return
        if self._probe_succeeded(proc):
            self._use_root = True

    def _exec(
        self, command: str, timeout: float = ADB_TIMEOUT
    ) -> subprocess.CompletedProcess[bytes]:
        self._prepare()
        if self._use_root:
            command = "su -c " + shlex.quote(command)
        return self._run_adb(command, timeout)

    def _error_text(self, proc: subprocess.CompletedProcess[bytes]) -> str:
        text = proc.stderr.decode("utf-8", "replace").strip()
        if not text:
            text = proc.stdout.decode("utf-8", "replace").strip()
        return text or f"exit {proc.returncode}"

    def shell(self, command: str, timeout: float = ADB_TIMEOUT) -> bytes:
        proc = self._exec(command, timeout)
        if proc.returncode != 0:
            raise AdbError(self._error_text(proc))
        return proc.stdout

    def getprop(self) -> dict[str, str]:
        return parse_getprop(
            self.shell("getprop", timeout=30).decode("utf-8", "replace")
        )

    def read_file(self, path: str) -> bytes:
        path = _normalise_path(path)
        proc = self._exec("cat " + shlex.quote(path), _LONG_TIMEOUT)
        if proc.returncode != 0:
            message = self._error_text(proc)
            if "No such file" in message or "not found" in message.lower():
                raise FileNotFoundError(path)
            raise AdbError(f"cannot read {path}: {message}")
        return proc.stdout

    def readlink(self, path: str) -> Optional[str]:
        path = _normalise_path(path)
        proc = self._exec("readlink " + shlex.quote(path), 30)
        if proc.returncode != 0:
            return None
        value = proc.stdout.decode("utf-8", "replace").strip()
        return value or None

    def listdir(self, path: str) -> dict[str, Entry]:
        path = _normalise_path(path)
        proc = self._exec(_shell_command(_STAT_SCRIPT, path), ADB_TIMEOUT)
        if proc.returncode == 43:
            raise FileNotFoundError(path)
        if proc.returncode == 44:
            raise NotADirectoryError(path)
        if proc.returncode != 0:
            raise AdbError(
                f"cannot list {path}: {self._error_text(proc)}"
            )
        entries: dict[str, Entry] = {}
        for raw_line in proc.stdout.decode("utf-8", "replace").splitlines():
            line = raw_line.rstrip("\r")
            if not line:
                continue
            first, separator, rest = line.partition("|")
            if not separator:
                continue
            second, separator, name = rest.partition("|")
            if not separator:
                continue
            try:
                mode = int(first, 16)
                size = int(second, 10)
            except ValueError:
                continue
            kind = {
                0x4000: "dir",
                0x8000: "file",
                0xA000: "symlink",
            }.get(mode & 0xF000, "other")
            child = name.rsplit("/", 1)[-1]
            if not child or child in (".", ".."):
                continue
            entries[child] = Entry(kind=kind, size=size, mode=mode)
        return entries

    def package_apks(self, package: str) -> list[str]:
        proc = self._exec("pm path " + shlex.quote(package), 60)
        if proc.returncode != 0:
            return []
        paths: list[str] = []
        for line in proc.stdout.decode("utf-8", "replace").splitlines():
            line = line.strip()
            if line.startswith("package:"):
                path = line[len("package:") :].strip()
                if path and path not in paths:
                    paths.append(path)
        return paths

    def zip_entries(self, path: str) -> list[str]:
        path = _normalise_path(path)
        proc = self._exec("zipinfo -1 " + shlex.quote(path), ADB_TIMEOUT)
        if proc.returncode != 0:
            raise AdbError(f"zipinfo failed for {path}: {self._error_text(proc)}")
        return [
            line.rstrip("\r")
            for line in proc.stdout.decode("utf-8", "replace").splitlines()
            if line.rstrip("\r")
        ]

    def zip_member(self, path: str, member: str) -> bytes:
        path = _normalise_path(path)
        command = (
            "unzip -p " + shlex.quote(path) + " " + shlex.quote(member)
        )
        proc = self._exec(command, _LONG_TIMEOUT)
        if proc.returncode != 0:
            raise AdbError(
                f"unzip failed for {path}:{member}: {self._error_text(proc)}"
            )
        return proc.stdout


_MISSING = object()


class DeviceTree(Tree):
    """Cached read-only Tree backed by an ADB client."""

    def __init__(self, client: AdbClient) -> None:
        self.client = client
        self._listings: dict[str, object] = {}
        self._stats: dict[str, object] = {}
        self._readlinks: dict[str, Optional[str]] = {}

    def _list_remote(self, path: str) -> dict[str, Entry]:
        try:
            return self.client.listdir(path)
        except NotADirectoryError as error:
            raise NotADirectoryError(path) from error

    def listdir(self, path: str) -> dict[str, Entry]:
        norm = _normalise_path(path)
        cached = self._listings.get(norm, _MISSING)
        if cached is not _MISSING:
            if isinstance(cached, Exception):
                raise type(cached)(norm)
            assert isinstance(cached, dict)
            return cached
        try:
            entries = self._list_remote(norm)
        except (FileNotFoundError, NotADirectoryError) as error:
            self._listings[norm] = error
            raise type(error)(norm) from error
        self._listings[norm] = entries
        return entries

    def _readlink_remote(self, path: str) -> Optional[str]:
        if path in self._readlinks:
            return self._readlinks[path]
        target = self.client.readlink(path)
        self._readlinks[path] = target
        return target

    def _lstat(self, path: str) -> Entry:
        if path == "/":
            return Entry(kind="dir", size=0, mode=0o755)
        parent, _, name = path.rpartition("/")
        if not parent:
            parent = "/"
        entries = self.listdir(parent)
        entry = entries.get(name)
        if entry is None:
            raise KeyError(path)
        return entry

    def _resolve_entry(self, path: str, depth: int = 0) -> tuple[str, Entry]:
        if path == "/":
            return "/", Entry(kind="dir", size=0, mode=0o755)
        entry = self._lstat(path)
        if entry.kind != "symlink":
            return path, entry
        if depth >= 40:
            raise FontPatchError(f"too many symbolic links: {path}")
        target = self._readlink_remote(path)
        if target is None:
            raise FileNotFoundError(path)
        if target.startswith("/"):
            resolved = _normalise_path(target)
        else:
            parent = path.rpartition("/")[0] or "/"
            resolved = _normalise_path(f"{parent}/{target}")
        return self._resolve_entry(resolved, depth + 1)

    def stat(self, path: str) -> Entry:
        norm = _normalise_path(path)
        cached = self._stats.get(norm, _MISSING)
        if cached is not _MISSING:
            if isinstance(cached, Exception):
                raise type(cached)(norm)
            assert isinstance(cached, Entry)
            return cached
        try:
            _resolved, entry = self._resolve_entry(norm)
        except (FileNotFoundError, KeyError, NotADirectoryError, FontPatchError) as error:
            cached_error = (
                error
                if isinstance(error, (FileNotFoundError, NotADirectoryError, FontPatchError))
                else FileNotFoundError(norm)
            )
            self._stats[norm] = cached_error
            raise cached_error from error
        self._stats[norm] = entry
        return entry

    def read_file(self, path: str) -> bytes:
        return self.client.read_file(_normalise_path(path))

    def readlink(self, path: str) -> Optional[str]:
        return self._readlink_remote(_normalise_path(path))

    def package_apk_paths(self, package: str) -> list[str]:
        return self.client.package_apks(package)

    def zip_entries(self, path: str) -> list[str]:
        return self.client.zip_entries(path)

    def zip_member(self, path: str, member: str) -> bytes:
        return self.client.zip_member(path, member)

    def close(self) -> None:
        return None

def open_device(serial: Optional[str] = None) -> tuple[DeviceTree, DeviceInfo]:
    device = select_adb_device(serial)
    client = AdbClient(device.serial)
    props = client.getprop()
    info = DeviceInfo.from_props(props)
    return DeviceTree(client), info
