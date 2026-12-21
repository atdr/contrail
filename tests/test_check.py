"""Tests for `contrail check`. All HTTP is mocked; nothing hits the network."""

import json
from datetime import UTC, date, datetime

import pytest
import requests

from contrail import probe
from contrail.cli import EXIT_CHECK_NOT_YOUR_SETUP, main

FROZEN_NOW = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
API_KEY = "test-key-do-not-print"
TIM = "https://travelimpactmodel.googleapis.com/v1/flights:"
GRAMS = {"first": 900000, "business": 600000, "premiumEconomy": 300000, "economy": 250000}
TYPICAL_GRAMS = {"first": 800000, "business": 550000, "premiumEconomy": 280000, "economy": 240000}
MODEL_VERSION = {"major": 3, "minor": 0, "patch": 0, "dated": "20261101"}


def response(url, status=200, payload=None):
    resp = requests.Response()
    resp.status_code = status
    resp.reason = {
        200: "OK",
        400: "Bad Request",
        401: "Unauthorized",
        403: "Forbidden",
        503: "Service Unavailable",
    }[status]
    resp.url = url
    resp.request = requests.Request("POST", url).prepare()
    resp._content = json.dumps(payload or {}).encode()
    return resp


def detailed(flights):
    return {
        "modelVersion": MODEL_VERSION,
        "flightsWithDetailedEmissions": [
            {"flight": f, "flightEmissionsDetails": {"emissionsGramsPerPax": GRAMS}}
            for f in flights
        ],
    }


def plain(flights):
    return {
        "modelVersion": MODEL_VERSION,
        "flightEmissions": [{"flight": f, "emissionsGramsPerPax": GRAMS} for f in flights],
    }


def typical(markets):
    return {
        "modelVersion": MODEL_VERSION,
        "typicalFlightEmissions": [
            {"market": m, "emissionsGramsPerPax": TYPICAL_GRAMS} for m in markets
        ],
    }


def fake_tim(monkeypatch, **answers):
    """Stand in for `contrail.net.post`, answering each endpoint from `answers`.

    Each value takes the request body and returns `(status, payload)`. An
    endpoint with no answer fails the test: the probe must not have asked it.
    """
    calls = []

    def post(url, json=None, headers=None, timeout=None):
        endpoint = url.rsplit(":", 1)[1]
        calls.append((endpoint, json, headers))
        status, payload = answers[endpoint](json)
        return response(url, status, payload)

    monkeypatch.setattr("contrail.net.post", post)
    return calls


