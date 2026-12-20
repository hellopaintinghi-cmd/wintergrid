"""Domain errors. The API turns them into one consistent JSON structure."""
from __future__ import annotations


class DomainError(Exception):
    status, code = 400, "BAD_REQUEST"

    def __init__(self, message: str, details: dict | None = None, code: str | None = None):
        super().__init__(message)
        self.message, self.details = message, details or {}
        self.code = code or self.code


class NotFound(DomainError):
    status, code = 404, "NOT_FOUND"


class Forbidden(DomainError):
    status, code = 403, "FORBIDDEN"


class Unauthorized(DomainError):
    status, code = 401, "UNAUTHORIZED"


class Conflict(DomainError):
    status, code = 409, "CONFLICT"


class InsufficientStock(Conflict):
    code = "INSUFFICIENT_STOCK"


class InvalidTransition(Conflict):
    code = "INVALID_TRANSITION"


class VersionConflict(Conflict):
    code = "VERSION_CONFLICT"


class Unprocessable(DomainError):
    status, code = 422, "UNPROCESSABLE"


class Busy(DomainError):
    status, code = 503, "BUSY_RETRY"


class Starting(DomainError):
    status, code = 503, "STARTING_RETRY"
