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
import sys
from collections.abc import Iterable, Iterator
from datetime import date, datetime
from pathlib import Path
from typing import NamedTuple

from contrail.airlines import AirlineResolver
from contrail.airports import timezone_for
from contrail.importers import files
from contrail.models import FlightRecord, UnparsedEvent
from contrail.schema import CabinClass, EmissionsSource

# Flighty's own spelling, mapped onto contrail's. PREMIUM_ECONOMY has not been
# seen in an export but is the obvious fourth, and costs nothing to accept.
CABIN_CLASSES = {
    "ECONOMY": CabinClass.ECONOMY,
    "PREMIUM_ECONOMY": CabinClass.PREMIUM_ECONOMY,
    "PREMIUM ECONOMY": CabinClass.PREMIUM_ECONOMY,
    "BUSINESS": CabinClass.BUSINESS,
    "FIRST": CabinClass.FIRST,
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


ID_COLUMN = "Flight Flighty ID"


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


def _icao_code(value: str) -> str | None:
    """The value if it has the form of an ICAO airline code, three letters."""
    return value if re.fullmatch(r"[A-Z]{3}", value) else None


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


# What :func:`fallback_ids` writes for a row with a date and a route and no
# UUID. See ``Importer.ordinal_key``.
ORDINAL_KEY_RE = re.compile(r"^(?P<base>row:\d{4}-\d{2}-\d{2}:[^:#-]+-[^:#-]+)(?:#\d+)?$")


class FlightyCSVImporter:
    """Reads flights from one or more Flighty CSV exports."""

    id = "flighty_csv"
    ordinal_key = ORDINAL_KEY_RE

    @staticmethod
    def states_not_cancelled(flight: FlightRecord) -> bool:
        """Only an explicit ``false``: a blank ``Canceled`` cell states nothing."""
        return str(flight.raw.get("Canceled", "")).strip().lower() == "false"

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
        tables = []
        for export in exports:
            with open(export, newline="", encoding="utf-8-sig") as f:
                tables.append(list(csv.DictReader(f)))
        edits = carry_over_edits(*tables)
        if edits.lost:
            _warn_lost(edits.lost)
        # Numbered across every export at once, so one flight keeps one key
        # whichever exports happen to list it (:func:`fallback_ids`).
        for i, (rows, fallbacks) in enumerate(zip(edits.rows, edits.keys, strict=True)):
            for k, (row, fallback) in enumerate(zip(rows, fallbacks, strict=True)):
                if (i, k) in edits.superseded:
                    continue
                item = self._build(row, fallback)
                if before := edits.before.get((i, k)):
                    item.also_seen.append(f"{self.id}:{before}")
                yield item

    def parse(self, lines: Iterable[str]) -> Iterator[FlightRecord | UnparsedEvent]:
        """Turn one open export into FlightRecords and UnparsedEvents.

        Every field is its own column, so the only thing read from the rest of
        the file is how to number a row with no Flighty ID that shares its date
        and route with another (:func:`fallback_ids`).
        """
        rows = list(csv.DictReader(lines))
        (fallbacks,) = fallback_ids(rows)
        for row, fallback in zip(rows, fallbacks, strict=True):
            yield self._build(row, fallback)

    def _source_id(self, row: dict) -> str:
        """Flighty's own UUID for the flight.

        Stable across exports, which is what makes a re-export idempotent, and
        the key to join a contrail row back to everything the export holds that
        contrail does not store — seat, PNR, tail number, terminals.
        """
        return _text(row, ID_COLUMN)

    def _build(self, row: dict, fallback: str) -> FlightRecord | UnparsedEvent:
        origin = _text(row, "From").upper()
        destination = _text(row, "To").upper()
        flight_date = _parse_date(_text(row, "Date"))
        number = _text(row, "Flight")
        icao = _text(row, "Airline").upper()
        # Before the unparsed return as well as for a parsed row, or one airline
        # is stored under two codes.
        carrier = self.resolver.resolve_icao(icao) or icao

        departure = departure_datetime(row, origin)
        arrival = arrival_datetime(row, destination)
        if flight_date is None and departure is not None:
            flight_date = departure.date()

        # A flight number TIM cannot be asked about is not a parse: it sends the
        # number as an integer, and a whole batch fails on one bad entry.
        if not (flight_date and origin and destination and number.isdigit()):
            return self._unparsed(row, fallback, flight_date, carrier, number, origin, destination)

        return FlightRecord(
            source=self.id,
            source_id=self._source_id(row) or fallback,
            flight_date=flight_date,
            departure_time=departure,
            arrival_time=arrival,
            carrier_code=carrier,
            icao_codes={carrier: code} if (code := _icao_code(icao)) else {},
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
            "carrier_icao_code": _icao_code(_text(row, "Airline").upper()),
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
    """The departure :func:`departure_datetime` would read, as sortable text.

    The first column that *parses*, as there, not merely the first that holds
    something, or the numbering follows a different departure from the one the
    record carries. Empty when none parses, which sorts first.
    """
    for column in DEPARTURE_COLUMNS:
        if (parsed := _parse_datetime(_text(row, column))) is not None:
            return parsed.isoformat()
    return ""


def fallback_ids(*exports: list[dict]) -> list[list[str]]:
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

    **Numbered across all the exports read together**, one list of keys per
    export. Numbered per file, an older export listing the morning and evening
    flight and a newer one listing only the evening gave the evening the
    morning's key in the newer file, and keeping the newest reading of a key
    then dropped the morning flight. So a row's slot is its departure, plus its
    position among rows of that departure in its own file (a codeshare listed
    twice shares one), and the slots of every export together are ranked. A
    flight listed in several exports at one departure gets one key in all of
    them. A departure changed between two exports is two slots and so two keys,
    and the run reports the pair as two flights of one source on one route: the
    remedy is removing the older export once the newest lists every flight in it
    with the same detail. Not before: after an edit, an older export can be the
    only file holding a flight's cabin, seat and PNR (:func:`carry_over_edits`).
    """
    bases = [[_base_id(row) for row in rows] for rows in exports]
    slots: list[list[tuple | None]] = []
    ranked: dict[str, set[tuple]] = {}
    for rows, base in zip(exports, bases, strict=True):
        seen: dict[tuple, int] = {}
        file_slots: list[tuple | None] = []
        for row, b in zip(rows, base, strict=True):
            if not b or _text(row, "Flight Flighty ID"):
                file_slots.append(None)
                continue
            departure = _departure_text(row)
            seen[(b, departure)] = seen.get((b, departure), 0) + 1
            slot = (departure, seen[(b, departure)])
            ranked.setdefault(b, set()).add(slot)
            file_slots.append(slot)
        slots.append(file_slots)
    order = {b: {slot: n for n, slot in enumerate(sorted(found), 1)} for b, found in ranked.items()}

    keys = []
    for rows, base, file_slots in zip(exports, bases, slots, strict=True):
        file_keys = []
        for row, b, slot in zip(rows, base, file_slots, strict=True):
            if not b:
                # Nothing stable to key on without a date and a route, so key
                # on everything legible rather than let every such row share
                # one key and the first mask all the rest.
                file_keys.append(_legible_id(row))
            elif slot is None or order[b][slot] == 1:
                file_keys.append(b)
            else:
                file_keys.append(f"{b}#{order[b][slot]}")
        keys.append(file_keys)
    return keys


# The columns Flighty's "edit any flight" blanks in the export rather than
# changes (atdr/contrail#132), in the order the warning names them.
EDIT_BLANKED_COLUMNS = ("PNR", "Seat", "Seat Type", "Cabin Class", "Flight Reason")


class Edits(NamedTuple):
    """What :func:`carry_over_edits` found, by ``(export, row)`` position."""

    #: The exports, each edited row's blanks filled from before the edit.
    rows: list[list[dict]]
    #: Each edited row's Flighty ID from before the edit.
    before: dict[tuple[int, int], str]
    #: Every row of an ID an edit replaced, none of which is read on its own.
    superseded: set[tuple[int, int]]
    #: The columns the newest reading kept took from before the edit, per ID.
    lost: dict[str, list[str]]
    #: Each row's fallback key, from :func:`fallback_ids`.
    keys: list[list[str]]


def _same_edit(edited: dict, before: dict) -> bool:
    """Whether a row without an ID can be the edit of a row with one.

    Date and route, which both must state, then the departure when both state
    one, or else the airline and flight number: the checks
    ``resync.same_flight`` makes, for the same reason. A route flown twice in a
    day must not lend one flight's cabin to the other. Flighty strips a leading
    zero, so numbers are compared without one.
    """
    base = _base_id(edited)
    if base is None or base != _base_id(before):
        return False
    a, b = _departure_text(edited), _departure_text(before)
    if a and b:
        return a == b
    # A number alone is shared across airlines: BAW16 and UAL16.
    return _text(edited, "Airline").upper() == _text(before, "Airline").upper() and (
        _text(edited, "Flight").lstrip("0") == _text(before, "Flight").lstrip("0")
    )


def carry_over_edits(*exports: list[dict]) -> Edits:
    """Fill what Flighty's edit blanked from the exports before the edit.

    A flight changed with "edit any flight" is exported with no ID and with
    ``EDIT_BLANKED_COLUMNS`` empty, though the app still shows them, while an
    older export holds them under the old ID (atdr/contrail#132). Read as it
    stands, the newest export prices the flight as economy, and an older export
    that called the flight off still calls it off through the old ID.

    An edit is recognised by exactly that shape: a row without an ID, in an
    export where an ID it matches (:func:`_same_edit`) is no longer listed,
    though an older export lists it. Each blank in those columns is filled from
    the newest export before the edit that has a value. Everything else follows
    the edited row, which is the point of the edit: a corrected cancellation, a
    time, the airline. A field cleared on a flight that kept its ID, or on one
    that never had an ID, was cleared on purpose and stays clear.

    Only one to one. Two rows that could be the edit, or two vanished IDs one
    row could replace, change nothing, nor does a row that would not parse.
    The rows of the old ID are not read on their own, so the reading from
    before the edit cannot outvote it; the edited row carries the old ID
    instead, which keeps it matched to a stored row under that ID and keeps the
    export join (``also_seen_as``) working.

    That holds only where the edited row is the reading the CLI keeps: the
    first row without an ID under its key, newest export first. An edit matched
    only in an older export, whose key a newer row holds unmatched, is dropped
    with that row, so its old ID stays readable as before. For the same reason
    the warning (``lost``) counts only the reading kept, and stops once the
    newest export has the fields again; older copies are filled all the same.
    """
    keys = fallback_ids(*exports)
    kept: set[tuple[int, int]] = set()
    seen_keys: set[str] = set()
    for i, rows in enumerate(exports):
        for k, row in enumerate(rows):
            if not _text(row, ID_COLUMN) and keys[i][k] not in seen_keys:
                seen_keys.add(keys[i][k])
                kept.add((i, k))

    positions: dict[str, list[tuple[int, int]]] = {}
    for i, rows in enumerate(exports):
        for k, row in enumerate(rows):
            if flight_id := _text(row, ID_COLUMN):
                positions.setdefault(flight_id, []).append((i, k))

    filled = [list(rows) for rows in exports]
    before: dict[tuple[int, int], str] = {}
    superseded: set[tuple[int, int]] = set()
    suppressed: set[str] = set()
    lost: dict[str, list[str]] = {}

    for i, rows in enumerate(exports):
        # Listed in no export up to this one, so only in older ones; its
        # newest row is what an edit here replaced.
        gone = {
            flight_id: exports[at[0][0]][at[0][1]]
            for flight_id, at in positions.items()
            if at[0][0] > i
        }
        candidates = {
            k: [flight_id for flight_id, old in gone.items() if _same_edit(row, old)]
            for k, row in enumerate(rows)
            if not _text(row, ID_COLUMN) and _text(row, "Flight").isdigit()
        }
        claims: dict[str, int] = {}
        for found in candidates.values():
            for flight_id in found:
                claims[flight_id] = claims.get(flight_id, 0) + 1

        for k, found in candidates.items():
            if len(found) != 1 or claims[found[0]] != 1:
                continue
            (flight_id,) = found
            row = dict(rows[k])
            taken = []
            for column in EDIT_BLANKED_COLUMNS:
                if _text(row, column):
                    continue
                for j, at in positions[flight_id]:
                    if value := _text(exports[j][at], column):
                        row[column] = value
                        taken.append(column)
                        break
            filled[i][k] = row
            if (i, k) in kept and flight_id not in suppressed:
                suppressed.add(flight_id)
                before[(i, k)] = flight_id
                superseded.update(positions[flight_id])
                if taken:
                    lost[flight_id] = taken

    return Edits(filled, before, superseded, lost, keys)


def _warn_lost(lost: dict[str, list[str]]) -> None:
    """Option 1 of atdr/contrail#132, once the merge has done what it can."""
    columns = [c for c in EDIT_BLANKED_COLUMNS if any(c in found for found in lost.values())]
    count = len(lost)
    print(
        f"{count} flight{'' if count == 1 else 's'} edited in Flighty lost "
        f"{', '.join(columns)} in the newest export. Taken from an older export, which "
        "is now the only file that holds them: keep the older export.",
        file=sys.stderr,
    )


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
    targets: dict[str, set[str]] = {}
    current: set[str] = set()

    def consider(source_id: str) -> None:
        if (match := OLD_FALLBACK_RE.match(source_id)) and _parse_date(match[1]):
            date_part, origin, destination = match.groups()
            target = f"row:{date_part}:{origin.upper()}-{destination.upper()}"
            targets.setdefault(target, set()).add(source_id)
        elif not OLD_FALLBACK_RE.match(source_id):
            current.add(source_id.split("#", 1)[0])

    # A Flighty key may be a row's own, or only an alias on another source's
    # row that collapsing folded it into. Both are read, so a link follows its
    # key and a new-format alias blocks a migration it would collide with.
    for row in rows:
        if row.get("source") == FlightyCSVImporter.id:
            consider(row.get("source_id") or "")
        for link in (row.get("also_seen_as") or "").split():
            if link.startswith(prefix):
                consider(link[len(prefix) :])

    renames = {
        next(iter(old)): target
        for target, old in targets.items()
        if len(old) == 1 and target not in current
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


def migrate_carrier_codes(rows: list[dict]) -> tuple[list[dict], int]:
    """Give stored unparsed rows the IATA airline code a parsed row would have.

    0.13 and earlier stored Flighty's ICAO code on a row it could not parse, so
    Passport counted ``TOM`` and ``BY`` as two airlines. The ICAO code moves to
    ``carrier_icao_code``, its own column. Returns the rows and how many were
    corrected.

    This reaches departed rows, which a sync otherwise leaves alone. Nothing the
    freeze protects is involved: an unparsed row is never matched by its flight
    number and never priced from it. The bundled table alone decides, so no
    network is needed, and a code it lacks stays as it is. Applied to every row
    as loaded, so it is idempotent.
    """
    resolver = AirlineResolver(lookup=False)
    migrated = []
    corrected = 0
    for row in rows:
        if (
            row.get("source") == FlightyCSVImporter.id
            and row.get("emissions_source") == EmissionsSource.UNPARSED
        ):
            iata = resolver.resolve_icao(row.get("carrier_code"))
            if iata:
                icao = row["carrier_code"].strip().upper()
                row = {
                    **row,
                    "carrier_code": iata,
                    "carrier_icao_code": row.get("carrier_icao_code") or icao,
                }
                corrected += 1
        migrated.append(row)
    return migrated, corrected
