"""Every error memhub raises on purpose (plan door 5)."""


class MemhubError(Exception):
    """Base of every memhub refusal."""


class ValidationError(MemhubError, ValueError):
    """A call memhub refuses before any database or model work: a missing id, a bad argument. `code` says which
    field rule failed (`require`, `unknown_key`, else `invalid_fields`): extraction drops carry it (F5)."""

    def __init__(self, message: str, code: str = "invalid_fields"):
        super().__init__(message)
        self.code = code


class ConfigError(MemhubError):
    """A setting memhub cannot use: an unknown key, a bad value, a missing config file."""


class SchemaError(MemhubError):
    """The tables under the prefix do not fit this package: a newer schema, another embedding size."""


class NotFound(MemhubError, LookupError):
    """No memory the caller may see has that id."""


class Forbidden(MemhubError, PermissionError):
    """The caller may see the memory but lacks the role to change it; the message names the role (AD-012)."""
