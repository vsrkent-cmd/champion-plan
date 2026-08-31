<!--
Researched and verified against reference/openapi/buildium-openapi-v1.json
(Buildium OpenAPI 3.0, 261 paths / 410 operations / 436 schemas, 2024-12
snapshot), cross-checked against the 2025-07 Stainless-generated SDK.
Claims are tagged where they come from somewhere other than the spec.
-->

# Buildium REST API — Operational Domain Model (rentals, leases, tenants, associations, tasks, vendors, files, comms)

Source of truth: Buildium OpenAPI 3.0 spec, 2024-12 snapshot (261 paths, 436 schemas) at
`scratchpad/leadsimple-buildium/bin/swagger.json`, cross-checked against the 2025-07 SDK (`scratchpad/wpm/package/`).
All enum values, required flags, and field names below are verbatim from the spec. Anything not in the spec is tagged
`[conceptual — not in spec]`. Accounting/ledger endpoints themselves (charges, payments, bills, bank accounts, GL) are
owned by the accounting doc; each entity here states its GL linkage explicitly.

---

## 1. The entity graph

```mermaid
graph TD
  RO[Rental Owner] -- "PropertyIds (owner-side FK list)" --> RP[Rental Property]
  RP -- "PropertyId on unit" --> RU[Rental Unit]
  RU -- "UnitId on lease (required at POST)" --> L[Lease]
  L -- "Tenants / TenantIds / ApplicantIds" --> T[Tenant]
  L -- Cosigners --> CS[Cosigner]
  AP[Applicant] -- "ApplicantGroupId" --> AG[Applicant Group]
  AP -- "TenantId (set when added to lease)" --> T
  A[Association] -- "AssociationId on unit" --> AU[Association Unit]
  AU -- "UnitId on ownership acct" --> OA[Ownership Account]
  OA -- AssociationOwnerIds --> AO[Association Owner]
  OA -- "OwnershipAccountId on assoc tenant" --> AT[Association Tenant]
  AO -- "AssociationOwnerId" --> BM[Board Member]
  OA -- "OwnershipAccountId" --> AR[Architectural Request]
  TK[Task: 4 typed families] -- "TaskId / Task" --> WO[Work Order]
  WO -- "VendorId (required)" --> V[Vendor]
  WO -- "BillTransactionId -> Bill.WorkOrderId" --> BILL[(Bill — accounting doc)]
  RP -- OperatingBankAccountId --> BA[(Bank Account — accounting doc)]
  A -- OperatingBankAccountId --> BA
  PG[Property Group] -- "PropertyIds (rentals + associations)" --> RP
  PG --> A
  RP -- "preferred VendorIds" --> V
  A -- "preferred VendorIds" --> V
  L -- "lease ledger txns (LeaseId)" --> GL[(General Ledger)]
  OA -- "ownership-account ledger txns" --> GL
```

**"Unit agreement"** is the spec's umbrella term for the two resident-ledger containers:
`UnitAgreementMessage.Type` enum = `NotSet`, `Lease`, `OwnershipAccount`. Tasks, work orders, resident-center users,
retail-cash users, and phone-log participants all attach to a *unit agreement*, which is how the rental side and HOA
side share one machinery.

### Foreign keys, and when they can change

| Relationship | FK lives on | Set at creation | Mutable later? |
|---|---|---|---|
| Owner → properties | `RentalOwner{Post,Put}Message.PropertyIds` (required, ≥1) | yes | yes — PUT replaces the whole list |
| Unit → property | `RentalUnitsPostMessage.PropertyId` (required) | yes | **no** — `RentalUnitPutMessage` has no `PropertyId`; a unit can never move to another property |
| Lease → unit | `LeasePostMessage.UnitId` (required) | yes | `LeasePutMessage.UnitId` is required on PUT, so it is nominally writable — treat with care; the ledger stays with the lease |
| Tenant → lease | `RentalTenantPostMessage.LeaseId` (required) | yes | tenant↔lease membership is managed via lease create/renewal (`TenantIds`) and moveouts, not via tenant PUT (`RentalTenantPutMessage` has no `LeaseId`) |
| Assoc unit → association | `AssociationUnitsPostMessage.AssociationId` (required) | yes | **no** — absent from `AssociationUnitPutMessage` |
| Ownership acct → unit | `AssociationOwnershipAccountPostMessage.UnitId` (required) | yes | **no** — PUT body is only `DateOfPurchase` |
| Assoc owner → ownership acct | `AssociationOwnerToExistingOwnershipAccountPostMessage.OwnershipAccountId` (required) | yes | not via owner PUT |
| Assoc tenant → ownership acct | `AssociationTenantPostMessage.OwnershipAccountId` (required) | yes | not on PUT |
| Work order → vendor | `WorkOrderPostMessage.VendorId` (required) | yes | yes — required again on PUT |
| Work order → task | `TaskId` **or** inline `Task` on POST | yes (choose one; both schema-optional) | task link not editable on PUT (`WorkOrderPutMessage` has neither) |
| Property/assoc → operating bank account | `OperatingBankAccountId` (required) | yes | yes — required again on PUT (changing it re-points all future cash activity) |
| Property group → properties | `PropertyGroup{Post,Put}Message.PropertyIds` (required) | yes | yes — full replace |
| Preferred vendors → property | `RentalPreferredVendorPutMessage.VendorIds` / `AssociationPreferredVendorPutMessage` | n/a | yes — full replace ("submitted list overwrites any existing preferred vendors") |

### Delete vs deactivate (critical)

Almost nothing in this domain can be deleted. The **only DELETE endpoints** in the whole domain area:

