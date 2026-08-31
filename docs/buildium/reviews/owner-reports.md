<!--
Module review. Verified against reference/openapi/buildium-openapi-v1.json;
claims from outside the spec are tagged [web-sourced], [inference] or
[conceptual — not in spec]. See ../07-gotchas.md for the API-wide traps this
builds on.
-->

# Review: VSR Owner Reporting Module — CSV skill vs. Buildium API

Scope: the `owner-report` skill (monthly owner HTML report from Buildium CSV exports) reviewed
against the vendored Buildium OpenAPI 3.0 spec
(`docs/buildium/reference/openapi/buildium-openapi-v1.json`) and the verified docs in
`docs/buildium/01,03,05,07`. Every API claim below was checked against the spec unless tagged
`[conceptual — not in spec]` or `[inference]`.

---

## 1. What an owner report needs, accounting-wise — line-by-line API mapping

An owner statement is a cash-basis, per-property funds statement, not a P&L. Its identity is:

```
Ending cash held  =  Beginning cash held
                   + collections (rent + other receipts, net of NSF reversals)
                   − management fees
                   − expenses / bills paid
                   − owner draws
```

"Holdback" is not an independent line — it *is* ending cash held (less any target reserve).
Mapping each line to the API:

| Line item | Endpoint + field | Verdict |
|---|---|---|
| **Beginning cash (per property)** | `GET /v1/glaccounts/balances?accountingbasis=Cash&asofdate={M-1 last day}&entitytype=Rental&entityid={propertyId}&glaccountids={bank GL account ids}` → `AccountingEntityBalances[].Balance` | **Yes.** Balances are inception-to-date "as of" a date, so the day before the period start is the beginning balance. Enumerate bank GL accounts first via `GET /v1/glaccounts` (`IsBankAccount=true`); honor `ExcludeFromCashBalances`. |
| **Rent charged (billed in month M)** | Per lease: `GET /v1/leases/{leaseId}/transactions?transactiondatefrom={M1}&transactiondateto={Mend}&transactiontypes=Charge`, keep `Journal.Lines` whose `GLAccount` is a rent-income account. Portfolio-wide: `GET /v1/generalledger/transactions?glaccountids={rent income ids}&startdate&enddate&selectionentitytype=Rental&selectionentityid={propertyId}` | **Yes**, and better than the CSV: line-level GL account + amount + memo per charge. |
| **Rent collected** | Same endpoints with `transactiontypes=Payment` (and net out `ReversePayment` / `UnreversedPayment`); or as the cash-basis delta on income accounts (see §7) | **Yes.** Payment date = `Date`; method = `PaymentMethod`/`PaymentDetail`. |
| **Management fees** | No fee endpoint exists (see §3). GL activity only: `GET /v1/generalledger?accountingbasis=Cash&glaccountids={mgmt-fee expense id}&startdate&enddate&entitytype=Rental&entityid={propertyId}` → `TotalAmount` | **Indirect only.** |
| **Expenses / bills paid** | `GET /v1/bills?entitytype=Rental&entityid={propertyId}&paidstatus=Paid&frompaiddate={M1}&topaiddate={Mend}` → `Lines[]` (`AccountingEntity`, `GLAccount`, `Amount`, `Memo`, vendor via `VendorId`); payments via `GET /v1/bills/{billId}/payments`. Non-bill expenses (checks, withdrawals) via GL expense-account activity as above | **Yes**, richer than `cdl expenses.csv` (vendor, work order, reference number, files). |
| **Owner draws** | No draw resource (see §2). Reconstructed from checks / bank transactions / GL equity activity | **Indirect only, but fully reconstructable.** |
| **Holdback / funds held** | Computed: cash balance as of month end (same call as beginning cash with `asofdate={Mend}`). Target reserve: `GET /v1/rentals/{propertyId}` → `RentalMessage.Reserve` | **Yes — and this is the correct replacement for the skill's formula (§4).** |
| **Ending cash** | `GET /v1/glaccounts/balances` … `asofdate={Mend}` | **Yes.** |
| **YTD collected** | Balance delta on income accounts: `balances(asofdate=Mend)` − `balances(asofdate=Dec 31 prior year)`, `accountingbasis=Cash`, `entitytype=Rental` | **Yes** (two calls per scope; no start-date parameter exists). |
| **Delinquency / aged balances** | `GET /v1/leases/outstandingbalances?entitytype=RentalOwner&entityid={ownerId}` → `Balance0To30Days…BalanceOver90Days`, `TotalBalance`, per-GL `Balances[]`, `EvictionPendingDate`, `IsNoticeGiven` | **Yes** — direct replacement for `cdl Delinquent_Tenants.csv`, with eviction status the CSV lacks. |
| **Rent roll data** (lease dates, tenants, deposit, current rent) | `GET /v1/leases?propertyids=…` → `LeaseFromDate/ToDate`, `CurrentTenants`, `PaymentDueDay`, `AccountDetails.Rent`, `AccountDetails.SecurityDeposit`, `MoveOutData` | **Yes** — replaces `cdl rent roll.csv` and gives `PaymentDueDay` directly (the skill currently infers the due day from statement memos). |
| **Owner identity** | `GET /v1/rentals/owners?propertyids=…` → `RentalOwnerMessage` (`PropertyIds`, tax info, management agreement dates) | **Yes.** |

