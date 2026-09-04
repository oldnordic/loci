from __future__ import annotations

import json
import sqlite3
import subprocess
import tomllib
from contextlib import suppress
from pathlib import Path

from loci.palace.graph import neighborhood as graph_neighborhood


def run_loci(tmp_path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["uv", "run", "--extra", "dev", "python", "-m", "loci", *args],
        cwd=Path.cwd(),
        text=True,
        capture_output=True,
        check=False,
    )


def test_cli_exposes_only_three_verbs(tmp_path: Path) -> None:
    result = run_loci(tmp_path, "--help")

    assert result.returncode == 0
    help_text = result.stdout
    assert "{index,neighborhood,history}" in help_text
    for forbidden in ("read", "symbols", "context", "callers", "callees", "impact", "affected"):
        assert forbidden not in help_text


def test_project_does_not_define_generated_console_script() -> None:
    pyproject = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))

    assert "scripts" not in pyproject["project"]


def test_index_neighborhood_and_history_share_one_sqlite_contract(tmp_path: Path) -> None:
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "loci@example.test"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "Loci Test"], cwd=tmp_path, check=True)
    src = tmp_path / "calc.py"
    src.write_text(
        "def add(a, b):\n"
        "    return a + b\n\n"
        "def total(xs):\n"
        "    acc = 0\n"
        "    for x in xs:\n"
        "        acc = add(acc, x)\n"
        "    return acc\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "calc.py"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-m", "add calc room"], cwd=tmp_path, check=True)

    db_path = tmp_path / "loci.db"
    index = run_loci(tmp_path, "--db", str(db_path), "--root", str(tmp_path), "index", str(tmp_path))
    assert index.returncode == 0, index.stderr

    neighborhood = run_loci(
        tmp_path,
        "--db",
        str(db_path),
        "--output",
        "json",
        "neighborhood",
        "add",
    )
    assert neighborhood.returncode == 0, neighborhood.stderr
    payload = json.loads(neighborhood.stdout)
    assert payload["query"] == "add"
    assert payload["center"]["name"] == "add"
    assert any(node["name"] == "total" for node in payload["neighbors"])
    assert payload["receipt"]["db"] == str(db_path)

    history = run_loci(tmp_path, "--db", str(db_path), "--output", "json", "history", "calc.py")
    assert history.returncode == 0, history.stderr
    history_payload = json.loads(history.stdout)
    assert history_payload["path"] == "calc.py"
    assert history_payload["commits"][0]["message"] == "add calc room"


def test_neighborhood_reports_name_collision_coverage_honestly(tmp_path: Path) -> None:
    (tmp_path / "alpha.py").write_text(
        "def shared():\n"
        "    return 1\n\n"
        "def caller_alpha():\n"
        "    return shared()\n",
        encoding="utf-8",
    )
    (tmp_path / "beta.py").write_text(
        "def shared():\n"
        "    return 2\n\n"
        "def caller_beta():\n"
        "    return shared()\n",
        encoding="utf-8",
    )

    db_path = tmp_path / "loci.db"
    index = run_loci(tmp_path, "--db", str(db_path), "--root", str(tmp_path), "index", str(tmp_path))
    assert index.returncode == 0, index.stderr

    neighborhood = run_loci(
        tmp_path,
        "--db",
        str(db_path),
        "--output",
        "json",
        "neighborhood",
        "shared",
    )
    assert neighborhood.returncode == 0, neighborhood.stderr
    payload = json.loads(neighborhood.stdout)

    coverage = payload["coverage"]
    assert coverage["match_mode"] == "name-based"
    assert coverage["possible_collisions"] == 2
    assert coverage["known_blind_spots"]
    assert any("dynamic" in spot for spot in coverage["known_blind_spots"])
    assert any("name-based" in spot for spot in coverage["known_blind_spots"])
    neighbor_files = {node["file"] for node in payload["neighbors"]}
    assert {"alpha.py", "beta.py"} <= neighbor_files


