"""HTTP with retries for the calls a sync cannot do without.

Every request a sync makes used to be a single attempt, so one 429, one 503 or
one connection reset anywhere in the run failed the whole sync with nothing
written. For most tools that costs a day. Here it can cost a figure for good:
TIM will not price a flight once it has departed, and a scheduled sync runs
once a day, often late. So the TIM endpoints and the calendar feed go through
a shared ``requests.Session`` whose adapter retries what is worth retrying:

- connection errors and read timeouts, and the statuses 429, 500, 502, 503 and
  504. All three TIM endpoints are pure computations, so a retried POST is
  safe, and fetching a feed is a plain GET.
- never a 400. TIM uses it to say one entry in a batch is bad, which the
  provider already narrows down; asking again would get the same answer.

Four attempts in all, with a short exponential backoff, and ``Retry-After``
honoured but capped, so the sleeping between attempts stays near a minute at
most. A failure while reading the body, which happens after urllib3 has
handed the response over, retries the whole request from the same budget.
When the attempts run out on a status, the last response comes back and
``raise_for_status()`` raises the same ``HTTPError`` a single attempt would, so
callers and the error reporting in ``request_errors`` are unchanged.

The Wikidata lookups in ``airlines`` do not use this. They already fail soft,
and a run can make many of them, so retrying each would only slow a sync down.
"""

from __future__ import annotations

import time

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

ATTEMPTS = 4  # in all, shared between urllib3's retries and a failed body read
RETRIES = ATTEMPTS - 1
RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
BACKOFF_FACTOR = 2  # no wait before the second attempt, then 4s, then 8s
RETRY_AFTER_MAX = 20  # seconds; a longer Retry-After is shortened to this


class _CappedRetry(Retry):
    """A ``Retry`` that honours ``Retry-After`` only up to ``RETRY_AFTER_MAX``.

    Left alone, a server asking for an hour would hold the sync for an hour. A
    capped wait still gives a brief overload time to clear, and if it has not,
    the sync fails with the server's own status, as it did before retries.
    """

    def get_retry_after(self, response):
        retry_after = super().get_retry_after(response)
        if retry_after is None:
            return None
        return min(retry_after, RETRY_AFTER_MAX)


def retry_policy(retries: int = RETRIES, backoff_factor: float = BACKOFF_FACTOR) -> Retry:
    """The urllib3 policy for one request, allowing ``retries`` after the first try.

    Only keywords urllib3 1.26 also accepts, since requests allows it. There is
    no ``backoff_max`` for that reason; the exponential waits never come near
    urllib3's own cap, and ``Retry-After`` is capped by ``_CappedRetry``.
    """
    return _CappedRetry(
        total=retries,
        connect=retries,
        read=retries,
        status=retries,
        other=0,
        allowed_methods=frozenset({"GET", "POST"}),
        status_forcelist=RETRY_STATUSES,
        backoff_factor=backoff_factor,
        respect_retry_after_header=True,
        # Hand back the last response rather than raising urllib3's own error,
        # so raise_for_status() reports the status exactly as before.
        raise_on_status=False,
    )


def make_session(
    attempts: int = ATTEMPTS, backoff_factor: float = BACKOFF_FACTOR
) -> requests.Session:
    session = requests.Session()
    adapter = HTTPAdapter(max_retries=retry_policy(attempts - 1, backoff_factor))
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


# One session per remaining attempt budget. Nearly every request only ever uses
# the full one, so connections are still reused across TIM batches.
_sessions: dict[int, requests.Session] = {}


def session(attempts: int = ATTEMPTS) -> requests.Session:
    """The shared retrying session allowing ``attempts`` in all, made on first use."""
    if attempts not in _sessions:
        _sessions[attempts] = make_session(attempts)
    return _sessions[attempts]


def _attempts_made(response: requests.Response) -> int:
    """How many tries urllib3 took to get this response: one plus its retries."""
    retries = getattr(response.raw, "retries", None)
    return 1 + len(getattr(retries, "history", ()) or ())


def request(method: str, url: str, **kwargs) -> requests.Response:
    """``requests.request`` with retries, the response body included.

    urllib3 retries everything up to the headers. requests reads the body only
    after the adapter has returned, so a reset or a timeout part way through it
    is out of urllib3's reach. The body is read here instead, and a failure
    there tries the whole request again from whatever is left of the same
    budget of ``ATTEMPTS``, never a fresh one: attempts are shared, not
    multiplied.
    """
    made = 0
    while True:
        response = session(ATTEMPTS - made).request(method, url, stream=True, **kwargs)
        made += _attempts_made(response)
        try:
            response.content  # noqa: B018 - reading the body is the point
        except (requests.exceptions.ChunkedEncodingError, requests.ConnectionError):
            response.close()
            if made >= ATTEMPTS:
                raise
            time.sleep(min(BACKOFF_FACTOR * 2**made, RETRY_AFTER_MAX))
            continue
        return response


def get(url: str, **kwargs) -> requests.Response:
    return request("GET", url, **kwargs)


def post(url: str, **kwargs) -> requests.Response:
    return request("POST", url, **kwargs)
