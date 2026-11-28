class AppError(Exception):
    """A domain error with an HTTP status and a user-safe message."""

    def __init__(self, status: int, message: str, field_errors: dict | None = None,
                 checks: list | None = None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.field_errors = field_errors or {}
        self.checks = checks or []


class LoginRequired(Exception):
    def __init__(self, next_path: str = "/"):
        self.next_path = next_path
