"""Generate the live-demo folder: ~42 realistic files with vague names.

    python demo/generate_demo.py demo_files

File modification times are set relative to "now", so queries like "recently" or "last month"
behave the same on demo day as in the tests. Everything is synthetic and fictional.
"""
from __future__ import annotations

import json
import os
import sys
import textwrap
import time
from datetime import datetime, timedelta
from pathlib import Path

D = textwrap.dedent


# --------------------------------------------------------------------------- writers
def _pdf_escape(s: str) -> str:
    s = s.encode("latin-1", "replace").decode("latin-1")
    return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def write_pdf(path: Path, text: str) -> None:
    """Minimal text-only PDF (Helvetica), enough for pypdf to extract."""
    lines: list[str] = []
    for para in text.strip("\n").split("\n"):
        lines.extend(textwrap.wrap(para, 88) or [""])
    pages = [lines[i:i + 46] for i in range(0, len(lines), 46)] or [[]]
    objs: list[bytes] = []
    n_pages = len(pages)
    first_page_obj = 4
    kids = " ".join(f"{first_page_obj + 2 * i} 0 R" for i in range(n_pages))
    objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objs.append(f"<< /Type /Pages /Kids [{kids}] /Count {n_pages} >>".encode())
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    for i, page in enumerate(pages):
        content_obj = first_page_obj + 2 * i + 1
        objs.append((f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                     f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_obj} 0 R >>").encode())
        body = ["BT", "/F1 11 Tf", "50 750 Td", "15 TL"]
        for line in page:
            body.append(f"({_pdf_escape(line)}) Tj T*")
        body.append("ET")
        stream = "\n".join(body).encode("latin-1")
        objs.append(b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream")
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for num, obj in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{num} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n".encode() + b"0000000000 65535 f \n"
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += (f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n").encode()
    path.write_bytes(bytes(out))


def write_docx(path: Path, text: str) -> None:
    from docx import Document

    doc = Document()
    for line in text.strip("\n").split("\n"):
        if line.startswith("# "):
            doc.add_heading(line[2:], level=1)
        elif line.startswith("## "):
            doc.add_heading(line[3:], level=2)
        elif line.strip():
            doc.add_paragraph(line.strip())
    doc.save(str(path))


def write_xlsx(path: Path, sheets: dict[str, list[list]]) -> None:
    from openpyxl import Workbook

    wb = Workbook()
    wb.remove(wb.active)
    for title, rows in sheets.items():
        ws = wb.create_sheet(title)
        for row in rows:
            ws.append(row)
    wb.save(str(path))


# ----------------------------------------------------------------------------- content
LAPTOPS = [
    ["Model", "Store", "Price (USD)", "Warranty (months)", "In stock"],
    ["Lenovo ThinkBook 14", "TechMart", 749, 24, "yes"],
    ["Lenovo ThinkBook 14", "ByteShop", 729, 12, "yes"],
    ["Lenovo ThinkBook 14", "Gadget Hub", 769, 36, "no"],
    ["Dell Inspiron 15", "TechMart", 689, 12, "yes"],
    ["Dell Inspiron 15", "ByteShop", 699, 12, "yes"],
    ["Dell Inspiron 15", "Gadget Hub", 679, 24, "yes"],
    ["HP Pavilion 15", "TechMart", 719, 12, "no"],
    ["HP Pavilion 15", "ByteShop", 705, 24, "yes"],
    ["HP Pavilion 15", "Gadget Hub", 725, 12, "yes"],
    ["ASUS Vivobook 16", "TechMart", 659, 24, "yes"],
    ["ASUS Vivobook 16", "ByteShop", 649, 12, "yes"],
    ["ASUS Vivobook 16", "Gadget Hub", 669, 12, "yes"],
]
PHONES_OLD = [
    ["Model", "Store", "Price (USD)", "Storage"],
    ["Pixel 8", "PhoneWorld", 599, "128GB"], ["Pixel 8", "CellDeal", 579, "128GB"],
    ["Galaxy S24", "PhoneWorld", 799, "256GB"], ["Galaxy S24", "CellDeal", 779, "256GB"],
]
BUDGET = [
    ["Category", "Planned", "Actual"],
    ["Rent", 3200, 3200], ["Groceries", 1500, 1620], ["Utilities", 450, 410],
    ["Transport", 300, 275], ["Savings", 800, 800],
]


def specs(now: float):
    """Return [(relative_path, age_days, writer, payload)]."""
    S = []
    today = datetime.fromtimestamp(now)
    # Inside the current month and within the last 9 days, so both "recently" and "this month"
    # contain it and "last month" never does, whatever day the demo is generated.
    download_age = min(9, today.day - 1)
    # The 15th of the previous calendar month, so "last month" always contains it.
    prev_15 = (today.replace(day=1) - timedelta(days=1)).replace(day=15, hour=12, minute=0, second=0)
    last_month_age = (now - prev_15.timestamp()) / 86400

    def add(rel, age, kind, payload):
        S.append((rel, age, kind, payload))

    # ---- Downloads
    add("Downloads/data_backup.xlsx", download_age, "xlsx", {
        "Price Comparison": LAPTOPS,
        "Notes": [["Prices collected from three online stores for a new work laptop."],
                  ["Cheapest overall: ASUS Vivobook 16 at ByteShop."]]})
    add("Downloads/prices_2025.xlsx", 410, "xlsx", {"Price Comparison": PHONES_OLD})
    add("Downloads/notes_03.pdf", 20, "pdf", D("""
        Dependency Injection explained
        Dependency injection (DI) is a technique where an object receives the other objects it
        depends on instead of creating them itself. The three common forms are constructor
        injection, setter injection and interface injection. Constructor injection is preferred
        because dependencies are explicit and the object is never half-initialised.
        An IoC container (inversion of control container) can wire dependencies automatically.
        Benefits: easier unit testing with mocks, looser coupling, and simpler configuration.
        Pitfalls: overusing containers hides the object graph; circular dependencies must be broken.
        """))
    add("Downloads/notes_07.pdf", 75, "pdf", D("""
        Python decorators and context managers
        A decorator wraps a function to add behaviour without changing its code. functools.wraps
        preserves the wrapped function's metadata. Context managers implement __enter__ and
        __exit__ and are used with the with statement for files, locks and transactions.
        """))
    add("Downloads/report_final.pdf", 130, "pdf", D("""
        Notes on database indexing
        A B-tree index keeps keys sorted so lookups take logarithmic time. Covering indexes avoid
        table reads. Write-heavy tables pay a cost for every extra index.
        """))
    add("Downloads/scan0042.pdf", 50, "pdf", "")   # image-only style PDF: no extractable text
    add("Downloads/export_2026.csv", 3, "text", D("""
        page,visits,bounce_rate
        /home,1240,0.41
        /pricing,860,0.35
        /blog/launch,430,0.52
        """))
    add("Downloads/new_text_document.txt", 1, "text",
        "Shopping list: olive oil, lemons, basil, parmesan, sparkling water, coffee beans.\n")

    # ---- Work
    add("Work/final_v2.docx", 5, "docx", D("""
        # Project Requirements v2
        Product: a personal calendar application for desktop.
        ## Functional requirements
        Users can create, edit and delete calendar events.
        Recurring events (daily, weekly, monthly) are supported.
        Reminders fire 15 minutes before an event by default.
        Events can be imported from iCal (.ics) files.
        ## Non-functional requirements
        All data stays on the local machine. Start-up time under two seconds.
        Target delivery: end of January.
        """))
    add("Work/final_v1.docx", 35, "docx", D("""
        # Project Requirements v1
        Product: a personal calendar application for desktop.
        ## Functional requirements
        Users can create, edit and delete calendar events.
        Events are synchronised with Google Calendar.
        Reminders fire 10 minutes before an event.
        ## Non-functional requirements
        Start-up time under five seconds.
        Target delivery: end of December.
        """))
    add("Work/document_new.txt", 12, "text", D("""
        How the application is organized.
        The code is split into three layers. Controllers receive requests and validate input.
        Services hold the business logic such as scheduling and reminder rules. Repositories
        wrap the SQLite database and are the only layer that touches storage. Models are plain
        data classes shared by all layers, for example Event and Reminder.
        """))
    add("Work/meeting_notes_nov.md", 15, "text", D("""
        # Sprint planning, November
        Attendees discussed the reminder bug and the iCal import. Decision: ship recurring events
        first. Action items: Dana to review the database migration, Omer to update the docs.
        """))
    add("Work/Q3_summary.docx", 70, "docx", D("""
        # Q3 Sales Summary
        Revenue grew 12 percent quarter over quarter. The enterprise segment drove most growth.
        Churn stayed flat at 2.1 percent. Top risk: delayed renewals in two large accounts.
        """))
    add("Work/budget_2.xlsx", last_month_age, "xlsx", {"Monthly Budget": BUDGET})
    add("Work/ideas.txt", 22, "text", D("""
        Ideas: smart plant watering reminders, a pocket recipe scaler, a tool that finds lost files
        by describing what they were about, a habit tracker with weekly review.
        """))
    add("Work/contract_draft.docx", 100, "docx", D("""
        # Freelance Services Agreement (draft)
        The contractor will deliver a mobile prototype within eight weeks. Payment is due 30 days
        after invoice. Intellectual property transfers to the client upon final payment.
        """))
    add("Work/todo.txt", 2, "text", "Call dentist. Renew parking permit. Book flights. Water the plants.\n")
    add("Work/presentation_outline.md", 28, "text", D("""
        # Talk: building MCP servers
        1. What is the Model Context Protocol. 2. Tools versus resources. 3. A local-first file
        search server. 4. Security: untrusted content and approved directories. 5. Live demo.
        """))

    # ---- Personal
    add("Personal/rome_trip.docx", 55, "docx", D("""
        # Rome itinerary
        Day 1: Colosseum and Roman Forum. Day 2: Vatican museums and St. Peter's dome.
        Day 3: Trastevere food walk and Pantheon. Book the Borghese Gallery in advance.
        """))
    add("Personal/recipes.txt", 8, "text", D("""
        Cacio e pepe: toast pepper, emulsify pecorino with starchy pasta water, toss off the heat.
        Shakshuka: simmer tomatoes with cumin and paprika, poach eggs, finish with feta.
        """))
    add("Personal/gym_log.csv", 6, "text", D("""
        date,exercise,sets,reps,weight_kg
        2026-12-03,squat,4,6,80
        2026-12-03,bench press,4,8,60
        """))
    add("Personal/reading_list.md", 33, "text", D("""
        # Reading list
        Designing Data-Intensive Applications; The Pragmatic Programmer; Clean Architecture;
        Refactoring.
        """))
    add("Personal/cv_new.docx", 90, "docx", D("""
        # Curriculum Vitae (fictional example)
        Software developer with six years of experience in Python and C#. Built internal tools,
        REST APIs and data pipelines. Interested in developer tooling and local-first software.
        """))

    # ---- Projects / proj_a  (the calendar app; the word "calendar" is not in any file name)
    add("Projects/proj_a/app.py", 7, "text", D('''
        """Command line entry point for the calendar app."""
        import argparse
        from event_store import EventStore

        def main():
            parser = argparse.ArgumentParser(description="Personal calendar")
            parser.add_argument("command", choices=["add", "list", "remind"])
            args = parser.parse_args()
            store = EventStore("events.db")
            if args.command == "list":
                for event in store.upcoming_events():
                    print(event.title, event.start)

        if __name__ == "__main__":
            main()
        '''))
    add("Projects/proj_a/event_store.py", 7, "text", D('''
        """SQLite storage for calendar events and recurring schedules."""
        import sqlite3
        from dataclasses import dataclass

        @dataclass
        class Event:
            title: str
            start: str
            recurrence: str | None = None   # daily | weekly | monthly

        class EventStore:
            def __init__(self, path):
                self.db = sqlite3.connect(path)

            def upcoming_events(self):
                """Return the next calendar events, expanding recurring ones."""
                ...
        '''))
    add("Projects/proj_a/settings.json", 14, "json", {
        "app_name": "Calendar Pro", "timezone": "Asia/Jerusalem", "reminder_minutes": 15,
        "week_starts_on": "sunday", "storage": {"engine": "sqlite", "file": "events.db"}})
    add("Projects/proj_a/todo_old.txt", 30, "text", D("""
        TODO: recurring events edge cases (month end), reminder snooze, iCal export, dark mode,
        keyboard shortcuts for adding an event quickly.
        """))
    add("Projects/proj_a/design.md", 40, "text", D("""
        # Design notes
        The calendar view renders a month grid. Events are stored locally in SQLite. The reminder
        scheduler wakes up every minute and fires notifications for upcoming events.
        """))
    add("Projects/proj_a/test_events.py", 6, "text", D('''
        from event_store import Event

        def test_recurring_event_expands_weekly():
            event = Event("Standup", "2026-12-01 09:00", recurrence="weekly")
            assert event.recurrence == "weekly"
        '''))

    # ---- Projects / proj_b  (a C# inventory tool)
    add("Projects/proj_b/Program.cs", 21, "text", D("""
        using System;
        namespace StockKeeper {
            class Program {
                static void Main(string[] args) {
                    var service = new InventoryService();
                    Console.WriteLine("Low stock items: " + service.LowStockCount());
                }
            }
        }
        """))
    add("Projects/proj_b/InventoryService.cs", 21, "text", D("""
        namespace StockKeeper {
            public class InventoryService {
                // Counts products whose quantity fell below the reorder threshold.
                public int LowStockCount() { return 0; }
            }
        }
        """))
    add("Projects/proj_b/appsettings.json", 21, "json", {"ReorderThreshold": 5, "Warehouse": "North"})
    add("Projects/proj_b/data.csv", 21, "text", D("""
        sku,name,quantity
        A100,Widget,12
        B200,Gadget,3
        C300,Gizmo,0
        """))

    # ---- Misc scripts and leftovers
    add("Projects/scripts/log_parser.py", 62, "text", D('''
        """Parse web server access logs and count requests per status code."""
        import collections, re

        def count_status(lines):
            counter = collections.Counter()
            for line in lines:
                m = re.search(r'" (\\d{3}) ', line)
                if m:
                    counter[m.group(1)] += 1
            return counter
        '''))
    add("Projects/scripts/snippets.py", 18, "text", D('''
        def chunks(items, n):
            """Yield successive n-sized chunks from items."""
            for i in range(0, len(items), n):
                yield items[i:i + n]
        '''))
    add("Projects/scripts/script_old.py", 200, "text", D('''
        """Nightly backup: copy the documents folder to the external drive."""
        print("backup not implemented yet")
        '''))
    add("Misc/config_backup.json", 150, "json", {"theme": "dark", "font_size": 14, "autosave": True})
    add("Misc/sales_2026.csv", 25, "text", D("""
        month,region,revenue
        October,North,48200
        October,South,39100
        November,North,51000
        """))
    add("Misc/scratch.md", 4, "text", "Scratch: try FTS5 bm25 weights; check porter stemming on plurals.\n")
    add("Misc/lecture_notes.txt", 45, "text", D("""
        Gradient descent updates parameters in the direction that reduces the loss. A learning rate
        that is too large overshoots; too small converges slowly. Mini-batches trade noise for speed.
        """))
    # Security showcase: this one is deliberately NOT indexed (credential-like file name).
    add("Misc/passwords.txt", 10, "text", "wifi password: demo-only-not-a-real-secret\n")
    add("Misc/emptyfile.txt", 90, "text", "")
    add("Misc/corrupted.docx", 77, "bytes", b"PK\x03\x04 this is not a real docx file")
    return S


def generate(target: Path | str, now: float | None = None) -> list[Path]:
    target = Path(target)
    now = time.time() if now is None else now
    created = []
    for rel, age, kind, payload in specs(now):
        path = target / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if kind == "text":
            path.write_text(payload, encoding="utf-8")
        elif kind == "json":
            path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        elif kind == "bytes":
            path.write_bytes(payload)
        elif kind == "pdf":
            write_pdf(path, payload)
        elif kind == "docx":
            write_docx(path, payload)
        elif kind == "xlsx":
            write_xlsx(path, payload)
        t = now - age * 86400
        os.utime(path, (t, t))
        created.append(path)
    return created


if __name__ == "__main__":
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "demo_files").resolve()
    files = generate(out)
    print(f"Created {len(files)} demo files in {out}", file=sys.stderr)
