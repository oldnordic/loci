from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any


def path_history(root: Path | str, path: str) -> dict[str, Any]:
    root_path = Path(root).resolve()
    result = subprocess.run(
        ["git", "log", "--follow", "--format=%H%x1f%cI%x1f%an%x1f%s", "--", path],
        cwd=root_path,
        text=True,
        capture_output=True,
        check=False,
    )
    commits: list[dict[str, str]] = []
    if result.returncode == 0:
        for raw in result.stdout.splitlines():
            parts = raw.split("\x1f")
            if len(parts) == 4:
                commits.append(
                    {
                        "hash": parts[0],
                        "date": parts[1],
                        "author": parts[2],
                        "message": parts[3],
                    }
                )
    return {
        "path": path,
        "commits": commits,
        "receipt": {"root": str(root_path), "source": "git log --follow"},
    }
