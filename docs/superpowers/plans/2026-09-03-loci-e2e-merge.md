# Loci End-to-End Merge Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make `loci` work end to end as a three-verb memory-palace code tool over real source files, real git history, and one SQLite database.

**Architecture:** Keep `loci` as the integration owner. Port proven behavior from `grounded-index` into `loci.palace.index` and proven behavior from `grounded-graph` into `loci.palace.graph`, while preserving the small public CLI. Every feature starts with a failing test that runs `python -m loci` or inspects real SQLite rows.

**Tech Stack:** Python 3.11+, uv, SQLite, argparse, tree-sitter when available, git CLI, pytest, ruff, mypy, local git hooks.

---

## File Structure

- `src/loci/__main__.py`: consolidated Python program entrypoint invoked with `python -m loci`.
- `src/loci/cli.py`: public three-verb CLI and output routing.
- `src/loci/palace/db.py`: SQLite schema, migrations, receipt helpers, and connection ownership.
- `src/loci/palace/index.py`: repository walk, parser dispatch, file/symbol/reference/import persistence.
- `src/loci/palace/graph.py`: symbol resolution, neighborhood assembly, source excerpt budgeting.
- `src/loci/palace/history.py`: commit indexing and history query assembly.
- `src/loci/palace/receipts.py`: command receipts for accepted and rejected CLI paths.
- `src/loci/enforcement.py`: package-owned local gate that blocks unfinished or fabricated library code.
- `.githooks/pre-commit`: hook that runs package enforcement, tests, ruff, mypy, and real CLI smoke.
- `tests/fixtures.py`: helpers that create real temporary git repositories.
- `tests/test_e2e_loci.py`: `python -m loci` acceptance tests.
- `tests/test_db_contract.py`: SQLite schema and receipt assertions.
- `tests/test_enforcement.py`: gate behavior tests.

## Task 1: End-to-End Acceptance Test

**Files:**
- Modify: `tests/test_cli_contract.py`
- Add: `tests/fixtures.py`
- Add: `tests/test_e2e_loci.py`

- [ ] **Step 1: Write the failing installed-CLI test**

Add this test file:

```python
from __future__ import annotations

import json
import subprocess
from pathlib import Path

from tests.fixtures import make_git_project


def run_loci(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["uv", "run", "--extra", "dev", "python", "-m", "loci", *args],
        cwd=Path(__file__).resolve().parents[1],
        text=True,
        capture_output=True,
        check=False,
    )


def test_loci_indexes_queries_history_and_receipts_real_repo(tmp_path: Path) -> None:
    repo = make_git_project(tmp_path)
    db = tmp_path / "loci.db"

    index = run_loci(repo, "--db", str(db), "--root", str(repo), "index", str(repo))
    assert index.returncode == 0, index.stderr

    neighborhood = run_loci(
        repo,
        "--db",
        str(db),
        "--root",
        str(repo),
        "--output",
        "json",
        "neighborhood",
        "add",
    )
    assert neighborhood.returncode == 0, neighborhood.stderr
    hood = json.loads(neighborhood.stdout)
    assert hood["center"]["name"] == "add"
    assert {node["name"] for node in hood["neighbors"]} >= {"total", "test_total"}
    assert hood["receipt"]["row_counts"]["symbols"] >= 3

    history = run_loci(
        repo,
        "--db",
        str(db),
        "--root",
        str(repo),
        "--output",
        "json",
        "history",
        "calc.py",
    )
    assert history.returncode == 0, history.stderr
    hist = json.loads(history.stdout)
    assert [commit["subject"] for commit in hist["commits"]] == [
        "change calc room",
        "add calc room",
    ]
```

- [ ] **Step 2: Add the real git fixture**

Add this helper:

