"""Typed domain errors.

Every refusal carries a stable `code`, a human `message` and, where useful, `alternatives`.
The REST layer turns these into JSON error bodies; the MCP layer turns them into tool errors.
A clear code plus alternatives steers any agent (ours or a third party's) toward the right next step.
"""

from typing import Any


class DomainError(Exception):
    http_status = 400

    def __init__(
        self,
        code: str,
        message: str,
        *,
        alternatives: list[dict[str, Any]] | None = None,
        details: dict[str, Any] | None = None,
        http_status: int | None = None,
    ):
        super().__init__(message)
        self.code = code
        self.message = message
        self.alternatives = alternatives or []
        self.details = details or {}
        if http_status is not None:
            self.http_status = http_status

    def to_dict(self) -> dict[str, Any]:
        body: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.alternatives:
            body["alternatives"] = self.alternatives
        if self.details:
            body["details"] = self.details
        return body


class NotFound(DomainError):
    http_status = 404


class Conflict(DomainError):
    http_status = 409


class Forbidden(DomainError):
    http_status = 403
