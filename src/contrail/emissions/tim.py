"""Google Travel Impact Model (TIM) emissions provider.

The hybrid behaviour is deliberate and correct:

1. Batch every new flight into ``computeFlightEmissions``. This only returns real
   numbers for flights that have not departed yet — a property of Google's API,
   not a bug here.
2. Anything that comes back without emissions data (i.e. it already departed)
   goes into a batched ``computeTypicalFlightEmissions`` call, which gives a
   route/market average for any date.
3. Each flight records which method produced its number.

Practical implication: run the sync regularly, so upcoming flights are priced
exactly *before* they depart. Flights first discovered after they've flown get
the route average instead.
"""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Sequence
from datetime import UTC, datetime

import requests

from contrail import net
from contrail.models import EmissionsResult, FlightRecord
from contrail.schema import EmissionsSource

TIM_BASE_URL = "https://travelimpactmodel.googleapis.com/v1"
BATCH_SIZE = 200  # flights per TIM API request
REQUEST_TIMEOUT = 30

# The shapes TIM takes. Anything else is not worth a request: a whole batch is
# refused over one bad entry, and an importer can hand over a code of another
# shape (an ICAO airport from OpenFlights, an unresolved ICAO airline from
# Flighty) because the source had nothing better.
_IATA_AIRPORT_RE = re.compile(r"[A-Z]{3}")
_IATA_CARRIER_RE = re.compile(r"[A-Z0-9]{2}")


def _iata_airports(flight: FlightRecord) -> bool:
    return all(
        _IATA_AIRPORT_RE.fullmatch((code or "").upper())
        for code in (flight.origin, flight.destination)
    )


def _iata_carrier(flight: FlightRecord) -> bool:
    return bool(_IATA_CARRIER_RE.fullmatch((flight.pricing_carrier_code or "").upper()))


def _describe_request(request: dict) -> str:
    """``BA16 SYD-SIN 2026-09-15``: enough to find the row, and nothing secret."""
    departure = request.get("departureDate") or {}
    day = "{:04d}-{:02d}-{:02d}".format(*(departure.get(k) or 0 for k in ("year", "month", "day")))
    return (
        f"{request.get('operatingCarrierCode')}{request.get('flightNumber')} "
        f"{request.get('origin')}-{request.get('destination')} {day}"
    )


def _describe_flight(flight: FlightRecord) -> str:
    return (
        f"{flight.pricing_carrier_code}{flight.pricing_flight_number} "
        f"{flight.origin}-{flight.destination} {flight.flight_date.isoformat()}"
    )


def _report(message: str) -> None:
    # stderr, never stdout: stdout is the sync report, which contrail-gh
    # commits around and the bug report template asks people to paste.
    print(message, file=sys.stderr)


def rejects_key(response) -> bool:
    """Whether a response is Google refusing the API key, rather than the request.

    Not only a 401 or 403: Google answers a key that is not valid at all with a
    400, which TIM otherwise uses to refuse one entry in a batch. Read as a
    refusal, a bad key would be narrowed down flight by flight, every flight
    recorded as ``no_data``, and the sync would report success. The body's
    ``ErrorInfo`` reason is what tells the two apart.
    """
    status = getattr(response, "status_code", None)
    if status in (401, 403):
        return True
    if status != 400:
        return False
    try:
        body = response.json()
    except (AttributeError, ValueError):
        return False
    error = body.get("error") if isinstance(body, dict) else None
    details = error.get("details") if isinstance(error, dict) else None
    return any(
        isinstance(detail, dict) and detail.get("reason") == "API_KEY_INVALID"
        for detail in details or []
    )


def _is_refusal(exc: requests.HTTPError) -> bool:
    """A 400: TIM refusing what it was asked, rather than failing to answer."""
    response = exc.response
    return response is not None and response.status_code == 400 and not rejects_key(response)


def _format_model_version(version: dict | None) -> str:
    """``3.0.0+20260814`` — the whole thing, not just the major.

    ``dated`` is the one that matters in practice: TIM rebuilds its dataset on
    that cadence, so two prices carrying the same ``dated`` cannot differ, and a
    figure is only ever as current as the dataset that produced it.
    """
    version = version or {}
    major, minor, patch = (version.get(k) for k in ("major", "minor", "patch"))
    if major is None:
        return json.dumps(version) if version else ""
    core = ".".join(str(part if part is not None else 0) for part in (major, minor, patch))
    dated = version.get("dated")
    return f"{core}+{dated}" if dated else core


