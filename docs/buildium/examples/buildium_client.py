"""A small, correct Buildium API client.

Not a full SDK -- a reference implementation of the things every Buildium
integration has to get right, with the spec-verified details baked in:

  * the two API-key headers, sent on every request
  * array query params serialized as repeated keys (?glaccountids=1&glaccountids=2)
  * offset/limit paging with the real maximum of 1000
  * 429 / 503 backoff that honors Retry-After
  * Buildium's error envelope surfaced as a useful exception
  * incremental sync on LastUpdatedDateTime with an overlap window
  * the two-step S3 file upload / download dance
  * a journal-entry helper that refuses to post an unbalanced entry

Every constant here traces to docs/buildium/reference/. See
docs/buildium/06-integration-patterns.md for the reasoning behind each.

Usage:
    export BUILDIUM_CLIENT_ID=... BUILDIUM_CLIENT_SECRET=...
    client = BuildiumClient.from_env()
    for prop in client.paginate("/v1/rentals"):
        print(prop["Id"], prop["Name"])
"""
from __future__ import annotations

import datetime as dt
import os
import random
import time
from typing import Any, Iterable, Iterator, Sequence

import requests

BASE_URL = "https://api.buildium.com"

# Buildium's documented paging bounds: "limit can range between 1 and 1000 and
# the default is 50". Always ask for the max -- 20x fewer round trips, and the
# rate limit is per request, not per record.
MAX_LIMIT = 1000

# Status codes worth retrying. 429 is the rate limiter; 503 is Buildium
# shedding load. Everything else is a real answer and retrying just repeats it.
RETRYABLE = frozenset({429, 503})

# Buildium wants UTC in exactly this shape for date-time filters:
# "The value must be formatted as YYYY-MM-DDTHH:MM:SSZ."
DATETIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


class BuildiumError(Exception):
    """A non-2xx response, with Buildium's error envelope already unpacked.

    The API returns {"UserMessage": ..., "ErrorCode": ..., "Errors": [{Key, Value}]}.
    Field-level validation failures live in Errors, and they are the part you
    actually need when a write is rejected.
    """

    def __init__(self, status: int, body: Any, method: str, path: str):
        self.status = status
        self.body = body
        self.method = method
        self.path = path
        envelope = body if isinstance(body, dict) else {}
        self.user_message = envelope.get("UserMessage") or ""
        self.error_code = envelope.get("ErrorCode") or ""
        self.errors = [
            (e.get("Key"), e.get("Value")) for e in (envelope.get("Errors") or [])
        ]
        detail = self.user_message or str(body)[:400]
        if self.errors:
            detail += " | " + "; ".join(f"{k}: {v}" for k, v in self.errors)
        super().__init__(f"{status} on {method} {path}: {detail}")

    @property
    def is_permission_error(self) -> bool:
        """403 means the API key lacks the permission area, not that the data is
        missing. See reference/permissions.md for which area each call needs."""
        return self.status == 403

    @property
    def is_auth_error(self) -> bool:
        """401 means the client id/secret pair is wrong, deleted, or the Open API
        toggle is off on the account."""
        return self.status == 401


