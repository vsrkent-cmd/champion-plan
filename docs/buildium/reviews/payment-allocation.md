<!--
Module review. Verified against reference/openapi/buildium-openapi-v1.json;
claims from outside the spec are tagged [web-sourced], [inference] or
[conceptual — not in spec]. See ../07-gotchas.md for the API-wide traps this
builds on.
-->

# Review: Tenant payment allocation and FIFO reconstruction over the Buildium API

Scope: how a tenant payment is applied to charges in Buildium, what the REST API
exposes or controls of that application, and how Hub must reconstruct a
charge-level (FIFO) ledger for aged receivables and delinquency work.

Ground truth: `docs/buildium/reference/openapi/buildium-openapi-v1.json`
(OpenAPI 3.0, 2024-12, 261 paths / 436 schemas), parsed directly. Everything not
verifiable in the spec is tagged `[web-sourced]` or `[conceptual — not in spec]`
with its source named.

**Headline finding, stated up front:** the Buildium API has *no representation
of a payment-to-charge link anywhere in its 436 schemas*. Allocation is
expressed only as journal lines against GL accounts. Charge-level application
order — FIFO or otherwise — is a product behavior that happens inside Buildium,
is configured in a UI settings page the API cannot read, and per Buildium's own
marketing/help material is **not FIFO by default: the default is
"greatest balance first," with an optional custom priority order by charge
type** `[web-sourced]`. Any Hub feature that needs per-charge open balances must
compute them itself, and must treat its computation as a model to be reconciled
against `GET /v1/leases/outstandingbalances`, which is the only allocation-aware
readback the API offers.

---

## 1. The partial-payment settings: one boolean, no allocation order

All three endpoints share the **same two schemas**. Verbatim from the spec:

```json
"PartialPaymentSettingsMessage": {
 "type": "object",
 "properties": {
  "RequirePaymentsInFull": {
   "description": "Partial payment settings.",
   "type": "boolean"
  }
 }
}
```

```json
"PartialPaymentSettingsPatchMessage": {
 "type": "object",
 "properties": {
  "RequirePaymentsInFull": {
   "description": "Whether or not the ownership account payments are required in full.",
   "type": "boolean"
  }
 }
}
```

(That PATCH description mentions "ownership account" even on the lease
endpoint — a copy-paste bug in the spec already noted in
`03-receivables-and-payables.md` §2.11.)

The three levels, with exact permissions:

| Path | Methods | Permission |
|---|---|---|
| `/v1/administration/residentsettings/partialpaymentsettings` | GET / PATCH | `Administration > Application Settings` — `View` (`View` `Edit` for PATCH) |
| `/v1/leases/{leaseId}/partialpaymentsettings` | GET / PATCH | GET `Rentals > Leases - View`; PATCH `Rentals > Leases - View Edit` **and** `Administration > Application Settings - View Edit` |
| `/v1/associations/ownershipaccounts/{ownershipAccountId}/partialpaymentsettings` | GET / PATCH | GET `Associations > OwnershipAccounts - View`; PATCH adds `Administration > Application Settings - View Edit` |

All three PATCHes reference the same request body
(`PatchGlobalPartialPaymentSettingsPatchdocument`), all return
`PartialPaymentSettingsMessage`.

**Verdict:** the entirety of the settings surface exposed by the API is
`RequirePaymentsInFull: bool`. It is an *acceptance* control (may a resident
pay less than the full balance — in practice this governs resident-portal
ePay `[conceptual — not in spec]`), **not** an allocation control. Nothing in
these schemas — and nothing anywhere else in the spec; see §3 — expresses an
allocation order: no FIFO flag, no by-due-date option, no GL/charge-type
priority list. Buildium's UI *does* have a richer "Payment Allocations"
settings page at global, property, and lease level (`[web-sourced]`, §5); the
API exposes none of it, read or write.

## 2. `autoallocatedpayments`: fire-and-forget; the chosen allocation is only visible as GL splits

### Everything the spec says

`POST /v1/leases/{leaseId}/autoallocatedpayments` — summary "Create a payment
(auto allocated)", description verbatim:

> "Creates a payment on the lease ledger. Note that the recorded payment will
> be automatically allocated to the general ledger accounts based on the
> payment allocation settings. These settings can be found under the Settings >
> Application Settings > Residents page in your account. If you'd like to
> specify the GL accounts the payment should apply to, please use the Create a
> payment endpoint."

Permission `Rentals > Lease transactions - View Edit`. The ownership-account
twin (`POST /v1/associations/ownershipaccounts/{ownershipAccountId}/autoallocatedpayments`,
operation `CreateOwnershipAccountAutoAllocatedPayment`) has word-for-word the
same description (still pointing at the *Residents* settings page, oddly, for
an HOA ledger) and an identically shaped body.

Payload, verbatim fields of `LeaseAutoAllocatedPaymentPostMessage`
(required: `Date`, `PaymentMethod`, `SendEmailReceipt`, `TotalAmount`):

