# loci

`loci` is a memory-palace code index. It exposes three verbs:

- `index`
- `neighborhood`
- `history`

The package is intentionally small at the CLI boundary. Internal graph and index helpers may grow, but agent-facing retrieval stays neighborhood-first.