class BuildiumClient:
    def __init__(
        self,
        client_id: str,
        client_secret: str,
        base_url: str = BASE_URL,
        timeout: float = 60.0,
        max_retries: int = 5,
    ):
        if not client_id or not client_secret:
            raise ValueError("Buildium client id and secret are both required")
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.max_retries = max_retries
        self.session = requests.Session()
        self.session.headers.update(
            {
                "x-buildium-client-id": client_id,
                "x-buildium-client-secret": client_secret,
                "Accept": "application/json",
            }
        )

    @classmethod
    def from_env(cls, **kwargs) -> "BuildiumClient":
        return cls(
            os.environ["BUILDIUM_CLIENT_ID"],
            os.environ["BUILDIUM_CLIENT_SECRET"],
            **kwargs,
        )

    # ---------------------------------------------------------------- requests

    def request(
        self,
        method: str,
        path: str,
        params: dict | None = None,
        json_body: Any = None,
    ) -> Any:
        """One HTTP call, with backoff. Returns parsed JSON, or None for 204."""
        url = f"{self.base_url}{path}"
        params = _clean_params(params)

        for attempt in range(self.max_retries + 1):
            response = self.session.request(
                method,
                url,
                params=params,
                json=json_body,
                timeout=self.timeout,
            )

            if response.status_code in RETRYABLE and attempt < self.max_retries:
                time.sleep(_backoff_seconds(attempt, response.headers.get("Retry-After")))
                continue

            if response.status_code == 204 or not response.content:
                return None

            try:
                payload = response.json()
            except ValueError:
                payload = response.text

            if not response.ok:
                raise BuildiumError(response.status_code, payload, method, path)
            return payload

        raise BuildiumError(
            response.status_code, "retries exhausted", method, path
        )  # pragma: no cover

    def get(self, path: str, **params) -> Any:
        return self.request("GET", path, params=params)

    def post(self, path: str, body: Any = None, **params) -> Any:
        return self.request("POST", path, params=params, json_body=body)

    def put(self, path: str, body: Any = None, **params) -> Any:
        return self.request("PUT", path, params=params, json_body=body)

    def patch(self, path: str, body: Any = None, **params) -> Any:
        return self.request("PATCH", path, params=params, json_body=body)

    def delete(self, path: str, **params) -> Any:
        return self.request("DELETE", path, params=params)

    # ----------------------------------------------------------------- paging

    def paginate(self, path: str, page_size: int = MAX_LIMIT, **params) -> Iterator[dict]:
        """Yield every record from a collection endpoint.

        Buildium pages with zero-based `offset` and `limit`; it returns a bare
        JSON array with no total count and no next-page cursor, so the only stop
        condition is a short page.

        The ordering caveat that bites people: paging is not a snapshot. If rows
        are created or updated while you walk the offsets, records can shift
        between pages and you may see one twice or miss one. For anything that
        must be complete, page by a stable sort (`orderby=Id`) or re-run the
        window until two consecutive passes agree.
        """
        offset = 0
        page_size = min(page_size, MAX_LIMIT)
        while True:
            page = self.get(path, offset=offset, limit=page_size, **params)
            if not page:
                return
            yield from page
            if len(page) < page_size:
                return
            offset += page_size

    # --------------------------------------------------------- incremental sync

    def changed_since(
        self,
        path: str,
        since: dt.datetime,
        until: dt.datetime | None = None,
        overlap: dt.timedelta = dt.timedelta(minutes=5),
        **params,
    ) -> Iterator[dict]:
        """Pull records updated since `since`, using Buildium's lastupdated filters.

        Buildium publishes no webhooks, so incremental polling on
        LastUpdatedDateTime is the supported way to stay in sync.

        The `overlap` is not optional in practice: your clock and Buildium's are
        not identical, and a record written in the same second as your cursor can
        land on either side of the boundary. Rewinding the low-water mark a few
        minutes each run costs you a handful of re-processed records and saves
        you silently dropped ones -- so downstream writes must be idempotent.
        """
        params["lastupdatedfrom"] = format_datetime(since - overlap)
        if until is not None:
            params["lastupdatedto"] = format_datetime(until)
        yield from self.paginate(path, **params)

    # ------------------------------------------------------------- accounting

    def post_journal_entry(
        self,
        accounting_entity_id: int,
        accounting_entity_type: str,
        date: dt.date | str,
        lines: Sequence[dict],
        memo: str | None = None,
        unit_id: int | None = None,
    ) -> dict:
        """Post a manual general journal entry.

        Every line needs GLAccountId, PostingType ('Debit' or 'Credit') and
        Amount. Buildium rejects an unbalanced entry, but it is far easier to
        debug the imbalance here than in a 400, so we check first.

        Note the shape of the payload: ONE AccountingEntity for the whole entry.
        A journal entry cannot span two properties -- to move money between
        rentals you post two entries, or use a bank transfer.
        """
        assert_balanced(lines)
        entity: dict[str, Any] = {
            "Id": accounting_entity_id,
            "AccountingEntityType": accounting_entity_type,
        }
        if unit_id is not None:
            entity["UnitId"] = unit_id
        body = {
            "AccountingEntity": entity,
            "Date": format_date(date),
            "Lines": list(lines),
        }
        if memo:
            body["Memo"] = memo
        return self.post("/v1/generalledger/journalentries", body)

    def gl_account_balances(
        self,
        as_of: dt.date | str,
        accounting_basis: str = "Accrual",
        gl_account_ids: Iterable[int] | None = None,
        entity_type: str | None = None,
        entity_id: int | None = None,
    ) -> list[dict]:
        """Balances as of a date. `accountingbasis` and `asofdate` are required.

        Cash vs Accrual is not a display preference -- it changes which journal
        lines are counted, so a report that mixes the two will not tie out.
        """
        return list(
            self.paginate(
                "/v1/glaccounts/balances",
                asofdate=format_date(as_of),
                accountingbasis=accounting_basis,
                glaccountids=list(gl_account_ids) if gl_account_ids else None,
                entitytype=entity_type,
                entityid=entity_id,
            )
        )

    # ------------------------------------------------------------------ files

    def upload_file(
        self,
        entity_type: str,
        entity_id: int,
        category_id: int,
        file_path: str,
        title: str | None = None,
        description: str | None = None,
    ) -> dict:
        """Upload a file in the two steps Buildium requires.

        Step 1 asks Buildium for an S3 presigned POST target. Step 2 sends the
        bytes to S3 -- NOT to api.buildium.com, and without the Buildium auth
        headers. The `file` part must be appended last; S3 ignores anything that
        comes after it.
        """
        file_name = os.path.basename(file_path)
        ticket = self.post(
            "/v1/files/uploadrequests",
            {
                "EntityType": entity_type,
                "EntityId": entity_id,
                "FileName": file_name,
                "Title": title or file_name,
                "Description": description,
                "CategoryId": category_id,
            },
        )
        with open(file_path, "rb") as handle:
            # requests preserves this ordering, which is what S3 needs.
            fields = list(ticket["FormData"].items()) + [("file", (file_name, handle))]
            upload = requests.post(ticket["BucketUrl"], files=fields, timeout=self.timeout)
        upload.raise_for_status()
        return ticket

    def download_url(self, path: str) -> str:
        """POST a download request and return the transient URL.

        `path` is the endpoint for the specific file, e.g.
        /v1/files/{fileId}/downloadrequest. The URL expires after 5 minutes, so
        fetch it at the moment of use -- never cache it in a database or hand it
        to a job that might run later.
        """
        return self.post(path)["DownloadUrl"]