Everything the report shows is producible from the API. Two lines (fees, draws) have no first-class
resource and must be reconstructed from GL/bank activity — that is the whole integration risk.

---

## 2. The owner draw problem

**Verified in the spec:** the string "owner draw" (any casing) appears nowhere in the 2.1 MB spec.
`OwnerContribution` (and `ReverseOwnerContribution`, `UnreversedOwnerContribution`) exist only as
values of the read-side `TransactionType` enum on `GeneralLedgerTransactionMessage`,
`LeaseTransactionMessage`, `BankAccountTransactionMessage`, `GeneralLedgerEntryMessage`, and
`RecurringTransactionMessage`. There is **no endpoint that creates, lists, or filters owner
draws/distributions as such**. The rental-owner resource (`/v1/rentals/owners`) has no financial
sub-resource. (`/v1/tasks/rentalownerrequests/{id}/contributiondata` is task metadata for
*requesting* owner contributions, not money movement.)

A draw is retrievable only as what it physically is:

1. **Check to the owner** — `GET /v1/bankaccounts/{bankAccountId}/checks?startdate&enddate` →
   `BankAccountCheckMessage`. `Payee.Type` (write enum `['Vendor','RentalOwner']`; read
   `PayeeMessage.Type` also allows Tenant/Staff/etc.) identifies the owner; `Lines[]` each carry
   `GLAccountId`, `AccountingEntity` (→ property), `Amount`, `Memo`. One check split across N
   properties = N lines = the EFT-batch structure the skill renders.
2. **Bank transaction stream** — `GET /v1/bankaccounts/{bankAccountId}/transactions?startdate&enddate`
   → `BankAccountTransactionMessage` with `TransactionType` ∈ {`Check`,
   `ElectronicFundsTransfer`, …}, `PaidTo[]` (`PayeeMessage`, filter `Type='RentalOwner'`),
   `Amount`, `ReconciliationStatus`. This is the only place EFT draws paid through Buildium's
   ePay surface with a typed payee, and the only place you can see whether the draw has
   **cleared** (`ReconciliationStatus`: `UnReconciled`/`Cleared`/`Reconciled`).
3. **GL activity on the owner-draw equity account** —
   `GET /v1/generalledger/transactions?glaccountids={ownerDrawEquityId}&startdate={M1}&enddate={Mend}&selectionentitytype=RentalOwner&selectionentityid={ownerId}`
   → `GeneralLedgerTransactionMessage[]`.

**The query that reproduces `cdl owner draw details.csv`** is (3). Field-for-field:

| CSV field | API field |
|---|---|
| `id` (journal id; groups draws into one EFT batch) | `GeneralLedgerTransactionMessage.Id` — the transaction id; all per-property journal lines of one batch draw live in one transaction. Group by `Id` exactly as the skill groups by `id`. |
| `buildingName` / property | `Journal.Lines[].AccountingEntity` (`AccountingEntityType='Rental'`, `Id` = propertyId) → resolve name via `GET /v1/rentals` |
| draw amount per property | `Journal.Lines[].Amount` for lines whose `GLAccount` is the owner-draw equity account (signed; the offsetting line hits the bank GL account) |
| `payeeName` | `PaymentDetail.Payee.Name` (`PaymentDetail.Payee.Type='RentalOwner'`); `PaymentDetail.PaymentMethod` distinguishes check vs `DirectDeposit`/`ElectronicPayment` |
| draw date | `Date` |
| check # | `CheckNumber` |

Caveats, all verified:
- You must first **discover the owner-draw GL account id**: `GET /v1/glaccounts`, pick
  `Type='Equity'` and match by `Name`/`DefaultAccountName`. Which account Buildium's draw workflow
  posts to is **not stated in the spec** — pin it once against a known month and assert on it
  (`IsDefaultGLAccount`/`DefaultAccountName` help but the draw-account linkage is
  `[conceptual — not in spec]`).
- `glaccountids`, `startdate`, `enddate` are **required** on this endpoint.
- Sign convention of `Journal.Lines[].Amount` is unstated in the spec (write-side uses
  Debit/Credit flags, read-side returns signed amounts with no posting type — see 07-gotchas).
  Calibrate against one known draw before trusting signs.
- Draws **cannot be created** via a draw API either; writing one means
  `POST /v1/bankaccounts/{id}/checks` with payee type `RentalOwner` and per-line accounting
  entities, or a bank withdrawal. Out of scope for reporting but relevant to the Hub roadmap.

**Verdict: the API can fully reproduce the draw CSV**, including per-property line splits, batch
grouping by journal/transaction id, payee name, and date — plus two things the CSV lacks:
payment method and reconciliation (cleared) status.

---

## 3. Management fees

**Verified:** the strings "management fee" / "ManagementFee" appear **zero** times in the spec.
There is no fee schedule resource, no fee-percentage field on `RentalMessage`, `RentalOwnerMessage`
(only `ManagementAgreementStartDate/EndDate` — dates, no terms), and no fee transaction type.
Buildium's UI fee engine is entirely invisible to the API.

Fees are therefore *only* GL activity on the property's books:

```
GET /v1/generalledger?accountingbasis=Cash
    &glaccountids={management-fee expense GL id}
    &startdate={M1}&enddate={Mend}
    &entitytype=Rental&entityid={propertyId}
→ GeneralLedgerMessage.TotalAmount  (plus dated Entries[] for the detail rows)
```

Identification recipe: `GET /v1/glaccounts` → account with `Type='Expense'` and a name matching
the fee account VSR uses (Buildium provisions a default management-fee expense account;
`IsDefaultGLAccount`/`DefaultAccountName` can pin it, but the exact default name is
`[conceptual — not in spec]`). The corresponding fee *income* lands on the Company entity's books,
not the Rental's — the owner report should use the property-side expense.

Risks of fee-as-GL-activity:
- **No structural marker.** Any manual journal entry or miscoded bill hitting that account counts
  as "fee." Cross-check: fee ≈ 10% of rent collected; flag any month where
  `|fee − 0.10 × collections| > $1` per property rather than silently printing it.
- Fee **reversals/adjustments** appear as negative entries — sum, don't take the last entry.
- If VSR ever splits fee types (leasing fee vs. management fee) into separate GL accounts, the
  hard-coded account list silently under-reports; enumerate by name pattern and review annually.
- `TransactionType` on fee entries is whatever the UI workflow posted (`Check`, `Bill`,
  `GeneralJournalEntry`…) — do not filter fees by transaction type at all, only by GL account.

