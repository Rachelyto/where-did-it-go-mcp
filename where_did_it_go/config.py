"""Central configuration. Every tunable can be overridden with an environment variable."""
from __future__ import annotations

import os
from pathlib import Path

APP_NAME = "where-did-it-go"
APP_VERSION = "0.1.0"


def _env_positive_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = float(raw)
    except ValueError:
        raise RuntimeError(f"{name} must be a number, got {raw!r}") from None
    if value <= 0:
        raise RuntimeError(f"{name} must be greater than zero, got {raw!r}")
    return value


def db_path() -> Path:
    """Location of the local SQLite index (override with WDIG_DB)."""
    env = os.environ.get("WDIG_DB")
    if env:
        return Path(env).expanduser()
    return Path.home() / ".where_did_it_go" / "index.db"


# ------------------------------------------------------------------ what gets indexed
SUPPORTED_EXTENSIONS = {".txt", ".md", ".pdf", ".docx", ".xlsx", ".csv", ".py", ".cs", ".json"}

# Extra extensions the user never wants indexed (WDIG_EXCLUDE_EXT=".json,.csv").
EXCLUDED_EXTENSIONS = {
    e.strip().lower() if e.strip().startswith(".") else "." + e.strip().lower()
    for e in os.environ.get("WDIG_EXCLUDE_EXT", "").split(",")
    if e.strip()
}

# Credential stores: never walked, and never accepted as (or inside) a root.
SENSITIVE_DIR_NAMES = {".ssh", ".aws", ".gnupg", ".kube", ".azure", ".docker", ".password-store"}

# Directory names skipped while walking (compared case-insensitively). Deliberately short:
# silently skipping a folder the user chose is surprising, and skips are counted in the summary.
EXCLUDED_DIR_NAMES = {
    ".git", ".svn", ".hg", "node_modules", "__pycache__", ".venv", "venv", ".idea", ".vscode",
    "$recycle.bin", "system volume information", "appdata",
} | SENSITIVE_DIR_NAMES

# A registered root may not be, or lie inside, a folder with one of these names.
ROOT_BLOCKED_PARTS = SENSITIVE_DIR_NAMES | {"appdata"}

# Files whose *name* suggests credentials are skipped unless WDIG_INDEX_SENSITIVE_NAMES=1.
# A heuristic, not data-loss prevention: it has false positives and false negatives.
SENSITIVE_NAME_REGEX = (
    r"(?<![a-z])(passwords?|passwd|credentials?|secrets?|private[_ -]?keys?|"
    r"id_rsa|id_ed25519|api[_-]?keys?)(?![a-z])"
)


def index_sensitive_names() -> bool:
    return os.environ.get("WDIG_INDEX_SENSITIVE_NAMES", "0") == "1"


def allowed_roots() -> list[str]:
    """Optional hard allowlist (WDIG_ALLOWED_ROOTS, separated by os.pathsep: ';' on Windows).

    When set, index_directory refuses any folder outside it, so a confused or manipulated AI
    assistant cannot widen the indexed area. Set it in the MCP client's server configuration.
    """
    raw = os.environ.get("WDIG_ALLOWED_ROOTS", "")
    return [p.strip().strip('"') for p in raw.split(os.pathsep) if p.strip()]


def blocked_root_prefixes() -> list[Path]:
    """System folders that can never be indexed (resolved from the environment, not hard-coded)."""
    if os.name == "nt":
        names = ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramW6432", "ProgramData")
        found = [os.environ.get(n) for n in names]
        return [Path(p) for p in found if p]
    return [Path(p) for p in ("/etc", "/proc", "/sys", "/dev", "/boot", "/bin", "/sbin", "/usr", "/lib")]


# ------------------------------------------------------------------------------ limits
MAX_FILE_SIZE_BYTES = int(_env_positive_float("WDIG_MAX_FILE_MB", 25) * 1024 * 1024)
MAX_EXTRACTED_CHARS = int(_env_positive_float("WDIG_MAX_CHARS", 400_000))
MAX_EXTRACT_SECONDS = _env_positive_float("WDIG_MAX_EXTRACT_SECONDS", 20)
# One index_directory call stops after this long and reports complete=false; calling it again
# continues (unchanged files are skipped quickly). Keeps calls under MCP client timeouts.
CALL_BUDGET_SECONDS = _env_positive_float("WDIG_CALL_BUDGET_SECONDS", 45)

MAX_PDF_PAGES = 200
MAX_SPREADSHEET_ROWS_PER_SHEET = 5000
MAX_ZIP_UNCOMPRESSED_BYTES = 300 * 1024 * 1024
MAX_ZIP_ENTRIES = 5000
MAX_ZIP_RATIO = 200

MAX_QUERY_CHARS = 1000
MAX_QUERY_TERMS = 12
DEFAULT_SEARCH_LIMIT = 10
MAX_SEARCH_LIMIT = 50
MAX_RECENT_DAYS = 36500
SNIPPET_CHARS = 300
DEFAULT_CONTENT_CHARS = 8000
MAX_CONTENT_CHARS = 30000
COMMIT_EVERY_FILES = 50
