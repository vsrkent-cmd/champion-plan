# Gotchas — the things that will bite you

Every entry here is verified against
`reference/openapi/buildium-openapi-v1.json` or the 2025 SDK unless tagged
otherwise. Ordered by how much damage each one does.

---

## Financial records are append-only

There is no DELETE for anything financial. The API has exactly **12 DELETE
endpoints**, all for attachments and minor records: files on checks/bills/task
history, unit and property images, a unit listing, appliances, board members, a
move-out, meter-reading summaries. Journal entries, bills, payments, deposits,
checks, charges, credits, refunds, and reconciliations **cannot be deleted**.

Worse, many of them can't be edited either — credits, refunds, payment
reversals, bill payments, vendor credits/refunds and *every* recurring schedule
are create-and-read-only through the API.

**Consequence:** a bug that posts wrong transactions cannot be cleaned up by
your code. You are looking at correcting entries, or a human in the UI. Validate
before you post, not after.

## A retried POST creates a second transaction

There is no idempotency key anywhere in the API. If a write times out you do not
know whether it landed, and retrying blind is how you get duplicate rent
charges — which, per the above, you then cannot delete.

**Fix:** on ambiguous failure, re-read the collection and look for the record
(entity + date + amount) before re-posting. Carry your own dedupe key in `Memo`.

## 403 is a permissions problem, not a missing record

`401` means the client id/secret pair is wrong, deleted, or Open API is off for
the account. `403` means the credentials are fine but the **key lacks the
permission area** for that endpoint. Both look like "it doesn't work."
[reference/permissions.md](reference/permissions.md) maps all 410 operations to
their area.

Note while scoping keys: Buildium's own spec labels these areas inconsistently —
`Accounting > Bank Account`, `Accounting > Bank Accounts`,
`Accounting > BankAccount`, `Accounting > BankAccounts` and
`Accounting > Banking` all appear as distinct strings across 48 "areas" that
certainly do not correspond to 48 checkboxes in the UI. Match by intent, and
confirm empirically that a narrowly-scoped key can reach everything you need.

## Journal entries: you write debit/credit flags, you read signed amounts

Writing, spec-verbatim: *"At least two lines are required. The total amount of
the debit PostingType lines must equal the total of the credit PostingType
lines."* Each line is `{GLAccountId, PostingType: "Debit"|"Credit", Amount}`
with a **positive** amount.

Reading, the same entry comes back as journal lines with a **signed `Amount` and
no posting type at all.** The spec never states the sign convention.

**Consequence:** your write model and your read model of the same transaction
are different shapes. The mapping layer between them is the highest-risk code in
a Buildium integration — test it against real posted entries, both directions.

## A journal entry cannot span two properties

`GeneralJournalEntryPostMessage` carries **one** `AccountingEntity` for the whole
entry (plus an optional `UnitId`); the lines carry only GL account, posting type
and amount. Checks, deposits, and bills are the opposite — they carry an
accounting entity *per line*, which is how one check gets split across
properties.

So inter-property movement is not a journal entry. Use a bank transfer, or a
check/bill with per-line entities, or post two entries.

## "Give me the whole ledger" is not a request you can make

`/v1/generalledger` requires `accountingbasis` **and** `glaccountids` **and**
`startdate` **and** `enddate`. `/v1/generalledger/transactions` requires
`glaccountids` and a date window. `/v1/glaccounts/balances` requires
`accountingbasis` and `asofdate`.

**Fix:** enumerate the chart of accounts first (`GET /v1/glaccounts`), then
chunk both the account-id list and the date range. Watch query-string length
when you pass hundreds of ids.

## Cash vs accrual changes the numbers, not the presentation

`accountingbasis` (`Accrual` | `Cash`) is a **required** parameter on the ledger
and balances endpoints, and it selects which journal lines are counted. A report
that mixes bases will not tie out and the discrepancy will look like a data bug.
Pin the basis explicitly, everywhere, and record which basis a stored figure was
computed under. The account's default is readable at
`GET /v1/administration/account` → `AccountingSettings.DefaultAccountingBasis`.

## There is one date, and lock periods key off it

No posting-date/transaction-date split exists anywhere in the GL API. The single
`Date` drives filters, basis calculations, and lock-period enforcement.

Lock periods are **readable but not writable** (`GET
/v1/administration/accountinglockperiod` only) — global setting, per-property
overrides, and a `FinancialAdministratorUserIds` exemption list. Pre-validate
dates client-side; the failure mode otherwise is an opaque `422`.

The upside: a lock period is the one server-side guard your code cannot
override. Use it to protect closed months from your own backfills.

## Owner draws and contributions can't be created through the API

`OwnerContribution` exists only as a **read-only** `TransactionType` value.
There is no endpoint to create an owner contribution, draw, or distribution —
the rental-owner resource has GET/POST/PUT for the owner record and notes, and
nothing financial.

**Workaround:** record the money movement as what it physically is — a check to
the owner (`POST /v1/bankaccounts/{id}/checks`, payee type `RentalOwner`), a
bank withdrawal, or a journal entry to the owner-draw GL account.

## Checks can only be written to vendors and rental owners

`BankAccountCheckPayeeSaveMessage.Type` is `['Vendor', 'RentalOwner']` — that's
it. The read side (`PayeeMessage.Type`) has six values (`Tenant`,
`AssociationTenant`, `AssociationOwner`, `RentalOwner`, `Vendor`, `Staff`), so
you can *see* checks to payees you cannot *write*. Tenant refunds go through the
refund endpoints instead.

