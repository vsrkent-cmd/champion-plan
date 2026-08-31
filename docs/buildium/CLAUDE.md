# Buildium API — working knowledge

Read this before writing any code that touches Buildium. It is the mental model;
the numbered docs are the detail; `reference/` is the machine-generated truth.

**Ground truth lives in [`reference/openapi/buildium-openapi-v1.json`](reference/openapi/buildium-openapi-v1.json)** —
Buildium's own OpenAPI 3.0 spec, vendored so claims can be checked rather than
remembered: 261 paths, 410 operations, 436 schemas, base URL
`https://api.buildium.com`. When this documentation and the spec disagree, the
spec wins — and the doc is wrong and should be fixed.

Check a fact in seconds:

```bash
python3 -c "
import json; s=json.load(open('docs/buildium/reference/openapi/buildium-openapi-v1.json'))
print(json.dumps(s['components']['schemas']['GeneralJournalEntryPostMessage'], indent=1))"
```

---

**Continuing this work in a new session with the Hub code to hand?** Start at
[HANDOFF.md](HANDOFF.md) — it says what was verified, what wasn't, and the
checklists to run against real code.

## Where to look

| Question | File |
| --- | --- |
| How does the ledger actually work? GL accounts, journal entries, balances, lock periods, budgets | [01-accounting-core.md](01-accounting-core.md) |
| Bank accounts, deposits, checks, transfers, the reconciliation lifecycle | [02-banking-and-reconciliation.md](02-banking-and-reconciliation.md) |
| Charges, payments, credits, refunds, bills, vendor money | [03-receivables-and-payables.md](03-receivables-and-payables.md) |
| Auth, paging, rate limits, errors, files, sync | [04-platform-mechanics.md](04-platform-mechanics.md) |
| Properties, units, leases, tenants, tasks, vendors | [05-domain-model.md](05-domain-model.md) |
| How do I write this in code? | [06-integration-patterns.md](06-integration-patterns.md) · [examples/buildium_client.py](examples/buildium_client.py) |
| What's going to bite me? | [07-gotchas.md](07-gotchas.md) — **read this one before your first write** |
| How do our core accounting modules hold up? | [08-module-reviews.md](08-module-reviews.md) + [reviews/](reviews/) — GL, owner reports, payment allocation |
| Exact fields, enums, permissions for one endpoint | [reference/](reference/) (generated; see below) |

`reference/` is produced by `python3 docs/buildium/tools/gen_reference.py`
straight from the spec — `endpoints.md` (all 410 operations), `schemas.md` (all
436), `enums.md` (242 enum properties / 81 distinct value sets),
`permissions.md` (which API-key area each operation needs), `status-codes.md`.
Don't hand-edit those; re-run the generator.

---

## The accounting model, in one page

**One general ledger, tagged by entity.** Buildium does not keep separate books
per property. There is a single chart of accounts for the management company,
and *every journal line carries an accounting entity* — `Rental`, `Association`,
or `Company`, optionally narrowed to a `UnitId`. Filtering the ledger by that
tag is what produces per-property books. That tag is also what keeps one
physical trust bank account from commingling funds across owners, which is why
the account-level setting `TrustAccountWarning` (`Off` | `ByProperty` |
`ByRentalOwner`) exists.

**The layers, top to bottom:**

```
Chart of accounts (GL accounts: Asset/Liability/Equity/Income/Expense)
  └─ tagged per line by Accounting Entity ── Rental │ Association │ Company
       └─ optionally by Unit
            └─ Unit Agreement ── Lease (rentals) │ Ownership Account (HOAs)
                 └─ the resident sub-ledger: charges, payments, credits, refunds
```

Bank accounts are **not** a separate system: a bank account is a GL cash account
with banking behavior attached (`GLAccountMessage.IsBankAccount` tells you which
GL accounts are backed by one). Deposits, checks, withdrawals and transfers are
how you move money in that account; they all post to the same ledger.

