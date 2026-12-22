"""Functional tests: extraction, incremental indexing, query parsing, ranking, tool helpers."""
from __future__ import annotations

import os
import time
from datetime import datetime

import pytest

from where_did_it_go.services import extraction_service as ex
from where_did_it_go.services.extraction_service import extract_text
from where_did_it_go.services.search_service import parse_date_range, parse_query

NOW = datetime(2026, 12, 9, 12, 0, 0)


# ---------------------------------------------------------------------------- extraction
def test_text_encodings(tmp_path, monkeypatch):
    # Non-UTF-8 files are decoded with the PC's own code page (cp1255 on a Hebrew Windows, where
    # byte E9 is 'י'). Pin a Western code page so this check does not depend on the machine.
    monkeypatch.setattr(ex, "_legacy_encoding", lambda: "cp1252")
    (tmp_path / "u8.txt").write_bytes("héllo wörld".encode("utf-8-sig"))
    (tmp_path / "u16.txt").write_bytes("hello utf16".encode("utf-16"))
    (tmp_path / "cp.txt").write_bytes("caf\xe9 au lait".encode("latin-1"))
    assert "wörld" in extract_text(tmp_path / "u8.txt").text
    assert "utf16" in extract_text(tmp_path / "u16.txt").text
    assert "café" in extract_text(tmp_path / "cp.txt").text


def test_long_date_ranges_never_crash():
    """Regression: dates before 1970 raised OSError on Windows; huge numbers overflowed everywhere."""
    from where_did_it_go.models.file import iso_local
    from where_did_it_go.services.search_service import parse_date_range

    now = datetime(2026, 12, 22, 12, 0)
    for words in ("past 60 years", "past 99999999 years", "500 years ago", "a few months ago"):
        start, end, label = parse_date_range(words, now)
        assert 0 <= start <= end, words
    assert parse_date_range("past 60 years", now)[0] == 0          # clamped to 1970-01-01
    assert iso_local(-86400).startswith("1969-12-31")               # pre-1970 file dates still print


def test_legacy_ansi_file_uses_the_system_code_page(tmp_path, monkeypatch):
    """Old Hebrew Windows files are cp1255, not cp1252."""
    monkeypatch.setattr(ex, "_legacy_encoding", lambda: "cp1255")
    (tmp_path / "heb.txt").write_bytes("שלום עולם".encode("cp1255"))
    assert extract_text(tmp_path / "heb.txt").text == "שלום עולם"


def test_utf8_cut_mid_character_by_the_read_limit_is_still_utf8(tmp_path, monkeypatch):
    """Regression: a multi-byte character split at the limit made the whole file decode as cp1252."""
    monkeypatch.setattr(ex.config, "MAX_EXTRACTED_CHARS", 10)       # reads 44 bytes
    (tmp_path / "long.txt").write_text("ש" * 100, encoding="utf-8")  # 2 bytes each
    r = extract_text(tmp_path / "long.txt")
    assert set(r.text) == {"ש"} and r.status == "truncated"


def test_empty_file_status(tmp_path):
    (tmp_path / "e.txt").write_bytes(b"")
    r = extract_text(tmp_path / "e.txt")
    assert r.status == "empty" and r.text == ""


def test_json_and_csv_structure(tmp_path):
    (tmp_path / "a.json").write_text('{"app": {"name": "Calendar", "tags": ["x", "y"]}}')
    (tmp_path / "b.csv").write_text("name;qty\nwidget;3\n")
    j = extract_text(tmp_path / "a.json").text
    assert "app.name: Calendar" in j and "app.tags[1]: y" in j
    assert "widget | 3" in extract_text(tmp_path / "b.csv").text


def test_deeply_nested_json_falls_back_to_text(tmp_path):
    (tmp_path / "deep.json").write_text("[" * 5000 + '"needle"' + "]" * 5000)
    r = extract_text(tmp_path / "deep.json")
    assert r.status == "ok" and "needle" in r.text


