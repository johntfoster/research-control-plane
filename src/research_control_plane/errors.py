"""Structured errors shared by the CLI and the MCP server."""

from __future__ import annotations

from typing import Any

# Stable, documented error codes. Callers (react, the CLI) branch on these.
CODES = {
    "CONFIG_INVALID",
    "PROJECT_NOT_FOUND",
    "PROJECT_NOT_ENABLED",
    "INVALID_MANIFEST",
    "DUPLICATE_ID",
    "PATH_ESCAPE",
    "INVALID_PROFILE",
    "ROLE_UNKNOWN",
    "WRITE_NOT_ALLOWED",
    "PROVIDER_NOT_ALLOWED",
    "MODEL_UNAVAILABLE",
    "EXECUTION_DISABLED",
    "IDEMPOTENCY_CONFLICT",
    "TASK_NOT_FOUND",
    "TASK_NOT_ACTIVE",
    "TASK_ACTIVE",
    "TASK_CLOSED",
    "SESSION_NOT_FOUND",
    "BACKEND_UNAVAILABLE",
    "BACKEND_ERROR",
    "BACKEND_IDENTITY_MISMATCH",
    "WORKTREE_ERROR",
    "ARTIFACT_INVALID",
    "ARTIFACT_NOT_FOUND",
    "BUILD_PROFILE_INVALID",
    "INVALID_ARGUMENT",
    "NOT_IMPLEMENTED",
}


class RcpError(Exception):
    def __init__(self, code: str, message: str, **details: Any):
        if code not in CODES:
            raise ValueError(f"unknown error code {code}")
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.details = details

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.details:
            out["details"] = self.details
        return out
