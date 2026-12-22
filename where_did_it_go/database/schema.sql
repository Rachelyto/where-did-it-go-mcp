-- Directories the user explicitly approved. Nothing outside these is searchable or readable.
CREATE TABLE IF NOT EXISTS roots (
    path     TEXT PRIMARY KEY,
    added_at REAL NOT NULL
);

-- File metadata only (cheap to scan and list). Extracted text lives only in files_fts.
CREATE TABLE IF NOT EXISTS files (
    id             INTEGER PRIMARY KEY,
    name           TEXT NOT NULL,
    path           TEXT NOT NULL UNIQUE,
    extension      TEXT NOT NULL,
    size           INTEGER NOT NULL,
    modified_at    REAL NOT NULL,
    content_hash   TEXT,
    indexed_at     REAL NOT NULL,
    extract_status TEXT NOT NULL DEFAULT 'ok',   -- ok | empty | truncated | error
    extract_note   TEXT
);
CREATE INDEX IF NOT EXISTS idx_files_modified ON files(modified_at);
CREATE INDEX IF NOT EXISTS idx_files_ext      ON files(extension);

-- Full-text index (rowid = files.id). `folders` is the directory path RELATIVE to the approved
-- root, so folders above the root (for example the user's own account name) never match a search.
CREATE VIRTUAL TABLE IF NOT EXISTS files_fts USING fts5(
    name, folders, content,
    tokenize = 'porter unicode61 remove_diacritics 2'
);

PRAGMA user_version = 1;
