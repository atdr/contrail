"""``contrail check``: ask the emissions API about two fixed synthetic flights.

The test suite never touches the network, and ``sync --dry-run`` never prices,
so without this the first sign that a key has lapsed, or that TIM has changed
under the provider, is a failed scheduled sync. Two probes, one per endpoint
that a sync depends on:

- an upcoming flight, which must come back with an exact, flight specific
  figure from ``computeDetailedFlightEmissions``;
- a past flight, which must come back with a route average from
  ``computeTypicalFlightEmissions``.

Both go through the provider's own ``compute()``, the same code a sync runs,
so what passes here is what a sync would do. Nothing is written and no user
data is read: the flights are made up here, from the constants below.

What it does not cover: the split and retry path a sync takes when TIM refuses
one flight in a batch. A probe that TIM refused would be a failed probe, so
that path stays mock tested only.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

import requests

from contrail.emissions.tim import rejects_key
from contrail.models import EmissionsResult, FlightRecord
from contrail.request_errors import describe
from contrail.schema import EmissionsSource

# The exact probe: Lufthansa LH400, Frankfurt to New York JFK. A daily,
# scheduled, nonstop service that has kept that number for decades, which is
# what a probe needs most: TIM only prices a flight it can find in published
# schedules, so a flight its airline renumbers or drops stops having an exact
# figure. That is this probe's known failure mode, and why its failure message
# points at the probe rather than at the instance.
#
# Thirty days ahead. TIM's documentation says the API covers flights departing
# in the next 11 months, but schedules are filed and revised a season at a
# time, so the far end of that window is the least reliable. A month out sits
# well inside the filed schedule, and is never close enough to depart, whatever
# time zone the run is in.
EXACT_CARRIER = "LH"
EXACT_FLIGHT_NUMBER = "400"
EXACT_ORIGIN = "FRA"
EXACT_DESTINATION = "JFK"
EXACT_DAYS_AHEAD = 30

# The route average probe: London Heathrow to New York JFK, a month ago. TIM's
# typical endpoint answers for a market, any date, so the carrier and number
# only make the line readable; what matters is that the route is one of the
# busiest there is and will not drop out of TIM's data. A past date is what
# sends it to the typical endpoint, as a flight first seen after departure is.
TYPICAL_CARRIER = "BA"
TYPICAL_FLIGHT_NUMBER = "117"
TYPICAL_ORIGIN = "LHR"
TYPICAL_DESTINATION = "JFK"
TYPICAL_DAYS_AGO = 30

DETAILED = "computeDetailedFlightEmissions"
PLAIN = "computeFlightEmissions"
TYPICAL = "computeTypicalFlightEmissions"


def probe_flights(now: datetime) -> tuple[FlightRecord, FlightRecord]:
    """The exact probe and the route average probe, dated relative to ``now``."""
    today = now.date()
    exact = FlightRecord(
        source="check",
        source_id="exact",
        flight_date=today + timedelta(days=EXACT_DAYS_AHEAD),
        carrier_code=EXACT_CARRIER,
        flight_number=EXACT_FLIGHT_NUMBER,
        origin=EXACT_ORIGIN,
        destination=EXACT_DESTINATION,
    )
    typical = FlightRecord(
        source="check",
        source_id="typical",
        flight_date=today - timedelta(days=TYPICAL_DAYS_AGO),
        carrier_code=TYPICAL_CARRIER,
        flight_number=TYPICAL_FLIGHT_NUMBER,
        origin=TYPICAL_ORIGIN,
        destination=TYPICAL_DESTINATION,
    )
    return exact, typical


@dataclass
class Outcome:
    """What ``run`` found: one line per probe, and why it failed, if it did."""

    lines: list[str]
    problems: list[str]

    @property
    def passed(self) -> bool:
        return not self.problems


def _label(flight: FlightRecord) -> str:
    return (
        f"{flight.carrier_code}{flight.flight_number} {flight.origin}-{flight.destination} "
        f"{flight.flight_date.isoformat()}"
    )


def _figure(result: EmissionsResult) -> str:
    if result.grams_economy is None:
        return "no figure"
    version = f", model {result.model_version}" if result.model_version else ""
    return f"{result.grams_economy / 1000:.1f} kg CO2e economy{version}"


def _endpoint(result: EmissionsResult, answered: list[str]) -> str:
    """Which endpoint a figure came from, as far as the provider's record shows."""
    if result.method == EmissionsSource.EXACT:
        return DETAILED if DETAILED in answered else PLAIN
    if result.method == EmissionsSource.TYPICAL_ROUTE_AVERAGE:
        return TYPICAL
    return "no endpoint"


