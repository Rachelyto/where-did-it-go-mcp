"""Structured search result returned to the AI assistant."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from where_did_it_go.models.file import FileRecord, human_age, human_size, iso_local

# strong: every search term was found in the file's name or contents
# partial: some terms were found in the name or contents
# folder_only: nothing in the name or contents; only a folder name matched (weak evidence)
# listed: no content terms in the query; the file was listed by type/date filters alone
TIER = {"strong": 0, "partial": 1, "folder_only": 2, "listed": 3}


@dataclass
class SearchResult:
    file: FileRecord
    relative_score: float | None = None   # 1.0 = best match *within this query*; not a probability
    match_strength: str = "listed"
    snippet: str = ""
    matched_terms: dict[str, int] = field(default_factory=dict)   # term -> occurrences in contents
    explanation: str = ""

    def to_dict(self, now: float | None = None) -> dict[str, Any]:
        f = self.file
        out: dict[str, Any] = {
            "name": f.name,
            "path": f.path,
            "type": f.extension.lstrip("."),
            "size": human_size(f.size),
            "modified_at": iso_local(f.modified_at),
            "modified": human_age(f.modified_at, now),
            "match_strength": self.match_strength,
            "explanation": self.explanation,
        }
        if self.relative_score is not None:
            out["relative_score"] = round(self.relative_score, 2)
        if self.snippet:
            out["snippet"] = self.snippet
        if self.matched_terms:
            out["matched_terms"] = self.matched_terms
        if f.extract_status != "ok":
            out["extraction"] = f.extract_status + (f": {f.extract_note}" if f.extract_note else "")
        return out