- `DELETE /v1/leases/{leaseId}/moveouts/{tenantId}` — undo a move-out (removes the pending move-out record)
- `DELETE /v1/rentals/units/{unitId}/listing` — take a listing down
- `DELETE /v1/rentals/units/{unitId}/images/{imageId}` and `DELETE /v1/rentals/{propertyId}/images/{imageId}` — remove marketing images
- `DELETE /v1/rentals/appliances/{applianceId}` and `DELETE /v1/associations/appliances/{applianceId}`
- `DELETE /v1/rentals/{propertyId}/meterreadings/summary` and `DELETE /v1/associations/{associationId}/meterreadings/summary` (delete one date+type's readings)
- `DELETE /v1/associations/{associationId}/boardmembers/{boardMemberId}`
- `DELETE /v1/tasks/{taskId}/history/{taskHistoryId}/files/{fileId}` (also checks/bills file deletes on the accounting side)

Everything else — properties, units, owners, leases, tenants, applicants, associations, ownership accounts, vendors,
tasks, work orders, files, notes, property groups — **cannot be deleted through the API.** Lifecycle is:

- **Rental property / Association**: `POST /{id}/inactivationrequest` and `POST /{id}/reactivationrequest` (no body, 204-style; errors 400/401/403/404/415/422). State surfaces as `IsActive` on `RentalMessage` / `AssociationMessage`.
- **Rental owner / Vendor**: `IsActive` is read-only on GET messages and there is *no* inactivation endpoint in this spec — deactivation happens in the UI only. Filter with `status=Active|Inactive` on the list GETs. **Trap:** you cannot flip `IsActive` via PUT (not in the Put messages).
- **Lease**: never deleted; moves `Future → Active → Past` (see §5).
- **Tenant / Applicant / Note / File**: no delete, no deactivate; files can only be re-categorized/re-titled and unshared.

IDs are account-scoped integers and are never reused; a `TenantId` is also the `UserId` used by resident-center and
retail-cash endpoints, and rental owners/vendors/staff share the same contact-entity id space used by
`WorkOrderEntryContactResourceMessage` (`RentalTenant`, `AssociationOwner`, `Staff`, `RentalOwner`) [conceptual — not in spec: non-reuse is observed behavior, not stated].

---

## 2. Rentals (`/v1/rentals`)

**Endpoints**

| Method + path | Body → Response | Notes |
|---|---|---|
| `GET /v1/rentals` | → `RentalMessage[]` | filters: `location` (city/state contains), `types` (`Residential`,`Commercial`), `subtypes` (see enum), `status` (`Active`,`InActive`), `rentalownerids[]`, `propertyids[]`, `lastupdatedfrom/to` (UTC `YYYY-MM-DDTHH:MM:SSZ`), `orderby`, `offset`, `limit` (1–1000, default 50) |
| `POST /v1/rentals` | `RentalPropertyPostMessage` → 201 `RentalMessage` | |
| `GET /v1/rentals/{propertyId}` | → `RentalMessage` | |
| `PUT /v1/rentals/{propertyId}` | `RentalPropertyPutMessage` → `RentalMessage` | |
| `POST /v1/rentals/{propertyId}/inactivationrequest` | no body | deactivate (no delete exists) |
| `POST /v1/rentals/{propertyId}/reactivationrequest` | no body | |
| `GET/PUT /v1/rentals/{propertyId}/vendors` | PUT `RentalPreferredVendorPutMessage{*VendorIds[]}` → `RentalPreferredVendorMessage[]` | full-replace semantics |
| `GET/PUT /v1/rentals/{propertyId}/epaysettings` | PUT `EPaySettingsPutMessage` → `EPaySettingsMessage` | |
| `GET/POST /v1/rentals/{propertyId}/notes`, `GET/PUT .../notes/{noteId}` | `NotePostMessage{*Note ≤65535ch}` → `NoteMessage` | notes cannot be deleted |
| `GET /v1/rentals/{propertyId}/images`, `PUT .../images/order`, `POST .../images/uploadrequests` (→`FileUploadTicketMessage`), `POST .../images/videolinkrequests` (`VideoLinkRequestPostMessage{*VideoUrl (YouTube/Vimeo only, ≤255), *ShowInListing}`), `GET/PUT/DELETE .../images/{imageId}` (`RentalImagePutMessage`), `POST .../images/{imageId}/downloadrequests` (→`FileDownloadMessage`) | | images are the one deletable media type |
| `GET /v1/rentals/{propertyId}/meterreadings` | → `MeterReadingMessage[]` | `readingdatefrom`/`readingdateto` **required**, `metertypes[]` ∈ `Electric`,`Gas`,`Oil`,`Water`,`Sewer` |
| `GET/PUT/DELETE /v1/rentals/{propertyId}/meterreadings/summary` | PUT `MeterReadingDetailsPutMessage{*ReadingDate,*MeterType,*Details[]}` | GET/DELETE take **required** `readingdate` + `metertype` query params; PUT upserts the per-unit detail rows for that date+type |
| `GET/PUT /v1/rentals/{propertyId}/amenities` | PUT `RentalFeaturesPutMessage` → `RentalFeaturesMessage` | **full replace**: "Any previously saved values that are not submitted in the update request will be deleted." |

**`RentalPropertyPostMessage`** — required: `Address`, `Name`, `OperatingBankAccountId`, `RentalSubType`.
Fields: `Name`* (≤127), `StructureDescription` (≤65,535), `Address`* (`SaveAddressMessage`), `RentalSubType`*,
`RentalOwnerIds[]` (existing owner ids), `OperatingBankAccountId`*, `PropertyManagerId` (staff member; must have
permission to this rental), `Reserve`, `YearBuilt` (4-digit, 1000..current year), `Units[]`
(`RentalPropertyUnitPostMessage`, ≤100 — beyond that use the units endpoint; **if omitted a default unit is created**).

**`RentalPropertyPutMessage`** — same required four; **no `RentalOwnerIds` and no `Units`** (owner links are edited
from the owner side; units via the units resource). `RentalSubType` is required on PUT and therefore *writable*, but
`RentalType` (`None`,`Residential`,`Commercial`) is response-only, derived from the subtype.

**`RentalSubType` enum (verbatim):** `CondoTownhome`, `MultiFamily`, `SingleFamily`, `Industrial`, `Office`,
`Retail`, `ShoppingCenter`, `Storage`, `ParkingSpace`. (First three ⇒ `RentalType=Residential`, rest ⇒ `Commercial`
[conceptual — not in spec].)

**`RentalMessage`** (GET): `Id`, `Name`, `StructureDescription`, `NumberUnits`, `IsActive`, `OperatingBankAccountId`,
`Reserve`, `Address`, `YearBuilt`, `RentalType`, `RentalSubType`, `RentalManager`.

### Accounting-critical fields

- **`OperatingBankAccountId`** — "The primary bank account that a rental property uses for its income and expenses."
  Every lease-ledger receipt for this property is deposited into (and every property expense paid from) this bank
  account by default. It is a *required* FK into `/v1/bankaccounts` at both POST and PUT. Changing it re-routes future
  cash movement but does not move historical GL entries. This single field is the join between the operational world
  and the bank/GL world.
- **`Reserve`** — "A property reserve is cash that a property manager keeps on hand in case of unexpected expenses. It
  is available cash that isn't disbursed in an owner draw." I.e., when computing funds available to pay owners, the
  platform holds back `Reserve` per property. It does **not** post any GL transaction; it is a floor on distributable
  cash used by owner-draw workflows [the draw itself is a bank-withdrawal transaction — accounting doc].
- GL linkage line: **a Rental Property is an accounting entity** (`AccountingEntityMessage` on the ledger side takes
  `Id` + `AccountingEntityType=Rental` + optional `UnitId`); every bill line, journal entry, and lease transaction is
  tagged to a property (and optionally unit) this way.

### Address model

`SaveAddressMessage` (used everywhere on writes) — required: `AddressLine1` (≤100), `Country`. Optional:
`AddressLine2`/`AddressLine3` (≤100), `City` (≤100), `State`, `PostalCode`. `State` **must be a valid state
name/abbreviation when `Country`=`UnitedStates`** (province for `Canada`). The `Country` enum is a 257-value
CamelCase list reproduced verbatim in Appendix A — note it is CIA-World-Factbook-flavored: `UnitedStates`, `Burma`
(not Myanmar), `SerbiaandMontenegro`, `NetherlandsAntilles`, `VaticanCity`, `CotedIvoire`, plus territories like
`Akrotiri`, `Dhekelia`, `BassasdaIndia`. Read model `AddressMessage` is the same shape with nothing required.

**ePay settings** (`EPaySettingsMessage`, PUT requires all three blocks): `EFTPayments`
(`EFTPaymentsMessage.PaymentsEnabled`), `CreditCardPayments` (`CCPaymentsMessage.PaymentsEnabled`), `OfflinePayments`
(`DisplayInfoInResidentCenter`, `DisplayCompanyAddress`, `PaymentInstructions`). Property-level settings cascade to
its leases unless overridden by `/v1/leases/{id}/epaysettings` [cascade is conceptual — not in spec].

---

## 3. Rental units (`/v1/rentals/units`)

| Method + path | Body → Response |
|---|---|
| `GET /v1/rentals/units` | filters `propertyids[]`, `lastupdatedfrom/to`; → `RentalUnitMessage[]` |
| `POST /v1/rentals/units` | `RentalUnitsPostMessage` → 201 `RentalUnitMessage` |
| `GET/PUT /v1/rentals/units/{unitId}` | `RentalUnitPutMessage` |
| `GET/PUT /v1/rentals/units/{unitId}/amenities` | `RentalUnitFeaturesPutMessage` (53-value unit-feature enum, Appendix B; same full-replace warning) |
| `GET /v1/rentals/units/{unitId}/images` + `order`/`uploadrequests`/`videolinkrequests`/`{imageId}` GET/PUT/DELETE/`downloadrequests` | mirrors property images (`RentalUnitImageMessage`) |
| `GET/PUT/DELETE /v1/rentals/units/{unitId}/listing` | `ListingPutMessage` → `ListingMessage`; **PUT creates or updates** the listing, DELETE unlists |
| `GET /v1/rentals/units/listings` | all active listings; filters `entitytype` (`Property`,`RentalOwner`) + `entityid` |
| `GET/POST /v1/rentals/units/listingcontacts`, `GET/PUT .../listingcontacts/{listingContactId}` | `ListingContactSaveMessage{*Name (unique), Email, PhoneNumber (10–20ch), Website (URL)}` |
| `GET/POST /v1/rentals/units/{unitId}/notes`, `GET/PUT .../notes/{noteId}` | `NotePostMessage`/`NotePutMessage` |

**`RentalUnitsPostMessage`** — required: `UnitNumber` (unique within property, ≤30), `PropertyId`, `Address`.
Optional: `UnitSize`, `MarketRent` ("separate from the lease rent... typically used for rental listings"),
`UnitBedrooms`, `UnitBathrooms`, `Description` (≤65,535). **`RentalUnitPutMessage` drops `PropertyId`** — units are
permanently bound to their property.

**`UnitBedrooms` enum (verbatim):** `NotSet`, `Studio`, `OneBed`, `TwoBed`, `ThreeBed`, `FourBed`, `FiveBed`,
`SixBed`, `SevenBed`, `EightBed`, `NineBedPlus`.
**`UnitBathrooms` enum (verbatim):** `NotSet`, `OneBath`, `OnePointFiveBath`, `TwoBath`, `TwoPointFiveBath`,
`ThreeBath`, `FourBath`, `FiveBath`, `FivePlusBath`, `ThreePointFiveBath`, `FourPointFiveBath` (note the out-of-order
tail — the 3.5/4.5 values were appended later; do not assume ordinal sorting).

`RentalUnitMessage` extras: `BuildingName`, and two **transient, query-time** booleans: `IsUnitListed` (an active
listing exists) and `IsUnitOccupied` (an active lease exists) — don't cache them.

`ListingMessage`: `ListingDate` (creation in Buildium; syndication to external sites takes 24–48h per description),
`Rent`, `Deposit`, `LeaseTerms`, `AvailableDate`, `IsManagedExternally` (if true, `Contact` is null),
`RentalApplicationUrl` (Buildium-hosted application form — the front door of the applicant funnel, §6), `Contact`,
`Property`, `Unit`. `ListingPutMessage` required: `Rent`, `AvailableDate`, `IsManagedExternally`.

GL linkage line: a unit is the optional second half of an accounting entity (`AccountingEntityMessage.Unit`); unit
`MarketRent` is marketing data and never posts to the GL — actual rent lives on the lease's rent schedule.

---

## 4. Rental owners (`/v1/rentals/owners`)

| Method + path | Body → Response |
|---|---|
| `GET /v1/rentals/owners` | filters `propertyids[]`, `status` (`Active`,`Inactive`), `agreementdaysremaining`, `ownername`, `phone`, `lastupdatedfrom/to` |
| `POST /v1/rentals/owners` | `RentalOwnerPostMessage` → `RentalOwnerMessage` |
| `GET/PUT /v1/rentals/owners/{rentalOwnerId}` | `RentalOwnerPutMessage` |
| `GET/POST /v1/rentals/owners/{rentalOwnerId}/notes`, `GET/PUT .../notes/{noteId}` | notes |

**`RentalOwnerPostMessage`** — required: `Address`, `IsCompany`, `PropertyIds` (≥1). `FirstName`/`LastName` (≤127)
required iff `IsCompany=false`; `CompanyName` required iff `IsCompany=true`. Others: `DateOfBirth` (`YYYY-MM-DD`),
`ManagementAgreementStartDate`/`ManagementAgreementEndDate`, `Email`, `AlternateEmail`, `PhoneNumbers`, `Comment`
(≤65,535), `TaxInformation`.

**Tax block** (`TaxInformationPostMessage` on POST; `RentalOwnerTaxInformationMessage` on GET):
`TaxPayerId` (formats: SSN `123-45-6789`, EIN `12-1234567`; required if `TaxPayerType` set), `TaxPayerType` /
`TaxPayerIdType` enum `SSN`, `EIN`, `TaxPayerName1` / `TaxPayerName2` (≤40 each), `Address` (separate tax address),
and on the read model **`IncludeIn1099`** — whether the owner is included in 1099-MISC/NEC generation.
**Trap:** `RentalOwnerPutMessage` has **no `TaxInformation` property** in this spec — owner tax info is set at create
(or in the UI) and cannot be updated via the owner PUT.

Property assignment: `PropertyIds` is required on **both** POST and PUT and is a full replace; an owner must always
have ≥1 property. The same property may appear in several owners' lists (co-ownership percentages are not exposed in
this spec).