def test_docx_xlsx_pdf_extraction(tmp_path):
    from demo.generate_demo import write_docx, write_pdf, write_xlsx

    write_docx(tmp_path / "d.docx", "# Heading One\nBody paragraph about zebras.")
    write_xlsx(tmp_path / "x.xlsx", {"Prices": [["Item", "Cost"], ["Pear", 3]]})
    write_pdf(tmp_path / "p.pdf", "Giraffes are tall.\nSecond line.")
    d = extract_text(tmp_path / "d.docx").text
    x = extract_text(tmp_path / "x.xlsx").text
    p = extract_text(tmp_path / "p.pdf").text
    assert "# Heading One" in d and "zebras" in d
    assert "## Sheet: Prices" in x and "Pear | 3" in x
    assert "Giraffes are tall." in p


def test_pdf_without_text_is_reported_honestly(tmp_path):
    from demo.generate_demo import write_pdf

    write_pdf(tmp_path / "scan.pdf", "")
    r = extract_text(tmp_path / "scan.pdf")
    assert r.status == "empty" and "OCR" in r.note


# ----------------------------------------------------------------------------- indexing
def test_incremental_indexing(env):
    first = env.indexing.index_directory(str(env.approved))
    assert first["new"] == 2 and first["unchanged"] == 0 and first["complete"] is True

    again = env.indexing.index_directory(str(env.approved))
    assert again["new"] == 0 and again["unchanged"] == 2 and again["updated"] == 0

    (env.approved / "notes.txt").write_text("Completely different words: telescope observatory.\n")
    (env.approved / "added.txt").write_text("a brand new file")
    os.remove(env.approved / "sub" / "plan.md")           # the test harness may delete its own files
    third = env.indexing.index_directory(str(env.approved))
    assert (third["new"], third["updated"], third["deleted"], third["unchanged"]) == (1, 1, 1, 0)
    assert env.search.search("telescope")["result_count"] == 1
    assert env.search.search("garden")["result_count"] == 0       # old text replaced
    assert env.search.search("greenhouse")["result_count"] == 0   # deleted file gone


def test_touched_but_identical_file_is_not_reextracted(env):
    env.indexing.index_directory(str(env.approved))
    t = time.time() + 1000
    os.utime(env.approved / "notes.txt", (t, t))
    out = env.indexing.index_directory(str(env.approved))
    assert out["touched_only"] == 1 and out["updated"] == 0


def test_dry_run_reports_changes_without_applying(env):
    env.indexing.index_directory(str(env.approved))
    (env.approved / "later.txt").write_text("later")
    report = env.indexing.index_directory(str(env.approved), dry_run=True)
    assert report["new"] == 1
    assert env.indexing.status()["total_files"] == 2


def test_unsupported_and_excluded_dirs_are_skipped_and_counted(env):
    (env.approved / "image.png").write_bytes(b"\x89PNG")
    (env.approved / "node_modules").mkdir()
    (env.approved / "node_modules" / "dep.txt").write_text("ignored dependency text")
    out = env.indexing.index_directory(str(env.approved))
    assert out["skipped_unsupported_type"] >= 1 and out["skipped_excluded_folders"] == 1
    assert env.search.search("dependency")["result_count"] == 0


def test_folders_named_like_system_folders_are_not_silently_skipped(env):
    (env.approved / "Windows tips").mkdir()
    (env.approved / "Windows tips" / "t.txt").write_text("handy shortcut list")
    (env.approved / "env").mkdir()
    (env.approved / "env" / "e.txt").write_text("environment notes")
    env.indexing.index_directory(str(env.approved))
    assert env.search.search("shortcut")["result_count"] == 1
    assert env.search.search("environment")["result_count"] == 1


def test_status_reports_roots_and_iso_time(env):
    assert "hint" in env.indexing.status()
    env.indexing.index_directory(str(env.approved))
    st = env.indexing.status()
    assert st["indexed_directories"][0]["files_indexed"] == 2
    assert st["last_indexed"].startswith("20") and "T" in st["last_indexed"]


def test_removing_a_subfolder_of_a_registered_root_warns(env):
    env.indexing.index_directory(str(env.approved))
    out = env.indexing.remove_directory(str(env.approved / "sub"))
    assert out["files_removed_from_index"] == 1 and "warning" in out


