"""Flighty CSV export importer.

Flighty is a flight tracker whose export is the one source contrail has that
reports **the cabin actually flown**. Everywhere else the log has to assume
economy, which on a long-haul business seat understates by roughly four times.

Unlike a calendar feed this is a file, not a URL, and a full-history snapshot
rather than a rolling window — a single export can cover two decades, most of it
long past. Three consequences shape this module:

- **Almost every row is a departed flight**, so almost every row prices to a
  route average. That is the honest figure for a flight TIM will never quote
  again, and it is still far better than nothing.
- **The export overlaps whatever else is configured.** Matching that up is not
  this importer's job; it yields what the file says and ``resync`` decides what
  is a duplicate.
- **A re-export repeats everything**, so the same flight keeps its Flighty UUID
  and the same key run after run. Nothing is re-priced and nothing is rewritten.

The format is far tidier than a calendar feed: fixed columns, no free text to
regex at. Two things still need care, and both are verified against a real
export rather than assumed:

- ``Airline`` is **ICAO** (``BAW``), while TIM wants IATA (``BA``).
- ``Date`` is already the local calendar date at the origin, matching the
  scheduled gate departure on every row, which is exactly what TIM asks for.
"""

from __future__ import annotations

import csv
import re
from collections.abc import Iterable, Iterator
from datetime import date, datetime
from pathlib import Path

from contrail.airlines import AirlineResolver
from contrail.airports import timezone_for
from contrail.importers import files
from contrail.models import FlightRecord, UnparsedEvent

# Flighty's own spelling, mapped onto contrail's. PREMIUM_ECONOMY has not been
# seen in an export but is the obvious fourth, and costs nothing to accept.
CABIN_CLASSES = {
    "ECONOMY": "economy",
    "PREMIUM_ECONOMY": "premium_economy",
    "PREMIUM ECONOMY": "premium_economy",
    "BUSINESS": "business",
    "FIRST": "first",
    # PRIVATE is deliberately absent. TIM's per-cabin figures describe a seat on
    # a scheduled airliner and say nothing useful about a private charter, so the
    # honest answer is to leave the cabin unknown and let the row be corrected by
    # hand.
}

# Departure times, best first. Scheduled comes before actual because it is what
# the schedule TIM prices against says, and it is the only one an upcoming
# flight has.
SCHEDULED_GATE_DEPARTURE = "Gate Departure (Scheduled)"

DEPARTURE_COLUMNS = (
    SCHEDULED_GATE_DEPARTURE,
    "Take off (Scheduled)",
    "Gate Departure (Actual)",
    "Take off (Actual)",
)

ARRIVAL_COLUMN = "Gate Arrival (Scheduled)"

# Columns worth showing a human on a row that failed to parse. The rest of the
# export is Flighty's own UUIDs, which tell a reader nothing.
SUMMARY_COLUMNS = (
    "Date",
    "Airline",
    "Flight",
    "From",
    "To",
    "Cabin Class",
    "Gate Departure (Scheduled)",
)


def _text(row: dict, column: str) -> str:
    return (row.get(column) or "").strip()


def _parse_date(value: str) -> date | None:
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _parse_datetime(value: str) -> datetime | None:
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def departure_datetime(row: dict, origin: str | None) -> datetime | None:
    """The scheduled departure, given the origin's own timezone.

    Flighty writes wall-clock local time with no offset (``2026-09-02T07:50``).
    Attaching the origin's zone turns that into a real instant, which is what
    lets the freeze boundary be exact to the minute instead of a date comparison.
    An airport contrail can't identify leaves the value naive, which the boundary
    already knows how to fall back from.
    """
    for column in DEPARTURE_COLUMNS:
        parsed = _parse_datetime(_text(row, column))
        if parsed is not None:
            zone = timezone_for(origin)
            return parsed.replace(tzinfo=zone) if zone and parsed.tzinfo is None else parsed
    return None


def arrival_datetime(row: dict, destination: str | None) -> datetime | None:
    """The scheduled gate arrival, given the destination's timezone.

    Do not fall through to landing or actual times. Passport labels the derived
    duration as scheduled block time, so mixing differently defined endpoints
    would produce a precise-looking but dishonest number.

    Which is why the guard is that the scheduled gate departure *parses*, not
    merely that the cell holds something: an unparseable one sends
    :func:`departure_datetime` down the fallbacks, and pairing a takeoff time
    with a gate arrival is the mixture this exists to refuse.
    """
    if _parse_datetime(_text(row, SCHEDULED_GATE_DEPARTURE)) is None:
        return None
    parsed = _parse_datetime(_text(row, ARRIVAL_COLUMN))
    zone = timezone_for(destination)
    return parsed.replace(tzinfo=zone) if parsed and zone and parsed.tzinfo is None else parsed