---

## 4. Reserve / holdback

**Spec verbatim** (`RentalMessage.Reserve`, also writable on `RentalPropertyPostMessage` /
`RentalPropertyPutMessage`): *"A property reserve is cash that a property manager keeps on hand in
case of unexpected expenses. It is available cash that isn't disbursed in an owner draw."*

So `Reserve` is a **target floor on distributable cash** — a static per-property attribute used by
the draw workflow. It posts nothing to the GL (no GL account, no transaction type references it),
and it is *not* the month's holdback. Relationship to the skill:

- Skill's `Holdback` = money collected this month but not paid out this month (a **flow**).
- `Reserve` = cash the manager intends to always keep (a **stock target**).
- The real, auditable stock is the property's **cash-basis cash balance** — which the API gives
  directly and the CSVs never do.

### Critique of `Holdback = Total Paid − Draw − Fee − Expenses`

As an *identity about this month's flows* it is arithmetic, so it always "works" — and that is the
problem: **it is a plug.** Every error and every omitted flow lands in Holdback with no way to
distinguish "money deliberately held" from "money miscounted":

| Failure mode | What the formula does |
|---|---|
| NSF/reversed payment after the CSV cut | `Total Paid` overstated → phantom positive holdback the owner expects to receive later |
| Security deposit received (liability, not income) | If it's in `Total Paid`, it inflates holdback; the money is never distributable |
| Expenses CSV absent (skill: "optional") | Expenses treated as $0 → all real expenses masquerade as holdback |
| Bill paid from prior-month holdback | Draw+fee+expenses exceed this month's collections → negative holdback the skill must hand-wave as "release" |
| Prior-month holdback released | Negative number with no link to the month it came from — no running ledger, so multi-month chains are unverifiable |
| Partial/multiple draws spanning month-end | Draw dated the 1st of next month → holdback overstated this month, understated next |
| Owner contribution received | Not in any CSV → silently distorts the plug |
| Tenant charge-backs, application fees, utility reimbursements | Whatever isn't in the four CSVs becomes "holdback" |

The formula also has **no cross-month conservation check**: nothing verifies that last month's
holdback ± this month's flows equals this month's holdback.

### Better-grounded computation (API, cash basis, per property)

```
B = Σ bank-account GL balances, entitytype=Rental, entityid=P, accountingbasis=Cash, asofdate = day before month start
E = same, asofdate = month end
Funds held (holdback stock)      = E                      # optionally minus security-deposit liability balance
Net held/released this month     = E − B
Distributable (Buildium's rule)  = E − RentalMessage.Reserve
```

Then **prove the month ties out**:

```
B + collections − fees − expenses − draws  ==  E        (each term from §1's queries)
```

If it doesn't, the report has a data error — surface the discrepancy instead of printing it as
"holdback." This converts the plug into a checksum. The skill's flow number stays useful as the
*narrative* line ("collected but not yet drawn"), but it should be derived as `E − B` adjusted for
non-distribution flows, and reconciled, not defined by subtraction of four CSVs.

---

## 5. `PostedRent` vs `RecurringRent`

API equivalents, verified:

| CSV concept | API object |
|---|---|
| `RecurringRent` (current/future scheduled rent) | `GET /v1/leases/{id}/rent` → `LeaseRentMessage[]`: `StartDate`, `EndDate`, `TotalAmount`, `RentCycle`, `Charges[]` (`Amount`, `GLAccountId`, `DueOnDayOfTheMonth`, `FirstChargeDate`, `PostDaysInAdvance`). Multiple schedules per lease when terms change — this **is** the rent-increase history the skill reverse-engineers from two months of CSVs. Also `LeaseMessage.AccountDetails.Rent` (current) and `RecurringTransactionMessage` rows with non-null `RentId`. |
| `PostedRent` (actually billed in month M) | `GET /v1/leases/{leaseId}/transactions?transactiondatefrom={M1}&transactiondateto={Mend}&transactiontypes=Charge`, then sum `Journal.Lines[].Amount` restricted to rent-income GL accounts. |