def _as_detailed(data: dict) -> dict:
    """Reshape a plain ``computeFlightEmissions`` reply as a detailed one.

    Used only when the detailed endpoint has refused a batch: the figures are
    identical, so this keeps them at the cost of the provenance.
    """
    entries = [
        {
            "flight": entry.get("flight"),
            "flightEmissionsDetails": {
                key: entry[key]
                for key in ("emissionsGramsPerPax", "source", "contrailsImpactBucket")
                if key in entry
            },
        }
        for entry in data.get("flightEmissions", [])
    ]
    return {"modelVersion": data.get("modelVersion"), "flightsWithDetailedEmissions": entries}


def _identity(flight: dict | None) -> tuple:
    """A flight's identifiers, as the request and response both state them."""
    flight = flight or {}
    departure = flight.get("departureDate") or {}
    return (
        (flight.get("origin") or "").upper(),
        (flight.get("destination") or "").upper(),
        (flight.get("operatingCarrierCode") or "").upper(),
        flight.get("flightNumber"),
        departure.get("year"),
        departure.get("month"),
        departure.get("day"),
    )


def _grams_of(entry: dict | None) -> dict | None:
    if not entry:
        return None
    return (entry.get("flightEmissionsDetails") or {}).get("emissionsGramsPerPax")


def _provenance(entry: dict) -> dict:
    """Provenance entries keyed by type, e.g. FUEL_BURN, DISTANCE_ADJUSTMENT."""
    metadata = entry.get("emissionsMetadata") or {}
    entries = (metadata.get("emissionsProvenance") or {}).get("provenanceEntries") or []
    return {e.get("provenanceEntryType"): e for e in entries if e.get("provenanceEntryType")}


def _exact_result(entry: dict, grams: dict) -> EmissionsResult:
    details = entry.get("flightEmissionsDetails") or {}
    provenance = _provenance(entry)
    bucket = details.get("contrailsImpactBucket") or ""
    return EmissionsResult(
        method=EmissionsSource.EXACT,
        model_version=entry.get("modelVersion"),
        grams_first=grams.get("first"),
        grams_business=grams.get("business"),
        grams_premium_economy=grams.get("premiumEconomy"),
        grams_economy=grams.get("economy"),
        data_source=details.get("source"),
        # CONTRAILS_IMPACT_MODERATE -> moderate
        contrails_impact=bucket.removeprefix("CONTRAILS_IMPACT_").lower() or None,
        distance_km=(provenance.get("DISTANCE_ADJUSTMENT") or {}).get("estimatedFlightDistanceKm"),
        # The nearest thing TIM offers to naming the aircraft: it says how well
        # it matched an airframe, never which one.
        aircraft_match=(provenance.get("FUEL_BURN") or {}).get("fuelBurnEeaStrategy"),
        raw=entry,
    )


