"""
Errors of the MVM API client.

Messages never contain credentials, tokens or response bodies, because they end
up in logs and issue reports.
"""


class MvmError(Exception):
    """Base of every error of the client."""


class MvmConnectionError(MvmError):
    """MVM cannot be reached or answers with a server error."""


class MvmRateLimitError(MvmConnectionError):
    """MVM refuses requests for a while (HTTP 429)."""

    def __init__(self, retry_after: int | None) -> None:
        """Keep the delay MVM asks for, in seconds."""
        super().__init__("Too many requests")
        self.retry_after = retry_after


class MvmAuthError(MvmError):
    """The credentials or the stored token are not accepted."""


class MvmRedirectError(MvmAuthError):
    """The pasted text is not the address that this login redirected to."""


class MvmParseError(MvmError):
    """A response does not have the expected shape."""


class MvmUnknownOutcomeError(MvmError):
    """A reading was sent to be recorded, but it is unknown whether it was."""


class MvmRejectedError(MvmError):
    """MVM refused the request, for example a meter reading."""
