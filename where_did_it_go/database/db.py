"""SQLite connection management and the one SQL helper shared by several services."""
from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

SCHEMA_PATH = Path(__file__).with_name("schema.sql")
SCHEMA_VERSION = 1  # must equal `PRAGMA user_version` set at the end of schema.sql


def under_directory(column: str, directory: str) -> tuple[str, list]:
    """SQL fragment matching `directory` itself or anything beneath it.

    Case-sensitive and free of LIKE wildcards. (An earlier LIKE-based version treated /data/A
    and /data/a as the same folder, so re-indexing one deleted index entries of the other.)
    `column` must be a fixed column name, never user input.
    """
    if column not in ("path", "f.path"):
        raise ValueError("unexpected column")
    prefix = directory.rstrip("\\/") + os.sep
    return f"({column} = ? OR substr({column}, 1, ?) = ?)", [directory, len(prefix), prefix]


class Database:
    def __init__(self, path: Path | str):
        # Every operation opens its own connection, and each connection to ":memory:" would be a
        # separate empty database (no tables, no shared data). In-memory databases are therefore
        # not supported; refuse them explicitly instead of failing later or creating a stray file.
        text = str(path)
        if text == ":memory:" or text.startswith("file:") or "mode=memory" in text:
            raise ValueError("In-memory databases are not supported: the index must be a file on disk "
                             "(set WDIG_DB to a file path, or leave it unset).")
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()
        self._restrict_permissions()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), timeout=30)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        conn = self._connect()
        try:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, SCHEMA_VERSION):
                raise RuntimeError(
                    f"The index at {self.path} has schema version {version}, but this program "
                    f"expects {SCHEMA_VERSION}. Delete the file (it only holds a rebuildable "
                    f"index) and run index_directory again."
                )
            # WAL lets searches keep working while a long index run writes.
            conn.execute("PRAGMA journal_mode = WAL")
            try:
                conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
            except sqlite3.OperationalError as exc:
                raise RuntimeError(
                    "This Python's SQLite build does not support FTS5 (" + str(exc) + "). "
                    "Install the official python.org build of Python 3.10 or newer."
                ) from exc
        finally:
            conn.close()

    def _restrict_permissions(self) -> None:
        """The index holds the full extracted text, so keep it private to the current user.
        Best effort on POSIX; on Windows the per-user profile ACLs apply (see SECURITY.md)."""
        if os.name != "nt":
            try:
                os.chmod(self.path, 0o600)
            except OSError:
                pass

    @contextmanager
    def session(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