GL linkage line: the rental owner is the equity party of each rental property. **Owner draws and owner contributions
are not owner-resource endpoints** — they are bank-account withdrawals/deposits and lease-adjacent transactions
(`TransactionType` values `OwnerContribution`, `ReverseOwnerContribution`, `UnreversedOwnerContribution` appear in
the shared transaction-type enum) plus the rental-owner-request task's `contributiondata` bridge (§8) [endpoints owned
by the accounting doc]. `IncludeIn1099` + `TaxInformation` drive year-end 1099 forms; `ManagementAgreementStartDate/EndDate`
and the `agreementdaysremaining` filter drive management-fee/agreement workflows, not the GL.

---

## 5. Leases (`/v1/leases`) and the lease lifecycle

| Method + path | Body → Response |
|---|---|
| `GET /v1/leases` | filters: `propertyids[]`, `rentalownerids[]`, `unitnumber`, `tenantname`, `leasedatefrom/to`, `leasetypes[]`, `leasestatuses[]`, `createddatetimefrom/to`, `lastupdatedfrom/to` |
| `POST /v1/leases` | `LeasePostMessage` → 201 `LeaseMessage` |
| `GET/PUT /v1/leases/{leaseId}` | `LeasePutMessage` |
| `GET/POST /v1/leases/{leaseId}/moveouts`; `GET/DELETE /v1/leases/{leaseId}/moveouts/{tenantId}` | `LeaseMoveOutDataPostMessage` → `LeaseMoveOutDataMessage`; DELETE undoes a scheduled move-out |
| `GET/POST /v1/leases/{leaseId}/renewals`; `GET .../renewals/{renewalId}` | `LeaseRenewalPostMessage` → `LeaseRenewalMessage` (POST can 409) |
| `GET /v1/leases/renewals` | account-wide upcoming renewals; **`esignaturestatuses` is REQUIRED**, enum: `Unknown`, `NotSent`, `ProcessingRequest`, `AwaitingSignatures`, `FullySigned`, `PendingCancellation`, `Cancelled`, `Failed`, `SentUsingAdobe` |
| `GET/POST /v1/leases/{leaseId}/rent`; `GET/PUT .../rent/{rentId}` | `RentSchedulePostMessage`/`RentSchedulePutMessage` → `LeaseRentMessage` |
| `GET /v1/leases/{leaseId}/rentersinsurance`; `GET .../rentersinsurance/{policyId}` | → `RentersInsurancePolicyMessage` |
| `GET/POST /v1/leases/{leaseId}/notes`; `GET/PUT .../notes/{noteId}` | notes |
| `GET/PUT /v1/leases/{leaseId}/epaysettings` | per-lease override of property ePay settings |
| `GET /v1/leases/outstandingbalances` | balance roll-up (accounting doc) |
| ledger endpoints (`charges`, `credits`, `payments`, `applieddeposits`, `autoallocatedpayments`, `recurring*`, `refunds`, `reversepayments`, `transactions`, `partialpaymentsettings`) | accounting doc |

**`LeasePostMessage`** — required: `LeaseType`, `UnitId`, `LeaseFromDate`, `SendWelcomeEmail`. Optional:
`LeaseToDate`, `Tenants[]` (new `RentalTenantPutMessage` records, ≤5), `TenantIds[]` (existing, ≤5), `ApplicantIds[]`
(**must have applicant `Status=Approved`**, ≤5), `Cosigners[]` (`LeaseCosignerPostMessage`), `Rent`
(`LeaseRentPostMessage{*Cycle, *Charges[]}` where each `LeaseRentChargePostMessage` requires `Amount`, `GlAccountId`,
`NextDueDate`), `SecurityDeposit` (`LeaseSecurityDepositPostMessage{*DueDate, *Amount}` — "DueDate will be used as
the transaction date when applying the charge to the lease ledger"), `ProratedFirstMonthRent` (**must be null if the
lease begins on the 1st**), `ProratedLastMonthRent` (must be null if it ends on the last day of a month).

**`LeasePutMessage`** — required: `LeaseType`, `UnitId`, `LeaseFromDate`, `IsEvictionPending`. Also
`LeaseToDate`, `AutomaticallyMoveOutTenants`. **PUT does not touch tenants, rent, or deposits** — those have their own
resources.

**Enums (verbatim):**
- `LeaseStatus` (response + `leasestatuses` filter): `Active`, `Past`, `Future`.
- `LeaseType` on write: `Fixed`, `FixedWithRollover`, `AtWill`; on read a leading `None` is added.
- `TermType` (read-only): `MonthToMonth`, `Standard`, `Owner`.
- `RenewalOfferStatus` (read-only, null if no offer): `NotSet`, `NotStarted`, `Generated`, `Declined`, `Renewed`,
  `Draft`, `Unsigned`, `PartiallySigned`, `Countersign`, `Activated`, `Sent`, `Accepted`.
- `RentCycle` / `Cycle` / `Frequency`: `Monthly`, `Weekly`, `Every2Weeks`, `Quarterly`, `Yearly`, `Every2Months`,
  `Daily`, `Every6Months`, `OneTime` (read adds `None`; `RentSchedule*` drops `OneTime`).
- `LeaseTenantMessage.Status`: `MovedOut`, `Current`, `Future`.

**`LeaseMessage`** notables: `AccountDetails` = `LeaseAccountDetailMessage{SecurityDeposit, Rent}` (current headline
numbers, both nullable), `PaymentDueDay` (day of month), `CurrentTenants[]` (full `TenantMessage`s) vs `Tenants[]`
(all-time `LeaseTenantMessage{Id, Status, MoveInDate}`), `MoveOutData[]`, `Cosigners[]`, `IsEvictionPending`,
`AutomaticallyMoveOutTenants`, `CreatedDateTime`, `LastUpdatedDateTime`.

### Lifecycle mechanics (what the spec's own descriptions guarantee)

