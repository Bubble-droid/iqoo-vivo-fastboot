"""Shared ota2fastboot CLI introspection helpers."""

import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[3]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from ota2fastboot.cli import make_parser


def value_options(extra=()):
    """Return option strings that consume a value, plus any extra options."""
    options = []
    for action in make_parser()._actions:
        if action.nargs != 0:
            for option in action.option_strings:
                options.append(option)
    for option in extra:
        if option not in options:
            options.append(option)
    return options


def find_positional(args, extra_value_options=()):
    """Return the first positional argument, skipping option values."""
    value_set = set(value_options(extra_value_options))
    expect_value = False
    for arg in args:
        if expect_value:
            expect_value = False
        elif arg.startswith("--") and "=" in arg:
            continue
        elif arg.startswith("-"):
            if arg in value_set:
                expect_value = True
        else:
            return arg
    return None
