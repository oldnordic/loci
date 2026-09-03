from __future__ import annotations

import hashlib
import re
import sqlite3
import subprocess
from bisect import bisect_right
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tree_sitter import Node
from tree_sitter_language_pack import get_parser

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

LANGUAGES_BY_SUFFIX = {
    ".py": "python",
    ".rs": "rust",
    ".sh": "bash",
    ".ts": "typescript",
    ".tsx": "tsx",
    ".js": "javascript",
    ".jsx": "javascript",
    ".c": "c",
    ".h": "c",
    ".cpp": "cpp",
    ".hpp": "cpp",
    ".cc": "cpp",
    ".cxx": "cpp",
    ".cu": "cpp",
    ".hip": "cpp",
    ".go": "go",
}

CALL_NODES = {"call", "call_expression"}
SYMBOL_NODE_TYPES = {
    "python": {"function_definition", "class_definition"},
    "rust": {"function_item", "struct_item", "impl_item", "enum_item"},
    "bash": {"function_definition"},
    "typescript": {"function_declaration", "class_declaration", "method_definition"},
    "tsx": {"function_declaration", "class_declaration", "method_definition"},
    "javascript": {"function_declaration", "class_declaration", "method_definition"},
    "c": {"function_definition", "struct_specifier"},
    "cpp": {"function_definition", "struct_specifier", "class_specifier"},
    "go": {"function_declaration", "method_declaration", "type_declaration"},
}


@dataclass(frozen=True)
class IndexStats:
    files: int
    symbols: int
    references: int
    commits: int
    skipped: tuple[str, ...] = ()


@dataclass(frozen=True)
class SourceFile:
    path: Path
    language: str


@dataclass(frozen=True)
class Symbol:
    name: str
    kind: str
    line_start: int
    line_end: int
    signature: str
    calls: tuple[tuple[str, int], ...]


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
    files = _source_files(root_path)
    parsers: dict[str, Any] = {}
    for source in files:
        rel = source.path.relative_to(root_path).as_posix()
        text = source.path.read_text(encoding="utf-8", errors="replace")
        source_bytes = text.encode("utf-8", errors="replace")
        try:
            parser = parsers.setdefault(source.language, get_parser(source.language))
            tree = parser.parse(source_bytes)
        except Exception:
            skipped.append(rel)
            continue
        if tree.root_node.has_error:
            skipped.append(rel)
            continue

        file_id = _insert_file(conn, rel, source.language, text)
        for symbol in _symbols(source.language, tree.root_node, text, source_bytes):
            symbol_id = _insert_symbol(conn, file_id, symbol)
            symbols += 1
            for call_name, line in symbol.calls:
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
    return IndexStats(
        files=len(files) - len(skipped),
        symbols=symbols,
        references=references,
        commits=commits,
        skipped=tuple(skipped),
    )


def _source_files(root: Path) -> list[SourceFile]:
    paths: list[SourceFile] = []
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        rel_parts = path.relative_to(root).parts
        if any(part in SKIP_DIRS for part in rel_parts):
            continue
        language = LANGUAGES_BY_SUFFIX.get(path.suffix)
        if language is None:
            continue
        paths.append(SourceFile(path, language))
    return sorted(paths, key=lambda source: source.path)


def _insert_file(conn: sqlite3.Connection, rel: str, language: str, text: str) -> int:
    digest = hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()
    line_count = text.count("\n") + (0 if text.endswith("\n") else 1)
    cur = conn.execute(
        """
        INSERT INTO loci_files (path, language, content_hash, line_count)
        VALUES (?, ?, ?, ?)
        """,
        (rel, language, digest, line_count),
    )
    if cur.lastrowid is None:
        raise RuntimeError("loci_files insert did not return a row id")
    return cur.lastrowid


