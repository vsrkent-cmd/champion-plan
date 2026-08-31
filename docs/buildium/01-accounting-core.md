<!--
Researched and verified against reference/openapi/buildium-openapi-v1.json
(Buildium OpenAPI 3.0, 261 paths / 410 operations / 436 schemas, 2024-12
snapshot), cross-checked against the 2025-07 Stainless-generated SDK.
Claims are tagged where they come from somewhere other than the spec.
-->

# Buildium REST API — Accounting Core Reference

**Sources:** Buildium OpenAPI 3.0 spec (2024-12 vintage, `swagger.json`, base URL `https://api.buildium.com`) as primary ground truth; cross-checked against the 2025-07 Stainless SDK (`wpm/package`) for newer fields. Anything not verifiable in either is marked `[conceptual — not in spec]`.

**Auth (applies to everything below):** two API-key headers — `x-buildium-client-id` and `x-buildium-client-secret` (spec `securitySchemes`). Requires a Buildium Premium subscription with Open API enabled.

**Pagination (all list endpoints):** `offset` (zero-based, default 0), `limit` (1–1000, default 50), `orderby` (see spec "Bulk Request Options"). Responses are bare JSON arrays; total count is not in the body. `[conceptual — not in spec: total count is returned in an `X-Total-Count` response header per Buildium docs]`

---

## 1. The accounting object model

Buildium runs one general ledger per account (portfolio), but every journal line is tagged with an **accounting entity** — the "whose books" dimension. This is how one chart of accounts serves many properties: filtering the ledger by accounting entity yields a property-level (or company-level) set of books.

### 1.1 `AccountingEntityMessage` (read shape)

Spec description: *"An object that represents an accounting entity."* Appears on every read-side journal line, GL entry, balance item, deposit payment transaction, bill line, check line, etc.

| Field | Type | Notes (spec text) |
|---|---|---|
| `Id` | int32 | "The accounting entity unique identifier." For `Rental`/`Association` this is the **property** id; for `Company` it identifies the management company itself. |
| `AccountingEntityType` | enum | Verbatim: `Association`, `Rental`, `Company` |
| `Href` | string | "A link to the accounting entity resource." |
| `Unit` | `UnitEntityMessage` | "The unit for the accounting entity." — `{ Id: int32, Href: string }`. Optional sub-dimension below the property. |

### 1.2 `AccountingEntitySaveMessage` (write shape)

Spec description: *"Object to represent an Accounting Entity"*. **Required:** `Id`, `AccountingEntityType`.

| Field | Type | Req | Notes |
|---|---|---|---|
| `Id` | int32 | yes | "The unique identifier of the accounting entity" |
| `AccountingEntityType` | enum | yes | `Association` \| `Rental` \| `Company` |
| `UnitId` | int32 | no | "The unit unique identifier for the accounting entity." |

There is also `AccountingEntityPatchMessage` (same three fields, all optional) used only by `BillLineItemPatchMessage`.

### 1.3 Where each shape is used (from the spec's `$ref` graph)

- `AccountingEntitySaveMessage` is embedded in the write payloads of: `GeneralJournalEntryPostMessage` / `GeneralJournalEntryPutMessage` (entry-level), and per-line in `BankAccountCheckLineSaveMessage`, `BankAccountDepositLineSaveMessage`, `BankAccountQuickDepositSaveMessage`, `BankAccountTransferSaveMessage`, `BankAccountWithdrawalSaveMessage`, `BillLinePostMessage`, `BillLinePutMessage`, `VendorCreditLineItemPostMessage`, `VendorRefundLinePostMessage`.
- `AccountingEntityMessage` is returned per-line in: `GeneralLedgerJournalLineMessage`, `GeneralLedgerEntryMessage`, `GLAccountBalanceItemMessage`, `PaymentTransactionsMessage` (deposit details), `PaidByMessage`, bank-account line messages, `BillLineMessage`, `VendorCreditLineItemMessage`, `VendorRefundLineMessage`.