- `Date` (date) — "The date of the transaction. The date must be formatted as YYYY-MM-DD."
- `PaymentMethod` enum `["Check","Cash","MoneyOrder","CashierCheck","DirectDeposit","CreditCard","ElectronicPayment"]`
- `PayeeUserId` (int32, optional) — "The payee's user unique identifier."
- `Memo` (≤65, optional)
- `ReferenceNumber` (≤30, optional)
- `SendEmailReceipt` (bool) — "An indicator for whether or not to send an email receipt to the payee…"
- `TotalAmount` (double) — "The total amount of the payment being created."

**There is no `Lines` field.** The caller has zero influence on the split.
`OwnershipAccountAutoAllocatedPaymentPostMessage` is field-for-field identical.

Response: `201 Created`, a `Location` header ("The location to retrieve the
created resource."), body `LeaseTransactionMessage` (OA:
`OwnershipAccountTransactionMessage`).

### What the response — and any later read — can reveal

`LeaseTransactionMessage` (both the 201 body and
`GET /v1/leases/{leaseId}/transactions/{transactionId}`) carries, verbatim
fields: `Id`, `Date`, `TransactionType` (string) + `TransactionTypeEnum` (the
23-value enum), `TotalAmount` ("Sum of all `Journal.Lines.Amount` entries in
the transaction."), `CheckNumber`, `LeaseId`, `PayeeTenantId`,
`PaymentMethod`, and `Journal` (`JournalMessage`).

`JournalMessage` = `{Memo, Lines[]}`; `JournalLineMessage` verbatim:

- `GLAccount` (full `GLAccountMessage`)
- `Amount` (double)
- `IsCashPosting` (bool) — "Indicates whether the line item is a cash posting."
- `ReferenceNumber`, `Memo`
- `PropertyId`, `UnitId`

So after auto-allocation you can read back **how the payment was split across
GL accounts** (the non-cash journal lines: e.g. 1,200 → Rent Income, 150 →
Late Fees, plus the `IsCashPosting: true` Undeposited Funds line), stamped
with property/unit. That is the *whole* disclosure. There is:

- no charge id on any journal line,
- no list of charges the payment satisfied,
- no per-charge remaining balance anywhere,
- no "prepayment/unapplied amount" field if `TotalAmount` exceeded open charges
  (the remainder is presumably held per settings; the spec has no field for it —
  the string `prepay` does not occur in the document).

**Consequence:** if a tenant owes two rent charges of 1,500 each (July and
August, same Rent Income GL) and pays 1,500, auto-allocation returns one
journal line `{Rent Income, 1500}`. Whether that was "July's charge" is
*unknowable from the API* — the API's data model does not contain the
question. Charge-level attribution collapses whenever two open charges share a
GL account, which for rent is the normal case in every delinquency.

## 3. Charge-level allocation is not represented anywhere in the spec

Method: mechanical search of all 436 schemas' property names and all
description prose in the vendored spec.

Property-name search results (regex over every quoted identifier):

| Term | Hits |
|---|---|
| `AppliedTo`, `Allocation*`, `*allocat*`, `Settlement*`, `ChargeId`, `InvoiceId`, `RemainingBalance`, `AmountDue`, `OpenBalance`, `UnpaidAmount`, `PaidAmount`, `Prepayment` | **none** |
| `Applied*` | only `AppliedVendorCredits` / `AppliedVendorCreditMessage` — AP side (`BillPaymentMessage`), not resident ledgers |
| `DueDate` / `NextDueDate` | only on **bills** (`BillMessage`/Post/Put/Patch), **tasks/work orders**, `LeaseSecurityDepositPostMessage`, and rent-schedule charge messages (`NextDueDate`). **A posted lease charge has no due date** — `LeaseChargeMessage` is `{Id, Date, TotalAmount, Memo, BillId, Lines[]{Amount, GLAccountId}}`, nothing else. |

Prose search: every occurrence of "allocat" in the whole spec is the two
`autoallocatedpayments` descriptions quoted above. "priority" appears 61
times — all task priority. "oldest", "FIFO", "prepayment", "overpay": zero
occurrences.

Endpoint-by-endpoint check of the places a linkage could plausibly live:

- **`LeaseTransactionMessage`** (`GET /v1/leases/{id}/transactions and GET /v1/leases/{id}/transactions/{txId}`):
  journal lines only — GL account, amount, cash flag, property/unit. No charge
  reference. Interesting one-way exception: on the AP side, a lease `Charge`
  can carry `BillId`, and `BillPaymentMessage` has `PaidBillIds[]` and
  `Lines[]{BillLineId, Amount}` — so **bill payments DO link to what they
  pay** (per bill line). The resident-ledger payment deliberately has no
  analogous `ChargeLineId`. The asymmetry is the clearest evidence this is a
  modeling choice, not an oversight.
- **`GET /v1/leases/{leaseId}/charges/{chargeId}`** → `LeaseChargeMessage`:
  no paid/open/remaining amount, no status, no due date, no linked payments.
  A fully-paid charge is byte-for-byte indistinguishable from an unpaid one.
- **Charges list filters**: `transactiondatefrom/to`, `billids`, paging. No
  `paidstatus` (bills have one; lease charges do not).
- **`GET /v1/leases/outstandingbalances`** → per-lease aging buckets and a
  per-GL breakdown (`Balances[]{GlAccountId, TotalBalance}`) — allocation-aware
  *aggregates*, never per-charge (full dump in §6).
- **Ownership accounts**: `OwnershipAccountTransactionMessage` mirrors the
  lease message (same `Journal`, `OwnershipAccountId`/`PayeeAssociationOwnerId`
  instead of lease ids); OA charges, `/v1/associations/ownershipaccounts/outstandingbalances`
  — same shapes, same absences. Plus OA has **no `reversepayments` endpoint at
  all**.

**Conclusion (spec-verified, exhaustive):** the payment→charge linkage does
not exist in the API surface — not on payments, not on charges, not on
transactions, not as a separate resource. Buildium internally must track
per-charge application (its own UI shows per-charge open amounts and its aging
buckets prove date-aware application), but the API exports only two
projections of it: GL-level journal lines per transaction, and the aggregated
aging buckets. Anything finer, Hub must reconstruct.

## 4. Reconstructing a FIFO charge-level ledger in Hub

### Design

Since the API tells us *events* (charges, payments, credits, …, each with a
date, journal lines, and GL splits) but not *matchings*, Hub maintains its own
subledger by replaying the event stream through a deterministic matcher:

1. Pull the complete ledger: `GET /v1/leases/{leaseId}/transactions` (page by
   `offset`/`limit` up to 1000, all `transactiontypes`), plus
   `GET /v1/leases/{leaseId}/charges` to get charge ids and per-line GL splits
   (the transactions list shows charges as journals; the charges list gives
   the stable `chargeId` you will report on).
2. Sort deterministically: by `Date`, then debit-side events before
   credit-side events on the same date (a same-day charge should be payable by
   a same-day payment), then by `Id` ascending as the tie-break (ids are
   int32, monotone with creation order — a reasonable proxy for entry order
   `[inference]`).
3. Replay. Charges (and NSF-reopened amounts) create *open items* per
   (chargeId, GLAccountId) with a remaining balance. Payments, credits, and
   applied deposits consume open items **per GL account line**: a payment line
   of 1,500 on Rent Income can only extinguish open items whose line GL is
   Rent Income — this respects the one hard fact the API does give us (the GL
   split). Within the eligible set, consume **oldest charge date first**, tie-
   break lowest charge id (FIFO).
4. Unconsumed payment remainder becomes an *unapplied credit* bucket (per GL of
   the paying line), consumed first by future charges on that GL —
   prepayment modeling.
5. Emit per-charge open balances and bucket them by age.

Event-type handling — every relevant member of the 23-value
`TransactionTypeEnum`:

| Type | Treatment |
|---|---|
| `Charge` | Creates open items (one per journal/charge line, keyed by GL). |
| `Payment`, `ElectronicFundsTransfer`, `RentalApplicationFeePayment` | Consume open items per non-cash line GL, FIFO. |
| `Credit` | Consumes like a payment. `WaiveUnpaid` credits are Buildium's own "reverse a charge" device — FIFO-on-GL is an approximation, since the operator may have waived a *specific* charge that isn't the oldest. This is a known divergence source (see below). |
| `Refund` | Money out to tenant. Model as reducing unapplied credit first; if none, it *re-opens* receivable on its line GLs (a refund of previously-applied money makes the tenant owe again). |
| `ApplyDeposit` | Deposit withholding: debit deposit liability, credit income. On the ledger it *settles* open items on its income-line GLs like a payment. |
| `ReversePayment`, `ReverseElectronicFundsTransfer` (NSF) | **Un-consume**: find the reversed payment's allocations and reopen those open items with their original charge dates (so aging is preserved — a reversed March payment must make March rent old again, not create new-aged debt). Note the reversal transaction does not carry the reversed payment's id in the read schema — match by amount + GL + proximity, or record the id at write time if Hub posted the reversal itself (`POST .../reversepayments` requires the payment be **deposited**). The NSF fee charge (if posted) arrives as a separate ordinary `Charge`. |
| `UnreversedPayment` etc. | Redo the consumption (UI-only action; can appear in reads). |
| `Bill`, `Check`, `Deposit`, `GeneralJournalEntry`, `OwnerContribution`, `VendorCredit`, `VendorRefund`, `Other` | Generally not resident-receivable events; include any that carry lease journal lines on AR-relevant GLs as signed adjustments, and log them loudly — a GJE touching a lease ledger is exactly the kind of thing that silently breaks a replay. |

### Reference implementation

```python
from __future__ import annotations
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal


CONSUMERS = {"Payment", "ElectronicFundsTransfer", "Credit", "ApplyDeposit",
             "RentalApplicationFeePayment"}
REVERSALS = {"ReversePayment", "ReverseElectronicFundsTransfer",
             "ReverseRentalApplicationFeePayment"}


@dataclass
class OpenItem:
    charge_id: int          # LeaseChargeMessage.Id (or tx Id when unknown)
    charge_date: date
    gl_account_id: int
    original: Decimal
    remaining: Decimal
    memo: str = ""

@dataclass
class Consumption:            # audit trail: which payment ate which charge
    tx_id: int
    charge_id: int
    gl_account_id: int
    amount: Decimal

@dataclass
class LedgerState:
    open_items: list[OpenItem] = field(default_factory=list)
    # unapplied tenant money (prepayments / floating credit), per GL:
    unapplied: dict[int, Decimal] = field(default_factory=lambda: defaultdict(Decimal))
    consumptions: list[Consumption] = field(default_factory=list)
    # per payment-tx: what it consumed, so a ReversePayment can undo it
    by_tx: dict[int, list[Consumption]] = field(default_factory=lambda: defaultdict(list))
    anomalies: list[str] = field(default_factory=list)


def _dec(x) -> Decimal:
    # API emits doubles; money must not stay float
    return Decimal(str(x)).quantize(Decimal("0.01"))


def _sort_key(tx: dict) -> tuple:
    # date, then debits (charges) before credits, then id
    rank = 0 if tx["TransactionTypeEnum"] == "Charge" else 1
    return (tx["Date"], rank, tx["Id"])


def _noncash_lines(tx: dict):
    for ln in (tx.get("Journal") or {}).get("Lines") or []:
        if not ln.get("IsCashPosting"):
            yield ln["GLAccount"]["Id"], _dec(ln["Amount"])


def _consume_fifo(state: LedgerState, tx_id: int, gl_id: int, amount: Decimal):
    """Apply `amount` against open items on gl_id, oldest charge first."""
    eligible = sorted(
        (oi for oi in state.open_items if oi.gl_account_id == gl_id and oi.remaining > 0),
        key=lambda oi: (oi.charge_date, oi.charge_id),
    )
    for oi in eligible:
        if amount <= 0:
            break
        take = min(amount, oi.remaining)
        oi.remaining -= take
        amount -= take
        c = Consumption(tx_id, oi.charge_id, gl_id, take)
        state.consumptions.append(c)
        state.by_tx[tx_id].append(c)
    if amount > 0:                      # overpayment on this GL → prepayment
        state.unapplied[gl_id] += amount


def replay(transactions: list[dict], charges_by_tx_date: dict) -> LedgerState:
    """transactions: LeaseTransactionMessage dicts.
    charges_by_tx_date: {(date, gl, amount) -> charge_id} built from
    GET /leases/{id}/charges, best-effort mapping of journal lines to charge ids."""
    state = LedgerState()
    for tx in sorted(transactions, key=_sort_key):
        t = tx["TransactionTypeEnum"]
        txid, txdate = tx["Id"], tx["Date"]

        if t == "Charge":
            for gl_id, amt in _noncash_lines(tx):
                cid = charges_by_tx_date.get((txdate, gl_id, amt), txid)
                # new charge first drinks any unapplied credit on its GL
                avail = state.unapplied.get(gl_id, Decimal("0"))
                pre = min(avail, amt)
                if pre > 0:
                    state.unapplied[gl_id] -= pre
                    state.consumptions.append(Consumption(-txid, cid, gl_id, pre))
                if amt - pre > 0:
                    state.open_items.append(OpenItem(cid, txdate, gl_id, amt, amt - pre,
                                                     (tx.get("Journal") or {}).get("Memo", "")))

        elif t in CONSUMERS:
            for gl_id, amt in _noncash_lines(tx):
                _consume_fifo(state, txid, gl_id, amt)

        elif t in REVERSALS:
            # reopen what the reversed payment had consumed. The read schema does
            # not carry the reversed payment's id: match by (amount, date proximity)
            target = _find_reversed_payment(state, tx)
            if target is None:
                state.anomalies.append(f"tx {txid}: reversal with no matchable payment")
                continue
            for c in state.by_tx.pop(target, []):
                for oi in state.open_items:
                    if oi.charge_id == c.charge_id and oi.gl_account_id == c.gl_account_id:
                        oi.remaining += c.amount     # original charge_date kept → aging correct
                        break

        elif t == "Refund":
            for gl_id, amt in _noncash_lines(tx):
                avail = state.unapplied.get(gl_id, Decimal("0"))
                from_credit = min(avail, amt)
                state.unapplied[gl_id] -= from_credit
                if amt - from_credit > 0:
                    # refunding applied money re-opens receivable, aged from refund date
                    state.open_items.append(OpenItem(txid, txdate, gl_id,
                                                     amt - from_credit, amt - from_credit,
                                                     "reopened by refund"))
        elif t.startswith("Unreversed"):
            state.anomalies.append(f"tx {txid}: {t} (UI-only) — full re-replay recommended")
        else:
            if any(True for _ in _noncash_lines(tx)):
                state.anomalies.append(f"tx {txid}: unusual type {t} touches lease ledger")
    return state


def _find_reversed_payment(state: LedgerState, rev_tx: dict) -> int | None:
    total = _dec(rev_tx["TotalAmount"])
    candidates = [tid for tid, cons in state.by_tx.items()
                  if sum(c.amount for c in cons) == total]
    return candidates[-1] if candidates else None   # most recent same-amount payment


def aging(state: LedgerState, as_of: date) -> dict:
    buckets = {"0-30": Decimal("0"), "31-60": Decimal("0"),
               "61-90": Decimal("0"), "90+": Decimal("0")}
    per_charge = []
    for oi in state.open_items:
        if oi.remaining <= 0:
            continue
        age = (as_of - oi.charge_date).days
        key = "0-30" if age <= 30 else "31-60" if age <= 60 else "61-90" if age <= 90 else "90+"
        buckets[key] += oi.remaining
        per_charge.append({"charge_id": oi.charge_id, "charge_date": oi.charge_date,
                           "gl_account_id": oi.gl_account_id, "open": oi.remaining,
                           "bucket": key})
    total_credit = sum(state.unapplied.values(), Decimal("0"))
    return {"buckets": buckets,
            "total_open": sum(buckets.values(), Decimal("0")),
            "unapplied_credit": total_credit,
            "net_balance": sum(buckets.values(), Decimal("0")) - total_credit,
            "per_charge": per_charge}


def verify_against_buildium(computed: dict, ob_row: dict | None) -> list[str]:
    """ob_row: this lease's LeaseOutstandingBalanceMessage, or None if the lease
    was absent from GET /v1/leases/outstandingbalances (zero or credit balance)."""
    problems = []
    theirs_total = _dec(ob_row["TotalBalance"]) if ob_row else Decimal("0")
    if computed["net_balance"] != theirs_total:
        problems.append(f"TOTAL divergence: hub={computed['net_balance']} buildium={theirs_total}")
    if ob_row:
        pairs = [("0-30", "Balance0To30Days"), ("31-60", "Balance31To60Days"),
                 ("61-90", "Balance61To90Days"), ("90+", "BalanceOver90Days")]
        for mine, theirs in pairs:
            if computed["buckets"][mine] != _dec(ob_row.get(theirs) or 0):
                problems.append(f"bucket {mine}: hub={computed['buckets'][mine]} "
                                f"buildium={_dec(ob_row.get(theirs) or 0)}")
        # per-GL check against Balances[]{GlAccountId, TotalBalance} is the
        # sharpest signal: a GL-level mismatch localizes which account diverged.
    return problems
```

### The reconstruction is a model — divergence detection is mandatory

Hub's replay *emulates* Buildium's allocator; it is not a readback. Known
divergence sources, in rough likelihood order:

1. **Buildium's default order is not FIFO** — "greatest balance first"
   `[web-sourced]` (§5). If the account runs on the default, Hub's FIFO and
   Buildium's allocator will bucket the *same total* differently whenever
   multiple GLs are open.
2. **UI-driven targeted actions**: a staff member waiving a specific (non-
   oldest) charge, manual allocation edits via
   `PUT /payments/{id}` line re-splits, unreversals.
3. **Ordering ambiguity on same-day events** (our `Id` tie-break is an
   inference).
4. **GJEs and pass-through oddities** touching lease GLs.

Defense in depth:

- After every sync, run `verify_against_buildium` for every lease against
  `GET /v1/leases/outstandingbalances` (and the OA twin). Compare **three
  levels**: `TotalBalance` (must match to the cent — a mismatch means missed
  transactions or wrong prepayment netting), the four **aging buckets** (a
  bucket-only mismatch with a matching total means Hub's application *order*
  differs from Buildium's — the FIFO assumption failed for that lease), and
  the **per-GL `Balances[]`** rows (localizes the divergent account).
- Caveat: the endpoint "will not return" zero/credit-balance leases, so
  absence ⇒ assert Hub's net balance ≤ 0, not == 0. Note `TotalBalance`'s
  netting of credit balances against aged debt is not documented — determine
  it empirically on a lease with both, and pin the finding.
- Flag every anomaly the replay logs; leases with anomalies get a "computed
  aging unverified" badge and never drive an automated delinquency notice.
- Sync incrementally but **re-replay from lease inception** on any change —
  ledgers are small (hundreds of rows) and full replay kills drift; there is
  no safe incremental application of an NSF into a partially-replayed state.

## 5. Does Buildium actually apply FIFO? `[web-sourced]` — no, not by default

Everything in this section is **product behavior documented outside the spec**
and MUST be confirmed in this account's own Settings > Application Settings >
Residents > Payment Allocations page before Hub relies on it. Sources:
Buildium's blog "Introducing: Custom Payment Allocation"
(buildium.com/blog/introducing-custom-payment-allocation/) and Help Center
"How do I create custom payment allocations?" (help.buildium.com article
1557495333395 / support.buildium.com article 219578587).

- **Default behavior: the payment goes to the charge *category* with the
  greatest balance first** (typically rent, since it's the largest item) — not
  the oldest charge.
- **Custom Payment Allocation**: an ordered priority list *by charge type /
  GL category* (e.g. rent → utilities → late fees), configurable at three
  levels — globally (Settings > Application Settings > Residents > Payment
  Allocations), per property (Rentals > Properties > … > Financials > Lease
  Payment Settings > Override Payment Allocations), and per lease (Rental >
  Leases > … > Financials > Payment Settings > Override Payment Allocations).
- After the custom list is exhausted, remaining money falls back to the
  **largest-balance-first** rule for categories not covered.
- Within a single category with multiple open charges (two months of rent),
  the help material found does not state the intra-category order; oldest-first
  is the sane guess and matches how its aging stays coherent, but it is
  **unconfirmed** `[inference — verify empirically]`.
- Prepayments: money not yet due is held (liability) and applied when the
  charge posts `[web-sourced — "Resident Prepayment Improvements", help
  article 360047140252]`.

None of this — neither the current allocation order nor the existence of
property/lease-level overrides — is readable or writable through the API.
The API's partial-payment endpoints (§1) are a different, adjacent setting.

**What each possible behavior means for Hub:**

| If the account's allocator is… | Consequence for Hub |
|---|---|
| Default (greatest balance first) | Hub's FIFO replay diverges at the *bucket* level whenever ≥2 categories are open. Either re-implement greatest-balance-first in the replay, or stop trusting per-charge output and use only Buildium's buckets. |
| Custom priority list | Hub must transcribe the priority list (all three levels of overrides!) *by hand* into config, keep it in sync with the UI manually, and implement priority-then-FIFO-within-category. An admin changing the UI setting silently breaks Hub. |
| Pure FIFO by charge date | §4's replay is faithful as written. (Least likely per the sources.) |
| Hub posts explicit `/payments` for everything | Buildium's allocator never runs on Hub-originated money; Hub's own rule *is* the truth for those payments. Residual risk only from ePay/portal payments, which are allocated by Buildium's settings regardless. |

The last row is the strategic escape hatch — see §7. Note the ePay carve-out:
resident-portal payments arrive with `PaymentMethod` `BuildiumEFT`/`BuildiumCC`/
`RetailCash` and were auto-allocated by Buildium; on those, `PUT /payments/{id}`
can re-split lines (same total) — Hub can *re-allocate portal payments to match
its own FIFO model* after the fact, which converts model-risk into an explicit
write.

## 6. Aged receivables: given vs computed

### Given — `GET /v1/leases/outstandingbalances`, verbatim

Description: "Retrieves a list of leases that have outstanding balances.
Leases with a zero or credit balance will not be returned in the results."
Permission `Rentals > Outstanding Balances - View`.

Query parameters (all optional):

| Param | Type / enum |
|---|---|
| `entitytype` | `["Rental","RentalOwner"]` |
| `entityid` | int32 |
| `leasestatuses` | array of `["Active","Past","Future"]` |
| `leaseids` | array of int32 |
| `pastdueemail` | `["NoEmailAddress","Sent"]` |
| `balanceduration` | `["TotalBalance","Balance0to30Days","Balance31to60Days","Balance61to90Days","BalanceOver90Days"]` |
| `evictionstatus` | `["NotEvictionPending","EvictionPending"]` |
| `orderby`, `offset` (default 0), `limit` (1–1000, default 50) | |

`LeaseOutstandingBalanceMessage`, every field with its verbatim description:

- `LeaseId` (int32) — "Lease unique identifier."
- `PropertyId` (int32), `UnitId` (int32)
- `Balance0To30Days` (double) — "Outstanding balance due from within the last 30 days."
- `Balance31To60Days` — "Outstanding balance due from within 31 to 60 days ago."
- `Balance61To90Days` — "Outstanding balance due from within 61 to 90 days ago."
- `BalanceOver90Days` — "Outstanding balance due from over 90 days ago."
- `TotalBalance` (double) — "Total outstanding balance due."
- `Balances[]` — "Breakdown of outstanding balance due by general ledger account." → `OutstandingBalancesLineMessage {GlAccountId (int32), TotalBalance (double)}`
- `PastDueEmailSentDate` (date-time) — "Date of notification for outstanding balance."
- `EvictionPendingDate` (date) — "Date of notification for pending eviction."
- `IsNoticeGiven` (bool) — "Indicates if notice was sent."

OA twin `/v1/associations/ownershipaccounts/outstandingbalances`: filters
`associationid`, `ownershipaccountstatuses` `["Active","Past","Future"]`,
`ownershipaccountids`, `pastdueemail`, `balanceduration` (same enum), paging —
no eviction filter; response drops `EvictionPendingDate`/`IsNoticeGiven`.

### What must be computed, and whether Buildium's aging is authoritative

**Trust Buildium's buckets as the authority on *how much* is aged and *which
bucket*** — they are produced by the allocator that actually applied the
payments, i.e. they embody the very linkage the API withholds. Hub cannot
produce a more authoritative number, only a more detailed one.

Aging **basis**: the bucket descriptions say "due from … days ago", but the
spec gives lease charges **no due date** (§3 — `DueDate` exists only on bills,
tasks, security-deposit setup and rent-schedule `NextDueDate`). So the only
per-charge date Buildium has for a posted lease charge is its transaction
`Date`, and the aging is necessarily anchored to charge date, with "due" ≈
"charged" for ledger charges `[inference from schema: no other date exists to
age on]`. Rent charges post on their due date by default (rent schedules'
`PostDaysInAdvance` deliberately separates *ledger visibility* date from
transaction `Date`), so charge date ≈ due date for rent — but a manually
backdated or future-dated one-off charge ages from its `Date`, full stop.

What the endpoint **cannot** give and Hub must compute (via §4):

- per-charge open amounts ("March rent: $312 still open");
- per-charge aging detail beneath the four buckets, or custom bucket edges;
- any figure for leases at zero/credit balance (excluded from results);
- "as of" historical aging — the endpoint is now-only, no as-of-date
  parameter; historical aged-AR snapshots must be replayed (or archived
  nightly from this endpoint);
- cross-charge detail for delinquency letters ("you owe July rent + Aug late
  fee" itemization).

Practical posture: use Buildium's buckets as the *reported* number (they match
what staff sees in Buildium and what a court/owner sees on Buildium's own
reports); use Hub's replay for *itemization*, and refuse to itemize where
`verify_against_buildium` reports bucket divergence.

## 7. Write-path guidance: explicit `/payments` vs `/autoallocatedpayments`

The trade-off, precisely:

| | `POST /payments` (explicit `Lines`) | `POST /autoallocatedpayments` |
|---|---|---|
| GL split | Chosen by caller, deterministic, echoed back | Chosen by Buildium per settings **the API cannot read** (§1, §5) |
| Charge-level meaning | Still implicit (no charge ids on lines) — but caller *knows its own intent* and can record the intended charge matching in Hub at write time | Unknowable beyond GL split |
| Consistency with Buildium UI expectations | Caller may contradict the configured allocation policy staff expects (e.g. pay late fees before rent when policy says rent first) | Always matches account policy, including per-property/per-lease overrides Hub can't see |
| Failure modes | Caller must compute open GL balances first; a stale view mis-splits (422 risk if lines don't validate; wrong-GL split posts fine and silently contradicts reality) | `TotalAmount` can't mis-split; overpayment handling (prepayment) follows settings |
| Idempotency/audit | Hub owns the record of *why* each dollar went where | "Buildium decided" is the entire audit trail |

**Recommendation: use explicit `POST /payments` for every payment Hub
originates, with lines produced by Hub's own allocator (the §4 FIFO engine run
against current open items), and record the intended per-charge matching in
Hub's DB in the same transaction.** Reasoning: Hub's entire purpose here is a
correct charge-level ledger; auto-allocation reintroduces at post time the
exact black box we then have to reverse-engineer at read time. With explicit
lines, Hub's model of Hub-posted payments is exact by construction — model
risk shrinks to externally-originated money.

Two qualifications:

1. **Resident ePay is auto-allocated regardless** — Hub never posts those.
   Detect them (`PaymentMethod` = `BuildiumEFT`/`BuildiumCC`/`RetailCash`) and
   either (a) accept Buildium's GL split as ground truth for the replay
   (treat the split as *given*, apply FIFO only within each GL), or (b)
   actively re-split via `PUT /payments/{paymentId}` to match Hub's allocator
   (allowed for ePay methods: lines only, same total). (b) makes the ledger
   uniform but edits the resident-visible record — decide with the ops team.
2. If Hub is used *alongside* heavy Buildium-UI usage and the ops team relies
   on a configured custom allocation policy, mirroring that policy in Hub's
   allocator (priority list, then FIFO within category) beats pure FIFO —
   least surprise for staff, minimal bucket divergence.

Operational sequencing for explicit payments: read open GL balances
(`outstandingbalances.Balances[]` or Hub's replay) → compute lines → check
lock period (`GET /v1/administration/accountinglockperiod`) → POST → persist
returned `Id` + intended charge matching. Never blind-retry (no idempotency
keys); on timeout re-read `/transactions` before re-posting.

## 8. Risks, ranked (wrong balance / wrong delinquency notice first)

1. **FIFO assumption vs actual allocator (default = greatest-balance-first).**
   Hub's per-charge itemization and bucket placement will be wrong on any
   lease with multiple open categories if the replay assumes FIFO while
   Buildium ran its default or a custom priority. Wrong bucket ⇒ wrong
   delinquency letter. Mitigation: §4 three-level verification, §5 settings
   transcription, §7 explicit writes.
2. **Unreadable, silently changeable allocation settings.** Global,
   per-property, and per-lease overrides live only in the UI; an admin edit
   invalidates Hub's transcribed policy with no API-visible signal. Mitigation:
   periodic bucket-divergence monitoring is the *only* detector; alert on any
   new divergence trend.
3. **NSF handled as new debt instead of reopened old debt.** A reversed March
   payment must re-age March's charge; naive handling creates fresh 0–30
   debt and understates delinquency (and `reversepayments` only works on
   *deposited* payments — an undeposited bad check reversed in the UI may
   surface differently). Also: OA ledgers have **no** reversepayments endpoint;
   HOA NSFs appear from UI actions only.
4. **Prepayment/credit netting in `TotalBalance`.** Whether Buildium nets
   unapplied credit against aged debt in buckets vs total is undocumented;
   zero/credit-balance leases are simply absent from the endpoint. Mis-netting
   flips "current" tenants into delinquent lists. Pin behavior empirically.
5. **Same-GL charge collapse.** Two open rent charges are indistinguishable in
   any payment readback; any per-charge claim in a notice ("July rent unpaid")
   rests wholly on Hub's model. Never state per-charge detail on a lease whose
   verification shows bucket divergence.
6. **Float money.** All amounts are OpenAPI `double`; a replay in float drifts
   cents and false-positives the divergence detector. `Decimal` end-to-end.
7. **Same-day ordering ambiguity.** Charge and payment on the same date with
   id-order inverted (backdated entries!) can flip which charge stayed open.
   Backdated writes are legal until the lock period.
8. **UI-only actions in the stream**: unreversals (`Unreversed*` types exist,
   no endpoint), GJEs on lease GLs, manual line re-allocations — all mutate
   history under the replay. Full re-replay per sync (not incremental) plus
   anomaly quarantine.
9. **Aging basis ≠ legal due date.** Charges have no `DueDate`; aging runs on
   charge `Date`. Grace-period jurisdictions or backdated charges make
   Buildium's "past due" differ from the lease's legal past-due. Hub's notices
   should apply grace logic on top, not assume the bucket is legally past due.
10. **Spec vintage.** 2024-12 snapshot; the 2025-07 SDK already added
    endpoints. Before hard-coding "no allocation readback exists," re-check
    developer.buildium.com for a newer spec (the settings-read gap is exactly
    the kind of thing Buildium might close).

## Prioritized findings

1. **[P0, spec-verified]** No payment→charge linkage exists anywhere in the
   API: no charge id on payment lines, no applied/settlement structure, no
   remaining-balance or paid-status on charges, no due date on charges.
   Charge-level allocation must be reconstructed; it cannot be read.
2. **[P0, web-sourced — confirm in account UI]** Buildium's default allocation
   is greatest-balance-first with optional custom per-category priority at
   global/property/lease level — *not* FIFO. A pure-FIFO Hub replay will
   misbucket real accounts. Confirm this account's Payment Allocations
   settings before shipping the replay, and encode the actual policy.
3. **[P0, spec-verified]** The API's partial-payment settings are exactly one
   boolean (`RequirePaymentsInFull`) at three scopes; the allocation-order
   settings that `autoallocatedpayments` obeys are not exposed read or write.
   Auto-allocation is therefore an uncontrollable black box; prefer explicit
   `POST /payments` with Hub-computed lines for all Hub-originated money, and
   treat ePay-originated payments' GL splits as given (or re-split via PUT).
4. **[P0, design]** `GET /v1/leases/outstandingbalances` (aging buckets +
   per-GL breakdown) is the only allocation-aware readback and must be wired
   in as a continuous divergence detector against Hub's replay — total, per
   bucket, per GL — with itemized delinquency output suppressed on divergent
   leases. Treat Buildium's buckets as the reported authority; Hub adds
   itemization, not correction.
5. **[P1, spec-verified]** Reversals and edge flows break naive replays:
   `reversepayments` requires a deposited payment and its read form doesn't
   reference the reversed transaction; ownership accounts lack the endpoint
   entirely; `Unreversed*` types and GJEs appear only from UI actions; charges
   age on transaction `Date` because no due date exists. The replay must
   reopen original charge dates on NSF, re-replay from inception each sync,
   and quarantine anomalies.

### Sources (non-spec)

- [Introducing: Custom Payment Allocation — Buildium blog](https://www.buildium.com/blog/introducing-custom-payment-allocation/)
- [How do I create custom payment allocations? — Buildium Help Center](https://help.buildium.com/hc/s/article/How-do-I-create-custom-payment-allocations-1557495333395) ([legacy](https://support.buildium.com/hc/en-us/articles/219578587-How-do-I-create-custom-payment-allocations-))
- [Resident Prepayment Improvements — Buildium Help Center](https://support.buildium.com/hc/en-us/articles/360047140252-Resident-Prepayment-Improvements-)
- [How do I add tenant payments? — Buildium Help Center](https://help.buildium.com/hc/s/article/How-do-I-add-tenant-payments-1557495015924)
- [Property Management Accounting Basics in Buildium — APM Help](https://www.apmhelp.com/blog/buildium/property-management-accounting-basics-buildium)

(buildium.com is blocked by this environment's proxy; the above were reached
via search-result summaries only — treat every `[web-sourced]` claim as
pending confirmation in the account's own settings UI.)