def _line(passed: bool, kind: str, flight: FlightRecord, result: EmissionsResult, endpoint: str):
    """``ok    exact    LH400 FRA-JFK 2027-01-20: 250.0 kg CO2e economy, ...``"""
    mark = "ok" if passed else "FAIL"
    return f"{mark:<4}  {kind:<7}  {_label(flight)}: {_figure(result)}, from {endpoint}"


def _shape_changed(kind: str, endpoint: str) -> str:
    return (
        f"TIM answered the {kind} probe from {endpoint}, but with no economy figure. The "
        "key works. This points at contrail, not at your setup: TIM's answer may have "
        "changed shape. Please report it."
    )


def run(provider, now: datetime) -> Outcome:
    """Ask ``provider`` about both probes in one ``compute()``, as a sync would.

    A request that fails outright (a rejected key, no connection) raises, and
    ``unreachable`` describes it: that is the instance's problem, not the
    probe's. Anything that comes back is judged here.
    """
    exact, typical = probe_flights(now)
    results = provider.compute([exact, typical], now=now)
    answered = list(getattr(provider, "answered", []))

    lines: list[str] = []
    problems: list[str] = []

    got = results[exact.key]
    endpoint = _endpoint(got, answered)
    passed = endpoint == DETAILED and got.grams_economy is not None
    lines.append(_line(passed, "exact", exact, got, endpoint))
    if endpoint == DETAILED and not passed:
        problems.append(_shape_changed("exact", endpoint))
    elif endpoint == PLAIN:
        problems.append(
            f"TIM's {DETAILED} endpoint refused the probe flight, and {PLAIN} priced it "
            "instead. The key works. This points at contrail, not at your setup: TIM may "
            "have changed what the detailed endpoint accepts. Please report it."
        )
    elif not passed:
        problems.append(
            f"TIM had no exact figure for {_label(exact)}. The key works, since TIM "
            "answered. This points at the probe, not at your setup: the airline may have "
            "renumbered or dropped the flight contrail uses as a probe. Please report it, "
            "so the probe can be moved to another flight."
        )

    got = results[typical.key]
    endpoint = _endpoint(got, answered)
    passed = endpoint == TYPICAL and got.grams_economy is not None
    lines.append(_line(passed, "average", typical, got, endpoint))
    if endpoint == TYPICAL and not passed:
        problems.append(_shape_changed("route average", endpoint))
    elif not passed:
        problems.append(
            f"TIM had no route average for {typical.origin}-{typical.destination}. The key "
            "works, since TIM answered. This points at contrail, not at your setup: TIM's "
            "typical endpoint may have changed. Please report it."
        )
    return Outcome(lines, problems)


def unreachable(exc: requests.RequestException) -> str:
    """Why no probe could be asked: always the instance's, or TIM's own, problem."""
    if rejects_key(getattr(exc, "response", None)):
        return (
            f"TIM rejected the API key: {describe(exc)}.\n"
            "This points at your setup, not the probe: check TIM_API_KEY, and that the "
            "Travel Impact Model API is enabled in the key's Google Cloud project."
        )
    return (
        f"Could not get an answer from TIM: {describe(exc)}.\n"
        "This points at your setup or at TIM itself, not the probe: check the network, "
        "the key's quota, and try again later."
    )
