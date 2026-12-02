"""Errors raised by recovery-patch."""


class RecoveryPatchError(Exception):
    """A user-facing failure with a short explanation."""


class ProfileMismatch(RecoveryPatchError):
    """The supplied image does not match the profile it was built for."""
