"""Errors the user (or assistant) can fix. The MCP tool layer turns them into a protocol-level
tool error (isError=true) whose text carries a stable code, e.g. "[NOT_FOUND] ...", so a client
can tell failures apart without parsing the wording."""
from __future__ import annotations

from enum import Enum


class ErrorCode(str, Enum):
    INVALID_INPUT = "INVALID_INPUT"   # malformed or missing argument; fix the call and retry
    NOT_FOUND = "NOT_FOUND"           # folder or file does not exist / is not indexed
    FORBIDDEN = "FORBIDDEN"           # refused by a safety rule (drive root, system folder, allowlist)


class ServiceError(Exception):
    default_code = ErrorCode.INVALID_INPUT

    def __init__(self, message: str, code: ErrorCode | None = None):
        super().__init__(message)
        self.code = code or self.default_code


class IndexingError(ServiceError):
    pass