Note the asymmetry that matters for the ledger endpoints: **a general journal entry is written with one accounting entity for the whole entry** (plus optional `UnitId`), but bank/bill transactions carry an accounting entity **per line** (that's how one check can be split across multiple properties). On read, every journal line always carries its own `AccountingEntity`.

### 1.4 Hierarchy: property → unit → unit agreement

- `Rental` and `Association` accounting entities are properties (`PropertyMessage`: `Id`, `Type` enum `Association`|`Rental`, `Href`). `Company` is the management company's own books.
- A line can additionally be pinned to a **unit** (`Unit`/`UnitId`).
- A GL transaction can reference a **unit agreement** — `UnitAgreementMessage`: `Id`, `Type` enum verbatim `NotSet`, `Lease`, `OwnershipAccount`, `Href`. A lease (rentals) or an ownership account (associations) is the receivable ledger under a unit; lease/ownership-account transaction endpoints elsewhere in the API return the same `Journal` + lines structure (`JournalMessage`/`JournalLineMessage`, whose lines expose `PropertyId` and `UnitId` instead of a full `AccountingEntityMessage`).
- `RentalOwner` appears **only as a query-filter entity type** (`entitytype`/`selectionentitytype` on GL reads and balances) — it is *not* a value of `AccountingEntityType` on any stored line. Filtering by `RentalOwner` selects transactions of the properties that owner owns. `[inference from enum placement; the "properties owned" semantics are conceptual — not in spec]`

Why it's built this way `[conceptual — not in spec]`: Buildium is a trust-accounting system; the accounting entity tag is what keeps each property's/association's funds segregated inside shared bank GL accounts, and the `TrustAccountWarning` setting (`Off`, `ByProperty`, `ByRentalOwner` — verbatim, from `AccountingSettingsMessage`) enforces warnings at that granularity.

---

## 2. Chart of accounts (`/v1/glaccounts`)

Spec: *"General ledger accounts are used to categorize transactions for accounting purposes."* Permission block: **Accounting > General Ledger Accounts** — `View` for reads, `View` `Edit` for writes. There is **no DELETE** — accounts can only be deactivated (and `IsActive` is not even writable via this API; see traps).

### 2.1 Endpoints

| Method & path | Body / params | Returns |
|---|---|---|
| `GET /v1/glaccounts` | query: `accounttypes` (array, enum `Asset`,`Liability`,`Equity`,`Income`,`Expense`; optional), `orderby`, `offset`, `limit` | `GLAccountMessage[]` (200) |
| `GET /v1/glaccounts/{glAccountId}` | path: `glAccountId` int32 required | `GLAccountMessage` (200; 404 if unknown) |
| `POST /v1/glaccounts` | body: `GLAccountPostMessage` (required) | `GLAccountMessage` (201; 422 validation) |
| `PUT /v1/glaccounts/{glAccountId}` | body: `GLAccountPutMessage` (required) | `GLAccountMessage` (200; 404, 422) |
| `GET /v1/glaccounts/balances` | see §3 | `GLAccountBalanceMessage[]` |

### 2.2 `GLAccountMessage` — every field (read model)

| Field | Type | Spec description (verbatim where quoted) |
|---|---|---|
| `Id` | int32 | "General ledger account unique identifier." |
| `AccountNumber` | string | "General ledger account number." |
| `Name` | string | "Name of the general ledger account." |
| `Description` | string | "Description of the general ledger account." |
| `Type` | enum | "Describes the type of general ledger account." Verbatim: `Asset`, `Liability`, `Equity`, `Income`, `Expense` |
| `SubType` | enum | "Describes the subtype of the general ledger account." Verbatim: `CurrentAsset`, `FixedAsset`, `CurrentLiability`, `LongTermLiability`, `Equity`, `Income`, `NonOperatingIncome`, `OperatingExpenses`, `NonOperatingExpenses` |
| `IsDefaultGLAccount` | boolean | "Indicates if the general ledger account is a default for auto populating fields." |
| `DefaultAccountName` | string | "Indicates the original name of the general ledger account if it is a default account." (Buildium ships system accounts — e.g. Accounts Receivable — that users may rename; this preserves the system identity.) |
| `IsContraAccount` | boolean | "Indicates whether the account is a contra account." |
| `IsBankAccount` | boolean | "Indicates whether the account is a bank account." (True when the GL account is backed by a record under `/v1/bankaccounts`; bank accounts are created via that resource, not via `POST /v1/glaccounts`.) |
| `CashFlowClassification` | enum | "Describes the cash flow classification for the general ledger account." Verbatim: `OperatingActivities`, `InvestingActivities`, `FinancingActivities` |
| `ExcludeFromCashBalances` | boolean | "Indicates whether transactions associated with the account should be excluded from cash balances." |
| `SubAccounts` | `GLAccountMessage[]` | "Children general ledger accounts. The relationship only goes one level deep." |
| `IsActive` | boolean | "Indicates whether the account is active." |
| `ParentGLAccountId` | int32 | "Unique identifier of the parent general ledger account, if applicable." |

`Type`↔`SubType` mapping (each SubType belongs to exactly one Type): Asset ⊃ {CurrentAsset, FixedAsset}; Liability ⊃ {CurrentLiability, LongTermLiability}; Equity ⊃ {Equity}; Income ⊃ {Income, NonOperatingIncome}; Expense ⊃ {OperatingExpenses, NonOperatingExpenses}. `[inference — the pairing is not stated in the spec, but Type is read-only and only SubType is writable, so Type is derived from SubType]`

### 2.3 `GLAccountPostMessage` (create) — **required: `AccountNumber`, `Name`, `SubType`**

| Field | Req | Constraints (spec verbatim) |
|---|---|---|
| `Name` | yes | "The name cannot exceed 50 characters and must be unique across all general ledger accounts." (`minLength: 1`) |
| `AccountNumber` | yes | "The account number cannot exceed 12 characters and must be unique across all general ledger accounts." (`minLength: 1`) |
| `SubType` | yes | Same 9-value enum as above. |
| `IsCashAsset` | no | "Indicates if an account is a Cash Asset. Can only have a value if SubType is `CurrentAsset`" |
| `Description` | no | "The description cannot exceed 250 characters." |
| `IsContraAccount` | no | "Must be null if `IsCashAsset` field is set to true." |
| `CashFlowClassification` | no | Enum as above; "Must be null if `IsCashAsset` field is set to true." |
| `ParentGLAccountId` | no | "Unique identifier of the parent general ledger account. Indicates if this is a sub general ledger account." |

### 2.4 `GLAccountPutMessage` (update) — **required: `Name`, `SubType`**

Identical field set and constraints to POST, except `AccountNumber` is **optional** (no `minLength`). PUT is a full replacement: omitting an optional field like `Description` or `ParentGLAccountId` should be treated as clearing it — send the complete desired state. `[inference — Buildium PUTs are full-resource semantics; the spec does not state merge behavior]`

### 2.5 Settable vs read-only

- **Settable:** `Name`, `AccountNumber`, `Description`, `SubType`, `IsCashAsset`, `IsContraAccount`, `CashFlowClassification`, `ParentGLAccountId`.
- **Read-only (never in POST/PUT):** `Id`, `Type` (derived from `SubType`), `IsDefaultGLAccount`, `DefaultAccountName`, `IsBankAccount`, `ExcludeFromCashBalances`, `SubAccounts`, `IsActive`.
- **Trap — `IsCashAsset` is write-only:** you can set it on POST/PUT but `GLAccountMessage` never returns it (verified in both the 2024-12 spec and the 2025-07 SDK). The nearest readable signals are `IsBankAccount` and behavior in cash-balance reporting. You cannot round-trip this flag.
- **Trap — `IsActive` cannot be toggled through the API.** Deactivating an account is UI-only; the API will still return inactive accounts in `GET /v1/glaccounts` (there is no `isactive` filter either — filter client-side).
- **Trap — `ExcludeFromCashBalances` is read-only** despite looking like a setting.
- **Trap — changing `SubType` on PUT recategorizes the account** and therefore silently moves historical activity between financial-statement sections. The spec imposes no restriction, so treat it as ledger-affecting.

### 2.6 Parent/sub-account tree

`ParentGLAccountId` on a child points to its parent; the parent's `SubAccounts` array embeds full child `GLAccountMessage` objects. The spec is explicit that "The relationship only goes one level deep" — no grandchildren. In practice a parent acts as a rollup header; transactions post to either level, and `/v1/glaccounts/balances` returns each account (parent and child) as its own row with its own balance — the API does not roll children into parents for you. `[last clause: inference from the balances response shape, which has no rollup field]`

---

## 3. GL account balances — `GET /v1/glaccounts/balances`

Spec description: *"Retrieves all general ledger account balances as of a given date. The response includes the total balance of each account along with the subtotals for any accounting entities (company, associations or rental properties) that have transactions assigned to the account."* Permission: Accounting > General Ledger Accounts — `View`.

### 3.1 Query parameters

| Param | Req | Type | Spec description |
|---|---|---|---|
| `accountingbasis` | **yes** | enum `Accrual`, `Cash` | "The methodology in which revenues and expenses are recognized when calculating the balances. Specifying `Cash` calculates balances based on when money changes hands. Specifying `Accrual` calculates balances based on the period in which the transaction originally happened." |
| `asofdate` | **yes** | date | "Indicates the end date through which the balances will be calculated. This will include all transactions in your account until this specified date." (Inception-to-date; there is no start date.) |
| `entitytype` | no | enum `Association`, `Rental`, `RentalOwner` | "Specifies the type of entity that `EntityId` field refers to." (Note: `Company` is **not** an option here, unlike `/v1/generalledger`.) |
| `entityid` | no | int32 | "Filters transactions used in calculating the general ledger account balances to only those containing journal lines for with the specified entity id value. The entity id specified must be of the type specified in `EntityType`." |
| `glaccountids` | no | int32[] | "Filters results to the specified set of general ledger account identifiers." |
| `aggregatebalancesbyunitid` | no | boolean | "Indicates whether to aggregate the AccountingEntityBalances by unit identifier in the response. If the value is set to true the AccountingEntityBalances will be aggregated by AccountingEntity.Unit.Id otherwise the response will have the balances aggregated by AccountingEntity.Id." |
| `orderby` / `offset` / `limit` | no | — | standard |

Missing required params → 422 (`ApiErrorResponse`).

### 3.2 Response — `GLAccountBalanceMessage[]`

```
[{
  "TotalBalance": double,   // "The sum of transactions across all accounting entities
                            //  (rental properties, association properties and your company)
                            //  that are associated with the given general ledger account."
  "GLAccount": GLAccountMessage,          // full account object, incl. SubAccounts
  "AccountingEntityBalances": [{          // "A collection of accounting entity balances that
                                          //  make up the `TotalBalance`."
     "Balance": double,                   // "The sum of transactions associated with the general
                                          //  ledger account for the given accounting entity."
     "AccountingEntity": AccountingEntityMessage   // Id, AccountingEntityType, Href, Unit
  }]
}]
```

So grouping is: one row per GL account → sub-rows per accounting entity (or per unit when `aggregatebalancesbyunitid=true`). `TotalBalance = Σ AccountingEntityBalances[].Balance` per the description.

### 3.3 Sign conventions

The spec defines balances only as "the sum of transactions" and all amounts as signed doubles; it never states a debit/credit sign convention. Observed convention in Buildium `[conceptual — not in spec]`: balances are reported in the account's **natural balance direction** — an asset/expense account with net debits shows positive; a liability/equity/income account with net credits shows positive; a contra or overdrawn account goes negative. Do not assume "positive = debit" across account types; validate against a known trial balance during integration.

---

## 4. General ledger reads

Both endpoints require permission **Accounting > General Ledger Transactions** — `View`.

### 4.1 `GET /v1/generalledger` — account-centric entries ("general ledger report")

*"Retrieves all general ledger entries"* — this is the register view: per GL account, a beginning balance plus dated entries with running balances.

Query parameters:

| Param | Req | Type / enum | Spec description |
|---|---|---|---|
| `accountingbasis` | **yes** | `Accrual` \| `Cash` | Same wording as §3.1. |
| `glaccountids` | **yes** | int32[] | "Filters results to entries whose general ledger account belongs to the specified set of general ledger account ids." |
| `startdate` | **yes** | date | "Filters results to any entries whose start date is greater than or equal to the specified value." |
| `enddate` | **yes** | date | "Filters results to any entries whose end date is less than or equal to the specified value." |
| `entitytype` | no | enum verbatim: `Company`, `Rental`, `RentalOwner`, `Association` | "Specifies the type of entity that `EntityId` field refers to." |
| `entityid` | no | int32 | "Filters results to any general ledger entry containing line items associated with the specified entity identifier. This filter is used in conjunction with the `EntityType` field…" |
| `orderby`/`offset`/`limit` | no | — | standard |

Response — `GeneralLedgerMessage[]`, one element per GL account:

| Field | Type | Spec description |
|---|---|---|
| `GLAccountId` | int32 | "Unique identifier of the general ledger account associated with the entries." |
| `GLAccountName` | string | — |
| `BeginningBalance` | double | "The general ledger account balance based on the date range requested." (balance as of `startdate`) |
| `TotalAmount` | double | "The sum of the entry amounts that were recorded under this general ledger account within the date range requested." |
| `Entries` | `GeneralLedgerEntryMessage[]` | "Entries applied to the general ledger account." |

`GeneralLedgerEntryMessage`: `Id` (int32 — "The unique identifier of the **transaction** associated with the entry", i.e. joins to `/v1/generalledger/transactions/{id}`), `Date` (date), `Description` (string), `Amount` (double, signed), `Balance` (double — "The general ledger account balance after this entry was recorded", a running balance), `TransactionType` (same 23-value enum as §4.2), `AccountingEntity` (`AccountingEntityMessage`).

Pagination trap: `offset`/`limit` paginate the **accounts array**, while entries are nested unbounded per account — a busy account returns all its entries in one element. `[inference from response shape]`

### 4.2 `GET /v1/generalledger/transactions` and `GET /v1/generalledger/transactions/{transactionId}` — transaction-centric

List query parameters:

| Param | Req | Type / enum | Spec description |
|---|---|---|---|
| `startdate` | **yes** | date | "Filters results to any transaction whose date is greater than or equal to the specified value." |
| `enddate` | **yes** | date | "…less than or equal to…" |
| `glaccountids` | **yes** | int32[] | "Filters results to transactions whose general ledger account belongs to the specified set of general ledger account ids." (Matches if *any* journal line hits one of the accounts; the whole transaction is returned.) |
| `selectionentityid` | no | int32 | "Filters results to any transaction containing journal lines for an entity associated with the specified entity id value. The id must be of the type specified in SelectionEntityType." |
| `selectionentitytype` | no | enum verbatim: `Rental`, `RentalOwner`, `Association` | "Specifies the type of entity that SelectionEntityId refers to." (`Company` not available here.) |
| `selectionentityunitid` | no | int32 | "Filters results to any transaction containing journal lines for the unitId specified. Only applicable when the SelectionEntityType is Rentals or Associations." |
| `lastupdatedfrom` | no | date-time | "Filters results to any transactions that were updated on or after the specified date. The value must be formatted as YYYY-MM-DDTHH:MM:SSZ." |
| `lastupdatedto` | no | date-time | "…on or before…" |
| `orderby`/`offset`/`limit` | no | — | standard |

`lastupdatedfrom`/`lastupdatedto` + `LastUpdatedDateTime` are the incremental-sync mechanism — but note the date window (`startdate`/`enddate`) is still **required**, so a sync sweep must bound transaction dates too, and edits/deletes outside your date window will be missed. There is no NoteDeleted/tombstone feed for GL transactions in this spec.

No `accountingbasis` parameter exists on either transactions endpoint — transactions are basis-neutral; basis only affects derived views (`/v1/generalledger`, `/v1/glaccounts/balances`). Cash-basis relevance of a line is exposed instead via the line-level `IsCashPosting` flag.

### 4.3 Response model — `GeneralLedgerTransactionMessage`

Spec description: *"This is an object that represents a financial transaction"*.

| Field | Type | Spec description / notes |
|---|---|---|
| `Id` | int32 | "Transaction unique identifier." |
| `Date` | date | "Date of the transaction." **This is the only economic date** — there is no separate `PostingDate`/`TransactionDate` pair anywhere in the spec; `Date` is the posting date used by date filters and lock periods. |
| `TransactionType` | enum | "Type of transaction that occurred". Verbatim, all 23 values (2024-12): `Bill`, `Check`, `Charge`, `Payment`, `Credit`, `Refund`, `ApplyDeposit`, `ElectronicFundsTransfer`, `Other`, `Deposit`, `GeneralJournalEntry`, `OwnerContribution`, `ReversePayment`, `ReverseElectronicFundsTransfer`, `VendorCredit`, `RentalApplicationFeePayment`, `ReverseRentalApplicationFeePayment`, `ReverseOwnerContribution`, `VendorRefund`, `UnreversedPayment`, `UnreversedElectronicFundsTransfer`, `UnreversedOwnerContribution`, `UnreversedRentalApplicationFeePayment`. **The 2025-07 SDK adds a 24th value: `ReversedEftRefund`** — build enum handling tolerantly. |
| `TotalAmount` | double | "Sum of all `Journal.Lines.Amount` entries in the transaction." (Not the debit total — see §4.4.) |
| `CheckNumber` | string | "Check number associated with the transaction, if applicable." |
| `UnitAgreement` | `UnitAgreementMessage` | `Id`, `Type` (`NotSet`\|`Lease`\|`OwnershipAccount`), `Href`. "…if applicable. Null if value is not set." |
| `UnitId` | int32, nullable | "Unit unique identifier associated with the transaction, if applicable." |
| `UnitNumber` | string, nullable | — |
| `PaymentDetail` | `PaymentDetailMessage` | `PaymentMethod` enum verbatim: `None`, `Check`, `Cash`, `MoneyOrder`, `CashierCheck`, `DirectDeposit`, `CreditCard`, `ElectronicPayment`, `RetailCash`; `Payee` (`PayeeMessage`: `Id`, `Name`, `Type` enum verbatim `Tenant`, `AssociationTenant`, `AssociationOwner`, `RentalOwner`, `Vendor`, `Staff`, `Href`); `IsInternalTransaction` bool ("Whether the transaction is processed internally", i.e. Buildium ePay); `InternalTransactionStatus` (`IsPending` bool, `ResultDate` date, `ResultCode` string) — "only applicable for if `IsInternalTransaction` is `true`". |
| `DepositDetails` | `DepositDetailMessage` | `BankGLAccountId` int32; `PaymentTransactions[]` — each `{ Id, AccountingEntity, Amount }` — "Collection of payments that were included in the bank deposit transaction." Links a Deposit to its constituent tenant payments. |
| `Journal` | `GeneralLedgerJournalMessage` | "Journal associated with the transaction. The journal describes how the transaction should be recorded for accounting purposes." `{ Memo: string, Lines: GeneralLedgerJournalLineMessage[] }` |
| `LastUpdatedDateTime` | date-time | "The date and time the transaction was last updated." |
| `Application` | object | **2025-07 SDK only, not in the 2024-12 spec:** "A reference to a rental application" — `{ Id: number, Href: string }`; populated for `RentalApplicationFeePayment`-family transactions. |

### 4.4 `GeneralLedgerJournalLineMessage` — the double-entry lines

*"This is an object that represents a line item for a journal entry."*

| Field | Type | Spec description |
|---|---|---|
| `GLAccount` | `GLAccountMessage` | Full embedded account object (not just an id). |
| `Amount` | double | "Amount of the line item." **Signed; there is no `PostingType`/debit-credit flag on the read model.** |
| `IsCashPosting` | boolean | "Indicates whether the line item is a cash posting." (Whether the line counts under cash basis.) |
| `ReferenceNumber` | string | — |
| `Memo` | string | — |
| `AccountingEntity` | `AccountingEntityMessage` | Per-line entity incl. optional `Unit`. |

**How one transaction relates to its lines:** every financial event (a Bill, a Charge, a Payment, a GeneralJournalEntry…) is one transaction with exactly one `Journal` whose `Lines` are the double-entry postings across GL accounts and accounting entities. Debit/credit is encoded in the **sign** of `Amount` relative to the account, not as a flag; the spec's only arithmetic statement is `TotalAmount = Σ Lines.Amount`. Since a balanced entry's debits equal credits, `TotalAmount` is evidently *not* Σ of signed offsetting values in the naive sense — reverse-engineer against real data before relying on it; treat mapping of sign → debit/credit as `[conceptual — not in spec]`.

---

## 5. Journal entries (manual double-entry writes)

Permission: **Accounting > General Ledger Transactions** — `View` `Edit`. These are the only endpoints that write raw GL postings; everything else (bills, checks, charges, payments) goes through its own resource. There is **no GET-by-id and no DELETE** under `/v1/generalledger/journalentries` — read a created entry back via `GET /v1/generalledger/transactions/{Id}` (it returns `TransactionType: "GeneralJournalEntry"`); deleting a journal entry is UI-only.

### 5.1 `POST /v1/generalledger/journalentries` → 201 `GeneralLedgerTransactionMessage`
### 5.2 `PUT /v1/generalledger/journalentries/{journalEntryId}` → 200 `GeneralLedgerTransactionMessage`

`journalEntryId` (path, int32, required) is the transaction `Id`. POST error codes: 400, 401, 403, 415, 422; PUT adds 404.

Payloads `GeneralJournalEntryPostMessage` / `GeneralJournalEntryPutMessage` are **identical** — **required: `AccountingEntity`, `Date`, `Lines`**:

| Field | Req | Type | Spec description (verbatim where quoted) |
|---|---|---|---|
| `AccountingEntity` | yes | `AccountingEntitySaveMessage` | "A rental property, association or company to associate with the general journal entry." `{ Id (req), AccountingEntityType (req: Association\|Rental\|Company), UnitId (opt) }` |
| `Date` | yes | date | "Date of the general journal entry. The date must be formatted as YYYY-MM-DD." |
| `Memo` | no | string | "Description of the general journal entry. Must be no longer than 240 characters." |
| `Lines` | yes | `GeneralJournalEntryLineSaveMessage[]` | "A list of general journal entry lines. **At least two lines are required. The total amount of the debit PostingType lines must equal the total of the credit PostingType lines.**" |

`GeneralJournalEntryLineSaveMessage` — **required: `GLAccountId`, `PostingType`, `Amount`**:

| Field | Req | Type | Spec description |
|---|---|---|---|
| `GLAccountId` | yes | int32 | "The general ledger account identifier under which the line item amount will be recorded." |
| `PostingType` | yes | enum | Verbatim: `Credit`, `Debit` |
| `Amount` | yes | double | "Amount of the line item." (Positive magnitude; direction comes from `PostingType`.) |
| `Memo` | no | string | Line memo. |

### 5.3 Documented validation constraints and traps

1. **Balance rule (spec-verbatim):** ≥ 2 lines; Σ Debit amounts must equal Σ Credit amounts, else 422.
2. **One accounting entity per entry.** Unlike checks/deposits, journal-entry lines do **not** carry their own accounting entity — all lines post to the entry-level `AccountingEntity` (+ optional `UnitId`). To move money *between* properties you cannot use a single journal entry via this API. `[last sentence: inference from the payload shape]`
3. **Write/read asymmetry:** you write `PostingType` + positive `Amount`; you read back signed `Amount` with no posting-type flag.
4. **PUT is a full replacement** of date, memo, entity, and all lines (same required fields as POST); it rewrites ledger history in place — an edited entry only shows up in a sync via `LastUpdatedDateTime`.
5. Lock periods: a `Date` on or before the applicable lock date will be rejected unless the API user is a financial administrator/administrator (see §6) — the failure mode (422 with error message) is `[conceptual — not in spec]`; the spec documents 422 as a possible response without enumerating causes.
6. Bank accounts: nothing in the spec bars posting a journal-entry line to a bank GL account, but doing so bypasses check/deposit records and unreconciled-item tracking `[conceptual — not in spec]`.

---

## 6. Accounting lock periods

### `GET /v1/administration/accountinglockperiod`

Permission: **Administration > Application Settings** — `View`. Read-only; there is **no write endpoint** — lock periods are managed in the Buildium UI. Responses: 200, 400, 401, 403.

Response `AccountingLockPeriodMessage` (*"Accounting lock period settings."*):

| Field | Type | Spec description (verbatim) |
|---|---|---|
| `Global` | `LockPeriodSettingsGlobalMessage` | "Global settings." → `{ LockDate: date }` — "Financial transactions on or prior to this date will be locked." |
| `Overrides` | `LockPeriodSettingsOverridesMessage[]` | "Settings overrides for specific properties." → each `{ Property: PropertyMessage (Id, Type: Association\|Rental, Href), LockDate: date }` — "Accounting transactions related to the property specified in the Property field on or prior to this date will be locked." |
| `FinancialAdministratorUserIds` | int32[] | "A collection of identifiers for users that have been designated financial administrators. These users will have permission to add, edit, and delete transactions during a locked period. This won't conflict with any property-level permissions for this account. By default, account administrators have permission to add, edit, and delete transactions within a locked period." |

(The doc filenames `AccountingLockPeriodMessageGlobal` etc. exist but the schema names in the spec are `LockPeriodSettingsGlobalMessage` / `LockPeriodSettingsOverridesMessage`.)

**Semantics:** the boundary is **inclusive** ("on or prior to this date"). The date compared is the transaction's economic `Date` (posting date), not `LastUpdatedDateTime` — that's the only transaction-level date that exists. A per-property override replaces the global date for that property's transactions. `[inclusive boundary and which date: the "on or prior" wording is spec-verbatim; that it keys off `Date` is inference — no other candidate field exists]`

**How writes fail:** any create/update/delete of a financial transaction (journal entries, bills, payments, checks, deposits, charges…) whose date falls in a locked period is rejected — expect a 422 `ApiErrorResponse` — *unless* the user identity behind the API key is an account administrator or listed in `FinancialAdministratorUserIds`. The rejection mechanics/status code are `[conceptual — not in spec]`; the exemption list is spec-verbatim. Integrators writing back-dated transactions should pre-check this endpoint and compare dates client-side.

---

## 7. Budgets (`/v1/budgets`)

Permission block: **Accounting > Budgets** — `View` (reads), `View` `Edit` (writes). A budget = one property + one fiscal year + rows of 12 monthly amounts per GL account. No DELETE endpoint.

### 7.1 Endpoints

| Method & path | Params / body | Returns |
|---|---|---|
| `GET /v1/budgets` | query: `propertyids` int32[] ("Filters results to any budget associated to any of the specified set of property ids."), `fiscalyear` int32 ("Filters results to any budgets that **end in** the given fiscal year. FiscalYear must be a positive number."), `name` string ("…whose name *contains* the specified value."), `orderby`, `offset`, `limit` | `BudgetMessage[]` (200; 422) |
| `GET /v1/budgets/{budgetId}` | path `budgetId` int32 | `BudgetMessage` (200; 404) |
| `POST /v1/budgets` | `BudgetPostMessage` (opId `CreateBudgetAsync` — despite the name, it returns the created budget synchronously with 201) | `BudgetMessage` (201; 422) |
| `PUT /v1/budgets/{budgetId}` | `BudgetPutMessage` | `BudgetMessage` (200; 404; 422) |

### 7.2 `BudgetMessage` (read)

| Field | Type | Notes |
|---|---|---|
| `Id` | int32 | — |
| `Name` | string | — |
| `StartDate` / `EndDate` | date | Start/end of the budget (the fiscal year span). |
| `Property` | `PropertyMessage` | `{ Id, Type: Association\|Rental, Href }` |
| `Details` | `BudgetDetailsMessage[]` | One row per GL account. |

`BudgetDetailsMessage`: `GLAccountId` int32; `GLAccountSubType` (same verbatim 9-value SubType enum as §2.2); `TotalAmount` double — "Sum of all monthly amounts in the budget."; `MonthlyAmounts` → `BudgetMonthlyAmountsMessage` with 12 optional double fields named verbatim `January` … `December`.

### 7.3 `BudgetPostMessage` — **required: `Name`, `PropertyId`, `StartMonth`, `FiscalYear`, `Details`**

| Field | Req | Notes (spec verbatim where quoted) |
|---|---|---|
| `Name` | yes | `minLength: 1` |
| `PropertyId` | yes | "Property unique identifier that the budget belongs to." |
| `StartMonth` | yes | enum verbatim: `January`, `February`, `March`, `April`, `May`, `June`, `July`, `August`, `September`, `October`, `November`, `December` — "The month the fiscal year starts for the budget." |
| `FiscalYear` | yes | int32 — "The fiscal year for the budget. The value must be formatted as YYYY." |
| `Details` | yes | `BudgetDetailsSaveMessage[]` — each **requires `GLAccountId` and `MonthlyAmounts`**, and `BudgetMonthlyAmountsSaveMessage` **requires all twelve months** (`January`…`December` all listed in `required`). You cannot send a sparse month set. |

Fiscal-year handling: `StartMonth` + `FiscalYear` determine `StartDate`/`EndDate` on the read model; the `fiscalyear` list filter matches budgets that *end* in that year. The calendar month names in `MonthlyAmounts` refer to actual months, so a July-start budget runs July(FY-1 or FY)–June; exact year anchoring of `StartMonth` vs `FiscalYear` is not stated in the spec — verify empirically. `[last clause: inference]`

### 7.4 `BudgetPutMessage` — **required: `Name`, `Details`**

Only `Name` and `Details` (same `BudgetDetailsSaveMessage` rules). **Trap:** `PropertyId`, `StartMonth`, `FiscalYear` are immutable after creation — to rehome or re-date a budget you must create a new one. PUT `Details` is a full replacement of all rows.

---

## 8. Accounting basis (cash vs accrual) — every occurrence in the spec

Enum values are always verbatim `Accrual`, `Cash`. Canonical description everywhere it appears as a parameter: *"The methodology in which revenues and expenses are recognized when calculating the balances. Specifying `Cash` calculates balances based on when money changes hands. Specifying `Accrual` calculates balances based on the period in which the transaction originally happened."*

| Location | Kind | Required | Default |
|---|---|---|---|
| `GET /v1/generalledger` — `accountingbasis` | query param | **required** | none (no default; omission → error) |
| `GET /v1/glaccounts/balances` — `accountingbasis` | query param | **required** | none |
| `AccountingSettingsMessage.DefaultAccountingBasis` (returned by `GET /v1/administration/account` inside `AccountInfoMessage.AccountingSettings`) | response field | — | This is the account's configured default basis ("The default accounting basis.") — it is informational; it is **not** applied automatically to the two endpoints above, which still demand an explicit value. |

Those are the only three occurrences in the entire 2024-12 spec (verified by exhaustive scan of all parameters and all schema properties). Notably:
- `GET /v1/generalledger/transactions` has **no** basis parameter — the transaction store is basis-neutral; `Journal.Lines[].IsCashPosting` marks which lines participate in cash-basis reporting.
- No write endpoint takes a basis.
- `AccountingSettingsMessage` also carries the related fiscal context: `AccountingBookId` (int32), `DefaultBankAccountId` (int32), `TrustAccountWarning` enum verbatim `Off`, `ByProperty`, `ByRentalOwner`, `FiscalYearEndMonth` (int32), `FiscalYearEndDay` (int32).

---

## 9. Integrator trap summary

1. **No debit/credit flag on reads; flag-plus-positive-amount on writes.** Journal-entry writes use `PostingType: Debit|Credit` with positive `Amount`; every read model returns only signed `Amount`. Your sign-mapping layer is the highest-risk code you'll write.
2. **`IsCashAsset` is write-only; `IsActive`, `ExcludeFromCashBalances`, `IsBankAccount`, `Type`, `IsDefaultGLAccount` are read-only.** Don't design a two-way COA sync assuming field symmetry.
3. **One `Date` only.** There is no posting-date/transaction-date distinction anywhere in the GL API; lock periods, date filters, and basis calculations all key off the single `Date` field.
4. **Required filters make "give me everything" impossible.** `/v1/generalledger` and `/v1/generalledger/transactions` require `glaccountids` + `startdate` + `enddate` (the former also `accountingbasis`); balances require `accountingbasis` + `asofdate`. Full-ledger extraction = enumerate all GL account ids from `GET /v1/glaccounts` first and chunk date ranges.
5. **Incremental sync is `lastupdatedfrom/to` on `/generalledger/transactions` only**, and still requires a transaction-date window; deletions produce no events here.
6. **Journal entries can't span accounting entities; checks/deposits/bills can.** Choose the right write endpoint for inter-property activity.
7. **Enum drift is real:** 2025-07 SDK adds `TransactionType: ReversedEftRefund` and the `Application` object on GL transactions. Parse enums non-exhaustively.
8. **PUTs are full replacements** (GL accounts, journal entries, budgets) — always read-modify-write.
9. **Budget months are all-required on write**; budget property/fiscal-year are immutable.
10. **Lock periods are readable but not writable**, inclusive of the lock date, with per-property overrides and a user-id exemption list; pre-validate dates client-side to avoid opaque 422s.

---

## 10. Verified / Unverified

**Verified directly against the 2024-12 OpenAPI spec (`swagger.json`):**
- All endpoint paths, methods, response codes, and permission blocks in §2–§8.
- Every field, required-flag, length limit, and description quoted for: `GLAccountMessage`, `GLAccountPostMessage`, `GLAccountPutMessage`, `GLAccountBalanceMessage`, `GLAccountBalanceItemMessage`, `AccountingEntityMessage`, `AccountingEntitySaveMessage`, `AccountingEntityPatchMessage`, `GeneralLedgerMessage`, `GeneralLedgerEntryMessage`, `GeneralLedgerTransactionMessage`, `GeneralLedgerJournalMessage`, `GeneralLedgerJournalLineMessage`, `GeneralJournalEntryPostMessage`, `GeneralJournalEntryPutMessage`, `GeneralJournalEntryLineSaveMessage`, `AccountingLockPeriodMessage`, `LockPeriodSettingsGlobalMessage`, `LockPeriodSettingsOverridesMessage`, `BudgetMessage`, `BudgetDetailsMessage`, `BudgetMonthlyAmountsMessage`, `BudgetPostMessage`, `BudgetPutMessage`, `BudgetDetailsSaveMessage`, `BudgetMonthlyAmountsSaveMessage`, `AccountingSettingsMessage`, `PaymentDetailMessage`, `PayeeMessage`, `InternalTransactionStatusMessage`, `DepositDetailMessage`, `PaymentTransactionsMessage`, `UnitAgreementMessage`, `UnitEntityMessage`, `PropertyMessage`.
- All enum lists (Type, SubType, CashFlowClassification, AccountingEntityType, TransactionType ×23, PostingType, PaymentMethod, Payee Type, StartMonth, Accrual/Cash, entity-type filter enums per endpoint, TrustAccountWarning, UnitAgreement Type) — copied verbatim.
- The debits-must-equal-credits rule and ≥2-line rule (spec `Lines` description, POST and PUT).
- The exact three occurrences of accounting basis; absence of basis on transaction endpoints; absence of `PostingType` on read models; absence of `IsCashAsset` on the read model; absence of DELETE endpoints for GL accounts, journal entries, budgets; absence of a lock-period write endpoint.
- Auth header names and base URL.

**Verified against the 2025-07 Stainless SDK (newer surface):**
- `TransactionType` gains `ReversedEftRefund`; `GeneralLedgerTransaction` gains `Application { Id, Href }`. All other accounting-core shapes/params unchanged between 2024-12 and 2025-07.

**Inferred (reasoned from spec structure, flagged inline):**
- Type-from-SubType derivation; PUT full-replacement semantics; balances rows not auto-rolled-up into parents; `RentalOwner` filter = "properties owned by owner"; lock period applies to the transaction `Date`; `/v1/generalledger` nested-entry pagination behavior; budget month/year anchoring caveat.

**Conceptual (industry/Buildium product knowledge, NOT in the spec):**
- Natural-balance sign conventions in balances; trust-accounting rationale for accounting entities; 422 as the lock-period failure mode and lock-period enforcement details beyond the exemption-list text; `X-Total-Count` pagination header; risks of journal entries against bank GL accounts; deactivation of GL accounts being UI-only *as a workflow* (its API absence is verified).