1. **Draft/Future → Active.** `POST /v1/leases` with a `LeaseFromDate` in the future yields `LeaseStatus=Future`;
   status is derived from dates, never set directly (no status field on any write message). Attaching `ApplicantIds`
   converts approved applicants into tenants (their `ApplicantMessage.TenantId` gets populated, status
   `AddedToLease`). If `Rent` was supplied, the rent schedule starts posting charges to the lease ledger per its
   `Cycle`/`NextDueDate`; `SecurityDeposit` posts a deposit charge dated `DueDate` (a *liability*, not income —
   accounting doc); prorated first/last-month amounts post one-off charges.
2. **Active life.** Rent changes are new rows in `/rent` (rent *schedules*): `RentSchedulePostMessage` requires
   `RentCycle`, `Charges`, **`BackdateCharges`** — "Indicates if charges that should have posted prior to the date of
   Rent creation should be posted immediately with the appropriate dates" (the retro-posting switch; the read model's
   `BackdateCharges` "will always return false, even if backdated charges exist" — trap). If no schedules exist yet,
   `StartDate` must equal the lease start date. Each charge line: `GlAccountId` (income/liability GL account),
   `Amount`, `NextDueDate`, `PostDaysInAdvance`, `Memo`. `LeaseRentMessage.Charges[]` echoes
   `DueOnDayOfTheMonth`/`FirstChargeDate`.
3. **End of term.** Per the `LeaseType` description (verbatim semantics): `Fixed` — at `LeaseToDate` "the lease will
   move from active to expired, and any transactions set to post automatically (like recurring monthly rent charges
   or late fees) will stop posting." `FixedWithRollover` — at end date it "will move the lease to an at will status…
   continue posting monthly rent charges, late fees… until you manually end the lease." `AtWill` — no end date;
   "Buildium will never move the lease to expired, and it will continue to post any automatic transactions… until you
   manually end the lease."
4. **Renewal.** `POST /v1/leases/{leaseId}/renewals` (`LeaseRenewalPostMessage`; required `LeaseType`, `Rent`
   (`LeaseRentPostMessage`), `SendWelcomeEmail`; `LeaseToDate` required if type is `Fixed`/`FixedWithRollover`;
   must include ≥1 tenant via `TenantIds` or `Tenants`). Crucially it carries the recurring-charge migration in one
   transaction: `RecurringChargesToStop[]` (ids), `RecurringChargesToCreate[]` (`ChargeRecurringTransactionPostMessage`
   — required `GLAccountId` ["can only be an income or liability account"], `Amount`, `FirstOccurrenceDate`,
   `PostDaysInAdvance`, `Frequency`; `Duration` ∈ `UntilEndOfTerm`,`SpecificNumber` + `NumberOfOccurrences` ≤100),
   `RecurringChargesToUpdate[]`. A renewal creates a *new lease term*: `LeaseRenewalMessage{Id, LeaseStatus,
   LeaseFrom/ToDate, LeaseType, Rent, RentId, TenantIds}` — `RentId` links to the scheduled Rent entity (null if
   none). POST may return **409** when a renewal already exists/conflicts. Account-wide pipeline:
   `GET /v1/leases/renewals` (see required e-signature filter above).
5. **Move-out → Past.** `POST /{leaseId}/moveouts` per tenant (`TenantId`, `MoveOutDate`, optional
   `NoticeGivenDate`); `DELETE /{leaseId}/moveouts/{tenantId}` cancels it. When all tenants are moved out (or
   `AutomaticallyMoveOutTenants=true` fires at lease end) the lease goes `Past`. Move-out itself posts nothing; the
   deposit is settled via `applieddeposits` (deposit withholding) and `refunds` on the lease ledger [accounting doc].

GL linkage line: **the lease is the receivable ledger of the rental side** — every tenant charge, payment, credit and
deposit is a lease transaction (`LeaseId` on every `LeaseTransactionMessage`), rolled up to the property's operating
bank account and GL accounts named per charge line.

---

## 6. Lease tenants & applicants

### Tenants (`/v1/leases/tenants`)

| Method + path | Body |
|---|---|
| `GET /v1/leases/tenants` | filters: `buildingstatuses[]` (`Active`,`InActive` — status of the *property*), `leasetermstatuses[]` (`Active`,`Past`,`Future`), `unitnumber`, `name`, `phone`, `email`, `propertyids[]`, `rentalownerids[]`, `unitids[]`, `lastupdatedfrom/to` |
| `POST /v1/leases/tenants` | `RentalTenantPostMessage` (required: `LeaseId`, `FirstName`, `LastName`, `Address`) — adds a brand-new person to an existing lease |
| `GET/PUT /v1/leases/tenants/{tenantId}` | `RentalTenantPutMessage` (required: `FirstName`, `LastName`, `Address`; **no LeaseId** — identity edit only) |
| `GET/POST .../{tenantId}/notes`, `GET/PUT .../notes/{noteId}` | notes |

Tenant model (`TenantMessage`): person-level record shared across leases — `Leases[]` lists every lease "regardless
of status". Contact-ish fields: `Email`, `AlternateEmail`, `PhoneNumbers[]`, `Address`/`AlternateAddress` +
`MailingPreference` (`PrimaryAddress`,`AlternateAddress`), `EmergencyContact`, `DateOfBirth`, `Comment`,
`SMSOptInStatus` (read-only), `TaxId` (write formats: `12-1234567`, `123-12-1234`, `123456789`). A tenant is thus a
*contact* that acquires ledger meaning only through lease membership; per-lease state lives in
`LeaseTenantMessage{Id, Status: MovedOut|Current|Future, MoveInDate}`. Cosigners are a separate, non-tenant contact
type (`CosignerMessage`) with no resident-center login and no ledger standing [last clause conceptual — not in spec].

### Applicants (`/v1/applicants`)

| Method + path | Body |
|---|---|
| `GET /v1/applicants` | filters: `entityid`+`entitytype` (`Rental`,`RentalOwner`), `applicationstatuses[]`, `unitids[]`, `name`, `email`, `applicationsubmittedstartdate/enddate`, `lastupdatedfrom/to` |
| `POST /v1/applicants` | `ApplicantPostMessage` — required `FirstName`, `LastName`, **`SendRentalApplicationEmail`** (emails a link to the hosted application form); optional `UnitId`, `Email`, `PhoneNumbers` |
| `GET/PUT /v1/applicants/{applicantId}` | `ApplicantPutMessage` (names required; `UnitId`, `Email`, `PhoneNumbers`) |
| `GET /v1/applicants/{applicantId}/applications`; `GET/PUT .../applications/{applicationId}` | `ApplicationPutMessage{*ApplicationStatus}` — settable statuses: `Undecided`, `Approved`, `Rejected`, `Cancelled`, `Deferred` |
| `GET/POST /v1/applicants/groups`; `GET/PUT /v1/applicants/groups/{applicantGroupId}` | `ApplicantGroupPostMessage{*ApplicantIds[], UnitId}`; PUT adds `*ApplicantGroupStatus` (same 5 settable values) |
| notes: `GET/POST /v1/applicants/{id}/notes`, `GET .../notes/{noteId}`; `GET/POST /v1/applicants/groups/{id}/notes`, `GET/PUT .../notes/{noteId}` | **trap: applicant note `{noteId}` has GET only — applicant notes cannot be edited (group notes can)** |

**Status enum (verbatim, read):** `Unknown`, `Undecided`, `Approved`, `Rejected`, `AddedToLease`, `Cancelled`,
`Deferred`, `New`, `Draft`, `AddedToDraftLease` — used identically by `ApplicantMessage.Status`,
`ApplicantGroupMessage.ApplicationGroupStatus` ("independent from individual application statuses"), and
`ApplicationMessage.ApplicationStatus`. Writes accept only the 5-value subset above; `AddedToLease`/
`AddedToDraftLease` are system-set.