# ------------------------------------------------------------------------------- parsing
def test_parse_query_extracts_type_date_terms():
    pq = parse_query("Find the Excel file containing the price comparison I downloaded recently", NOW)
    assert pq.terms == ["price", "comparison"]
    assert pq.extensions == [".xlsx"]
    assert "last 30 days" in pq.date_label


def test_parse_query_variants():
    assert parse_query("the pdf where I read about dependency injection", NOW).extensions == [".pdf"]
    assert parse_query("word document about invoices", NOW).extensions == [".docx"]
    assert parse_query("notes.md about sprint", NOW).extensions == [".md"]
    assert parse_query("latest version of my project requirements", NOW).prefer_latest


def test_topic_words_are_filters_only_before_a_file_noun():
    """Regression: 'python decorators' was treated as 'only .py files'."""
    topic = parse_query("python decorators", NOW)
    assert topic.extensions == [] and topic.terms == ["python", "decorators"]
    filt = parse_query("the python script for parsing logs", NOW)
    assert filt.extensions == [".py"] and "python" not in filt.terms
    assert parse_query("json file with settings", NOW).extensions == [".json"]
    assert parse_query("c# file about stock", NOW).extensions == [".cs"]


def test_term_and_query_caps():
    pq = parse_query("w" * 5000 + " " + " ".join(f"word{i}" for i in range(100)), NOW)
    assert pq.truncated and len(pq.terms) <= 12


@pytest.mark.parametrize("text,days_min,days_max", [
    ("yesterday", 1, 2), ("last week", 2, 14), ("2 weeks ago", 8, 20), ("a few weeks ago", 10, 45),
    ("past 3 days", 0, 4), ("3 months ago", 55, 130),
])
def test_relative_date_ranges_contain_expected_window(text, days_min, days_max):
    start, end, label = parse_date_range(text, NOW)
    assert start < end and label
    start_days = (NOW.timestamp() - start) / 86400
    assert days_min <= start_days <= days_max * 2


def test_last_month_is_previous_calendar_month():
    start, end, _ = parse_date_range("last month", NOW)
    assert datetime.fromtimestamp(start) == datetime(2026, 11, 1)
    assert datetime.fromtimestamp(end) == datetime(2026, 12, 1)
    jan = datetime(2027, 1, 20)
    start, end, _ = parse_date_range("last month", jan)
    assert datetime.fromtimestamp(start) == datetime(2026, 12, 1)


def test_tool_date_parsing():
    from mcp.server.mcpserver.exceptions import ToolError
    from where_did_it_go.tools.common import parse_iso_date

    day = parse_iso_date("2026-11-30", "x")
    assert parse_iso_date("2026-11-30", "x", end_of_range=True) - day == 86400   # whole day included
    assert parse_iso_date("2026-11-30T10:00", "x", end_of_range=True) == parse_iso_date("2026-11-30T10:00", "x")
    assert parse_iso_date("2026-11-30T10:00:00Z", "x") is not None
    assert parse_iso_date(None, "x") is None and parse_iso_date("  ", "x") is None
    with pytest.raises(ToolError):
        parse_iso_date("last tuesday", "modified_after")


# ------------------------------------------------------------------------------- ranking
def test_filename_and_content_search(env):
    (env.approved / "calendar_notes.txt").write_text("unrelated body")
    env.indexing.index_directory(str(env.approved))
    by_name = env.search.search("find a file called calendar")["results"]
    assert by_name[0]["name"] == "calendar_notes.txt" and by_name[0]["match_strength"] == "strong"
    assert "file name contains 'calendar'" in by_name[0]["explanation"].lower()
    by_body = env.search.search("greenhouse irrigation")["results"]
    assert by_body[0]["name"] == "plan.md" and by_body[0]["match_strength"] == "strong"


def test_stemmed_matches_are_explained_correctly(env):
    """Regression: 'migrating' matched 'Migrate' in the index but the explanation said
    'no evidence of migrating', because terms were counted with a different stemmer."""
    env.indexing.index_directory(str(env.approved))
    hit = env.search.search("migrating greenhouses")["results"][0]
    assert hit["name"] == "plan.md" and hit["match_strength"] == "strong"
    assert set(hit["matched_terms"]) == {"migrating", "greenhouses"}
    assert "no evidence" not in hit["explanation"]


