from __future__ import annotations

import ast
import hashlib
import sqlite3
import subprocess
from dataclasses import dataclass
from pathlib import Path

from loci.palace.db import open_db, set_root_path

SKIP_DIRS = {
    ".git",
    ".venv",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
    ".worktrees",
    "target",
    "node_modules",
    "dist",
    "build",
}


@dataclass(frozen=True)
class IndexStats:
    files: int
    symbols: int
    references: int
    commits: int
    skipped: tuple[str, ...] = ()


def index_project(root: Path | str, db_path: Path | str) -> IndexStats:
    root_path = Path(root).resolve()
    conn = open_db(db_path)
    set_root_path(conn, root_path)
    conn.execute("DELETE FROM loci_references")
    conn.execute("DELETE FROM loci_symbols")
    conn.execute("DELETE FROM loci_files")
    conn.execute("DELETE FROM loci_commit_files")
    conn.execute("DELETE FROM loci_commits")

    symbols = 0
    references = 0
    skipped: list[str] = []
    for file_path in _python_files(root_path):
        rel = file_path.relative_to(root_path).as_posix()
        text = file_path.read_text(encoding="utf-8", errors="replace")
        try:
            parsed = ast.parse(text, filename=rel)
        except SyntaxError:
            # A single malformed file (scratch script, broken prototype) must
            # not take down the whole index -- skip it and keep going. Found
            # via real-world testing against magellan's own
            # .internal/python-prototype/test_graph.py (a real syntax error).
            skipped.append(rel)
            continue
        file_id = _insert_file(conn, rel, text)
        for node in ast.walk(parsed):
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                symbol_id = _insert_symbol(conn, file_id, node, _kind(node), _signature(node))
                symbols += 1
                for call_name, line in _calls_inside(node):
                    conn.execute(
                        """
                        INSERT INTO loci_references (from_symbol_id, to_symbol_name, ref_kind, line)
                        VALUES (?, ?, 'call', ?)
                        """,
                        (symbol_id, call_name, line),
                    )
                    references += 1

    commits = _index_git_history(conn, root_path)
    conn.commit()
    conn.close()
    total_files = len(list(_python_files(root_path)))
    return IndexStats(
        files=total_files - len(skipped),
        symbols=symbols,
        references=references,
        commits=commits,
        skipped=tuple(skipped),
    )


def _python_files(root: Path) -> list[Path]:
    paths: list[Path] = []
    for path in root.rglob("*.py"):
        if any(part in SKIP_DIRS for part in path.relative_to(root).parts):
            continue
        paths.append(path)
    return sorted(paths)


SymbolNode = ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef


def _insert_file(conn: sqlite3.Connection, rel: str, text: str) -> int:
    digest = hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()
    line_count = text.count("\n") + (0 if text.endswith("\n") else 1)
    cur = conn.execute(
        """
        INSERT INTO loci_files (path, language, content_hash, line_count)
        VALUES (?, 'python', ?, ?)
        """,
        (rel, digest, line_count),
    )
    if cur.lastrowid is None:
        raise RuntimeError("loci_files insert did not return a row id")
    return cur.lastrowid


def _insert_symbol(
    conn: sqlite3.Connection,
    file_id: int,
    node: SymbolNode,
    kind: str,
    signature: str,
) -> int:
    end_lineno = node.end_lineno or node.lineno
    cur = conn.execute(
        """
        INSERT INTO loci_symbols (file_id, name, kind, line_start, line_end, signature)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (file_id, node.name, kind, node.lineno, end_lineno, signature),
    )
    if cur.lastrowid is None:
        raise RuntimeError("loci_symbols insert did not return a row id")
    return cur.lastrowid


def _kind(node: SymbolNode) -> str:
    if isinstance(node, ast.ClassDef):
        return "class"
    if isinstance(node, ast.AsyncFunctionDef):
        return "async_function"
    return "function"


def _signature(node: SymbolNode) -> str:
    if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
        return node.name
    args = [arg.arg for arg in node.args.args]
    return f"{node.name}({', '.join(args)})"


def _calls_inside(node: ast.AST) -> list[tuple[str, int]]:
    calls: list[tuple[str, int]] = []
    for child in ast.walk(node):
        if isinstance(child, ast.Call):
            name = _call_name(child.func)
            if name:
                calls.append((name, getattr(child, "lineno", getattr(node, "lineno", 1))))
    return calls


def _call_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _index_git_history(conn: sqlite3.Connection, root: Path) -> int:
    git_dir = root / ".git"
    if not git_dir.exists():
        return 0
    result = subprocess.run(
        ["git", "log", "--name-only", "--format=%H%x1f%cI%x1f%an%x1f%s"],
        cwd=root,
        text=True,
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        return 0
    commits = 0
    current_hash = ""
    for raw in result.stdout.splitlines():
        line = raw.strip()
        if not line:
            continue
        parts = line.split("\x1f")
        if len(parts) == 4:
            current_hash = parts[0]
            conn.execute(
                """
                INSERT OR REPLACE INTO loci_commits (hash, date, author, message)
                VALUES (?, ?, ?, ?)
                """,
                tuple(parts),
            )
            commits += 1
        elif current_hash:
            conn.execute(
                "INSERT INTO loci_commit_files (commit_hash, path) VALUES (?, ?)",
                (current_hash, line),
            )
    return commits
