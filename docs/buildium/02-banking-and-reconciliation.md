<!--
Researched and verified against reference/openapi/buildium-openapi-v1.json
(Buildium OpenAPI 3.0, 261 paths / 410 operations / 436 schemas, 2024-12
snapshot), cross-checked against the 2025-07 Stainless-generated SDK.
Claims are tagged where they come from somewhere other than the spec.
-->

# Buildium REST API — Banking Reference

Source of truth: Buildium OpenAPI 3.0 spec (`swagger.json`, 2024-12 snapshot, info.version `v1`), cross-checked against the 2025-07 Stainless SDK (`wpm/package`). **All 42 endpoints under `/v1/bankaccounts` are covered.** Zero drift found between the 2024-12 spec and the 2025-07 SDK for this area (same schemas, same params, same bugs). Everything below is verified in the spec unless tagged `[conceptual — not in spec]`.

Conventions used here:
- **(R)** = listed in the schema's `required` array. Everything else optional/nullable.
- All money fields are `number` (double). All dates are `string` `YYYY-MM-DD` unless noted `date-time`.
- Standard list params on every collection GET: `orderby`, `offset` (default 0), `limit` (1–1000, default 50). Not repeated below unless the endpoint deviates.
- Standard error responses: 400, 401, 403, 404 (+415/422 on writes; 409 on reconciliation ops and check upload). Not repeated below.

## 0. The central accounting model: bank account = view onto a GL cash account

A Buildium bank account is **not** a separate ledger. Every bank account is backed by a general-ledger asset account (`BankAccountMessage.GLAccount`, a full `GLAccountMessage` with `IsBankAccount: true`, `Type: Asset`). All money movement — deposits, checks, withdrawals, transfers, EFTs — is recorded as **general-ledger journal entries** whose cash line posts to that GL account. The "bank transactions" endpoints (§7) are a filtered projection of GL transactions whose journal lines touch the bank's GL account; `BankAccountMessage.Balance` is the running GL balance of that account. This is why:
- Creating a bank account (POST) implicitly creates/links its GL account — you never supply a GLAccountId; `GLAccount` is response-only.
- Deposits/checks/withdrawals/transfers each carry an `AccountingEntity` (Rental / Association / Company) on every line: the *property-level* books the entry belongs to. One bank account typically holds funds for many properties; the entity on each line keeps per-property ledgers correct while the cash all sits in one GL cash account. `[conceptual — the mechanics of trust-accounting segregation are Buildium product behavior; the spec only shows the AccountingEntity fields]`
- The reconciliation lifecycle (§8) operates on those same GL-backed transactions (`ReconciliationStatus` lives on `BankAccountTransactionMessage`).

`GLAccountMessage` fields (as embedded in `BankAccountMessage.GLAccount`): `Id`, `AccountNumber`, `Name`, `Description`, `Type` enum `[Asset, Liability, Equity, Income, Expense]`, `SubType` enum `[CurrentAsset, FixedAsset, CurrentLiability, LongTermLiability, Equity, Income, NonOperatingIncome, OperatingExpenses, NonOperatingExpenses]`, `IsDefaultGLAccount`, `DefaultAccountName`, `IsContraAccount`, `IsBankAccount`, `CashFlowClassification` enum `[OperatingActivities, InvestingActivities, FinancingActivities]`, `ExcludeFromCashBalances`, `SubAccounts` (array of `GLAccountMessage`, one level deep), `IsActive`, `ParentGLAccountId`.

## 1. Bank accounts

### GET /v1/bankaccounts — "Retrieve all bank accounts"
Perm: `Accounting > Bank Accounts – View`. Returns `BankAccountMessage[]`.
Query params (all optional): `bankaccountstatus` enum `['Active', 'InActive']` (verbatim — note the capital A in `InActive`; unspecified = any status), `bankname` (contains-match), `routingnumbers` (array; contains-match), plus orderby/offset/limit.

