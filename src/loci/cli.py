from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any, NoReturn

from loci import __version__
from loci.palace.db import get_root_path, open_db
from loci.palace.graph import neighborhood
from loci.palace.history import path_history
from loci.palace.index import index_project


class LociParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        if "invalid choice" in message:
            self.exit(2, f"unknown verb: {message}; raw reads are a receipted exception\n")
        super().error(message)


def build_parser() -> argparse.ArgumentParser:
    parser = LociParser(
        prog="loci",
        description="Memory-palace code index with three verbs.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--db", default=".loci/loci.db", help="Path to loci SQLite database")
    parser.add_argument("--root", default=".", help="Repository root")
    parser.add_argument("--output", choices=["human", "json"], default="human")
    subparsers = parser.add_subparsers(dest="verb", metavar="{index,neighborhood,history}")

    index_parser = subparsers.add_parser("index", help="Build the palace index")
    index_parser.add_argument("path", nargs="?", default=".", help="Root path to index")

    hood_parser = subparsers.add_parser("neighborhood", help="Return the room around a symbol")
    hood_parser.add_argument("symbol", help="Symbol to locate")

    history_parser = subparsers.add_parser("history", help="Return commit history for a path")
    history_parser.add_argument("path", help="Path to inspect")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    db_path = Path(args.db)
    root = Path(args.root).resolve()

    if args.verb == "index":
        stats = index_project(Path(args.path), db_path)
        _emit(
            {
                "indexed": {
                    "files": stats.files,
                    "symbols": stats.symbols,
                    "references": stats.references,
                    "commits": stats.commits,
                    "skipped": list(stats.skipped),
                },
                "receipt": {"db": str(db_path), "root": str(Path(args.path).resolve())},
            },
            args.output,
        )
        return 0

    if args.verb == "neighborhood":
        try:
            _emit(neighborhood(db_path, args.symbol), args.output)
            return 0
        except LookupError:
            print(f"symbol not found: {args.symbol}", file=sys.stderr)
            return 1

    if args.verb == "history":
        history_root = root
        if args.root == "." and db_path.exists():
            conn = open_db(db_path)
            stored_root = get_root_path(conn)
            conn.close()
            if stored_root:
                history_root = Path(stored_root)
        _emit(path_history(history_root, args.path), args.output)
        return 0

    parser.print_help()
    return 0


def _emit(payload: dict[str, Any], output: str) -> None:
    if output == "json":
        print(json.dumps(payload, indent=2, sort_keys=True))
        return
    if "indexed" in payload:
        stats = payload["indexed"]
        print(
            f"Indexed {stats['files']} files, {stats['symbols']} rooms, "
            f"{stats['references']} references, {stats['commits']} commits"
        )
        skipped = stats.get("skipped") or ()
        if skipped:
            print(f"Skipped {len(skipped)} file(s) with syntax errors:")
            for path in skipped:
                print(f"  - {path}")
        return
    if "center" in payload:
        center = payload["center"]
        print(f"{center['name']} {center['file']}:{center['lines'][0]}")
        for node in payload["neighbors"]:
            print(f"- {node['name']} {node['file']}:{node['lines'][0]}")
        return
    if "commits" in payload:
        for commit in payload["commits"]:
            print(f"{commit['hash'][:12]} {commit['date']} {commit['message']}")


if __name__ == "__main__":
    sys.exit(main())