**Applicant → tenant conversion:** set the application/applicant to `Approved`, then `POST /v1/leases` with
`ApplicantIds` ("Identifiers must refer to applicants with a Status of `Approved`"). The applicant's `TenantId` field
("null if the applicant never transitioned into a tenant") then points at the created tenant, and status flips to
`AddedToLease`. There is no other conversion endpoint. An applicant can be in at most one group ("applicants can only
be included in one applicant group"). `ApplicationMessage.Application[]` holds the submitted form as
section/field/response triples (`ApplicationResponseMessage` etc.).

GL linkage line: applicants have **no ledger**; the only money nearby is the application fee, which surfaces in the
shared transaction-type enum (`RentalApplicationFeePayment`, `ReverseRentalApplicationFeePayment`) on bank/vendor
transaction feeds [accounting doc]. The 2025-07 API adds `GET /v1/applications/outstandingbalances` (not in 2024-12).

---

## 7. Associations — the HOA mirror (`/v1/associations`)

**Structural mapping (memorize this):**

| Rental side | HOA side | Differences that matter |
|---|---|---|
| Rental Property | Association | Association adds `FiscalYearEndDay`/`FiscalYearEndMonth` (**required on PUT**, absent from POST) and `TaxInformation`; no `RentalSubType`; POST accepts `IsActive` (default true) |
| Rental Unit | Association Unit | same bed/bath enums, same immutable parent; no `MarketRent`, no listings/images |
| Lease | **Ownership Account** | the ledger container; `Status` `Active`,`Past`,`Future`; adds `DelinquencyStatus` |
| Tenant | Association Owner (+ Association Tenant for renters in owner units) | owner ≈ equity resident; assoc tenant is a sub-record of an ownership account |
| — (no analog) | Board Member | governance role of an owner; **deletable** |
| Lease renewal | new Ownership Account on resale (`ReplaceExistingOwnershipAccount`) | |
| Rental Owner | — (no analog: the association itself is the "owner") | |
| — | Architectural Request | HOA-only workflow object |

Endpoints, association level: `GET/POST /v1/associations`; `GET/PUT /v1/associations/{associationId}`;
`POST .../{id}/inactivationrequest` & `/reactivationrequest`; `GET/PUT .../{id}/epaysettings`; `GET/PUT .../{id}/vendors`
(preferred vendors, full replace); `GET/POST .../{id}/notes` + `GET/PUT .../notes/{noteId}`;
`GET .../{id}/meterreadings` + `GET/PUT/DELETE .../meterreadings/summary`; `GET/POST .../{id}/boardmembers` +
`GET/PUT/DELETE .../boardmembers/{boardMemberId}`; plus account-wide `GET /v1/associations/banklockboxdata`.
GET filters: `ids[]`, `location`, `status` (`Active`,`InActive`), `lastupdatedfrom/to`, `operatingbankaccountids[]`.

**`AssociationPostMessage`** — required: `Name` (≤127), `OperatingBankAccountId`, `Address`. Same
`Reserve` semantics as rentals (held back from disbursements). **`AssociationPutMessage` additionally requires
`FiscalYearEndDay` + `FiscalYearEndMonth`** — a PUT round-trip must supply them even if unchanged (trap).

**Association units:** `GET/POST /v1/associations/units` (`AssociationUnitsPostMessage` — required `UnitNumber` ≤30
unique in association, `AssociationId`, `Address`), `GET/PUT /v1/associations/units/{unitId}` (no `AssociationId` on
PUT), notes sub-resource. Read model echoes `AssociationName`.

**Ownership accounts:** `GET/POST /v1/associations/ownershipaccounts`; `GET/PUT .../{ownershipAccountId}`.
POST (`AssociationOwnershipAccountPostMessage`) required: `UnitId`, `DateOfPurchase` (if replacing an existing
account, must be after the prior account's dates), `SendWelcomeEmail`, **`ReplaceExistingOwnershipAccount`** ("If
this value is false and an ownership account exists the request will fail. This protects against inadvertently…" —
the resale/turnover switch). Optional: `AssociationFee` + `RecurringFrequency` (required if fee set; enum = the
9-value cycle enum) — creates the recurring HOA-fee charge on the account ledger at birth; `AssociationOwnerIds[]`
and/or inline `AssociationOwners[]` (≥1 across the two). **PUT body is only `{*DateOfPurchase}`** — everything else
about an ownership account is managed through its ledger or the owner records. Read model: `Status`
(`Active`,`Past`,`Future`), `DateOfPurchase`/`DateOfSale`, `AssociationOwnerIds[]`, `DelinquencyStatus`
(`NoDelinquency`, `InCollections`, `InForeclosure`, `Foreclosed`). Full ledger family mirrors leases 1:1
(`charges`, `credits`, `payments`, `applieddeposits`, `autoallocatedpayments`, `recurring*`, `refunds`,
`transactions`, `partialpaymentsettings`, `outstandingbalances`) [accounting doc].

**Association owners:** `GET/POST /v1/associations/owners`; `GET/PUT .../owners/{ownerId}`; notes;
`GET .../owners/{ownerId}/units` + `PUT .../units/{unitId}` (`AssociationOwnerUnitOccupancyPutMessage{*IsOccupied}` —
flips owner-occupancy per unit). **POST uses `AssociationOwnerToExistingOwnershipAccountPostMessage`** — required:
`OwnershipAccountId`, `SendWelcomeEmail`, `PrimaryAddress`, `FirstName`, `LastName`, `IsOwnerOccupied` — i.e. *you
cannot create a free-floating association owner; they are born attached to an ownership account* (or created inline
in the ownership-account POST via `AssociationOwnerPostMessage`, which has no account id). Read model adds
`OwnershipAccounts[]`, `Vehicles[]`, `BoardMemberTerms[]`, `OccupiesUnit`, `TaxId`, `DelinquencyStatus`.
GET filters include `statuses[]` = `Active`,`Past`,`Future` (owner status follows their accounts).

**Association tenants:** `GET/POST /v1/associations/tenants`; `GET/PUT .../tenants/{tenantId}`; notes. POST required:
`FirstName`, `LastName`, `PrimaryAddress`, `OwnershipAccountId`. **Trap:** "`MoveInDate`… is not editable and can only
be set when creating the tenant" (PUT has only `MoveOutDate`).

**Board members:** `AssociationBoardMemberPostMessage` required `AssociationOwnerId`, `BoardPositionType`; enum
(verbatim): `President`, `VicePresident`, `Treasurer`, `Secretary`, `BoardMember`; optional `StartDate`/`EndDate`.
One of the few genuinely deletable records.

**Architectural requests:** `GET/POST /v1/associations/ownershipaccounts/architecturalrequests`;
`GET .../{architecturalRequestId}`; files: `GET .../files`, `POST .../files/uploadrequests`, `GET .../files/{fileId}`,
`POST .../files/{fileId}/downloadrequests`. POST required: `AssociationId`, `OwnershipAccountId`, `Name` (≤30),
`SubmittedDateTime` (not in future). `Status` enum: `New`, `InProgress`, `Completed` (default `New`); `Decision`
enum: `Pending`, `Approved`, `Denied` (default `Pending`). **No PUT** — status/decision changes are UI-only in this
spec version (trap).

GL linkage line: **the ownership account is the receivable ledger of the HOA side** (dues, fines, special
assessments); the association itself is the accounting entity (`AccountingEntityType=Association`) whose
`OperatingBankAccountId` receives the cash, with `Reserve` held back exactly as for rentals.

---

## 8. Tasks & work orders — and the task→money bridge

### Task architecture

`GET /v1/tasks` is a **read-only union feed** (`AllTasksMessage`) over four typed sub-resources; there is no
`POST /v1/tasks`. `TaskType` enum (verbatim): `ContactRequest`, `ResidentRequest`, `Todo`, `RentalOwnerRequest`.
Union filters: `entitytype` (`Rental`,`RentalOwner`,`Association`) + `entityid`, `statuses[]`, `type`, `unitid`,
`unitagreementid`, `lastupdatedfrom/to` + `duedatefrom/to` (**plain `YYYY-MM-DD` here, unlike most resources**),
`taskcategoryid`, `priorities[]`, `assignedtoid`, `tasktitle`. `GET /v1/tasks/{taskId}` also returns `AllTasksMessage`.

**`TaskStatus` enum (verbatim):** `New`, `InProgress`, `Completed`, `Deferred`, `Closed`.
**`TaskPriority` enum (verbatim):** `Low`, `Normal`, `High`. (Work-order read model prepends `Unknown` to both.)

The four families (each `GET`/`POST` collection + `GET`/`PUT` item):

| Family | Path | POST required | Distinctive fields |
|---|---|---|---|
| To-do | `/v1/tasks/todorequests`, `/{toDoTaskId}` | `Title` (≤127), `AssignedToUserId` (Staff), `TaskStatus`, `Priority` | plain internal task |
| Contact request | `/v1/tasks/contactrequests`, `/{contactRequestTaskId}` | above + `ContactDetail` (`ContactDetailSaveMessage{*FirstName,…}`) | requester is a non-entity outsider |
| Rental-owner request | `/v1/tasks/rentalownerrequests`, `/{rentalOwnerRequestTaskId}` | `Title`, `TaskStatus`, `Priority`, `RequestedByRentalOwnerId` (`AssignedToUserId` optional here) | + `GET/PUT .../{id}/contributiondata` |
| Resident request | `/v1/tasks/residentrequests`, `/{residentRequestTaskId}` | `Title`, `TaskStatus`, `Priority`, `UnitAgreementId`, `RequestedByEntityId` | entry fields: `IsEntryPermittedByResident`, `DoesResidentHavePets`, `ResidentEntryNotes`; sharing: `ShareWithRentalOwners` (rentals only), `ShareWithBoardMembers` (associations only); if `AssignedToUserId` omitted, resident-center assignment rules apply |

Common optional POST fields: `Description` (≤65,500), `CategoryId`/`SubCategoryId`, `PropertyId` (must be active),
`UnitId` (must belong to `PropertyId`), `DueDate`. **PUT trap:** every task PUT replaces `Description` with `Message`
— "Description of the request update" — i.e. the PUT's text lands as a task-history update, not as an edit of the
original description.

**Categories:** `GET/POST /v1/tasks/categories`, `GET/PUT .../{taskCategoryId}` (`TaskCategorySaveMessage{*Name}`).
`IsSystemCategory=true` categories cannot be edited; categories have `SubCategories[]` (read-only nesting).

**Task history:** `GET /v1/tasks/{taskId}/history`; `GET/PUT .../history/{taskHistoryId}`
(`TaskHistoryPutMessage{*Message}`); files: `GET .../history/{taskHistoryId}/files`,
`POST .../files/uploadrequests` (`TaskHistoryFileUploadPostMessage{*FileName}` → `FileUploadTicketMessage`),
`GET/DELETE .../files/{fileId}`, `POST .../files/{fileId}/downloadrequest`. `TaskHistoryMessage` snapshots
`TaskStatus`/`Priority`/`AssignedToUserId`/`DueDate` per update and carries `SharedWith[]` enum (verbatim):
`Residents`, `RentalOwners`, `AssociationBoardMembers`, plus `FileIds[]`.

**Rental-owner contribution bridge:** `GET/PUT /v1/tasks/rentalownerrequests/{id}/contributiondata` —
`RentalOwnerContributionDataMessage{ContributionRequests[]{Description, Amount}, ReminderSettings{IsActive,
RecurrenceDays}}`. This is how "ask the owner to send money" is attached to a task; the resulting cash shows up as an
`OwnerContribution` transaction when paid [accounting doc].

### Work orders (`/v1/workorders`) — where a task becomes a bill

| Method + path | Body |
|---|---|
| `GET /v1/workorders` | filters: same task filters plus `vendorids[]`, `amountfrom/to`, **`isbilled`** (has an associated bill), `title`, `taskids[]` |
| `POST /v1/workorders` | `WorkOrderPostMessage` (required: `EntryAllowed`, `VendorId`) |
| `GET/PUT /v1/workorders/{workOrderId}` | `WorkOrderPutMessage` (same two required) |

A work order is not itself a task — it wraps one. On POST you pass `TaskId` (link existing) or inline `Task` — both optional in the schema; supplying both is contradictory and one should be chosen [exactly-one rule conceptual — not in spec]
(`WorkOrderTaskPostMessage` — required `Title`, `Priority`, `Status`, `AssignedToUserId`; creates a to-do-style task
inline). The read model exposes the wrapped task as `WorkOrderMessage.Task` (`WorkOrderTaskMessage{Id, Type, UnitId,
UnitAgreement, Title, DueDate, Priority, Status}`) — a work order's status/priority/due date **are the task's**; you
update them through the task family endpoints, not the work-order PUT (which has no status field).

Money-facing fields on the work order: `VendorId`* (the payable counterparty), `LineItems[]`
(`WorkOrderLineItemSaveMessage` — required `Quantity`, `UnitPrice`; optional `GlAccountId` (expense account),
`Memo`), `Amount` (read-only total), `InvoiceNumber` (≤50 — "the invoice or reference number that the vendor assigned"),
`ChargeableTo` (≤100 free text — who ultimately bears the cost), `VendorNotes`, plus access logistics: `EntryAllowed`
enum (verbatim) `Unknown`, `Yes`, `No`; `EntryNotes`; `EntryContactId`/`EntryContactIds[]` (user types restricted to
`RentalTenant`, `AssociationOwner`, `Staff`, `RentalOwner`).
**PUT trap:** "all existing work order line items will be removed and replaced with this list of line items."

**The bridge to the GL:** `WorkOrderMessage.BillTransactionId` — "Unique identifier for the bill related to this work
order. This field will be `null` if no bill is related." On the accounting side, `BillMessage`/`BillPostMessage`
carry `WorkOrderId`. So the flow is: resident request → work order (vendor + line items priced) →
`POST /v1/bills` with `WorkOrderId`, vendor, and GL-coded lines (typically copied from the work-order line items) →
bill payment to the vendor [bill endpoints owned by accounting doc]. There is **no endpoint that auto-converts** a
work order into a bill; the API caller creates the bill and stitches it with `WorkOrderId`, then `isbilled=true`
shows on work-order queries. Note the spec hints at a future/parallel `BillTransactionIds` plural field ("If the
BillTransactionIds field is available, please refer to that field instead") — one work order may relate to multiple
bills in newer versions.

GL linkage line: tasks touch nothing in the GL; a **work order touches the GL only through the bill** that references
it (`Bill.WorkOrderId` → expense lines → A/P to `VendorId`), plus `ChargeableTo` as human-readable intent for
rebilling the resident/owner.

---

## 9. Vendors (`/v1/vendors`)

| Method + path | Body |
|---|---|
| `GET /v1/vendors` | filters: `status` (`Active`,`Inactive`), `email`, `website`, `name`, **`insuranceexpiration`** enum (verbatim): `Expired`, `ThirtyDaysOrLess`, `SixtyDaysOrLess`, `NinetyDaysOrLess`, `None`, `Any`; `phone`, `lastupdatedfrom/to` |
| `POST /v1/vendors` | `VendorPostMessage` (required: `CategoryId`, `IsCompany`) |
| `GET/PUT /v1/vendors/{vendorId}` | `VendorPutMessage` (same required) |
| `GET/POST /v1/vendors/categories`; `GET/PUT .../{vendorCategoryId}` | `VendorCategorySaveMessage{*Name}`; `IsSystemCategory` read-only |
| `GET/POST /v1/vendors/{vendorId}/notes`; `GET/PUT .../notes/{noteId}` | notes |
| `POST /v1/vendors/{vendorId}/credits`; `GET .../credits/{vendorCreditId}` | vendor credit memos [accounting doc] |
| `POST /v1/vendors/{vendorId}/refunds`; `GET .../refunds/{vendorRefundId}` | money back from vendor [accounting doc] |
| `GET /v1/vendors/{vendorId}/transactions` | **required** `transactiondatefrom`/`transactiondateto`; `transactiontypes[]`, `referencenumber`, `memo` → `VendorTransactionMessage[]` |

`VendorPostMessage` fields: `IsCompany`* with the same first/last-vs-company-name rule as rental owners,
`CategoryId`*, `PrimaryEmail`/`AlternateEmail`, `PhoneNumbers`, `Address`, **`ExpenseGlAccountId`** ("default expense
general ledger account to associate with the vendor" — pre-fills bill coding), `AccountNumber` (≤30 — your account
number *with* the vendor, printed on checks), `Website` (valid URL ≤100), `VendorInsurance`
(`VendorInsuranceSaveMessage{Provider ≤65, PolicyNumber ≤65, ExpirationDate}` — feeds the `insuranceexpiration`
compliance filter), `Comments` (≤65,535), `TaxInformation` (same `TaxPayerId`/`SSN|EIN` block as owners — drives
vendor 1099s; unlike rental owners, vendor PUT *does* accept `TaxInformation`).

`VendorTransactionMessage.TransactionType` enum (verbatim — the account-wide transaction-type vocabulary): `Bill`,
`Check`, `Charge`, `Payment`, `Credit`, `Refund`, `ApplyDeposit`, `ElectronicFundsTransfer`, `Other`, `Deposit`,
`GeneralJournalEntry`, `OwnerContribution`, `ReversePayment`, `ReverseElectronicFundsTransfer`, `VendorCredit`,
`RentalApplicationFeePayment`, `ReverseRentalApplicationFeePayment`, `ReverseOwnerContribution`, `VendorRefund`,
`UnreversedPayment`, `UnreversedElectronicFundsTransfer`, `UnreversedOwnerContribution`,
`UnreversedRentalApplicationFeePayment`.

GL linkage line: **the vendor is the A/P counterparty** — bills (`Bill.VendorId`), bill payments, checks, vendor
credits and vendor refunds all pivot on `VendorId`; `ExpenseGlAccountId` is only a default for coding, never a
posting itself. Vendors also appear as work-order assignees (§8) and as property "preferred vendors" lists
(`/v1/rentals/{id}/vendors`, `/v1/associations/{id}/vendors`). `IsActive` is read-only; no deactivation endpoint in
this spec.

---

## 10. Files, communications, property groups, resident center, misc

### Files (`/v1/files`)

- `GET /v1/files` — filters `entityid`+`entitytype`, `categoryid`, `titleordescription`, `uploadedfrom/to`
  (`YYYY-MM-DD`), `physicalfilenames[]` (exact match). `GET/PUT /v1/files/{fileId}` (`FilePutMessage` required
  `Title` ≤255, `CategoryId`; optional `Description` ≤65,000). **No file delete.**
- **Upload is a 2-step S3 handshake:** `POST /v1/files/uploadrequests` with `FileUploadPostMessage` — required
  `EntityType`, `FileName` (≤255), `Title` (≤255), `CategoryId`; `EntityId` for the target record → returns
  `FileUploadTicketMessage{BucketUrl, FormData (AWS fields), PhysicalFileName}`; the client then POSTs the bytes to
  `BucketUrl` as multipart form-data with `FormData` fields [second step conceptual — not in spec body, implied by
  ticket shape]. Download mirrors it: `POST /v1/files/{fileId}/downloadrequest` → `FileDownloadMessage.DownloadUrl`
  ("transient URL… expires after 5 minutes").
- `FileEntityMessage.EntityType` enum (verbatim): `Account`, `Association`, `AssociationOwner`, `AssociationUnit`,
  `Lease`, `OwnershipAccount`, `PublicAsset`, `Rental`, `RentalOwner`, `RentalUnit`, `Tenant`, `Vendor` — files
  attach to exactly one of these (task-history, bill, check, and architectural-request files have their own scoped
  endpoint families instead).
- Categories: `GET/POST /v1/files/categories`, `GET/PUT .../{fileCategoryId}` (`Name` ≤100; `IsEditable` read-only).
- Sharing: `GET/PUT /v1/files/{fileId}/sharing` — `FileSharingMessage` has one settings block per owning entity type
  (`Account`, `Rental`, `RentalUnit`, `Lease`, `Tenant`, `RentalOwner`, `Association`, `AssociationUnit`,
  `OwnershipAccount`, `AssociationOwner`, `Vendor`, `Committee`); on PUT you may only populate the block matching the
  file's actual owner entity (each block's note: "can only update this property if the file is a …'s file").

### Communications (`/v1/communications`)

- **Announcements**: `GET/POST /v1/communications/announcements`; `GET .../{announcementId}`;
  `GET .../{announcementId}/properties` (→ `PropertyMessage[]`, `Type` ∈ `Association`,`Rental`);
  `POST .../{announcementId}/expirationrequest` (expire now — announcements are never deleted).
  `AnnouncementPostMessage` required: `Subject` (≤100), `Body` (≤65,535; **>140 chars ⇒ not sent via SMS**),
  `NotifyAssociationTenants`, `IncludeAlternateEmail`, `PropertyIds[]` (rentals and/or associations). Read model
  `Channels[]` enum (verbatim): `None`, `ResidentCenter`, `Email`, `Sms`.
- **Emails**: `GET /v1/communications/emails` (**required** `sentdatetimefrom`/`sentdatetimeto`; `subject`,
  `recipientnameoremail`, `senderuserid`); `POST /v1/communications/emails` (`EmailPostMessage` — required
  `TemplateId`, `Subject`, `IncludeAlternateEmails`, `ExcludeDelinquentRecipients` (assoc owners flagged delinquent),
  `IncludeAssociationTenants`; exactly one of `PropertyIds[]` xor `RecipientIds[]`). **Body is template-only** — no
  free-text body; forbidden template ids per spec: 1 (Tenant Statement), 2 (Homeowner Statement), 3 (Rental Owner
  Statement), 123 (Association Tenant Invoice), 124 (Rental Tenant Invoice). `GET .../emails/{emailId}` and
  `.../{emailId}/recipients` (→ `EmailRecipientMessage`, `RecipientType` enum verbatim: `Tenant`,
  `AssociationOwner`, `RentalOwner`, `AssociationTenant`, `Applicant`, `Vendor`, `Staff`).
- **Phone logs**: `GET/POST /v1/communications/phonelogs`; `GET/PUT .../{phoneLogId}`. POST required: `Participant`
  (`PhoneLogParticipantPostMessage{*EntityType ∈ Vendor,RentalOwner,RentalTenant,AssociationOwner; *EntityId;
  UnitAgreement}`), `Subject` (≤255), `Description` (≤65,535), `CallDateTime` (UTC). **PUT cannot change the
  participant** (absent from `PhoneLogPutMessage`).
- **Templates**: `GET /v1/communications/templates`, `GET .../{templateId}` → `MailingTemplateMessage{Id, Name,
  Description, RecipientType}`; `RecipientType` enum (verbatim): `Tenants`, `AssociationOwners`, `RentalOwners`,
  `Vendors`, `Applicants`. Read-only (no template CRUD).

### Property groups (`/v1/propertygroups`)

`GET` (filters `propertyids[]`, `nameordescription`), `POST` (`PropertyGroupPostMessage` — required `Name` ≤127,
`PropertyIds[]`; `Description` ≤1000), `GET/PUT /{propertyGroupId}`. Groups mix rentals **and** associations
(`Properties[]` of `PropertyMessage{Id, Type ∈ Association|Rental, Href}`). "Property groups cannot be
created/updated using inactive… properties" (trap: a group containing a since-inactivated property can't be re-PUT
without dropping it). Groups are a reporting/filtering overlay; no GL meaning of their own.

