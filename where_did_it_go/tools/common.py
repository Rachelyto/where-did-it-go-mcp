"""Helpers shared by the MCP tool modules."""
from __future__ import annotations

import functools
from datetime import datetime, timedelta
from typing import Any, Callable

from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from where_did_it_go.services.errors import ErrorCode, ServiceError

# Hints let MCP clients apply per-tool approval policy: read-only tools can be allowed freely,
# the two tools that change the index should always ask the user.
READ_ONLY = dict(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)
CHANGES_INDEX = dict(read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=False)
DELETES_FROM_INDEX = dict(read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=False)


def annotations(title: str, kind: dict) -> ToolAnnotations:
    return ToolAnnotations(title=title, **kind)


def tool_error(code: ErrorCode, message: str) -> ToolError:
    """A protocol-level tool error (isError=true) whose text carries a stable code, e.g. "[NOT_FOUND] ..."."""
    return ToolError(f"[{code.value}] {message}")


def reports_errors(fn: Callable[..., dict[str, Any]]) -> Callable[..., dict[str, Any]]:
    """Turn expected failures into a coded, protocol-level tool error (isError=true)."""
    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> dict[str, Any]:
        try:
            return fn(*args, **kwargs)
        except ServiceError as exc:
            raise tool_error(exc.code, str(exc)) from None
    return wrapper


def parse_iso_date(value: str | None, name: str, end_of_range: bool = False) -> float | None:
    """ISO date or datetime -> epoch seconds (local time unless an offset is given).

    A date without a time as an END bound means 'through the end of that day'."""
    if value is None or not value.strip():
        return None
    text = value.strip()
    try:
        dt = datetime.fromisoformat(text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text)
    except ValueError:
        raise tool_error(ErrorCode.INVALID_INPUT,
                         f"{name} must be an ISO date such as 2026-11-30 or 2026-11-30T14:00, "
                         f"got {value!r}.") from None
    if end_of_range and len(text) <= 10:
        dt = dt + timedelta(days=1)   # exclusive upper bound: midnight at the end of that day
    return dt.timestamp()
