from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from loci.palace.content import content_hash_for_path
from loci.palace.db import get_root_path, open_db

KNOWN_BLIND_SPOTS = [
    "dynamic dispatch and reflection, such as getattr(obj, name)() or string-based callbacks, are not visible to this static scan",
    "name-based matching can over-include references across unrelated symbols that share the same name",
]
BASH_CONFIDENCE_NOTE = "bash extraction uses a line-scanner fallback rather than full tree-walking"


def neighborhood(db_path: Path | str, query: str) -> dict[str, Any]:
    conn = open_db(db_path)
    center = conn.execute(
        """
        SELECT
            s.id, s.name, s.kind, f.path, f.language, f.content_hash,
            s.line_start, s.line_end, s.signature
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
        SELECT DISTINCT
            s.id, s.name, s.kind, f.path, f.language, f.content_hash,
            s.line_start, s.line_end, s.signature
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
        SELECT DISTINCT
            s.id, s.name, s.kind, f.path, f.language, f.content_hash,
            s.line_start, s.line_end, s.signature
        FROM loci_references r
        JOIN loci_symbols s ON s.id = r.from_symbol_id
        JOIN loci_files f ON f.id = s.file_id
        WHERE r.to_symbol_name = ?
        ORDER BY s.name
        """,
        (center["name"],),
    ).fetchall()
    possible_collisions = conn.execute(
        """
        SELECT COUNT(*)
        FROM (
            SELECT DISTINCT f.path, s.line_start
            FROM loci_symbols s
            JOIN loci_files f ON f.id = s.file_id
            WHERE s.name = ?
        )
        """,
        (center["name"],),
    ).fetchone()[0]
    center_node = _row_to_node(center)
    neighbors = [_row_to_node(row) for row in [*incoming, *outgoing]]
    freshness = _freshness(conn, db_path, [center, *incoming, *outgoing])
    payload = {
        "query": query,
        "center": center_node,
        "neighbors": neighbors,
        "coverage": {
            "match_mode": "name-based",
            "possible_collisions": possible_collisions,
            "known_blind_spots": KNOWN_BLIND_SPOTS,
            "language_confidence": _language_confidence(center_node, neighbors),
            "index_possibly_stale": bool(
                freshness["stale_files"] or freshness["missing_files"]
            ),
            "freshness": freshness,
        },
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
        "language": row["language"],
        "lines": [row["line_start"], row["line_end"]],
        "signature": row["signature"],
    }


def _language_confidence(center: dict[str, Any], neighbors: list[dict[str, Any]]) -> list[dict[str, Any]]:
    entries = [("center", center), *(("neighbor", node) for node in neighbors)]
    return [
        {
            "role": role,
            "name": node["name"],
            "file": node["file"],
            "language": "bash",
            "confidence": "lower",
            "note": BASH_CONFIDENCE_NOTE,
        }
        for role, node in entries
        if node["language"] == "bash"
    ]


def _freshness(conn: Any, db_path: Path | str, rows: list[Any]) -> dict[str, Any]:
    root = _indexed_root(conn, db_path)
    indexed_hash_by_path: dict[str, str] = {}
    for row in rows:
        indexed_hash_by_path.setdefault(row["path"], row["content_hash"])

    stale_files: list[str] = []
    missing_files: list[str] = []
    for rel_path, indexed_hash in indexed_hash_by_path.items():
        source_path = root / rel_path
        try:
            current_hash = content_hash_for_path(source_path)
        except FileNotFoundError:
            missing_files.append(rel_path)
            continue
        if current_hash != indexed_hash:
            stale_files.append(rel_path)

    return {
        "stale_files": stale_files,
        "missing_files": missing_files,
        "checked_at": datetime.now(UTC).isoformat(),
    }


def _indexed_root(conn: Any, db_path: Path | str) -> Path:
    stored_root = get_root_path(conn)
    return Path(stored_root) if stored_root else Path(db_path).resolve().parent