**Two write shapes, and the difference matters.** A journal entry carries one
accounting entity for the *whole entry* — so it cannot span properties. Checks,
deposits, bills and vendor credits carry an entity *per line* — which is how one
check gets split across several properties. Choose the endpoint accordingly.

**Double entry is explicit on write, implicit on read.** You post lines as
`{GLAccountId, PostingType: "Debit"|"Credit", Amount}` with positive amounts,
at least two lines, debits equal to credits. You read the same entry back as
signed amounts with no posting type. Budget for that translation layer.

**Cash vs accrual is a required input, not a view setting.** `accountingbasis`
is mandatory on the ledger and balances endpoints and changes which lines count.

**One rent dollar, end to end:**

```
POST /v1/leases/{id}/charges              charge the tenant      (AR ↑, income ↑)
POST /v1/leases/{id}/payments             record their payment   (AR ↓, undeposited funds ↑)
GET  /v1/bankaccounts/{id}/undepositedfunds   see what's waiting
POST /v1/bankaccounts/{id}/deposits       deposit it             (undeposited ↓, bank ↑)
POST /v1/bills                            vendor bill            (expense ↑, AP ↑)
POST /v1/bills/{id}/payments              pay it                 (AP ↓, bank ↓)
POST /v1/bankaccounts/{id}/checks         pay the owner          (bank ↓, owner draw ↑)
```

The last hop is the notable gap: **there is no owner-draw endpoint.**
`OwnerContribution` exists only as a read-only transaction type, so owner
distributions get recorded as a check to a `RentalOwner` payee, a withdrawal, or
a journal entry.

---

## Non-negotiables

1. **Nothing financial can be deleted.** 12 DELETE endpoints exist in the whole
   API, all for attachments and minor records. Validate before posting; there is
   no cleanup path but correcting entries.
2. **Never blind-retry a write.** No idempotency keys. Re-read, then re-post.
3. **Check the lock period before writing a dated transaction**
   (`GET /v1/administration/accountinglockperiod`).
4. **Pass `accountingbasis` deliberately** and record it alongside any figure
   you store.
5. **Parse enums non-exhaustively.** `/v1` evolves in place; the 2025 SDK
   already carries a transaction type and five endpoints this spec doesn't.
6. **`Decimal`, never `float`,** for money.
7. **PUT replaces the whole resource.** Read-modify-write, always.
8. **403 ≠ not found.** It means the API key lacks that permission area.

---

## Quick facts

| | |
| --- | --- |
| Auth | `x-buildium-client-id` + `x-buildium-client-secret` headers, both, every request |
| Base URL | `https://api.buildium.com` |
| Requires | Buildium Premium subscription with Open API enabled in Application settings |
| Paging | `offset` (0-based) + `limit` (1–1000, default 50); `X-Total-Count` header |
| Arrays | repeated keys: `?glaccountids=1&glaccountids=2` |
| Date / date-time filters | `YYYY-MM-DD` / `YYYY-MM-DDTHH:MM:SSZ` (UTC) |
| Rate limit | ~10 concurrent requests, `429`, retry ~200 ms `[web-sourced]` |
| Errors | `{UserMessage, ErrorCode, Errors:[{Key, Value}]}` |
| Webhooks | none in the API contract — poll `lastupdatedfrom` (19 endpoints) |
| Files | two-step: request a ticket, then transfer to/from S3; download URLs expire in 5 minutes |
| Spec vintage | 2024-12, drift-checked against a 2025-07 SDK |

## Keeping this current

The vendored spec is a 2024-12 snapshot. To refresh, replace
`reference/openapi/buildium-openapi-v1.json` with a newer copy of Buildium's
spec and re-run `python3 docs/buildium/tools/gen_reference.py`; then re-check
the prose docs against the regenerated reference. Note that this snapshot's
embedded `info.description` is a *truncated* copy of Buildium's published guide,
so material missing from it (rate limits, bulk request options, webhooks) may
still exist — check developer.buildium.com before concluding a feature is absent.
