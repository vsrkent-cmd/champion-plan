# Handoff — Buildium accounting review, continued in a new session

Read this first. It exists so a session with access to the Hub codebase can
finish a review that was started without it.

## What happened before this

A cloud session built a verified Buildium API knowledge base (this directory)
and reviewed three core accounting areas — the general ledger, owner reports,
and tenant payment allocation. It had **Buildium's OpenAPI spec and the
`owner-report` skill file, and nothing else**: no Hub source code, no CSVs, no
generated reports, no Buildium account settings.

So the findings below are of two kinds, and the difference matters:

- **Verified** — checked directly against Buildium's OpenAPI spec, vendored at
  `reference/openapi/buildium-openapi-v1.json`. Trustworthy as stated.
- **Unverified against your code or data** — a defect that *would* follow from
  the documented method or from Buildium's behavior. Someone has to look at the
  real thing. That is this session's job.

## Your job in this session

1. Read `CLAUDE.md` in this directory — the mental model, one page.
2. Read `08-module-reviews.md` — the three findings in full.
3. Work the checklists below against the actual Hub code and one month of real
   CSVs.
4. Report which findings are real, which don't apply, and what you found that
   nobody predicted.

Do not take the findings on faith. Several are inferences about code that was
never seen. Where the code turns out to be fine, say so plainly — a false alarm
retired is as useful as a bug found.

## Getting this material onto the machine

```bash
git clone -b claude/buildium-api-expert-50uja4 \
    https://github.com/vsrkent-cmd/champion-plan.git
# or, to put it where the work happens:
cp -r champion-plan/docs/buildium /path/to/hub/docs/
```

`docs/buildium/CLAUDE.md` loads automatically for any session working in or
below that directory.

---

# The findings, compressed

## Buildium does not apply payments FIFO

Its documented default is **largest-balance-first by charge category**, with an
optional **Custom Payment Allocation** priority list configurable at global,
property and lease level, falling back to largest-balance for anything the list
doesn't cover. `[web-sourced — Buildium blog + help center]`

**Verified in the spec:** none of that policy is readable through the API. The
only allocation-adjacent field in all 436 schemas is `RequirePaymentsInFull`, a
single boolean at account / lease / ownership-account scope.
`POST /v1/leases/{id}/autoallocatedpayments` takes a `TotalAmount` and applies
the invisible policy.

**Verified in the spec:** there is no payment→charge linkage anywhere. Payment
lines are `{Amount, GLAccountId, ReferenceNumber}` — no charge id.
`LeaseChargeMessage` is `{Id, Date, TotalAmount, Memo, BillId, Lines}` — no
remaining balance, no paid flag, **no due date**. The payables side does have
this (`PaidBillIds`, `BillLineId`); receivables simply don't.

**Verified in the spec:** Buildium computes aging internally and exposes it —
`GET /v1/leases/outstandingbalances` returns `Balance0To30Days`,
`Balance31To60Days`, `Balance61To90Days`, `BalanceOver90Days`, `TotalBalance`,
plus a per-GL-account breakdown. Leases at zero or credit balance are excluded,
and there is no as-of-date parameter. Aging necessarily runs on the charge's
transaction `Date`, since no due date exists.

**Unverified:** whether the Hub actually implements FIFO, and whether this
account's Buildium settings differ from the default.

## The owner report's holdback is a residual

`Holdback = Total Paid − Draw − Fee − Expenses` always balances arithmetically,
so any error upstream becomes "money held for the owner." The skill treats
`cdl expenses.csv` as optional and reads its absence as zero expenses.

**Unverified:** whether a real month has ever produced a wrong figure.

## The GL sign convention is undefined and must be calibrated

**Verified in the spec:** read-side journal lines return a signed `Amount` with
**no `PostingType`**, and the spec never states the convention. It says
`TotalAmount` is the "sum of all `Journal.Lines.Amount`" — which cannot be true
of a balanced entry if debits are positive and credits negative, since that sums
to zero.

The plausible conventions **agree on asset and expense accounts and diverge on
liability, equity and income.** A convention validated only against a bank
account will silently flip the credit side of a trial balance.

**Unverified:** what the Hub assumes today.

---

# Review checklists

## A. Payment allocation / FIFO

```bash
grep -rniE "fifo|allocat|apply_?payment|oldest|aging|delinquen|outstanding" \
    --include="*.py" --include="*.js" --include="*.ts" --include="*.sql" .
```

| Check | What good looks like | Failure signature |
| --- | --- | --- |
| What order does it apply payments in? | Charge-type priority first, then oldest-within-category — matching this account's Buildium settings | Plain FIFO, or an order that was never checked against Buildium |
| Is the order configurable, or hardcoded? | Config that can be edited when Buildium's settings change | A hardcoded sort that nobody can find later |
| Does anything reconcile against Buildium's own aging? | A scheduled comparison against `/v1/leases/outstandingbalances` at three levels: total (cent-exact), the four buckets, per-GL | Hub's aging is authoritative and never checked |
| NSF handling | A reversal reopens the **original** charge at its original date | Reversal creates a new current-dated charge — ages understated, delinquency missed |
| Does it assume a charge due date? | Uses charge `Date`; Buildium has no due date on charges | Code reading a `DueDate` off a charge — that field does not exist |

**The diagnostic that matters most:** compare Hub's aging buckets against
Buildium's for every lease with a balance. A **bucket-only mismatch — totals
agree, buckets don't — means the application order is wrong**, which is a
configuration bug, not a data bug. That single check tells you whether the FIFO
finding is real here.

