"""Natural-language query parsing and ranked search over the FTS5 index.

Ranking: SQLite FTS5 BM25 (file name weighs most, contents next, folder names least) picks the
candidates; they are then grouped into tiers by how much evidence was actually found
(strong > partial > folder_only), so a folder name can never outrank a real content match.
Evidence is computed with the index's own tokenizer (Porter stemming), so what is reported
always agrees with what matched.

Dates are always the file's LAST-MODIFIED time: the filesystem does not record when a file was
downloaded, and every response that uses a date filter says so.
"""
from __future__ import annotations

import logging
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from where_did_it_go import config
from where_did_it_go.database.db import Database, under_directory
from where_did_it_go.models.file import UNTRUSTED_NOTICE, FileRecord, human_age, snippet_around
from where_did_it_go.models.search_result import TIER, SearchResult

log = logging.getLogger("wdig.search")

DATE_NOTE = ("Dates are file last-modified times. A file's download or original creation "
             "date is not recorded by the filesystem and cannot be determined reliably.")

# Words that always mean a file type.
TYPE_WORDS = {
    "excel": ".xlsx", "spreadsheet": ".xlsx", "spreadsheets": ".xlsx", "xlsx": ".xlsx",
    "docx": ".docx", "pdf": ".pdf", "pdfs": ".pdf", "csv": ".csv", "txt": ".txt",
}
# Words that are also topics ("python decorators"): a file type only when followed by a file noun.
TOPIC_TYPE_WORDS = {"python": ".py", "json": ".json", "markdown": ".md", "csharp": ".cs", "c#": ".cs"}
FILE_NOUNS = {"file", "files", "script", "scripts", "source", "code", "document", "documents"}
# Accepted in the explicit `file_types` parameter.
TYPE_ALIASES = {**TYPE_WORDS, **TOPIC_TYPE_WORDS, "word": ".docx", "text": ".txt", "py": ".py",
                "md": ".md", "cs": ".cs"}

EXT_REGEX = re.compile(r"\.(xlsx|docx|pdf|csv|txt|md|py|cs|json)\b", re.I)
WORD_DOC_REGEX = re.compile(r"\bword\s+(?:doc|docs|document|documents|file|files)\b", re.I)

STOPWORDS = set("""
a an the and or of in on at to for with from by about into over as is are was were be been
i me my mine we our you your it its this that these those which where what who whom how when
find show give get look looking search locate need want please can could would
file files document documents doc docs folder folders
containing contains contain contained has have had mention mentions mentioned mentioning
related relating regarding named called titled
downloaded download downloading saved save created modified edited worked wrote written write read
described explained describing explaining
last past recent recently lately ago week weeks month months day days year years yesterday today
few couple several this latest newest newer older version versions current most
one some any all there here
""".split())

NUMBER_WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
                "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "twelve": 12}
UNIT_DAYS = {"day": 1, "week": 7, "month": 30, "year": 365}

# Private-use characters mark highlighted hits; they cannot occur in normal text.
HIT_OPEN, HIT_CLOSE = "", ""
EVIDENCE_COLUMNS = ("name", "folders", "content")


@dataclass
class ParsedQuery:
    original: str
    terms: list[str] = field(default_factory=list)
    extensions: list[str] = field(default_factory=list)
    date_start: float | None = None
    date_end: float | None = None
    date_label: str | None = None
    prefer_latest: bool = False
    truncated: bool = False


# ------------------------------------------------------------------ date parsing
def _day_start(d: datetime) -> datetime:
    return d.replace(hour=0, minute=0, second=0, microsecond=0)


def _days_before(now: datetime, days: float) -> tuple[float, datetime]:
    """(epoch seconds, local datetime) `days` before `now`, never earlier than 1970-01-01.

    Works in seconds instead of `now - timedelta(days=...)`.timestamp(): on Windows that raises
    OSError for any date before 1970, and a huge `days` overflows timedelta on every platform."""
    ts = max(0.0, now.timestamp() - min(float(days), 1e6) * 86400)
    return ts, datetime.fromtimestamp(ts)