def test_neighborhood_human_output_includes_coverage_honesty(tmp_path: Path) -> None:
    (tmp_path / "mod.py").write_text(
        "def shared():\n"
        "    return 1\n\n"
        "def caller():\n"
        "    return shared()\n",
        encoding="utf-8",
    )

    db_path = tmp_path / "loci.db"
    index = run_loci(tmp_path, "--db", str(db_path), "--root", str(tmp_path), "index", str(tmp_path))
    assert index.returncode == 0, index.stderr

    neighborhood = run_loci(tmp_path, "--db", str(db_path), "neighborhood", "shared")

    assert neighborhood.returncode == 0, neighborhood.stderr
    assert "Coverage: name-based" in neighborhood.stdout
    assert "Known blind spots:" in neighborhood.stdout


def test_neighborhood_marks_only_bash_entries_with_lower_language_confidence(tmp_path: Path) -> None:
    (tmp_path / "pipeline.py").write_text(
        "def shared():\n"
        "    return 1\n",
        encoding="utf-8",
    )
    (tmp_path / "tasks.sh").write_text(
        "run_task() {\n"
        "  shared\n"
        "}\n",
        encoding="utf-8",
    )

    db_path = tmp_path / "loci.db"
    index = run_loci(tmp_path, "--db", str(db_path), "--root", str(tmp_path), "index", str(tmp_path))
    assert index.returncode == 0, index.stderr

    neighborhood = run_loci(
        tmp_path,
        "--db",
        str(db_path),
        "--output",
        "json",
        "neighborhood",
        "shared",
    )
    assert neighborhood.returncode == 0, neighborhood.stderr
    payload = json.loads(neighborhood.stdout)

    confidence = payload["coverage"]["language_confidence"]
    assert confidence == [
        {
            "role": "neighbor",
            "name": "run_task",
            "file": "tasks.sh",
            "language": "bash",
            "confidence": "lower",
            "note": "bash extraction uses a line-scanner fallback rather than full tree-walking",
        }
    ]


def test_neighborhood_reports_file_changed_since_indexing(tmp_path: Path) -> None:
    src = tmp_path / "mod.py"
    src.write_text(
        "def target():\n"
        "    return 1\n\n"
        "def caller():\n"
        "    return target()\n",
        encoding="utf-8",
    )

    db_path = tmp_path / "loci.db"
    index = run_loci(tmp_path, "--db", str(db_path), "--root", str(tmp_path), "index", str(tmp_path))
    assert index.returncode == 0, index.stderr

    src.write_text(
        "def target():\n"
        "    return 2\n\n"
        "def caller():\n"
        "    return target()\n",
        encoding="utf-8",
    )

    result = run_loci(
        tmp_path,
        "--db",
        str(db_path),
        "--output",
        "json",
        "neighborhood",
        "target",
    )

    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["coverage"]["index_possibly_stale"] is True
    assert payload["coverage"]["freshness"]["stale_files"] == ["mod.py"]
    assert payload["coverage"]["freshness"]["missing_files"] == []
    assert payload["coverage"]["freshness"]["checked_at"].endswith("+00:00")


def test_neighborhood_reports_file_deleted_since_indexing(tmp_path: Path) -> None:
    src = tmp_path / "mod.py"
    src.write_text(
        "def target():\n"
        "    return 1\n",
        encoding="utf-8",
    )

    db_path = tmp_path / "loci.db"
    index = run_loci(tmp_path, "--db", str(db_path), "--root", str(tmp_path), "index", str(tmp_path))
    assert index.returncode == 0, index.stderr

    src.unlink()

    result = run_loci(
        tmp_path,
        "--db",
        str(db_path),
        "--output",
        "json",
        "neighborhood",
        "target",
    )

    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["coverage"]["index_possibly_stale"] is True
    assert payload["coverage"]["freshness"]["stale_files"] == []
    assert payload["coverage"]["freshness"]["missing_files"] == ["mod.py"]