def test_occurrence_counts_are_reported(env):
    (env.approved / "counts.txt").write_text("garden garden garden. A single mention of shed.")
    env.indexing.index_directory(str(env.approved))
    hit = next(r for r in env.search.search("garden shed")["results"] if r["name"] == "counts.txt")
    assert hit["matched_terms"] == {"garden": 3, "shed": 1}
    assert "'garden' (3x)" in hit["explanation"] and "'shed' (1x)" in hit["explanation"]


def test_type_filter(env):
    env.indexing.index_directory(str(env.approved))
    assert env.search.search("budget", file_types=["md"])["result_count"] == 0
    assert env.search.search("budget", file_types=["TXT"])["result_count"] == 1
    out = env.search.search("budget", file_types=["png"])
    assert any("not indexable" in n for n in out["notes"])


def test_inferred_filters_relax_but_explicit_filters_never_do(env):
    env.indexing.index_directory(str(env.approved))
    old = NOW.timestamp() - 400 * 86400
    for p in env.approved.rglob("*.*"):
        os.utime(p, (old, old))
    env.indexing.index_directory(str(env.approved))

    inferred = env.search.search("garden budget from last month", now=NOW)
    assert inferred["date_filter_relaxed"] and inferred["result_count"] == 1
    assert any("download" in n for n in inferred["notes"])

    wrong_type = env.search.search("budget pdf", now=NOW)
    assert wrong_type["type_filter_relaxed"] and wrong_type["result_count"] == 1

    after = NOW.timestamp() - 30 * 86400
    assert env.search.search("garden", modified_after=after, now=NOW)["result_count"] == 0
    assert env.search.search("garden", file_types=["pdf"], now=NOW)["result_count"] == 0


def test_folder_only_matches_are_hidden_when_better_results_exist(env):
    (env.approved / "gardening").mkdir()
    (env.approved / "gardening" / "unrelated.txt").write_text("nothing relevant")
    env.indexing.index_directory(str(env.approved))
    out = env.search.search("garden project")
    assert [r["name"] for r in out["results"]] == ["notes.txt"]
    assert any("folder name" in n for n in out["notes"])
    (env.approved / "tomato").mkdir()
    (env.approved / "tomato" / "x.txt").write_text("nothing relevant")
    env.indexing.index_directory(str(env.approved))
    only = env.search.search("tomato")
    assert only["results"][0]["match_strength"] == "folder_only"


def test_result_order_is_by_evidence_not_by_folder_weight(env):
    (env.approved / "budget").mkdir()
    for i in range(5):
        (env.approved / "budget" / f"f{i}.txt").write_text("nothing here")
    env.indexing.index_directory(str(env.approved))
    out = env.search.search("quarterly budget planning")
    assert out["results"][0]["name"] == "notes.txt"


def test_empty_index_says_so(env):
    out = env.search.search("anything")
    assert out["result_count"] == 0 and any("Nothing is indexed" in n for n in out["notes"])


def test_search_limit_is_respected_and_clamped(env):
    for i in range(15):
        (env.approved / f"n{i}.txt").write_text("common phrase here")
    env.indexing.index_directory(str(env.approved))
    assert env.search.search("common phrase", limit=3)["result_count"] == 3
    assert env.search.search("common phrase", limit=-4)["result_count"] == 1
    assert env.search.search("common phrase", limit=10**6)["result_count"] == 15


def test_find_recent_files(env):
    env.indexing.index_directory(str(env.approved))
    old = time.time() - 400 * 86400
    os.utime(env.approved / "notes.txt", (old, old))
    env.indexing.index_directory(str(env.approved))
    out = env.search.recent(7)
    assert [r["name"] for r in out["results"]] == ["plan.md"]
    assert env.search.recent(7, directory=str(env.approved / "sub"))["result_count"] == 1
    assert env.search.recent(7, file_types=["pdf"])["result_count"] == 0
