from __future__ import annotations

import os
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from where_did_it_go import config as wdig_config
from where_did_it_go.database.db import Database
from where_did_it_go.services.document_service import DocumentService
from where_did_it_go.services.indexing_service import IndexingService
from where_did_it_go.services.search_service import SearchService

# The server refuses to index anything under AppData (or .ssh, .aws, ...). On Windows the normal
# temp folder is C:\Users\<you>\AppData\Local\Temp, so every test that indexes tmp_path would be
# refused. Move pytest's temp folder to <drive>:\wdig-pytest-temp in that case (the smoke test does
# the same with C:\wdig-smoke-temp). pytest empties this folder at the start of each run.
PYTEST_TEMP_NAME = "wdig-pytest-temp"


def pytest_configure(config: pytest.Config) -> None:   # pytest requires the name `config`
    if config.option.basetemp:            # the user chose --basetemp explicitly: respect it
        return
    system_temp = Path(tempfile.gettempdir()).resolve()
    if any(part.lower() in wdig_config.ROOT_BLOCKED_PARTS for part in system_temp.parts):
        config.option.basetemp = str(Path(system_temp.anchor) / PYTEST_TEMP_NAME)


@pytest.fixture
def env(tmp_path, monkeypatch):
    """An approved folder, a sibling folder that must stay out of reach, and fresh services."""
    for var in ("WDIG_ALLOWED_ROOTS", "WDIG_INDEX_SENSITIVE_NAMES"):
        monkeypatch.delenv(var, raising=False)
    approved = tmp_path / "approved"
    outside = tmp_path / "outside"
    (approved / "sub").mkdir(parents=True)
    outside.mkdir()
    (approved / "notes.txt").write_text("Quarterly budget planning for the garden project.\n")
    (approved / "sub" / "plan.md").write_text("# Roadmap\nMigrate the greenhouse irrigation.\n")
    (outside / "secret.txt").write_text("TOPSECRET outside content, never searchable.\n")

    db = Database(tmp_path / "idx" / "index.db")
    indexing = IndexingService(db)
    search = SearchService(db)
    documents = DocumentService(db, indexing)
    return SimpleNamespace(tmp=tmp_path, approved=approved, outside=outside, db=db,
                           indexing=indexing, search=search, documents=documents)


def snapshot(*roots):
    """(size, mtime_ns, bytes) for every file and a marker for every dir under the roots."""
    state = {}
    for root in roots:
        for dirpath, dirnames, filenames in os.walk(root):
            for d in dirnames:
                state[os.path.join(dirpath, d)] = "dir"
            for f in filenames:
                p = os.path.join(dirpath, f)
                st = os.lstat(p)
                data = b"" if os.path.islink(p) else open(p, "rb").read()
                state[p] = (st.st_size, st.st_mtime_ns, data)
    return state