def test_neighborhood_reports_clean_freshness_when_files_match_index(tmp_path: Path) -> None:
    (tmp_path / "mod.py").write_text(
        "def target():\n"
        "    return 1\n\n"
        "def caller():\n"
        "    return target()\n",
        encoding="utf-8",
    )

    db_path = tmp_path / "loci.db"
    index = run_loci(tmp_path, "--db", str(db_path), "--root", str(tmp_path), "index", str(tmp_path))
    assert index.returncode == 0, index.stderr

    result = run_loci(
        tmp_path,
        "--db",
        str(db_path),
        "--output",
        "json",
        "neighborhood",
        "target",
    )

    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["coverage"]["index_possibly_stale"] is False
    assert payload["coverage"]["freshness"]["stale_files"] == []
    assert payload["coverage"]["freshness"]["missing_files"] == []


def test_neighborhood_freshness_check_reads_only_files_in_result(tmp_path: Path, monkeypatch) -> None:
    (tmp_path / "used.py").write_text(
        "def target():\n"
        "    return 1\n\n"
        "def caller():\n"
        "    return target()\n",
        encoding="utf-8",
    )
    for index in range(50):
        (tmp_path / f"unrelated_{index}.py").write_text(
            f"def unrelated_{index}():\n"
            f"    return {index}\n",
            encoding="utf-8",
        )

    db_path = tmp_path / "loci.db"
    index = run_loci(tmp_path, "--db", str(db_path), "--root", str(tmp_path), "index", str(tmp_path))
    assert index.returncode == 0, index.stderr

    original_read_text = Path.read_text
    reads: list[str] = []

    def tracking_read_text(self: Path, *args, **kwargs) -> str:
        with suppress(ValueError):
            reads.append(self.resolve().relative_to(tmp_path).as_posix())
        return original_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", tracking_read_text)

    payload = graph_neighborhood(db_path, "target")

    involved_files = {payload["center"]["file"], *(node["file"] for node in payload["neighbors"])}
    assert set(reads) == involved_files
    assert not any(path.startswith("unrelated_") for path in reads)


def test_neighborhood_human_output_warns_when_index_is_stale(tmp_path: Path) -> None:
    src = tmp_path / "mod.py"
    src.write_text(
        "def target():\n"
        "    return 1\n",
        encoding="utf-8",
    )

    db_path = tmp_path / "loci.db"
    index = run_loci(tmp_path, "--db", str(db_path), "--root", str(tmp_path), "index", str(tmp_path))
    assert index.returncode == 0, index.stderr

    src.write_text(
        "def target():\n"
        "    return 2\n",
        encoding="utf-8",
    )

    result = run_loci(tmp_path, "--db", str(db_path), "neighborhood", "target")

    assert result.returncode == 0, result.stderr
    assert "file(s) changed since indexing: mod.py" in result.stderr


def test_index_rust_symbols_and_call_references_are_neighborhood_queryable(tmp_path: Path) -> None:
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "loci@example.test"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "Loci Test"], cwd=tmp_path, check=True)
    src = tmp_path / "lib.rs"
    src.write_text(
        "struct Counter { value: i32 }\n\n"
        "impl Counter {\n"
        "    fn new() -> Self {\n"
        "        let value = seed();\n"
        "        Counter { value }\n"
        "    }\n"
        "}\n\n"
        "fn seed() -> i32 {\n"
        "    1\n"
        "}\n\n"
        "fn build() -> Counter {\n"
        "    Counter::new()\n"
        "}\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "lib.rs"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-m", "add rust rooms"], cwd=tmp_path, check=True)

    db_path = tmp_path / "loci.db"
    index = run_loci(tmp_path, "--db", str(db_path), "--root", str(tmp_path), "index", str(tmp_path))
    assert index.returncode == 0, index.stderr
    assert "Indexed 1 files" in index.stdout, index.stdout

    neighborhood = run_loci(
        tmp_path,
        "--db",
        str(db_path),
        "--output",
        "json",
        "neighborhood",
        "seed",
    )
    assert neighborhood.returncode == 0, neighborhood.stderr
    payload = json.loads(neighborhood.stdout)
    assert payload["center"]["name"] == "seed"
    assert any(node["name"] == "new" for node in payload["neighbors"])


