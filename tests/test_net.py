"""Tests for the retrying session. Nothing here reaches the network.

The retries happen inside urllib3's connection pool, below the requests
adapter, so the stand-in replaces the one pool method that would talk to a
socket. Everything above it, the Retry policy included, runs for real. No test
sleeps: the backoff is recorded rather than waited out.
"""

import io

import pytest
import requests
from urllib3 import HTTPResponse
from urllib3.connectionpool import HTTPConnectionPool
from urllib3.exceptions import NewConnectionError, ReadTimeoutError

from contrail import net

URL = "http://tim.invalid/v1/flights:computeFlightEmissions"


@pytest.fixture
def sleeps(monkeypatch):
    """Record every sleep urllib3 asks for, and take none of them."""
    taken = []
    monkeypatch.setattr("urllib3.util.retry.time.sleep", taken.append)
    return taken


@pytest.fixture
def session():
    s = net.make_session()
    # The suite runs behind whatever proxy the environment names. Ignoring it
    # keeps the pool from opening a tunnel before the stand-in is reached.
    s.trust_env = False
    return s


class Calls(list):
    """The methods asked for, in order, with the paths beside them in ``urls``."""

    def __init__(self):
        super().__init__()
        self.urls = []


class BrokenBody(io.RawIOBase):
    """A body that fails on the first read, after the headers have arrived."""

    def __init__(self, error: BaseException):
        self.error = error

    def readable(self):
        return True

    def readinto(self, buffer):
        raise self.error


def answer_with(monkeypatch, *outcomes):
    """Make the pool answer each attempt with the next outcome, recording calls.

    An outcome is an HTTP status, a (status, headers) pair, an exception to
    raise in place of a response, or a ``BrokenBody`` for a response whose
    headers arrive and whose body then fails.
    """
    calls = Calls()
    queue = list(outcomes)

    def _make_request(pool, conn, method, url, *args, **kwargs):
        calls.append(method)
        calls.urls.append(url)
        outcome = queue.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        if isinstance(outcome, BrokenBody):
            status, headers, body = 200, {}, outcome
        elif isinstance(outcome, tuple) and len(outcome) == 3:
            status, headers, body = outcome
        else:
            status, headers = outcome if isinstance(outcome, tuple) else (outcome, {})
            body = io.BytesIO(b"{}")
        return HTTPResponse(
            body=body,
            status=status,
            headers=headers,
            preload_content=False,
            request_method=method,
            retries=kwargs.get("retries"),
        )

    monkeypatch.setattr(HTTPConnectionPool, "_make_request", _make_request)
    return calls


@pytest.mark.parametrize("status", [429, 500, 502, 503, 504])
def test_a_transient_status_is_retried(monkeypatch, session, sleeps, status):
    """All three TIM endpoints are pure computations, so a retried POST is safe."""
    calls = answer_with(monkeypatch, status, 200)
    response = session.post(URL, json={}, timeout=30)
    assert response.status_code == 200
    assert calls == ["POST", "POST"]


def test_a_400_is_never_retried(monkeypatch, session, sleeps):
    """A 400 means one entry is bad, which the provider narrows down itself.
    Asking again would only get the same answer."""
    calls = answer_with(monkeypatch, 400, 200)
    response = session.post(URL, json={}, timeout=30)
    assert response.status_code == 400
    assert calls == ["POST"]
    assert sleeps == []


def test_a_403_is_never_retried(monkeypatch, session, sleeps):
    """A bad key does not get better for being asked about again."""
    calls = answer_with(monkeypatch, 403)
    assert session.post(URL, json={}, timeout=30).status_code == 403
    assert calls == ["POST"]


def test_four_attempts_then_the_last_status_is_raised_as_before(monkeypatch, session, sleeps):
    """When retries run out the caller still sees the server's own status, so
    raise_for_status() and the error reporting behave exactly as with a single
    attempt."""
    calls = answer_with(monkeypatch, 503, 503, 503, 503, 200)
    response = session.post(URL, json={}, timeout=30)
    assert len(calls) == 4
    with pytest.raises(requests.HTTPError) as caught:
        response.raise_for_status()
    assert caught.value.response.status_code == 503


def test_backoff_stays_bounded(monkeypatch, session, sleeps):
    answer_with(monkeypatch, 503, 503, 503, 503)
    session.post(URL, json={}, timeout=30)
    # urllib3 retries the first failure at once, then backs off.
    assert sleeps == [4, 8]
    assert sum(sleeps) <= 60


