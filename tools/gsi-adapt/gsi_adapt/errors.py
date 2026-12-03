"""Errors raised by gsi-adapt."""


class GsiAdaptError(Exception):
    """A user-facing failure with a short explanation."""


class ProfileMismatch(GsiAdaptError):
    """The supplied device or GSI does not match the profile."""
