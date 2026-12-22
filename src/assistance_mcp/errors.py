"""Business errors. Each has a stable code that reaches the MCP client."""

import json


class AppError(Exception):
    code = "INTERNAL"

    def __init__(self, message: str, **details):
        super().__init__(message)
        self.message = message
        self.details = details

    def to_json(self) -> str:
        return json.dumps(
            {"error": {"code": self.code, "message": self.message, "details": self.details}}
        )


class Unauthenticated(AppError):
    code = "UNAUTHENTICATED"


class Forbidden(AppError):
    code = "FORBIDDEN"


class ValidationFailed(AppError):
    code = "VALIDATION_ERROR"


class NotFound(AppError):
    code = "NOT_FOUND"


class InvalidTransition(AppError):
    code = "INVALID_TRANSITION"


class InsufficientFunds(AppError):
    code = "INSUFFICIENT_FUNDS"


class IdempotencyConflict(AppError):
    code = "IDEMPOTENCY_CONFLICT"