def test_index_counts_python_rust_and_go_files_in_one_repo(tmp_path: Path) -> None:
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "loci@example.test"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "Loci Test"], cwd=tmp_path, check=True)
    (tmp_path / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (tmp_path / "lib.rs").write_text("struct Counter { value: i32 }\nfn seed() -> i32 { 1 }\n", encoding="utf-8")
    (tmp_path / "main.go").write_text(
        "package main\n\ntype Person struct { Name string }\nfunc main() {}\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "calc.py", "lib.rs", "main.go"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-m", "add mixed rooms"], cwd=tmp_path, check=True)

    db_path = tmp_path / "loci.db"
    index = run_loci(tmp_path, "--db", str(db_path), "--root", str(tmp_path), "index", str(tmp_path))
    assert index.returncode == 0, index.stderr

    conn = sqlite3.connect(db_path)
    rows = conn.execute(
        "SELECT language, count(*) FROM loci_files GROUP BY language ORDER BY language"
    ).fetchall()
    conn.close()
    assert rows == [("go", 1), ("python", 1), ("rust", 1)]
    assert "Indexed 3 files" in index.stdout, index.stdout


def test_index_skips_nested_worktrees_and_build_dirs(tmp_path: Path) -> None:
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "loci@example.test"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "Loci Test"], cwd=tmp_path, check=True)
    (tmp_path / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    subprocess.run(["git", "add", "calc.py"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-m", "add calc room"], cwd=tmp_path, check=True)

    # A stray .py file sitting inside a nested worktree or build dir must not
    # be counted as a real room -- it's a duplicate/stale copy of whatever the
    # primary tree already has, not a distinct file to index.
    worktree_copy = tmp_path / ".worktrees" / "other-branch"
    worktree_copy.mkdir(parents=True)
    (worktree_copy / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    build_copy = tmp_path / "target" / "generated.py"
    build_copy.parent.mkdir(parents=True)
    build_copy.write_text("def generated():\n    pass\n", encoding="utf-8")

    db_path = tmp_path / "loci.db"
    index = run_loci(tmp_path, "--db", str(db_path), "index", str(tmp_path))
    assert index.returncode == 0, index.stderr
    assert "Indexed 1 files" in index.stdout, index.stdout


def test_index_skips_malformed_python_file_instead_of_crashing(tmp_path: Path) -> None:
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "loci@example.test"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "Loci Test"], cwd=tmp_path, check=True)
    (tmp_path / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    # Real, found-by-testing failure shape: a broken scratch/prototype file
    # with a genuine syntax error (magellan's own
    # .internal/python-prototype/test_graph.py) must not take down the whole
    # index -- it gets skipped and reported, not a crash with zero output.
    (tmp_path / "broken.py").write_text("from x import a,from x import b\n", encoding="utf-8")
    subprocess.run(["git", "add", "calc.py", "broken.py"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-m", "add calc and broken"], cwd=tmp_path, check=True)

    db_path = tmp_path / "loci.db"
    index = run_loci(tmp_path, "--db", str(db_path), "index", str(tmp_path))
    assert index.returncode == 0, index.stderr
    assert "Indexed 1 files" in index.stdout, index.stdout
    assert "broken.py" in index.stdout, index.stdout


def test_raw_read_is_a_receipted_exception_not_a_cli_verb(tmp_path: Path) -> None:
    result = run_loci(tmp_path, "read", "calc.py")

    assert result.returncode == 2
    assert "unknown verb" in result.stderr
    assert "receipted exception" in result.stderr
