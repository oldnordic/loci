from __future__ import annotations

from pathlib import Path
from typing import Any

from loci.palace.db import open_db


def neighborhood(db_path: Path | str, query: str) -> dict[str, Any]:
    conn = open_db(db_path)
    center = conn.execute(
        """
        SELECT s.id, s.name, s.kind, f.path, s.line_start, s.line_end, s.signature
        FROM loci_symbols s
        JOIN loci_files f ON f.id = s.file_id
        WHERE s.name = ?
        ORDER BY s.id
        LIMIT 1
        """,
        (query,),
    ).fetchone()
    if center is None:
        conn.close()
        raise LookupError(query)

    outgoing = conn.execute(
        """
        SELECT DISTINCT s.id, s.name, s.kind, f.path, s.line_start, s.line_end, s.signature
        FROM loci_references r
        JOIN loci_symbols s ON s.name = r.to_symbol_name
        JOIN loci_files f ON f.id = s.file_id
        WHERE r.from_symbol_id = ?
        ORDER BY s.name
        """,
        (center["id"],),
    ).fetchall()
    incoming = conn.execute(
        """
        SELECT DISTINCT s.id, s.name, s.kind, f.path, s.line_start, s.line_end, s.signature
        FROM loci_references r
        JOIN loci_symbols s ON s.id = r.from_symbol_id
        JOIN loci_files f ON f.id = s.file_id
        WHERE r.to_symbol_name = ?
        ORDER BY s.name
        """,
        (center["name"],),
    ).fetchall()
    payload = {
        "query": query,
        "center": _row_to_node(center),
        "neighbors": [_row_to_node(row) for row in [*incoming, *outgoing]],
        "receipt": {"db": str(db_path), "mode": "neighborhood-first"},
    }
    conn.close()
    return payload


def _row_to_node(row: Any) -> dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "kind": row["kind"],
        "file": row["path"],
        "lines": [row["line_start"], row["line_end"]],
        "signature": row["signature"],
    }
