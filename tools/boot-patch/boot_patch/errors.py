"""Errors raised by boot-patch."""


class BootPatchError(Exception):
    """A user-facing failure with a short explanation."""


class KernelMismatch(BootPatchError):
    """The replacement kernel does not belong to the same KMI as the image."""
