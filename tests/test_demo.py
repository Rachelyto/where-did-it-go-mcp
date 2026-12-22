"""The live demo: every documented question has a verified answer. The queries are written the way
a person would phrase them; nothing in the demo files was edited to make a query succeed.
Known keyword-search limits are tested too (xfail), so the README cannot overstate the product."""
from __future__ import annotations

from datetime import datetime

import pytest

from demo.generate_demo import generate

NOW = datetime(2026, 12, 9, 12, 0, 0)


@pytest.fixture
def demo(env):
    root = env.tmp / "demo_files"
    env.root = root
    env.created = generate(root, now=NOW.timestamp())
    env.summary = env.indexing.index_directory(str(root))
    return env


def names(out, n=None):
    return [r["name"] for r in out["results"][:n]]


def test_demo_has_30_to_50_files_with_vague_names(demo):
    assert 30 <= len(demo.created) <= 50
    vague = {"final_v2.docx", "notes_03.pdf", "data_backup.xlsx", "document_new.txt"}
    assert vague <= {p.name for p in demo.created}


def test_scan_summary(demo):
    s = demo.summary
    assert s["complete"] and s["skipped_sensitive_filename"] == 1   # passwords.txt is never indexed
    assert s["unreadable"] == 1                                      # corrupted.docx is reported
    assert s["new"] == s["files_found_supported"] == 42


def test_answer_files_never_contain_the_query_keywords_in_their_names(demo):
    """Guard against making the demo easier than real life: the files a query is supposed to
    find must be findable only by their CONTENT, not because their names echo the question."""
    answers = {"data_backup.xlsx": ("price", "comparison", "excel"),
               "notes_03.pdf": ("dependency", "injection"),
               "document_new.txt": ("services", "repositories", "controllers"),
               "final_v2.docx": ("requirements", "project"),
               "notes_07.pdf": ("python", "decorators"),
               "Program.cs": ("stock", "low"),
               "budget_2.xlsx": ("excel",)}
    for name, words in answers.items():
        assert not [w for w in words if w in name.lower()], name
    assert {p.name for p in demo.created} >= set(answers)


def test_demo1_excel_price_comparison_downloaded_recently(demo):
    out = demo.search.search("Find the Excel file containing the price comparison I downloaded recently",
                             now=NOW)
    assert out["interpreted_as"]["file_types"] == ["xlsx"]
    assert names(out) == ["data_backup.xlsx"]             # the 2025 phone price sheet is too old
    hit = out["results"][0]
    assert hit["match_strength"] == "strong" and {"price", "comparison"} <= set(hit["matched_terms"])
    assert any("download" in n for n in out["notes"])     # honest about what the date means


def test_demo1b_without_a_date_both_price_files_are_found(demo):
    out = demo.search.search("excel price comparison", now=NOW)
    assert set(names(out)) == {"data_backup.xlsx", "prices_2025.xlsx"}


def test_demo2_pdf_about_dependency_injection(demo):
    out = demo.search.search("Find the PDF where I read about dependency injection", now=NOW)
    assert names(out, 1) == ["notes_03.pdf"]
    assert "injection" in out["results"][0]["snippet"].lower()


def test_demo3_describe_services_repositories_controllers(demo):
    out = demo.search.search("Find the document where I described the services, repositories and "
                             "controllers", now=NOW)
    assert names(out, 1) == ["document_new.txt"] and out["results"][0]["match_strength"] == "strong"


@pytest.mark.xfail(strict=True, reason="keyword search cannot match different wording; semantic "
                                       "search is not implemented yet")
def test_known_limit_different_wording_is_not_understood(demo):
    out = demo.search.search("Find the document where I explained how my project is structured", now=NOW)
    assert names(out, 1) == ["document_new.txt"]


def test_demo4_calendar_finds_files_that_mention_it_and_misses_related_ones(demo):
    out = demo.search.search("calendar", limit=20, now=NOW)
    assert set(names(out)) == {"app.py", "event_store.py", "settings.json", "design.md",
                               "final_v1.docx", "final_v2.docx"}
    assert not any("calendar" in n.lower() for n in names(out))
    # Related files that never use the word are NOT found: project discovery is not built yet.
    missed = {"todo_old.txt", "test_events.py", "meeting_notes_nov.md"}
    assert not missed & set(names(out))


def test_demo5_latest_version_of_requirements(demo):
    out = demo.search.search("Find the latest version of my project requirements", now=NOW)
    assert names(out, 2) == ["final_v2.docx", "final_v1.docx"]
    assert all(r["match_strength"] == "strong" for r in out["results"][:2])


def test_demo6_excel_files_modified_last_month(demo):
    out = demo.search.search("Find the Excel files I modified last month", now=NOW)
    assert names(out) == ["budget_2.xlsx"]
    assert "last calendar month" in out["interpreted_as"]["date_filter"]


def test_demo7_recent_files(demo):
    got = set(names(demo.search.recent(6, now=NOW)))
    assert {"todo.txt", "new_text_document.txt", "scratch.md", "final_v2.docx", "export_2026.csv"} <= got
    assert "prices_2025.xlsx" not in got and "script_old.py" not in got


def test_demo8_credential_file_is_not_searchable(demo):
    assert demo.search.search("find my wifi password", now=NOW)["result_count"] == 0


def test_demo9_topic_word_is_not_mistaken_for_a_file_type(demo):
    out = demo.search.search("python decorators", now=NOW)
    assert names(out, 1) == ["notes_07.pdf"]


def test_demo10_csharp_file(demo):
    out = demo.search.search("Find the C# file about low stock", now=NOW)
    assert names(out) == ["Program.cs"] and out["interpreted_as"]["file_types"] == ["cs"]


def test_demo11_details_and_date_honesty(demo):
    d = demo.documents.get_details(str(demo.root / "Downloads" / "data_backup.xlsx"), now=NOW)
    assert d["index_is_stale"] is False
    assert d["modified"].endswith("days ago") or d["modified"] in ("yesterday", "less than an hour ago")
    assert any("download" in n for n in d["date_notes"])


@pytest.mark.parametrize("day", [1, 2, 9, 10, 15, 28])
def test_demo_dates_are_stable_on_any_day_of_the_month(env, tmp_path, day):
    """'recently' must contain data_backup.xlsx and 'last month' must contain only budget_2.xlsx,
    whatever day the demo is generated."""
    now = datetime(2026, 12, day, 9, 0, 0)
    root = tmp_path / f"demo_{day}"
    generate(root, now=now.timestamp())
    env.indexing.index_directory(str(root))
    recent = env.search.search("excel price comparison downloaded recently", now=now)
    assert names(recent) == ["data_backup.xlsx"]
    last_month = env.search.search("excel files from last month", now=now)
    assert names(last_month) == ["budget_2.xlsx"]
    env.indexing.remove_directory(str(root))
