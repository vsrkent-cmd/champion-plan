# Core accounting modules — review

A review of the three modules the Hub's accounting rests on, against what the
Buildium API can actually do. Full detail in [`reviews/`](reviews/); this is the
summary and the recommended order of work.

- [reviews/general-ledger.md](reviews/general-ledger.md) — extraction, trial balance, sync, writes
- [reviews/owner-reports.md](reviews/owner-reports.md) — the monthly owner statement, reviewed against the existing CSV implementation
- [reviews/payment-allocation.md](reviews/payment-allocation.md) — how tenant payments land on charges

---

## Three findings that change the plan

### 1. Buildium does not apply payments FIFO

This is the one to absorb first, because "tenant FIFO" describes a behavior
Buildium doesn't have by default.

Buildium's documented default is **largest-balance-first by charge category**,
not oldest-charge-first. On top of that sits an optional **Custom Payment
Allocation** priority list — an ordering of charge types configurable at three
levels (global, property, lease), which falls back to largest-balance for
anything the list doesn't cover. `[web-sourced — Buildium's blog and help
center; confirm against this account's own Settings → Residents → Payment
Allocations, and any property- or lease-level overrides]`

The API makes this worse rather than better: **none of that policy is readable
through the API.** The only allocation-adjacent field in the entire spec is
`RequirePaymentsInFull` (a single boolean, at account / lease /
ownership-account scope). `POST /v1/leases/{id}/autoallocatedpayments` takes a
`TotalAmount` and applies the account's invisible policy.

So a Hub module that replays tenant ledgers FIFO will diverge from Buildium on
any account with mixed charge types — rent plus late fees plus utilities — and
the divergence shows up exactly where it hurts: aging buckets and delinquency
notices.

**What to do:** transcribe the account's actual allocation policy from the UI
into Hub config, and implement priority-then-FIFO-within-category rather than
plain FIFO. Then run the divergence check below continuously.

### 2. Buildium tracks charge-level aging, but will not tell you the mapping

There is **no link anywhere in the API from a payment to the charges it paid.**
Lease payment lines are `{Amount, GLAccountId, ReferenceNumber}` — no charge id,
no applied/settlement array. Charges (`LeaseChargeMessage`: `Id`, `Date`,
`TotalAmount`, `Memo`, `BillId`, `Lines`) carry no remaining balance, no paid
flag, and **no due date at all**. Two open rent charges on the same GL account
are permanently indistinguishable in any payment readback.

The asymmetry is telling: on the payables side, `BillPaymentMessage` carries
`PaidBillIds` and `AppliedVendorCredits`, and bill payment lines carry
`BillLineId`. AP has the linkage; AR does not.

But Buildium plainly computes it internally, because
`GET /v1/leases/outstandingbalances` returns real aging —
`Balance0To30Days`, `Balance31To60Days`, `Balance61To90Days`,
`BalanceOver90Days`, `TotalBalance`, plus a per-GL-account breakdown, filterable
by `balanceduration` and `evictionstatus`.

**What to do:** Hub reconstructs allocation by replaying the lease ledger, and
treats that reconstruction as a *model* — then verifies it against
`outstandingbalances` at three levels on every sync:

| Check | What a mismatch means |
| --- | --- |
| `TotalBalance`, cent-exact | Hub is missing or double-counting transactions |
| The four aging buckets | Hub's *application order* is wrong — the policy is misconfigured |
| Per-GL `Balances[]` | Localizes which account the divergence is in |

Aging necessarily runs on the charge's transaction `Date`, since no due date
exists. Note also that leases at zero or credit balance are excluded from the
results, and there is no as-of-date parameter.

**For Hub-originated payments, prefer explicit `POST /payments` with
Hub-computed lines** — that makes Hub's model exact by construction. Resident
ePay payments (`BuildiumEFT` / `BuildiumCC` / `RetailCash`) are auto-allocated
by Buildium and can only be re-split afterward via `PUT /payments/{id}` (lines
only, same total).

### 3. The owner report's holdback is a plug figure

`Holdback = Total Paid − Draw − Fee − Expenses` always balances arithmetically,
which means every upstream error becomes "money we're holding for you": an NSF
reversal posted after export, a security deposit sitting inside Total Paid, a
mistyped draw — and, most likely of all, a missing expense file. The module
treats `cdl expenses.csv` as optional and reads its absence as zero expenses, so
every repair dollar reappears as holdback.

The API turns the plug into a checksum. Per-property cash balances at month
start and month end (`GET /v1/glaccounts/balances?accountingbasis=Cash&
entitytype=Rental&entityid={id}`, or better, `/v1/generalledger`, which returns
`BeginningBalance` and the period's `TotalAmount` in one call) give the identity:

```
beginning + collections − fees − expenses − draws == ending
```

If that doesn't hold, the report should refuse to render rather than present a
confident wrong number.

---

## Per-module verdict

### General ledger — buildable, with one calibration you must not skip

A complete, tie-out-able ledger is extractable and cheap: roughly 500–550
requests for 300 GL accounts over 24 months, a couple of minutes against the
~10-concurrent limit. Cheap enough to re-run monthly as an audit rather than
trusting incremental sync alone.

The discipline the API doesn't give you: enumerate the chart of accounts first
(`glaccountids` is a *required* filter), chunk ids to stay under the 4096-char
query-string cap, window by month, page at `limit=1000`, and **dedupe by
transaction `Id`** — chunked id filters return whole transactions, and every
double-entry transaction matches at least two chunks.

**The calibration:** read-side journal lines return a signed `Amount` with **no
`PostingType`**, and the spec never states the sign convention. The spec says
`TotalAmount` is the "sum of all `Journal.Lines.Amount`" — which cannot be true
of a balanced entry under a naive debit-positive/credit-negative reading, since
that sums to zero. The plausible conventions agree on asset and expense accounts
and diverge on liability, equity and income, so a convention validated only
against a bank account will silently flip the credit side of your trial balance.

Post a known journal entry, read it back, and calibrate across all five account
types plus a contra account. Then prove it continuously against
`/v1/glaccounts/balances` at the same date and basis.

**Sync design:** `lastupdatedfrom` exists on `/v1/generalledger/transactions`,
but a transaction-date window is still required — so an entry *edited* today but
*dated* last year escapes any recent-window sync. Use an epoch-wide date window
with a `lastupdatedfrom` cursor, and invalidate cached periods keyed to the
edited transaction's own date. Deletions stay invisible; only balance tie-outs
and periodic id sweeps catch them.

Two things not to trust: `entitytype=RentalOwner` (stored lines only ever carry
`Association`, `Rental` or `Company`, so this is a server-side expansion with
undefined ownership-history semantics — own the owner→property effective-date
map in Hub instead), and client-side derivation of cash basis from accrual data
(the single `IsCashPosting` boolean can't cleanly encode dual-basis journals —
pull both bases from the API).

### Owner reports — the API can produce the whole thing

The full monthly report is roughly `10 + 2n` calls per owner-month. Two things
that look impossible turn out not to be:

- **Owner draws.** "Owner draw" appears nowhere in the 2.1 MB spec and
  `OwnerContribution` is a read-only transaction type — but the CSV is fully
  reproducible from
  `GET /v1/generalledger/transactions?glaccountids={draw-equity-account}
  &selectionentitytype=RentalOwner&startdate=…&enddate=…`. That gives the
  transaction `Id` (the same journal id the CSV uses to group EFT batches),
  per-property `Journal.Lines[].AccountingEntity` and amounts, and
  `PaymentDetail.Payee.Name` — plus two things the CSV lacks: payment method and
  cleared/reconciled status. Calibrate which equity account the draw workflow
  posts to before relying on it.
- **Management fees.** Also zero API surface — no fee schedule, no percentage
  field, no fee transaction type. Fees are GL activity on the property's
  fee-expense account and nothing more, so anything miscoded to that account
  counts as a fee. Add a sanity flag when the fee isn't ≈10% of collections.

The module's `PostedRent`-over-`RecurringRent` rule is **correct**, and the spec
explains why: the rent schedule (`/v1/leases/{id}/rent`) is forward-looking
instruction, while billed rent is posted `Charge` transactions. Scope it by GL
account rather than by memo text.

Proration detection should move off memo regex (`"prorat"`, `"Rent X days"`)
onto structure: rent-schedule change history plus `LeaseFromDate` /
`MoveOutData` and daily arithmetic classify move-in and move-out prorations
deterministically. Keep memos as a fallback, and add an **UNEXPLAINED** bucket —
today every anomaly is forced into one of two narratives.

`RentalMessage.Reserve` is a static distributable-cash floor, not the holdback.
Report both, don't conflate them.

Ranked risks, the full list, and the exact call sequence for one owner-month are
in [reviews/owner-reports.md](reviews/owner-reports.md).

### Payment allocation — model it, then police it

Covered above. The detail — every partial-payment schema verbatim, what
`autoallocatedpayments` does and doesn't reveal, a `Decimal`-based replay engine
handling NSF reopening at original charge dates, prepayment buckets and refunds,
and the three-level divergence verifier — is in
[reviews/payment-allocation.md](reviews/payment-allocation.md).

---

## What none of the three can get from the API

No report endpoints — no P&L, balance sheet, cash flow or trial balance as
such; Hub computes every statement, including retained earnings and parent
rollups. No owner-draw or management-fee resources. No DELETE for anything
financial and no idempotency keys, so a retried write duplicates a transaction
you then cannot remove. No webhooks. Lock periods readable but not writable. No
GL-account deactivation. No exposed audit trail.

The shape this implies: **Buildium is the ledger of record; Hub is a
read-optimized replica with a single write gateway**, and a reconciliation suite
that blocks report generation whenever the books don't tie.

## Recommended order of work

1. **Calibrate the sign convention** on read-side journal lines. Everything
   downstream is wrong if this is wrong, and it's a day's work.
2. **Transcribe the payment-allocation policy** from the Buildium UI (global,
   then any property/lease overrides) into Hub config. Until this is written
   down, no ledger replay can be trusted.
3. **Make the owner report's holdback a tie-out** rather than a residual, and
   make the expense input mandatory. This is the fix with the most direct
   exposure to an owner.
4. **Build the GL extraction and reconciliation loop** — chunked, deduped, with
   the balance tie-out running on every sync.
5. **Migrate the owner report to the API**, running both paths in parallel for
   two clean months before retiring the CSVs.
6. **Implement the ledger replay and the three-level divergence check** against
   `outstandingbalances`, and alert on bucket-only mismatches — those mean the
   allocation policy is misconfigured, not that a number is off.
