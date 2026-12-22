"""Directory registration and incremental indexing.

Change detection: a file is re-read only when its size or modified time differs from the index.
If it was touched but its SHA-256 is unchanged, only the timestamp is updated.
This service only ever READS user files; it never writes to them.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import stat as stat_mod
import threading
import time
from pathlib import Path
from typing import Iterator

from where_did_it_go import config
from where_did_it_go.database.db import Database, under_directory
from where_did_it_go.models.file import UNTRUSTED_NOTICE, iso_local
from where_did_it_go.services.errors import ErrorCode, IndexingError
from where_did_it_go.services.extraction_service import extract_text

# Windows file attribute / reparse-tag constants (winnt.h).
FILE_ATTRIBUTE_OFFLINE = 0x1000
FILE_ATTRIBUTE_REPARSE_POINT = 0x400
FILE_ATTRIBUTE_RECALL_ON_OPEN = 0x40000
FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS = 0x400000
REPARSE_TAG_NAME_SURROGATE = 0x20000000   # set for symlinks, junctions and other redirecting tags
CLOUD_PLACEHOLDER_ATTRS = (FILE_ATTRIBUTE_OFFLINE | FILE_ATTRIBUTE_RECALL_ON_OPEN
                           | FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS)

SENSITIVE_NAME = re.compile(config.SENSITIVE_NAME_REGEX)
TEMP_NAME_PREFIXES = ("~$", ".~lock.")   # Office / LibreOffice lock files
log = logging.getLogger("wdig.indexing")  # counts only: never file names, contents or snippets


def classify_entry(st, is_symlink: bool, is_dir: bool) -> str | None:
    """Return why an entry must be skipped ('link' or 'cloud'), or None to keep it.

    link:  a symlink, or a Windows reparse point whose tag redirects elsewhere (junction,
           symlink, ...). Following these could leave the approved folder.
    cloud: a OneDrive-style placeholder that is not stored locally. Reading it would make the
           cloud client download it, so it is skipped and counted (files only, not folders).
    Other reparse points (for example deduplicated or cloud-synced files that ARE local) are
    ordinary files and are kept.
    """
    if is_symlink:
        return "link"
    attrs = getattr(st, "st_file_attributes", 0)
    if attrs & FILE_ATTRIBUTE_REPARSE_POINT:
        tag = getattr(st, "st_reparse_tag", None)
        if tag is None or tag & REPARSE_TAG_NAME_SURROGATE:
            return "link"
    if not is_dir and attrs & CLOUD_PLACEHOLDER_ATTRS:
        return "cloud"
    return None


def normalize_dir(path: str) -> Path:
    raw = (path or "").strip().strip('"').strip("'")
    if not raw:
        raise IndexingError("A folder path is required.")
    p = Path(raw).expanduser()
    if not p.is_absolute():
        raise IndexingError("Please give an absolute folder path (for example C:\\Users\\me\\Documents).")
    try:
        p = p.resolve(strict=True)
    except (OSError, RuntimeError):
        raise IndexingError(f"Directory does not exist or is not accessible: {raw}",
                            ErrorCode.NOT_FOUND) from None
    if not p.is_dir():
        raise IndexingError(f"Not a directory: {raw}", ErrorCode.NOT_FOUND)
    return p


def check_root_allowed(p: Path) -> None:
    if p == Path(p.anchor):
        raise IndexingError("Refusing to index a whole drive. Choose a specific folder.",
                            ErrorCode.FORBIDDEN)
    if any(part.lower() in config.ROOT_BLOCKED_PARTS for part in p.parts):
        raise IndexingError("Credential and application-data folders (.ssh, .aws, AppData, ...) "
                            "cannot be indexed.", ErrorCode.FORBIDDEN)
    for blocked in config.blocked_root_prefixes():
        try:
            p.relative_to(blocked.resolve())
        except (ValueError, OSError):
            continue
        raise IndexingError(f"System directory cannot be indexed: {p}", ErrorCode.FORBIDDEN)
    allow = config.allowed_roots()
    if allow:
        for a in allow:
            try:
                p.relative_to(Path(a).expanduser().resolve())
                return
            except (ValueError, OSError):
                continue
        raise IndexingError("This folder is outside the server's configured allowlist "
                            "(WDIG_ALLOWED_ROOTS).", ErrorCode.FORBIDDEN)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _folders_for(fpath: Path, root: Path) -> str:
    """Directory of the file relative to the approved root ('' for the root itself)."""
    rel = os.path.relpath(fpath.parent, root)
    return "" if rel == "." else rel


class IndexingService:
    def __init__(self, db: Database):
        self.db = db
        self._lock = threading.Lock()   # tool calls may arrive on different threads

    # ---------------------------------------------------------------- walking
    def _walk(self, root: Path, stats: dict) -> Iterator[tuple[Path, os.stat_result]]:
        """Yield supported files under root. Never follows symlinks or redirecting reparse points."""
        stack = [root]
        while stack:
            current = stack.pop()
            try:
                entries = sorted(os.scandir(current), key=lambda e: e.name)
            except OSError as exc:
                stats["errors"].append(f"{current}: {exc.strerror or exc}")
                stats["walk_failures"] += 1   # everything below this folder went unseen
                continue
            for entry in entries:
                try:
                    st = entry.stat(follow_symlinks=False)
                    is_dir = stat_mod.S_ISDIR(st.st_mode)
                    skip = classify_entry(st, entry.is_symlink(), is_dir)
                    if skip == "link":
                        stats["links"] += 1
                        continue
                    if is_dir:
                        if entry.name.lower() in config.EXCLUDED_DIR_NAMES:
                            stats["excluded_dirs"] += 1
                        else:
                            stack.append(Path(entry.path))
                        continue
                    if not stat_mod.S_ISREG(st.st_mode):
                        continue
                except OSError as exc:
                    stats["errors"].append(f"{entry.path}: {exc.strerror or exc}")
                    stats["walk_failures"] += 1   # this entry could not even be examined
                    continue
                ext = Path(entry.name).suffix.lower()
                if ext not in config.SUPPORTED_EXTENSIONS or ext in config.EXCLUDED_EXTENSIONS:
                    stats["unsupported"] += 1
                elif entry.name.startswith(TEMP_NAME_PREFIXES):
                    stats["temp"] += 1
                elif skip == "cloud":
                    stats["cloud"] += 1
                elif st.st_size > config.MAX_FILE_SIZE_BYTES:
                    stats["too_large"] += 1
                elif (not config.index_sensitive_names()
                      and SENSITIVE_NAME.search(Path(entry.name).stem.lower())):
                    stats["sensitive_name"] += 1
                else:
                    yield Path(entry.path), st

    # ------------------------------------------------------------------ main
    def index_directory(self, path: str, dry_run: bool = False) -> dict:
        root = normalize_dir(path)
        check_root_allowed(root)
        with self._lock:
            return self._index(root, dry_run)

    def _index(self, root: Path, dry_run: bool) -> dict:
        root_s = str(root)
        stats = {"errors": [], "links": 0, "unsupported": 0, "too_large": 0, "sensitive_name": 0,
                 "cloud": 0, "temp": 0, "excluded_dirs": 0, "walk_failures": 0}
        counts = {"new": 0, "updated": 0, "unchanged": 0, "touched_only": 0, "deleted": 0,
                  "unreadable": 0}
        started = time.monotonic()
        deadline = started + config.CALL_BUDGET_SECONDS
        budget_hit = False

        with self.db.session() as conn:
            clause, params = under_directory("path", root_s)
            existing = {r["path"]: r for r in conn.execute(
                "SELECT id, path, size, modified_at, content_hash FROM files WHERE " + clause, params)}
            if not dry_run:
                conn.execute("INSERT OR IGNORE INTO roots(path, added_at) VALUES (?, ?)",
                             (root_s, time.time()))
                conn.commit()   # approve the folder before the (possibly long) scan

            seen: set[str] = set()
            since_commit = 0
            for fpath, st in self._walk(root, stats):
                fp = str(fpath)
                seen.add(fp)
                prev = existing.get(fp)
                if (prev is not None and prev["size"] == st.st_size
                        and abs(prev["modified_at"] - st.st_mtime) < 1e-3):
                    counts["unchanged"] += 1
                    continue
                if dry_run:
                    counts["new" if prev is None else "updated"] += 1
                    continue
                if time.monotonic() > deadline:
                    budget_hit = True
                    seen.discard(fp)
                    break
                try:
                    digest = sha256_file(fpath)
                    if prev is not None and prev["content_hash"] == digest:
                        conn.execute("UPDATE files SET modified_at=?, size=? WHERE id=?",
                                     (st.st_mtime, st.st_size, prev["id"]))
                        counts["touched_only"] += 1
                        continue
                    result = extract_text(fpath)
                except OSError as exc:   # locked by another program, vanished, no permission
                    stats["errors"].append(f"{fp}: {exc.strerror or exc}")
                    counts["unreadable"] += 1
                    stats["walk_failures"] += 1   # a discovered file could not be read: scan is partial
                    continue
                if result.status == "error":
                    counts["unreadable"] += 1
                self._upsert(conn, fpath, root, st, digest, result,
                             prev["id"] if prev is not None else None)
                counts["new" if prev is None else "updated"] += 1
                since_commit += 1
                if since_commit >= config.COMMIT_EVERY_FILES:
                    conn.commit()
                    since_commit = 0

            # A scan is complete only if every folder was read and the time budget was not hit.
            # Only a complete scan can tell which files are really gone: a file that was merely
            # unreadable or unseen must never be dropped from the index.
            incomplete_reasons = []
            if budget_hit:
                incomplete_reasons.append("time_budget")
            if stats["walk_failures"]:
                incomplete_reasons.append("unreadable_folders_or_entries")
            complete = not incomplete_reasons
            if complete:
                gone = [p for p in existing if p not in seen]
                counts["deleted"] = len(gone)
                if gone and not dry_run:
                    for p in gone:
                        self._delete(conn, existing[p]["id"])

        out = {
            "directory": root_s,
            "dry_run": dry_run,
            "complete": complete,
            "incomplete_reasons": incomplete_reasons,
            "files_found_supported": len(seen),
            **counts,
            "skipped_unsupported_type": stats["unsupported"],
            "skipped_too_large": stats["too_large"],
            "skipped_sensitive_filename": stats["sensitive_name"],
            "skipped_links_or_reparse_points": stats["links"],
            "skipped_cloud_only_placeholders": stats["cloud"],
            "skipped_office_lock_files": stats["temp"],
            "skipped_excluded_folders": stats["excluded_dirs"],
            "errors": stats["errors"][:20],
            "error_count": len(stats["errors"]),
            "seconds": round(time.monotonic() - started, 2),
        }
        if budget_hit:
            out["next_step"] = ("Time budget reached before the folder was finished. Call "
                                "index_directory again with the same path to continue.")
        if stats["walk_failures"]:
            out["incomplete_note"] = ("Some folders or entries could not be read, so this scan is "
                                      "incomplete and NOTHING was removed from the index. Fix the "
                                      "permissions (see errors) and run it again.")
        if stats["cloud"]:
            out["cloud_note"] = ("Some files are online-only (OneDrive Files On-Demand) and were "
                                 "skipped so nothing is downloaded. Mark them 'Always keep on this "
                                 "device' to index them.")
        if out["errors"]:
            out["untrusted_content_notice"] = UNTRUSTED_NOTICE
        log.info("index_directory finished: dry_run=%s complete=%s counts=%s", dry_run, complete, counts)
        return out

    # --------------------------------------------------------------- helpers
    @staticmethod
    def _upsert(conn, fpath: Path, root: Path, st, digest: str, result, file_id) -> None:
        now = time.time()
        if file_id is None:
            cur = conn.execute(
                "INSERT INTO files(name, path, extension, size, modified_at, content_hash,"
                " indexed_at, extract_status, extract_note) VALUES (?,?,?,?,?,?,?,?,?)",
                (fpath.name, str(fpath), fpath.suffix.lower(), st.st_size, st.st_mtime, digest,
                 now, result.status, result.note),
            )
            file_id = cur.lastrowid
        else:
            conn.execute(
                "UPDATE files SET size=?, modified_at=?, content_hash=?, indexed_at=?,"
                " extract_status=?, extract_note=? WHERE id=?",
                (st.st_size, st.st_mtime, digest, now, result.status, result.note, file_id),
            )
            conn.execute("DELETE FROM files_fts WHERE rowid = ?", (file_id,))
        conn.execute("INSERT INTO files_fts(rowid, name, folders, content) VALUES (?,?,?,?)",
                     (file_id, fpath.name, _folders_for(fpath, root), result.text))

    @staticmethod
    def _delete(conn, file_id: int) -> None:
        conn.execute("DELETE FROM files_fts WHERE rowid = ?", (file_id,))
        conn.execute("DELETE FROM files WHERE id = ?", (file_id,))

    # ------------------------------------------------------------- management
    def remove_directory(self, path: str) -> dict:
        raw = (path or "").strip().strip('"').strip("'")
        if not raw:
            raise IndexingError("A folder path is required.")
        try:
            root_s = str(Path(raw).expanduser().resolve())
        except (OSError, RuntimeError):
            root_s = raw
        with self._lock, self.db.session() as conn:
            clause, params = under_directory("path", root_s)
            rows = conn.execute("SELECT id FROM files WHERE " + clause, params).fetchall()
            for r in rows:
                self._delete(conn, r["id"])
            conn.execute("DELETE FROM roots WHERE " + clause, params)
            covering = [r["path"] for r in conn.execute("SELECT path FROM roots")
                        if root_s != r["path"] and root_s.startswith(r["path"].rstrip("\\/") + os.sep)]
        out = {"directory": root_s, "files_removed_from_index": len(rows),
               "note": "Only the index was changed. Your original files were not touched."}
        if covering:
            out["warning"] = (f"This folder is inside the still-registered folder {covering[0]}. "
                              "Indexing that folder again will add these files back.")
        return out

    def clear_index(self) -> dict:
        with self._lock, self.db.session() as conn:
            n = conn.execute("SELECT COUNT(*) FROM files").fetchone()[0]
            conn.execute("DELETE FROM files_fts")
            conn.execute("DELETE FROM files")
            conn.execute("DELETE FROM roots")
        return {"files_removed_from_index": n, "directories_removed": "all",
                "note": "Only the index was cleared. Your original files were not touched."}

    def roots(self) -> list[str]:
        with self.db.session() as conn:
            return [r["path"] for r in conn.execute("SELECT path FROM roots ORDER BY path")]

    def is_path_approved(self, path: Path) -> bool:
        """True if the resolved path lies inside a registered root."""
        try:
            resolved = path.expanduser().resolve()
        except (OSError, RuntimeError):
            return False
        for root in self.roots():
            try:
                resolved.relative_to(Path(root))
                return True
            except ValueError:
                continue
        return False

    def status(self) -> dict:
        with self.db.session() as conn:
            roots = []
            for r in conn.execute("SELECT path FROM roots ORDER BY path").fetchall():
                clause, params = under_directory("path", r["path"])
                n = conn.execute("SELECT COUNT(*) FROM files WHERE " + clause, params).fetchone()[0]
                roots.append({"directory": r["path"], "files_indexed": n})
            total = conn.execute("SELECT COUNT(*) FROM files").fetchone()[0]
            by_type = {r["extension"].lstrip("."): r["n"] for r in conn.execute(
                "SELECT extension, COUNT(*) AS n FROM files GROUP BY extension ORDER BY n DESC")}
            by_status = {r["extract_status"]: r["n"] for r in conn.execute(
                "SELECT extract_status, COUNT(*) AS n FROM files GROUP BY extract_status")}
            last = conn.execute("SELECT MAX(indexed_at) FROM files").fetchone()[0]
        size = self.db.path.stat().st_size if self.db.path.exists() else 0
        out = {
            "indexed_directories": roots,
            "total_files": total,
            "files_by_type": by_type,
            "extraction_status": by_status,
            "last_indexed": iso_local(last) if last else None,
            "database_path": str(self.db.path),
            "database_size_kb": round(size / 1024),
        }
        if not roots:
            out["hint"] = "Nothing is indexed yet. Ask the user which folder to index."
        return out
