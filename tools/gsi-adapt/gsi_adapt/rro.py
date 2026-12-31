"""Build and sign a static resource overlay APK for ``framework-res``."""

from __future__ import annotations

import os
import re
import secrets
import shutil
import subprocess
from pathlib import Path

from .errors import GsiAdaptError

_MANIFEST = """<?xml version="1.0" encoding="utf-8"?>
<manifest xmlns:android="http://schemas.android.com/apk/res/android"
    package="{package}"
    android:versionCode="1"
    android:versionName="1.0">
    <uses-sdk android:minSdkVersion="24" android:targetSdkVersion="{target_sdk}" />
    <overlay android:targetPackage="{target_package}"
        android:priority="{priority}"
        android:isStatic="{static}"{target_name} />
    <application android:hasCode="false" />
</manifest>
"""

_SAFE_ATTR = re.compile(r"^[A-Za-z0-9_.]+$")


def require_tools(*, need_keytool: bool = False) -> None:
    required = ["aapt2", "apksigner"]
    if need_keytool:
        required.append("keytool")
    missing = [name for name in required if shutil.which(name) is None]
    if missing:
        raise GsiAdaptError(
            "missing host tools: "
            + ", ".join(missing)
            + " (install android-sdk-build-tools and a JDK)"
        )


def ensure_keystore(path: Path) -> Path:
    """Create a local self-signed APK signing key if it does not exist."""

    password_file = path.with_name(path.name + ".pass")
    if path.is_file():
        if not password_file.is_file():
            raise GsiAdaptError(
                f"keystore {path} exists but its password file {password_file} "
                "is missing"
            )
        return path
    if password_file.exists():
        raise GsiAdaptError(
            f"password file {password_file} exists without keystore {path}"
        )
    require_tools(need_keytool=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    password = secrets.token_urlsafe(24)
    result = subprocess.run(
        [
            "keytool",
            "-genkeypair",
            "-keystore",
            str(path),
            "-storetype",
            "PKCS12",
            "-storepass",
            password,
            "-alias",
            "gsi-adapt",
            "-keyalg",
            "RSA",
            "-keysize",
            "2048",
            "-validity",
            "10000",
            "-dname",
            "CN=gsi-adapt",
            "-keypass",
            password,
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise GsiAdaptError(
            "cannot generate signing key: "
            + (result.stderr or result.stdout).strip()
        )
    password_file.write_text(password + "\n", encoding="utf-8")
    os.chmod(password_file, 0o600)
    return path


def build_rro(
    package: str,
    priority: int,
    framework_res: Path,
    workdir: Path,
    keystore: Path,
    *,
    files: dict[str, str] | None = None,
    values_xml: str | None = None,
    static: bool = True,
    target_sdk: int = 36,
    target_package: str = "android",
    target_name: str | None = None,
) -> Path:
    """Compile resources into a signed overlay APK and return its path.

    *files* maps paths below ``res/`` (for example ``xml/power_profile.xml``)
    to their contents.  *values_xml* is written to ``res/values/values.xml``.
    *target_package* selects the overlay target (``android`` for framework-res
    or ``com.android.wifi.resources`` for Wi-Fi).  *target_name* sets
    ``android:targetName``; when omitted, non-static overlays keep the legacy
    ``public`` target name for runtime testing.
    """

    require_tools()
    if not framework_res.is_file():
        raise GsiAdaptError(f"framework-res APK not found: {framework_res}")
    for label, value in (
        ("package", package),
        ("target package", target_package),
    ):
        if not _SAFE_ATTR.match(value):
            raise GsiAdaptError(f"invalid overlay {label}: {value!r}")
    if target_name is not None and not _SAFE_ATTR.match(target_name):
        raise GsiAdaptError(f"invalid overlay target name: {target_name!r}")
    keystore = ensure_keystore(keystore)

    res = workdir / "res"
    for relative, text in (files or {}).items():
        path = res / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    if values_xml is not None:
        path = res / "values" / "values.xml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(values_xml, encoding="utf-8")
    res.mkdir(parents=True, exist_ok=True)
    manifest = workdir / "AndroidManifest.xml"
    manifest_target_name = target_name
    if manifest_target_name is None and not static:
        manifest_target_name = "public"
    target_name_attr = (
        f' android:targetName="{manifest_target_name}"'
        if manifest_target_name
        else ""
    )
    manifest.write_text(
        _MANIFEST.format(
            package=package,
            priority=int(priority),
            static="true" if static else "false",
            target_sdk=int(target_sdk),
            target_package=target_package,
            target_name=target_name_attr,
        ),
        encoding="utf-8",
    )

    compiled = workdir / "compiled.zip"
    unsigned = workdir / "unsigned.apk"
    signed = workdir / "overlay.apk"
    _run(
        [
            "aapt2",
            "compile",
            "--dir",
            str(workdir / "res"),
            "-o",
            str(compiled),
        ]
    )
    _run(
        [
            "aapt2",
            "link",
            "-o",
            str(unsigned),
            "--manifest",
            str(manifest),
            "-I",
            str(framework_res),
            "--auto-add-overlay",
            str(compiled),
        ]
    )
    password_file = keystore.with_name(keystore.name + ".pass")
    # apksigner consumes one line per password request, so rely on --key-pass
    # defaulting to the store password instead of passing the same file twice.
    _run(
        [
            "apksigner",
            "sign",
            "--ks",
            str(keystore),
            "--ks-pass",
            f"file:{password_file}",
            "--out",
            str(signed),
            str(unsigned),
        ]
    )
    if not signed.is_file():
        raise GsiAdaptError("apksigner did not produce an APK")
    return signed


def _run(command: list[str]) -> None:
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise GsiAdaptError(f"{command[0]} failed: {detail}")