@pytest.fixture
def setup(monkeypatch, tmp_path):
    """No config file, no sources, a key in the environment and a pinned clock."""
    monkeypatch.chdir(tmp_path)
    for name in (
        "TRIPIT_ICAL_URL",
        "FLIGHTY_CSV_PATH",
        "OPENFLIGHTS_CSV_PATH",
        "EMISSIONS_PROVIDER",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("TIM_API_KEY", API_KEY)
    monkeypatch.setattr("contrail.cli._now", lambda: FROZEN_NOW)
    return tmp_path


def healthy(**overrides):
    answers = {
        "computeDetailedFlightEmissions": lambda body: (200, detailed(body["flights"])),
        "computeTypicalFlightEmissions": lambda body: (200, typical(body["markets"])),
    }
    answers.update(overrides)
    return answers


def test_check_passes_when_both_endpoints_answer_as_expected(setup, monkeypatch, capsys):
    calls = fake_tim(monkeypatch, **healthy())

    assert main(["check"]) == 0

    out, err = capsys.readouterr()
    lines = out.splitlines()
    assert lines == [
        "ok    exact    LH400 FRA-JFK 2026-12-31: 250.0 kg CO2e economy, model 3.0.0+20261101, "
        "from computeDetailedFlightEmissions",
        "ok    average  BA117 LHR-JFK 2026-11-01: 240.0 kg CO2e economy, model 3.0.0+20261101, "
        "from computeTypicalFlightEmissions",
        "check passed: TIM priced both probes as expected",
    ]
    assert err == ""
    # The key went in the header the provider always uses, and nowhere visible.
    assert all(headers == {"x-goog-api-key": API_KEY} for _, _, headers in calls)
    assert API_KEY not in out + err
    # Only the upcoming probe is asked for an exact figure, and only the past
    # one for a route average.
    assert [c[0] for c in calls] == [
        "computeDetailedFlightEmissions",
        "computeTypicalFlightEmissions",
    ]
    assert calls[1][1] == {"markets": [{"origin": "LHR", "destination": "JFK"}]}
    # It writes nothing at all.
    assert list(setup.iterdir()) == []


def test_check_fails_on_the_probe_when_tim_has_no_exact_figure(setup, monkeypatch, capsys):
    """The known failure mode: the airline renumbered the probe flight."""
    fake_tim(
        monkeypatch,
        **healthy(computeDetailedFlightEmissions=lambda body: (200, detailed([]))),
    )

    assert main(["check"]) == EXIT_CHECK_NOT_YOUR_SETUP

    out, err = capsys.readouterr()
    assert out.splitlines()[0].startswith(
        "FAIL  exact    LH400 FRA-JFK 2026-12-31: 240.0 kg CO2e economy"
    )
    assert out.splitlines()[0].endswith("from computeTypicalFlightEmissions")
    assert out.splitlines()[1].startswith("ok    average")
    assert out.splitlines()[-1] == "check failed"
    assert "TIM had no exact figure for LH400 FRA-JFK 2026-12-31" in err
    assert "points at the probe, not at your setup" in err
    assert "renumbered" in err


def test_check_fails_when_the_detailed_endpoint_refuses_and_the_plain_one_prices(
    setup, monkeypatch, capsys
):
    fake_tim(
        monkeypatch,
        **healthy(
            computeDetailedFlightEmissions=lambda body: (400, {}),
            computeFlightEmissions=lambda body: (200, plain(body["flights"])),
        ),
    )

    assert main(["check"]) == EXIT_CHECK_NOT_YOUR_SETUP

    out, err = capsys.readouterr()
    assert out.splitlines()[0].startswith("FAIL  exact")
    assert out.splitlines()[0].endswith("from computeFlightEmissions")
    assert "refused the probe flight" in err
    assert "points at contrail, not at your setup" in err


def test_check_fails_when_tim_has_no_route_average(setup, monkeypatch, capsys):
    fake_tim(
        monkeypatch,
        **healthy(computeTypicalFlightEmissions=lambda body: (200, typical([]))),
    )

    assert main(["check"]) == EXIT_CHECK_NOT_YOUR_SETUP

    out, err = capsys.readouterr()
    assert out.splitlines()[0].startswith("ok    exact")
    assert out.splitlines()[1] == (
        "FAIL  average  BA117 LHR-JFK 2026-11-01: no figure, from no endpoint"
    )
    assert "TIM had no route average for LHR-JFK" in err
    assert "points at contrail, not at your setup" in err
    assert "TIM had no exact figure" not in err


@pytest.mark.parametrize("status", [401, 403])
def test_check_reports_a_rejected_key_as_the_instances_problem(setup, monkeypatch, capsys, status):
    fake_tim(monkeypatch, computeDetailedFlightEmissions=lambda body: (status, {}))

    assert main(["check"]) == 1

    out, err = capsys.readouterr()
    assert out == "check failed\n"
    assert f"TIM rejected the API key: HTTPError ({status}" in err
    assert "from https://travelimpactmodel.googleapis.com." in err
    assert "points at your setup, not the probe" in err
    assert "TIM_API_KEY" in err
    # describe(), never str(exc): no path, and never the key.
    assert "flights:" not in err
    assert API_KEY not in out + err


def test_check_reports_googles_invalid_key_400_as_a_rejected_key(setup, monkeypatch, capsys):
    """Google answers a key that is not valid with a 400, not a 401 or 403. The
    probe must not read that as TIM having no figure for the probe flight."""
    invalid = {
        "error": {
            "code": 400,
            "message": "API key not valid. Please pass a valid API key.",
            "details": [{"reason": "API_KEY_INVALID"}],
        }
    }
    calls = fake_tim(monkeypatch, computeDetailedFlightEmissions=lambda body: (400, invalid))

    assert main(["check"]) == 1

    _, err = capsys.readouterr()
    assert "TIM rejected the API key: HTTPError (400 Bad Request)" in err
    assert "no exact figure" not in err
    assert len(calls) == 1


def test_check_reports_a_server_error_as_unreachable(setup, monkeypatch, capsys):
    fake_tim(monkeypatch, computeDetailedFlightEmissions=lambda body: (503, {}))

    assert main(["check"]) == 1

    _, err = capsys.readouterr()
    assert "Could not get an answer from TIM: HTTPError (503 Service Unavailable)" in err
    assert "rejected" not in err


def test_check_reports_a_connection_error_as_unreachable(setup, monkeypatch, capsys):
    def post(url, **kwargs):
        raise requests.ConnectionError(f"Max retries exceeded with url: {url}")

    monkeypatch.setattr("contrail.net.post", post)

    assert main(["check"]) == 1

    out, err = capsys.readouterr()
    assert out == "check failed\n"
    assert "Could not get an answer from TIM: ConnectionError from an unknown host." in err
    assert "not the probe" in err
    assert "rejected" not in err
    assert "flights:" not in err


def test_check_without_a_key_names_the_setting(setup, monkeypatch, capsys):
    monkeypatch.delenv("TIM_API_KEY")
    fake_tim(monkeypatch)  # any request at all would fail the test

    assert main(["check"]) == 1

    _, err = capsys.readouterr()
    assert "Missing TIM_API_KEY" in err


def test_check_reads_the_key_from_a_config_file_like_sync(setup, monkeypatch, capsys):
    monkeypatch.delenv("TIM_API_KEY")
    config = setup / "elsewhere.json"
    config.write_text(json.dumps({"emissions": {"type": "tim", "api_key": "from-the-file"}}))
    calls = fake_tim(monkeypatch, **healthy())

    assert main(["check", "--config", str(config)]) == 0

    assert {headers["x-goog-api-key"] for _, _, headers in calls} == {"from-the-file"}
    assert "from-the-file" not in "".join(capsys.readouterr())


def test_the_probe_dates_move_with_the_clock(setup, monkeypatch, capsys):
    later = datetime(2028, 2, 27, 23, 0, tzinfo=UTC)
    monkeypatch.setattr("contrail.cli._now", lambda: later)
    calls = fake_tim(monkeypatch, **healthy())

    assert main(["check"]) == 0

    asked = calls[0][1]["flights"][0]["departureDate"]
    assert date(asked["year"], asked["month"], asked["day"]) == date(2028, 3, 28)
    out = capsys.readouterr().out
    assert "LH400 FRA-JFK 2028-03-28" in out
    assert "BA117 LHR-JFK 2028-01-28" in out


def test_the_probe_flights_are_upcoming_and_past_relative_to_now():
    exact, typical_flight = probe.probe_flights(FROZEN_NOW)

    assert not exact.has_departed(FROZEN_NOW)
    assert typical_flight.has_departed(FROZEN_NOW)
    assert (exact.flight_date - FROZEN_NOW.date()).days == probe.EXACT_DAYS_AHEAD
    assert (FROZEN_NOW.date() - typical_flight.flight_date).days == probe.TYPICAL_DAYS_AGO


NO_ECONOMY = {"first": 900000, "business": 600000}


def test_check_fails_when_the_exact_answer_has_no_economy_figure(setup, monkeypatch, capsys):
    """The right endpoint answering is not enough: a figure that changed shape
    is TIM changing under the provider, not a pass."""

    def without_economy(body):
        payload = detailed(body["flights"])
        for entry in payload["flightsWithDetailedEmissions"]:
            entry["flightEmissionsDetails"]["emissionsGramsPerPax"] = NO_ECONOMY
        return 200, payload

    fake_tim(monkeypatch, **healthy(computeDetailedFlightEmissions=without_economy))

    assert main(["check"]) == EXIT_CHECK_NOT_YOUR_SETUP

    out, err = capsys.readouterr()
    assert out.splitlines()[0] == (
        "FAIL  exact    LH400 FRA-JFK 2026-12-31: no figure, from computeDetailedFlightEmissions"
    )
    assert "no economy figure" in err
    assert "points at contrail, not at your setup" in err


def test_check_fails_when_the_route_average_has_no_economy_figure(setup, monkeypatch, capsys):
    def without_economy(body):
        payload = typical(body["markets"])
        for entry in payload["typicalFlightEmissions"]:
            entry["emissionsGramsPerPax"] = NO_ECONOMY
        return 200, payload

    fake_tim(monkeypatch, **healthy(computeTypicalFlightEmissions=without_economy))

    assert main(["check"]) == EXIT_CHECK_NOT_YOUR_SETUP

    out, err = capsys.readouterr()
    assert out.splitlines()[1] == (
        "FAIL  average  BA117 LHR-JFK 2026-11-01: no figure, from computeTypicalFlightEmissions"
    )
    assert "no economy figure" in err
    assert "TIM had no route average" not in err