def _insert_symbol(conn: sqlite3.Connection, file_id: int, symbol: Symbol) -> int:
    cur = conn.execute(
        """
        INSERT INTO loci_symbols (file_id, name, kind, line_start, line_end, signature)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            file_id,
            symbol.name,
            symbol.kind,
            symbol.line_start,
            symbol.line_end,
            symbol.signature,
        ),
    )
    if cur.lastrowid is None:
        raise RuntimeError("loci_symbols insert did not return a row id")
    return cur.lastrowid


def _symbols(language: str, root: Node, text: str, source_bytes: bytes) -> list[Symbol]:
    if language == "bash":
        return _bash_symbols(text)
    line_starts = _line_starts(source_bytes)
    symbols: list[Symbol] = []
    for node in _walk(root):
        symbol = _symbol_for_node(language, node, source_bytes, line_starts)
        if symbol is not None:
            symbols.append(symbol)
    return symbols


def _symbol_for_node(
    language: str, node: Node, source_bytes: bytes, line_starts: list[int]
) -> Symbol | None:
    if node.type == "variable_declarator" and language in {"typescript", "tsx", "javascript"}:
        return _js_variable_function_symbol(node, source_bytes, line_starts)
    if node.type not in SYMBOL_NODE_TYPES[language]:
        return None
    lines = _node_lines(node, source_bytes, line_starts)
    if lines is None:
        return None
    name = _symbol_name(language, node, source_bytes)
    if name is None:
        return None
    return Symbol(
        name=name,
        kind=_symbol_kind(language, node),
        line_start=lines[0],
        line_end=lines[1],
        signature=_signature(language, node, name, source_bytes),
        calls=tuple(_calls_inside(node, source_bytes, line_starts)) if _has_callable_body(node) else (),
    )


def _js_variable_function_symbol(
    node: Node, source_bytes: bytes, line_starts: list[int]
) -> Symbol | None:
    value = node.child_by_field_name("value")
    if value is None or value.type not in {"arrow_function", "function_expression"}:
        return None
    lines = _node_lines(node, source_bytes, line_starts)
    if lines is None:
        return None
    name_node = node.child_by_field_name("name")
    if name_node is None:
        return None
    name = _text(name_node, source_bytes)
    return Symbol(
        name=name,
        kind="function",
        line_start=lines[0],
        line_end=lines[1],
        signature=_signature_text(node, source_bytes),
        calls=tuple(_calls_inside(node, source_bytes, line_starts)),
    )


def _symbol_name(language: str, node: Node, source_bytes: bytes) -> str | None:
    if language == "rust" and node.type == "impl_item":
        type_node = node.child_by_field_name("type")
        return f"impl {_text(type_node, source_bytes)}" if type_node is not None else "impl"
    if language == "go" and node.type == "type_declaration":
        return _first_descendant_text(node, {"type_identifier"}, source_bytes)
    if node.type in {"function_definition", "function_declaration", "function_item", "method_declaration"}:
        name_node = node.child_by_field_name("name")
        if name_node is not None:
            return _text(name_node, source_bytes)
        declarator = node.child_by_field_name("declarator")
        if declarator is not None:
            return _last_descendant_text(
                declarator,
                {"identifier", "field_identifier", "operator_name", "destructor_name"},
                source_bytes,
            )
    if node.type in {"class_definition", "class_declaration", "struct_item", "enum_item"}:
        name_node = node.child_by_field_name("name")
        if name_node is not None:
            return _text(name_node, source_bytes)
        return _first_descendant_text(node, {"identifier", "type_identifier"}, source_bytes)
    if node.type in {"struct_specifier", "class_specifier"}:
        return _first_descendant_text(node, {"type_identifier"}, source_bytes)
    if node.type == "method_definition":
        name_node = node.child_by_field_name("name")
        if name_node is not None:
            return _text(name_node, source_bytes)
        return _first_descendant_text(node, {"property_identifier", "identifier"}, source_bytes)
    return None


def _symbol_kind(language: str, node: Node) -> str:
    if node.type in {"class_definition", "class_declaration", "class_specifier"}:
        return "class"
    if node.type in {"struct_item", "struct_specifier"}:
        return "struct"
    if node.type == "enum_item":
        return "enum"
    if node.type == "impl_item":
        return "impl"
    if node.type == "method_definition" or node.type == "method_declaration":
        return "method"
    if language == "go" and node.type == "type_declaration":
        if _first_descendant(node, {"struct_type"}) is not None:
            return "struct"
        if _first_descendant(node, {"interface_type"}) is not None:
            return "interface"
        return "type"
    return "function"


def _has_callable_body(node: Node) -> bool:
    return node.type in {
        "function_definition",
        "function_declaration",
        "function_item",
        "method_declaration",
        "method_definition",
        "variable_declarator",
    }


def _signature(language: str, node: Node, name: str, source_bytes: bytes) -> str:
    if language == "python" and node.type == "function_definition":
        parameters = node.child_by_field_name("parameters")
        return f"{name}{_text(parameters, source_bytes)}" if parameters is not None else f"{name}()"
    return _signature_text(node, source_bytes)


def _signature_text(node: Node, source_bytes: bytes) -> str:
    return _text(node, source_bytes).splitlines()[0].strip()


def _calls_inside(node: Node, source_bytes: bytes, line_starts: list[int]) -> list[tuple[str, int]]:
    calls: list[tuple[str, int]] = []
    for child in _walk(node):
        if child is node:
            continue
        if child.type not in CALL_NODES:
            continue
        function_node = child.child_by_field_name("function")
        name = _call_name(function_node, source_bytes)
        if name:
            line = _node_start_line(child, source_bytes, line_starts)
            if line is not None:
                calls.append((name, line))
    return calls


BASH_FUNCTION_RE = re.compile(
    r"^\s*(?:function\s+)?(?P<name>[A-Za-z_][A-Za-z0-9_]*)\s*(?:\(\s*\))?\s*\{"
)
BASH_CALL_RE = re.compile(r"^\s*(?P<name>[A-Za-z_][A-Za-z0-9_.:-]*)\b")
BASH_NON_CALL_WORDS = {
    "case",
    "do",
    "done",
    "elif",
    "else",
    "esac",
    "fi",
    "for",
    "function",
    "if",
    "in",
    "then",
    "until",
    "while",
}


def _bash_symbols(text: str) -> list[Symbol]:
    lines = text.splitlines()
    symbols: list[Symbol] = []
    index = 0
    while index < len(lines):
        match = BASH_FUNCTION_RE.match(lines[index])
        if match is None:
            index += 1
            continue
        name = match.group("name")
        start = index + 1
        end = _bash_function_end(lines, index)
        body_lines = lines[index + 1 : end]
        calls = tuple(_bash_calls(body_lines, start + 1))
        symbols.append(
            Symbol(
                name=name,
                kind="function",
                line_start=start,
                line_end=end,
                signature=lines[index].strip(),
                calls=calls,
            )
        )
        index = end
    return symbols


def _bash_function_end(lines: list[str], start_index: int) -> int:
    depth = 0
    for index in range(start_index, len(lines)):
        line = _strip_bash_comment(lines[index])
        depth += line.count("{")
        depth -= line.count("}")
        if depth <= 0 and index > start_index:
            return index + 1
        if depth <= 0 and "}" in line:
            return index + 1
    return len(lines)


def _bash_calls(lines: list[str], first_line: int) -> list[tuple[str, int]]:
    calls: list[tuple[str, int]] = []
    for offset, raw_line in enumerate(lines):
        line = _strip_bash_comment(raw_line).strip()
        if not line or line.startswith(("}", ";;")):
            continue
        match = BASH_CALL_RE.match(line)
        if match is None:
            continue
        name = match.group("name")
        if name in BASH_NON_CALL_WORDS or "=" in name:
            continue
        calls.append((name, first_line + offset))
    return calls


def _strip_bash_comment(line: str) -> str:
    return line.split("#", 1)[0]


def _call_name(node: Node | None, source_bytes: bytes) -> str | None:
    if node is None:
        return None
    if node.type in {
        "identifier",
        "field_identifier",
        "property_identifier",
        "type_identifier",
        "scoped_identifier",
        "qualified_identifier",
    }:
        leaf = _last_descendant_text(
            node,
            {"identifier", "field_identifier", "property_identifier", "type_identifier"},
            source_bytes,
        )
        return leaf if leaf is not None else _text(node, source_bytes)
    return _last_descendant_text(
        node,
        {"identifier", "field_identifier", "property_identifier", "type_identifier"},
        source_bytes,
    )


def _walk(node: Node) -> list[Node]:
    nodes: list[Node] = []
    stack = [node]
    while stack:
        current = stack.pop()
        nodes.append(current)
        stack.extend(reversed(current.children))
    return nodes


def _first_descendant(node: Node, types: set[str]) -> Node | None:
    for child in _walk(node):
        if child.type in types:
            return child
    return None


def _first_descendant_text(node: Node, types: set[str], source_bytes: bytes) -> str | None:
    found = _first_descendant(node, types)
    return _text(found, source_bytes) if found is not None else None


def _last_descendant_text(node: Node, types: set[str], source_bytes: bytes) -> str | None:
    found = None
    for child in _walk(node):
        if child.type in types:
            found = child
    return _text(found, source_bytes) if found is not None else None


def _text(node: Node | None, source_bytes: bytes) -> str:
    if node is None:
        return ""
    start = node.start_byte
    end = node.end_byte
    if start < 0 or end < start or end > len(source_bytes):
        return ""
    return source_bytes[start:end].decode("utf-8", errors="replace")


def _line_starts(source_bytes: bytes) -> list[int]:
    starts = [0]
    for index, byte in enumerate(source_bytes):
        if byte == 10:
            starts.append(index + 1)
    return starts


def _node_lines(node: Node, source_bytes: bytes, line_starts: list[int]) -> tuple[int, int] | None:
    start = node.start_byte
    end = node.end_byte
    if start < 0 or end < start or end > len(source_bytes):
        return None
    return _byte_line(start, line_starts), _byte_line(max(start, end - 1), line_starts)


def _node_start_line(node: Node, source_bytes: bytes, line_starts: list[int]) -> int | None:
    start = node.start_byte
    if start < 0 or start > len(source_bytes):
        return None
    return _byte_line(start, line_starts)


def _byte_line(byte_offset: int, line_starts: list[int]) -> int:
    return bisect_right(line_starts, byte_offset)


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
