<!--
Module review. Verified against reference/openapi/buildium-openapi-v1.json;
claims from outside the spec are tagged [web-sourced], [inference] or
[conceptual — not in spec]. See ../07-gotchas.md for the API-wide traps this
builds on.
-->

# Engineering review — building the Hub GL module on the Buildium REST API

**Scope:** the general-ledger surface of the Buildium Open API v1 — `/v1/glaccounts`,
`/v1/glaccounts/balances`, `/v1/generalledger`, `/v1/generalledger/transactions`,
`/v1/generalledger/journalentries` — as it can actually be used by Hub for extraction,
reporting, sync, and write-back.

**Ground truth:** the vendored OpenAPI 3.0 spec
(`docs/buildium/reference/openapi/buildium-openapi-v1.json`, 2024-12). Everything below is
spec-verified unless tagged `[inference]`, `[web-sourced]`, or `[conceptual — not in spec]`.
This review builds on `docs/buildium/01-accounting-core.md` (field-by-field schemas) and
`06-integration-patterns.md` / `07-gotchas.md` (client mechanics); it does not re-derive them.

**Verdict up front:** yes, a complete, tie-out-able GL can be extracted, cached, and
reconciled — but only via a bulk-extraction discipline the API does not hand you, and with
one genuinely dangerous gap: **read-side journal lines carry a signed `Amount` with no
debit/credit flag and no documented sign convention.** The sign-mapping layer is the
highest-risk code in the module and must be empirically calibrated and continuously
re-validated against `/v1/glaccounts/balances`.

---

## 1. Pulling a complete general ledger

### 1.1 The constraints, verified

| Endpoint | Required params | Pages over | Notes |
|---|---|---|---|
| `GET /v1/glaccounts` | none | accounts | `limit` 1–1000, default 50; `X-Total-Count` header |
| `GET /v1/generalledger` | `accountingbasis`, `glaccountids[]`, `startdate`, `enddate` | **accounts** (entries nested, unbounded) `[inference from response shape]` | one `GeneralLedgerMessage` per account |
| `GET /v1/generalledger/transactions` | `glaccountids[]`, `startdate`, `enddate` | transactions | `lastupdatedfrom/to` optional; no basis param |
| `GET /v1/glaccounts/balances` | `accountingbasis`, `asofdate` | balance rows | `glaccountids` optional here |

"Give me everything" is not a legal request. The extraction algorithm is therefore:

1. **Enumerate the chart of accounts** — `GET /v1/glaccounts?limit=1000` (a real COA is one
   page; 300 accounts ≪ 1000). Cache `Id`, `Type`, `SubType`, `IsActive`, `IsBankAccount`,
   `ParentGLAccountId`. Include inactive accounts — they still hold history and there is no
   `isactive` filter anyway.
2. **Chunk the account-id list.** Arrays are repeated keys
   (`glaccountids=12&glaccountids=13` — the spec declares `explode: true`). The query
   string caps at ~4096 chars and returns a 500 past it `[web-sourced]`. At ~20 chars per
   repeated key with a 7-digit id, the hard ceiling is ~195 ids; **use 100 ids per chunk**
   and never think about it again. 300 accounts → 3 chunks.
3. **Chunk the date range** into calendar months (aligns with statements and lock periods,
   and bounds page counts per request).
4. **Page at `limit=1000`, `orderby=Id`** (offset paging is not a snapshot; a stable sort
   plus an `X-Total-Count` check catches drift — see `06-integration-patterns.md` §3).
5. **Deduplicate by transaction `Id`.** This step is not optional and is easy to miss:
   `glaccountids` on `/generalledger/transactions` matches a transaction if **any** journal
   line hits one of the ids, and returns the **whole** transaction. Since every double-entry
   transaction touches ≥2 accounts, chunking the id list means most transactions come back
   from ≥2 chunks. Upsert by `Id`; never blind-append.

### 1.2 The loop

```python
from decimal import Decimal
from itertools import islice

CHUNK = 100          # ids per request; hard ceiling ~195 at 4096-char query cap
PAGE = 1000          # always ask for the max; rate limit counts requests, not rows

def chunked(seq, n):
    it = iter(seq)
    while batch := list(islice(it, n)):
        yield batch

def month_windows(start, end):
    """Yield (first_day, last_day) calendar-month windows covering [start, end]."""
    cur = start.replace(day=1)
    while cur <= end:
        nxt = (cur.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
        yield max(cur, start), min(nxt - dt.timedelta(days=1), end)
        cur = nxt

def extract_ledger(client, start, end):
    accounts = client.paginate("/v1/glaccounts")          # includes inactive; keep them
    ids = [a["Id"] for a in accounts]
    seen: set[int] = set()
    for lo, hi in month_windows(start, end):
        for id_chunk in chunked(ids, CHUNK):
            for txn in client.paginate(
                "/v1/generalledger/transactions",
                glaccountids=id_chunk,                    # requests encodes as repeated keys
                startdate=lo.isoformat(),
                enddate=hi.isoformat(),
                orderby="Id",
            ):
                if txn["Id"] in seen:                     # chunks overlap by construction
                    continue
                seen.add(txn["Id"])
                upsert_transaction(txn)                   # store header + Journal.Lines
                                                          # with Decimal(str(amount))
```

