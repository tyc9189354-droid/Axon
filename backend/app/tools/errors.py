"""Sanitized Coder and trusted-process error type."""

class CoderToolError(ValueError):
    """Sanitized failure; never includes a path, payload or traceback."""