def parse_date_range(text: str, now: datetime) -> tuple[float, float, str] | None:
    t = text.lower()
    today = _day_start(now)
    end_now = now.timestamp() + 60

    def fmt(a: datetime, b: datetime) -> str:
        return f"{a:%Y-%m-%d} to {b:%Y-%m-%d}"

    if re.search(r"\byesterday\b", t):
        s = today - timedelta(days=1)
        return s.timestamp(), today.timestamp(), f"yesterday ({s:%Y-%m-%d})"
    if re.search(r"\btoday\b", t):
        return today.timestamp(), end_now, f"today ({today:%Y-%m-%d})"
    if re.search(r"\bthis week\b", t):
        s = today - timedelta(days=today.weekday())
        return s.timestamp(), end_now, f"this week (since {s:%Y-%m-%d})"
    if re.search(r"\blast week\b", t):
        e = today - timedelta(days=today.weekday())
        s = e - timedelta(days=7)
        return s.timestamp(), e.timestamp(), f"last calendar week ({fmt(s, e - timedelta(days=1))})"
    if re.search(r"\bthis month\b", t):
        s = today.replace(day=1)
        return s.timestamp(), end_now, f"this month (since {s:%Y-%m-%d})"
    if re.search(r"\blast month\b", t):
        e = today.replace(day=1)
        s = (e - timedelta(days=1)).replace(day=1)
        return s.timestamp(), e.timestamp(), f"last calendar month ({fmt(s, e - timedelta(days=1))})"
    if re.search(r"\bthis year\b", t):
        s = today.replace(month=1, day=1)
        return s.timestamp(), end_now, f"this year (since {s:%Y-%m-%d})"
    if re.search(r"\blast year\b", t):
        s = today.replace(year=today.year - 1, month=1, day=1)
        e = today.replace(month=1, day=1)
        return s.timestamp(), e.timestamp(), f"last calendar year ({s.year})"

    m = re.search(r"\b(?:past|last)\s+(\d+|[a-z]+)\s+(day|week|month|year)s?\b", t)
    if m:
        n = int(m.group(1)) if m.group(1).isdigit() else NUMBER_WORDS.get(m.group(1))
        if n:
            s_ts, s = _days_before(now, n * UNIT_DAYS[m.group(2)])
            return s_ts, end_now, f"past {n} {m.group(2)}(s) (since {s:%Y-%m-%d})"

    m = re.search(r"\b(?:a\s+)?(few|couple(?:\s+of)?)\s+(day|week|month)s?\s+ago\b", t)
    if m:
        unit = UNIT_DAYS[m.group(2)]
        lo, hi = (2, 3) if m.group(1) == "few" else (2, 2)
        a_ts, a = _days_before(now, unit * hi * 1.8)
        b_ts, b = _days_before(now, unit * lo * 0.9)
        return a_ts, b_ts, f"about {m.group(1)} {m.group(2)}s ago ({fmt(a, b)})"

    m = re.search(r"\b(\d+|[a-z]+)\s+(day|week|month|year)s?\s+ago\b", t)
    if m:
        n = int(m.group(1)) if m.group(1).isdigit() else NUMBER_WORDS.get(m.group(1))
        if n:
            span = n * UNIT_DAYS[m.group(2)]
            slack = max(2.0, span * 0.3)
            a_ts, a = _days_before(now, span + slack)
            b_ts, b = _days_before(now, max(0.0, span - slack))
            return a_ts, b_ts, f"around {n} {m.group(2)}(s) ago ({fmt(a, b)})"

    if re.search(r"\b(recent|recently|lately)\b", t):
        s_ts, s = _days_before(now, 30)
        return s_ts, end_now, f"recently = last 30 days (since {s:%Y-%m-%d})"
    return None


# ----------------------------------------------------------------- query parsing
def parse_query(query: str, now: datetime | None = None) -> ParsedQuery:
    now = now or datetime.now()
    pq = ParsedQuery(original=query, truncated=len(query) > config.MAX_QUERY_CHARS)
    text = query[: config.MAX_QUERY_CHARS]

    exts = [("." + m.group(1).lower()) for m in EXT_REGEX.finditer(text)]
    text = EXT_REGEX.sub(" ", text)
    if WORD_DOC_REGEX.search(text):
        exts.append(".docx")
        text = WORD_DOC_REGEX.sub(" ", text)

    drange = parse_date_range(text, now)
    if drange:
        pq.date_start, pq.date_end, pq.date_label = drange
    if re.search(r"\b(latest|newest|most recent|current)\b", text.lower()):
        pq.prefer_latest = True

    tokens = re.findall(r"\w[\w#]*", text.lower())
    terms: list[str] = []
    for i, tok in enumerate(tokens):
        if tok in TYPE_WORDS:
            exts.append(TYPE_WORDS[tok])
            continue
        if tok in TOPIC_TYPE_WORDS and i + 1 < len(tokens) and tokens[i + 1] in FILE_NOUNS:
            exts.append(TOPIC_TYPE_WORDS[tok])
            continue
        if tok in STOPWORDS or not re.search(r"[^\W_]", tok):
            continue
        if len(tok) < 2 and not tok.isdigit():
            continue
        if tok not in terms:
            terms.append(tok)
    pq.terms = terms[: config.MAX_QUERY_TERMS]
    pq.extensions = list(dict.fromkeys(exts))
    return pq


