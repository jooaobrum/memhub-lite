"""Every error memhub raises on purpose (plan door 5)."""


class MemhubError(Exception):
    """Base of every memhub refusal."""


class ValidationError(MemhubError, ValueError):
    """A call memhub refuses before any database or model work: a missing id, a bad argument."""


class ConfigError(MemhubError):
    """A setting memhub cannot use: an unknown key, a bad value, a missing config file."""


class SchemaError(MemhubError):
    """The tables under the prefix do not fit this package: a newer schema, another embedding size."""


class NotFound(MemhubError, LookupError):
    """No memory the caller may see has that id."""
