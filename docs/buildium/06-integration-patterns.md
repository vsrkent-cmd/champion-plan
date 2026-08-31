# Integration patterns — writing code against Buildium

How to actually build on this API. Every rule here is either verified in
`reference/openapi/buildium-openapi-v1.json` or explicitly marked otherwise.
The working implementation of everything below is
[`examples/buildium_client.py`](examples/buildium_client.py).

---

## 1. The client

```python
import requests

session = requests.Session()
session.headers.update({
    "x-buildium-client-id": CLIENT_ID,          # header names are exact,
    "x-buildium-client-secret": CLIENT_SECRET,  # and case-insensitive per HTTP
    "Accept": "application/json",
})
BASE = "https://api.buildium.com"
```

Both headers go on **every** request — there is no token exchange, no session,
no OAuth flow. The spec declares them as two separate `apiKey` security
schemes, and `security` at the root requires both.

Two failures that look alike but aren't:

| Status | Meaning | Fix |
| --- | --- | --- |
| `401` | The id/secret pair is wrong or deleted, or the account's Open API toggle is off | Re-check credentials; confirm Settings → Application settings → Api settings is on |
| `403` | Credentials are fine; the **key lacks the permission area** for this endpoint | Grant the area in Settings → Developer Tools. See [reference/permissions.md](reference/permissions.md) |

Treating a 403 as "record not found" is the single most common wasted debugging
hour on this API. The permission matrix lists the area each of the 410
operations needs.

## 2. Query parameters

### Arrays are repeated keys, not comma-joined

Spec-verified: array params declare `explode: true`, and Buildium's own SDK
sends them with the `:multi` collection format.

```
GET /v1/generalledger/transactions?glaccountids=12&glaccountids=13   ✅
GET /v1/generalledger/transactions?glaccountids=12,13                ❌
```

The spec declares every array parameter `explode: true`, which means repeated
keys, and Buildium's own Ruby SDK sends them that way (`:multi`). Confusingly,
the newer Stainless-generated TypeScript SDK sends `arrayFormat: 'comma'`
instead, and evidently works — so the server appears to accept both. Send
repeated keys anyway: it is what the contract actually specifies, and it is
what `requests` produces for free from a list
(`params={"glaccountids": [12, 13]}`).

Watch the URL length when the array is large. Buildium caps the query string at
**4096 characters and returns a 500 past it** `[web-sourced]` — a few hundred GL
account ids will get you there. Chunk the ids and merge the results rather than
discovering the ceiling in production.

### Never send `None`

A `None` that reaches the query string becomes the literal `"None"`. Strip
empty values before the call; the reference client's `_clean_params` does this.

### Dates

Date filters take `YYYY-MM-DD`. Date-*time* filters (the `lastupdated*` family)
take `YYYY-MM-DDTHH:MM:SSZ` — Buildium says so in the parameter description, and
it means UTC. Convert before formatting; don't send a local timestamp with a `Z`
glued on.

## 3. Paging