def test_retry_after_is_honoured(monkeypatch, session, sleeps):
    answer_with(monkeypatch, (429, {"Retry-After": "7"}), 200)
    assert session.post(URL, json={}, timeout=30).status_code == 200
    assert sleeps == [7]


def test_a_long_retry_after_is_capped(monkeypatch, session, sleeps):
    """A server asking for an hour must not hold a scheduled sync for an hour."""
    answer_with(monkeypatch, *[(503, {"Retry-After": "3600"})] * 4)
    session.post(URL, json={}, timeout=30)
    assert sleeps == [net.RETRY_AFTER_MAX] * 3
    assert sum(sleeps) <= 60


def test_a_connection_error_is_retried(monkeypatch, session, sleeps):
    calls = answer_with(monkeypatch, NewConnectionError(None, "refused"), 200)
    assert session.get(URL, timeout=30).status_code == 200
    assert calls == ["GET", "GET"]


def test_a_read_timeout_on_a_post_is_retried(monkeypatch, session, sleeps):
    calls = answer_with(monkeypatch, ReadTimeoutError(None, URL, "timed out"), 200)
    assert session.post(URL, json={}, timeout=30).status_code == 200
    assert calls == ["POST", "POST"]


def test_a_connection_that_never_recovers_raises_a_request_exception(monkeypatch, session, sleeps):
    """The caller's handling of a RequestException is unchanged."""
    answer_with(monkeypatch, *[NewConnectionError(None, "refused")] * 4)
    with pytest.raises(requests.ConnectionError):
        session.get(URL, timeout=30)


@pytest.fixture
def shared(monkeypatch):
    """The module's own sessions, fresh, and blind to environment proxies."""
    monkeypatch.setattr(net, "_sessions", {})
    real = net.make_session

    def make(*args, **kwargs):
        s = real(*args, **kwargs)
        s.trust_env = False
        return s

    monkeypatch.setattr(net, "make_session", make)


def test_the_shared_session_is_made_once_and_retries(shared):
    first = net.session()
    assert net.session() is first
    retries = first.get_adapter("https://travelimpactmodel.googleapis.com").max_retries
    assert retries.total == net.RETRIES
    assert "POST" in retries.allowed_methods
    assert 400 not in retries.status_forcelist


def test_get_and_post_read_the_body(monkeypatch, shared, sleeps):
    calls = answer_with(monkeypatch, 200, 200)
    assert net.get(URL, timeout=30).json() == {}
    assert net.post(URL, json={}, timeout=30).content == b"{}"
    assert calls == ["GET", "POST"]


@pytest.mark.parametrize(
    "error, raised",
    [
        (ConnectionResetError("reset"), requests.exceptions.ChunkedEncodingError),
        (TimeoutError("timed out"), requests.ConnectionError),
    ],
)
def test_a_body_that_fails_after_the_headers_is_retried(monkeypatch, shared, sleeps, error, raised):
    """requests reads the body only after urllib3 has returned the response,
    so a failure there is out of urllib3's reach and is retried here."""
    calls = answer_with(monkeypatch, BrokenBody(error), 200)
    response = net.post(URL, json={}, timeout=30)
    assert response.json() == {}
    assert calls == ["POST", "POST"]
    assert sleeps == [4]


def test_a_failed_body_spends_the_same_budget(monkeypatch, shared, sleeps):
    """Two transient statuses, then a broken body, leave one attempt, not a
    fresh four: attempts are shared, never multiplied."""
    calls = answer_with(monkeypatch, 503, 503, BrokenBody(ConnectionResetError("reset")), 503, 200)
    response = net.post(URL, json={}, timeout=30)
    assert response.status_code == 503
    assert len(calls) == (net.RETRIES + 1)
    assert sum(sleeps) <= 60


def test_a_body_that_never_arrives_raises_once_the_budget_is_spent(monkeypatch, shared, sleeps):
    # One per attempt: a body that has failed is closed, and reads as empty.
    broken = [BrokenBody(ConnectionResetError("reset")) for _ in range(net.RETRIES + 1)]
    answer_with(monkeypatch, *broken)
    with pytest.raises(requests.exceptions.ChunkedEncodingError):
        net.get(URL, timeout=30)
    assert sleeps == [4, 8, 16]


