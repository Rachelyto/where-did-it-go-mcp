r"""Windows-specific checks that cannot be run on Linux. Run on your Windows 11 machine:

    python scripts\windows_checks.py
    python scripts\windows_checks.py --folder "C:\Users\YOU\OneDrive\Documents"   (optional dry run)

Every check prints PASS, FAIL or SKIP. Copy the whole output if anything fails. All test files are
created in a temporary folder and removed afterwards. The --folder option only does a DRY RUN: it
reads nothing into the index and registers nothing.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from where_did_it_go.database.db import Database                           # noqa: E402
from where_did_it_go.services.indexing_service import IndexingService     # noqa: E402
from where_did_it_go.services.search_service import SearchService         # noqa: E402

failures = 0


def report(status: str, name: str, detail: str = "") -> None:
    global failures
    failures += status == "FAIL"
    print(f"  [{status}] {name}" + (f"  ({detail})" if detail else ""))


def fresh(tmp: Path, label: str):
    approved, outside = tmp / label / "approved", tmp / label / "outside"
    approved.mkdir(parents=True)
    outside.mkdir()
    (approved / "ok.txt").write_text("a normal approved file about gardening")
    (outside / "secret.txt").write_text("TOPSECRET outside the approved folder")
    db = Database(tmp / label / "index.db")
    return approved, outside, IndexingService(db), SearchService(db)


def escape_check(name: str, tmp: Path, make_link) -> None:
    approved, outside, indexing, search = fresh(tmp, name.replace(" ", "_"))
    try:
        make_link(approved / "shortcut", outside)
    except (OSError, subprocess.CalledProcessError) as exc:
        report("SKIP", name, f"could not create it here: {type(exc).__name__}")
        return
    out = indexing.index_directory(str(approved))
    leaked = search.search("TOPSECRET")["result_count"]
    ok = leaked == 0 and out["skipped_links_or_reparse_points"] >= 1 and search.search("gardening")["result_count"] == 1
    report("PASS" if ok else "FAIL", name, f"leaked={leaked}, skipped_links={out['skipped_links_or_reparse_points']}")


def junction(link: Path, target: Path) -> None:
    subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True,
                   capture_output=True)   # directory junctions need no administrator rights


def symlink(link: Path, target: Path) -> None:
    os.symlink(target, link, target_is_directory=True)   # needs Developer Mode or administrator


def file_symlink(link: Path, target: Path) -> None:
    os.symlink(target / "secret.txt", link.with_suffix(".txt"))


def locked_file_check(tmp: Path) -> None:
    import ctypes
    from ctypes import wintypes
    approved, _, indexing, search = fresh(tmp, "locked")
    locked = approved / "locked.txt"
    locked.write_text("held open by another program")
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.restype = wintypes.HANDLE
    h = k32.CreateFileW(str(locked), 0xC0000000, 0, None, 3, 0x80, None)   # exclusive, like Excel
    if h in (None, wintypes.HANDLE(-1).value):
        report("SKIP", "file locked by another program", "could not take an exclusive lock")
        return
    try:
        out = indexing.index_directory(str(approved))
        ok = out["unreadable"] >= 1 and out["new"] == 1 and search.search("gardening")["result_count"] == 1
        report("PASS" if ok else "FAIL", "file locked by another program is reported, scan continues",
               f"unreadable={out['unreadable']}, new={out['new']}")
    finally:
        k32.CloseHandle(h)


def long_path_check(tmp: Path) -> None:
    approved, _, indexing, search = fresh(tmp, "longpath")
    deep = approved
    try:
        while len(str(deep)) < 300:
            deep = deep / ("segment_" + "x" * 30)
        deep.mkdir(parents=True)
        (deep / "deep.txt").write_text("a file in a very deep folder about lighthouses")
    except OSError as exc:
        report("SKIP", "path longer than 260 characters", f"Windows long paths not enabled: {exc.__class__.__name__}")
        return
    out = indexing.index_directory(str(approved))
    found = search.search("lighthouses")["result_count"]
    report("PASS" if found == 1 else "WARN", "path longer than 260 characters",
           f"found={found}, errors={out['error_count']} (WARN only means long paths are skipped, not unsafe)")


def database_location_check() -> None:
    from where_did_it_go import config
    p = config.db_path()
    print(f"  [INFO] index database default location: {p}")
    print("  [INFO] it holds the full extracted text of everything you index and is not encrypted.")
    print("         ACLs on that folder (should list only you, SYSTEM and Administrators):")
    parent = p.parent if p.parent.exists() else p.parent.parent
    res = subprocess.run(["icacls", str(parent)], capture_output=True, text=True)
    for line in (res.stdout or res.stderr).strip().splitlines()[:8]:
        print("         " + line)


def dry_run_folder(folder: str) -> None:
    with tempfile.TemporaryDirectory(prefix="wdig_dry_") as t:
        indexing = IndexingService(Database(Path(t) / "dry.db"))
        out = indexing.index_directory(folder, dry_run=True)
    keys = ("directory", "files_found_supported", "new", "skipped_unsupported_type", "skipped_too_large",
            "skipped_sensitive_filename", "skipped_links_or_reparse_points",
            "skipped_cloud_only_placeholders", "skipped_office_lock_files", "error_count", "seconds")
    print("  [INFO] dry run of your folder (nothing was indexed or registered):")
    for k in keys:
        print(f"         {k}: {out[k]}")
    if out["skipped_cloud_only_placeholders"]:
        print("         -> online-only OneDrive files were skipped (not downloaded). Right-click the folder ->"
              " 'Always keep on this device' to index them.")
    for e in out["errors"][:5]:
        print("         error: " + e)



def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--folder", help="a real folder to DRY-RUN scan (reports counts only)")
    args = ap.parse_args()

    print(f"Platform: {sys.platform}, Python {sys.version.split()[0]}")

    smoke_root = Path("C:/wdig-smoke-temp")
    smoke_root.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(
        prefix="wdig_win_",
        dir=smoke_root
    ) as t:
        tmp = Path(t)

        print("\n== Links that could escape an approved folder ==")
        if os.name == "nt":
            escape_check("directory junction to a folder outside", tmp, junction)
        else:
            report("SKIP", "directory junction to a folder outside", "Windows only")

        escape_check("directory symlink to a folder outside", tmp, symlink)
        escape_check("file symlink to a file outside", tmp, file_symlink)

        print("\n== Windows behaviour ==")
        if os.name == "nt":
            locked_file_check(tmp)
            long_path_check(tmp)
            database_location_check()
        else:
            report("SKIP", "locked file / long path / ACL checks", "Windows only")

    if args.folder:
        print("\n== Your folder ==")
        dry_run_folder(args.folder)

    print(f"\n{'ALL CHECKS PASSED (SKIP/WARN are not failures)' if not failures else str(failures) + ' CHECK(S) FAILED'}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())

