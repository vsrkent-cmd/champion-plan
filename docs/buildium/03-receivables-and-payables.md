<!--
Researched and verified against reference/openapi/buildium-openapi-v1.json
(Buildium OpenAPI 3.0, 261 paths / 410 operations / 436 schemas, 2024-12
snapshot), cross-checked against the 2025-07 Stainless-generated SDK.
Claims are tagged where they come from somewhere other than the spec.
-->

# Buildium API — Receivables & Payables (AR/AP) Reference

Source of truth: Buildium OpenAPI 3.0 spec (2024-12, 261 paths), cross-checked against the 2025-07 `wpm` SDK. All enum values are verbatim from the spec. `*` = required field. Everything here is spec-derived unless flagged `[conceptual — not in spec]`.

---

## 1. Lease transaction model (the resident ledger)

### Endpoints
| Method | Path | Returns |
|---|---|---|
| GET | `/v1/leases/{leaseId}/transactions` | `LeaseTransactionMessage[]` |
| GET | `/v1/leases/{leaseId}/transactions/{transactionId}` | `LeaseTransactionMessage` |

Permission: `Rentals > Lease transactions - View`.

GET-list query params (all optional): `transactiondatefrom` (date), `transactiondateto` (date), `transactiontypes` (array), `orderby`, `offset` (default 0), `limit` (1–1000, default 50). Note the spec's filter descriptions say "start date"/"end date" — they filter on the transaction `Date`.

### `TransactionType` enum — every value, verbatim
```
Bill, Check, Charge, Payment, Credit, Refund, ApplyDeposit,
ElectronicFundsTransfer, Other, Deposit, GeneralJournalEntry,
OwnerContribution, ReversePayment, ReverseElectronicFundsTransfer,
VendorCredit, RentalApplicationFeePayment, ReverseRentalApplicationFeePayment,
ReverseOwnerContribution, VendorRefund, UnreversedPayment,
UnreversedElectronicFundsTransfer, UnreversedOwnerContribution,
UnreversedRentalApplicationFeePayment
```
The same 23-value enum is used for lease transactions, ownership-account transactions, vendor transactions, and recurring transactions. The `Unreversed*` values show that reversals can themselves be undone ("unreversed") in Buildium — but **no API endpoint exists to unreverse**; those values only appear when reading a ledger where it was done in the UI.

### `LeaseTransactionMessage` fields
- `Id` (int32) — transaction unique identifier
- `Date` (date)
- `TransactionType` (string) + `TransactionTypeEnum` (enum above) — the message carries both a free string and the typed enum
- `TotalAmount` (double) — "Sum of all `Journal.Lines.Amount` entries in the transaction"
- `CheckNumber` (string, if applicable)
- `LeaseId` (int32, nullable)
- `PayeeTenantId` (int32)
- `PaymentMethod` (string)
- `Journal` (`JournalMessage`) — "describes how the transaction should be recorded for accounting purposes"

### `JournalMessage` / `JournalLineMessage` — the GL mapping
- `Journal.Memo`
- `Journal.Lines[]`:
  - `GLAccount` (full `GLAccountMessage`: `Id`, `AccountNumber`, `Name`, `Type` enum `['Asset','Liability','Equity','Income','Expense']`, `SubType` enum `['CurrentAsset','FixedAsset','CurrentLiability','LongTermLiability','Equity','Income','NonOperatingIncome','OperatingExpenses','NonOperatingExpenses']`, `IsBankAccount`, `IsContraAccount`, `CashFlowClassification` enum `['OperatingActivities','InvestingActivities','FinancingActivities']`, `ExcludeFromCashBalances`, `SubAccounts`, `ParentGLAccountId`, `IsActive`, `IsDefaultGLAccount`, `DefaultAccountName`)
  - `Amount` (double)
  - `IsCashPosting` (bool) — marks the cash side of the double entry (e.g. the Undeposited Funds debit on a payment)
  - `ReferenceNumber`, `Memo`
  - `PropertyId`, `UnitId` — every journal line is stamped with the accounting entity, which is how the same GL account rolls up per-property

How a lease transaction hits the GL: every write to a lease ledger (charge/payment/credit/etc.) is materialized as a journal with balanced lines. A Charge is AR-side: debit Accounts Receivable-equivalent tracking, credit the income/liability GL account on each line `[conceptual — not in spec: Buildium runs the resident ledger on an accrual-style AR model; the spec only exposes the resulting journal]`. A Payment posts a cash line (`IsCashPosting: true`) to **Undeposited Funds** (or the bank if deposited directly) and relieves the charge lines. These lease journals appear in the account-wide GL via `GET /v1/generalledger/transactions`.

---

## 2. Lease money-write endpoints

There is **no DELETE** on any lease transaction endpoint. Anything posted stays; correction is by PUT (where offered), a reversing credit, or in the UI.

### 2.1 Charges
| Method | Path | Body | Returns |
|---|---|---|---|
| GET | `/v1/leases/{leaseId}/charges` | — | `LeaseChargeMessage[]` |
| POST | `/v1/leases/{leaseId}/charges` | `LeaseChargePostMessage` | **`LeaseTransactionMessage[]` (an array)** |
| GET | `/v1/leases/{leaseId}/charges/{chargeId}` | — | `LeaseChargeMessage` |
| PUT | `/v1/leases/{leaseId}/charges/{chargeId}` | `LeaseChargePutMessage` | `LeaseTransactionMessage` (single) |

