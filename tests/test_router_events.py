from __future__ import annotations

import json
import sqlite3
import subprocess
from pathlib import Path


def run_loci(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["uv", "run", "--extra", "dev", "python", "-m", "loci", *args],
        cwd=Path.cwd(),
        text=True,
        capture_output=True,
        check=False,
    )


def make_repo(path: Path, symbol: str) -> None:
    path.mkdir()
    subprocess.run(["git", "init"], cwd=path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "loci@example.test"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "Loci Test"], cwd=path, check=True)
    (path / "mod.py").write_text(
        f"def {symbol}():\n"
        "    return 1\n\n"
        "def caller():\n"
        f"    return {symbol}()\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "mod.py"], cwd=path, check=True)
    subprocess.run(["git", "commit", "-m", f"add {symbol} room"], cwd=path, check=True)


def events(db_path: Path) -> list[sqlite3.Row]:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        """
        SELECT command, query, root_path, selected_symbol, result_count, exit_code
        FROM loci_router_events
        ORDER BY id
        """
    ).fetchall()
    conn.close()
    return rows


def test_loci_logs_training_events_per_repo_database_without_cross_project_mixing(
    tmp_path: Path,
) -> None:
    repo_a = tmp_path / "repo_a"
    repo_b = tmp_path / "repo_b"
    make_repo(repo_a, "alpha")
    make_repo(repo_b, "beta")
    db_a = tmp_path / "repo_a.loci.db"
    db_b = tmp_path / "repo_b.loci.db"

    assert run_loci("--db", str(db_a), "--root", str(repo_a), "index", str(repo_a)).returncode == 0
    hood = run_loci(
        "--db",
        str(db_a),
        "--root",
        str(repo_a),
        "--output",
        "json",
        "neighborhood",
        "alpha",
    )
    assert hood.returncode == 0, hood.stderr
    assert json.loads(hood.stdout)["receipt"]["event_id"] == 2
    assert run_loci(
        "--db",
        str(db_a),
        "--root",
        str(repo_a),
        "--output",
        "json",
        "history",
        "mod.py",
    ).returncode == 0
    assert run_loci("--db", str(db_b), "--root", str(repo_b), "index", str(repo_b)).returncode == 0
    assert run_loci(
        "--db",
        str(db_b),
        "--root",
        str(repo_b),
        "--output",
        "json",
        "neighborhood",
        "beta",
    ).returncode == 0

    rows_a = events(db_a)
    rows_b = events(db_b)

    assert [row["command"] for row in rows_a] == ["index", "neighborhood", "history"]
    assert [row["command"] for row in rows_b] == ["index", "neighborhood"]
    assert {row["root_path"] for row in rows_a} == {str(repo_a.resolve())}
    assert {row["root_path"] for row in rows_b} == {str(repo_b.resolve())}
    assert rows_a[1]["query"] == "alpha"
    assert rows_a[1]["selected_symbol"] == "alpha"
    assert rows_a[1]["result_count"] == 1
    assert rows_b[1]["query"] == "beta"
    assert rows_b[1]["selected_symbol"] == "beta"