def cabin_class(value: str) -> str | None:
    return CABIN_CLASSES.get(value.strip().upper())


def flight_reason(value: str) -> str | None:
    reason = value.strip().lower()
    return reason or None


def is_cancelled(value: str) -> bool:
    return value.strip().lower() == "true"


def export_files(path: str) -> list[Path]:
    """Every Flighty export the configured path names, newest first.

    See :func:`contrail.importers.files.export_files` for what a path may be
    and why finding nothing only warns.
    """
    return files.export_files(
        path,
        f"No Flighty export found at {path!r} — no cabin classes will be filled in "
        "from one this run.",
    )


class FlightyCSVImporter:
    """Reads flights from one or more Flighty CSV exports."""

    id = "flighty_csv"

    def __init__(self, resolver: AirlineResolver | None = None):
        self.resolver = resolver if resolver is not None else AirlineResolver()
        # See ``Importer``: an export found vouches, a path matching none does not.
        self.vouched = False

    def fetch(self, config: dict) -> Iterable[FlightRecord | UnparsedEvent]:
        path = config.get("path") or config.get("csv_path")
        if not path:
            raise ValueError(
                f"Source of type {self.id!r} needs a 'path' (a Flighty export CSV, "
                "a directory of them, or a glob)."
            )
        if "airline_lookup" in config:
            self.resolver.lookup = bool(config["airline_lookup"])

        exports = export_files(str(path))
        self.vouched = bool(exports)
        for export in exports:
            with open(export, newline="", encoding="utf-8-sig") as f:
                yield from self.parse(f)

    def parse(self, lines: Iterable[str]) -> Iterator[FlightRecord | UnparsedEvent]:
        """Turn an open export into FlightRecords and UnparsedEvents.

        Every field is its own column, so the only thing read from the rest of
        the file is how to number a row with no Flighty ID that shares its date
        and route with another (:func:`fallback_ids`).
        """
        rows = list(csv.DictReader(lines))
        for row, fallback in zip(rows, fallback_ids(rows), strict=True):
            yield self._build(row, fallback)

    def _source_id(self, row: dict) -> str:
        """Flighty's own UUID for the flight.

        Stable across exports, which is what makes a re-export idempotent, and
        the key to join a contrail row back to everything the export holds that
        contrail does not store — seat, PNR, tail number, terminals.
        """
        return _text(row, "Flight Flighty ID")

    def _build(self, row: dict, fallback: str) -> FlightRecord | UnparsedEvent:
        origin = _text(row, "From").upper()
        destination = _text(row, "To").upper()
        flight_date = _parse_date(_text(row, "Date"))
        number = _text(row, "Flight")
        icao = _text(row, "Airline").upper()

        departure = departure_datetime(row, origin)
        arrival = arrival_datetime(row, destination)
        if flight_date is None and departure is not None:
            flight_date = departure.date()

        # A flight number TIM cannot be asked about is not a parse: it sends the
        # number as an integer, and a whole batch fails on one bad entry.
        if not (flight_date and origin and destination and number.isdigit()):
            return self._unparsed(row, fallback, flight_date, icao, number, origin, destination)

        carrier = self.resolver.resolve_icao(icao) or icao
        return FlightRecord(
            source=self.id,
            source_id=self._source_id(row) or fallback,
            flight_date=flight_date,
            departure_time=departure,
            arrival_time=arrival,
            carrier_code=carrier,
            flight_number=number,
            origin=origin,
            destination=destination,
            cabin_class=cabin_class(_text(row, "Cabin Class")),
            aircraft_type=_text(row, "Aircraft Type Name") or None,
            flight_reason=flight_reason(_text(row, "Flight Reason")),
            cancelled=is_cancelled(_text(row, "Canceled")),
            raw={"summary": f"{carrier}{number} {origin}->{destination} {flight_date}", **row},
        )

    def _unparsed(
        self,
        row: dict,
        fallback: str,
        flight_date: date | None,
        carrier: str,
        number: str,
        origin: str,
        destination: str,
    ) -> UnparsedEvent:
        # Keep whatever was recovered. A partial flight_date above all: storage
        # sorts on it, and a dateless row sorts to the top of the file and stays
        # there.
        partial = {
            "flight_date": flight_date,
            "carrier_code": carrier,
            "flight_number": number,
            "origin": origin,
            "destination": destination,
        }
        return UnparsedEvent(
            source=self.id,
            source_id=self._source_id(row) or fallback,
            raw_text=" | ".join(f"{c}={_text(row, c)}" for c in SUMMARY_COLUMNS if _text(row, c)),
            partial={k: v for k, v in partial.items() if v},
        )


