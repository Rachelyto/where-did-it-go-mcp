"""MCP tools for choosing and maintaining what is indexed."""
from __future__ import annotations

from typing import Annotated, Any

from mcp.server import MCPServer
from pydantic import Field

from where_did_it_go.services.indexing_service import IndexingService
from where_did_it_go.services.errors import ErrorCode
from where_did_it_go.tools.common import (CHANGES_INDEX, DELETES_FROM_INDEX, READ_ONLY, annotations,
                                          reports_errors, tool_error)


def register(mcp: MCPServer, indexing: IndexingService) -> None:
    @mcp.tool(annotations=annotations("Index or refresh a folder", CHANGES_INDEX))
    @reports_errors
    def index_directory(path: Annotated[str, Field(min_length=1, description="ABSOLUTE folder path.")],
                        dry_run: bool = False) -> dict[str, Any]:
        """Add a folder the user chose to the search index, or refresh an indexed one.

        Only call this for a folder the user explicitly named, using an ABSOLUTE path. Scans
        recursively, reads supported files, and is incremental: unchanged files are skipped,
        changed files are re-read, deleted files are dropped. Calling it again is how to pick up
        changes. With `dry_run=true` it reports what would be added, updated or removed and
        changes nothing. If the result says `complete: false` (see `incomplete_reasons`), either the time
        budget ran out (call it again with the same path to continue) or some folders could not be
        read; in both cases nothing is removed from the index, because a scan that could not see
        everything cannot tell which files are gone. Original files are never modified. System folders,
        credential folders (.ssh, .aws, AppData) and whole drives are refused; symlinks, junctions
        and online-only cloud placeholders are skipped.
        """
        return indexing.index_directory(path, dry_run=dry_run)

    @mcp.tool(annotations=annotations("Show index status", READ_ONLY))
    @reports_errors
    def get_index_status() -> dict[str, Any]:
        """Show which folders are indexed, file counts by type, extraction problems and index
        size. Call this first if searches return nothing, to see whether anything is indexed."""
        return indexing.status()

    @mcp.tool(annotations=annotations("Remove folder from index", DELETES_FROM_INDEX))
    @reports_errors
    def remove_from_index(path: str | None = None, clear_all: bool = False) -> dict[str, Any]:
        """Remove one folder from the index (`path`), or wipe the whole index (`clear_all=true`).

        Only the local index changes; the user's files are never deleted or modified. Give
        `path` OR `clear_all`, not both. Confirm with the user before using `clear_all`.
        """
        if clear_all and path:
            raise tool_error(ErrorCode.INVALID_INPUT, "Give either `path` or `clear_all=true`, not both.")
        if clear_all:
            return indexing.clear_index()
        if not path:
            raise tool_error(ErrorCode.INVALID_INPUT, "Provide a folder `path`, or set clear_all=true.")
        return indexing.remove_directory(path)
