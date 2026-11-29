"""HTTP with retries for the calls a sync cannot do without.

Every request a sync makes used to be a single attempt, so one 429, one 503 or
one connection reset anywhere in the run failed the whole sync with nothing
written. For most tools that costs a day. Here it can cost a figure for good:
TIM will not price a flight once it has departed, and a scheduled sync runs
once a day, often late. So the TIM endpoints and the calendar feed go through
one ``requests.Session`` whose adapter retries what is worth retrying:

- connection errors and read timeouts, and the statuses 429, 500, 502, 503 and
  504. All three TIM endpoints are pure computations, so a retried POST is
  safe, and fetching a feed is a plain GET.
- never a 400. TIM uses it to say one entry in a batch is bad, which the
  provider already narrows down; asking again would get the same answer.

Four attempts in all, with a short exponential backoff, and ``Retry-After``
honoured but capped, so the sleeping between attempts stays near a minute at
most. When the attempts run out on a status, the last response comes back and
``raise_for_status()`` raises the same ``HTTPError`` a single attempt would, so
callers and the error reporting in ``request_errors`` are unchanged.

The Wikidata lookups in ``airlines`` do not use this. They already fail soft,
and a run can make many of them, so retrying each would only slow a sync down.
"""

from __future__ import annotations

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

RETRIES = 3  # after the first attempt: four in all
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


def retry_policy(backoff_factor: float = BACKOFF_FACTOR) -> Retry:
    return _CappedRetry(
        total=RETRIES,
        connect=RETRIES,
        read=RETRIES,
        status=RETRIES,
        other=0,
        allowed_methods=frozenset({"GET", "POST"}),
        status_forcelist=RETRY_STATUSES,
        backoff_factor=backoff_factor,
        backoff_max=RETRY_AFTER_MAX,
        respect_retry_after_header=True,
        # Hand back the last response rather than raising urllib3's own error,
        # so raise_for_status() reports the status exactly as before.
        raise_on_status=False,
    )


def make_session(backoff_factor: float = BACKOFF_FACTOR) -> requests.Session:
    session = requests.Session()
    adapter = HTTPAdapter(max_retries=retry_policy(backoff_factor))
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


_session: requests.Session | None = None


def session() -> requests.Session:
    """The shared retrying session, created on first use."""
    global _session
    if _session is None:
        _session = make_session()
    return _session


def get(url: str, **kwargs) -> requests.Response:
    return session().get(url, **kwargs)


def post(url: str, **kwargs) -> requests.Response:
    return session().post(url, **kwargs)
