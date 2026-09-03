from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA_VERSION = 1


def open_db(db_path: Path | str) -> sqlite3.Connection:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    _ensure_schema(conn)
    return conn


def _ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS loci_meta (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            schema_version INTEGER NOT NULL,
            root_path TEXT NOT NULL DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS loci_files (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            path TEXT NOT NULL UNIQUE,
            language TEXT NOT NULL,
            content_hash TEXT NOT NULL,
            line_count INTEGER NOT NULL
        );

        CREATE TABLE IF NOT EXISTS loci_symbols (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            file_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            kind TEXT NOT NULL,
            line_start INTEGER NOT NULL,
            line_end INTEGER NOT NULL,
            signature TEXT NOT NULL DEFAULT '',
            FOREIGN KEY (file_id) REFERENCES loci_files(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS loci_references (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            from_symbol_id INTEGER NOT NULL,
            to_symbol_name TEXT NOT NULL,
            ref_kind TEXT NOT NULL DEFAULT 'call',
            line INTEGER NOT NULL,
            FOREIGN KEY (from_symbol_id) REFERENCES loci_symbols(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS loci_commits (
            hash TEXT PRIMARY KEY,
            date TEXT NOT NULL,
            author TEXT NOT NULL,
            message TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS loci_commit_files (
            commit_hash TEXT NOT NULL,
            path TEXT NOT NULL,
            FOREIGN KEY (commit_hash) REFERENCES loci_commits(hash) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS loci_receipts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            command TEXT NOT NULL,
            reason TEXT NOT NULL,
            allowed INTEGER NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE INDEX IF NOT EXISTS idx_loci_symbols_name ON loci_symbols(name);
        CREATE INDEX IF NOT EXISTS idx_loci_refs_from ON loci_references(from_symbol_id);
        CREATE INDEX IF NOT EXISTS idx_loci_refs_to ON loci_references(to_symbol_name);
        CREATE INDEX IF NOT EXISTS idx_loci_commit_files_path ON loci_commit_files(path);
        """
    )
    row = conn.execute("SELECT schema_version FROM loci_meta WHERE id = 1").fetchone()
    if row is None:
        conn.execute("INSERT INTO loci_meta (id, schema_version) VALUES (1, ?)", (SCHEMA_VERSION,))
    else:
        conn.execute("UPDATE loci_meta SET schema_version = ? WHERE id = 1", (SCHEMA_VERSION,))
    conn.commit()


def set_root_path(conn: sqlite3.Connection, root_path: Path | str) -> None:
    conn.execute("UPDATE loci_meta SET root_path = ? WHERE id = 1", (str(root_path),))


def get_root_path(conn: sqlite3.Connection) -> str:
    row = conn.execute("SELECT root_path FROM loci_meta WHERE id = 1").fetchone()
    return str(row["root_path"]) if row is not None else ""