## Payments allocate across GL accounts, not across charges

Lease and ownership-account payment `Lines` are `{Amount, GLAccountId,
ReferenceNumber}`. There is **no charge id** in the payload. You are splitting a
payment across income accounts, not applying it to specific invoices.

`POST .../autoallocatedpayments` takes a single `TotalAmount` and splits it
using the account's payment-allocation settings, which the API does not expose.
If you need deterministic control of the split, use the explicit `/payments`
endpoint.

## Reconciliation: finalize is a one-way door

`POST .../reconciliations/{id}/finalizerequest` takes no body, returns `204`,
and there is no un-finalize, reopen, or delete endpoint. Get the balances right
first.

Also: reconciliations **can only be created for bank accounts that are not
linked externally** (spec-verbatim). Accounts on a bank feed are not
reconcilable through the API at all.

## `reversepayments` only works on a deposited payment

Spec-verbatim: *"this action can only be taken on a payment that has been
deposited."* NSF handling therefore has an ordering dependency — the payment
must have made it into a deposit first.

And ownership accounts have **no** `reversepayments` endpoint at all; HOA
payment reversal is UI-only.

## PUT is a full replacement

Buildium's PUTs replace the resource. A field you omit is cleared, not left
alone. Always read-modify-write. `PATCH` exists on only four paths in the entire
API (`/v1/bills/{billId}` and the three partial-payment-settings endpoints).

## Fields that lie about being writable

- `IsCashAsset` — settable on GL account POST/PUT, **never returned** by any
  read model. You cannot round-trip it.
- `IsActive` (GL accounts and bank accounts) — read-only. There is no way to
  deactivate either through the API, and no `isactive` filter on
  `GET /v1/glaccounts`, so filter client-side.
- `Type` on a GL account — read-only, derived from the writable `SubType`.
  Changing `SubType` on a PUT silently recategorizes historical activity between
  financial-statement sections.
- `ExcludeFromCashBalances`, `IsDefaultGLAccount`, `IsBankAccount`,
  `SubAccounts` — read-only.
- `ApprovalStatus` on bills — read-only via API.
- `BackdateCharges` on a rent schedule — accepts `true` and immediately posts
  historical charges, then always reads back `false`.

## Request and response use different field names for the same money

Quick deposits and withdrawals take `Amount` on the way in and return
`TotalAmount` on the way out. Don't write a round-trip test that assumes
symmetry.

## Spelling is part of the contract

Reproduce these exactly; they are what the API sends and accepts:

- `ResidentEFTConvienceFeeAmount` — "Convience", on `ElectronicPaymentsMessage`.
  Present in both the 2024 and 2025 specs.
- Enum values `InActive` (not `Inactive`) and `UnReconciled` (not
  `Unreconciled`).

Reconciliation fields, contrary to folklore, are spelled correctly:
`TotalChecksAndWithdrawals` and `TotalDepositsAndAdditions`.

## One endpoint's declared response type is simply wrong

`GET /v1/bankaccounts/{bankAccountId}/transfers/{transferId}` declares its `200`
response as `BankAccountMessage` — a bank account, not a transfer. The bug is
still there in the 2025 SDK, so **every generated client mis-types this
response.** Don't trust the type; inspect the payload.

## The enum you're switching on will grow

The 2025 SDK adds `TransactionType: ReversedEftRefund` — a 24th value absent
from the 2024 spec — and an `Application` object on GL transactions. Buildium
evolves `/v1` in place, additively, with no version bump.

**Fix:** parse enums non-exhaustively. An unknown transaction type must degrade
gracefully, never throw.

## Endpoints appear without announcement

Five endpoints exist in the 2025 SDK and not in this spec:
`GET /v1/leases/rent`, `/v1/leases/recurringtransactions`,
`/v1/leases/renewalhistory`,
`/v1/associations/ownershipaccounts/recurringtransactions`, and
`/v1/applications/outstandingbalances`. Treat the vendored spec as a floor on
what exists, not a ceiling.

## Absence of evidence isn't evidence, in this spec

The `info.description` embedded in the vendored spec is a **truncated** copy of
Buildium's published guide: it cuts off mid-sentence in "How to Make a Request"
and splices in changelog text, and operation descriptions link to sections
(`#section/API-Overview/Bulk-Request-Options`) that aren't in it. Rate limits,
`429`, and webhooks appear nowhere in the file.

So "it's not in the spec" means "not in this file" — not "Buildium doesn't do
it." Rate limiting is real (`429`, ~10 concurrent requests, retry after ~200 ms)
despite `429` being declared on zero of the 410 operations `[web-sourced]`.

## No webhooks in the API contract

There is no webhook, subscription, or event endpoint among the 261 paths.
Buildium is reported to offer webhooks configured in the UI (Settings →
Developer Tools), unordered and occasionally duplicated `[web-sourced — not in
the spec, not manageable through the API, confirm against the live developer
portal before relying on it]`. What the API itself supports for
change detection is polling `lastupdatedfrom`/`lastupdatedto` — available on
just **19** collection endpoints, plus `updateddatetimefrom` on 13 notes
endpoints. Bank transactions, bills, lease transactions, deposits and checks
have no incremental filter at all; re-pull a moving window for those.

Deletions are invisible to any of it. Reconcile ids on a full periodic pull if
you need to notice a record disappearing.