### Resident Center users, retail cash, client leads

- `GET /v1/residentCenterUsers` (note the camel-case URL) — portal status per resident × unit agreement. Filters:
  `unitagreementids[]`, `userids[]`, `usertypes[]` (`Tenant`,`AssociationOwner`), `residentcenteruserstatuses[]`,
  `isautopayenabled`. `ResidentCenterUserStatus` enum (verbatim): `AccountExistsButNoEmailSent`, `PasswordSent`,
  `EmailFailed`, `SignedIn`, `Blocked`. `IsAutoPayEnabled` = has a *future scheduled* automatic payment — the
  operational flag behind recurring lease payments [payment records: accounting doc]. Read-only.
- `GET /v1/retailcashusers`; `GET/PUT /v1/retailcashusers/{userId}/{unitAgreementId}` — note the **composite key**
  (user + unit agreement). PUT body `{*IsEnabled}`: "If no retail cash account exists for the user, enabling will
  create one… You cannot disable a user who does not have an account yet." Retail cash = pay-rent-with-cash-at-store
  rails; the payments land on the lease/ownership ledger [accounting doc].
- `GET /v1/clientleads`, `GET /v1/clientleads/{clientLeadId}` — read-only feed from Buildium's "All Property
  Management" lead marketplace: `LeadStatus` enum (verbatim): `Unknown`, `New`, `Contacting`, `Qualifying`,
  `Closing`, `ClosedWon`, `ClosedLost`; `PricePaid`, `CreditRequest` (null unless credit requested), and a 30-value
  `PropertyType` enum (verbatim, Appendix C). Filter `includecreditedleads` defaults false. No GL linkage (the lead
  fee is a Buildium invoice to the PM company, outside the API).

