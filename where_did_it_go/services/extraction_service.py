"""Turn supported files into plain text. Never raises: problems are reported in the result."""
from __future__ import annotations

import codecs
import csv
import io
import json
import locale
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path

from where_did_it_go import config
from where_did_it_go.models.file import safe_text


class ExtractionLimit(Exception):
    """Raised when a file exceeds a safety budget (zip bomb, time limit)."""


def _check_zip(path: Path) -> None:
    """Reject zip-based Office files that would expand to an abusive size (zip bombs)."""
    with zipfile.ZipFile(path) as zf:
        infos = zf.infolist()
        if len(infos) > config.MAX_ZIP_ENTRIES:
            raise ExtractionLimit("too many entries in archive")
        total = sum(i.file_size for i in infos)
        packed = max(1, sum(i.compress_size for i in infos))
        if total > config.MAX_ZIP_UNCOMPRESSED_BYTES:
            raise ExtractionLimit("uncompressed size exceeds safety limit")
        if total / packed > config.MAX_ZIP_RATIO and total > 10 * 1024 * 1024:
            raise ExtractionLimit("suspicious compression ratio")


def _deadline() -> float:
    return time.monotonic() + config.MAX_EXTRACT_SECONDS


def _check_deadline(deadline: float) -> None:
    if time.monotonic() > deadline:
        raise ExtractionLimit("extraction time limit exceeded")


@dataclass
class Extraction:
    text: str
    status: str            # ok | empty | truncated | error
    note: str | None = None


def extract_text(path: Path, extension: str | None = None) -> Extraction:
    ext = (extension or path.suffix).lower()
    try:
        if ext in (".txt", ".md", ".py", ".cs"):
            raw = _extract_plain(path)
        elif ext == ".csv":
            raw = _extract_csv(path)
        elif ext == ".json":
            raw = _extract_json(path)
        elif ext == ".docx":
            raw = _extract_docx(path)
        elif ext == ".xlsx":
            raw = _extract_xlsx(path)
        elif ext == ".pdf":
            return _finish(_extract_pdf(path), pdf=True)
        else:
            return Extraction("", "error", f"unsupported extension {ext}")
    except PermissionError:
        return Extraction("", "error", "permission denied")
    except Exception as exc:  # corrupted / malicious formats must not stop a scan
        # Exception text can contain file-controlled strings, so it is sanitized and capped.
        return Extraction("", "error", safe_text(f"{type(exc).__name__}: {exc}", 160))
    return _finish(raw)


def _finish(raw: str, pdf: bool = False) -> Extraction:
    text = raw.strip()
    if not text:
        note = "no extractable text (scanned PDF? OCR is not supported)" if pdf else "file is empty"
        return Extraction("", "empty", note)
    if len(text) > config.MAX_EXTRACTED_CHARS:
        return Extraction(text[: config.MAX_EXTRACTED_CHARS], "truncated",
                          f"only the first {config.MAX_EXTRACTED_CHARS} characters were indexed")
    return Extraction(text, "ok")


def _legacy_encoding() -> str:
    """Encoding of old 'ANSI' text files: the user's system code page (cp1255 on a Hebrew
    Windows, cp1252 on a Western one). Falls back to cp1252 where Python reports UTF-8/ASCII."""
    enc = locale.getpreferredencoding(False) or "cp1252"
    try:
        codecs.lookup(enc)
    except LookupError:
        return "cp1252"
    return "cp1252" if enc.lower().replace("-", "").replace("_", "") in ("utf8", "ascii", "usascii") else enc


def _decode(data: bytes) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    try:
        # final=False tolerates a multi-byte character cut in half by the read limit.
        return codecs.getincrementaldecoder("utf-8-sig")().decode(data, final=False)
    except UnicodeDecodeError:
        return data.decode(_legacy_encoding(), errors="replace")


def _read_limited(path: Path) -> str:
    # Read a bit more than the character cap so truncation can be detected.
    with open(path, "rb") as fh:
        data = fh.read(config.MAX_EXTRACTED_CHARS * 4 + 4)
    return _decode(data)


def _extract_plain(path: Path) -> str:
    return _read_limited(path)


def _extract_csv(path: Path) -> str:
    text = _read_limited(path)
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    lines = []
    for i, row in enumerate(csv.reader(io.StringIO(text), dialect)):
        if i >= config.MAX_SPREADSHEET_ROWS_PER_SHEET:
            break
        cells = [c.strip() for c in row if c and c.strip()]
        if cells:
            lines.append(" | ".join(cells))
    return "\n".join(lines)


def _flatten_json(value, prefix: str, out: list[str]) -> None:
    if isinstance(value, dict):
        for k, v in value.items():
            _flatten_json(v, f"{prefix}.{k}" if prefix else str(k), out)
    elif isinstance(value, list):
        for i, v in enumerate(value[:500]):
            _flatten_json(v, f"{prefix}[{i}]", out)
    elif value is not None:
        out.append(f"{prefix}: {value}")


def _extract_json(path: Path) -> str:
    text = _read_limited(path)
    try:
        data = json.loads(text)
        out: list[str] = []
        _flatten_json(data, "", out)
        return "\n".join(out)
    except (ValueError, RecursionError):
        # Invalid, truncated or absurdly nested JSON is still searchable as plain text.
        return text


def _extract_docx(path: Path) -> str:
    from docx import Document

    _check_zip(path)
    doc = Document(str(path))
    parts: list[str] = []
    for p in doc.paragraphs:
        t = p.text.strip()
        if not t:
            continue
        style = (p.style.name or "") if p.style is not None else ""
        if style.lower().startswith("heading") or style.lower() == "title":
            parts.append("# " + t)
        else:
            parts.append(t)
    for table in doc.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells if c.text.strip()]
            if cells:
                parts.append(" | ".join(cells))
    return "\n".join(parts)


def _extract_xlsx(path: Path) -> str:
    from openpyxl import load_workbook

    _check_zip(path)
    deadline = _deadline()
    wb = load_workbook(str(path), read_only=True, data_only=True)
    parts: list[str] = []
    try:
        for ws in wb.worksheets:
            parts.append(f"## Sheet: {ws.title}")
            for i, row in enumerate(ws.iter_rows(values_only=True)):
                if i % 200 == 0:
                    _check_deadline(deadline)
                if i >= config.MAX_SPREADSHEET_ROWS_PER_SHEET:
                    parts.append("(sheet truncated)")
                    break
                cells = [str(c).strip() for c in row if c is not None and str(c).strip()]
                if cells:
                    parts.append(" | ".join(cells))
    finally:
        wb.close()
    return "\n".join(parts)


def _extract_pdf(path: Path) -> str:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    if reader.is_encrypted:
        try:
            unlocked = bool(reader.decrypt(""))
        except Exception as exc:  # e.g. AES PDFs need an optional crypto package
            raise ValueError(f"cannot decrypt PDF ({type(exc).__name__})") from None
        if not unlocked:
            raise ValueError("PDF is password protected")
    parts: list[str] = []
    total = 0
    deadline = _deadline()
    for i, page in enumerate(reader.pages):
        _check_deadline(deadline)
        if i >= config.MAX_PDF_PAGES:
            parts.append("(remaining pages not indexed)")
            break
        txt = (page.extract_text() or "").strip()
        if txt:
            parts.append(txt)
            total += len(txt)
        if total > config.MAX_EXTRACTED_CHARS:
            break
    return "\n\n".join(parts)