`offset` is zero-based (default `0`), `limit` ranges **1–1000 with a default of
50**. The 100 list endpoints are perfectly uniform about this. Responses are
bare JSON arrays with no envelope and no next cursor — but the total *is*
available: `X-Total-Count` is declared on 101 responses ("the total number of
records available in the overall result set of the request"). Creates return a
`Location` header on 100 operations.

```python
def paginate(path, **params):
    offset, size = 0, 1000
    while True:
        page = get(path, offset=offset, limit=size, **params)
        if not page:
            return
        yield from page
        if len(page) < size:      # short page == last page
            return
        offset += size
```

Always ask for 1000. The rate limit counts requests, not records, so a default
`limit=50` makes an extraction 20× more likely to get throttled for no benefit.

A cheap `limit=1` call reads `X-Total-Count` without pulling data — useful for
progress bars, and for sanity-checking a walk that returned fewer rows than you
expected.

**Paging is not a snapshot.** Offsets are recomputed per request against live
data, so rows created or updated mid-walk can shift across page boundaries —
you may see a record twice or miss one. The spec never states a default sort
order either, so don't assume one. For extractions that must be complete, sort
by a stable key (`orderby=Id`), or compare the row count you collected against
the `X-Total-Count` you started with and re-run if they disagree.

## 4. Rate limits and retries

Buildium returns `429` when you exceed its limit; published guidance is a short
pause (~200 ms) and retry. `[web-sourced — the vendored spec documents neither
the limit nor 429 as a declared response]`

Retry `429` and `503`. Do **not** retry `400`, `401`, `403`, `404`, `409`,
`415`, or `422` — those are answers, not weather, and repeating them just burns
your budget. Honor `Retry-After` when present; otherwise exponential backoff
with jitter, so parallel workers don't re-collide on wake:

```python
delay = min(60.0, 2 ** attempt) * (0.5 + random.random() / 2)
```

Keep concurrency modest. The rate limit is on concurrent requests, so a
thread pool of 4–8 with backoff beats 50 workers thrashing.

## 5. Errors

```json
{
  "UserMessage": "...",
  "ErrorCode": "...",
  "Errors": [{ "Key": "Lines[0].GLAccountId", "Value": "..." }]
}
```

The `Errors` array carries the field-level detail, and it is the only part that
tells you *why* a write was rejected. Log all three parts — a bare status code
plus "request failed" makes a 422 impossible to diagnose after the fact.

Codes the API declares across its operations: `200 201 202 204 400 401 403 404
409 415 422 503` (counts in [reference/status-codes.md](reference/status-codes.md)).
`409` shows up on conflicting state changes (notably reconciliation steps);
`415` means you forgot `Content-Type: application/json`.

## 6. Writes: PUT replaces, PATCH is rare

Buildium's `PUT` endpoints are full-resource replacements. Send the complete
desired state — a field you omit is cleared, not preserved. Always
read-modify-write:

```python
current = get(f"/v1/rentals/{property_id}")
current["Name"] = new_name
put(f"/v1/rentals/{property_id}", current)   # send it all back
```

`PATCH` exists on exactly four paths in the whole API — `/v1/bills/{billId}`
and the three partial-payment-settings endpoints (account-level, lease, and
ownership account) — so partial update is the exception, not the rule.

There is **no DELETE for anything financial.** Only 12 DELETE endpoints exist,
all for attachments and minor records (files, images, appliances, board members,
a listing, a move-out, meter-reading summaries). Ledger entries, bills,
payments, deposits, checks, and reconciliations cannot be deleted through the
API — plan for correcting entries, not deletions.

## 7. Idempotency

There is no idempotency-key header. A retried `POST` that actually reached
Buildium creates a **second** transaction, and since financial records can't be
deleted, cleaning that up is manual.

So: never blind-retry a write. On a timeout or ambiguous failure, re-read before
re-sending — query the collection for the record you were creating (by date,
amount, and entity) and only post again if it isn't there. Keep your own
dedupe key (external system id + amount + date) in the `Memo` or a note field so
the check is cheap.

## 8. Incremental sync

**The API contract has no webhooks** — there is not one webhook, subscription,
or event path among the 261. (Buildium is reported to offer UI-configured
webhooks separately `[web-sourced — not in the spec, and not manageable through
the API]`; if you go that route, treat deliveries as unordered and possibly
duplicated, and reconcile against a poll.) The pattern the API itself supports
is polling `lastupdatedfrom` / `lastupdatedto`.

Exactly 19 collection endpoints support it:

`/v1/applicants` · `/v1/associations` · `/v1/associations/owners` ·
`/v1/associations/ownershipaccounts/architecturalrequests` ·
`/v1/associations/tenants` · `/v1/associations/units` ·
`/v1/generalledger/transactions` · `/v1/leases` · `/v1/leases/tenants` ·
`/v1/rentals` · `/v1/rentals/owners` · `/v1/rentals/units` · `/v1/tasks` ·
`/v1/tasks/contactrequests` · `/v1/tasks/rentalownerrequests` ·
`/v1/tasks/residentrequests` · `/v1/tasks/todorequests` · `/v1/vendors` ·
`/v1/workorders`

Notes sub-resources use a different parameter name for the same idea —
`updateddatetimefrom` / `updateddatetimeto`, on 13 endpoints (the `/notes`
collections under applicants, associations, association owners/tenants/units,
ownership accounts, leases, lease tenants, rentals, rental owners, rental units,
and vendors).

Everything else — bank transactions, bills, lease transactions, deposits,
checks — has **no incremental filter**. For those you re-pull a moving date
window (say, the last 90 days) and reconcile by id on your side.

Three rules for a sync that doesn't lose data:

1. **Overlap the window.** Rewind the cursor a few minutes each run. Clocks
   differ, and a record written in the same second as your high-water mark can
   land on either side of it.
2. **Make downstream writes idempotent**, because overlap guarantees you'll
   reprocess records. Upsert by Buildium `Id`.
3. **Deletions are invisible.** `lastupdated` reports changes, never removals,
   and the API can't tell you a record is gone. Periodically re-pull a full
   window and reconcile ids to catch anything that disappeared.

Store the cursor as the time *you started the run*, not the max
`LastUpdatedDateTime` you saw — the latter drifts forward past records that were
mid-write when you queried.

## 9. Files: two steps, two hosts

Both directions are a request-then-transfer dance, and this pattern appears on
14 endpoints (files, bills, checks, tasks, architectural requests, unit images).

**Upload:**

```python
ticket = post("/v1/files/uploadrequests", {
    "EntityType": "Rental", "EntityId": property_id,
    "FileName": "invoice.pdf", "Title": "March invoice",
    "CategoryId": category_id,
})
with open(path, "rb") as fh:
    fields = list(ticket["FormData"].items()) + [("file", ("invoice.pdf", fh))]
    requests.post(ticket["BucketUrl"], files=fields).raise_for_status()
```

Step 2 goes to **S3, not Buildium** — send no Buildium auth headers, and append
the `file` part **last**; S3 ignores fields that follow it.

**Download:** `POST .../downloadrequest` returns `{"DownloadUrl": ...}` that
**expires after 5 minutes** (spec-verbatim). Request it at the moment of use.
Never store it in a database or hand it to a job that might run later.

## 10. Money and dates

- Amounts are JSON numbers. Parse them into `Decimal`, not `float`, the moment
  they arrive, and compare at 2dp. Floats will cost you a penny on a
  reconciliation eventually, and pennies are what reconciliations are made of.
- The GL has **one `Date` per transaction** — there is no separate posting date.
  Lock periods, date filters, and basis calculations all key off that one field.
- `Cash` vs `Accrual` is not a display toggle; it changes which lines are
  counted. Pin the basis explicitly on every balance and ledger call, and never
  mix bases inside one report.

## 11. Testing without wrecking the books

Buildium has no sandbox tier in the spec, and writes post to the real ledger
immediately. Practical approach:

- Develop against a **read-only API key** by default; hold the write-scoped key
  in a separate credential the code only picks up when explicitly enabled.
- Do write-path development against a dedicated test property in a trial or
  demo Buildium account, never the production portfolio.
- Assert balance before posting. A journal entry that doesn't balance is a `422`
  in production; catching it locally is one line of code
  (`assert_balanced` in the reference client).
- Record every write's response id in your own log, so an ambiguous retry is
  answerable without hunting through the UI.
- Set an accounting lock period in Buildium for closed months. It's the only
  server-side guard that stops a buggy backfill from rewriting a closed period,
  and it's read-only via the API — so it can't be undone by your code.

## 12. Startup checklist for a new integration

1. `GET /v1/administration/account` — confirm credentials and read the account's
   accounting settings (default basis, fiscal year end, trust-account warning
   mode).
2. `GET /v1/glaccounts` — cache the chart of accounts; you need the ids for
   nearly every accounting read, since `glaccountids` is a *required* filter on
   the GL endpoints.
3. `GET /v1/administration/accountinglockperiod` — know which dates are closed
   before you try to write to them.
4. `GET /v1/bankaccounts` — map bank accounts to their GL accounts.
5. Only then start syncing entities.
