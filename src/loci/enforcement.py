from __future__ import annotations

import ast
import sys
from pathlib import Path

FORBIDDEN_TEXT = ("todo", "fixme", "for now", "placeholder", "fake result")
SCAN_EXCLUDES = {Path("src/loci/enforcement.py")}


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    root = Path(args[0]) if args else Path.cwd()
    failures = scan(root)
    for failure in failures:
        print(failure)
    return 1 if failures else 0


def scan(root: Path) -> list[str]:
    src = root / "src" / "loci"
    failures: list[str] = []
    if not src.exists():
        return failures
    for path in sorted(src.rglob("*.py")):
        rel = path.relative_to(root)
        if rel in SCAN_EXCLUDES:
            continue
        failures.extend(_scan_file(path, root))
    return failures


def _scan_file(path: Path, root: Path) -> list[str]:
    rel = path.relative_to(root)
    text = path.read_text(encoding="utf-8", errors="replace")
    failures = [
        f"{rel}: forbidden text {token!r}" for token in FORBIDDEN_TEXT if token in text.lower()
    ]
    tree = ast.parse(text, filename=str(rel))
    for node in ast.walk(tree):
        if isinstance(node, ast.Raise) and _raises_not_implemented(node):
            failures.append(f"{rel}:{node.lineno}: NotImplementedError is forbidden")
        if (
            isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
            and len(node.body) == 1
            and isinstance(node.body[0], ast.Pass)
        ):
            failures.append(f"{rel}:{node.lineno}: pass-only block is forbidden")
    return failures


def _raises_not_implemented(node: ast.Raise) -> bool:
    exc = node.exc
    if isinstance(exc, ast.Call) and isinstance(exc.func, ast.Name):
        return exc.func.id == "NotImplementedError"
    if isinstance(exc, ast.Name):
        return exc.id == "NotImplementedError"
    return False


if __name__ == "__main__":
    sys.exit(main())