`client.paginate` is the reference client's generator
(`docs/buildium/examples/buildium_client.py`) — `offset += 1000` until a short page,
`_clean_params` stripping `None`s, 429/503 backoff.

### 1.3 Request-count math: 300 accounts × 24 months

- Floor: 3 id-chunks × 24 month-windows = **72 requests** if every chunk-month fits in one
  page.
- Realistic volume: a portfolio at that COA size posting ~10,000 GL transactions/month,
  each returned by ~2 of the 3 chunks → ~6,700 rows per chunk-month → 7 pages →
  3 × 7 × 24 ≈ **500 requests**. Add the COA pull and a per-window `limit=1`
  `X-Total-Count` sanity probe: **call it 550**.
- Against a ~10-concurrent-request cap with ~200 ms/request `[web-sourced — limits are not
  in the spec]`, 6–8 workers with jittered backoff sustain ~15–25 req/s in the best case,
  realistically 5–10. **550 requests ≈ 1–2 minutes.** Even a 100k-txn/month portfolio
  (~5,000 requests) is ~10–20 minutes. **A full historical backfill is a coffee break, not
  an overnight job — practical, and cheap enough to re-run monthly as a full audit sweep.**

Tempting non-optimization to refuse: querying only a "covering" subset of accounts (e.g.
just balance-sheet accounts, betting every transaction touches one). A journal entry
posted between two income accounts breaks the bet. Query all ids, dedupe.

---

## 2. Trial balance: can we prove debits = credits?

### 2.1 What the spec actually gives you

- `GeneralLedgerTransactionMessage.Journal.Lines[]` (`GeneralLedgerJournalLineMessage`):
  `GLAccount` (full embedded `GLAccountMessage`), **`Amount` (double, signed)**,
  `IsCashPosting`, `ReferenceNumber`, `Memo`, `AccountingEntity`. **There is no
  `PostingType` on any read model.** The only arithmetic statement in the spec is
  `TotalAmount` = "Sum of all `Journal.Lines.Amount` entries in the transaction."
- `GeneralLedgerMessage` (from `/v1/generalledger`): per account, `BeginningBalance`,
  `TotalAmount`, and `Entries[]` (`GeneralLedgerEntryMessage`: transaction `Id`, `Date`,
  `Description`, signed `Amount`, running `Balance`, `TransactionType`,
  `AccountingEntity`).
- On the **write** side (`GeneralJournalEntryLineSaveMessage`) you send
  `PostingType: "Debit"|"Credit"` + positive `Amount`. Read and write models of the same
  entry are different shapes.

