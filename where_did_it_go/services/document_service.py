"""Reading content and details of an already-indexed file.

Content is served from the index (what search saw), not by re-parsing the file, so a read never
runs a document parser on a file again and never touches the file beyond a stat() call.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from where_did_it_go import config
from where_did_it_go.database.db import Database
from where_did_it_go.models.file import (UNTRUSTED_NOTICE, FileRecord, human_age, human_size,
                                         iso_local)
from where_did_it_go.services.errors import ErrorCode, ServiceError
from where_did_it_go.services.indexing_service import IndexingService
from where_did_it_go.services.search_service import DATE_NOTE

# One message for every refusal (outside the folders, never indexed, deleted), so a caller cannot
# probe which files exist outside the approved folders.
NOT_AVAILABLE = ("File is not available. Only files that were indexed from a folder the user "
                 "approved can be read. If the file is new, run index_directory first.")


class DocumentService:
    def __init__(self, db: Database, indexing: IndexingService):
        self.db = db
        self.indexing = indexing

    def _lookup(self, path: str) -> tuple[Path, FileRecord]:
        """Resolve `..` and symlinks first, then require BOTH an approved root and an index entry.
        Files the scanner skipped (credential folders, sensitive names, unsupported types) are
        therefore unreadable even though they sit inside an approved folder."""
        try:
            resolved = Path((path or "").strip().strip('"')).expanduser().resolve(strict=True)
        except (OSError, RuntimeError, ValueError):
            raise ServiceError(NOT_AVAILABLE, ErrorCode.NOT_FOUND) from None
        if not self.indexing.is_path_approved(resolved) or not resolved.is_file():
            raise ServiceError(NOT_AVAILABLE, ErrorCode.NOT_FOUND)
        with self.db.session() as conn:
            row = conn.execute("SELECT * FROM files WHERE path = ?", (str(resolved),)).fetchone()
        if row is None:
            raise ServiceError(NOT_AVAILABLE, ErrorCode.NOT_FOUND)
        return resolved, FileRecord.from_row(row)

    def get_content(self, path: str, offset: int = 0,
                    max_chars: int = config.DEFAULT_CONTENT_CHARS) -> dict:
        p, rec = self._lookup(path)
        max_chars = max(100, min(int(max_chars), config.MAX_CONTENT_CHARS))
        offset = max(0, int(offset))
        with self.db.session() as conn:
            row = conn.execute("SELECT content FROM files_fts WHERE rowid = ?", (rec.id,)).fetchone()
        text = row["content"] if row else ""
        chunk = text[offset: offset + max_chars]
        st = p.stat()
        out = {
            "path": str(p), "name": rec.name,
            "total_chars": len(text), "offset": offset, "returned_chars": len(chunk),
            "has_more": offset + len(chunk) < len(text),
            "extraction": rec.extract_status + (f": {rec.extract_note}" if rec.extract_note else ""),
            "untrusted_content_notice": UNTRUSTED_NOTICE,
            "content": chunk,
        }
        if self._is_stale(rec, st):
            out["index_is_stale"] = True
            out["stale_note"] = "The file changed after it was indexed. Run index_directory to refresh."
        return out

    def get_details(self, path: str, now: datetime | None = None) -> dict:
        p, rec = self._lookup(path)
        st = p.stat()
        now_ts = (now or datetime.now()).timestamp()
        out = {
            "name": rec.name, "path": str(p), "type": rec.extension.lstrip("."),
            "size": human_size(st.st_size),
            "modified_at": iso_local(st.st_mtime), "modified": human_age(st.st_mtime, now_ts),
            "indexed_at": iso_local(rec.indexed_at),
            "extraction": rec.extract_status + (f": {rec.extract_note}" if rec.extract_note else ""),
            "index_is_stale": self._is_stale(rec, st),
            "content_sha256": rec.content_hash,
            "date_notes": [DATE_NOTE],
            "untrusted_content_notice": UNTRUSTED_NOTICE,
        }
        birth = getattr(st, "st_birthtime", None)
        if birth is not None:   # macOS / Windows (Python 3.12+)
            out["created_at_filesystem"] = iso_local(birth)
            out["date_notes"].append("created_at_filesystem is when this copy was created on this "
                                     "disk; copying or extracting a file resets it.")
        return out

    @staticmethod
    def _is_stale(rec: FileRecord, st) -> bool:
        return rec.size != st.st_size or abs(rec.modified_at - st.st_mtime) > 1e-3
