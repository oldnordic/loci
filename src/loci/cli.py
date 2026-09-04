from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any, NoReturn

from loci import __version__
from loci.palace.db import get_root_path, open_db, record_router_event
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
        index_root = Path(args.path).resolve()
        stats = index_project(index_root, db_path)
        conn = open_db(db_path)
        event_id = record_router_event(
            conn,
            command="index",
            query=str(index_root),
            root_path=index_root,
            db_path=db_path,
            selected_file=str(index_root),
            result_count=stats.files,
            exit_code=0,
            reward=1.0,
        )
        conn.close()
        _emit(
            {
                "indexed": {
                    "files": stats.files,
                    "symbols": stats.symbols,
                    "references": stats.references,
                    "commits": stats.commits,
                    "skipped": list(stats.skipped),
                },
                "receipt": {"db": str(db_path), "root": str(index_root), "event_id": event_id},
            },
            args.output,
        )
        return 0

    if args.verb == "neighborhood":
        try:
            payload = neighborhood(db_path, args.symbol)
            center = payload["center"]
            event_root = _event_root(root, db_path, args.root)
            conn = open_db(db_path)
            event_id = record_router_event(
                conn,
                command="neighborhood",
                query=args.symbol,
                root_path=event_root,
                db_path=db_path,
                selected_symbol=str(center["name"]),
                selected_file=str(center["file"]),
                result_count=len(payload["neighbors"]),
                exit_code=0,
                reward=1.0,
            )
            conn.close()
            payload["receipt"]["event_id"] = event_id
            payload["receipt"]["root"] = str(event_root)
            payload["receipt"]["result_count"] = len(payload["neighbors"])
            _emit(payload, args.output)
            return 0
        except LookupError:
            event_root = _event_root(root, db_path, args.root)
            conn = open_db(db_path)
            record_router_event(
                conn,
                command="neighborhood",
                query=args.symbol,
                root_path=event_root,
                db_path=db_path,
                exit_code=1,
                reward=-1.0,
                reason="symbol not found",
            )
            conn.close()
            print(f"symbol not found: {args.symbol}", file=sys.stderr)
            return 1

    if args.verb == "history":
        history_root = _event_root(root, db_path, args.root)
        payload = path_history(history_root, args.path)
        conn = open_db(db_path)
        event_id = record_router_event(
            conn,
            command="history",
            query=args.path,
            root_path=history_root,
            db_path=db_path,
            selected_file=args.path,
            result_count=len(payload["commits"]),
            exit_code=0,
            reward=1.0 if payload["commits"] else 0.0,
        )
        conn.close()
        payload["receipt"]["event_id"] = event_id
        payload["receipt"]["result_count"] = len(payload["commits"])
        _emit(payload, args.output)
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
        coverage = payload.get("coverage")
        if coverage:
            if coverage.get("index_possibly_stale"):
                freshness = coverage["freshness"]
                changed = freshness["stale_files"]
                missing = freshness["missing_files"]
                affected = [*changed, *missing]
                print(
                    f"Warning: {len(affected)} file(s) changed since indexing: "
                    f"{', '.join(affected)}",
                    file=sys.stderr,
                )
            print(
                f"Coverage: {coverage['match_mode']}; "
                f"possible collisions: {coverage['possible_collisions']}"
            )
            print("Known blind spots:")
            for spot in coverage["known_blind_spots"]:
                print(f"- {spot}")
            language_confidence = coverage.get("language_confidence") or ()
            if language_confidence:
                print("Language confidence:")
                for entry in language_confidence:
                    print(
                        f"- {entry['role']} {entry['name']} {entry['file']}: "
                        f"{entry['confidence']} ({entry['note']})"
                    )
        return
    if "commits" in payload:
        for commit in payload["commits"]:
            print(f"{commit['hash'][:12]} {commit['date']} {commit['message']}")


def _event_root(root: Path, db_path: Path, root_arg: str) -> Path:
    if root_arg != "." or not db_path.exists():
        return root
    conn = open_db(db_path)
    stored_root = get_root_path(conn)
    conn.close()
    return Path(stored_root) if stored_root else root


if __name__ == "__main__":
    sys.exit(main())