The spec never states the sign convention. Note the internal tension: if the convention
were globally "debit = +, credit = −", every balanced transaction's line sum — and hence
`TotalAmount` — would be zero, which would make the field pointless. That suggests signs
are relative to something (the account's natural direction, or the register presentation),
i.e. **any convention you code is a hypothesis until tested**. Treat the mapping as
`[conceptual — not in spec]` no matter how obvious it looks in sample data.

### 2.2 How to derive debit/credit safely

Make the convention a *calibrated config value*, not a hard-coded assumption:

```python
# One-time calibration, then a permanent regression check in CI against live data.
def calibrate_sign_convention(client, company_entity_id, gl_debit, gl_credit):
    """Post a known JE, read it back, learn the sign convention empirically."""
    created = client.post("/v1/generalledger/journalentries", {
        "AccountingEntity": {"Id": company_entity_id, "AccountingEntityType": "Company"},
        "Date": dt.date.today().isoformat(),
        "Memo": "HUB-CALIBRATION do-not-delete",
        "Lines": [
            {"GLAccountId": gl_debit,  "PostingType": "Debit",  "Amount": 1.23},
            {"GLAccountId": gl_credit, "PostingType": "Credit", "Amount": 1.23},
        ],
    })
    txn = client.get(f"/v1/generalledger/transactions/{created['Id']}")
    signs = {ln["GLAccount"]["Id"]: Decimal(str(ln["Amount"]))
             for ln in txn["Journal"]["Lines"]}
    # Record: sign of the known-debit line, sign of the known-credit line,
    # per account Type. Repeat across an Asset/Expense pair and a
    # Liability/Income pair — the convention may be Type-relative.
    return signs
```

Run it against at least one account of each `Type` (Asset, Liability, Equity, Income,
Expense) and against a contra account, because the two live hypotheses —
(a) sign encodes debit/credit absolutely, (b) sign encodes increase/decrease in the
account's natural direction — **agree on asset/expense accounts and disagree on
liability/equity/income accounts.** A convention validated only on a bank account will
silently flip the credit side of the trial balance.

### 2.3 The trial balance itself, and the tie-out

```python
def trial_balance(client, as_of, basis="Accrual"):
    rows = client.paginate("/v1/glaccounts/balances",
                           accountingbasis=basis, asofdate=as_of.isoformat(),
                           orderby="Id")
    tb = {r["GLAccount"]["Id"]: Decimal(str(r["TotalBalance"])) for r in rows}
    # Proof 1 (raw-signed hypothesis): every posting is balanced and Buildium never
    # closes periods via visible entries, so if balances are debit-signed,
    # sum over ALL accounts == 0.
    zero_sum = sum(tb.values())
    # Proof 2 (natural-direction hypothesis): Assets + Expenses == Liab + Equity + Income.
    by_type = aggregate_by_type(rows)   # using cached COA Type per account
    natural = (by_type["Asset"] + by_type["Expense"]
               - by_type["Liability"] - by_type["Equity"] - by_type["Income"])
    return tb, zero_sum, natural       # exactly one of the two should be ~0
```

Whichever identity holds (to the cent, in `Decimal`) *is* your convention — pin it in
config, assert it on every sync, and **alert if it ever stops holding**, because that means
either Buildium changed a convention or your extraction dropped lines.

Second, independent tie-out: recompute each account's balance from your **stored lines**
(Σ signed `Amount` per account, inception → `as_of`) and diff against `TotalBalance` from
`/v1/glaccounts/balances` at the same date and basis. Any nonzero diff means missed
transactions, a deleted transaction (invisible to sync — §6), or a sign bug. This is the
single most valuable check the module can run (§9).

Caveats that will otherwise burn you:

- **Parents are not rollups in the data.** `/v1/glaccounts/balances` returns parent and
  child accounts as independent rows; nothing in the response rolls `SubAccounts` into the
  parent `[inference from response shape]`. Roll up client-side or you will double-count
  when you do it half-way.
- **No closing entries visible.** Balances are inception-to-date; income/expense balances
  accumulate forever. A balance sheet needs retained earnings computed as
  Σ(Income − Expense) — the API will not do it (§8).
- Parse every amount as `Decimal(str(x))` on arrival. The schema type is `double`; float
  accumulation across a few hundred thousand lines *will* produce off-by-a-penny tie-out
  failures that look like data bugs.

---

## 3. Two read shapes, four jobs

| Job | Use | Why |
|---|---|---|
| **Financial statements** (P&L for a period, balance-sheet movement) | `GET /v1/generalledger` | It is the only read that hands you `BeginningBalance` and period `TotalAmount` per account under a stated basis — the statement numbers directly, no sign-convention arithmetic of your own. One request per (id-chunk × period). |
| **Drill-down** ("what's inside this number") | `/v1/generalledger` `Entries[]` → `GET /v1/generalledger/transactions/{Id}` | `GeneralLedgerEntryMessage.Id` is the transaction id (spec-verbatim: "unique identifier of the transaction associated with the entry"), so the register row joins straight to the full journal, payee, deposit details, check number. |
| **Incremental sync** | `GET /v1/generalledger/transactions` + `lastupdatedfrom/to` | The only GL read carrying `LastUpdatedDateTime` and an updated-since filter. Basis-neutral — one pull serves both cash and accrual downstream. |
| **Audit trail / local warehouse** | `GET /v1/generalledger/transactions` (full journal) | The transaction is the atomic double-entry fact: all lines, all entities, `IsCashPosting`, payment/deposit detail. Everything else is derivable from it — the account-centric view is not (its `Entries` collapse each transaction to one signed amount per account). |

Sharp edges:

- `/v1/generalledger` paginates the **accounts array** while each account's `Entries` come
  back nested and unbounded `[inference from response shape]` — a bank operating account
  with 50k entries in your window is one giant element. Keep windows to a month (a week
  for bank accounts) when using this endpoint.
- `/v1/generalledger` requires `accountingbasis`; the transactions endpoints have no basis
  parameter at all. Never cache output of the former without recording which basis it was
  pulled under (§5).

---

## 4. Balances and the entity dimension

`GET /v1/glaccounts/balances` returns per account:
`TotalBalance` + `AccountingEntityBalances[]` of `{Balance, AccountingEntity{Id,
AccountingEntityType: Association|Rental|Company, Unit{Id}}}`, with
`TotalBalance = Σ AccountingEntityBalances[].Balance` (spec-verbatim description).

### (a) Company-wide balance sheet

One paginated call, no entity filter:

```
GET /v1/glaccounts/balances?accountingbasis=Accrual&asofdate=2026-08-31&limit=1000
```

Keep rows where cached `Type ∈ {Asset, Liability, Equity}`; compute retained/current
earnings as Σ(Income) − Σ(Expense) from the same response and present it as an equity
line. Roll `SubAccounts` up yourself. Note "company-wide" here means *all entities
combined* — which for a trust-accounting property manager mixes client funds with company
books; for the management company's own balance sheet you must instead sum only the
`AccountingEntityBalances` rows where `AccountingEntityType == "Company"` (there is no
`entitytype=Company` filter on this endpoint — `Company` is absent from its enum, unlike
`/v1/generalledger`'s filter).

### (b) Per-property P&L for a period

Balances are as-of (inception-to-date, no start date), so a period P&L is a difference of
two snapshots — or better, one ledger call:

```
GET /v1/generalledger?accountingbasis=Accrual&entitytype=Rental&entityid={propertyId}
    &glaccountids=...income+expense ids...&startdate=2026-08-01&enddate=2026-08-31
```

`TotalAmount` per account is the period activity for that property. (The two-snapshot
alternative — `balances` at Jul-31 and Aug-31, subtract per `AccountingEntityBalances`
row — costs 2 calls for **all** properties at once and needs no entity filter; prefer it
when producing the whole portfolio's P&Ls in one sweep.)

### (c) Per-owner roll-up — do not trust `entitytype=RentalOwner`

The type mismatch is real and spec-verified: the balances/ledger **filters** accept
`Association | Rental | RentalOwner`, but the stored `AccountingEntityType` on every
journal line and balance row is only `Association | Rental | Company`. `RentalOwner` never
appears in stored data. So the filter cannot be a simple tag match; it must expand
server-side to "transactions of the properties this owner owns" `[inference from enum
placement; the expansion semantics are conceptual — not in spec]`. What the spec does not
say, and you cannot control:

- ownership **as of when**? If the expansion uses current ownership, a property sold in
  March retroactively moves its January history to the new owner's roll-up;
- how **partial ownership percentages** are treated (almost certainly not prorated);
- whether jointly-owned properties double-count across two owners' reports.

**Recommendation:** treat `entitytype=RentalOwner` as a convenience view for ad-hoc
queries only. For owner statements that go out the door, resolve the owner→property map
yourself (`GET /v1/rentals/owners` exposes the property ids per owner), keep your own
ownership-effective-date history in Hub, and aggregate the per-property numbers from (b).
Then the "who owned it in January" policy is your code, not an undocumented server
behavior. Validate the API's view once against your own roll-up; if they match today,
still don't couple to it.

### `aggregatebalancesbyunitid=true`

Re-keys `AccountingEntityBalances` by `AccountingEntity.Unit.Id` instead of entity id
(spec-verbatim). Use for unit-level profitability. Two cautions: many lines have no unit
(property-level postings) — expect and handle a null/absent-unit bucket `[inference; the
spec doesn't say how unitless lines are grouped]`; and unit ids are only meaningful within
a property, so keep the property id alongside from your unit cache.

---

## 5. Cash vs accrual

`accountingbasis` is **required** on `/v1/generalledger` and `/v1/glaccounts/balances`,
absent everywhere else. It changes which journal lines are counted — the numbers, not the
presentation. `GET /v1/administration/account` →
`AccountingSettings.DefaultAccountingBasis` tells you the account's default but is *not*
applied implicitly anywhere.

**Every cached figure must carry, as part of its identity:** `(basis, as-of date or
period, entity filter incl. "none", unit-aggregation flag, retrieval timestamp)`. Two
figures differing in any component are different numbers; a cache key that omits basis is
a latent financial-statement bug, because the same account on the same date legitimately
has two balances.

### Can cash-basis be derived client-side from accrual data?

The raw material exists: `/v1/generalledger/transactions` is basis-neutral and each line
carries `IsCashPosting` ("Indicates whether the line item is a cash posting" — the spec's
entire definition). The obvious construction — cash-basis balance = Σ signed `Amount` over
lines where `IsCashPosting == true` — is *plausible* but stands on an under-specified flag.
Reason it through: cash-basis accounting doesn't just *drop* accrual lines, it *re-dates
and re-books* revenue/expense to the money-movement transaction (a payment must credit
income under cash basis, but credits AR under accrual). A **single boolean cannot encode a
line that belongs to one basis but not the other in both directions** unless Buildium
materializes extra basis-specific lines inside the journal — which the spec neither
confirms nor denies, and which would also mean an accrual view must *exclude* cash-only
lines, for which no flag exists (`IsCashPosting=false` would have to mean "accrual-only"
and `true` "cash-only", leaving no encoding for "both", e.g. an expense paid by check).

**Verdict: do not derive cash-basis figures client-side and publish them.** Pull both
bases from the API where both are needed (it's only 2× the balance calls, and balances
calls are cheap). If storage-side cash figures are wanted for analytics, build the
`IsCashPosting` derivation but gate it behind an empirical proof: for every account,
Σ(stored lines, `IsCashPosting=true`, ≤ date) must equal
`/v1/glaccounts/balances?accountingbasis=Cash&asofdate=date` to the cent, portfolio-wide,
before the derived number is allowed anywhere near a report — and keep that comparison
running on every sync thereafter.

---

## 6. Incremental sync that doesn't lose edits

The trap, precisely: `lastupdatedfrom`/`lastupdatedto` exist on
`/v1/generalledger/transactions`, but `startdate`/`enddate` (transaction **date**) remain
required. A naive sync that sets the date window to "since last sync" keys both windows to
the wrong axis: `PUT /v1/generalledger/journalentries/{id}` rewrites history in place, so
an entry **edited today but dated 2024-03-15** has `LastUpdatedDateTime` = now and `Date`
= 2024-03-15 — outside a recent-dates window, and therefore silently missed. Your cached
2024 P&L now disagrees with Buildium forever, until a full re-pull.

**Correct cursor design:** the date window and the updated window are independent axes.
Make the *date* window span all history (nothing in the spec bounds its width) and let the
*updated* window do the narrowing:

```python
LEDGER_EPOCH = dt.date(2010, 1, 1)       # before the account's first transaction
OVERLAP = dt.timedelta(minutes=10)

def sync_ledger(client, store):
    run_started = dt.datetime.now(dt.timezone.utc)
    cursor = store.get_cursor()          # datetime of last successful run start
    ids = refresh_chart_of_accounts(client, store)   # new accounts join the id set here
    seen = set()
    for id_chunk in chunked(ids, CHUNK):
        for txn in client.paginate(
            "/v1/generalledger/transactions",
            glaccountids=id_chunk,
            startdate=LEDGER_EPOCH.isoformat(),               # ALL of history
            enddate=(run_started.date() + dt.timedelta(days=1)).isoformat(),
            lastupdatedfrom=fmt_dt(cursor - OVERLAP),          # YYYY-MM-DDTHH:MM:SSZ, UTC
            lastupdatedto=fmt_dt(run_started),
            orderby="Id",
        ):
            if txn["Id"] in seen: continue
            seen.add(txn["Id"])
            store.upsert(txn)            # idempotent by Id — overlap guarantees repeats
            store.mark_period_dirty(txn["Date"])   # re-derive cached statements for
                                                   # the EDITED period, not the sync period
    store.set_cursor(run_started)        # run START, not max(LastUpdatedDateTime) seen
```

Rules embedded there, each load-bearing:

1. **Cursor = run start time, minus overlap on read.** Using max `LastUpdatedDateTime`
   observed skips records that were mid-write during the query.
2. **Idempotent upserts by `Id`** — the overlap guarantees reprocessing.
3. **Dirty-period invalidation by transaction `Date`.** An edit's blast radius is the
   period it is *dated in*; recompute those cached statements, and alert if that period is
   inside a lock period or an already-issued owner statement (that's a book-changing edit
   a human should see).
4. **Refresh the COA each run** — a transaction posted to a GL account created yesterday
   is only visible if yesterday's account id is in `glaccountids`.
5. **Deletions are invisible.** No tombstones, no event for a UI-deleted journal entry.
   The only detection is reconciliation: the per-account balance tie-out (§2.3/§9) plus a
   scheduled full re-pull comparing stored ids against a full-window extraction. Run the
   tie-out on every sync; run the id sweep weekly/monthly.

Cost note: the wide date window does not blow up the response — `lastupdatedfrom` bounds
the result set to what changed. Steady-state, a sync is (3 id-chunks × 1 page) ≈ a handful
of requests. If the server proves slow on epoch-wide scans `[unverifiable from spec]`,
split the date axis into a few coarse windows (per-year) with the same updated-window —
correctness is unchanged.

---

## 7. Writes

### When a journal entry is the right tool — and when it is not

| Money event | Correct endpoint | Why not a JE |
|---|---|---|
| Vendor expense with a payable | `POST /v1/bills` (+ `/v1/bills/{id}/payments`) | AP subledger, approval, 1099 flow live there |
| Outgoing check / owner draw payout | `POST /v1/bankaccounts/{id}/checks` | prints/records the check, per-line entities, reconciliation item |
| Tenant receipts to bank | lease payment + `POST /v1/bankaccounts/{id}/deposits` | receivables application + deposit slip |
| Bank-to-bank move | `POST /v1/bankaccounts/{id}/transfers` | both sides recorded once, reconcilable |
| Tenant charge/credit | lease transaction endpoints | hits the tenant ledger, not just the GL |
| **Accrual, reclass, correction, depreciation, opening balance, single-entity adjustment** | `POST /v1/generalledger/journalentries` | this is what it's for |

Two structural reasons to prefer the specific endpoints whenever one exists:
**(1) a journal entry carries exactly one `AccountingEntity` for the whole entry** — lines
are `{GLAccountId, PostingType, Amount, Memo}` only — so it cannot move value between two
properties (checks/deposits/bills carry an entity *per line* and can); inter-property
movement via JEs means two entries and a wash account, i.e. two chances to half-post.
**(2)** a JE against a bank GL account bypasses check/deposit records and shows up as a
naked reconciliation item `[conceptual — not in spec]`.

### Client-side validation (the API's 422 is your last resort, not your validator)

Validate before POST: **(a)** ≥2 lines; **(b)** Σ Debit == Σ Credit computed in `Decimal`
at 2dp (spec-verbatim rule: "The total amount of the debit PostingType lines must equal
the total of the credit PostingType lines"); **(c)** all amounts > 0 (direction belongs in
`PostingType`, not the sign); **(d)** every `GLAccountId` exists in the cached COA, warn
if `IsActive == false` or `IsBankAccount == true`; **(e)** `Memo` ≤ 240 chars; **(f)** one
entity, valid `{Id, AccountingEntityType ∈ Association|Rental|Company}`; **(g)** `Date`
after the applicable lock date — `GET /v1/administration/accountinglockperiod`, per-property
`Overrides` beat `Global`, boundary is **inclusive** ("on or prior to this date will be
locked"), keyed off the transaction's single `Date`; **(h)** no idempotency key exists, so
carry a dedupe token in `Memo` and on ambiguous failure re-query before re-posting — a
duplicated JE cannot be DELETEd, only reversed.

```python
def post_journal_entry(client, store, *, entity, date, memo, lines, dedupe_key):
    assert len(lines) >= 2
    debits  = sum(Decimal(str(l["Amount"])) for l in lines if l["PostingType"] == "Debit")
    credits = sum(Decimal(str(l["Amount"])) for l in lines if l["PostingType"] == "Credit")
    assert debits == credits and debits > 0, f"unbalanced: D {debits} != C {credits}"
    assert all(Decimal(str(l["Amount"])) > 0 for l in lines)
    lock = effective_lock_date(client, entity)          # overrides > global, inclusive
    assert lock is None or date > lock, f"{date} is in a locked period (≤ {lock})"
    body = {
        "AccountingEntity": {"Id": entity["Id"],
                             "AccountingEntityType": entity["AccountingEntityType"]},
        "Date": date.isoformat(),
        "Memo": f"{memo} [{dedupe_key}]"[:240],
        "Lines": [{"GLAccountId": l["GLAccountId"], "PostingType": l["PostingType"],
                   "Amount": float(round(Decimal(str(l["Amount"])), 2)),
                   "Memo": l.get("Memo")} for l in lines],
    }
    try:
        created = client.post("/v1/generalledger/journalentries", body)  # 201
    except TimeoutError:
        found = find_by_dedupe_key(client, store, dedupe_key, date)      # re-read, don't
        if found: return found                                           # blind-retry
        raise
    store.upsert(created)      # response IS a GeneralLedgerTransactionMessage —
    return created             # use it to exercise the sign-mapping layer immediately
```

A correct working payload:

```json
POST /v1/generalledger/journalentries
{
  "AccountingEntity": { "Id": 7501, "AccountingEntityType": "Rental" },
  "Date": "2026-08-31",
  "Memo": "Aug accrual: landscaping invoice received Sep [HUB-JE-2026-08-0042]",
  "Lines": [
    { "GLAccountId": 40125, "PostingType": "Debit",  "Amount": 850.00,
      "Memo": "Landscaping expense" },
    { "GLAccountId": 21010, "PostingType": "Credit", "Amount": 850.00,
      "Memo": "Accrued liabilities" }
  ]
}
```

Returns `201` with the full `GeneralLedgerTransactionMessage`
(`TransactionType: "GeneralJournalEntry"`). There is no GET-by-id or DELETE under
`/journalentries` — read back via `/v1/generalledger/transactions/{Id}`; `PUT` to the same
id is a **full replacement** of date, memo, entity, and all lines.

---

## 8. What the API cannot do (verified absences)

| Missing | Verified how | Consequence for Hub |
|---|---|---|
| **Report endpoints** — no P&L, balance sheet, cash-flow statement, trial balance, owner statement, rent roll | zero report-shaped paths among the 261 (scanned for report/trial/balance-sheet/cash-flow/income) | every statement is Hub's arithmetic on raw data — including retained-earnings computation and parent-account rollups; every one is an opportunity to disagree with Buildium's own PDF |
| **Owner draws/contributions** | `OwnerContribution` is a read-only `TransactionType`; the rental-owner resource has no financial POST | record draws as what they physically are: a check to the owner (`checks`, payee type `RentalOwner`) or a JE to the draw account |
| **DELETE for anything financial** | exactly 12 DELETE ops in the spec, all attachments/minor records | mistakes are corrected by reversing entries or by a human in the UI; validate before POST |
| **Idempotency keys** | no such header/param anywhere | a retried POST is a duplicate transaction you can't delete; dedupe-before-retry is mandatory |
| **Webhooks** | zero webhook/subscription/event paths | change detection is polling `lastupdated*` (UI-configured webhooks exist per reports `[web-sourced]`, unmanageable via API — treat as unordered hints at best) |
| **Lock-period writes** | `GET /v1/administration/accountinglockperiod` only | period close is a UI act; Hub can only read and pre-validate. Upside: the one server-side guard your own bug can't remove |
| **GL account deactivation** | `IsActive` read-only; no DELETE; no `isactive` filter | COA hygiene is UI-only; Hub filters inactive accounts client-side |
| **Basis on transaction reads** | no `accountingbasis` param on either transactions endpoint | fine (basis-neutral store) — but the only basis semantics exposed per line is the under-specified `IsCashPosting` (§5) |
| **Rate-limit contract** | `429` declared on zero of 410 operations; no limits in the file | the ~10-concurrent/200 ms figures are `[web-sourced]`; build adaptive backoff, don't hard-code the number |
| **Tombstones / audit log** | no deleted-record feed for GL; `LastUpdatedDateTime` only | deletions detectable only by reconciliation (§6); "who changed what" is not available at all — Buildium's internal audit trail is not exposed |
| **Multi-entity journal entries** | `GeneralJournalEntryPostMessage` has one entry-level `AccountingEntity` | inter-property JEs are two entries or a different instrument |
| **Snapshot-consistent reads** | offset paging, no cursor, no as-of versioning | a ledger pulled while users post is not a snapshot; tie out against `balances` pulled in the same run and re-pull on mismatch |

---

## 9. Recommended architecture for the Hub GL module

**Principle: Buildium is the ledger of record; Hub is a read-optimized replica plus a
validating write gateway. Hub never publishes a number it hasn't tied out.**

### Local store (Postgres-ish)

```
gl_account        id PK, number, name, type, sub_type, parent_id, is_active,
                  is_bank_account, is_contra, cash_flow_class, fetched_at
gl_transaction    id PK, date, type, total_amount, check_number, unit_id,
                  unit_agreement_id, memo, last_updated_dt, raw jsonb, synced_at
gl_line           txn_id FK, seq, gl_account_id, amount NUMERIC(14,2)  -- signed, as read
                  posting_side CHAR(1),   -- DERIVED via calibrated convention (§2.2);
                                          -- derivation version stamped alongside
                  is_cash_posting, entity_type, entity_id, unit_id, memo
balance_snapshot  gl_account_id, basis, as_of, entity_type, entity_id, unit_agg bool,
                  balance NUMERIC(14,2), fetched_at          -- keyed on ALL of these (§5)
sync_state        cursor_ts, last_full_sweep_at, sign_convention, convention_checked_at
owner_property    owner_id, property_id, effective_from, effective_to   -- Hub-owned (§4c)
```

Store `raw` verbatim: the enum *will* grow (2025 SDK already adds `ReversedEftRefund` and
`Application`), and re-deriving from stored JSON beats re-pulling 24 months.

- **Cache locally:** COA (refresh every sync), all GL transactions with full journals
  (transactions endpoint, §1/§6), balance snapshots actually used by reports, lock-period
  settings, account settings (`DefaultAccountingBasis`, fiscal year).
- **Source of truth in Buildium, never cached as authoritative:** any balance you can
  recompute (recompute, then *verify* against the API); lock periods (re-read before every
  write batch); the owner→property relationship history (Buildium only has "now" — Hub
  must own effective dating).
- **Writes:** all mutations through one gateway implementing §7 (validation, lock-period
  pre-check, dedupe tokens, re-read-before-retry, immediate read-back through the
  sign-mapping layer). Log every write's request, response id, and dedupe key.

### Reconciliation checks on every sync (each one exists to catch a wrong statement)

| # | Check | Catches |
|---|---|---|
| R1 | Per-account: Σ stored signed line amounts (inception → D) == `/v1/glaccounts/balances` `TotalBalance` (Accrual, asof D) | missed transactions, **deleted** transactions, sign-convention drift |
| R2 | Trial-balance identity (§2.3) holds on the balances response itself | Buildium-side anomaly or convention change |
| R3 | Per transaction: recompute Σ `Journal.Lines.Amount` vs stored `TotalAmount`; flag any transaction whose lines don't reconcile under the calibrated convention | partial line ingestion, new `TransactionType` handled wrong |
| R4 | Per entity spot check (rotating sample): Σ stored lines by (account, entity) == `AccountingEntityBalances[].Balance` | entity-tag mapping bugs — the ones that corrupt *owner* statements while R1 still passes |
| R5 | Row count vs `X-Total-Count` per extraction request | paging drift during concurrent posting |
| R6 | Cash basis (only if derived figures enabled): `IsCashPosting` sums vs `balances?accountingbasis=Cash` | the §5 derivation going stale |
| R7 | Weekly/monthly full-window id sweep vs stored ids | deletions R1 localized to an account but couldn't enumerate |
| R8 | Lock-period re-read + diff | a period closed/reopened since last sync (freeze Hub writes into it; flag edits dated inside it) |

### Alerts

- **Block-and-page:** R1/R2 failure on any account (a published statement would be wrong)
  — hold report generation for the affected periods until re-pull resolves it.
- **Page:** any edit or new transaction dated inside a lock period or an issued-statement
  period (someone with financial-administrator rights changed closed books).
- **Warn:** unknown `TransactionType` value (ingest via `raw`, degrade gracefully, never
  throw); R4/R6 mismatch; write-gateway dedupe near-miss (timeout followed by found-record);
  COA `SubType` change on an existing account (silently recategorizes history between
  statement sections); balances row for a GL account id not in the cached COA.

---

## Top risks, prioritized

1. **Undocumented sign convention on read-side journal lines.** No `PostingType` on reads,
   no stated convention, and the two plausible conventions agree on asset/expense accounts
   and diverge on liability/equity/income — the flipped-credit-side trial balance is the
   single likeliest wrong-number bug. Mitigate: empirical calibration across all five
   account Types plus contras (§2.2), convention pinned in config, R1/R2 on every sync.
2. **Back-dated edits missed by a date-windowed sync.** `PUT` rewrites history in place;
   a cursor keyed to transaction date silently diverges cached prior-period statements.
   Mitigate: epoch-wide date window + `lastupdatedfrom` cursor + dirty-period
   invalidation (§6).
3. **Invisible deletions.** No DELETE via API, but UI deletions happen and emit nothing.
   Only reconciliation (R1) and periodic id sweeps (R7) can detect them; without those,
   Hub's ledger quietly holds transactions Buildium no longer has.
4. **No idempotency + no financial DELETE.** One blind-retried POST is a permanent
   duplicate in a real ledger. Mitigate: dedupe tokens in `Memo`, re-read-before-retry,
   single write gateway (§7).
5. **Basis or entity-filter mix-ups in cached figures.** Same account, same date — two
   legitimate balances (Cash/Accrual), N entity slices; and the `RentalOwner` filter has
   undefined ownership-history semantics. Mitigate: basis+filter in every cache key (§5),
   Hub-owned owner→property effective dating (§4c).
6. **Chunked `glaccountids` returns whole transactions — duplicates by construction;
   and query strings 500 past ~4096 chars.** Dedupe by `Id`; chunk at 100 ids (§1).
7. **Enum/spec drift.** `/v1` evolves in place (new `TransactionType` values, new fields,
   endpoints absent from the vendored spec). Parse non-exhaustively, store raw JSON,
   alert on unknowns rather than throwing (§8, §9).
