"""Small stdout logger for the font patch tool."""

from __future__ import annotations

import sys


class Log:
    def __init__(self, verbose: bool = False, stderr_info: bool = False) -> None:
        self.verbose = verbose
        self.stderr_info = stderr_info

    def _info_stream(self):
        return sys.stderr if self.stderr_info else sys.stdout

    def __call__(self, message: str) -> None:
        print(message, file=self._info_stream(), flush=True)

    def info(self, message: str) -> None:
        print(message, file=self._info_stream(), flush=True)

    def warn(self, message: str) -> None:
        print(f"warning: {message}", file=sys.stderr, flush=True)

    def debug(self, message: str) -> None:
        if self.verbose:
            print(f"  {message}", file=self._info_stream(), flush=True)
