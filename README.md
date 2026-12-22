# Where Did It Go?

A **local-first MCP server** that helps an AI assistant find your files by *what they contain*,
not by what they are called or where you saved them.

> "Find the Excel file with the price comparison I downloaded recently."
> "Find the PDF where I read about dependency injection."

It indexes only the folders you choose, stores the index in a local SQLite database, and answers
with the matching files, a short snippet, and a plain-language explanation of *why* each matched.

**Status: working core (version 0.1.0).** Keyword search is implemented and tested. Semantic
(meaning-based) search, similar-file discovery, project discovery and document comparison are
**not built yet**; see [Limitations](#limitations-and-not-yet-implemented). Security design and its
limits: [SECURITY.md](SECURITY.md).

---

## Requirements

* Windows 11 (the automated tests were run on Linux with Python 3.10-3.13; see [Verification status](#verification-status))
* Python **3.10 or newer** from [python.org](https://www.python.org/downloads/) (tick "Add python.exe to PATH")
* An MCP client that can launch a local STDIO server, for example Claude Desktop

## Install on Windows 11 (PowerShell)

Replace `C:\PATH\TO` with the folder where you unzipped the project.

```powershell
cd C:\PATH\TO\where-did-it-go
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

You do not need to "activate" the environment; every command below calls the environment's own
`python.exe`. (If you prefer activating it and PowerShell refuses with a script-policy error, run
`Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` first, then `.\.venv\Scripts\Activate.ps1`.)

If `python` is not found, try `py -3 -m venv .venv`. If it opens the Microsoft Store instead,
install Python from python.org or turn off the "App execution aliases" for python in Windows settings.

### Check that it works (do this before connecting a client)

```powershell
# 1. Real end-to-end test: starts the server and runs the demo questions (about 10 seconds)
.\.venv\Scripts\python.exe scripts\smoke_test.py

# 2. Windows-specific safety checks (junctions, symlinks, locked files, long paths, index permissions)
.\.venv\Scripts\python.exe scripts\windows_checks.py

# 3. The full automated test suite
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest
```

Expected: the smoke test ends with `21 passed, 0 failed`; `windows_checks.py` ends with
`ALL CHECKS PASSED` (lines marked `SKIP` or `WARN` are not failures, for example a symlink check is
skipped unless Windows Developer Mode is on); pytest ends with all tests passed and `1 xfailed`
(the xfail is an intentional record of a known limitation). If anything fails, copy the output; see
[Troubleshooting](#troubleshooting).

## Connect it to Claude Desktop

1. Open Claude Desktop, then **Settings -> Developer -> Edit Config**. This opens
   `claude_desktop_config.json` (normally `%APPDATA%\Claude\claude_desktop_config.json`).
2. Add the server below (the same text is in [`mcp.example.json`](mcp.example.json)). If the file
   already has an `"mcpServers"` section, add only the `"where-did-it-go"` entry inside it.
   Replace every placeholder in capitals.
3. Save, **fully quit** Claude Desktop (including the tray icon) and start it again.

```json
{
  "mcpServers": {
    "where-did-it-go": {
      "command": "C:\\PATH\\TO\\where-did-it-go\\.venv\\Scripts\\python.exe",
      "args": ["C:\\PATH\\TO\\where-did-it-go\\server.py"],
      "env": {
        "WDIG_ALLOWED_ROOTS": "C:\\Users\\YOUR_NAME\\Documents;C:\\Users\\YOUR_NAME\\Downloads"
      }
    }
  }
}
```

* **Backslashes must be doubled** (`\\`) in JSON. Use the full path to the environment's `python.exe`.
* `WDIG_ALLOWED_ROOTS` is a **hard allowlist**: the server will refuse to index anything outside the
  listed folders, even if an assistant (or a document it read) asks. Separate several folders with `;`.
  It is optional but strongly recommended. For the demo, add the demo folder to it.
* Keep Claude Desktop's per-tool approval prompts on, at least for `index_directory` and
  `remove_from_index`. See [SECURITY.md](SECURITY.md) for why this matters.

Other MCP clients: configure a **stdio** server whose command is the venv `python.exe` and whose
argument is the full path to `server.py`, with the same `env`. (`python.exe -m where_did_it_go`
with the project folder as the working directory also works.) Use your client's own documentation for
where that setting lives; I have only verified the Claude Desktop instructions above against its
documentation.

Server logs (stderr) are written by Claude Desktop to `%APPDATA%\Claude\logs\mcp-server-where-did-it-go.log`.
They contain counts and error types only, never file contents or search text.

## Try the demo

```powershell
.\.venv\Scripts\python.exe demo\generate_demo.py C:\PATH\TO\demo_files
```

This creates 43 synthetic files (vague names such as `final_v2.docx`, `notes_03.pdf`,
`data_backup.xlsx`, `document_new.txt`; file dates are set relative to today). Add that folder to
`WDIG_ALLOWED_ROOTS`, restart the client, and say **"Index C:\PATH\TO\demo_files"**. Then ask:

| Ask | You get | Why |
|---|---|---|
| Find the Excel file containing the price comparison I downloaded recently | `data_backup.xlsx` only | Contents say "Price Comparison"; an older phone price sheet is excluded by date |
| Find the PDF where I read about dependency injection | `notes_03.pdf` | Found by its text; the name says nothing |
| Find the document where I described the services, repositories and controllers | `document_new.txt` | Found by its text |
| Find the latest version of my project requirements | `final_v2.docx`, then `final_v1.docx` | Both match; the newest is listed first |
| Find the Excel files I modified last month | `budget_2.xlsx` | Type and date filters only |
| python decorators | `notes_07.pdf` | "python" here is a topic, not a `.py` filter |
| Find the C# file about low stock | `Program.cs` | |
| Find my wifi password | nothing | `passwords.txt` is deliberately never indexed |
| calendar | 6 files that mention the word: `app.py`, `event_store.py`, `settings.json`, `design.md`, `final_v1.docx`, `final_v2.docx` | See the limit below |

**What the demo also shows honestly.** The calendar project has three more related files that
never use the word "calendar" (`todo_old.txt`, `test_events.py`, `meeting_notes_nov.md`); keyword
search does **not** find them, because project discovery is not built yet. Likewise, *"the document
where I explained how my project is structured"* fails (it ranks the requirements documents), since
`document_new.txt` describes the idea in different words. These two cases are what semantic search is
for, and both are recorded in the test suite so this README cannot overstate the product. Dates mean
"last modified": Windows does not record when a file was downloaded.

## The seven tools

| Tool | What it does | Notes |
|---|---|---|
| `index_directory(path, dry_run=false)` | Adds a folder to the index or refreshes it | Absolute path only. Incremental. `dry_run` previews. If `complete` is `false`, call again (time budget) or fix folder permissions (`incomplete_reasons`); an incomplete scan never removes index entries. Changes the index, so clients should ask the user. |
| `search_files(query, file_types?, modified_after?, modified_before?, limit=10)` | Natural-language search over names, folder names and contents | Detects "excel/pdf/word document" and "recently / last month / 2 weeks ago". Returns `interpreted_as`, snippets, `match_strength`, explanations. Forced filters are never relaxed; inferred ones are, with a note. |
| `find_recent_files(days=14, file_types?, limit=20, directory?)` | Newest files first | For when there is no content clue |
| `get_file_content(path, offset=0, max_chars=8000)` | Paged text of one indexed file | Served from the index; flags `index_is_stale`. Secrets are **not** masked here. |
| `get_file_details(path)` | Size, modified time, staleness, extraction status, hash | States which dates it cannot know |
| `get_index_status()` | Indexed folders, counts, extraction problems | |
| `remove_from_index(path?, clear_all=false)` | Removes one folder from the index, or clears it | Only the index changes. Never deletes your files. |

Failures are returned as MCP tool errors (`isError: true`) whose text carries a stable code:
`[INVALID_INPUT]` (fix the arguments), `[NOT_FOUND]` (folder or file missing or not indexed) or
`[FORBIDDEN]` (refused by a safety rule). Numeric limits (`limit`, `days`, `offset`, `max_chars`)
are published in each tool's input schema and out-of-range values are rejected. The tools carry read-only / destructive
hints so a client can apply approval policy. `scan_directory`, `index_files` and `reindex_changed_files`
from the original proposal were merged into `index_directory`: one idempotent call is easier for an
assistant than three that must be sequenced. `find_similar_files`, `find_project_files` and
`compare_documents` are not built yet.

## How search works

1. **Query parsing**: "Excel" becomes a `.xlsx` filter; "recently", "last month", "2 weeks ago"
   become a date range; filler words are dropped. Words that are also topics ("python", "json") only
   act as file types when followed by "file/script/code". The interpretation is returned so the
   assistant can tell you what it understood.
2. **Candidates**: SQLite FTS5 with Porter stemming and BM25 (names weigh most, contents next, folder
   names least).
3. **Evidence and tiers**: for every candidate the server checks which terms really occur in the name,
   folder names and contents (using the index's own tokenizer) and how often. Results are grouped
   `strong` (every term found) > `partial` > `folder_only`. Folder-name-only matches are hidden when
   better results exist, and the response says how many were hidden.
4. **Relaxing**: if filters inferred from your wording find nothing, the date filter, then the
   type filter, is dropped and a note says so. Filters you pass explicitly are never relaxed.
5. **Output**: short redacted snippet, matched-term counts, an explanation, and `relative_score`
   (1.0 = best of *this* query; not a probability).

Incremental indexing compares size and modified time; a touched-but-identical file is detected by
SHA-256 and not re-read. Deleted files are dropped only after a **complete** scan: if a folder could not be read, or the time budget ran out, the scan is reported `complete: false` and nothing is removed from the index.

## What gets indexed

`.txt .md .pdf .docx .xlsx .csv .py .cs .json`, up to 25 MB each. Skipped and counted in the summary:
other types, oversized files, symlinks/junctions, online-only OneDrive placeholders, Office lock files
(`~$...`), credential-looking file names (`passwords.txt`, `secrets.json`, `id_rsa`...), and folders
`.git`, `node_modules`, `__pycache__`, `.venv`, `.ssh`, `.aws`, `AppData` and similar. Whole drives,
system folders and credential/AppData folders cannot be registered at all.

## Configuration (environment variables)

| Variable | Default | Meaning |
|---|---|---|
| `WDIG_ALLOWED_ROOTS` | unset | Hard allowlist for `index_directory`, separated by `;` on Windows |
| `WDIG_DB` | `%USERPROFILE%\.where_did_it_go\index.db` | Index location |
| `WDIG_MAX_FILE_MB` | `25` | Skip larger files |
| `WDIG_MAX_CHARS` | `400000` | Max extracted characters per file |
| `WDIG_MAX_EXTRACT_SECONDS` | `20` | Extraction time budget per file |
| `WDIG_CALL_BUDGET_SECONDS` | `45` | One `index_directory` call stops after this long and reports `complete: false` |
| `WDIG_EXCLUDE_EXT` | unset | Extra extensions never indexed, e.g. `.json,.csv` |
| `WDIG_INDEX_SENSITIVE_NAMES` | `0` | `1` = also index files with credential-like names |

## Troubleshooting

| Symptom | What to do |
|---|---|
| Server does not appear in Claude Desktop | Check the JSON (doubled backslashes, commas), use the full `.venv\Scripts\python.exe` path, fully quit and restart Claude, then read `%APPDATA%\Claude\logs\mcp.log` and `mcp-server-where-did-it-go.log`. |
| Start-up error "does not support FTS5" | Install the official Python from python.org (3.10+). |
| `ModuleNotFoundError: mcp` (or pypdf, docx, openpyxl) | The client is using a different Python. Point `command` at `.venv\Scripts\python.exe` and re-run the `pip install -r requirements.txt` step with that same file. |
| `index_directory` says "outside the server's configured allowlist" | Add the folder to `WDIG_ALLOWED_ROOTS` in the client config and restart the client. |
| Indexing says "absolute path" | Give the full path, e.g. `C:\Users\me\Documents`. |
| Searches find nothing | Ask for `get_index_status`. Nothing is indexed until you choose a folder. Matching is by words, not meaning: try words the document itself would use. |
| OneDrive files missing | `skipped_cloud_only_placeholders` counts online-only files. Right-click the folder, "Always keep on this device", then index again. |
| A PDF has no text | It is probably a scan. OCR is not supported; the file is reported as `empty` with a note. |
| `complete: false` with `incomplete_reasons: unreadable_folders_or_entries` | Some folders, entries or files could not be read (see `errors`), e.g. a file locked after it was discovered. Fix the permissions and run it again; meanwhile nothing was removed from the index. |
| Big folder, client times out | Call `index_directory` again with the same path; it continues where it stopped (`complete: false` tells you). |
| "database is locked" | Another program has the index open. Close it, or delete the index file (it can always be rebuilt). |
| "incompatible schema version" | Delete the index file named in the message and index again. |
| Reset everything | Ask for `remove_from_index` with `clear_all`, or delete `%USERPROFILE%\.where_did_it_go`. Your files are never touched. |

## Project layout

```
where-did-it-go/
├── server.py                   launcher: python server.py
├── pyproject.toml              packaging, dependencies, pytest settings
├── mcp.example.json            client config to copy into claude_desktop_config.json
├── .gitignore                  keeps .venv, caches, IDE files and the index out of git
├── requirements.txt            runtime dependencies
├── requirements-dev.txt        + pytest
├── README.md  SECURITY.md
├── where_did_it_go/
│   ├── __main__.py             python -m where_did_it_go
│   ├── server.py               builds the MCP server (STDIO)
│   ├── config.py               limits, environment variables
│   ├── tools/                  thin MCP layer: validate input, call services, flag errors
│   │   ├── search_tools.py  indexing_tools.py  document_tools.py  common.py
│   ├── services/               business logic
│   │   ├── indexing_service.py  extraction_service.py  search_service.py
│   │   ├── document_service.py  errors.py
│   ├── database/               db.py (connections, schema check), schema.sql
│   └── models/                 file.py (FileRecord, redaction, snippets), search_result.py
├── demo/generate_demo.py       builds the 43-file demo folder
├── scripts/smoke_test.py       end-to-end check of the real server
├── scripts/windows_checks.py   Windows-only checks
└── tests/                      core, demo, redaction, security, tool contract, MCP end-to-end
```

## Limitations and not yet implemented

* **Keyword search only.** A document that describes an idea in other words is missed. Not built:
  semantic search (planned: local `sentence-transformers` embeddings + hybrid ranking),
  `find_similar_files`, `find_project_files`, `compare_documents`, search explanations beyond term evidence.
* **Dates are last-modified times.** Download dates are not recorded. Month names ("in March") in a
  question are not parsed as dates; use `modified_after` / `modified_before`.
* **English query handling.** Stop-words and date phrases are English. Other languages (for example
  Hebrew) are indexed and searched as words, with no stemming and no date phrases. Legacy "ANSI" text
  files are decoded with your system code page (cp1255 on a Hebrew Windows).
* **No OCR**, no legacy `.doc` / `.xls` / `.ppt`, no images. Spreadsheet formulas are not evaluated
  (cached values are used; hidden sheets are indexed). Word text boxes, headers and comments are not
  extracted.
* **Parsers run in-process** with size, time and zip-bomb limits; they are not sandboxed.
* **Secret masking is a heuristic**: it masks labelled secrets and common key shapes in snippets, not
  unlabelled ones, and not in `get_file_content`.
* The index is **not encrypted**; it holds the full extracted text of what you index.
* The index is always a file on disk; in-memory databases (`:memory:`) are refused.
* Nested or overlapping folder registrations are allowed; removing a subfolder of a registered folder
  is undone by re-indexing the parent (the response warns).
* Very long paths (over 260 characters) depend on Windows long-path support.

## Verification status

| Claim | Status |
|---|---|
| Unit, functional, demo, redaction, security and end-to-end MCP tests, plus `smoke_test.py` | **Run and passing on Linux** under Python 3.10, 3.11, 3.12 and 3.13 (173 passed, 1 expected xfail; smoke test 21/21). |
| Protections are really enforced | **Mutation-checked on Linux**: 16 deliberate breakages of the protections were each caught by a test. |
| Install from scratch with these instructions | **Run on Linux** in a fresh virtual environment. The commands are the Windows equivalents. |
| Windows 11 startup, junction/reparse-point handling, OneDrive placeholder skipping, locked files, long paths, ACLs, client connection | **Not run on Windows.** The logic is unit-tested with simulated Windows file attributes, and `scripts\windows_checks.py` and `scripts\smoke_test.py` are provided to verify it on your machine. |
| Claude Desktop instructions | Checked against the official MCP documentation; not executed here. |
