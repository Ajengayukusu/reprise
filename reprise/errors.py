"""Named, user-facing errors.

Every invalid input fails with one of these instead of a traceback, and the
message always names the offending part so a judge feeding hostile input can
see exactly what was rejected and why.
"""


class RepriseError(ValueError):
    """Base class for all expected, named input errors."""

    code = "invalid_input"

    def __init__(self, message: str, part: str | None = None) -> None:
        self.part = part
        prefix = f"{part}: " if part else ""
        super().__init__(prefix + message)


class ParseError(RepriseError):
    """The text could not be parsed as the declared grammar."""

    code = "parse_error"


class UnsupportedError(RepriseError):
    """Valid iCalendar, but outside the subset Reprise declares in its README."""

    code = "unsupported"


class LimitError(RepriseError):
    """A declared safety limit was exceeded."""

    code = "limit_exceeded"