**The skill's rule is correct and the spec confirms why**: the rent schedule is a forward-looking
instruction (a pending increase is simply a `LeaseRentMessage` whose `StartDate` is in the future
or whose charges haven't hit `FirstChargeDate` yet); what was billed is the set of posted `Charge`
transactions. "What was actually billed in month M" =

```
for lease in GET /v1/leases?propertyids={...}&leasestatuses=Active,Past   # Past: move-outs still billed in M
    GET /v1/leases/{lease.Id}/transactions
        ?transactiondatefrom=M-01&transactiondateto=M-end&transactiontypes=Charge
    billed[lease] = Σ Journal.Lines.Amount where GLAccount.Id ∈ RENT_INCOME_IDS
```

Two corrections/cautions to the skill's framing:
- Restrict by **GL account**, not by memo text: "PostedRent" in the CSV can mix rent with other
  charges; `Journal.Lines[].GLAccount` separates rent from late fees/utilities structurally.
  (This also fixes the voucher split-line case — "Rent" + "Rent - Housing" are just two charge
  lines on rent-income accounts.)
- `PostDaysInAdvance` (spec: "Number of days ahead of the due date the charge will post on the
  lease ledger") means the ledger posting date can precede the due date; the spec does not state
  which date `LeaseTransactionMessage.Date` carries for advance-posted charges. If VSR uses
  advance posting, calibrate whether a charge due the 1st posted N days early lands in the prior
  month's window `[inference — spec silent]`. Filtering by due date via the rent schedule's
  `DueOnDayOfTheMonth` is the safe cross-check.

---

## 6. Proration detection

The skill's memo regex ("prorat", "Rent X days", from/til/through/until) is fragile: it depends on
staff typing conventions, breaks on typos or a memo like "Rent" on a manually-entered partial
charge, and can't tell a proration from a concession.

**A structured signal exists.** Verified fields:

- `LeaseRentMessage.StartDate`/`EndDate` + `Charges[].Amount` — the scheduled full-cycle rent in
  force on any date, and the **rent-change history** (a new schedule = a rent increase, no
  last-month CSV needed).
- `LeaseMessage.LeaseFromDate`, `LeaseToDate`, `MoveOutData[]` (and
  `GET /v1/leases/{id}/moveouts`) — actual occupancy boundaries.
- The posted charge itself: amount + GL account + date.

Deterministic classifier, replacing memo-first logic:

```
scheduled = rent schedule TotalAmount in force for month M
posted    = Σ rent-income Charge lines in M                (§5)
if posted == scheduled                         → normal month
elif a different schedule covers M or M+1      → rent change (increase/decrease), not proration
elif lease starts in M:
    expect ≈ scheduled × (days from LeaseFromDate to period end) / days_in_period
                                               → move-in proration if within $1
elif lease ends / MoveOutData in M:
    expect ≈ scheduled × occupied_days / days_in_period
                                               → move-out proration if within $1
else                                           → UNEXPLAINED — flag for human review
```

Keep the memo regex only as (a) a tie-breaker when the arithmetic matches nothing, and (b) the
display text. Hardening if memos stay in play: case-insensitive, also match `pro-rat`, `pr rated`,
`\d+\s*days`, date-range patterns `\d{1,2}/\d{1,2}\s*(-|to|til|through|until)`, and never classify
on memo alone when the amount equals the full scheduled rent. The crucial upgrade either way: an
**UNEXPLAINED bucket that blocks silent classification** — today every anomaly is forced into
"proration" or "increase."

---

## 7. Per-property P&L via `/v1/glaccounts/balances`

`GET /v1/glaccounts/balances?accountingbasis=Cash&entitytype=Rental&entityid={propertyId}&asofdate=…`
returns, per GL account, `TotalBalance` and `AccountingEntityBalances[]` (subtotal per entity;
`aggregatebalancesbyunitid=true` splits by unit). `asofdate` is spec-verbatim inception-to-date:
*"This will include all transactions in your account until this specified date"* — **there is no
start-date parameter.**

**Getting a period figure — two ways, both verified:**
1. **Two balance calls**: `period = balances(asofdate=Mend) − balances(asofdate=M1 − 1 day)` per
   account. Simple, but two snapshots that must be internally consistent (run back-to-back).
2. **One `/v1/generalledger` call** (usually better):
   `GET /v1/generalledger?accountingbasis=Cash&glaccountids={all}&startdate={M1}&enddate={Mend}&entitytype=Rental&entityid={propertyId}`
   returns per account `BeginningBalance` + `TotalAmount` (the period movement) + dated
   `Entries[]` — beginning balance, period P&L, *and* the transaction detail in one response.
   Requires enumerating `glaccountids` first (required param) and chunking long id lists.

**What it gives**: the entire numeric skeleton of the report — beginning/ending cash, rent income,
fee expense, each expense category, draw-account movement, per property, on a pinned cash basis.

**What it misses** (still need the transaction-level endpoints):
- Tenant-facing narrative: who paid, when, payment method, memos, check numbers → lease
  transactions / GL transactions.
- Draw batch grouping and payee names → §2 query (`/v1/generalledger/transactions` +
  `PaymentDetail`).
- Vendor names and invoice references on expenses → `/v1/bills`.
- Delinquency aging → `/v1/leases/outstandingbalances`.
- Reconciliation status (uncleared items) → `/v1/bankaccounts/{id}/transactions`.
- Sign conventions are unstated; natural-balance presentation is `[conceptual — not in spec]` —
  calibrate once.

**`entitytype=RentalOwner`**: valid on `/balances`, `/generalledger`, and (as
`selectionentitytype`) `/generalledger/transactions`. It aggregates across all properties owned —
one call for the owner-level portfolio totals bar, and the correct scope when properties changed
hands mid-year. But the report's property cards need `entitytype=Rental` per property (or one
owner-scoped `/generalledger` call plus grouping of `Entries[].AccountingEntity`). How
RentalOwner-scoping attributes shared/company lines is unstated — verify totals(owner) =
Σ totals(properties) on a known month before relying on it.

---

## 8. Recommended target design

**Hybrid, API-first for numbers, CSV retained only as a cross-check during transition.**

Move to API (high value, fully supported):
- All balances and P&L figures (§7) — kills the biggest CSV risks (optional expenses file, plug
  holdback, stale exports, month-boundary drift).
- Draw details (§2) — adds payment method + cleared status the CSV lacks.
- Rent roll / lease / tenant / due-day data (`/v1/leases`) — `PaymentDueDay` replaces memo-derived
  due dates.
- Delinquency (`/v1/leases/outstandingbalances`) — adds eviction flags.
- Bills (`/v1/bills`) — adds vendor names, reference numbers, attachments.

Keep manual/CSV (for now):
- **Kent's per-property notes** — irreplaceable human context; keep the prompt step.
- **One month of parallel run per owner**: generate from both sources, diff every number, retire
  the CSVs only after two clean months. The CSVs also remain the fallback if the API key loses a
  permission area (403s look like missing data — see 07-gotchas).
- The report's HTML layer — unchanged by design (the skill already separates ingestion from
  rendering).

