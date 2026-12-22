"""The tool contract a client relies on: input limits are in the JSON schema, and every failure is a
protocol-level error (isError=true) whose text carries a stable error code."""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from tests.test_mcp_stdio import run


def test_input_limits_are_published_in_the_schema(tmp_path):
    async def steps(s):
        return {t.name: t.input_schema["properties"] for t in (await s.list_tools()).tools}

    props = asyncio.run(run(tmp_path, steps))
    limit = props["search_files"]["limit"]
    assert limit["minimum"] == 1 and limit["maximum"] == 50
    assert props["find_recent_files"]["days"]["minimum"] == 0
    assert props["get_file_content"]["max_chars"]["maximum"] == 30000
    assert props["get_file_content"]["offset"]["minimum"] == 0
    assert props["search_files"]["query"].get("description")


@pytest.mark.parametrize("tool, args", [
    ("search_files", {"query": "x", "limit": 0}),
    ("search_files", {"query": "x", "limit": 500}),
    ("find_recent_files", {"days": -1}),
    ("get_file_content", {"path": "C:/x.txt", "max_chars": 10}),
    ("get_file_content", {"path": "C:/x.txt", "offset": -5}),
    ("index_directory", {"path": ""}),
])
def test_out_of_range_input_is_rejected_before_running(tmp_path, tool, args):
    async def steps(s):
        return await s.call_tool(tool, args)

    result = asyncio.run(run(tmp_path, steps))
    assert result.is_error is True


def test_errors_carry_a_stable_code(tmp_path):
    missing = tmp_path / "does-not-exist"

    async def steps(s):
        return {
            "INVALID_INPUT": await s.call_tool("index_directory", {"path": "relative/folder"}),
            "NOT_FOUND": await s.call_tool("index_directory", {"path": str(missing)}),
            "FORBIDDEN": await s.call_tool("index_directory", {"path": str(Path(tmp_path.anchor))}),
            "INVALID_INPUT ": await s.call_tool("search_files", {"query": "x", "modified_after": "soon"}),
            "NOT_FOUND ": await s.call_tool("get_file_content", {"path": str(tmp_path / "nope.txt")}),
        }

    for code, result in asyncio.run(run(tmp_path, steps)).items():
        assert result.is_error is True, code
        # The SDK prefixes "Error executing tool <name>: "; the code follows it.
        assert f"[{code.strip()}] " in result.content[0].text, result.content[0].text