### POST /v1/bankaccounts — "Create a bank account"
Perm: `Accounting > Banking – View Edit` (verbatim; the spec's permission blocks are inconsistent across this tag — `Bank Accounts`, `BankAccount`, `BankAccounts`, `Banking` all appear). Body `BankAccountPostMessage` (required: true). 201 → `BankAccountMessage`.

`BankAccountPostMessage` — required: `Name`, `BankAccountType`, `Country`:
| Field | Type | Notes |
|---|---|---|
| `Name` (R) | string | Bank account name. |
| `BankAccountType` (R) | enum `['Checking', 'Savings']` | Complete enum — those are the only two values in the API. |
| `Country` (R) | enum | Full ~230-value country enum (see below). |
| `Description` | string | |
| `AccountNumber` | string | Bank account number. |
| `RoutingNumber` | string | Spec: "If the bank is in Canada, the routing number should be provided as a zero followed by the three digit institution number, followed by the five digit transit number." (0 + III + TTTTT, 9 digits.) |
| `CheckPrintingInfo` | `CheckPrintingInfoPostMessage` | Optional on POST; see below for defaulting. |

There is **no** `IsActive`, `Balance`, `GLAccount`, or `ElectronicPayments` on POST/PUT — all are server-managed/read-only on the response message. There is no DELETE endpoint for bank accounts; the spec exposes no way to deactivate one via the API (no `IsActive` on `BankAccountPutMessage` either) — deactivation is UI-only. Flag: **you cannot flip Active/InActive through this API version.**

### GET /v1/bankaccounts/{bankAccountId} — "Retrieve a bank account"
Perm: View. 200 → `BankAccountMessage`.

### PUT /v1/bankaccounts/{bankAccountId} — "Update a bank account"
Perm: `Accounting > Banking – View Edit`. Body `BankAccountPutMessage` — required: `Name`, `BankAccountType`, `Country`, **`CheckPrintingInfo`** (the whole object becomes required on PUT, unlike POST). Same fields as POST otherwise, but `CheckPrintingInfo` is `CheckPrintingInfoPutMessage`.
Spec NOTE (verbatim, appears on **every** PUT in this area): "Any field not included in the update request will be set to either an empty string or `null` in the database depending on the field definition. The recommended workflow … is to execute a `GET` request for the resource you're about to update and then use this response to fill any of the fields that are not being updated." → **PUT is full-replace, not patch. Omitting `AccountNumber` on PUT blanks it.**

### `BankAccountMessage` (response)
| Field | Type | Notes |
|---|---|---|
| `Id` | int32 | |
| `GLAccount` | `GLAccountMessage` | Read-only; the backing GL cash account (§0). |
| `CheckPrintingInfo` | `CheckPrintingInfoMessage` | |
| `ElectronicPayments` | `ElectronicPaymentsMessage` | Read-only — not present on POST/PUT messages at all. |
| `Name`, `Description` | string | |
| `BankAccountType` | **plain string** | Description says "Values are `Checking` or `Savings`" but the response property has **no enum constraint** (the POST/PUT ones do). Don't code an exhaustive switch. |
| `Country` | country enum | |
| `AccountNumber` | string | **Masked** in responses. |
| `AccountNumberUnmasked` | string | Unmasked bank account number — returned as a separate property. Treat as sensitive; the spec does not document any extra permission gate for it. |
| `RoutingNumber` | string | Returned in full (not masked). |
| `IsActive` | boolean | "Bank Account Status" — read-only. |
| `Balance` | number | "Bank Account balance" — read-only, GL-derived. |

### `CheckPrintingInfoMessage` / `...PostMessage` / `...PutMessage` — every field
Same 15 properties on all three variants:
- `EnableRemoteCheckPrinting` boolean — (R on Put)
- `EnableLocalCheckPrinting` boolean — (R on Put)
- `CheckLayoutType` enum (R on Put), values verbatim: `['Voucher1StubBottomMemo1Signature', 'Voucher2StubBottomMemo1Signature', 'Voucher2StubBottomMemo2Signatures', 'Voucher2StubTopMemo', 'Voucher2StubsPrePrintedLayout']`. Post variant: "Defaults to `Voucher2StubsPrePrintedLayout` if not specified."
- `SignatureHeading` string — Post variant: "Defaults to \"VOID AFTER 90 DAYS\" if not specified."
- `FractionalNumber` string — "The fractional form of the routing number. Typically is used to identify the bank of the check in cases where the MICR is unreadable."
- `BankInformationLine1`…`BankInformationLine5` string
- `CompanyInformationLine1`…`CompanyInformationLine5` string — Post variant: Line1 "Defaults to the company name from the account if not specified", Lines2–5 default to the company address.
PutMessage required set: `['CheckLayoutType', 'EnableLocalCheckPrinting', 'EnableRemoteCheckPrinting']` — so a bank-account PUT must always re-send at least these three inside `CheckPrintingInfo`.

### `ElectronicPaymentsMessage` (read-only) — every field
`DebitTransactionLimit`, `CreditTransactionLimit`, `DebitMonthlyLimit` (desc says "Monthly debt limit" — sic), `CreditMonthlyLimit`, **`ResidentEFTConvienceFeeAmount`** (misspelled property name, verbatim — "Convience" not "Convenience"; persists in the 2025-07 SDK, so serialize it exactly), `ResidentCreditCardConvenienceFeeAmount` (this one is spelled correctly), `CreditCardServiceFeePercentage`, `IsCreditCardServiceFeePaidByResident`.

### Country enum (shared verbatim by `BankAccountMessage.Country`, `BankAccountPostMessage.Country`, `BankAccountPutMessage.Country`)
PascalCase, no spaces, includes territories and disputed areas:
`Afghanistan, Akrotiri, Albania, Algeria, AmericanSamoa, Andorra, Angola, Anguilla, Antarctica, AntiguaandBarbuda, Argentina, Armenia, Aruba, AshmoreandCartierIslands, Australia, Austria, Azerbaijan, Bahamas, Bahrain, Bangladesh, Barbados, BassasdaIndia, Belarus, Belgium, Belize, Benin, Bermuda, Bhutan, Bolivia, BosniaandHerzegovina, Botswana, BouvetIsland, Brazil, BritishIndianOceanTerritory, BritishVirginIslands, Brunei, Bulgaria, BurkinaFaso, Burma, Burundi, Cambodia, Cameroon, Canada, CapeVerde, CaymanIslands, CentralAfricanRepublic, Chad, Chile, China, ChristmasIsland, ClippertonIsland, CocosIslands, Colombia, Comoros, DemocraticRepublicOfTheCongo, RepublicOfTheCongo, CookIslands, CoralSeaIslands, CostaRica, CotedIvoire, Croatia, Cuba, Cyprus, CzechRepublic, Denmark, Dhekelia, Djibouti, Dominica, DominicanRepublic, Ecuador, Egypt, ElSalvador, EquatorialGuinea, Eritrea, Estonia, Ethiopia, EuropaIsland, FalklandIslands, FaroeIslands, Fiji, Finland, France, FrenchGuiana, FrenchPolynesia, FrenchSouthernandAntarcticLands, Gabon, Gambia, GazaStrip, Georgia, Germany, Ghana, Gibraltar, GloriosoIslands, Greece, Greenland, Grenada, Guadeloupe, Guam, Guatemala, Guernsey, Guinea, GuineaBissau, Guyana, Haiti, HeardIslandandMcDonaldIslands, VaticanCity, Honduras, HongKong, Hungary, Iceland, India, Indonesia, Iran, Iraq, Ireland, IsleofMan, Israel, Italy, Jamaica, JanMayen, Japan, Jersey, Jordan, JuandeNovaIsland, Kazakhstan, Kenya, Kiribati, NorthKorea, SouthKorea, Kuwait, Kyrgyzstan, Laos, Latvia, Lebanon, Lesotho, Liberia, Libya, Liechtenstein, Lithuania, Luxembourg, Macau, Macedonia, Madagascar, Malawi, Malaysia, Maldives, Mali, Malta, MarshallIslands, Martinique, Mauritania, Mauritius, Mayotte, Mexico, Micronesia, Moldova, Monaco, Mongolia, Montserrat, Morocco, Mozambique, Namibia, Nauru, NavassaIsland, Nepal, Netherlands, NetherlandsAntilles, NewCaledonia, NewZealand, Nicaragua, Niger, Nigeria, Niue, NorfolkIsland, NorthernMarianaIslands, Norway, Oman, Pakistan, Palau, Panama, PapuaNewGuinea, ParacelIslands, Paraguay, Peru, Philippines, PitcairnIslands, Poland, Portugal, PuertoRico, Qatar, Reunion, Romania, Russia, Rwanda, SaintHelena, SaintKittsandNevis, SaintLucia, SaintPierreandMiquelon, SaintVincentandtheGrenadines, Samoa, SanMarino, SaoTomeandPrincipe, SaudiArabia, Senegal, SerbiaandMontenegro, Seychelles, SierraLeone, Singapore, Slovakia, Slovenia, SolomonIslands, Somalia, SouthAfrica, SouthGeorgiaandtheSouthSandwichIslands, Spain, SpratlyIslands, SriLanka, Sudan, Suriname, Svalbard, Swaziland, Sweden, Switzerland, Syria, Taiwan, Tajikistan, Tanzania, Thailand, TimorLeste, Togo, Tokelau, Tonga, TrinidadandTobago, TromelinIsland, Tunisia, Turkey, Turkmenistan, TurksandCaicosIslands, Tuvalu, Uganda, Ukraine, UnitedArabEmirates, UnitedKingdom, UnitedStates, Uruguay, Uzbekistan, Vanuatu, Venezuela, Vietnam, VirginIslands, WakeIsland, WallisandFutuna, WestBank, WesternSahara, Yemen, Zambia, Zimbabwe`

### Accounting-entity sub-objects (used everywhere below)
- `AccountingEntitySaveMessage` (write) — required `Id`, `AccountingEntityType`; enum `['Association', 'Rental', 'Company']`; optional `UnitId`. Checks and transfers use their own structurally identical clones (`BankAccountCheckAccountingEntitySaveMessage`, `BankAccountTransferAccountingEntitySaveMessage`) with the same enum and required set.
- `AccountingEntityMessage` (read) — `Id`, `AccountingEntityType` (same enum), `Href`, `Unit` (`UnitEntityMessage`: `Id`, `Href`).

## 2. Deposits (draw down undeposited funds)

A deposit is a batch bank credit whose contents come from two sources: (a) **already-recorded payment transactions sitting in undeposited funds** — referenced by `PaymentTransactionIds`; and (b) **ad-hoc `Lines`** posted directly to a GL account. `TotalAmount` on the response is "Sum of all `Journal.Lines.Amount` entries in the deposit" (read-only; never sent).

### GET /v1/bankaccounts/{bankAccountId}/undepositedfunds — "Retrieve all undeposited funds"
Perm: View. 200 → `UndepositedFundsMessage[]`. No date filters — only orderby/offset/limit.
`UndepositedFundsMessage` has exactly one property: `GeneralLedgerTransaction` (`GLTransactionMessageV1`): `Id` (int32), `Amount`, `CheckNumber`, `EntryDate`, `Memo`. **The `Id` here is the payment-transaction id you pass in `BankAccountDepositPostMessage.PaymentTransactionIds`.** Undeposited funds are lease/association/owner payments etc. recorded to the "Undeposited funds" holding account and not yet swept into a bank account; posting a deposit that references them moves them from the holding account into the bank's GL account `[conceptual framing — the spec verifies the id linkage and field names, not the holding-account narrative]`.

### GET /v1/bankaccounts/{bankAccountId}/deposits — "Retrieve all deposits"
Perm: `Accounting > BankAccount – View` (+ `General Ledger Transactions – View` required for deposits associated with a Company). Query: **`startdate` (REQUIRED)**, **`enddate` (REQUIRED)** (YYYY-MM-DD, records on/after / on/before), orderby/offset/limit. 200 → `BankAccountDepositMessage[]`.

### POST /v1/bankaccounts/{bankAccountId}/deposits — "Create a deposit"
Perm: `Bank Accounts – View Edit`. Body `BankAccountDepositPostMessage`, required: **`EntryDate` only**.
| Field | Req | Notes |
|---|---|---|
| `EntryDate` | R | Date the deposit was recorded. |
| `Memo` | — | |
| `Lines` | — | `BankAccountDepositLineSaveMessage[]` — ad-hoc lines. |
| `PaymentTransactionIds` | — | int[] — "payment transaction identifiers that were included in this deposit transaction" (ids from undepositedfunds). |
Schema-level, both `Lines` and `PaymentTransactionIds` are optional and a deposit with neither passes validation of the shape; expect a 422 server-side for an empty deposit `[conceptual — spec does not state the empty-deposit rule]`.

`BankAccountDepositLineSaveMessage` — **spec lists NO required fields** (unlike check lines): `GLAccountId` (int32), `AccountingEntity` (`AccountingEntitySaveMessage`), `Memo`, `ReferenceNumber`, `Amount`. In practice `GLAccountId`/`Amount`/`AccountingEntity` are functionally necessary; the required-array omission is a spec laxity — checks' line message marks the same three required. Integrator note: don't rely on the schema to validate deposit lines.

### GET /v1/bankaccounts/{bankAccountId}/deposits/{depositId} → `BankAccountDepositMessage`
`BankAccountDepositMessage`: `Id`, `EntryDate`, `Memo`, `TotalAmount` (read-only sum), `Lines` (`BankAccountDepositLineMessage[]`: `Id`, `AccountingEntity` (read msg), `GLAccountId`, `Memo`, `ReferenceNumber`, `Amount`), `PaymentTransactionIds` (int[]).

### PUT /v1/bankaccounts/{bankAccountId}/deposits/{depositId}
Body `BankAccountDepositPutMessage` — required: **`EntryDate` AND `Lines`** (stricter than POST; `PaymentTransactionIds` is *not even a property* of the PUT message — you cannot change which undeposited payments are in a deposit via PUT; only `EntryDate`, `Memo`, `Lines`). Full-replace semantics (see PUT note in §1) apply to the ad-hoc lines: send the complete final `Lines` array.

## 3. Quick deposits (book directly; do NOT touch undeposited funds)

A quick deposit is a single-amount bank credit with an **offsetting GL account** — one debit to the bank's cash account, one credit to `OffsetGLAccountId`, tied to one `AccountingEntity`. It has no lines and no `PaymentTransactionIds`: it never draws from, and never clears, undeposited funds. Spec description of `OffsetGLAccountId` (verbatim): "The offsetting general ledger account acts as a label for this deposit. For instance, if you're depositing money collected from a washing machine, you might select the \"Laundry income\" account."

**When to use which:** use a **deposit** (§2) when sweeping recorded resident/owner payments out of undeposited funds into the bank (or batching multiple GL lines); use a **quick deposit** for miscellaneous income that has no prior receipt recorded anywhere (laundry coins, refunds received, interest) and should hit income directly. If you quick-deposit money that was *also* recorded as a resident payment, you double-count income and the payment stays stuck in undeposited funds `[conceptual — accounting consequence, not stated in spec]`.

### GET /v1/bankaccounts/{bankAccountId}/quickdeposits
Perm: `BankAccount – View`. Query: `startdate` (REQUIRED), `enddate` (REQUIRED), orderby/offset/limit. 200 → `BankAccountQuickDepositMessage[]`.

### POST /v1/bankaccounts/{bankAccountId}/quickdeposits · PUT /v1/bankaccounts/{bankAccountId}/quickdeposits/{quickDepositId}
Both use the **same body schema** `BankAccountQuickDepositSaveMessage` (a shared `requestBodies` component — POST and PUT are wire-identical):
| Field | Req | Notes |
|---|---|---|
| `EntryDate` | R | |
| `OffsetGLAccountId` | R | int32; the "label" account. |
| `Amount` | R | "Amount to be deposited." |
| `AccountingEntity` | R | `AccountingEntitySaveMessage` (Id+Type required; enum Association/Rental/Company; optional UnitId). |
| `Memo` | — | |
201/200 → `BankAccountQuickDepositMessage`: `Id`, `EntryDate`, `Memo`, `TotalAmount` (note: response says `TotalAmount`, request says `Amount`), `AccountingEntity` (read msg), `OffsetGLAccountId`.

### GET /v1/bankaccounts/{bankAccountId}/quickdeposits/{quickDepositId} → `BankAccountQuickDepositMessage`.

## 4. Withdrawals

Mirror image of a quick deposit: single debit against the bank account with an offsetting GL account. `OffsetGLAccountId` desc (verbatim): "The offsetting general ledger account acts as a label for this withdrawal. For instance, if you're withdrawing money due to a bank fee, you might select the \"Bank fees\" expense account."

### GET /v1/bankaccounts/{bankAccountId}/withdrawals — `startdate` (REQUIRED), `enddate` (REQUIRED), orderby/offset/limit → `BankAccountWithdrawalMessage[]`.
### POST .../withdrawals · PUT .../withdrawals/{withdrawalId}
Shared body schema `BankAccountWithdrawalSaveMessage` (same for POST and PUT):
`EntryDate` (R), `OffsetGLAccountId` (R), `Amount` (R), `AccountingEntity` (R, `AccountingEntitySaveMessage`), `Memo`.
Response `BankAccountWithdrawalMessage`: `Id`, `EntryDate`, `Memo`, `TotalAmount` (again: request `Amount` → response `TotalAmount`), `AccountingEntity`, `OffsetGLAccountId`.
### GET .../withdrawals/{withdrawalId} → `BankAccountWithdrawalMessage`.

## 5. Transfers

Moves money between two Buildium bank accounts (both GL cash accounts), tagged to one accounting entity.

**Direction semantics:** the `{bankAccountId}` in the path is the **source** (the account money leaves); `TransferToBankAccountId` in the body is the **destination** ("Bank account identifier the money will be transferred to"). Amounts are entered positive; there is no sign convention in the payload — direction is entirely structural (path = from, body = to). On the source account's transaction list the transfer reduces `Balance`; on the destination's it increases it `[conceptual — the reduce/increase rendering is GL behavior, not spelled out in the spec]`.

### GET /v1/bankaccounts/{bankAccountId}/transfers — `startdate` (REQUIRED), `enddate` (REQUIRED), orderby/offset/limit → `BankAccountTransferMessage[]`. Lists transfers recorded on this account.
### POST .../transfers · PUT .../transfers/{transferId}
Shared body `BankAccountTransferSaveMessage` (same schema for POST and PUT):
| Field | Req | Notes |
|---|---|---|
| `EntryDate` | R | |
| `TransferToBankAccountId` | R | int32, destination account. |
| `TotalAmount` | R | "Total amount to transfer." (Here the request field IS `TotalAmount`, unlike withdrawals/quick deposits which use `Amount`.) |
| `AccountingEntity` | R | `BankAccountTransferAccountingEntitySaveMessage` — Id (R), AccountingEntityType (R) enum `['Association', 'Rental', 'Company']`, UnitId. |
| `Memo` | — | |
201/200 → `BankAccountTransferMessage`: `Id`, `EntryDate`, `Memo`, `AccountingEntity` (read msg; its description says "…to associate with the withdrawal" — copy-paste artifact in the spec), `TotalAmount`, `TransferToBankAccountId`.

### GET /v1/bankaccounts/{bankAccountId}/transfers/{transferId} — **SPEC BUG**
The declared 200 schema is **`BankAccountMessage`** (a bank account!), not `BankAccountTransferMessage`. This is plainly wrong but it is what the spec says, and the 2025-07 Stainless SDK faithfully reproduces it (`retrieve(): APIPromise<BankaccountsAPI.Account>`). The live API presumably returns the transfer JSON `[conceptual — cannot verify without a live call]`; typed clients generated from the spec will mis-type this response. Workaround: deserialize this one endpoint untyped, or use the list endpoint.

## 6. Checks

A check is a multi-line disbursement to a payee, printed or recorded, debiting expense/liability GL accounts per line and crediting the bank's cash account.

### GET /v1/bankaccounts/{bankAccountId}/checks — `startdate` (REQUIRED), `enddate` (REQUIRED), orderby/offset/limit → `BankAccountCheckMessage[]`. Perm: `Bank Accounts – View` + `General Ledger Transactions – View` "(Required for checks associated with a Company)".
### POST .../checks — body `BankAccountCheckPostMessage` → 201 `BankAccountCheckMessage`.
### GET .../checks/{checkId} → `BankAccountCheckMessage`.
### PUT .../checks/{checkId} — body `BankAccountCheckPutMessage` (identical shape to Post) → 200. Full-replace warning applies (omit `CheckNumber` ⇒ it's blanked).

`BankAccountCheckPostMessage` / `PutMessage` — required: `Payee`, `EntryDate`, `Lines`:
| Field | Req | Notes |
|---|---|---|
| `Payee` | R | `BankAccountCheckPayeeSaveMessage`: `Id` (R, "payee user identifier"), `Type` (R) enum **`['Vendor', 'RentalOwner']`** — complete enum verbatim. **Tenants/staff/etc. are NOT valid check payees** in this API (compare `PayeeMessage.Type` on bank transactions, §7, which has six values — that's for reading who money went to, not for writing checks). |
| `CheckNumber` | — | Free string. Not auto-assigned by the schema; if omitted the check is recorded without a number (Buildium can assign numbers at print time) `[conceptual — print-time assignment is product behavior]`. |
| `EntryDate` | R | Date the check was recorded. |
| `Memo` | — | |
| `Lines` | R | `BankAccountCheckLineSaveMessage[]` |

`BankAccountCheckLineSaveMessage` — required: `GLAccountId`, `AccountingEntity`, `Amount`:
`GLAccountId` (R, "GL account identifier under which the line item amount will be recorded"), `AccountingEntity` (R, `BankAccountCheckAccountingEntitySaveMessage`: Id (R), AccountingEntityType (R) enum `['Association', 'Rental', 'Company']`, UnitId), `Memo`, `ReferenceNumber`, `Amount` (R).

`BankAccountCheckMessage` (read): `Id`, `Payee` (`BankAccountCheckPayeeMessage`: `Id`, `Type` enum `['Vendor', 'RentalOwner']`, `Href`), `CheckNumber`, `EntryDate`, `Memo`, `TotalAmount` ("Sum of all `Journal.Lines.Amount` entries in the check" — read-only), `Lines` (`BankAccountCheckLineMessage[]`: `Id`, `GLAccountId`, `AccountingEntity` (read msg), `Memo`, `ReferenceNumber`, `Amount`).
(The generated-docs model named `BankAccountCheckMessagePayee` is the SDK's alias for `BankAccountCheckPayeeMessage`; the spec schema names are as given here.)

### Check files (the only file sub-resource in banking)
- `GET /v1/bankaccounts/{bankAccountId}/checks/{checkId}/files` → `BankAccountCheckFileMessage[]` (metadata only). Fields: `Id`, `Title`, `PhysicalFileName` ("Physical name of the file on the server"), `Size` (int64, **kilobytes**), `ContentType` (MIME), `UploadedDateTime` (date-time). Supports orderby/offset/limit.
- `GET .../files/{fileId}` → `BankAccountCheckFileMessage`.
- `DELETE .../files/{fileId}` → **204 No Content**. Perm: `Accounting > BankAccounts – View Edit Delete`. Irreversible.
- `POST .../files/{fileId}/downloadrequests` → 201 `FileDownloadMessage`: single field `DownloadUrl` — "A transient URL that can be used to download the requested file. This URL expires after 5 minutes." Note it's a POST that creates a short-lived grant, not a GET.
- `POST .../files/uploadrequests` → see §9.

## 7. Bank transactions (read-only projection of the GL)

### GET /v1/bankaccounts/{bankAccountId}/transactions — "Retrieve all transactions"
Perm: `Bank Accounts – View`. Spec note (verbatim): "When using the `orderby` query string parameter, the only supported parameter is `EntryDate`."
Query params — complete list:
| Param | Req | Notes |
|---|---|---|
| `startdate` | **REQUIRED** | recorded on/after, YYYY-MM-DD |
| `enddate` | **REQUIRED** | recorded on/before |
| `selectionentityid` | — | int; "Filters results to any transaction containing journal lines for an entity associated with the specified entity id value. The id must be of the type specified in SelectionEntityType." |
| `selectionentitytype` | — | enum `['Company', 'Rental', 'RentalOwner', 'Association']` (note: includes `RentalOwner`, which the write-side entity enums do not). |
| `orderby` / `offset` / `limit` | — | orderby: `EntryDate` only. |
**There are no `lastupdatedfrom`/`lastupdatedto` params on bank transactions** in either the 2024-12 spec or the 2025-07 SDK (unlike `/v1/generalledger/transactions`, which filters by GL account + date). Incremental sync must be done by `EntryDate` windows; there is no updated-since cursor here.

### GET /v1/bankaccounts/{bankAccountId}/transactions/{transactionId} → `BankAccountTransactionMessage`.

`BankAccountTransactionMessage` — every field:
- `Id` int32
- `EntryDate` date
- `TransactionType` enum, 23 values verbatim: `['Bill', 'Check', 'Charge', 'Payment', 'Credit', 'Refund', 'ApplyDeposit', 'ElectronicFundsTransfer', 'Other', 'Deposit', 'GeneralJournalEntry', 'OwnerContribution', 'ReversePayment', 'ReverseElectronicFundsTransfer', 'VendorCredit', 'RentalApplicationFeePayment', 'ReverseRentalApplicationFeePayment', 'ReverseOwnerContribution', 'VendorRefund', 'UnreversedPayment', 'UnreversedElectronicFundsTransfer', 'UnreversedOwnerContribution', 'UnreversedRentalApplicationFeePayment']`
- `CheckNumber` string
- `Memo` string
- `Amount` number — total amount
- `ReconciliationStatus` enum `['Unknown', 'UnReconciled', 'Cleared', 'Reconciled']` (note internal capital R in `UnReconciled`) — this is the linkage to §8: clearing/finalizing a reconciliation mutates this field on the transaction.
- `PaidBy` `PaidByMessage[]` — `{AccountingEntity (read msg), Amount}` per payer entity.
- `PaidTo` `PayeeMessage[]` — `{Id, Name, Type enum ['Tenant', 'AssociationTenant', 'AssociationOwner', 'RentalOwner', 'Vendor', 'Staff'], Href}`.
- `Balance` number — "The bank account balance after this transaction was applied" (running balance; only meaningful in EntryDate order).

Relation to GL: these are the same underlying journal transactions served by `/v1/generalledger/transactions` (`GeneralLedgerTransactionMessage`), filtered to the bank's GL account and flattened for banking use (running balance, paid-by/paid-to, reconciliation status). Deposits made from undeposited funds surface in GL transactions with a `DepositDetails` object (`GeneralLedgerTransactionMessageDepositDetails` / `DepositDetailMessage`: `BankGLAccountId`, `PaymentTransactions[] {Id, AccountingEntity, Amount}`) — the GL-side mirror of `PaymentTransactionIds`. Bank-transaction ids are the ids used by the reconciliation clear/unclear requests (§8).

## 8. Reconciliation lifecycle (ordered workflow)

Global preconditions, stated on every one of the 10 reconciliation operations (verbatim): reconciliations "can only be created/retrieved/updated/cleared/un-cleared/finalized for bank accounts that are **not linked externally**" — an account linked to a live bank feed cannot be reconciled through the API at all. Every reconciliation op also carries a 409 response ("There is a request conflict with the current state of the target resource") — expect 409 when acting on a finished reconciliation or creating a duplicate pending one.

`BankAccountReconciliationMessage` (returned by steps 1, 2, 3) is minimal — exactly three fields: `Id` (int32), `IsFinished` (boolean, "Indicates if reconciliation is completed"), `StatementEndingDate` (date). All balance detail lives on the separate balances sub-resource. **Spelling note:** the property names in this spec snapshot are spelled **correctly** — `TotalChecksAndWithdrawals`, `TotalDepositsAndAdditions` — in all reconciliation schemas, and the 2025-07 SDK agrees. The historically-reported misspelling `TotalCheksAndWithdrawals` does NOT appear anywhere in this spec; also note the second field is "…AndAdditions", **not** "…AndCredits". Serialize exactly as shown below.

**Step 1 — create a pending reconciliation.**
`POST /v1/bankaccounts/{bankAccountId}/reconciliations` — body `BankPendingReconciliationPostMessage`:
| Field | Req | Notes |
|---|---|---|
| `StatementEndingDate` | R | "End date for the reconciliation statement period. The date must be formatted as YYYY-MM-DD." |
| `EndingBalance` | R | "Ending balance of the pending reconciliation." |
| `TotalChecksAndWithdrawals` | — | "Sum of all checks and withdrawals for the reconciliation." |
| `TotalDepositsAndAdditions` | — | "Sum of all deposits and additions for the reconciliation." |
201 → `BankAccountReconciliationMessage` (`IsFinished: false`). Keep the `Id`.

**Step 2 — read/adjust the reconciliation window.**
`GET /v1/bankaccounts/{bankAccountId}/reconciliations` (list; only orderby/offset/limit — no filters) and `GET .../reconciliations/{reconciliationId}` → `BankAccountReconciliationMessage`.
`PUT .../reconciliations/{reconciliationId}` — body `BankReconciliationPutMessage` with exactly ONE property: `StatementEndingDate` (R). That is the only thing PUT can change; balances have their own PUT.

**Step 3 — read/set the statement balances.**
`GET .../reconciliations/{reconciliationId}/balances` → `BankAccountReconciliationBalanceMessage`:
- `Difference` number — "Difference between beginning balance and ending balance of the reconciliation" (in practice the statement-vs-cleared gap you drive to zero; the spec description is loose).
- `StatementBalance` (`BankReconciliationStatementBalanceMessage`): `TotalChecksAndWithdrawals`, `TotalDepositsAndAdditions`, `EndingBalance`, `BeginningBalance` — what the paper statement says.
- `ClearedBalance` (`BankReconciliationClearedBalanceMessage`): same four fields — what your cleared-in-Buildium transactions add up to. Read-only; changes as you clear/unclear.
`PUT .../reconciliations/{reconciliationId}/balances` — body `BankAccountReconciliationBalancePutMessage`, ALL THREE required: `TotalChecksAndWithdrawals` (R), `TotalDepositsAndAdditions` (R), `EndingBalance` (R). This sets the **statement** side (there is no writable BeginningBalance — it carries over from the prior reconciliation `[conceptual]`). 200 → the full balance message.

**Step 4 — clear transactions.**
`POST .../reconciliations/{reconciliationId}/cleartransactionsrequest` — body `BankReconciliationClearTransactionsPostMessage`: `TransactionIds` (R, int[]) — "The transaction identifiers to clear for the reconciliation". **204 No Content.** Marks those bank transactions `Cleared`; `ClearedBalance` recomputes. Ids come from §7 or step 6's listing.

**Step 5 — un-clear (undo) as needed.**
`POST .../reconciliations/{reconciliationId}/uncleartransactionsrequest` — body `BankReconciliationUnclearTransactionsPostMessage`: `TransactionIds` (R, int[]). 204. Reverses step 4 for the listed ids.

**Step 6 — audit the workspace.**
`GET .../reconciliations/{reconciliationId}/transactions` → `BankAccountReconciliationTransactionMessage[]`. Spec (verbatim): "Retrieves all transactions, both cleared and uncleared, **up to the Statement Ending Date** of the related reconciliation. This is true for pending and completed reconciliations." Fields: `Id`, `EntryDate`, `TotalAmount`, `ReconciliationStatus` enum `['Unknown', 'UnReconciled', 'Cleared', 'Reconciled']`, `TransactionType` (same 23-value enum as §7), `Memo`, `PaymentMethod` enum `['None', 'Check', 'Cash', 'MoneyOrder', 'CashierCheck', 'DirectDeposit', 'CreditCard', 'ElectronicPayment', 'RetailCash']`, `CheckNumber`, `PayeeUserId` (int32).

**Step 7 — finalize.**
`POST .../reconciliations/{reconciliationId}/finalizerequest` — "Finalize a **manual** reconciliation". **No request body.** 204 No Content; 404 text here is specific: "The specified bank account or reconciliation could not be found." Effect: `IsFinished` → `true`; cleared transactions move `Cleared` → `Reconciled` `[conceptual — status promotion inferred from the ReconciliationStatus enum; the spec does not narrate it]`. **Irreversible via the API**: there is no un-finalize/reopen/delete endpoint for reconciliations. After finalize, expect 409s on clear/unclear/balance-PUT for that reconciliation. Drive `Difference` to 0 before finalizing — the spec does not document whether the server enforces a zero difference, so treat a non-zero finalize as undefined behavior.

## 9. The upload/download request pattern (presigned S3 two-step)

This pattern appears on check files here and recurs across the API (tasks, leases, rental owner requests, files, etc.). Concretely, for checks:

**Upload — Step 1 (metadata):** `POST /v1/bankaccounts/{bankAccountId}/checks/{checkId}/files/uploadrequests` with body `FileNamePostMessage`: `FileName` (R, ≤255 chars). Perm: `Accounting > Checks – View Edit`. 201 → `FileUploadTicketMessage`:
- `BucketUrl` — "AWS S3 Bucket Url" (the presigned POST target)
- `FormData` — object of key/value pairs ("AWS Meta Data": policy, signature, key, etc.)
- `PhysicalFileName` — the server-side name your file will get.
Spec warnings (verbatim): "The response data will **expire after 5 minutes**. The file metadata will not be saved in the Buildium system if step 2 of this process is not completed successfully."

**Upload — Step 2 (binary):** POST to `BucketUrl` as `multipart/form-data`:
1. copy every `FormData` pair into the form **"in the order they were received in the response"** (ordering is mandated by the spec);
2. append the binary under a form key named `file` — "This must be the **last** field in the form-data list";
3. success = **204 No Content** from S3; failures are AWS S3 REST errors, not Buildium `ApiErrorResponse`s.

**Getting the file id:** the upload flow never returns a Buildium file id. Spec (verbatim): "To retrieve the file identifier, call `/v1/files` and pass the `PhysicalFileName` value received from the response of this endpoint into the `physicalfilenames` query parameter." (Or re-list `GET .../checks/{checkId}/files` and match `PhysicalFileName`.)

**Download:** `POST .../files/{fileId}/downloadrequests` → 201 `FileDownloadMessage{DownloadUrl}`; URL expires after 5 minutes. GET the URL directly (unauthenticated, presigned).

## Integrator traps — consolidated
1. **PUT = destructive full replace** on every banking resource: unsent fields are nulled/blanked. Always GET → merge → PUT.
2. **`GET /transfers/{transferId}` response schema is `BankAccountMessage`** — a spec bug reproduced by generated SDKs (incl. 2025-07). Deserialize manually.
3. **Finalized reconciliations are immutable**; no un-finalize/reopen/delete endpoints. Reconciliation endpoints 409 on state conflicts and reject externally-linked (bank-feed) accounts entirely.
4. **Misspelled/irregular property names to serialize verbatim:** `ResidentEFTConvienceFeeAmount` (ElectronicPayments), enum values `InActive` and `UnReconciled`. The reconciliation totals are `TotalChecksAndWithdrawals` / `TotalDepositsAndAdditions` (correctly spelled; "Additions" not "Credits") in this spec version.
5. **Check payee `Type` is only `Vendor` | `RentalOwner`** — you cannot write a check to a tenant/staff via this endpoint, even though bank-transaction `PaidTo.Type` reads six entity types.
6. **No incremental-sync params on bank transactions** (`lastupdatedfrom/to` absent); `startdate`+`enddate` are REQUIRED on transactions, checks, deposits, quick deposits, transfers, withdrawals lists; `orderby` on transactions supports `EntryDate` only.
7. **Request `Amount` vs response `TotalAmount`** asymmetry on quick deposits and withdrawals (transfers use `TotalAmount` both ways). Deposit/check `TotalAmount` is server-computed — never send it.
8. **Deposit PUT cannot modify `PaymentTransactionIds`** (not in the PUT schema) and requires `Lines`; deposit POST requires only `EntryDate`; deposit lines have no schema-required fields (server validates instead).
9. **Bank account activation (`IsActive`) is read-only**; no API deactivation. `ElectronicPayments` and `GLAccount` are read-only. `AccountNumberUnmasked` exposes the full account number — handle as sensitive.
10. **File upload:** 5-minute ticket expiry, FormData order preserved, `file` last, id retrieved out-of-band via `/v1/files?physicalfilenames=`. `DELETE` of a check file is immediate and irreversible (204).
11. POST/PUT pairs for quick deposits, withdrawals and transfers share one body schema (`...SaveMessage`) — identical required sets on create and update.

## Verified / Unverified

**Verified against swagger.json (2024-12) and confirmed unchanged in the 2025-07 SDK:**
- All 42 endpoint paths/methods, permissions, query params (incl. required `startdate`/`enddate`), request/response schemas, and status codes listed above.
- Every enum enumerated above verbatim: `BankAccountType` (2), Country (~230), `bankaccountstatus` (2), check payee `Type` (2), accounting entity types (3), `selectionentitytype` (4), `TransactionType` (23), `ReconciliationStatus` (4), `PaymentMethod` (9), `PaidTo.Type` (6), `CheckLayoutType` (5), GL `Type`/`SubType`/`CashFlowClassification`.
- All required-field sets; the shared request-body components; the transfer-GET response-schema bug; the `ResidentEFTConvienceFeeAmount` misspelling; correct spelling of `TotalChecksAndWithdrawals`/`TotalDepositsAndAdditions`; absence of `lastupdatedfrom/to`, of reconciliation delete/reopen, of bank-account DELETE, and of `IsActive` on writes; the file upload two-step contract text (5-min expiry, FormData ordering, `file` last, `/v1/files?physicalfilenames=` lookup); "not linked externally" restriction on all reconciliation ops; undeposited-funds message shape and the `PaymentTransactionIds` linkage.

**Unverified / conceptual (labeled inline):** the undeposited-funds holding-account narrative; double-count risk of quick-depositing recorded payments; server behavior on empty deposits and non-zero-difference finalize; `Cleared`→`Reconciled` promotion on finalize; beginning-balance carryover; check-number assignment at print time; trust-accounting rationale for per-line entities; what the live API actually returns for `GET /transfers/{transferId}`. Live-call verification was not possible (developer.buildium.com blocked by egress proxy; no API credentials in session).