# What 0.9 and earlier keyed a row without an ID on: every legible column,
# ``row:<Date>-<Airline>-<Flight>-<From>-<To>`` with ``?`` for a blank cell.
OLD_FALLBACK_RE = re.compile(r"^row:(\d{4}-\d{2}-\d{2})-[^-]*-[^-]*-([^-?]+)-([^-?]+)$")


def _legible_id(row: dict) -> str:
    parts = [_text(row, c) for c in ("Date", "Airline", "Flight", "From", "To")]
    return "row:" + "-".join(part or "?" for part in parts)


def _base_id(row: dict) -> str | None:
    """``row:YYYY-MM-DD:FROM-TO``, or None without a date and a route."""
    flight_date = _parse_date(_text(row, "Date"))
    origin, destination = _text(row, "From").upper(), _text(row, "To").upper()
    if flight_date and origin and destination:
        return f"row:{flight_date.isoformat()}:{origin}-{destination}"
    return None


def _departure_text(row: dict) -> str:
    return next((_text(row, c) for c in DEPARTURE_COLUMNS if _text(row, c)), "")


def fallback_ids(rows: list[dict]) -> list[str]:
    """Keys for rows Flighty gave no UUID: ``row:YYYY-MM-DD:FROM-TO``.

    Every export seen has a UUID on every row it hasn't edited, but a manual
    record or one changed with "edit any flight" has none (atdr/contrail#89).
    Date and route only, as ``openflights_csv`` keys its rows, so correcting the
    number, the airline, the cabin or the time keeps the key, and so does
    Flighty stripping a leading zero. A new key is harmless for a parsed flight
    but a second row for an unparsed one, which claims no identity to be
    matched on.

    The same route twice in a day takes ``#2`` onwards, numbered in departure
    order rather than file order, so moving a row does not swap the keys. Only
    rows without a UUID take part, and a row with no date or route keeps the
    legible fallback. Computed for every row; a row with a UUID never uses it.
    """
    base = [_base_id(row) for row in rows]
    # Nothing stable to key on without a date and a route, so key on everything
    # legible rather than let every such row share one key and the first mask
    # all the rest.
    keys = [b or _legible_id(row) for b, row in zip(base, rows, strict=True)]
    numbered = [i for i, row in enumerate(rows) if base[i] and not _text(row, "Flight Flighty ID")]
    seen: dict[str, int] = {}
    for i in sorted(numbered, key=lambda i: (base[i], _departure_text(rows[i]), i)):
        seen[base[i]] = seen.get(base[i], 0) + 1
        if seen[base[i]] > 1:
            keys[i] = f"{base[i]}#{seen[base[i]]}"
    return keys


def migrate_fallback_keys(rows: list[dict]) -> list[dict]:
    """Rewrite stored keys from the old fallback format to date and route.

    Without it, the first sync after the key changed would report each such
    row under a new key: a parsed row only gains an ``also_seen_as`` entry, but
    an unparsed one is written a second time, the trap the new key exists to
    close. Applied to every row as loaded, so it is idempotent, and the file is
    rewritten once because the result differs from what was read.

    Only when the answer is certain. Two old keys on one date and route, or one
    beside a row already under the new key, would need the export's departure
    order to number, which the stored rows cannot always supply; those keep
    their old keys and are reported under new ones once. Links in
    ``also_seen_as`` follow the rows they point to.
    """
    prefix = f"{FlightyCSVImporter.id}:"
    targets: dict[str, list[str]] = {}
    current: set[str] = set()
    for row in rows:
        if row.get("source") != FlightyCSVImporter.id:
            continue
        source_id = row.get("source_id") or ""
        if match := OLD_FALLBACK_RE.match(source_id):
            date_part, origin, destination = match.groups()
            target = f"row:{date_part}:{origin.upper()}-{destination.upper()}"
            targets.setdefault(target, []).append(source_id)
        else:
            current.add(source_id.split("#", 1)[0])

    renames = {
        old[0]: target for target, old in targets.items() if len(old) == 1 and target not in current
    }
    if not renames:
        return rows

    def relink(value: str) -> str:
        return " ".join(
            sorted(
                prefix + renames.get(key[len(prefix) :], key[len(prefix) :])
                if key.startswith(prefix)
                else key
                for key in value.split()
            )
        )

    migrated = []
    for row in rows:
        new = dict(row)
        if row.get("source") == FlightyCSVImporter.id and row.get("source_id") in renames:
            new["source_id"] = renames[row["source_id"]]
        if row.get("also_seen_as"):
            new["also_seen_as"] = relink(row["also_seen_as"])
        migrated.append(new)
    return migrated
