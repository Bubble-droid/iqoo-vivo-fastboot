#!/usr/bin/env python3
"""Render a KernelSU module service.sh from the shared template."""

from __future__ import annotations

import argparse
import re
import shlex
import sys
from pathlib import Path

_TEMPLATE = Path(__file__).resolve().parent / "templates" / "kernelsu-service.sh.in"
_LABEL_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_CLASS_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_SEGMENT_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_PLACEHOLDER_RE = re.compile(r"@[A-Z][A-Z0-9_]*@")


def _fail(message: str) -> None:
    print(f"render_service: {message}", file=sys.stderr)
    raise SystemExit(2)


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Render a KernelSU module service.sh from the shared template."
    )
    parser.add_argument("--output", required=True, help="destination service.sh")
    parser.add_argument("--label", required=True, help="module label for errors")
    parser.add_argument(
        "--class-name", required=True, help="Java main class started by app_process"
    )
    parser.add_argument(
        "--file",
        dest="files",
        action="append",
        required=True,
        metavar="REL",
        help="module-relative daemon file; repeatable, also used as CLASSPATH",
    )
    parser.add_argument(
        "--log-max-kb",
        type=int,
        default=256,
        help="daemon.log size cap in KiB (default: 256)",
    )
    parser.add_argument("--wait-path", help="device path to wait for before starting")
    parser.add_argument(
        "--wait-seconds",
        type=int,
        help="seconds to wait for --wait-path (default: 60)",
    )
    parser.add_argument(
        "--restore",
        action="append",
        default=[],
        metavar="PATH=VALUE",
        help="node written on start and exit, in the given order; repeatable",
    )
    return parser.parse_args(argv)


def _validate_file(rel: str) -> None:
    parts = rel.split("/")
    if rel.startswith("/") or any(
        not part or part in (".", "..") or not _SEGMENT_RE.fullmatch(part)
        for part in parts
    ):
        _fail(f"invalid module file path: {rel!r}")


def _restore_block(entries: list[str]) -> str:
    if not entries:
        return ""
    parsed: list[tuple[str, str]] = []
    for entry in entries:
        path, sep, value = entry.partition("=")
        if not sep or not path or not value:
            _fail(f"invalid --restore value (expected PATH=VALUE): {entry!r}")
        if not path.startswith("/") or "\n" in path or "\0" in path:
            _fail(f"invalid restore path: {path!r}")
        if "\n" in value or "\0" in value:
            _fail(f"invalid restore value for {path!r}")
        parsed.append((path, value))
    lines = [
        "# Restore these nodes on start and exit in the listed order.",
        "restore_state_on_exit() {",
    ]
    for path, value in parsed:
        qpath = shlex.quote(path)
        qvalue = shlex.quote(value)
        lines.append(f"    [ -e {qpath} ] && echo {qvalue} >{qpath} 2>/dev/null")
    lines.extend(
        [
            "    return 0",
            "}",
            "trap 'restore_state_on_exit' EXIT",
            "trap 'restore_state_on_exit; exit 0' INT TERM",
            "restore_state_on_exit",
        ]
    )
    return "\n" + "\n".join(lines) + "\n"


def _wait_block(path: str | None, seconds: int | None) -> str:
    if not path:
        if seconds is not None:
            _fail("--wait-seconds requires --wait-path")
        return ""
    if seconds is None:
        seconds = 60
    if seconds < 1:
        _fail("--wait-seconds must be positive")
    if not path.startswith("/") or "\n" in path or "\0" in path:
        _fail(f"invalid wait path: {path!r}")
    qpath = shlex.quote(path)
    return (
        "\n"
        + "\n".join(
            [
                "# Wait for the required device node before starting.",
                f"for i in $(seq 1 {seconds}); do",
                f"    [ -e {qpath} ] && break",
                "    sleep 1",
                "done",
            ]
        )
        + "\n"
    )


def main(argv: list[str]) -> int:
    args = _parse_args(argv)
    if not _LABEL_RE.fullmatch(args.label):
        _fail(f"invalid label: {args.label!r}")
    if not _CLASS_RE.fullmatch(args.class_name):
        _fail(f"invalid class name: {args.class_name!r}")
    for rel in args.files:
        _validate_file(rel)
    if args.log_max_kb < 1:
        _fail("--log-max-kb must be positive")

    wait_block = _wait_block(args.wait_path, args.wait_seconds)
    restore_block = _restore_block(args.restore)
    template = _TEMPLATE.read_text(encoding="utf-8")
    replacements = {
        "@LABEL@": args.label,
        "@DAEMON_CLASS@": args.class_name,
        "@DAEMON_FILE_LIST@": " ".join(shlex.quote(rel) for rel in args.files),
        "@LOG_MAX_KB@": str(args.log_max_kb),
        "@WAIT_BLOCK@": wait_block,
        "@RESTORE_BLOCK@": restore_block,
    }
    for key, value in replacements.items():
        template = template.replace(key, value)

    remaining = sorted(set(_PLACEHOLDER_RE.findall(template)))
    if remaining:
        _fail(f"unresolved template placeholders: {', '.join(remaining)}")

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(template, encoding="utf-8")
    output.chmod(0o755)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
