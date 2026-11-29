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


def answer_with(monkeypatch, *outcomes):
    """Make the pool answer each attempt with the next outcome, recording calls.

    An outcome is an HTTP status, a (status, headers) pair, or an exception to
    raise in place of a response.
    """
    calls = []
    queue = list(outcomes)

    def _make_request(pool, conn, method, url, *args, **kwargs):
        calls.append(method)
        outcome = queue.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        status, headers = outcome if isinstance(outcome, tuple) else (outcome, {})
        return HTTPResponse(
            body=io.BytesIO(b"{}"),
            status=status,
            headers=headers,
            preload_content=True,
            request_method=method,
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


def test_the_shared_session_is_made_once_and_retries(monkeypatch):
    monkeypatch.setattr(net, "_session", None)
    first = net.session()
    assert net.session() is first
    retries = first.get_adapter("https://travelimpactmodel.googleapis.com").max_retries
    assert retries.total == net.RETRIES
    assert "POST" in retries.allowed_methods
    assert 400 not in retries.status_forcelist


def test_get_and_post_go_through_the_shared_session(monkeypatch):
    seen = []

    class Recorder:
        def get(self, url, **kwargs):
            seen.append(("GET", url, kwargs))

        def post(self, url, **kwargs):
            seen.append(("POST", url, kwargs))

    monkeypatch.setattr(net, "_session", Recorder())
    net.get(URL, timeout=30)
    net.post(URL, json={}, timeout=30)
    assert seen == [("GET", URL, {"timeout": 30}), ("POST", URL, {"json": {}, "timeout": 30})]
