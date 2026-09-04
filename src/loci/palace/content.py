from __future__ import annotations

import hashlib
from pathlib import Path


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


def content_hash_for_path(path: Path) -> str:
    text = path.read_text(encoding="utf-8", errors="replace")
    return content_hash(text)