```python
from __future__ import annotations

import subprocess
from pathlib import Path


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, text=True, capture_output=True, check=True)


def make_git_project(tmp_path: Path) -> Path:
    repo = tmp_path / "project"
    repo.mkdir()
    git(repo, "init")
    git(repo, "config", "user.email", "loci@example.test")
    git(repo, "config", "user.name", "Loci Test")
    (repo / ".gitignore").write_text("build/\n*.pyc\n", encoding="utf-8")
    (repo / "calc.py").write_text(
        "def add(a, b):\n"
        "    return a + b\n\n"
        "def total(xs):\n"
        "    acc = 0\n"
        "    for x in xs:\n"
        "        acc = add(acc, x)\n"
        "    return acc\n",
        encoding="utf-8",
    )
    (repo / "test_calc.py").write_text(
        "from calc import total\n\n"
        "def test_total():\n"
        "    assert total([1, 2, 3]) == 6\n",
        encoding="utf-8",
    )
    (repo / "build").mkdir()
    (repo / "build" / "generated.py").write_text("def ignored():\n    return 0\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "add calc room")
    (repo / "calc.py").write_text(
        "def add(a, b):\n"
        "    result = a + b\n"
        "    return result\n\n"
        "def total(xs):\n"
        "    acc = 0\n"
        "    for x in xs:\n"
        "        acc = add(acc, x)\n"
        "    return acc\n",
        encoding="utf-8",
    )
    git(repo, "add", "calc.py")
    git(repo, "commit", "-m", "change calc room")
    return repo
```

- [ ] **Step 3: Run red**

Run:

```bash
uv run --extra dev python -m pytest tests/test_e2e_loci.py -q
```

Expected: failure because receipts, test-room edges, ignored-file handling, or exact history shape are not implemented yet.

## Task 2: SQLite Contract And Receipts

**Files:**
- Modify: `src/loci/palace/db.py`
- Add: `src/loci/palace/receipts.py`
- Add: `tests/test_db_contract.py`

- [ ] **Step 1: Write failing database contract tests**

Add assertions that a new database contains `loci_files`, `loci_symbols`, `loci_references`, `loci_imports`, `loci_commits`, `loci_commit_files`, `loci_symbol_changes`, and `loci_receipts`.

- [ ] **Step 2: Run red**

Run:

```bash
uv run --extra dev python -m pytest tests/test_db_contract.py -q
```

Expected: failure naming the missing tables.

- [ ] **Step 3: Implement schema migration version 2**

Add missing tables and a helper:

```python
def record_receipt(
    conn: sqlite3.Connection,
    *,
    command: str,
    args_digest: str,
    db_path: str,
    root_path: str,
    exit_code: int,
    row_counts: dict[str, int],
    reason: str = "",
) -> None:
    ...
```

The helper writes one row per CLI command and commits on success.

- [ ] **Step 4: Run green**

Run:

```bash
uv run --extra dev python -m pytest tests/test_db_contract.py tests/test_cli_contract.py -q
```

Expected: all selected tests pass.

## Task 3: Real Parser Port

**Files:**
- Modify: `src/loci/palace/index.py`
- Add: `tests/test_index_real_languages.py`

- [ ] **Step 1: Write failing parser coverage tests**

Create real files in Python and Rust. Assert `loci index` records functions from both files when parser dependencies are available and records parser receipts when a parser is unavailable.

- [ ] **Step 2: Run red**

Run:

```bash
uv run --extra dev python -m pytest tests/test_index_real_languages.py -q
```

Expected: failure because the current indexer only handles Python AST.

- [ ] **Step 3: Port parser behavior**

Bring parser dispatch from `/home/feanor/Projects/grounded-index/src/grounded_index` into `src/loci/palace/index.py` and helper modules under `src/loci/palace/parsers/`. Keep parsing code connected to `loci` tables directly.

- [ ] **Step 4: Run green**

Run:

```bash
uv run --extra dev python -m pytest tests/test_index_real_languages.py tests/test_e2e_loci.py -q
```

Expected: selected tests pass and the ignored generated file is absent from `loci_files`.

## Task 4: Neighborhood Assembly

**Files:**
- Modify: `src/loci/palace/graph.py`
- Add: `tests/test_neighborhood_contract.py`

- [ ] **Step 1: Write failing graph behavior tests**

Use the real git fixture. Assert `neighborhood add` returns:

- center room `add`
- incoming room `total`
- test room `test_total`
- containing file `calc.py`
- bounded source excerpt for each room
- receipt row counts

- [ ] **Step 2: Run red**

Run:

```bash
uv run --extra dev python -m pytest tests/test_neighborhood_contract.py -q
```