GET-list extra filter: `billids` (array of int32) — "Filters results to any charge that has been associated to the indicated bill ids."

`LeaseChargePostMessage` — no field is schema-marked required (trap: server still rejects missing `Date`/`Lines`; the OA sibling schema marks them required):
- `Date` (YYYY-MM-DD)
- `Memo` (≤65 chars)
- `BillId` — links the charge to an AP bill; "the property of the lease the charge is being created in must be in at least one line item of the bill." Requires additional permission `Accounting > Bills - View Edit`. This is the pass-through-billing hook (bill a vendor cost straight onto the resident's ledger).
- `Lines[]` (`LeaseChargeLineSaveMessage`, ≥1): `Amount*`, `GLAccountId*`, `ReferenceNumber` (≤30)

`LeaseChargePutMessage` (`Date*`, `Lines*`, `Memo`): "All existing line items will be deleted and replaced with the line items in this request." `BillId` is **not** editable on PUT — a bill link cannot be changed after creation.

`LeaseChargeMessage` (read): `Id`, `Date`, `TotalAmount` (sum of lines), `Memo`, `BillId`, `Lines[]{Amount, GLAccountId}`.

### 2.2 Payments (explicit allocation)
| Method | Path | Body | Returns |
|---|---|---|---|
| POST | `/v1/leases/{leaseId}/payments` | `LeaseLedgerPaymentPostMessage` | `LeaseTransactionMessage` |
| PUT | `/v1/leases/{leaseId}/payments/{paymentId}` | `LeaseLedgerPaymentPutMessage` | `LeaseTransactionMessage` |

There is **no GET /payments list**; read payments through `/transactions?transactiontypes=Payment`.

`LeaseLedgerPaymentPostMessage` (required: `Date`, `Lines`, `PaymentMethod`, `SendEmailReceipt`):
- `Date*` (YYYY-MM-DD)
- `PaymentMethod*` enum (POST): `['Check','Cash','MoneyOrder','CashierCheck','DirectDeposit','CreditCard','ElectronicPayment']`
- `PayeeUserId` (optional — the paying tenant's user id)
- `Memo` (≤65), `ReferenceNumber` (≤30)
- `SendEmailReceipt*` (bool) — "If the payee does not have an email address set, no email will be sent."
- `Lines[]*`: `Amount*`, `GLAccountId*`

**Allocation model:** a payment's `Lines` allocate money to **GL accounts**, not to individual charge IDs. There is no `AccountingEntity` or charge reference on lease-payment lines (that pattern exists only on bill/vendor lines). Matching a payment line to a specific charge is done by Buildium implicitly through the GL account; you cannot pin a payment to one particular charge among several on the same GL account via the API `[conceptual — not in spec]`.

`LeaseLedgerPaymentPutMessage` (required `Date`, `Lines`, `PaymentMethod`; no `SendEmailReceipt`): PUT's `PaymentMethod` enum is **wider** — adds `'BuildiumEFT','BuildiumCC','RetailCash'` (payments created by Buildium's own ePay rails, which you can re-allocate but not re-date). Operation description (verbatim): "Each line item must have a unique general ledger account identifier. PaymentMethod, Date, Memo, and the total Amount cannot be changed for payments with a PaymentMethod of `BuildiumEFT`, `BuildiumCC` or `RetailCash`." I.e. for ePay-originated money you may only re-split lines that sum to the same total.

### 2.3 Auto-allocated payments
`POST /v1/leases/{leaseId}/autoallocatedpayments` — body `LeaseAutoAllocatedPaymentPostMessage`, returns `LeaseTransactionMessage`.

Required: `Date`, `PaymentMethod` (same 7-value POST enum), `SendEmailReceipt`, **`TotalAmount`** (double). Optional: `PayeeUserId`, `Memo` ≤65, `ReferenceNumber` ≤30. No `Lines`.

Difference vs explicit payment (spec verbatim): "the recorded payment will be automatically allocated to the general ledger accounts based on the payment allocation settings. These settings can be found under the Settings > Application Settings > Residents page in your account. If you'd like to specify the GL accounts the payment should apply to, please use the Create a payment endpoint."

So: explicit `POST /payments` = you decide the per-GL split; `POST /autoallocatedpayments` = you send one `TotalAmount` and Buildium splits it using the account-level payment-allocation priority order. The actual order (e.g., oldest charges first, GL account priority list configured per account) lives in account settings and is **not readable via the API** `[conceptual — not in spec: Buildium's UI default allocates to the oldest outstanding charges first, in the GL-account priority sequence configured in Resident payment allocation settings]`. Overpayment remainder behavior (prepayment credit) is likewise settings-driven and not surfaced in the spec.

### 2.4 Credits
`POST /v1/leases/{leaseId}/credits` — body `LeaseLedgerCreditPostMessage`, returns `LeaseTransactionMessage`. No GET/PUT/DELETE for credits (read via `/transactions`; not editable through the API).

Required: `CreditType`, `Date`, `Lines`. Fields:
- `CreditType*` enum `['WaiveUnpaid','Exchange','PreviouslyDeposited']` — spec verbatim:
  - `WaiveUnpaid` — "reversing one or more charges without losing record of what has changed"
  - `Exchange` — "1) Reimburse a resident for a out-of-pocket expense, 2) Compensate for a service, 3) Write-off a resident balance considered uncollectable"
  - `PreviouslyDeposited` — "issuing a credit against payments that have already been deposited"
- `OffsettingGLAccountId` — **required when `CreditType` is `Exchange` or `PreviouslyDeposited`**; must be an **expense** GL account for `Exchange`, an **equity** GL account for `PreviouslyDeposited`
- `Lines[]*`: `Amount*`, `GlAccountId*` (note lowercase `l` — "The account must be a liability or income type")
- `Memo` ≤65

### 2.5 Refunds
| Method | Path | Body | Returns |
|---|---|---|---|
| POST | `/v1/leases/{leaseId}/refunds` | `LeaseLedgerRefundPostMessage` | `LeaseLedgerRefundMessage` |
| GET | `/v1/leases/{leaseId}/refunds/{refundId}` | — | `LeaseLedgerRefundMessage` |

Permission is **`Accounting > Bank Accounts - View Edit`** (not lease transactions) — a refund is a bank-side disbursement.

POST required: `Date`, `PayeeUserIds` (array — multiple payees on one refund check), `BankAccountId`, `Address` (`SaveAddressMessage`, printed on the check), `Lines[]{Amount*, GLAccountId*}`. Optional: `Memo` ≤65, `CheckNumber` ≤30.
Read message adds `Payees[]` (`PayeeMessage`: `Id`, `Name`, `Type` enum `['Tenant','AssociationTenant','AssociationOwner','RentalOwner','Vendor','Staff']`, `Href`), `TotalAmount`. No PUT — a refund cannot be edited via the API.

### 2.6 Applied deposits (deposit withholding)
| Method | Path | Body | Returns |
|---|---|---|---|
| POST | `/v1/leases/{leaseId}/applieddeposits` | `LeaseLedgerDepositWithholdingPostMessage` | `LeaseTransactionMessage` |
| PUT | `/v1/leases/{leaseId}/applieddeposits/{depositId}` | `LeaseLedgerDepositWithholdingPutMessage` | `LeaseTransactionMessage` |

Operation summary: "Withholds a resident deposit by reallocating the funds from a liability account to an income account to cover an expense(s)." Produces an `ApplyDeposit` transaction. No GET (read via `/transactions`).

POST/PUT (identical shape), required `EntryDate`, `DepositLiabilityGLAccountId`:
- `EntryDate*` — note this endpoint alone calls its date `EntryDate`, not `Date`
- `DepositLiabilityGLAccountId*` — "the liability general ledger account from which to withhold the funds. Note, the specified liability account must have a positive balance."
- `Lines[]` (optional!): `Amount*`, `GLAccountId*` — "Must be an Income account…The total amount of the line items can not exceed the balance of the liability account."
- `Memo` ≤65

GL effect: debit deposit liability (e.g. Security Deposits Held), credit the income accounts in `Lines` — no cash moves; it converts held-deposit liability into recognized income.

### 2.7 Reverse payments (NSF)
`POST /v1/leases/{leaseId}/reversepayments` — body `LeaseLedgerReversePaymentPostMessage`, returns `LeaseTransactionMessage`. Permissions: `Rentals > Lease transactions - View Edit` **and** `Accounting > Bank Accounts - View Edit`.

Spec verbatim: "Reverses a lease ledger payment. Note, this action can only be taken on a payment that has been deposited." An undeposited payment cannot be NSF'd through the API — delete/edit it instead.

Body:
- `EntryDate*`
- `PaymentTransactionId*` — "Transaction identifier of the payment to reverse. Note, this payment transaction must be deposited."
- `NSFCharge` (`LeaseLedgerReversePaymentNSFChargePostMessage`, optional): `GLAccountId*` ("Income general ledger income account to record the charge under"), `TotalAmount*` ("Total amount to charge the tenant") — posts a new NSF fee charge on the resident in the same call
- `BankFee` (`LeaseLedgerReversePaymentOtherBankChargePostMessage`, optional): `GLAccountId*` ("Expense general ledger account"), `TotalAmount*` — records the bank's own fee against the property, not the tenant

Ledger effect: creates a `ReversePayment` transaction that credits the bank account and restores the receivable; the original `Payment` remains on the ledger. Is it reversible? The transaction-type enum contains `UnreversedPayment`/`UnreversedElectronicFundsTransfer`, so Buildium supports un-reversing, but **no endpoint exists** — un-reversal is UI-only `[spec-inferred]`.

### 2.8 Recurring transactions
| Method | Path | Body → Returns |
|---|---|---|
| GET | `/v1/leases/{leaseId}/recurringtransactions` | → `RecurringTransactionMessage[]` (all types mixed) |
| POST | `/v1/leases/{leaseId}/recurringcharges` | `ChargeRecurringTransactionPostMessage` → `LeaseChargeRecurringTransactionMessage` |
| GET | `/v1/leases/{leaseId}/recurringcharges/{transactionId}` | → `LeaseChargeRecurringTransactionMessage` |
| POST | `/v1/leases/{leaseId}/recurringcredits` | `CreditRecurringTransactionPostMessage` → `LeaseRecurringCreditMessage` |
| GET | `/v1/leases/{leaseId}/recurringcredits/{transactionId}` | → `LeaseRecurringCreditMessage` |
| POST | `/v1/leases/{leaseId}/recurringpayments` | `PaymentRecurringTransactionPostMessage` → `LeaseRecurringPaymentMessage` |
| GET | `/v1/leases/{leaseId}/recurringpayments/{paymentId}` | → `LeaseRecurringPaymentMessage` |

**Trap: recurring schedules are create-and-read only — no PUT, no DELETE via API.** To change or cancel one you must use the UI.

Shared enums, verbatim:
- `Frequency`: `['Monthly','Weekly','Every2Weeks','Quarterly','Yearly','Every2Months','Daily','Every6Months','OneTime']`
- `Duration` (POST): `['UntilEndOfTerm','SpecificNumber']` — "if the `Frequency` field is set to `OneTime` this field should be set to `NULL` as any submitted value will be ignored." `NumberOfOccurrences` required when `Duration=SpecificNumber`, max 100.
- `Duration` (read messages — wider): `['Unspecified','UntilEndOfTerm','SpecificNumber','SpecificDate']` — `SpecificDate` schedules can exist (UI-created) but cannot be created via API.

Post-date behavior — `PostDaysInAdvance*` (required on all three POSTs): "Specifies the number of days ahead of the transaction date the charge will post on the lease ledger… if the `FirstOccurrenceDate` is set to 8/10/2022 and this value is set to 5 then the charge will added to the ledger on 8/5/2022, but will have transaction date of 8/10/2022. Note, the value must be between 0 to 45 or set to 60, 75 or 90." So ledger-visibility date and accounting transaction date deliberately differ.

Recurring charge POST (required `GLAccountId`, `Amount`, `FirstOccurrenceDate`, `PostDaysInAdvance`, `Frequency`): single GL account + amount, no lines. "The general ledger account can only be an income or liability account."

Recurring credit POST extras: `CreditType*` (same 3-value enum + `OffsettingGLAccountId` rules as one-time credits), `Lines[]{GLAccountId*, Amount*}`, and `PostingRuleGlAccountId` — a conditional-posting rule, verbatim: set to the **Rent Income** GL id → credit only records "when a payment was made and applied to the Rent Income general ledger account"; set to the **Accounts Receivable** GL id → only when a payment was applied to *any* GL account; `null` → always record.

Recurring payment POST (required `PaymentMethod`, `FirstOccurrenceDate`, `PostDaysInAdvance`, `Frequency`): `PayerUserId`, `Lines[]`, `Memo`. Read message shows `Payer`, `OccurrencesRemaining`, `NextOccurrenceDate`.

`RecurringTransactionMessage` (the mixed list) also exposes `RentId` (when the schedule is a rent charge), `OffsettingGLAccountId` (credits), `IsExpired`, `Amount` (total), `Lines`.

### 2.9 Rent schedules (`/rent`) — vs recurring charges
| Method | Path | Body → Returns |
|---|---|---|
| GET | `/v1/leases/{leaseId}/rent` | → `LeaseRentMessage[]` |
| POST | `/v1/leases/{leaseId}/rent` | `RentSchedulePostMessage` → `LeaseRentMessage` |
| GET | `/v1/leases/{leaseId}/rent/{rentId}` | → `LeaseRentMessage` |
| PUT | `/v1/leases/{leaseId}/rent/{rentId}` | `RentSchedulePutMessage` → `LeaseRentMessage` |

Spec: "The rent schedule provides details (dollar amount, day of the month, etc) of the recurring charges that are applied to the lease ledger each rent cycle. A lease may have more than one rent schedule associated with it if the rent terms change within the duration of the lease."

`RentSchedulePostMessage` (required `RentCycle`, `BackdateCharges`, `Charges`):
- `StartDate` — "If no rent schedules exist on a lease, this date must match the lease start date."
- `RentCycle*` enum `['Monthly','Weekly','Every2Weeks','Quarterly','Yearly','Every2Months','Daily','Every6Months']` — note **no `OneTime`** here (read message's `RentCycle` enum adds `None` and `OneTime`)
- `BackdateCharges*` (bool) — "Indicates if charges that should have posted prior to the date of Rent creation should be posted immediately with the appropriate dates." **Silently posts backdated ledger charges when true.** The read model warns: "This field will always return false, even if backdated charges exist."
- `Charges[]*` (`RentScheduleChargePostMessage`): `GlAccountId*`, `Amount*`, `NextDueDate*` ("also…the start date for calculating the `Cycle`"), `Memo`, `PostDaysInAdvance`

PUT is the same minus `StartDate`. No DELETE.

Differences from a plain recurring charge: (1) a rent schedule is a first-class entity with `StartDate`/`EndDate` and multiple charge lines that drive the lease's official rent amount (`Lease.CurrentRent`); (2) it's editable via PUT (recurring charges are not); (3) it supports `DueOnDayOfTheMonth` and backdating; (4) recurring charges created by a rent schedule surface in `/recurringtransactions` with a non-null `RentId`. `Duration` is implicit (until superseded/end of term) rather than `SpecificNumber`.

### 2.10 Outstanding balances
`GET /v1/leases/outstandingbalances` → `LeaseOutstandingBalanceMessage[]`. Permission `Rentals > Outstanding Balances - View`. "Leases with a zero or credit balance will not be returned."

Filters: `entitytype` `['Rental','RentalOwner']` + `entityid`; `leasestatuses` `['Active','Past','Future']`; `leaseids`; `pastdueemail` `['NoEmailAddress','Sent']`; `balanceduration` `['TotalBalance','Balance0to30Days','Balance31to60Days','Balance61to90Days','BalanceOver90Days']`; `evictionstatus` `['NotEvictionPending','EvictionPending']`; plus `orderby/offset/limit`.

Response per lease: `LeaseId`, `PropertyId`, `UnitId`, aging buckets `Balance0To30Days`/`31To60`/`61To90`/`Over90Days`, `TotalBalance`, `Balances[]{GlAccountId, TotalBalance}` (per-GL breakdown), `PastDueEmailSentDate` (date-time), `EvictionPendingDate`, `IsNoticeGiven`.

### 2.11 Partial payment settings
- `GET /v1/leases/{leaseId}/partialpaymentsettings` → `PartialPaymentSettingsMessage { RequirePaymentsInFull: bool }`
- `PATCH /v1/leases/{leaseId}/partialpaymentsettings` (body `PartialPaymentSettingsPatchMessage { RequirePaymentsInFull }`) — **PATCH, not PUT**. Requires both `Rentals > Leases - View Edit` and `Administration > Application Settings - View Edit`.
- Account-level default: `GET|PATCH /v1/administration/residentsettings/partialpaymentsettings` (same messages; permission `Administration > Application Settings`).
- Spec text bug: the lease-level PATCH field description reads "Whether or not the **ownership account** payments are required in full" — copy-paste from the OA sibling.

When `RequirePaymentsInFull=true`, resident ePay must pay the full balance (blocks partial online payments) `[conceptual — not in spec]`.

---

## 3. Ownership accounts (associations/HOA) — the parallel ledger

Structure under `/v1/associations/ownershipaccounts/{ownershipAccountId}/…`: `transactions` (+`/{transactionId}`), `charges` (GET/POST, `/{chargeId}` GET/PUT), `payments` (POST, `/{paymentId}` PUT), `autoallocatedpayments` (POST), `credits` (POST), `refunds` (POST, `/{refundId}` GET), `applieddeposits` (POST, `/{depositId}` PUT), `recurringtransactions` (GET), `recurringcharges|recurringcredits|recurringpayments` (POST + GET by id), `partialpaymentsettings` (GET/PATCH), plus `/v1/associations/ownershipaccounts/outstandingbalances`.

The message shapes are field-for-field clones of the lease ones (`OwnershipAccountLedgerPaymentPostMessage`, `OwnershipAccountCreditPostMessage`, etc. — same enums, same required sets). **The recurring POST endpoints literally reuse the same schemas** (`ChargeRecurringTransactionPostMessage`, `CreditRecurringTransactionPostMessage`, `PaymentRecurringTransactionPostMessage` via shared requestBodies) — including `Duration: UntilEndOfTerm`, which for an HOA account means "until the ownership account ends".

**What actually differs from leases:**
1. **No `reversepayments` endpoint.** NSF handling for association owners is UI-only (confirmed absent in both 2024-12 spec and 2025-07 SDK).
2. Identity fields: `OwnershipAccountTransactionMessage` has `OwnershipAccountId` and `PayeeAssociationOwnerId` in place of `LeaseId`/`PayeeTenantId`; everything else (incl. `Journal`, `TotalAmount`, the 23-value `TransactionTypeEnum`) is identical.
3. `OwnershipAccountLedgerChargePostMessage` **does** mark `Date` and `Lines` as required (the lease charge POST schema doesn't); OA charge PUT lines add `ReferenceNumber` and say "The account must be a liability or income type".
4. Outstanding balances filters are association-flavored: `associationid`, `ownershipaccountstatuses` `['Active','Past','Future']`, `ownershipaccountids`, `pastdueemail`, `balanceduration` (same enum). No eviction filters; response has no `EvictionPendingDate`/`IsNoticeGiven`.
5. Permissions namespace is `Associations > Ownership account transactions` / `Associations > Outstanding Balances`.
6. No rent schedules (`/rent` is lease-only); HOA assessments are modeled as recurring charges.

---

## 4. Bills (accounts payable)

### Core endpoints
| Method | Path | Body → Returns |
|---|---|---|
| GET | `/v1/bills` | → `BillMessage[]` |
| POST | `/v1/bills` | `BillPostMessage` → `BillMessage` |
| GET | `/v1/bills/{billId}` | → `BillMessage` |
| PUT | `/v1/bills/{billId}` | `BillPutMessage` → `BillMessage` |
| PATCH | `/v1/bills/{billId}` | `BillPatchMessage` → `BillMessage` |

Permission: `Accounting > Bills - View` (+`Edit` for writes). No DELETE — bills cannot be deleted via API.

GET `/v1/bills` filters: `entityid` + `entitytype` `['Rental','RentalOwner','Association']` ("any bill containing line items associated with the specified entity"), `vendorid`, `referencenumber` (contains-match), `paidstatus` `['Paid','Unpaid','UncollectedMarkups']`, `frompaiddate`/`topaiddate` (paid-date range — there is **no filter on bill date or due date**), `approvalstatuses` (array of `['NotNeeded','ApprovalRequired','Approved','Pending','Rejected']`), `orderby/offset/limit`.

`BillPostMessage` (required `Date`, `DueDate`, `VendorId`, `Lines`):
- `Date*` — "The date that the bill was received…Bill Received Date, Invoice Date, or Invoice Received Date"
- `DueDate*` — "must be after the value in the `Date` field"
- `VendorId*`, `WorkOrderId` (links to maintenance), `ReferenceNumber` (≤40, vendor's invoice #), `Memo` (≤245)
- `Lines[]*` (`BillLinePostMessage`, required per line: `AccountingEntity`, `GlAccountId`, `Amount`):
  - `AccountingEntity*` (`AccountingEntitySaveMessage`: `Id*`, `AccountingEntityType*` `['Association','Rental','Company']`, `UnitId`) — **each bill line is charged to a property/association/company**, so one bill can span many properties
  - `GlAccountId*` — restriction, verbatim: "The following general ledger accounts are not valid: Accounts Payable, Accounts Receivable, Undeposited Funds or any general leger account referencing a bank account."
  - `Amount*`, `Memo` (≤240)
  - `Markup` (`BillMarkupSaveMessage`): `Amount*`, `Type*` `['Percent','Amount']` — "If the mark up `Type` is `Percent` the value cannot exceed 100." Markup is the management-company upcharge passed to the owner; unpaid markups are findable via `paidstatus=UncollectedMarkups`.

`BillMessage` (read) adds: `PaidDate`, `ApprovalStatus` enum `['NotNeeded','ApprovalRequired','Approved','Pending','Rejected']` (read-only — **approval status cannot be set or changed through the API**), `Lines[].GLAccount` (full object), `Lines[].Id`.

**PUT vs PATCH (what PATCH uniquely allows):**
- PUT (`BillPutMessage`, required `Date`, `DueDate`, `VendorId`) is full-replace, verbatim warnings: "Writable fields omitted from the request or that do not have a value in the request message are set to `NULL`. If you do not want to update the field, submit the original field value"; "When a bill has an existing payment any edits to the line items that change the total bill amount must result in the new total bill amount being equal to or greater than the amount paid"; "When adding a new line item leave the `LineItem.Id` field empty"; "You cannot update a bill that has a pending EFT associated with it."
- PATCH (`BillPatchMessage`) — **every field optional**, including inside `Lines` (`BillLineItemPatchMessage` and `AccountingEntityPatchMessage` have no required members). PATCH uniquely allows sparse updates — change just `DueDate` or one line's `Amount` without resubmitting (and risking NULL-ing) the whole bill. The 2025-07 SDK exposes **only PATCH** as its bill-update method — treat PUT as legacy.
- `WorkOrderId` exists on POST only — it cannot be changed by PUT or PATCH.

### Bill files
| Method | Path | Notes |
|---|---|---|
| GET | `/v1/bills/{billId}/files` | metadata list, `BillFileMessage[]` (`Id`,`Title`,`PhysicalFileName`,`Size` (KB),`ContentType`,`UploadedDateTime`) |
| POST | `/v1/bills/{billId}/files/uploadrequests` | body `FileNamePostMessage { FileName* ≤255 }` → `FileUploadTicketMessage` |
| GET | `/v1/bills/{billId}/files/{fileId}` | one file's metadata |
| DELETE | `/v1/bills/{billId}/files/{fileId}` | "permanently deleted from the Buildium platform and can not be recovered" (needs `View Edit Delete`) |
| POST | `/v1/bills/{billId}/files/{fileId}/downloadrequest` | → `FileDownloadMessage` (temporary URL). Note: singular `downloadrequest` here; other resources use `downloadrequests`. |

Upload is two-step S3 presigned-POST: (1) POST metadata → response has `BucketUrl` + ordered `FormData` (expires in **5 minutes**); (2) multipart/form-data POST to `BucketUrl` with FormData fields copied **in order received** and `file` as the **last** field → `204`. The file id is not returned; recover it via `GET /v1/files` filtered by `PhysicalFileName`.

---

## 5. Bill payments

| Method | Path | Body → Returns |
|---|---|---|
| GET | `/v1/bills/{billId}/payments` | → `BillPaymentMessage[]` |
| POST | `/v1/bills/{billId}/payments` | `BillPaymentPostMessage` → `BillPaymentMessage` |
| GET | `/v1/bills/{billId}/payments/{paymentId}` | → `BillPaymentMessage` |
| POST | `/v1/bills/payments` | `MultipleBillPaymentsPostMessage` → `BillPaymentMessage` |

Writes need `Accounting > Bills - View Edit` **and** `Accounting > Bank Accounts - View Edit`. No PUT/DELETE — a bill payment cannot be edited or voided via API.

**Single-bill payment** (`BillPaymentPostMessage`, required `BankAccountId`, `EntryDate`, `Lines`):
- `BankAccountId*` — bank the money leaves; this selects both the funding account and (implicitly) the cash GL account
- `EntryDate*`, `Memo` (≤240), `CheckNumber` (≤30)
- `Lines[]*` (`BillPaymentLinePostMessage`): `BillLineId*` + `Amount*` — allocation is **per bill line**, enabling true partial payments per line item.

**Bulk endpoint** `POST /v1/bills/payments` — summary verbatim: "Creates a payment for multiple bills with one check." (`MultipleBillPaymentsPostMessage`, required `BankAccountId`, `EntryDate`, `BillIds`):
- `BillIds[]*` — bills are paid **in full**; no per-line amounts exist on this message
- `QueueChecksForPrinting` (bool) — "Indicates whether to queue local check printing. Bank account associated with the bill must have check printing enabled to be true."
- `VendorCreditIds[]` — "Unique identifiers of the vendor credits to apply to the payment."

Exactly how bulk differs from single:
1. One physical check spanning many bills → since a check has one payee, all `BillIds` must belong to the same vendor `[conceptual — not in spec, but implied by "one check"]`.
2. No partial amounts — full remaining balance of each bill.
3. **Only the bulk endpoint can apply vendor credits** (`VendorCreditIds`); the single-bill POST has no credit field.
4. Only the bulk endpoint can queue check printing; the single endpoint instead accepts a literal `CheckNumber` (a payment you already made/wrote).

Check vs electronic: there is no payment-method enum on bill payments. A payment with `CheckNumber`/`QueueChecksForPrinting` is a check; Buildium-initiated vendor EFTs are created by Buildium's ePay, not by this API — they surface as pending EFTs that block bill PUTs ("You cannot update a bill that has a pending EFT associated with it"). `BillPaymentMessage` read fields: `Id`, `BankAccountId`, `EntryDate`, `Memo`, `CheckNumber`, `PaidBillIds[]`, `AppliedVendorCredits[]{Id, Href}`, `Lines[]{AccountingEntity, GLAccountId, Amount}`.

GL effect of a bill payment: credit the bank GL account, debit AP for the paid property entities `[conceptual — not in spec beyond line structure]`.

---

## 6. Vendors as counterparties

### Transactions
`GET /v1/vendors/{vendorId}/transactions` → `VendorTransactionMessage[]`. Permissions: `Maintenance > Vendors - View` **and** `Accounting > General Ledger Transactions - View`.
Filters: `transactiondatefrom*` and `transactiondateto*` — **both REQUIRED, max range 365 days** (unique among transaction lists); `transactiontypes` (same 23-value enum); `referencenumber` (contains, ≤40); `memo` (contains, ≤40); `orderby/offset/limit`.
`VendorTransactionMessage`: `Id`, `Date`, `TotalAmount`, `TransactionType`, `ReferenceNumber`, `Memo` — a flat list (Bills, Checks, VendorCredits, VendorRefunds…), no journal detail; fetch the underlying bill/GL transaction for lines.

### Vendor credits
| Method | Path | Body → Returns |
|---|---|---|
| POST | `/v1/vendors/{vendorId}/credits` | `VendorCreditPostMessage` → `VendorCreditMessage` |
| GET | `/v1/vendors/{vendorId}/credits/{vendorCreditId}` | → `VendorCreditMessage` |

Permission: `Accounting > Bills - View Edit` (credits live in the AP subsystem). POST required `EntryDate`, `Lines`:
- `EntryDate*`, `ReferenceNumber` (≤40), `Memo` (≤40)
- `Lines[]*` (≥1, **≤100 line items**): `GLAccountId*` ("cannot be a bank account"), `Amount*` ("between 0.01 and 9999999.99"), `Memo` (≤240), `AccountingEntity*` (`Id*`, `AccountingEntityType*` `['Association','Rental','Company']`, `UnitId`)

How credits offset bills: a vendor credit reduces AP for the vendor (credit expense/debit AP per line entity). It is consumed by passing its id in `VendorCreditIds` on **bulk** `POST /v1/bills/payments`; the resulting `BillPaymentMessage.AppliedVendorCredits` records the linkage. No endpoint applies a credit to a bill directly without a payment, and no PUT/DELETE exists for credits.

### Vendor refunds
| Method | Path | Body → Returns |
|---|---|---|
| POST | `/v1/vendors/{vendorId}/refunds` | `VendorRefundPostMessage` → `VendorRefundMessage` |
| GET | `/v1/vendors/{vendorId}/refunds/{vendorRefundId}` | → `VendorRefundMessage` |

Permissions: `Maintenance > Vendors - View Edit` + `Accounting > Bank Accounts - View`. A vendor refund is money coming **back from** the vendor into your bank. POST required `EntryDate`, `BankAccountId`, `PaymentMethod`, `Lines`:
- `BankAccountId*` — "bank account that the refund was deposited into"
- `PaymentMethod*` enum `['Check','Cash','MoneyOrder','CashierCheck','DirectDeposit','CreditCard','ElectronicPayment']` (read message enum adds `None`, `RetailCash`)
- `ReferenceNumber` (≤45), `Memo` (≤65)
- `Lines[]*`: `GLAccountId*`, `Amount*`, `Memo` (≤215), `AccountingEntity*`

GL effect: debit bank, credit the original expense GL per entity. Appears on the vendor ledger as `VendorRefund` and on the lease/OA transaction enum too (refunds can flow through resident ledgers when expenses were passed through).

### Vendor 1099 / tax fields (on `VendorMessage` via `/v1/vendors`)
`VendorMessage.TaxInformation` → `VendorTaxInformationMessage`:
- `TaxPayerIdType` enum `['SSN','EIN']`, `TaxPayerId`, `TaxPayerName1`, `TaxPayerName2`
- **`IncludeIn1099`** (bool) — "Indicates whether the vendor should be included in 1099 form generation." On POST (`TaxInformationSaveMessage`) `IncludeIn1099` is required; format rules: "SSN must be formatted as 123-45-6789. EIN must be formatted as 12-3456789"; `TaxPayerId`/`TaxPayerType` are mutually required; optional separate tax `Address`.
Related money fields on `VendorMessage`: `ExpenseGLAccountId` (default expense account auto-filled on bills), `AccountNumber`. No 1099 filing/e-file endpoints exist in the API.

---

## 7. One rent dollar, end to end

1. **Charge posted** — `POST /v1/leases/{leaseId}/charges` (`Lines: [{Amount: 1500, GLAccountId: <Rent Income>}]`) or automatically by the rent schedule (`POST /v1/leases/{leaseId}/rent`). GL: resident owes 1500; income/receivable recognized per lease journal (transaction type `Charge`).
2. **Tenant pays** — `POST /v1/leases/{leaseId}/autoallocatedpayments` (`TotalAmount: 1500, PaymentMethod: 'Check', SendEmailReceipt: true`) or `POST .../payments` with explicit lines. GL: `Payment` journal with an `IsCashPosting: true` debit line to **Undeposited Funds**, credit relieving the charge's GL account.
3. **Funds sit in undeposited funds** — visible via `GET /v1/bankaccounts/{bankAccountId}/undepositedfunds` (`UndepositedFundsMessage.GeneralLedgerTransaction`).
4. **Bank deposit** — `POST /v1/bankaccounts/{bankAccountId}/deposits` with `EntryDate*` and `PaymentTransactionIds: [<payment tx id>]` (optionally extra ad-hoc `Lines`). GL: debit bank GL account, credit Undeposited Funds. The lease payment now shows as deposited — which is the precondition for `reversepayments`.
5. **Vendor bill** — `POST /v1/bills` (`VendorId*`, line `AccountingEntity {Id: <rental property>, AccountingEntityType: 'Rental'}`, `GlAccountId: <Repairs expense>`, optional `Markup`). GL: debit expense, credit AP for that property.
6. **Bill paid** — `POST /v1/bills/{billId}/payments` (`BankAccountId*`, `Lines: [{BillLineId, Amount}]`) or bulk `POST /v1/bills/payments` (with `VendorCreditIds` if the vendor owes you). GL: debit AP, credit bank. Cash left for the property = rent collected − bill paid.
7. **Owner draw** — no dedicated "owner draw" endpoint; it's a bank check: `POST /v1/bankaccounts/{bankAccountId}/checks` with `Payee {Id: <rentalOwnerId>, Type: 'RentalOwner'}` and a line against the owner-draw **equity** GL account. GL: debit equity (draw), credit bank. (Reverse flow: `OwnerContribution` transaction type when the owner funds the property.)

---

## Traps & gotchas (consolidated)
- **Nothing in AR/AP is deletable via API**, and most transactions have no PUT: credits, refunds, reversals, bill payments, vendor credits/refunds, and all recurring schedules are immutable once posted.
- `POST /v1/leases/{leaseId}/charges` returns an **array** of `LeaseTransactionMessage`; PUT returns a single object.
- Charge PUT **replaces all lines**; bill PUT **NULLs omitted fields** — always send the full object; prefer bill PATCH.
- Payments with `PaymentMethod` `BuildiumEFT`/`BuildiumCC`/`RetailCash` (ePay-originated): only line re-allocation allowed; Date/Memo/method/total locked.
- `reversepayments` works **only on deposited payments**; there is no API un-reverse; ownership accounts have no reverse-payment endpoint at all.
- `PostDaysInAdvance` means ledger date ≠ transaction date for recurring items (allowed values 0–45, 60, 75, 90).
- Rent-schedule `BackdateCharges: true` silently posts historical charges, and reads always return `false`.
- `ApprovalStatus` on bills is read/filter only — no API approval workflow.
- Vendor transactions GET requires a date range ≤365 days; both bounds mandatory.
- Vendor credits can only be applied via the **bulk** bill-payments endpoint.
- Partial payment settings use **PATCH** (not PUT) at lease, ownership-account, and account level.
- Accounting lock periods (`GET /v1/administration/accountinglockperiod`) will cause backdated writes before the lock date to be rejected `[conceptual — endpoint exists; rejection behavior not described in spec]`.
- File-upload tickets expire in 5 minutes; the upload response does not return the file id.

## Drift: 2024-12 spec vs 2025-07 SDK
- New in 2025-07: account-wide list endpoints `GET /v1/leases/recurringtransactions`, `GET /v1/leases/rent`, `GET /v1/leases/renewalhistory`, and `GET /v1/associations/ownershipaccounts/recurringtransactions` (no per-lease iteration needed to inventory schedules).
- 2025-07 SDK models bill update as **PATCH only** (no PUT wrapper).
- No change in either direction for: missing OA reversepayments, missing recurring PUT/DELETE, payment-method enums, bulk bill-payment shape (`QueueChecksForPrinting`, `VendorCreditIds`), bill list filters.

## Verified / Unverified
**Verified against swagger.json (2024-12):** every path, method, required-vs-optional field, enum value, description quote, permission block, and response type above; absence of DELETE/PUT where stated; absence of OA reversepayments; PATCH-only partial payment settings; the 23-value TransactionType enum; markup rules; file-upload flow; vendor tax fields.
**Verified against 2025-07 SDK:** drift items listed above; continued absence of OA reversepayments and recurring-schedule updates; PATCH-only bill update.
**Unverified / conceptual (flagged inline):** auto-allocation priority order (oldest-first, settings-driven); implicit payment→charge matching by GL account; same-vendor constraint on bulk bill payments; exact debit/credit legs of AP postings; lock-period rejection behavior; `RequirePaymentsInFull` effect on resident ePay. These reflect Buildium product behavior not expressible in the OpenAPI document and could not be confirmed online (developer.buildium.com blocked by egress proxy).
