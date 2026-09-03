# loci

`loci` is a memory-palace code index. It exposes three verbs:

- `index`
- `neighborhood`
- `history`

The package is intentionally small at the CLI boundary. Internal graph and index helpers may grow, but agent-facing retrieval stays neighborhood-first.

## Repository Databases

Use one SQLite database per repository. Shared agent runs should store those
databases under `~/.magellan/loci/<repo-name>.db`; local ad hoc runs may use the
default `.loci/loci.db` inside the current repository. Do not index multiple
repositories into one database.

Every `index`, `neighborhood`, and `history` command records a row in
`loci_router_events` inside the selected database. Those rows preserve the
command, query, root path, selected room, result count, exit code, reward, and
reason so later router training can learn from real tool use without mixing
projects.
