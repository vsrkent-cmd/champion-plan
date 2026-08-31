# champion-plan

Two unrelated things live in this repo.

## The site

`index.html` is the SWAP Champion Plan — a single-file, self-contained
interactive training site (50k to 50 miles). No build step, no dependencies:
open it in a browser. Styles and scripts are inline by design; keep it that way
so the file stays portable.

## Buildium API knowledge base — `docs/buildium/`

Most of our Hub work runs through the Buildium API, so the working knowledge for
it is written down here rather than re-derived each time.

**Before writing any code that touches Buildium, read
[`docs/buildium/CLAUDE.md`](docs/buildium/CLAUDE.md).** It carries the mental
model — one general ledger tagged by accounting entity — and points to the rest:

- `01`–`03` the accounting system: the ledger, banking and reconciliation,
  receivables and payables
- `04`–`05` platform mechanics and the operational domain model
- `06` integration patterns, with a working client in `examples/`
- `07` the gotchas — read before your first write
- `reference/` generated from Buildium's own OpenAPI spec, vendored at
  `reference/openapi/buildium-openapi-v1.json`

The reference is generated, not written:

```bash
python3 docs/buildium/tools/gen_reference.py
```

Two rules for maintaining it. **The vendored spec wins any disagreement** — if
prose contradicts it, the prose is the bug. And **claims carry their source**:
spec-verified statements stand plain, anything else is tagged (`[web-sourced]`,
`[conceptual — not in spec]`, `[inference]`) so a later reader can tell what was
checked from what was assumed.

This documentation is portable — it describes Buildium, not this repo. Copy
`docs/buildium/` into the Hub repo when that's where the work is happening.
