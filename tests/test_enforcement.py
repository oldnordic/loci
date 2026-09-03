from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def test_enforcement_rejects_stubbed_library_code(tmp_path: Path) -> None:
    src = tmp_path / "src" / "loci"
    src.mkdir(parents=True)
    (src / "bad.py").write_text(
        "def room():\n    raise NotImplementedError('later')\n",
        encoding="utf-8",
    )

    result = subprocess.run(
        [sys.executable, "-m", "loci.enforcement", str(tmp_path)],
        cwd=Path.cwd(),
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 1
    assert "NotImplementedError" in result.stdout


def test_git_hooks_call_the_local_gate() -> None:
    hook = Path(".githooks/pre-commit").read_text(encoding="utf-8")
    assert "uv run python -m loci.enforcement" in hook
    assert "uv run python -m pytest" in hook
    assert "uv run ruff check" in hook
    assert "scripts/check_enforcement.py" not in hook


def test_enforcement_lives_inside_the_loci_package() -> None:
    assert Path("src/loci/enforcement.py").exists()
    assert not Path("scripts/check_enforcement.py").exists()
