class ToolError(Exception):
    """A user-facing failure; the CLI prints it and exits 2."""


class Conflict(ToolError):
    """An optimistic-concurrency check failed; the caller should reload and retry."""