def test_a_400_body_is_read_once_and_returned(monkeypatch, shared, sleeps):
    calls = answer_with(monkeypatch, 400, 200)
    assert net.post(URL, json={}, timeout=30).status_code == 400
    assert calls == ["POST"]
    assert sleeps == []


# The keyword arguments urllib3 1.26's Retry.__init__ takes, from its source
# (src/urllib3/util/retry.py at 1.26.20). requests allows any urllib3 from 1.26
# up, so the policy must not pass anything 2.x added, such as backoff_max.
URLLIB3_1_26_RETRY_KWARGS = {
    "total",
    "connect",
    "read",
    "redirect",
    "status",
    "other",
    "allowed_methods",
    "status_forcelist",
    "backoff_factor",
    "raise_on_redirect",
    "raise_on_status",
    "history",
    "respect_retry_after_header",
    "remove_headers_on_redirect",
    "method_whitelist",
}


def test_the_policy_builds_under_urllib3_1_26(monkeypatch):
    seen = {}

    class Retry126:
        def __init__(self, **kwargs):
            unknown = set(kwargs) - URLLIB3_1_26_RETRY_KWARGS
            if unknown:
                raise TypeError(f"unexpected keyword arguments {sorted(unknown)}")
            seen.update(kwargs)

    monkeypatch.setattr(net, "_CappedRetry", Retry126)
    net.retry_policy()
    assert seen["total"] == net.RETRIES


def test_a_400_whose_body_fails_is_not_resent(monkeypatch, shared, sleeps):
    """A refusal is the answer however its body arrives. Resending it would
    only be refused again, and the provider's handling of a 400 needs an
    HTTPError carrying that status, not a connection error."""
    calls = answer_with(monkeypatch, (400, {}, BrokenBody(ConnectionResetError("reset"))), 200)
    with pytest.raises(requests.HTTPError) as caught:
        net.post(URL, json={}, timeout=30)
    assert caught.value.response.status_code == 400
    assert caught.value.__cause__ is None and caught.value.__suppress_context__
    assert calls == ["POST"]
    assert sleeps == []


def test_a_503_whose_body_fails_on_the_last_try_reports_the_503(monkeypatch, shared, sleeps):
    broken = (503, {}, BrokenBody(ConnectionResetError("reset")))
    answer_with(monkeypatch, 503, 503, 503, broken)
    with pytest.raises(requests.HTTPError) as caught:
        net.post(URL, json={}, timeout=30)
    assert caught.value.response.status_code == 503


def test_a_redirect_is_followed_and_shares_the_budget(monkeypatch, shared, sleeps):
    """A feed may redirect. Each hop draws on the same three retries, where
    requests would have given every hop a full set of its own."""
    calls = answer_with(monkeypatch, 503, 503, (302, {"Location": "/moved.ics"}), 503, 503, 200)
    response = net.get("http://feed.invalid/feed.ics", timeout=30)
    assert response.status_code == 503  # the retries ran out on the second hop
    assert len(calls) == 5
    assert calls.urls[-1] == "/moved.ics"
    assert sum(sleeps) <= 60


def test_a_redirect_followed_by_a_broken_body_is_retried(monkeypatch, shared, sleeps):
    calls = answer_with(
        monkeypatch,
        (302, {"Location": "http://feed.invalid/moved.ics"}),
        BrokenBody(TimeoutError("timed out")),
        200,
    )
    assert net.get("http://feed.invalid/feed.ics", timeout=30).content == b"{}"
    assert calls.urls == ["/feed.ics", "/moved.ics", "/moved.ics"]


def test_too_many_redirects_raise(monkeypatch, shared, sleeps):
    answer_with(monkeypatch, *[(302, {"Location": "/again"})] * (net.MAX_REDIRECTS + 1))
    with pytest.raises(requests.TooManyRedirects):
        net.get("http://feed.invalid/feed.ics", timeout=30)


def test_a_post_is_never_redirected(monkeypatch, shared, sleeps):
    """TIM does not redirect. A POST that is answered with one is handed back,
    never resent elsewhere with the API key in its headers."""
    calls = answer_with(monkeypatch, (307, {"Location": "http://elsewhere.invalid/"}), 200)
    assert net.post(URL, json={}, timeout=30).status_code == 307
    assert calls == ["POST"]
