"""End to end: launch the server exactly as a client would (a STDIO subprocess) and speak MCP."""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters, stdio_client
from mcp.client.stdio import get_default_environment

from demo.generate_demo import generate

PROJECT = Path(__file__).resolve().parent.parent
EXPECTED = {
    "index_directory": dict(read_only=False, destructive=False),
    "get_index_status": dict(read_only=True, destructive=False),
    "remove_from_index": dict(read_only=False, destructive=True),
    "search_files": dict(read_only=True, destructive=False),
    "find_recent_files": dict(read_only=True, destructive=False),
    "get_file_content": dict(read_only=True, destructive=False),
    "get_file_details": dict(read_only=True, destructive=False),
}


def payload(result) -> dict:
    sc = getattr(result, "structured_content", None)
    if sc:
        return sc["result"] if set(sc) == {"result"} else sc
    return json.loads(result.content[0].text)


async def run(tmp_path, steps, extra_env=None):
    errlog = open(tmp_path / "server_stderr.log", "w", encoding="utf-8")
    params = StdioServerParameters(
        command=sys.executable, args=[str(PROJECT / "server.py")], cwd=str(tmp_path),
        env={**get_default_environment(), "WDIG_DB": str(tmp_path / "e2e.db"), **(extra_env or {})})
    try:
        async with stdio_client(params, errlog=errlog) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                return await steps(session)
    finally:
        errlog.close()


def test_tool_schemas_annotations_and_descriptions(tmp_path):
    async def steps(s):
        return (await s.list_tools()).tools

    tools = {t.name: t for t in asyncio.run(run(tmp_path, steps))}
    assert set(tools) == set(EXPECTED)
    for name, want in EXPECTED.items():
        t = tools[name]
        assert t.description and len(t.description) > 80, name
        ann = t.annotations
        assert ann.read_only_hint is want["read_only"] and ann.destructive_hint is want["destructive"], name
        assert ann.open_world_hint is False, name
    props = lambda n: tools[n].input_schema["properties"]   # noqa: E731
    required = lambda n: tools[n].input_schema.get("required", [])   # noqa: E731
    assert required("search_files") == ["query"] and props("search_files")["limit"]["type"] == "integer"
    assert props("search_files")["file_types"]["anyOf"][0]["type"] == "array"
    assert required("index_directory") == ["path"] and props("index_directory")["dry_run"]["type"] == "boolean"
    assert required("get_file_content") == ["path"] and required("get_index_status") == []
    assert required("remove_from_index") == []


def test_demo_flow_errors_and_logging_over_stdio(tmp_path):
    demo = tmp_path / "demo"
    generate(demo)
    marker = "UNIQUE-QUERY-MARKER-4471"

    async def steps(s):
        idx = payload(await s.call_tool("index_directory", {"path": str(demo)}))
        found = payload(await s.call_tool(
            "search_files", {"query": "Find the PDF where I read about dependency injection " + marker}))
        status = payload(await s.call_tool("get_index_status", {}))
        content = payload(await s.call_tool("get_file_content",
                                            {"path": str(demo / "Downloads" / "notes_03.pdf"), "max_chars": 200}))
        bad = {
            "outside": await s.call_tool("get_file_content", {"path": str(tmp_path.parent)}),
            "traversal": await s.call_tool("get_file_content", {"path": str(demo / ".." / "e2e.db")}),
            "drive": await s.call_tool("index_directory", {"path": str(Path(tmp_path.anchor))}),
            "relative": await s.call_tool("index_directory", {"path": "demo"}),
            "both": await s.call_tool("remove_from_index", {"path": str(demo), "clear_all": True}),
            "neither": await s.call_tool("remove_from_index", {}),
            "date": await s.call_tool("search_files", {"query": "x", "modified_after": "yesterdayish"}),
            "type": await s.call_tool("search_files", {"query": "x", "limit": "many"}),
        }
        removed = payload(await s.call_tool("remove_from_index", {"path": str(demo)}))
        after = payload(await s.call_tool("search_files", {"query": "dependency injection"}))
        return idx, found, status, content, bad, removed, after

    idx, found, status, content, bad, removed, after = asyncio.run(run(tmp_path, steps))
    assert idx["new"] == 42 and idx["complete"] and idx["skipped_sensitive_filename"] == 1
    assert found["results"][0]["name"] == "notes_03.pdf"
    assert status["total_files"] == 42 and status["last_indexed"]
    assert content["untrusted_content_notice"] and content["returned_chars"] <= 200
    for label, result in bad.items():
        assert result.is_error is True, label                  # failures are protocol-level errors
    assert removed["files_removed_from_index"] == 42 and after["result_count"] == 0

    log = (tmp_path / "server_stderr.log").read_text(encoding="utf-8")
    assert marker not in log and "dependency" not in log.lower()   # no search text or content in logs


def test_python_m_launch_works_too(tmp_path):
    async def steps(s):
        return payload(await s.call_tool("get_index_status", {}))

    out = asyncio.run(run_module(tmp_path, steps))
    assert out["total_files"] == 0 and "hint" in out


async def run_module(tmp_path, steps):
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "where_did_it_go"], cwd=str(PROJECT),
        env={**get_default_environment(), "WDIG_DB": str(tmp_path / "m.db")})
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            return await steps(session)


def test_server_allowlist_is_enforced_inside_the_real_process(tmp_path):
    allowed, other = tmp_path / "allowed", tmp_path / "other"
    allowed.mkdir()
    other.mkdir()
    (other / "n.txt").write_text("private words")

    async def steps(s):
        ok = await s.call_tool("index_directory", {"path": str(allowed)})
        no = await s.call_tool("index_directory", {"path": str(other)})
        return ok, no

    ok, no = asyncio.run(run(tmp_path, steps, extra_env={"WDIG_ALLOWED_ROOTS": str(allowed)}))
    assert ok.is_error is False and no.is_error is True
