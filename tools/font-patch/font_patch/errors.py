"""Errors raised by the standalone font patch tool."""

from __future__ import annotations

from ota2fastboot.errors import ToolError


class FontPatchError(ToolError):
    """A recoverable error that the CLI reports without a traceback."""