# --------------------------------------------------------------------- helpers


def _clean_params(params: dict | None) -> dict:
    """Drop None values so they don't become the literal string 'None'.

    List values are left as lists on purpose: requests then emits repeated keys
    (?glaccountids=1&glaccountids=2), which is the serialization Buildium's spec
    declares (explode=true) and its own SDKs send. Comma-joining silently
    returns wrong results instead of erroring.
    """
    if not params:
        return {}
    return {k: v for k, v in params.items() if v is not None}


def _backoff_seconds(attempt: int, retry_after: str | None) -> float:
    """Honor Retry-After when present, else exponential backoff with jitter.

    The jitter matters when several workers hit the limit together: without it
    they all wake at the same instant and trip it again.
    """
    if retry_after:
        try:
            return max(0.0, float(retry_after))
        except ValueError:
            pass
    return min(60.0, 2**attempt) * (0.5 + random.random() / 2)


def format_datetime(value: dt.datetime) -> str:
    """Buildium's date-time filters want UTC as YYYY-MM-DDTHH:MM:SSZ."""
    if value.tzinfo is not None:
        value = value.astimezone(dt.timezone.utc).replace(tzinfo=None)
    return value.strftime(DATETIME_FORMAT)


def format_date(value: dt.date | str) -> str:
    return value if isinstance(value, str) else value.isoformat()


def assert_balanced(lines: Sequence[dict]) -> None:
    """Debits must equal credits, to the cent."""
    debits = sum(
        round(float(l["Amount"]), 2) for l in lines if l["PostingType"] == "Debit"
    )
    credits = sum(
        round(float(l["Amount"]), 2) for l in lines if l["PostingType"] == "Credit"
    )
    if round(debits - credits, 2) != 0:
        raise ValueError(
            f"journal entry does not balance: debits {debits:.2f} != credits {credits:.2f}"
        )
