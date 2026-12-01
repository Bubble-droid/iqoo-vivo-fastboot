"""Small stdout logger for the font patch tool."""

from __future__ import annotations

import sys


class Log:
    def __init__(self, verbose: bool = False) -> None:
        self.verbose = verbose

    def __call__(self, message: str) -> None:
        print(message, file=sys.stdout, flush=True)

    def info(self, message: str) -> None:
        print(message, file=sys.stdout, flush=True)

    def warn(self, message: str) -> None:
        print(f"warning: {message}", file=sys.stderr, flush=True)

    def debug(self, message: str) -> None:
        if self.verbose:
            print(f"  {message}", file=sys.stdout, flush=True)