class TIMEmissionsProvider:
    """Prices flights using Google's Travel Impact Model API."""

    id = "tim"

    def __init__(self, api_key: str, base_url: str = TIM_BASE_URL):
        if not api_key:
            raise ValueError("TIMEmissionsProvider needs an API key (TIM_API_KEY).")
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        # Every endpoint that has answered, in order. Only `contrail check`
        # reads it: an exact figure looks the same whether the detailed endpoint
        # or the plain fallback produced it, and the probe has to tell them apart.
        self.answered: list[str] = []

    # -- public API ---------------------------------------------------------

    def compute(
        self, flights: Sequence[FlightRecord], now: datetime | None = None
    ) -> dict[str, EmissionsResult]:
        flights = list(flights)
        if not flights:
            return {}

        # Only flights that haven't departed can have an exact figure, and the
        # detailed endpoint doesn't merely return nothing for a past date — it
        # rejects the request with a 400, taking the whole batch down with it.
        # So never ask about a flight that has already gone. The caller passes
        # its own clock so one sync never disagrees with itself about "now".
        now = now or datetime.now(UTC)
        askable = [f for f in flights if _iata_airports(f)]
        for f in flights:
            if not _iata_airports(f):
                _report(
                    f"  TIM not asked about {_describe_flight(f)}: "
                    "an airport code is not a three letter IATA code. Fill its "
                    "emissions in by hand."
                )
        upcoming = [f for f in askable if not f.has_departed(now)]
        exact_ready = [f for f in upcoming if _iata_carrier(f)]
        for f in upcoming:
            if not _iata_carrier(f):
                _report(
                    f"  No exact figure asked for {_describe_flight(f)}: "
                    "the airline code is not a two character IATA code. Asking for the "
                    "route average instead."
                )

        exact = self._compute_exact(exact_ready) if exact_ready else {}

        needs_fallback = [f for f in askable if not _grams_of(exact.get(f.key))]
        typical = self._compute_typical(needs_fallback) if needs_fallback else {}

        results: dict[str, EmissionsResult] = {}
        for flight in flights:
            detail = exact.get(flight.key)
            grams = _grams_of(detail)
            if grams:
                results[flight.key] = _exact_result(detail, grams)
                continue

            fallback = typical.get(flight.key)
            grams = (fallback or {}).get("emissionsGramsPerPax")
            if not grams:
                results[flight.key] = EmissionsResult(method=EmissionsSource.NO_DATA)
                continue
            results[flight.key] = EmissionsResult(
                method=EmissionsSource.TYPICAL_ROUTE_AVERAGE,
                model_version=(fallback or {}).get("modelVersion"),
                grams_first=grams.get("first"),
                grams_business=grams.get("business"),
                grams_premium_economy=grams.get("premiumEconomy"),
                grams_economy=grams.get("economy"),
                raw=fallback or {},
            )
        return results

    # -- internals ----------------------------------------------------------

    def _post(self, endpoint: str, body: dict) -> dict:
        # The key goes in a header, never the query string. requests embeds the
        # full URL in the HTTPError it raises, and the README suggests piping
        # cron output to a log file — a query-string key would end up written
        # there in plaintext on any 403 or quota error.
        url = f"{self.base_url}/flights:{endpoint}"
        # Retried on a transient failure, never on a 400: see contrail.net.
        resp = net.post(
            url,
            json=body,
            headers={"x-goog-api-key": self.api_key},
            timeout=REQUEST_TIMEOUT,
        )
        resp.raise_for_status()
        data = resp.json()
        self.answered.append(endpoint)
        return data

    def _post_detailed(self, requests_body: list[dict]) -> dict:
        """The detailed endpoint, narrowing in on whatever it refuses.

        It validates strictly and rejects an entire batch over one bad entry.
        Falling the whole batch back to the plain endpoint would keep the figures
        but lose the provenance for every good flight in it — and provenance
        cannot be re-fetched once a flight departs. So split and retry, and only
        drop to the plain endpoint for the single flight that is actually at
        fault.
        """
        try:
            return self._post("computeDetailedFlightEmissions", {"flights": requests_body})
        except requests.HTTPError as exc:
            if not _is_refusal(exc):
                raise
            if len(requests_body) == 1:
                return self._post_plain(requests_body)

        half = len(requests_body) // 2
        left = self._post_detailed(requests_body[:half])
        right = self._post_detailed(requests_body[half:])
        return {
            "modelVersion": left.get("modelVersion") or right.get("modelVersion"),
            "flightsWithDetailedEmissions": (
                left.get("flightsWithDetailedEmissions", [])
                + right.get("flightsWithDetailedEmissions", [])
            ),
        }

    def _post_plain(self, requests_body: list[dict]) -> dict:
        """The plain endpoint, for the one flight the detailed one refused.

        Written for a past date, which the plain endpoint answers with an empty
        result. A request that is malformed rather than merely past is refused
        here too. That flight then gets no entry, and falls to the route average
        or ``no_data`` like any other unpriced flight, rather than failing the
        sync and losing every other flight's figure with it.
        """
        try:
            return _as_detailed(self._post("computeFlightEmissions", {"flights": requests_body}))
        except requests.HTTPError as exc:
            if not _is_refusal(exc):
                raise
        for request in requests_body:
            _report(f"  TIM refused to price {_describe_request(request)}; check the source.")
        return {"modelVersion": None, "flightsWithDetailedEmissions": []}

    def _request_for(self, flight: FlightRecord) -> dict:
        return {
            "origin": flight.origin,
            "destination": flight.destination,
            # The field means what it says: on a codeshare, TIM only prices the
            # operating flight, not the marketing one.
            "operatingCarrierCode": flight.pricing_carrier_code,
            "flightNumber": int(flight.pricing_flight_number),
            "departureDate": {
                "year": flight.flight_date.year,
                "month": flight.flight_date.month,
                "day": flight.flight_date.day,
            },
        }

    def _compute_exact(self, flights: Sequence[FlightRecord]) -> dict[str, dict]:
        """Returns key -> the flight's whole entry from the detailed response.

        Uses ``computeDetailedFlightEmissions`` rather than the plain endpoint:
        same request, same batching, identical per-cabin figures, but it also
        carries the provenance — distance, load factors, aircraft-match quality,
        the well-to-tank/tank-to-wake split. TIM will never price a departed
        flight again, so anything not captured now is gone for good.
        """
        results: dict[str, dict] = {}
        for i in range(0, len(flights), BATCH_SIZE):
            chunk = flights[i : i + BATCH_SIZE]
            requests_by_key = {f.key: self._request_for(f) for f in chunk}
            data = self._post_detailed(list(requests_by_key.values()))
            model_version = _format_model_version(data.get("modelVersion"))
            entries = data.get("flightsWithDetailedEmissions", [])

            # The response echoes each flight's identifiers, so match on identity
            # rather than position — an omitted or reordered entry would
            # otherwise attribute one flight's emissions to another.
            by_identity = {_identity(e.get("flight")): e for e in entries}
            # Position is only trustworthy when identity tells us nothing at all.
            # Mixing the two would hand an unmatched flight an entry another
            # flight has already claimed — the very cross-attribution matching on
            # identity exists to prevent.
            positional = not any(
                _identity(requests_by_key[f.key]) in by_identity for f in chunk
            ) and len(entries) == len(chunk)

            for position, flight in enumerate(chunk):
                entry = by_identity.get(_identity(requests_by_key[flight.key]))
                if entry is None and positional:
                    entry = entries[position]
                if entry is None:
                    continue
                results[flight.key] = {
                    **entry,
                    "modelVersion": model_version,
                    "request": requests_by_key[flight.key],
                }
        return results

    def _compute_typical(self, flights: Sequence[FlightRecord]) -> dict[str, dict]:
        """Route-average fallback for flights with no exact data. Returns key -> emissions."""
        results: dict[str, dict] = {}

        # Dedup markets to minimize calls: many flights often share one route.
        market_to_flights: dict[tuple[str, str], list[FlightRecord]] = {}
        for f in flights:
            market_to_flights.setdefault((f.origin, f.destination), []).append(f)

        markets = list(market_to_flights)
        refused: list[tuple[str, str]] = []
        for i in range(0, len(markets), BATCH_SIZE):
            for market, entry in self._post_typical(markets[i : i + BATCH_SIZE], refused).items():
                for key in (f.key for f in market_to_flights[market]):
                    # There is no detailed variant of this endpoint, so a
                    # route-average row gets the figures and the dataset version
                    # and nothing more.
                    results[key] = {
                        **entry,
                        "request": {"origin": market[0], "destination": market[1]},
                    }
        # Name every flight on a refused route, not only the route: several
        # flights can share one, and each is a row someone has to find.
        for market in refused:
            for f in market_to_flights[market]:
                _report(f"  TIM refused the route average for {_describe_flight(f)}.")
        return results

    def _post_typical(
        self, chunk: list[tuple[str, str]], refused: list[tuple[str, str]]
    ) -> dict[tuple[str, str], dict]:
        """The route-average endpoint, narrowing in on any market it refuses.

        Like the detailed endpoint, one bad entry is enough for TIM to refuse
        the whole batch. Split and retry, and the single market at fault gets no
        entry, so its flights are recorded as ``no_data``. Each such market is
        appended to ``refused``, for the caller to report flight by flight.
        """
        body = {"markets": [{"origin": o, "destination": d} for o, d in chunk]}
        try:
            data = self._post("computeTypicalFlightEmissions", body)
        except requests.HTTPError as exc:
            if not _is_refusal(exc):
                raise
            if len(chunk) == 1:
                refused.append(chunk[0])
                return {}
            half = len(chunk) // 2
            return {
                **self._post_typical(chunk[:half], refused),
                **self._post_typical(chunk[half:], refused),
            }

        model_version = _format_model_version(data.get("modelVersion"))
        asked = set(chunk)
        found: dict[tuple[str, str], dict] = {}
        for position, entry in enumerate(data.get("typicalFlightEmissions", [])):
            # The response echoes the market back. Trust that over position:
            # matching positionally would attribute one route's emissions to
            # a different flight if the API ever reordered or dropped an entry.
            echoed = entry.get("market") or {}
            market = (echoed.get("origin"), echoed.get("destination"))
            if market not in asked:
                if position >= len(chunk):
                    continue
                market = chunk[position]
            found[market] = {**entry, "modelVersion": model_version}
        return found