---

## Trap list (consolidated)

1. **Deactivate-not-delete** everywhere: properties/associations via `inactivationrequest`; owners/vendors only via
   UI (`IsActive` read-only, no endpoint); leases/tenants/applicants/files/notes/tasks/work orders — no removal at all.
2. **Immutable-after-create:** unit→`PropertyId`; assoc unit→`AssociationId`; ownership account→`UnitId` (PUT is
   `DateOfPurchase` only); association tenant `MoveInDate`; work order↔task link; phone-log `Participant`;
   applicant *individual* notes (GET-only at `{noteId}`); rental owner `TaxInformation` (absent from PUT).
3. **Full-replace list semantics** (omitting = deleting): preferred vendors, amenities/features, work-order
   `LineItems`, owner `PropertyIds`, property-group `PropertyIds`, applicant-group `ApplicantIds`.
4. **Required-but-surprising params:** `GET /v1/leases/renewals` requires `esignaturestatuses`;
   `GET /v1/communications/emails` requires both sent-date bounds; meter-reading GET/DELETE require
   `readingdate`+`metertype`; vendor transactions require date bounds; `AssociationPutMessage` requires fiscal-year
   fields that POST doesn't accept.
5. **Derived/transient response fields:** `IsUnitListed`/`IsUnitOccupied` computed at query time;
   `LeaseRentMessage.BackdateCharges` always reads false; `RentalType` derived from `RentalSubType`;
   `AllTasksMessage` is a projection — the typed GET is the editable truth.