Then confirm the ground truth in the UI: **Settings → Application Settings →
Residents → Payment Allocations**, plus any property-level (Rentals → property →
Financials → Lease Payment Settings) or lease-level overrides. Write down what
it actually says — the API can't tell you.

## B. Owner report

Run against one real month, with the generated report beside it.

| Check | What good looks like | Failure signature |
| --- | --- | --- |
| Is holdback a residual? | Computed from actual per-property cash held, and cross-checked against the residual | The residual *is* the number shown to the owner |
| Is the expenses file optional? | Absent expenses blocks the render or is flagged loudly | Absent expenses silently becomes `$0`, inflating holdback |
| Joins across the CSVs | `buildingId` / `PropertyId` primary, name as fallback, mismatches reported | Name-first matching — a renamed property drops out or lands on the wrong owner |
| NSF / reversed payments | Netted out of collections | A reversal after export leaves a phantom collection |
| Security deposits | Excluded from rent collected (they sit on a liability account) | Move-in months overstate collections and holdback |
| Collection rate | Cash collected vs charges billed *in the same period* | Cash ÷ accrual — exceeds 100% when arrears are paid |
| Payment date | Last payment, or all of them | "First payment in the month" hides installments, and shows a date for a reversal |
| Proration detection | Rent-schedule history + lease dates; memo regex as fallback; an UNEXPLAINED bucket | Memo regex only, with every anomaly forced into one of two narratives |

**The one to run first:** compute `Total Paid − Draw − Fee − Expenses` per
property for a real month and ask whether the answer is genuinely money being
held. If `cdl expenses.csv` was missing that month, the whole portfolio's
"holdback" is really unrecorded spending.

## C. General ledger

```bash
grep -rniE "postingtype|debit|credit|accountingbasis|glaccountids|lastupdatedfrom" \
    --include="*.py" --include="*.js" --include="*.ts" .
grep -rn "float(" --include="*.py" . | grep -iE "amount|balance|total"
```

| Check | What good looks like | Failure signature |
| --- | --- | --- |
| Sign convention | A calibration test posting a known entry and reading it back, across all five account types plus a contra | An assumed convention, or one validated only on a bank account |
| Extraction | Chunked `glaccountids`, monthly windows, `limit=1000`, **dedupe by transaction `Id`** | No dedupe — every double-entry transaction matches ≥2 id chunks and is counted twice |
| Query length | Ids chunked to stay under 4096 chars | Intermittent 500s on big portfolios |
| Accounting basis | Pinned explicitly and stored beside any cached figure | Basis defaulted or mixed between reports |
| Sync cursor | Epoch-wide date window + `lastupdatedfrom`, with dirty-period invalidation | Recent-dates window — an entry edited today but dated last year is silently missed |
| Money type | `Decimal` throughout | `float` anywhere near an amount |
| `entitytype=RentalOwner` | Owner→property map owned by Hub | Relied on for owner roll-ups; ownership-history semantics are undefined |
| Tie-out | Stored lines summed against `/v1/glaccounts/balances` at the same date and basis, blocking reports on mismatch | Statements generated with nothing proving they tie |

## D. API hygiene (anywhere Buildium is called)

| Check | Why |
| --- | --- |
| Retries limited to 429/503 | Retrying a 422 just repeats it |
| **No blind retry on POST** | No idempotency keys exist — a retried write creates a second transaction, and financial records **cannot be deleted** |
| Array params as repeated keys | `?glaccountids=1&glaccountids=2`, not comma-joined |
| `limit=1000` on list calls | The default is 50; the limit counts requests, not records |
| Download URLs never cached | They expire after 5 minutes |
| PUT sends the full resource | PUT replaces; an omitted field is cleared |
| Lock period checked before dated writes | `GET /v1/administration/accountinglockperiod`; it's read-only, so it can't be worked around |
| Enums parsed non-exhaustively | The 2025 SDK already has a transaction type this spec doesn't |

---

# Where the detail lives

| | |
| --- | --- |
| Mental model, quick facts | `CLAUDE.md` |
| The ledger, chart of accounts, journal entries | `01-accounting-core.md` |
| Banking and reconciliation | `02-banking-and-reconciliation.md` |
| Charges, payments, bills, vendor money | `03-receivables-and-payables.md` |
| Auth, paging, rate limits, errors, sync | `04-platform-mechanics.md` |
| Properties, units, leases, tasks | `05-domain-model.md` |
| Code patterns + working client | `06-integration-patterns.md`, `examples/buildium_client.py` |
| Traps | `07-gotchas.md` |
| The three module reviews, in full | `08-module-reviews.md`, `reviews/` |
| Every endpoint, schema, enum, permission | `reference/` (generated — `tools/gen_reference.py`) |
| Buildium's own spec | `reference/openapi/buildium-openapi-v1.json` |

Check any claim in seconds:

```bash
python3 -c "
import json; s=json.load(open('docs/buildium/reference/openapi/buildium-openapi-v1.json'))
print(json.dumps(s['components']['schemas']['LeaseChargeMessage'], indent=1))"
```

`python3 docs/buildium/tools/check_docs.py` re-verifies that every endpoint and
schema named in these docs exists in the spec.

# Two rules for anything you add here

**The vendored spec wins any disagreement** — if prose contradicts it, the prose
is the bug.

**Claims carry their source.** Spec-verified statements stand plain; everything
else is tagged `[web-sourced]`, `[inference]` or `[conceptual — not in spec]`,
so the next reader can tell what was checked from what was assumed. Findings you
confirm against real code or data should be re-tagged as verified, and say what
you checked them against.
