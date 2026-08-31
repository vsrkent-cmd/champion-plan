<!--
Researched and verified against reference/openapi/buildium-openapi-v1.json
(Buildium OpenAPI 3.0, 261 paths / 410 operations / 436 schemas, 2024-12
snapshot), cross-checked against the 2025-07 Stainless-generated SDK.
Claims are tagged where they come from somewhere other than the spec.
-->

# Buildium REST API — Platform Mechanics Reference

Sources, in order of authority: **[spec]** = Buildium OpenAPI 3.0 spec, 2024-12 snapshot (`swagger.json`, 261 paths / 410 operations / 436 schemas, `info.version: "v1"`, server `https://api.buildium.com`); **[ruby-sdk]** = LeadSimple `buildium-ruby` (OpenAPI-generated, `lib/buildium-ruby/`); **[ts-sdk]** = `wpm-live-buildium` Stainless SDK, 2025-07 generation (`wpm/package/`); **[web]** = public web sources (Buildium's developer portal is blocked from this environment; third-party sources named inline). Anything not in the spec or an SDK is tagged `[conceptual — not in spec]`.

---

## 1. Authentication

**[spec]** `components.securitySchemes` — verbatim:

```json
"clientId":     { "type": "apiKey", "in": "header", "name": "x-buildium-client-id" },
"clientSecret": { "type": "apiKey", "in": "header", "name": "x-buildium-client-secret" }
```

Global `security` lists both schemes; **every request must carry both headers**. There is no OAuth, no token exchange, no expiry — static account-level API keys only. The [ts-sdk] confirms the exact header names in `client.js` and throws `'Could not resolve authentication method. Expected either clientID or clientSecret to be set...'` when missing; it reads `WPM_BUILDIUM_CLIENT_ID` / `WPM_BUILDIUM_CLIENT_SECRET` env vars by default.

From the spec's own Getting Started guide (`info.description`):

- The Open API requires a **Premium Subscription**. It is off by default; an administrator with *Application settings* access enables it: **Settings → Application settings → System preferences → Api settings → Open API toggle → Save**.
- Keys are created at **Settings → Developer Tools → Create API Key**: name/description, then **checkboxes selecting which pieces of Buildium data the key can access** — i.e., keys carry per-resource permission scopes. The secret is shown **once**; if lost, delete the key and create a new one.
- "Client IDs are similar to usernames... safe to share. Secrets are similar to passwords."
- Keys can be restricted "to particular Buildium entities or to **read-only access (GET resources only)**."
- **401 semantics (verbatim):** "If you forget it, make a mistake, or try to use information that's linked to a deleted key, the API will return a `401` response code." Spec response description on all 410 operations: *"The API key couldn't be authorized."*

**Permission scopes [spec]:** every operation's description embeds a required-permission block, e.g. `Rentals > Rental properties and units` – `View` (GETs) or `View` `Edit` (writes). The full scope inventory extracted from all operation descriptions (name, op count): Accounting > Bank Accounts (47 across four spelling variants), Bills (18), Budgets (4), Checks (1), General Ledger Accounts (9), General Ledger Transactions (15); Administration > Account Information (1), All Property Management (2), Application Settings (5), User Roles (2), Users (3); Associations > Architectural requests (7), Association owners and tenants (37), Associations and units (45), Ownership accounts/-Accounts (21), Ownership account transactions (20), Outstanding Balances (1); Communications > Announcements (5), Emails (4), Mailing Templates (2), Resident Center Users (1), Timelines (Phone Logs) (4); Documents > Files (11); Maintenance > Vendors (22), Work Orders (4); Rentals > Applicants (21), Lease Ledger (2), Lease Transactions/transactions (24), Leases (23), Listings (8), Outstanding Balances (1), Property Rental Owners (10), Rental properties and units (58), Tenants (19); Tasks > Tasks (32). A key lacking the scope gets **403** (*"The supplied credentials don't have permissions to access the resource."*), not 401.

**curl (minimal correct request):**

```bash
curl -s "https://api.buildium.com/v1/rentals?limit=50&offset=0" \
  -H "x-buildium-client-id: $BUILDIUM_CLIENT_ID" \
  -H "x-buildium-client-secret: $BUILDIUM_CLIENT_SECRET" \
  -H "Accept: application/json"
```

**Python requests:**

```python
import os, requests

session = requests.Session()
session.headers.update({
    "x-buildium-client-id": os.environ["BUILDIUM_CLIENT_ID"],
    "x-buildium-client-secret": os.environ["BUILDIUM_CLIENT_SECRET"],
    "Accept": "application/json",
})
resp = session.get("https://api.buildium.com/v1/rentals", params={"limit": 50, "offset": 0})
resp.raise_for_status()
rentals = resp.json()                     # JSON array of RentalMessage
total = int(resp.headers.get("X-Total-Count", 0))
```

Note: write requests must send `Content-Type: application/json`, or the API returns **415** (*"The Content-Type header on the request is missing or contains an unsupported value."* — declared on 186 operations) [spec].

---

## 2. Rate limiting

- **The spec declares no 429 response on any operation and contains no rate-limit documentation** (verified: 429 appears zero times across all 410 operations' responses) [spec]. Rate limiting is enforced but undocumented in the contract.
- `[conceptual — not in spec]` **[web]** Buildium's developer portal FAQ (developer.buildium.com, surfaced via search; corroborated by usecarly.com/blog/buildium-api): clients are limited to **10 concurrent requests**; exceeding it returns **429**, and Buildium's guidance is to retry after a short interval (~200 ms). Sandbox accounts have the same limit. Additionally the **query string is limited to 4096 characters** — exceeding it returns a 500.
- **[ts-sdk]** Stainless SDK behavior (read from `client.js`, authoritative for its own behavior):
  - `maxRetries` default **2** (so up to 3 attempts); `timeout` default **60 s** (Ruby SDK default is also 60 s).
  - Retries: connection errors, request timeouts, and HTTP **408, 409, 429, and ≥500**. A non-standard **`x-should-retry: true|false`** response header, if present, overrides everything.
  - Delay: honors **`retry-after-ms`** (milliseconds) first, then **`Retry-After`** (seconds or HTTP-date), but only if the resulting wait is `0 ≤ t < 60 s`; otherwise exponential backoff: `min(0.5 * 2^attempt, 8.0)` seconds, with jitter multiplying by `1 - random()*0.25` (i.e., up to 25% reduction).
  - `RateLimitError` is the typed error for 429.

**Recommended backoff (mirrors the Stainless algorithm, capped attempts):**

```python
import random, time, requests

def buildium_get(session, url, params=None, max_retries=5):
    for attempt in range(max_retries + 1):
        resp = session.get(url, params=params, timeout=60)
        if resp.status_code not in (408, 409, 429) and resp.status_code < 500:
            return resp                       # success or non-retryable error
        if attempt == max_retries:
            resp.raise_for_status()
        retry_after = resp.headers.get("Retry-After")
        if retry_after and retry_after.isdigit() and 0 <= int(retry_after) < 60:
            delay = int(retry_after)
        else:
            delay = min(0.5 * 2 ** attempt, 8.0) * (1 - random.random() * 0.25)
        time.sleep(delay)
```

Also cap **client-side concurrency at ≤10 in-flight requests** (a semaphore), since the published limit is concurrency-based, not requests-per-minute `[conceptual — not in spec]`.

---

## 3. Pagination

**[spec]** Verified from parameter definitions: **100 of 209 GET operations** carry the identical `limit`/`offset` pair (every list endpoint; the rest are single-resource GETs). Verbatim definitions:

- `limit` (query, integer, optional): "`limit` indicates the maximum number of results to be returned in the response. **`limit` can range between 1 and 1000 and the default is 50.**"
- `offset` (query, integer, optional): "`offset` indicates the position of the first record to return. **The `offset` is zero-based and the default is 0.**"

**Total count:** yes — 101 responses declare the **`X-Total-Count`** response header: *"The total number of records available in the overall result set of the request."* The body is a bare JSON array (no envelope). There is no cursor pagination anywhere in the spec. (One `Link` header exists in the spec, on `POST /v1/rentals` 201, pointing at the created unit — unrelated to pagination.)

**Correct paging loop:**

```python
def paginate(session, url, params=None, page_size=1000):
    params = dict(params or {})
    params["limit"] = page_size
    offset = 0
    while True:
        params["offset"] = offset
        resp = buildium_get(session, url, params)   # retrying GET from §2
        resp.raise_for_status()
        page = resp.json()
        yield from page
        if len(page) < page_size:   # short page => done. Primary stop condition.
            break
        offset += page_size         # advance by page size, not len(page)

items = list(paginate(session, "https://api.buildium.com/v1/leases"))
```

Stop condition: `len(page) < limit`. `X-Total-Count` can be used as a progress indicator/cross-check, but don't loop on `offset < total` alone — the total can change mid-pagination.

**Ordering caveats:** default sort order is unspecified in the spec. Offset pagination over a mutating collection can skip or duplicate rows when records are inserted/deleted between pages. Mitigations: (a) always pass a deterministic `orderby` (e.g. `orderby=Id`) so pages are stable; (b) for synchronization use the `lastupdatedfrom`/`lastupdatedto` window pattern (§7) rather than raw offset walks; (c) de-duplicate by `Id` downstream. `[inferred — standard offset-pagination behavior; the spec does not document snapshot isolation]`

---

## 4. Filtering & sorting

**[spec]** Recurring query parameters across all GET operations (name: operation count): `orderby` 100, `offset` 100, `limit` 100, `lastupdatedfrom`/`lastupdatedto` 19 each, `entityid`/`entitytype` 16 each, `updateddatetimefrom`/`updateddatetimeto` 13 each, `lastupdatedbyuserid` 13, `statuses` 11, `propertyids` 9, `name` 9, `startdate`/`enddate` 8 each, `associationids` 7, `status`/`email`/`readingdate`/`metertype`/`unitid`/`duedatefrom`/`duedateto`/`taskcategoryid`/`priorities`/`assignedtoid` 6 each, `transactiondatefrom`/`transactiondateto`/`createddatetimefrom`/`createddatetimeto`/`phone`/`unitids`/`tasktitle` 5 each, `ids`/`rentalownerids`/`unitagreementids` 4 each, `transactiontypes`/`glaccountids` 3, plus per-resource ones (`ownershipaccountids`, `leaseids`, `vendorids`, `billids`, `userids`, `roleids`, `taskids`, `routingnumbers`, `physicalfilenames`, ...). All parameter names are **lowercase** on the wire even though response properties are PascalCase.

- **Date-range params** are paired `*from`/`*to` (`lastupdated*`, `updateddatetime*`, `createddatetime*`, `transactiondate*`, `duedate*`, `startdate`/`enddate`). Date-times are ISO 8601 (`format: date-time`), plain dates `format: date`.
- **`orderby`** (verbatim, identical on all 100 list ops): "`orderby` indicates the field(s) and direction to sort the results in the response. See Bulk Request Options for more information." The referenced "Bulk Request Options" section is in Buildium's hosted docs, not in the spec snapshot. `[conceptual — not in spec]` The convention on the hosted portal is OData-style, e.g. `orderby=LastUpdatedDateTime desc`; treat exact field support as per-endpoint and test it.
- **Enum-valued filters** (all arrays): `statuses` (task: `New,InProgress,Completed,Deferred,Closed`; lease: `Active,Past,Future`), `leasestatuses`, `leasetypes` (`None,Fixed,FixedWithRollover,AtWill`), `applicationstatuses`, `approvalstatuses`, `priorities` (`Low,Normal,High`), `metertypes` (`Electric,Gas,Oil,Water,Sewer`), `transactiontypes` (23-value transaction enum, §Appendix), `accounttypes` (`Asset,Liability,Equity,Income,Expense`), `esignaturestatuses`, `delinquencystatuses`, `boardpositiontypes`, `buildingstatuses`, `usertypes`, etc.
- **Entity-id filters** are integer arrays: `propertyids`, `unitids`, `associationids`, `leaseids`, `ownershipaccountids`, `rentalownerids`, `vendorids`, `glaccountids`, `ids`, `userids`, `roleids`, `taskids`, `billids`, `operatingbankaccountids`, `unitagreementids`, `loggedbystaffuserids`. Generic polymorphic filter: `entitytype` (e.g. `Rental`/`Association`...) + `entityid`.

**Array serialization on the wire — verified, this is the integration-breaking detail:**

- **[spec]**: every array query parameter is declared `explode: true` (OpenAPI form style) ⇒ canonical format is the **repeated key**: `?statuses=New&statuses=InProgress`.
- **[ruby-sdk]**: every generated call uses `build_collection_param(..., :multi)` (`api_client.rb` L407–422) ⇒ repeated keys, matching the spec.
- **[ts-sdk]**: `client.js` L163–164 stringifies queries with `qs.stringify(query, { arrayFormat: 'comma' })` ⇒ **comma-separated**: `?statuses=New,InProgress`.

Two shipping SDKs use different formats, so the API evidently accepts both; **use repeated keys** (`explode`) as the spec-canonical form. Remember the 4096-char query-string ceiling (§2) when passing large id arrays — chunk id lists.

---

## 5. Error handling

**[spec]** Error body schemas, verbatim:

```json
"ApiErrorResponse": {
  "type": "object",
  "properties": {
    "UserMessage": { "type": "string" },
    "ErrorCode":   { "type": "string" },
    "Errors":      { "type": "array", "items": { "$ref": "#/components/schemas/ApiError" } }
  }
},
"ApiError": {
  "type": "object",
  "properties": { "Key": { "type": "string" }, "Value": { "type": "string" } }
}
```

Every declared 4xx/5xx response body references `ApiErrorResponse` (verified on `GET /v1/rentals` and sampled operations).

**Complete status-code census across all 410 operations [spec]** (code: operation count, canonical description verbatim):

| Code | Ops | Description (most common, verbatim) |
|---|---|---|
| 200 | 292 | OK |
| 201 | 100 | Created (`Location` header on all 100 POST-create ops) |
| 202 | 1 | Sent email. |
| 204 | 20 | OK - No Content. |
| 400 | 410 | Unable to process the request due to malformed request syntax or invalid parameters. |
| 401 | 410 | The API key couldn't be authorized. |
| 403 | 410 | The supplied credentials don't have permissions to access the resource. |
| 404 | 343 | Resource not found. |
| 409 | 24 | There is a request conflict with the current state of the target resource. |
| 415 | 186 | The Content-Type header on the request is missing or contains an unsupported value. |
| 422 | 297 | The request data could not be used to fulfill the request. |
| 503 | 5 | This service is currently unavailable. (only on the two file `downloadrequest` ops and the 3 association-owner-units ops) |

429 is **not declared** anywhere but occurs in practice (§2). 500 is likewise undeclared but real (e.g., oversized query strings).

- **401 vs 403:** 401 = the key pair itself is invalid/deleted/API not enabled. 403 = key is valid but lacks the required permission scope (or entity restriction) for this resource — fix in the key's checkbox config, not in code.
- **Validation errors** arrive as **422** with `ApiErrorResponse.Errors[]` as `{Key, Value}` pairs — `Key` is the offending field, `Value` the human-readable message; `UserMessage`/`ErrorCode` summarize. Malformed syntax/bad params yield 400. [spec structure; field semantics corroborated by ruby-sdk docs `ApiErrorResponse.md`]
- **[ts-sdk]** maps codes to typed errors: 400 `BadRequestError`, 401 `AuthenticationError`, 403 `PermissionDeniedError`, 404 `NotFoundError`, 422 `UnprocessableEntityError`, 429 `RateLimitError`, ≥500 `InternalServerError`, network `APIConnectionError` — note it types 429 despite the spec omitting it.

---

## 6. The two-step file upload / download pattern

**[spec]** — the upload operation's description, condensed but with all normative statements intact:

**Upload (2 requests):**
1. `POST /v1/files/uploadrequests` with file **metadata**. Response is a `FileUploadTicketMessage`. **"The response data will expire after 5 minutes. The file metadata will not be saved in the Buildium system if step 2 of this process is not completed successfully."**
2. POST the binary to the ticket's `BucketUrl` (AWS S3) as `multipart/form-data`: copy every `FormData` key/value **"in the order they were received in the response"**, then add a final field named **`file`** with the binary — **"This must be the last field in the form-data list."** Success returns **`204 No Content`** from S3; failures are AWS S3 REST errors, not Buildium errors.
3. **"The file identifier is not generated in this response. To retrieve the file identifier, call `/v1/files` and pass the `PhysicalFileName` value... into the `physicalfilenames` query parameter."**

Request model `FileUploadPostMessage` (required: `EntityType`, `FileName`, `Title`, `CategoryId`):

| Field | Type | Notes (verbatim constraints) |
|---|---|---|
| EntityType | enum | `Account, Association, AssociationOwner, AssociationUnit, Lease, OwnershipAccount, PublicAsset, Rental, RentalOwner, RentalUnit, Tenant, Vendor` |
| EntityId | int32 | id of the entity (omit for `Account`/`PublicAsset`) |
| FileName | string | required; "can not exceed 255 characters" |
| Title | string | required; ≤255 chars |
| Description | string | ≤1000 chars |
| CategoryId | int32 | from `GET /v1/files/categories` |

Response model `FileUploadTicketMessage`: `BucketUrl` (string, "AWS S3 Bucket Url."), `FormData` (object, string→string, "AWS Meta Data."), `PhysicalFileName` (string).

**No file-size limit is stated anywhere in the spec.** `[not in spec — check hosted docs before assuming]`

**Download (2 requests):** `POST /v1/files/{fileId}/downloadrequest` (no body) → `200` with `FileDownloadMessage`: `DownloadUrl` — verbatim: *"A transient URL that can be used to download the requested file. This URL expires after 5 minutes."* Then plain `GET` on that URL (no Buildium headers needed).

**Every occurrence of the pattern in the spec (14 operations):**

| Direction | Path | Request model |
|---|---|---|
| upload | `POST /v1/files/uploadrequests` | `FileUploadPostMessage` |
| download | `POST /v1/files/{fileId}/downloadrequest` | — |
| upload | `POST /v1/bills/{billId}/files/uploadrequests` | `CreateUploadFileRequestFilenamepostmessage` (`FileName` only) |
| download | `POST /v1/bills/{billId}/files/{fileId}/downloadrequest` | — |
| upload | `POST /v1/bankaccounts/{bankAccountId}/checks/{checkId}/files/uploadrequests` | `CreateUploadFileRequestFilenamepostmessage` |
| download | `POST /v1/bankaccounts/{bankAccountId}/checks/{checkId}/files/{fileId}/downloadrequests` | — |
| upload | `POST /v1/tasks/{taskId}/history/{taskHistoryId}/files/uploadrequests` | `TaskHistoryFileUploadPostMessage` (`FileName` only; works for all task types) |
| download | `POST /v1/tasks/{taskId}/history/{taskHistoryId}/files/{fileId}/downloadrequest` | — |
| upload | `POST /v1/associations/ownershipaccounts/architecturalrequests/{architecturalRequestId}/files/uploadrequests` | `CreateUploadFileRequestFilenamepostmessage` |
| download | `POST /v1/associations/ownershipaccounts/architecturalrequests/{architecturalRequestId}/files/{fileId}/downloadrequests` | — |
| upload | `POST /v1/rentals/{propertyId}/images/uploadrequests` | `CreateRentalImageUploadFileRequestAsyncPostmessage` |
| download | `POST /v1/rentals/{propertyId}/images/{imageId}/downloadrequests` | — |
| upload | `POST /v1/rentals/units/{unitId}/images/uploadrequests` | `CreateRentalImageUploadFileRequestAsyncPostmessage` |
| download | `POST /v1/rentals/units/{unitId}/images/{imageId}/downloadrequests` | — |

All uploads return `FileUploadTicketMessage`; all downloads return `FileDownloadMessage`. Note the path inconsistency: some download paths are singular `downloadrequest`, some plural `downloadrequests` — copy them exactly.

**Working upload code:**

```python
import requests

def upload_file(session, local_path, entity_type, entity_id, title, category_id):
    # Step 1: metadata -> presigned ticket (expires in 5 minutes)
    meta = {
        "EntityType": entity_type, "EntityId": entity_id,
        "FileName": local_path.split("/")[-1], "Title": title, "CategoryId": category_id,
    }
    t = session.post("https://api.buildium.com/v1/files/uploadrequests", json=meta)
    t.raise_for_status()
    ticket = t.json()

    # Step 2: multipart POST to S3. FormData fields FIRST (in received order),
    # the binary under the key 'file' LAST. No Buildium auth headers here.
    fields = list(ticket["FormData"].items())          # dict preserves order (py3.7+)
    with open(local_path, "rb") as fh:
        files = [(k, (None, v)) for k, v in fields] + [("file", (meta["FileName"], fh))]
        s3 = requests.post(ticket["BucketUrl"], files=files)
    assert s3.status_code == 204, s3.text              # S3 returns 204 No Content

    # Step 3: resolve the Buildium file id
    f = session.get("https://api.buildium.com/v1/files",
                    params={"physicalfilenames": ticket["PhysicalFileName"]})
    f.raise_for_status()
    return f.json()[0]["Id"]

def download_file(session, file_id, dest_path):
    r = session.post(f"https://api.buildium.com/v1/files/{file_id}/downloadrequest")
    r.raise_for_status()
    url = r.json()["DownloadUrl"]                      # valid 5 minutes
    blob = requests.get(url)                            # plain GET, no auth headers
    blob.raise_for_status()
    open(dest_path, "wb").write(blob.content)
```

---

## 7. Webhooks / change detection

**Verified [spec]: the 2024-12 spec exposes zero webhook, subscription, or event endpoints** (searched all 261 paths for `webhook`/`subscription`/`event`: none). There is no programmatic webhook management in the API contract.

`[conceptual — not in spec]` **[web]** Per third-party integration documentation (usecarly.com/blog/buildium-api; corroborating fragments from developer.buildium.com search snippets), Buildium has since added platform webhooks configured **in the UI only** (Settings → Developer Tools → Webhooks): ~7 event types spanning leases, units, properties, tenants (e.g. `Lease.Created`, `Tenant.Created`); payload authenticity via **HMAC-SHA256 signature over `timestamp + "." + body`**; endpoint must respond within **10 s**; redelivery at **1 min, 10 min, 1 hour**, then the event is dropped; **20 consecutive failures suspends the subscription**; **ordering is not guaranteed and duplicates occur** — consumers must be idempotent. Treat all of this as unverified third-party description and confirm against the live developer portal before relying on it.

**The spec-supported alternative is incremental polling.**

- `lastupdatedfrom` / `lastupdatedto` (date-time pair) exist on **19 list endpoints** [spec]: `/v1/associations`, `/v1/associations/ownershipaccounts/architecturalrequests`, `/v1/associations/units`, `/v1/associations/owners`, `/v1/associations/tenants`, `/v1/applicants`, `/v1/generalledger/transactions`, `/v1/leases`, `/v1/leases/tenants`, `/v1/rentals`, `/v1/rentals/owners`, `/v1/rentals/units`, `/v1/tasks`, `/v1/tasks/contactrequests`, `/v1/tasks/rentalownerrequests`, `/v1/tasks/residentrequests`, `/v1/tasks/todorequests`, `/v1/vendors`, `/v1/workorders`.
- `updateddatetimefrom` / `updateddatetimeto` exist on the **13 notes endpoints** (`/v1/{resource}/{id}/notes` for leases, applicants, applicant groups, associations, association owners, ownership accounts, association tenants, association units, lease tenants, rentals, rental owners, rental units, vendors).
- Response schemas carrying `LastUpdatedDateTime` (10): `AllTasksMessage`, `ApplicantMessage`, `AssociationArchitecturalRequestMessage`, `ContactRequestTaskMessage`, `GeneralLedgerTransactionMessage`, `LeaseMessage`, `RentalOwnerRequestTaskMessage`, `ResidentRequestTaskMessage`, `TaskHistoryMessage`, `ToDoTaskMessage`. (Note the asymmetry: e.g. `/v1/rentals` accepts `lastupdatedfrom` but `RentalMessage` does not expose `LastUpdatedDateTime` — you can window the query but not always sort/inspect the timestamp client-side.)
- Resources with **neither** filter (bank accounts, bills, GL accounts, files, units of some types, etc.) can only be synced by full re-enumeration + diff on `Id`/content hash. `[inferred from absence in spec]`

**Robust sync-cursor strategy** `[inferred — standard practice; spec provides the primitives only]`:

```python
from datetime import datetime, timedelta, timezone

OVERLAP = timedelta(minutes=10)   # absorbs clock skew + late-commit visibility

def sync(session, url, state):    # state = {"cursor": iso8601 or None}
    now = datetime.now(timezone.utc)
    params = {}
    if state["cursor"]:
        since = datetime.fromisoformat(state["cursor"]) - OVERLAP
        params["lastupdatedfrom"] = since.strftime("%Y-%m-%dT%H:%M:%SZ")
    params["lastupdatedto"] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    for item in paginate(session, url, params):       # §3 loop
        upsert(item)                                   # MUST be idempotent (key: Id)
    state["cursor"] = now.isoformat()                  # advance only after full success
```

Rules: (1) never trust your own clock for the cursor edge — always re-read an **overlap window** and upsert idempotently; (2) advance the cursor only after the whole window paged successfully; (3) pin `lastupdatedto` so records updated mid-crawl don't straddle pages; (4) deletions are not signaled — reconcile with periodic full `Id` sweeps.

---

## 8. Versioning & changelog

- All 261 paths are prefixed **`/v1`**; `info.version` is the string `"v1"` [spec]. There is no version header, no date-based versioning, no `/v2` anywhere in either SDK generation.
- The spec's `info.description` visibly **splices a changelog into the Getting Started text** (mid-sentence it jumps to: "…get all the [Rental Properties] response message now includes the property `IsBankAccount`… A `Country` property has been added to all Address messages."), showing Buildium ships **additive, in-place changes to v1** — new properties and endpoints appear without a version bump [spec].
- **Verified drift between the 2024-12 spec and the 2025-07 [ts-sdk]** — these operations exist in the SDK's generated resources but are absent from the spec's 261 paths (both facts machine-checked):
  - `GET /v1/leases/rent`
  - `GET /v1/leases/recurringtransactions`
  - `GET /v1/leases/renewalhistory`
  - `GET /v1/associations/ownershipaccounts/recurringtransactions`
  - `GET /v1/applications/outstandingbalances`
- **Implication:** never pin logic to an exhaustive endpoint or field list; tolerate unknown JSON properties (additive schema evolution is the norm), and treat any local spec snapshot as a floor, not a ceiling. The [ts-sdk] explicitly supports calling undocumented endpoints (`client.get('/some/path', …)`) for the same reason.

---

## 9. Administration endpoints — integration start-up metadata

All GET-only [spec]:

| Endpoint | Returns | Why it matters at start-up |
|---|---|---|
| `GET /v1/administration/account` (scope: `Administration > Account Information` – View) | `AccountInfoMessage`: `Id`, `CompanyName`, `Url`, `Contact` (ContactInfoMessage), `AccountingSettings` → `AccountingBookId`, `DefaultBankAccountId`, `DefaultAccountingBasis` (`Accrual`\|`Cash`), `TrustAccountWarning` (`Off`\|`ByProperty`\|`ByRentalOwner`), `FiscalYearEndMonth`, `FiscalYearEndDay` | Identifies which Buildium account the key belongs to (multi-tenant safety), and the **accounting basis + fiscal year** every financial calculation must respect. Also a cheap auth smoke-test. |
| `GET /v1/administration/accountinglockperiod` | `AccountingLockPeriodMessage`: `Global.LockDate` ("Financial transactions on or prior to this date will be locked."), `Overrides[]` ({Property, LockDate}), `FinancialAdministratorUserIds[]` (users who may still post in locked periods) | Any transaction write dated ≤ LockDate will be rejected — check before posting historical transactions/journal entries. |
| `GET /v1/administration/residentsettings/partialpaymentsettings` | `PartialPaymentSettingsMessage`: `RequirePaymentsInFull` (bool) | Determines whether resident payments below the balance due are possible — gates payment-integration logic. |
| `GET /v1/users` (filters: `userids`, `usertypes` = `Staff`\|`RentalOwner`\|`Vendor`, `status`, `roleids`, name/email) | `UserMessage[]`: `Id`, `UserTypes[]`, `IsActive`, `LastLogin` (nullable), `FirstName`, `LastName`, `CompanyName`, `Email`, `AlternateEmail`, `PhoneNumbers[]`, `UserRole`, `IsCompany` | Needed to resolve `AssignedToUserId`/`lastupdatedbyuserid` etc. into people, and to map `FinancialAdministratorUserIds`. |
| `GET /v1/userroles` | `UserRoleMessage[]`: `Id`, `Name`, `Description`, `NumberOfUsers` | Role ids for filtering `/v1/users?roleids=`. |

Recommended boot sequence: call `/v1/administration/account` (auth + tenant check) → `/v1/administration/accountinglockperiod` (cache LockDate) → cache `/v1/users` + `/v1/userroles` for id→name resolution. `[inferred]`

---

## 10. Enum inventory

All 242 enum-typed properties, collapsing to 81 distinct value sets, are
generated verbatim from the spec into [reference/enums.md](reference/enums.md).
Regenerate with `python3 docs/buildium/tools/gen_reference.py` rather than
maintaining a second copy here.

---

## Verified / Unverified

**Spec-verified (machine-checked against swagger.json):** security scheme header names and global security; server URL; 261 paths / 410 ops / 209 GETs / 436 schemas; `limit` 1–1000 default 50, `offset` zero-based default 0, on exactly 100 list GETs; `X-Total-Count` on 101 responses; full status-code census and verbatim descriptions; `ApiErrorResponse`/`ApiError` shapes; all array query params declared `explode: true`; the full filter-param frequency table; all 14 file upload/download operations, their models, the 5-minute expiries, S3 form-field ordering, 204 semantics, and the `physicalfilenames` id-resolution step; zero webhook endpoints; the 19 `lastupdatedfrom` and 13 `updateddatetimefrom` endpoints; the 10 schemas with `LastUpdatedDateTime`; the 5 drift endpoints absent from the spec; all administration/user schemas; the permission-scope inventory; the entire enum appendix (242 enum properties, 81 distinct sets).

**SDK-observed:** Ruby `:multi` (repeated-key) array serialization and 60 s default timeout [ruby-sdk]; Stainless comma array serialization, maxRetries=2, retry set {connection, 408, 409, 429, ≥500}, `retry-after-ms`/`Retry-After`/`x-should-retry` handling, backoff `min(0.5·2^n, 8) s` with ≤25% jitter, 60 s timeout, env-var names, typed error map, presence of the 5 drift endpoints [ts-sdk].

**Web-sourced (unverified against a first-party document from this environment):** the 10-concurrent-request rate limit, ~200 ms retry guidance, 4096-char query-string limit (developer.buildium.com FAQ via search snippets; usecarly.com); all webhook details in §7 — event types, signature scheme, retry schedule, suspension rule (usecarly.com blog; third-party). Sources: developer.buildium.com, usecarly.com/blog/buildium-api.

**Inferred (labeled inline):** offset-pagination consistency caveats; the sync-cursor overlap strategy; the boot sequence in §9; the OData-ish `orderby` value syntax (the spec points to a "Bulk Request Options" section not present in the snapshot).

**Not stated anywhere available:** file-size limits for uploads; the default sort order of list endpoints; the exact per-endpoint `orderby` field whitelist; rate-limit reset semantics (whether Buildium sends `Retry-After` on 429).
