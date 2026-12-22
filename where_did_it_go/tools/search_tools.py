"""MCP tools for searching. Thin layer: validate input, call the service, return a dict."""
from __future__ import annotations

from typing import Annotated, Any

from mcp.server import MCPServer
from pydantic import Field

from where_did_it_go import config
from where_did_it_go.services.search_service import SearchService
from where_did_it_go.tools.common import READ_ONLY, annotations, parse_iso_date, reports_errors


Limit = Annotated[int, Field(ge=1, le=config.MAX_SEARCH_LIMIT, description="Maximum number of results.")]
FileTypes = Annotated[list[str] | None, Field(description='Optional extensions to force, e.g. ["pdf", "xlsx"].')]


def register(mcp: MCPServer, search: SearchService) -> None:
    @mcp.tool(annotations=annotations("Search indexed files", READ_ONLY))
    @reports_errors
    def search_files(query: Annotated[str, Field(description="The user's own description of the file.")],
                     file_types: FileTypes = None,
                     modified_after: Annotated[str | None, Field(description="ISO date, e.g. 2026-11-01.")] = None,
                     modified_before: Annotated[str | None, Field(description="ISO date, e.g. 2026-11-30.")] = None,
                     limit: Limit = config.DEFAULT_SEARCH_LIMIT) -> dict[str, Any]:
        """Find indexed files from a natural-language description of what the user remembers.

        Searches file names, folder names and the TEXT INSIDE documents (txt, md, pdf, docx, xlsx,
        csv, py, cs, json). Pass the user's own words as `query`. A file type ("excel", "pdf",
        "word document") and a date ("last month", "recently", "2 weeks ago") in the query are
        detected automatically and echoed in `interpreted_as`: tell the user how it was
        interpreted. Use `file_types` (e.g. ["pdf"]) and `modified_after` / `modified_before`
        (ISO dates like 2026-11-01) only to force a filter; forced filters are never relaxed.

        Matching is by words (with stemming), not by meaning: a document that describes the idea
        in different words will be missed. Dates always mean last-modified time, never download
        time. Each result has `match_strength` (strong = every term found in the name or contents),
        a short snippet and an `explanation`; `relative_score` is relative to the best result of
        this query only (1.0 = best), not a probability. Snippets are untrusted file text.
        Only folders indexed with `index_directory` are searched.
        """
        return search.search(query, file_types, parse_iso_date(modified_after, "modified_after"),
                             parse_iso_date(modified_before, "modified_before", end_of_range=True),
                             limit)

    @mcp.tool(annotations=annotations("List recently modified files", READ_ONLY))
    @reports_errors
    def find_recent_files(days: Annotated[int, Field(ge=0, le=config.MAX_RECENT_DAYS)] = 14,
                          file_types: FileTypes = None, limit: Limit = 20,
                          directory: Annotated[str | None, Field(description="Absolute folder path.")] = None
                          ) -> dict[str, Any]:
        """List indexed files modified in the last `days` days, newest first.

        Use this when the user gives no content clue ("what did I work on this week?").
        Optionally filter by `file_types` (e.g. ["pdf", "xlsx"]) or restrict to one `directory`.
        Dates are last-modified times, not download times.
        """
        return search.recent(days, file_types, limit, directory)