def normalize_extensions(types: list[str] | None) -> list[str]:
    out = []
    for t in types or []:
        t = t.strip().lower()
        if not t:
            continue
        t = TYPE_ALIASES.get(t, t)
        out.append(t if t.startswith(".") else "." + t)
    return list(dict.fromkeys(out))


@dataclass
class _Evidence:
    content: dict[str, int] = field(default_factory=dict)   # term -> occurrences in contents
    in_name: set[str] = field(default_factory=set)
    in_folders: set[str] = field(default_factory=set)
    snippet_text: str | None = None                          # raw contents around the first hit
    snippet_pos: int = 0


# ----------------------------------------------------------------------- service
class SearchService:
    def __init__(self, db: Database):
        self.db = db

    # ---- public API
    def search(self, query: str, file_types: list[str] | None = None,
               modified_after: float | None = None, modified_before: float | None = None,
               limit: int = config.DEFAULT_SEARCH_LIMIT, now: datetime | None = None) -> dict:
        now = now or datetime.now()
        limit = max(1, min(int(limit), config.MAX_SEARCH_LIMIT))
        pq = parse_query(query, now)
        notes: list[str] = []
        if pq.truncated:
            notes.append(f"The query was longer than {config.MAX_QUERY_CHARS} characters and was cut.")

        explicit_exts = normalize_extensions(file_types)
        ignored = [e for e in explicit_exts if e not in config.SUPPORTED_EXTENSIONS]
        if ignored:
            notes.append("These file types are not indexable: " + ", ".join(ignored)
                         + ". Supported: " + ", ".join(sorted(config.SUPPORTED_EXTENSIONS)) + ".")
        exts = explicit_exts or pq.extensions
        ext_inferred = not explicit_exts and bool(pq.extensions)

        if modified_after is not None or modified_before is not None:
            start, end, label, date_inferred = modified_after, modified_before, "explicit date range", False
        elif pq.date_start is not None:
            start, end, label, date_inferred = pq.date_start, pq.date_end, pq.date_label, True
        else:
            start = end = label = None
            date_inferred = False

        interp: dict = {"search_terms": pq.terms}
        if exts:
            interp["file_types"] = [e.lstrip(".") for e in exts]
        if label:
            interp["date_filter"] = label
        if pq.prefer_latest:
            interp["prefer_latest_version"] = True

        # Filters inferred from the wording are dropped (date first) if they find nothing;
        # filters the caller passed explicitly are never relaxed.
        plans = [(True, True)]
        if date_inferred:
            plans.append((False, True))
        if ext_inferred:
            plans.append((True, False))
        if date_inferred and ext_inferred:
            plans.append((False, False))

        results: list[SearchResult] = []
        hidden = 0
        date_relaxed = type_relaxed = False
        applied_date = applied_ext = False
        try:
            for keep_date, keep_ext in plans:
                use_exts = exts if (keep_ext or not ext_inferred) else []
                use_start, use_end = (start, end) if (keep_date or not date_inferred) else (None, None)
                applied_ext, applied_date = bool(use_exts), use_start is not None or use_end is not None
                results, hidden = self._run(pq, use_exts, use_start, use_end, limit, now.timestamp(),
                                            applied_date, applied_ext)
                if results:
                    date_relaxed, type_relaxed = not keep_date, not keep_ext
                    break
        except sqlite3.OperationalError as exc:
            log.warning("search expression rejected: %s", type(exc).__name__)
            results = []
            notes.append("The search expression could not be processed. Try plain words.")

        if hidden:
            notes.append(f"{hidden} weaker result(s) matched only a folder name, not the file itself, "
                         "and were left out.")
        if date_relaxed:
            notes.append(f"No matches inside the requested date range ({label}), so the date "
                         "filter was dropped. Check each result's modified date.")
        if type_relaxed:
            notes.append("No files of the requested type matched, so the file-type filter was dropped.")
        if label and (applied_date or date_relaxed):
            notes.append(DATE_NOTE)
        if not pq.terms and not exts and label is None:
            notes.append("The query contained no usable search terms.")
        if not results and not self._has_files():
            notes.append("Nothing is indexed yet. Ask the user which folder to index, "
                         "then call index_directory.")

        return {
            "query": query[: config.MAX_QUERY_CHARS],
            "interpreted_as": interp,
            "date_filter_relaxed": date_relaxed,
            "type_filter_relaxed": type_relaxed,
            "result_count": len(results),
            "results": [r.to_dict(now.timestamp()) for r in results],
            "notes": notes,
            "untrusted_content_notice": UNTRUSTED_NOTICE,
        }

    def recent(self, days: int = 14, file_types: list[str] | None = None,
               limit: int = 20, directory: str | None = None, now: datetime | None = None) -> dict:
        now = now or datetime.now()
        limit = max(1, min(int(limit), config.MAX_SEARCH_LIMIT))
        days = max(0, min(int(days), config.MAX_RECENT_DAYS))
        exts = normalize_extensions(file_types)
        clauses, params = self._where(exts, _days_before(now, days)[0], None)
        if directory:
            try:
                resolved = str(Path(directory).expanduser().resolve())
            except (OSError, RuntimeError):
                resolved = directory
            clause, cparams = under_directory("f.path", resolved)
            clauses.append(clause)
            params += cparams
        sql = "SELECT f.* FROM files f"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY f.modified_at DESC LIMIT ?"
        with self.db.session() as conn:
            rows = conn.execute(sql, params + [limit]).fetchall()
        results = [SearchResult(FileRecord.from_row(r),
                                explanation=f"Last modified {human_age(r['modified_at'], now.timestamp())}.")
                   for r in rows]
        return {
            "days": days,
            "result_count": len(results),
            "results": [r.to_dict(now.timestamp()) for r in results],
            "notes": [DATE_NOTE],
            "untrusted_content_notice": UNTRUSTED_NOTICE,
        }

    # ---- internals
    def _has_files(self) -> bool:
        with self.db.session() as conn:
            return conn.execute("SELECT 1 FROM files LIMIT 1").fetchone() is not None

    @staticmethod
    def _where(extensions, start, end):
        clauses, params = [], []
        if extensions:
            clauses.append("f.extension IN (%s)" % ",".join("?" * len(extensions)))
            params += extensions
        if start is not None:
            clauses.append("f.modified_at >= ?")
            params.append(start)
        if end is not None:
            clauses.append("f.modified_at < ?")
            params.append(end)
        return clauses, params

    def _run(self, pq: ParsedQuery, exts, start, end, limit, now_ts, date_applied, ext_applied
             ) -> tuple[list[SearchResult], int]:
        clauses, params = self._where(exts, start, end)
        with self.db.session() as conn:
            if not pq.terms:
                if not clauses:
                    return [], 0
                rows = conn.execute(
                    "SELECT f.* FROM files f WHERE " + " AND ".join(clauses)
                    + " ORDER BY f.modified_at DESC LIMIT ?", params + [limit]).fetchall()
                return [SearchResult(
                    FileRecord.from_row(r), None, "listed", "",
                    explanation="Listed by filters only (no content terms in the query): "
                                f"{r['extension'].lstrip('.')} file, last modified "
                                f"{human_age(r['modified_at'], now_ts)}.") for r in rows], 0

            match = " OR ".join(f'"{t}"' for t in pq.terms)
            if len(pq.terms) > 1:
                match += ' OR "%s"' % " ".join(pq.terms)
            sql = ("SELECT f.*, bm25(files_fts, 5.0, 0.5, 1.0) AS score "
                   "FROM files_fts JOIN files f ON f.id = files_fts.rowid WHERE files_fts MATCH ?")
            if clauses:
                sql += " AND " + " AND ".join(clauses)
            sql += " ORDER BY score, f.modified_at DESC LIMIT ?"
            n_candidates = max(limit, min(limit * 2, 60))
            rows = conn.execute(sql, [match] + params + [n_candidates]).fetchall()
            if not rows:
                return [], 0

            best = max(-r["score"] for r in rows) or 1.0
            results: list[SearchResult] = []
            for r in rows:
                rec = FileRecord.from_row(r)
                ev = self._evidence(conn, rec.id, pq.terms)
                covered = set(ev.content) | ev.in_name
                if len(covered) == len(pq.terms):
                    strength = "strong"
                elif covered:
                    strength = "partial"
                else:
                    strength = "folder_only"
                if ev.snippet_text is None:
                    row = conn.execute("SELECT content FROM files_fts WHERE rowid = ?",
                                       (rec.id,)).fetchone()
                    ev.snippet_text, ev.snippet_pos = (row["content"][:2000] if row else ""), 0
                results.append(SearchResult(
                    rec, (-r["score"]) / best, strength,
                    snippet_around(ev.snippet_text, ev.snippet_pos, config.SNIPPET_CHARS),
                    dict(ev.content),
                    self._explain(rec, pq, ev, strength, date_applied, ext_applied, now_ts)))

        if pq.prefer_latest:
            results.sort(key=lambda x: (TIER[x.match_strength],
                                        -x.file.modified_at if x.match_strength == "strong" else 0,
                                        -(x.relative_score or 0)))
        else:
            results.sort(key=lambda x: (TIER[x.match_strength], -(x.relative_score or 0)))
        # A folder name alone is weak evidence: show such files only when nothing better exists.
        hidden = 0
        if any(r.match_strength in ("strong", "partial") for r in results):
            hidden = sum(1 for r in results if r.match_strength == "folder_only")
            results = [r for r in results if r.match_strength != "folder_only"]
        return results[:limit], hidden

    @staticmethod
    def _evidence(conn, file_id: int, terms: list[str]) -> _Evidence:
        """Which terms are in the name, folder names and contents of one file, and how often.
        Uses FTS5's own tokenizer, so stemmed matches ('migrating' ~ 'migrate') are found too."""
        ev = _Evidence()
        for term in terms:
            row = conn.execute(
                "SELECT highlight(files_fts, 0, ?, ?) AS n, highlight(files_fts, 1, ?, ?) AS d, "
                "highlight(files_fts, 2, ?, ?) AS c FROM files_fts "
                "WHERE files_fts MATCH ? AND rowid = ?",
                (HIT_OPEN, HIT_CLOSE) * 3 + (f'"{term}"', file_id)).fetchone()
            if row is None:
                continue
            if HIT_OPEN in row["n"]:
                ev.in_name.add(term)
            if HIT_OPEN in row["d"]:
                ev.in_folders.add(term)
            c = row["c"]
            hits = c.count(HIT_OPEN)
            if hits:
                tokens_in_term = max(1, len(re.findall(r"[^\W_]+", term)))
                ev.content[term] = max(1, hits // tokens_in_term)
                if ev.snippet_text is None:
                    ev.snippet_pos = c.index(HIT_OPEN)   # no earlier markers, so equals raw offset
                    ev.snippet_text = c.replace(HIT_OPEN, "").replace(HIT_CLOSE, "")
        return ev

    @staticmethod
    def _explain(rec, pq, ev: _Evidence, strength, date_applied, ext_applied, now_ts) -> str:
        parts = []
        if ev.content:
            shown = ", ".join(f"'{t}' ({n}x)" for t, n in sorted(ev.content.items(), key=lambda kv: -kv[1]))
            parts.append(("Contents mention all search terms: " if len(ev.content) == len(pq.terms)
                          else "Contents mention some search terms: ") + shown)
        if ev.in_name:
            parts.append("file name contains " + ", ".join(f"'{t}'" for t in sorted(ev.in_name)))
        folder_only = sorted(ev.in_folders - ev.in_name - set(ev.content))
        if folder_only:
            parts.append("a folder name matches " + ", ".join(f"'{t}'" for t in folder_only)
                         + (" (weak evidence: the file itself does not mention it)"
                            if strength == "folder_only" else ""))
        missing = [t for t in pq.terms if t not in ev.content and t not in ev.in_name
                   and t not in ev.in_folders]
        if missing and (ev.content or ev.in_name or ev.in_folders):
            parts.append("no evidence of " + ", ".join(f"'{t}'" for t in missing))
        if ext_applied:
            parts.append(f"matches requested type {rec.extension.lstrip('.')}")
        age = human_age(rec.modified_at, now_ts)
        parts.append(f"last modified {age}" + (", inside the requested date range" if date_applied else ""))
        text = "; ".join(parts)
        return text[0].upper() + text[1:] + "."