One-time setup (cache these):
```
GET /v1/glaccounts                      → chart of accounts; pin: bank accounts (IsBankAccount),
                                          rent income ids, mgmt-fee expense id, owner-draw equity id,
                                          security-deposit liability id, expense account set
GET /v1/administration/account          → DefaultAccountingBasis (report pins Cash explicitly regardless)
```

Monthly sequence, one owner O, month M (M1/Mend = first/last day):
```
 1. GET /v1/rentals/owners/{O}                                   → name, PropertyIds
 2. GET /v1/rentals?rentalownerids={O}                           → names, addresses, OperatingBankAccountId, Reserve
 3. per property P: GET /v1/generalledger?accountingbasis=Cash&glaccountids={all}
        &startdate=M1&enddate=Mend&entitytype=Rental&entityid=P
        → beginning cash, rent collected, fees, expenses, draws movement, ending cash
 4. GET /v1/leases?propertyids={...}&leasestatuses=Active,Past   → tenants, lease dates, PaymentDueDay,
        AccountDetails.{Rent,SecurityDeposit}, MoveOutData
 5. per lease: GET /v1/leases/{id}/rent                          → schedules (proration/increase classifier, §6)
 6. per lease: GET /v1/leases/{id}/transactions?transactiondatefrom=M1&transactiondateto=Mend
        → charges (billed rent by GL line), payments (dates, methods), reversals
 7. GET /v1/generalledger/transactions?glaccountids={draw equity id}&startdate=M1&enddate=Mend
        &selectionentitytype=RentalOwner&selectionentityid={O}   → draw batches (group by Id), payee, per-property lines
 8. GET /v1/bills?entitytype=Rental&entityid=P&paidstatus=Paid&frompaiddate=M1&topaiddate=Mend
        → expense detail with vendors
 9. GET /v1/leases/outstandingbalances?entitytype=RentalOwner&entityid={O}  → aging buckets
10. GET /v1/bankaccounts/{opBank}/transactions?startdate=M1&enddate=Mend
        &selectionentitytype=RentalOwner&selectionentityid={O}   → ReconciliationStatus on draws/receipts
11. Tie-out: for each P assert  B + collections − fees − expenses − draws == E ; render only if green
        (or render with an explicit discrepancy banner for Kent).
```
~10 + 2·(leases) calls per owner-month; trivially within limits at VSR scale. Pin
`accountingbasis=Cash` on every call; pagination `limit=1000`; parse enums non-exhaustively
(2025 SDK already added a 24th `TransactionType`).

