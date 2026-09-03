# Loci End-to-End Merge Spec

Date: 2026-09-03

## Goal

Turn `loci` into a real end-to-end memory-palace code tool by folding the useful behavior from `grounded-index` and `grounded-graph` behind one small CLI and one SQLite contract.

## Non-Negotiable Contract

The consolidated Python program is invoked as `python -m loci`. The only public verbs are:

- `python -m loci index <path>`
- `python -m loci neighborhood <symbol-or-path-fragment>`
- `python -m loci history <path-or-symbol>`

The implementation must use real filesystem input, real git history, real SQLite persistence, and real parser/query behavior. A passing result must be reproducible from a fresh checkout with `uv`.

## Source Inputs

Use these local projects as read-only reference inputs:

- `/home/feanor/Projects/grounded-index`
- `/home/feanor/Projects/grounded-graph`

Do not modify those projects during the merge. Their current working trees contain unrelated changes, so `loci` owns the integration state.

## Data Contract

Each repository uses its own SQLite file. The CLI default is `.loci/loci.db`,
which is local to the current repository when run from the repository root.
Shared agent invocations must pass an explicit per-repository path:

`~/.magellan/loci/<repo-name>.db`

Do not index multiple repositories into the same database. Test and local
invocations may pass `--db <path>` to make the repository boundary explicit.

Required persisted concepts:

- Files: path, language, content hash, line count, indexed timestamp.
- Symbols: name, kind, file path, line span, byte span when available, signature, docstring when available.
- References: source symbol, target symbol name, edge kind, source line.
- Imports: file path, module name, imported name, source line.
- Commit nodes: hash, date, author, subject, parent hashes.
- Change edges: commit hash to file path, and commit hash to symbol identity when the symbol exists in that indexed revision.
- Router events: command name, query, database path, root path, selected symbol, selected file, result count, exit code, reward, and refusal reason when a command is rejected.

## Index Behavior

`python -m loci index <path>` must:

- Walk the provided project root.
- Respect `.gitignore` for ordinary generated or vendor artifacts.
- Parse Python, Rust, JavaScript, TypeScript, Java, C, C++, Go, Ruby, and PHP when the corresponding parser is available.
- Record parser failures as receipts with file path and reason.
- Store useful partial results when one file fails and other files parse correctly.
- Index git commits reachable from `HEAD` when the root is a git repository.
- Exit nonzero only when the root cannot be read, the database cannot be opened, or no supported source files are discoverable.

## Neighborhood Behavior

`python -m loci neighborhood <symbol-or-path-fragment>` must:

- Prefer neighborhood retrieval over direct raw file reading.
- Resolve exact symbol names first.
- When exact symbol resolution is ambiguous, return a bounded disambiguation packet with file paths and line spans.
- When no exact symbol exists, search path fragments and symbol substrings, then return the nearest available room.
- Return center room, containing file, incoming references, outgoing references, imports, tests that exercise the room, and bounded source excerpts for those rooms.
- Include a receipt proving the database path, root path, query, selected center, limits, and row counts.
- Abstain with exit code `1` and a receipt when no room can be selected.

## History Behavior

`python -m loci history <path-or-symbol>` must:

- Return commit hash, date, author, subject, touched files, and changed symbols when known.
- Support file paths directly.
- Support symbol names by resolving to the symbol file and line span from the current index.
- Preserve chronological evidence from git, not filesystem timestamps.
- Return a receipt with the exact git command family used and the database revision consulted.

## Raw Read Rule

There is no public `read` verb. Any invocation shaped like raw file access must be rejected before file IO. The rejection must be visible to the caller and recorded as a receipt.

## Enforcement

Git hooks must run the same gates that CI would run:

- enforcement scan
- full pytest suite
- ruff
- mypy
- end-to-end CLI smoke test

The enforcement scan must reject library code that contains implementation markers indicating unfinished work, pass-only production blocks, `NotImplementedError`, fabricated-result wording, or direct raw subprocess calls outside the approved command receipt helper.

## End-to-End Acceptance

A fresh `uv` environment must pass:

```bash
uv sync --extra dev
uv run python -m loci.enforcement
uv run python -m pytest
uv run ruff check .
uv run mypy src/loci
.githooks/pre-commit
```

The test suite must include a real temporary git repository with at least:

- one Python module with two functions and one call edge
- one test file calling production code
- two commits modifying the production module
- one ignored generated artifact

The test must run `python -m loci` from a fresh `uv` environment. It must not depend on a generated console-script shim.

## Out of Scope For This Merge

No server, daemon, network API, model inference, embedding service, semantic vector backend, editor integration, background watcher, or additional public CLI verb is part of this merge.