6. **Task PUTs post an update, not an edit:** `Message` replaces `Description` in every task Put message.
7. **Date format inconsistency:** most `lastupdatedfrom/to` want UTC `YYYY-MM-DDTHH:MM:SSZ`, but tasks/work-orders
   use bare `YYYY-MM-DD`; lease `createddatetimefrom/to` uses `YYYY-MM-DD HH:MM:SS`.
8. **Applicant status write-subset:** only `Undecided`, `Approved`, `Rejected`, `Cancelled`, `Deferred` are settable;
   `AddedToLease`/`AddedToDraftLease`/`New`/`Draft`/`Unknown` are system states.
9. **`POST /v1/rentals` auto-creates a default unit** if `Units` omitted — an integration that creates properties then
   units separately will strand phantom "default" units.
10. **Ownership-account resale guard:** `ReplaceExistingOwnershipAccount=false` makes the POST fail if the unit
    already has an account — pass `true` only for genuine ownership transfer (old account becomes `Past`).
11. **2025-07 drift (from the newer SDK):** adds account-wide `GET /v1/leases/rent`, `GET /v1/leases/recurringtransactions`,
    `GET /v1/leases/renewalhistory`, `GET /v1/applications/outstandingbalances`,
    `GET /v1/associations/ownershipaccounts/recurringtransactions`; no removals detected in this domain. The
    `BillTransactionIds` plural on work orders is foreshadowed in the 2024-12 description.

---

## Appendix A — `Country` enum

257 values, used by `AddressMessage.Country` and `SaveAddressMessage.Country`.
Listed verbatim in [reference/enums.md](reference/enums.md) rather than
repeated here. Note the values are CamelCase country names
(`UnitedStates`, `UnitedKingdom`, `BosniaandHerzegovina`), not ISO codes.

## Appendix B — Amenity enums (verbatim)

**Property `RentalFeaturesMessage.Features` (63):** `LaundryRoom`, `WheelchairAccess`, `DoorAttendant`, `Elevator`, `Parking`, `StorageUnits`, `Pool`, `FitnessCenter`, `TennisCourt`, `ClubHouse`, `Power`, `ParkingCommercial`, `SprinklerSystem`, `DockHighDoorsOrLoadingAvailable`, `Availability24Hours`, `AccentWalls`, `BasketballCourt`, `Bilingual`, `BoatDocks`, `BusinessCenter`, `CarWashArea`, `ChildCare`, `ClubDiscount`, `ConferenceRoom`, `Concierge`, `FreeWeights`, `FurnishedAvailable`, `GamingStations`, `Garage`, `Gate`, `GroceryService`, `GroupExercise`, `GuestRoom`, `Housekeeping`, `HouseSitting`, `JoggingWalkingTrails`, `LakeFront`, `LakeAccess`, `Library`, `MealService`, `MediaRoom`, `MultiUseRoom`, `NightPatrol`, `OnSiteMaintenance`, `OnSiteManagement`, `PackageReceiving`, `PerDiemAccepted`, `PlayGround`, `Racquetball`, `RecRoom`, `Recycling`, `Sauna`, `ShortTermLease`, `SmokeFree`, `Spa`, `Sundeck`, `Transportation`, `TVLounge`, `ValetTrash`, `Vintage`, `VolleyballCourt`, `WirelessInternet`, `HighSpeedInternet`

**Property `IncludedInRent` (12):** `Gas`, `Electric`, `Trash`, `Water`, `HotWater`, `Telephone`, `Heat`, `Cable`, `AirCon`, `Satellite`, `Sewer`, `BroadbandInternet`

**Unit `RentalUnitFeaturesMessage.Features` (53):** `CableReady`, `Microwave`, `HardwoodFloors`, `HighSpeedInternet`, `AirConditioning`, `Refrigerator`, `Dishwasher`, `WalkinClosets`, `BalconyOrDeckOrPatio`, `GarageParking`, `Carport`, `FencedYard`, `LaundryRoomOrHookups`, `Fireplace`, `CableReadyCommercial`, `HighSpeedInternetCommercial`, `AirConditioningCommercial`, `Heating`, `OvenOrRange`, `HeatElectric`, `HeatGas`, `HeatOil`, `PetsAllowed`, `Balcony`, `PrivateBalcony`, `PrivatePatio`, `Dryer`, `Heat`, `WD_Hookup`, `Washer`, `AdditionalStorage`, `Alarm`, `Carpet`, `CeilingFan`, `ControlledAccess`, `Courtyard`, `Disposal`, `DoubleSinkVanity`, `FramedMirrors`, `Furnished`, `Handrails`, `IndividualClimateControl`, `IslandKitchen`, `LinenCloset`, `Pantry`, `Satellite`, `Skylight`, `TileFlooring`, `VaultedCeiling`, `View`, `VinylFlooring`, `WheelChair`, `WindowCoverings`

## Appendix C — `ClientLeadMessage.PropertyType` enum (verbatim, 30)

`SingleHomeUpToThreeHundredThousand`, `SingleHomeThreeHundredToFiveHundredThousand`, `SingleHomeFiveHundredThousandToOneMillion`, `SingleHomeOverOneMillion`, `MultiFamilyTwoToFourUnits`, `MultiFamilyFiveToNineteenUnits`, `MultiFamilyTwentyToFortyNineUnits`, `MultiFamilyOverOneHundredUnits`, `OfficeLessThanTenThousandSqFt`, `OfficeTenThousandToOneHundredThousandSqFt`, `OfficeOverOneHundredThousandSqFt`, `RetailLessThanTenThousandSqFt`, `RetailTenThousandToOneHundredThousandSqFt`, `RetailOverOneHundredThousandSqFt`, `LightManufacturingUpToOneHundredThousandSqFt`, `LightManufacturingOverOneHundredThousandSqFt`, `WarehouseUpToOneHundredThousandSqFt`, `WarehouseOverOneHundredThousandSqFt`, `VacationOneToTwoUnits`, `VacationOverThreeUnits`, `ParkingGarage`, `OtherAssociation`, `BiotechMissionCritical`, `HOATwoToFortyNineUnits`, `HOAFiftyToNinetyNineUnits`, `HOAOverOneHundredUnits`, `COATwoToFortyNineUnits`, `COAFiftyToNinetyNineUnits`, `COAOverOneHundredUnits`, `MobileHomeCommunity`

(Note `MultiFamilyOverOneHundredUnits` follows `MultiFamilyTwentyToFortyNineUnits` — there is no 50–99 multifamily bucket in the enum.)

---

## Verified / Unverified

**Verified directly against `swagger.json` (2024-12):** every endpoint path+method table above; every required-field
list; every enum reproduced verbatim (RentalSubType, RentalType, UnitBedrooms, UnitBathrooms, Country (257),
LeaseStatus, LeaseType, TermType, RenewalOfferStatus, RentCycle/Frequency, Duration, LeaseTenant Status,
applicant/application/group statuses, e-signature statuses, board positions, delinquency statuses, architectural
Status/Decision, TaskType, TaskStatus, TaskPriority, SharedWith, EntryAllowed, entry-contact/participant/recipient
entity types, file EntityType, announcement Channels, template RecipientType, resident-center statuses, vendor
insuranceexpiration, TransactionType (23 values), amenity enums, client-lead enums); all quoted field descriptions
(Reserve, OperatingBankAccountId, BackdateCharges, LeaseType lifecycle text, ReplaceExistingOwnershipAccount,
BillTransactionId/WorkOrderId pairing, line-item replace warnings, 5-minute download URL, 140-char SMS limit,
forbidden email template ids, 24–48h syndication note); delete-endpoint inventory (grepped across all 261 paths);
`Bill{,Post}Message.WorkOrderId` cross-check; absence of `TaxInformation` from `RentalOwnerPutMessage`, of
`PropertyId` from unit PUT, of a status field from lease writes, of POST on `/v1/tasks`, of PUT on architectural
requests; 409 on lease-renewal POST; 2025-07 SDK drift list (new: `/v1/leases/rent`, `/v1/leases/recurringtransactions`,
`/v1/leases/renewalhistory`, `/v1/applications/outstandingbalances`,
`/v1/associations/ownershipaccounts/recurringtransactions`; all 2024-12 domain endpoints still present in the SDK).

**Unverified / inferred (flagged inline):** ID non-reuse across time; property→lease ePay cascade; the exact S3
multipart mechanics of upload tickets; that `RentalType` maps deterministically from `RentalSubType`; cosigners'
lack of ledger standing; UI-only deactivation for owners/vendors (inferred from absence of endpoints + read-only
`IsActive`); "the applicant funnel starts at `RentalApplicationUrl`" framing. Runtime behaviors (what status
transitions actually do at the stroke of midnight, welcome-email timing, renewal-offer state machine transitions)
are described from spec text only — not exercised against a live account, since developer.buildium.com is blocked
from this environment.
