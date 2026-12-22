r"""End-to-end smoke test of the REAL server, the way an MCP client uses it.

    python scripts\smoke_test.py          (Windows)
    python scripts/smoke_test.py          (macOS / Linux)

It checks your Python and SQLite, generates the demo folder in a temporary directory, starts
server.py as a STDIO subprocess, and runs the documented demo questions plus security refusals.
Nothing outside the temporary folder is read or written. Exit code 0 means everything passed.
"""
from __future__ import annotations

import asyncio
import json
import platform
import sqlite3
import sys
import tempfile
from pathlib import Path
import traceback

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from mcp import ClientSession, StdioServerParameters, stdio_client          # noqa: E402
from mcp.client.stdio import get_default_environment                         # noqa: E402

from demo.generate_demo import generate                                      # noqa: E402

results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok, detail))
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f"  ({detail})" if detail and not ok else ""))



def payload(res) -> dict:
    print("\n=== MCP RESPONSE DEBUG ===")
    print("is_error:", getattr(res, "is_error", None))
    print("structured_content:", repr(getattr(res, "structured_content", None)))
    print("content:", repr(getattr(res, "content", None)))

    sc = getattr(res, "structured_content", None)
    if sc:
        return sc["result"] if set(sc) == {"result"} else sc

    content = getattr(res, "content", None)
    if not content:
        raise RuntimeError("MCP response has no content")

    text = getattr(content[0], "text", None)
    try:
        return json.loads(text)
    except (json.JSONDecodeError, TypeError) as exc:
        raise RuntimeError(
            f"MCP response is not valid JSON. "
            f"is_error={getattr(res, 'is_error', None)}, "
            f"text={text!r}"
        ) from exc



def names(out: dict) -> list[str]:
    return [r["name"] for r in out["results"]]


def environment_checks() -> None:
    print(f"Python {platform.python_version()} on {platform.platform()}")
    print(f"SQLite {sqlite3.sqlite_version}")
    check("Python 3.10 or newer", sys.version_info >= (3, 10), platform.python_version())
    try:
        con = sqlite3.connect(":memory:")
        con.execute("CREATE VIRTUAL TABLE t USING fts5(x, tokenize='porter unicode61')")
        con.execute("INSERT INTO t VALUES ('migrating files')")
        ok = con.execute("SELECT count(*) FROM t WHERE t MATCH 'migrate'").fetchone()[0] == 1
        check("SQLite FTS5 with Porter stemming", ok)
    except sqlite3.Error as exc:
        check("SQLite FTS5 with Porter stemming", False, str(exc))


async def server_checks(tmp: Path) -> None:
    demo = tmp / "demo_files"
    generate(demo)
    params = StdioServerParameters(
        command=sys.executable, args=[str(ROOT / "server.py")], cwd=str(tmp),
        env={**get_default_environment(), "WDIG_DB": str(tmp / "smoke.db")})
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as s:
            await s.initialize()
            tools = {t.name for t in (await s.list_tools()).tools}
            check("server starts and lists 7 tools", len(tools) == 7, ", ".join(sorted(tools)))

            idx = payload(await s.call_tool("index_directory", {"path": str(demo)}))
            check("indexes the 43-file demo folder (42 readable, 1 skipped credential file)",
                  idx["new"] == 42 and idx["skipped_sensitive_filename"] == 1 and idx["complete"], str(idx))
            again = payload(await s.call_tool("index_directory", {"path": str(demo)}))
            check("second run is incremental (nothing re-read)", again["unchanged"] == 42 and again["new"] == 0)

            async def ask(q, **kw):
                return payload(await s.call_tool("search_files", {"query": q, **kw}))

            r = await ask("Find the Excel file containing the price comparison I downloaded recently")
            check("demo 1: Excel price comparison -> data_backup.xlsx", names(r) == ["data_backup.xlsx"], str(names(r)))
            r = await ask("Find the PDF where I read about dependency injection")
            check("demo 2: PDF about dependency injection -> notes_03.pdf", names(r)[:1] == ["notes_03.pdf"], str(names(r)))
            r = await ask("Find the document where I described the services, repositories and controllers")
            check("demo 3: services/repositories/controllers -> document_new.txt", names(r)[:1] == ["document_new.txt"], str(names(r)))
            r = await ask("calendar", limit=20)
            check("demo 4: 'calendar' finds the 6 files that mention it",
                  set(names(r)) == {"app.py", "event_store.py", "settings.json", "design.md", "final_v1.docx", "final_v2.docx"}, str(names(r)))
            r = await ask("Find the latest version of my project requirements")
            check("demo 5: latest requirements -> final_v2.docx first", names(r)[:2] == ["final_v2.docx", "final_v1.docx"], str(names(r)))
            r = await ask("Find the Excel files I modified last month")
            check("demo 6: Excel files from last month -> budget_2.xlsx", names(r) == ["budget_2.xlsx"], str(names(r)))
            r = await ask("find my wifi password")
            check("demo 7: credential file is not indexed -> no results", r["result_count"] == 0)
            r = await ask("python decorators")
            check("demo 8: 'python decorators' -> notes_07.pdf (not a .py filter)", names(r)[:1] == ["notes_07.pdf"], str(names(r)))
            r = await ask("Find the C# file about low stock")
            check("demo 9: C# file -> Program.cs", names(r) == ["Program.cs"], str(names(r)))
            r = await ask("Find the document where I explained how my project is structured")
            check("known limit: different wording is NOT understood (expected, semantic search not built)",
                  names(r)[:1] != ["document_new.txt"], str(names(r)))

            pw = await ask("password", file_types=["txt"])
            check("snippets never contain secrets", all("hunter2" not in x.get("snippet", "") for x in pw["results"]))

            outside = tmp / "outside.txt"
            outside.write_text("not in an approved folder")
            for label, tool, args in [
                ("refuses to read a file outside the indexed folder", "get_file_content", {"path": str(outside)}),
                ("refuses a ../ traversal", "get_file_content", {"path": str(demo / ".." / "outside.txt")}),
                ("refuses to index a whole drive", "index_directory", {"path": str(Path(tmp.anchor))}),
                ("refuses a relative folder path", "index_directory", {"path": "demo_files"}),
            ]:
                res = await s.call_tool(tool, args)
                check(label, res.is_error is True)
            check("original demo file was not modified", (demo / "Work" / "todo.txt").read_text().startswith("Call dentist"))


def main() -> int:
    print("== Environment ==")
    environment_checks()

    print("\n== Real server over STDIO ==")

    smoke_root = Path("C:/wdig-smoke-temp")
    smoke_root.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(
        prefix="wdig_smoke_",
        dir=smoke_root
    ) as t:
        try:
            asyncio.run(server_checks(Path(t)))
        except Exception as exc:
            traceback.print_exception(exc)
            check(
                "server session completed",
                False,
                f"{type(exc).__name__}: {exc}"
            )

    failed = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(failed)} passed, {len(failed)} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