---

## 9. Correctness risks in the current implementation, ranked

1. **Holdback is a plug that absorbs every upstream error** (§4). NSF after export, missing
   expense rows, deposits, owner contributions, mistyped draws — all silently become "holdback,"
   i.e., money the owner is told is being held for them. Highest severity: plausible-looking wrong
   dollar figure, no internal check can catch it. *Fix: cash-balance-anchored computation + tie-out.*
2. **Expenses CSV is optional; absence reads as $0 expenses.** Real expenses then inflate holdback
   and overstate what the owner thinks is coming (compounds #1). *Fix: `/v1/bills` + GL expense
   activity are always available; absence becomes impossible.*
3. **Reversed payments (NSF).** The skill sums `TotalPaid` per the current CSV; a reversal posted
   after export — or a `ReversePayment` row the aggregation ignores — overstates collections and
   holdback. The tenant-statement CSV shows reversals only if re-exported. *Fix: net
   `Payment − ReversePayment (+ UnreversedPayment)` from lease transactions; note
   `/reversepayments` requires the payment to have been deposited, so timing skew is structural.*
4. **Security deposits counted as income.** A move-in month's `Total Paid` includes the deposit;
   nothing in the CSV chain excludes it, so it flows into collections, the 10%-fee sanity picture,
   and holdback. *Fix: GL discipline — count only rent/income GL lines; deposits sit on a
   liability account.*
5. **Proration misdetection via memo regex** (§6). A typo'd memo or a plain "Rent" memo on a
   manual partial charge misclassifies; the increase-vs-proration test depends on exactly one
   prior-month CSV existing and being the right month. There is no "unexplained" bucket — every
   anomaly is forced into a narrative. *Fix: rent-schedule + lease-dates arithmetic, memo as
   fallback, UNEXPLAINED blocks the render.*
6. **Cash/accrual and timing ambiguity in the CSVs.** "PostedRent" (accrual-ish billing) sits next
   to "TotalPaid" (cash) with export-time cutoffs; a payment on the 31st deposited the 1st, or an
   advance-posted charge, lands differently across files exported minutes apart. The API pins
   `accountingbasis` per call and one canonical `Date`. *Residual API risk:
   `PostDaysInAdvance` date semantics — calibrate (§5).*
7. **Uncleared draws/payments are invisible.** CSVs carry no reconciliation state; a draw recorded
   but not cleared shows as paid. `BankAccountTransactionMessage.ReconciliationStatus` exposes it.
8. **Multiple draws / batch grouping fragility.** Grouping by CSV `id` is right, but per-property
   name matching (`buildingName` string) can double-count or orphan draws when names collide
   ("Castle Ct 102" vs "Castle Ct 102 - rear"). *Fix: numeric `PropertyId` from
   `Journal.Lines[].AccountingEntity`.*
9. **Name-based joins across 10 CSVs generally** — same failure class as #8 for fees, expenses,
   YTD; the API joins on ids everywhere.
10. **Due-day inference from statement memos** ("day of first rent charge row") breaks on advance
    posting, split voucher lines, and mid-month corrections. `LeaseMessage.PaymentDueDay` is the
    field.
11. **YTD figure provenance** — `cdl ytd paid.csv` is trusted blind; under the API it becomes a
    checkable balance delta (§1) and should be cross-footed against the sum of monthly reports.

---

## Prioritized findings

| # | Finding | Action |
|---|---|---|
| 1 | Holdback-as-plug is the report's core accounting weakness; the API's per-property cash-basis balances turn it into a checksum | Adopt §4 computation + §8 step 11 tie-out before anything else |
| 2 | Owner draws: no API resource exists, but `/v1/generalledger/transactions` on the draw equity account reproduces the CSV exactly (batch id, per-property lines, payee) and adds method + cleared status | Implement §2 query; calibrate draw GL account + sign convention on one known month |
| 3 | Management fees have zero API surface; GL-account activity is the only source and carries a miscoding risk | Implement §3 with the 10%-of-collections sanity flag |
| 4 | `PostedRent` rule is confirmed correct, but should be GL-account-scoped, not memo-scoped; proration detection should move from memo regex to rent-schedule/lease-date arithmetic with an UNEXPLAINED bucket | Implement §5–§6 classifier |
| 5 | The full report is producible from ~10+2n API calls per owner-month; CSVs should survive only as a parallel-run cross-check and Kent's notes stay manual | Execute §8 migration with a two-month diff gate |
| 6 | `RentalMessage.Reserve` is a static distributable-cash floor, not the holdback; report both (funds held vs. target reserve) rather than conflating | Add both lines to the card layout |
| 7 | Hygiene for the implementation: pin `accountingbasis=Cash` everywhere, enumerate `glaccountids` up front (required params), parse `TransactionType` non-exhaustively, join on ids not names | Bake into the API client |


---

## Additional findings (second reader)

**The collection-rate metric mixes accounting bases.** "Rent Received" is cash;
"Net Posted Rent" is what was billed. The ratio exceeds 100% whenever a tenant
pays down a prior-month balance and falls below it whenever a payment lands
after month-end — neither is a collection failure, but both read as one on the
owner's summary card. Either compute collections against charges billed *in
that period only*, or rename the metric to what it actually measures.

**"Payment Date = the first payment in the month" discards information.** A
tenant who pays in two installments shows only the first date; a tenant whose
first row is a reversal shows a date for a payment that did not happen. Show the
last payment date, or the count, or the full set — and net reversals first
(risk #3 above).

**Worth preserving in any migration.** Three things the current module gets
right and that a rewrite should not lose: using `PostedRent` rather than
`RecurringRent` as truth for the month (and the stated reasoning for it);
grouping draws by journal id to reconstruct EFT batches, which matches how
Buildium actually batches them; and the deliberate separation of data ingestion
from HTML rendering, which is what makes the API migration a data-layer swap
rather than a rewrite.