Expected: failure because the current packet lacks test-room and excerpt behavior.

- [ ] **Step 3: Port graph behavior**

Bring query and context-pack behavior from `/home/feanor/Projects/grounded-graph/src/grounded_graph` into `src/loci/palace/graph.py` and focused helpers. Keep direct CLI access limited to `neighborhood`.

- [ ] **Step 4: Run green**

Run:

```bash
uv run --extra dev python -m pytest tests/test_neighborhood_contract.py tests/test_e2e_loci.py -q
```

Expected: selected tests pass.

## Task 5: Git History As Palace Layer

**Files:**
- Modify: `src/loci/palace/history.py`
- Modify: `src/loci/palace/index.py`
- Add: `tests/test_history_contract.py`

- [ ] **Step 1: Write failing temporal tests**

Use a real git repo with two commits on `calc.py` and one commit on another file. Assert `history calc.py` returns only relevant commits newest-first and `history add` resolves through the current symbol index to `calc.py`.

- [ ] **Step 2: Run red**

Run:

```bash
uv run --extra dev python -m pytest tests/test_history_contract.py -q
```

Expected: failure because symbol-based history and symbol change rows are not complete.

- [ ] **Step 3: Implement history rows**

Record commit nodes, parent edges, file change edges, and symbol change edges by diffing indexed symbol identity across commits with real git checkouts in temporary worktrees.

- [ ] **Step 4: Run green**

Run:

```bash
uv run --extra dev python -m pytest tests/test_history_contract.py tests/test_e2e_loci.py -q
```

Expected: selected tests pass.

## Task 6: Enforcement Against Dishonest Results

**Files:**
- Modify: `src/loci/enforcement.py`
- Modify: `.githooks/pre-commit`
- Modify: `.githooks/pre-push`
- Modify: `tests/test_enforcement.py`

- [ ] **Step 1: Write failing enforcement tests**

Assert the package gate rejects unfinished implementation markers, pass-only production blocks, direct `subprocess.run` in library code outside approved modules, fabricated-result wording, and a broken `python -m loci` smoke.

- [ ] **Step 2: Run red**

Run:

```bash
uv run --extra dev python -m pytest tests/test_enforcement.py -q
```

Expected: failure because the current gate does not yet scan direct subprocess usage or run the `python -m loci` smoke.

- [ ] **Step 3: Implement the gate**

Extend `src/loci/enforcement.py` to AST-scan library files and allow subprocess only in `history.py`, `index.py`, and `receipts.py` through named helper functions. Add a hook smoke that exercises `uv run python -m loci index`, `uv run python -m loci neighborhood`, and `uv run python -m loci history` against a real temporary git repository.

- [ ] **Step 4: Run green**

Run:

```bash
uv run --extra dev python -m pytest tests/test_enforcement.py -q
```

Expected: selected tests pass.

## Task 7: Full Local Gate

**Files:**
- Modify only files needed by failures from the gate.

- [ ] **Step 1: Run complete verification**

Run:

```bash
uv sync --extra dev
uv run python -m loci.enforcement
uv run python -m pytest
uv run ruff check .
uv run mypy src/loci
.githooks/pre-commit
```

Expected: every command exits `0`.

- [ ] **Step 2: Run live CLI proof**

Run:

```bash
tmp=$(mktemp -d)
cd "$tmp"
git init
git config user.email loci@example.test
git config user.name Loci
printf 'def add(a, b):\n    return a + b\n\ndef total(xs):\n    return add(0, len(xs))\n' > calc.py
git add calc.py
git commit -m 'add calc room'
cd /home/feanor/Projects/loci
uv run --extra dev python -m loci --db "$tmp/loci.db" --root "$tmp" index "$tmp"
uv run --extra dev python -m loci --db "$tmp/loci.db" --root "$tmp" --output json neighborhood add
uv run --extra dev python -m loci --db "$tmp/loci.db" --root "$tmp" --output json history calc.py
```

Expected: index reports at least one file and two rooms; neighborhood returns `add` and `total`; history returns the commit subject `add calc room`.

## Completion Rule

The merge is complete only when Task 7 passes from a fresh `uv` environment and `python -m loci` demonstrates index, neighborhood, and history against a real git repository.
