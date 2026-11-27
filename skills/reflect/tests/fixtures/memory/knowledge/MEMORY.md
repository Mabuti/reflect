# MEMORY (fixture)

A minimal synthetic memory-dialect store: one-fact entries kept as plain bullet lines in a single
file instead of `entries/*.md`. Not copied from any real workspace.

- Fixture fact one: the memory dialect keeps facts as lines in this file, not separate entries.
- Fixture fact two: migrating this store to canonical is expected to split each line into its own
  entry and archive this file (step 2, a separate worker — not reflected here already).
- Fixture fact three: a third line, so the fixture has more than one fact to split.
