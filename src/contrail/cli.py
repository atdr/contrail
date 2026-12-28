"""Command line interface: sync, source inspection, and Passport generation."""

from __future__ import annotations

import argparse
import sys
import traceback
import webbrowser
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from importlib.resources import files
from itertools import count
from pathlib import Path
from typing import NamedTuple

import requests

from contrail import __version__, probe, resync
from contrail.config import (
    DEFAULT_CSV_PATH,
    DEFAULT_PASSPORT_SITE,
    PASSPORT_FORMATS,
    Config,
    ConfigError,
    load_config,
)
from contrail.emissions import get_provider
from contrail.importers import IMPORTERS, get_importer
from contrail.importers.flighty_csv import migrate_carrier_codes, migrate_fallback_keys
from contrail.models import FlightRecord, UnparsedEvent
from contrail.passport import DEFAULT_OUTPUT_PATH
from contrail.passport import render_if_changed as render_passport
from contrail.request_errors import describe
from contrail.storage import get_raw_log, get_storage, kg_value, normalize_rows, total_kg
from contrail.storage.local_csv import STATUS_CANCELLED, actual_kg, row_key
from contrail.storage.raw_log import default_path as default_raw_path


def _now():
    """The current instant, in UTC.

    Indirected so tests can pin it: the open/frozen boundary is a comparison
    against now, and a suite that depends on the real clock quietly starts
    failing once its fixture dates fall into the past.
    """
    return datetime.now(UTC)


def _grams_to_kg(grams) -> str:
    """Grams to kilograms, as a string.

    Every value in a row dict is a string, so a freshly built row and one loaded
    back from the CSV compare and aggregate identically.
    """
    return "" if grams is None else str(round(grams / 1000, 3))


# How many upcoming rows a source that vouched but returned nothing may cancel
# in one run without ``--force``. An empty but valid calendar is how cancelling
# the last trip in a feed looks, and also, possibly, how a revoked TripIt URL
# looks (atdr/contrail#105 has the open question). Two lets a cancelled return
# trip through, the usual shape of a last trip, while a revoked URL on an
# account with more travel booked still fails loudly. A wrong cancellation of
# an open row keeps its figures and is restored when the flight reappears, so
# the cap bounds a quiet mistake rather than a permanent one.
EMPTY_SOURCE_CANCEL_LIMIT = 2


def _states_flew(flight: FlightRecord) -> bool:
    """Whether this record says outright that the flight was not cancelled.

    See ``Importer.states_not_cancelled``. Looked up by source id so a record
    needs no flag of its own.
    """
    states = getattr(IMPORTERS.get(flight.source), "states_not_cancelled", None)
    return not flight.cancelled and bool(states and states(flight))


def collect(config: Config) -> tuple[list[FlightRecord], list[UnparsedEvent], set[str]]:
    """Run every configured source and return what they found.

    Also the importers that vouched for what they returned, emptiness included
    (see ``Importer``). A source that raised never gets that far.
    """
    flights: list[FlightRecord] = []
    unparsed: list[UnparsedEvent] = []
    vouched: set[str] = set()

    for source_config in config.require_importers():
        type_name = source_config.get("type")
        if not type_name:
            raise ConfigError(f"Source entry is missing a 'type': {source_config!r}")
        importer = get_importer(type_name)()
        print(f"Fetching from {type_name}...")
        for item in importer.fetch(source_config):
            if isinstance(item, FlightRecord):
                flights.append(item)
            else:
                unparsed.append(item)
        if getattr(importer, "vouched", False):
            vouched.add(importer.id)

    return flights, unparsed, vouched


def _dedup(items) -> dict:
    """Feed items keyed for lookup, first occurrence winning."""
    seen: dict = {}
    for item in items:
        seen.setdefault(item.key, item)
    return seen


def _ordinal_base(source: str, source_id: str) -> str | None:
    """The date and route a numbered key counts from, or None for any other key."""
    pattern = getattr(IMPORTERS.get(source), "ordinal_key", None)
    match = pattern.match(source_id) if pattern else None
    return f"{source}:{match['base']}" if match else None


class Remap(NamedTuple):
    """What ``_remap_ordinals`` decided: renames, old key to new, and two kinds
    of record and stored row to report."""

    renames: dict[str, str]
    # Filed by key against a row that departs at another time, because the
    # departures could not settle which row is which.
    clashes: list[tuple[FlightRecord, dict]]
    # Given a row's key on departure order alone, against the source's own
    # numbering.
    guesses: list[tuple[FlightRecord, dict]]
    # Stored as a new flight beside a stored row on its date and route, where
    # a missing time left the departures unable to say which flight is which.
    untimed: list[tuple[FlightRecord, dict]]


def _remap_ordinals(rows, items) -> Remap:
    """Move numbered keys onto the stored rows they describe (atdr/contrail#130).

    A source with no ids of its own keys a record on its date and route,
    ``#2`` onwards for a repeat, numbered in departure order and recomputed on
    every read (``Importer.ordinal_key``). An earlier flight added later on a
    stored route and day takes the stored flight's number, which then moves to
    ``#2``, and matching by key would file the new flight against the stored
    row and add the stored one again. So within one source, date and route:

    1. A record whose departure is exactly a stored row's takes that row's key,
       and the row keeps it: the file is not rewritten.
    2. The records and rows left over, those that state a time, are paired in
       departure order when there are as many of each. A row's key may no
       longer follow the source's numbering, once step 1 has kept one, so a
       retimed flight is found by where it sits among the others rather than
       by its number. One of each is a flight retimed; more than one is a
       guess, reported where it overrides the source's numbering.
    3. A record left holding a key that went to another is renumbered onto the
       first number that is neither stored, linked from a row, nor in use.
       Everything else keeps the key the source gave it.

    Only where the departures can decide. A departure that two records, or two
    rows, share has no single answer, and neither has a different count of
    records and rows left over. The first keeps the source's numbering, the
    second keeps step 1, and in both a record then filed by key against a row
    that departs at another time is returned as a clash to report: it may be
    the duplicate this exists to stop. A side that states no time takes no
    part, so where neither does the source's numbering stands, unreported.

    A stored flight is a row of the source, or a numbered key another source's
    row holds in ``also_seen_as``, at that row's departure: a flight folded
    into a TripIt row is still stored, and its number must not move.

    ``items`` are the run's records and unparsed events, one per key.
    """
    groups: dict[str, tuple[list[dict], list]] = {}
    # Keys stored as another row's link are spoken for too: handing one to a
    # displaced record would file it against the row that lists it.
    linked: set[str] = set()
    for row in rows:
        own = _ordinal_base(row.get("source", ""), row.get("source_id", ""))
        if own:
            groups.setdefault(own, ([], []))[0].append(row)
        linked.update(resync.links(row))
        # A numbered key folded into another row is a stored flight too, at
        # that row's departure, or its record finds no row and is renumbered
        # on every sync. Several of one row's keys in one group, a codeshare
        # listed twice, are one flight: the first stands for them all.
        aliases: dict[str, str] = {}
        for link in sorted(resync.links(row)):
            source, _, source_id = link.partition(":")
            if (base := _ordinal_base(source, source_id)) and base != own:
                aliases.setdefault(base, link)
        for base, link in aliases.items():
            source, _, source_id = link.partition(":")
            alias = {**row, "source": source, "source_id": source_id, OWNER: row}
            groups.setdefault(base, ([], []))[0].append(alias)
    flight_keys = {item.key for item in items if isinstance(item, FlightRecord)}
    for item in items:
        # An unparsed reading of a key that also parsed is dropped later, and
        # follows its key's rename, so it holds no key of its own.
        if isinstance(item, UnparsedEvent) and item.key in flight_keys:
            continue
        if base := _ordinal_base(item.source, item.source_id):
            groups.setdefault(base, ([], []))[1].append(item)

    remap = Remap({}, [], [], [])
    for base, (stored, feed) in groups.items():
        if not feed:
            continue
        by_key = {row_key(row): row for row in stored}
        stored_at: dict[datetime, list[dict]] = {}
        for row in stored:
            if (departure := resync.row_departure(row)) is not None:
                stored_at.setdefault(departure, []).append(row)
        feed_at: dict[datetime, list[FlightRecord]] = {}
        for item in feed:
            if isinstance(item, FlightRecord) and (departure := resync.flight_marks(item)[0]):
                feed_at.setdefault(departure, []).append(item)

        shared = stored_at.keys() & feed_at.keys()
        if any(len(stored_at[t]) > 1 or len(feed_at[t]) > 1 for t in shared):
            remap.clashes.extend(_clashing([i for g in feed_at.values() for i in g], {}, by_key))
            remap.untimed.extend(_untimed(stored, feed, {}, by_key, linked))
            continue

        pairs = {feed_at[t][0].key: row_key(stored_at[t][0]) for t in shared}
        left_feed = [feed_at[t] for t in sorted(feed_at.keys() - shared)]
        left_stored = [stored_at[t] for t in sorted(stored_at.keys() - shared)]
        uncertain = bool(left_feed and left_stored)
        if (
            uncertain
            and len(left_feed) == len(left_stored)
            and all(len(group) == 1 for group in left_feed + left_stored)
        ):
            uncertain = False
            for (item,), (row,) in zip(left_feed, left_stored, strict=True):
                pairs[item.key] = row_key(row)
                if len(left_feed) > 1 and item.key != row_key(row):
                    remap.guesses.append((item, _owner(row)))

        taken = set(pairs.values())
        displaced = [i.key for i in feed if i.key not in pairs and i.key in taken]
        kept = {i.key for i in feed if i.key not in pairs and i.key not in taken}
        in_use = taken | kept | set(by_key)
        spare = (
            key
            for n in count(1)
            if (key := f"{base}#{n}" if n > 1 else base) not in in_use and key not in linked
        )
        renames = {old: new for old, new in pairs.items() if old != new}
        renames.update({old: next(spare) for old in displaced})
        remap.renames.update(renames)
        if uncertain:
            remap.clashes.extend(_clashing([i for g in left_feed for i in g], renames, by_key))
        remap.untimed.extend(_untimed(stored, feed, renames, by_key, linked))
    return remap


# Marks the stand-in ``_remap_ordinals`` builds for a numbered key stored only
# as another row's link, with the row that holds it.
OWNER = "_owner"


def _owner(row: dict) -> dict:
    """The stored row itself, for a stand-in built from one of its links."""
    return row.get(OWNER, row)


def _untimed(
    stored, feed, renames: dict[str, str], by_key: dict, linked: set[str]
) -> list[tuple[FlightRecord, dict]]:
    """The records of one date and route about to be stored as new flights
    beside a stored row, where the record or a stored row states no time.

    Without times the numbering cannot be checked, so an earlier flight added
    later may have taken the stored flight's key, and this new one may be the
    stored flight again. Reported only on the sync that adds the row.
    """
    if not stored:
        return []
    untimed_rows = [row for row in stored if resync.row_departure(row) is None]
    return [
        (item, _owner(untimed_rows[0] if untimed_rows else stored[0]))
        for item in feed
        if isinstance(item, FlightRecord)
        and (key := renames.get(item.key, item.key)) not in by_key
        and key not in linked
        and (untimed_rows or resync.flight_marks(item)[0] is None)
    ]


def _clashing(records, renames: dict[str, str], by_key: dict) -> list[tuple[FlightRecord, dict]]:
    """The records filed by key, after ``renames``, against a stored row that
    departs at another time than they do."""
    return [
        (item, _owner(by_key[key]))
        for item in records
        if (key := renames.get(item.key, item.key)) in by_key
        and resync.row_departure(by_key[key]) not in (None, item.departure_time)
    ]


def _rekeyed(item, renames: dict[str, str]):
    """A record or unparsed event under its remapped key, or itself."""
    if item.key not in renames:
        return item
    source_id = renames[item.key].removeprefix(f"{item.source}:")
    return replace(item, source_id=source_id, also_seen=list(item.also_seen))


class Evidence(NamedTuple):
    """What one record says about which flight it is, read before any folding.

    A survivor absorbs fields from what it collapses, a cancellation above all,
    so matching later records against the survivor itself would judge them on
    evidence its own source never gave.
    """

    key: str
    source: str
    cancelled: bool
    marks: tuple

    @classmethod
    def of(cls, flight: FlightRecord) -> Evidence:
        return cls(flight.key, flight.source, flight.cancelled, resync.flight_marks(flight))

    @classmethod
    def of_row(cls, row: dict) -> Evidence:
        return cls(row_key(row), row.get("source", ""), False, resync.row_marks(row))


def _one_flight(a: Evidence, b: Evidence) -> bool:
    """Whether two records sharing an identity really are the same flight.

    **Two sources**: route and date settle it, even when they disagree about
    cancellation. One reading is simply stale, and the cancellation stands, or
    else which source sits first in the config would decide whether a called-off
    flight counts. Sources are the discriminator rather than the flight number,
    because two sources legitimately label one flight differently: on a
    codeshare, TripIt may say ``IB3643`` where a Flighty export says ``BA458``.

    **One source**: only on positive evidence, ``resync.same_flight``. A route
    can be flown twice in a day, and folding the second flight into the first
    loses its figure. A disagreement about cancellation tightens that to a shared
    number, whatever the times say: a flight called off and rebooked the same day
    on the same route is two flights, one of them actually flown, and folding
    them would put the cancellation on the one that flew and zero it out for good.
    """
    if a.source != b.source:
        return True
    if a.cancelled != b.cancelled:
        return resync.same_numbers(a.marks, b.marks)
    return resync.same_flight(a.marks, b.marks)


def _collapse(
    flights: dict, members: dict[str, list[Evidence]] | None = None
) -> tuple[dict, list[tuple[FlightRecord, FlightRecord]], list[tuple[FlightRecord, FlightRecord]]]:
    """Fold records that are the same flight into one, keeping the first.

    Two sources reporting the same flight is the ordinary case; one source
    reporting it twice happens too, when an export lists a codeshare under both
    the marketing and the operating number. Either way it is one flight, one
    emissions figure and one row.

    A record joins a survivor only if it is one flight with *every* record
    already folded into it (``_one_flight``), not just the survivor. Otherwise a
    second source could carry one source's two flights into a single row: TripIt
    knows the morning LHR-EDI, Flighty the morning and the evening one, and the
    evening one would join TripIt's because TripIt is a different source.

    The winner takes anything the loser knew and it didn't, and records the
    loser's key so the two can still be joined back together. First wins, so the
    order sources appear in the config decides — deterministic, and the earlier
    source stays the one that owns its rows.

    Returns the surviving records, the pairs collapsed, and the pairs of one
    source's records kept apart for want of evidence that they are one flight,
    so the run can say so out loud rather than quietly dropping a flight someone
    can see in their file or quietly counting one twice.

    ``members``, when given, is filled with each survivor's records as
    :class:`Evidence`, so ``reconcile`` can match the stored side on what each
    source said rather than on the survivor's merged fields.
    """
    by_identity: dict[tuple, list[FlightRecord]] = {}
    members = {} if members is None else members
    records = {key: flight for key, flight in flights.items()}
    survivors: dict = {}
    collapsed: list[tuple[FlightRecord, FlightRecord]] = []
    apart: list[tuple[FlightRecord, FlightRecord]] = []

    for key, flight in flights.items():
        identity = flight.identity
        evidence = Evidence.of(flight)
        # A record that counts is tried before one that doesn't, so a
        # cancellation seen first can't stop the flight that replaced it from
        # matching whatever comes next. Stable, so otherwise first wins.
        candidates = sorted(by_identity.get(identity, []), key=lambda w: w.cancelled)
        winner = next(
            (w for w in candidates if all(_one_flight(m, evidence) for m in members[w.key])),
            None,
        )
        if winner is None:
            if identity:
                apart += [
                    (records[m.key], flight)
                    for w in candidates
                    for m in members[w.key]
                    # Only the members that themselves block the fold. One that
                    # agrees with this record was kept from it by another.
                    if m.source == flight.source
                    and not (m.cancelled or flight.cancelled)
                    and not _one_flight(m, evidence)
                ]
                by_identity.setdefault(identity, []).append(flight)
            members[key] = [evidence]
            survivors[key] = flight
            continue

        members[winner.key].append(evidence)
        collapsed.append((winner, flight))
        # With the loser's own aliases: an edited Flighty record carries the
        # old ID that joins the older export, and nothing else does.
        for alias in (flight.key, *flight.also_seen):
            if alias != winner.key and alias not in winner.also_seen:
                winner.also_seen.append(alias)
        icao_codes = [
            (entry.pricing_carrier_code.upper(), entry.carrier_icao_code)
            for entry in (winner, flight)
        ]
        for field in (
            "arrival_time",
            "cabin_class",
            "aircraft_type",
            "flight_reason",
            # Whichever record knows who really operates the flight, the survivor
            # has to end up holding it: TIM prices only the operating flight, and
            # a codeshare asked about as booked silently falls to a route average.
            "operating_carrier_code",
            "operating_flight_number",
        ):
            if getattr(winner, field) is None and getattr(flight, field) is not None:
                setattr(winner, field, getattr(flight, field))
        # After the loop, which may have changed who operates the flight. An ICAO
        # code stated for another airline is not this one's.
        winner.carrier_icao_code = next(
            (
                icao
                for carrier, icao in icao_codes
                if icao and carrier == winner.pricing_carrier_code.upper()
            ),
            None,
        )
        # Only reached when the two agree they are one flight, so a stated
        # cancellation from either is about this flight and has to survive.
        winner.cancelled = winner.cancelled or flight.cancelled

    return survivors, collapsed, apart


def _through_conflicts(flights: dict, rows: dict) -> list[tuple[str, list[FlightRecord], tuple]]:
    """Legs of a multi-leg flight number that also exist as one through entry.

    ``BA16`` on a given day is SYD-SIN and SIN-LHR: two legs, two cabins, two
    rows. A source that instead reports the published route SYD-LHR describes the
    same journey as a single flight, and nothing matches it to the legs — so the
    file would carry both and count the journey nearly twice.

    Report it and change nothing. Which representation is right is genuinely
    ambiguous, and the legs carry two different cabins that one through row
    cannot express, so a wrong automatic answer is worse than a visible one.
    """
    by_number: dict[tuple, list[FlightRecord]] = {}
    for flight in flights.values():
        if flight.identity:
            by_number.setdefault(
                (flight.flight_date.isoformat(), flight.carrier_code, flight.flight_number), []
            ).append(flight)

    conflicts = []
    for (day, carrier, number), entries in by_number.items():
        if len(entries) < 2:
            continue
        # From `identity`, which upper-cases. Comparing raw codes against rows
        # that were normalized means a lower-case feed never trips the warning.
        origins = {e.identity[1] for e in entries}
        destinations = {e.identity[2] for e in entries}
        # The endpoints of a chain a->b->c: the only origin that is nobody's
        # destination, and the only destination that is nobody's origin.
        starts = origins - destinations
        ends = destinations - origins
        if len(starts) != 1 or len(ends) != 1:
            continue

        through = (day, next(iter(starts)), next(iter(ends)))
        if through not in rows and not any(f.identity == through for f in flights.values()):
            continue

        # Report the chain itself, not the through entry sitting alongside it,
        # and in the order it is flown.
        legs = [e for e in entries if e.identity != through]
        if len(legs) < 2:
            # Only the through route itself: a number flown twice on one route
            # in a day, which has no legs to clash with.
            continue
        ordered, at = [], through[1]
        by_origin = {leg.identity[1]: leg for leg in legs}
        while at in by_origin:
            ordered.append(by_origin.pop(at))
            at = ordered[-1].identity[2]
        conflicts.append((f"{carrier}{number} on {day}", ordered or legs, through))
    return conflicts


class Reconciliation:
    """What a sync intends to do, worked out before anything is written."""

    def __init__(self):
        self.new_flights: list[FlightRecord] = []
        self.new_unparsed: list[UnparsedEvent] = []
        self.updates: list[tuple[dict, FlightRecord, list[str]]] = []  # row, flight, changed
        self.duplicates: list[tuple[dict, FlightRecord, list[str]]] = []  # row, flight, filled
        # A stored row, another source's unparsed reading of the same flight,
        # and whether linking it changes the row's ``also_seen_as``.
        self.unparsed_links: list[tuple[dict, UnparsedEvent, bool]] = []
        # A stored row with no ICAO airline code, and the one an unparsed event
        # of the same flight states for its airline.
        self.icao_fills: list[tuple[dict, str]] = []
        self.collapsed: list[tuple[FlightRecord, FlightRecord]] = []  # kept, folded in
        # One source's two records on one route and day, kept as two flights
        # because nothing says they are one. Only pairs this run adds a row for.
        self.kept_apart: list[tuple[FlightRecord, FlightRecord]] = []
        # A stored row and a key in its ``also_seen_as`` that its own source now
        # says is another flight: a link an older sync made by folding a route
        # flown twice in a day. Dropped, and the flight gets a row of its own.
        self.unlinks: list[tuple[dict, str]] = []
        self.conflicts: list[tuple[str, list[FlightRecord], tuple]] = []
        # A record filed by its numbered key against a stored row that departs
        # at another time, because a shared departure left the numbering
        # ambiguous (``_remap_ordinals``).
        self.key_clashes: list[tuple[FlightRecord, dict]] = []
        # A record given a stored row's key on departure order alone, against
        # the source's own numbering (``_remap_ordinals``).
        self.order_guesses: list[tuple[FlightRecord, dict]] = []
        # A new flight beside a stored row on its date and route, where a
        # missing time means it may be that stored flight again
        # (``_remap_ordinals``).
        self.untimed_repeats: list[tuple[FlightRecord, dict]] = []
        # A new flight, and another source's flight on the same route a day
        # either side: (new, the other's label, the other's source).
        self.near_misses: list[tuple[FlightRecord, str, str]] = []
        self.cancellations: list[dict] = []
        # Departed rows their own source now says were called off, by key.
        self.stated_cancellations: list[dict] = []
        # Departed rows stored as cancelled whose own source now states the
        # flight was not. Reported only: a sync never un-cancels a departed row.
        self.stated_flown: list[dict] = []
        self.restorations: list[dict] = []
        # Departed unparsed rows whose own record now parses, priced this run.
        self.upgrades: list[dict] = []

    @property
    def repriceable(self) -> list[FlightRecord]:
        # Duplicates are absent on purpose: the row already has its figure from
        # whichever source owns it, and asking again would spend an API call to
        # learn nothing.
        return self.new_flights + [flight for _, flight, _ in self.updates]

    def __bool__(self) -> bool:
        return bool(
            self.new_flights
            or self.new_unparsed
            or self.updates
            # A duplicate that filled nothing in is a link already recorded on a
            # previous run. Counting it would make every sync look like it had
            # something to do.
            or any(fields for _, _, fields in self.duplicates)
            or any(new for _, _, new in self.unparsed_links)
            or self.icao_fills
            or self.unlinks
            or self.cancellations
            or self.stated_cancellations
        )


def reconcile(existing_rows, flights, unparsed, now, vouched=frozenset()) -> Reconciliation:
    """Work out what changes against what is already stored.

    Three outcomes per stored row: unknown to us (new), already departed
    (frozen, never touched), or still upcoming (open, and contrail's to correct).

    ``vouched`` names the importers that were really read this run, whatever
    they found (``collect``).
    """
    plan = Reconciliation()
    by_key = {row_key(row): row for row in existing_rows}
    # First, so every key below is the one the record will be stored under.
    remap = _remap_ordinals(existing_rows, [*_dedup(flights).values(), *_dedup(unparsed).values()])
    renames, plan.key_clashes, plan.order_guesses, plan.untimed_repeats = remap
    flights = [_rekeyed(flight, renames) for flight in flights]
    unparsed = [_rekeyed(event, renames) for event in unparsed]
    deduped = _dedup(flights)
    # Read before collapsing, which folds a stated cancellation from either
    # record into the survivor. What counts here is a record speaking for its
    # own key: only that can say anything about a departed row.
    # With the same source's keys a record carries from its importer, which only
    # an edited Flighty row does: the old ID it replaced and verified as the
    # same flight. The rows of that ID are no longer read, so the edit is the
    # only reading left to state the cancellation (atdr/contrail#132).
    calls_off = {
        alias
        for key, flight in deduped.items()
        if flight.cancelled
        for alias in (key, *flight.also_seen)
        if _source_of(alias) == flight.source
    }
    # The mirror image, from a source that states cancellation either way: keys
    # whose own record says the flight was not cancelled. A stated cancellation
    # under the same key wins, whichever record it came from.
    says_flew = {
        alias
        for key, flight in deduped.items()
        if _states_flew(flight)
        for alias in (key, *flight.also_seen)
        if _source_of(alias) == flight.source
    } - calls_off
    # Two kinds of row are excluded from claiming an identity.
    #
    # A cancelled one: if one source called a flight off and another says it
    # flew, the second is describing something that happened and deserves a row
    # of its own rather than being filed against a row that counts for nothing.
    #
    # And an unparsed one, which keeps whatever route it could recover — so it
    # has an identity, and would absorb the properly parsed reading of the same
    # flight that another source later supplies. That reading is never priced
    # (duplicates aren't), so the flight would sit at 0 kg until someone noticed.
    # The other direction is safe, and ``_place_unparsed`` handles it.
    #
    # A row its own record calls off this run is as good as cancelled already,
    # whether or not it has departed, so it claims nothing either. Otherwise a
    # same day rebooking on the same route is filed against the flight that
    # never flew, and the one actually taken has no row of its own.
    #
    # Several rows may share an identity, a route one source reports flown twice
    # in a day, so each identity holds a list and ``_stored_owner`` chooses.
    by_identity: dict[tuple, list[dict]] = {}
    for row in existing_rows:
        if (
            (identity := resync.identity(row))
            and not resync.is_cancelled(row)
            and row.get("emissions_source") != "unparsed"
            and row_key(row) not in calls_off
        ):
            by_identity.setdefault(identity, []).append(row)

    members: dict[str, list[Evidence]] = {}
    feed_flights, plan.collapsed, apart = _collapse(deduped, members)
    feed_evidence = {e.key: e for group in members.values() for e in group}
    plan.conflicts = _through_conflicts(feed_flights, by_identity)
    # A key that parsed is a key that parsed: never also queue it as unparsed,
    # or it would be written twice under one dedup key and the priced flight
    # discarded. Two UID-less events can hash alike while only one parses.
    feed_unparsed = {
        key: event for key, event in _dedup(unparsed).items() if key not in feed_flights
    }
    # Folded keys count as reported. Collapsing removes a record from
    # ``feed_flights``, but the source did return it, so a row it owns has not
    # gone anywhere and must never be read as cancelled.
    feed_keys = (
        set(feed_flights)
        | set(feed_unparsed)
        | {key for flight in feed_flights.values() for key in flight.also_seen}
    )

    # Only an importer that returned something this run, or vouched that its
    # nothing is real, may have its rows cancelled. Otherwise one silently
    # empty source — a path matching no export, a source removed from the
    # config — would cancel all of its flights while other sources kept the
    # global guard happy. Vouching is what lets cancelling the last upcoming
    # flight in a feed be recorded at all; ``_sync`` caps how much it may cancel.
    contributing = {item.source for item in list(flights) + list(unparsed)} | set(vouched)

    # What each stored row is already this run's answer for, so two survivors
    # can never both be filed against one row. A row matched by key counts from
    # the start, whichever order the feed lists things in.
    claimed: dict[str, list[Evidence]] = {}
    by_key_match: dict[str, dict] = {}
    for key, flight in feed_flights.items():
        # Every key this record answers to, not just its own: collapsing folded
        # other records into it, and the stored row may be owned by one of those.
        # Missing that would treat an upcoming flight as somebody else's row —
        # never corrected from the feed again, and never re-priced, which is the
        # whole reason open rows are re-asked about.
        if row := next((by_key[k] for k in (key, *flight.also_seen) if k in by_key), None):
            by_key_match[key] = row
            claimed.setdefault(row_key(row), []).extend(members[key])
    pending: dict[str, dict] = {}

    for key, flight in feed_flights.items():
        row = by_key_match.get(key)
        if row is None:
            # Unknown by key, but the flight itself may already be in the file
            # under whichever source found it first. That source keeps the row;
            # this one fills in blanks and leaves its key behind to be joined on.
            owner = (
                _stored_owner(
                    by_identity.get(flight.identity, []),
                    flight,
                    members[key],
                    feed_evidence,
                    claimed,
                    plan.unlinks,
                )
                if flight.identity and not flight.cancelled
                else None
            )
            if owner is not None:
                claimed.setdefault(row_key(owner), []).extend(members[key])
                # On top of anything this run already filled in on the row.
                merged, filled = resync.backfill(pending.get(row_key(owner), owner), flight)
                pending[row_key(owner)] = merged
                plan.duplicates.append((merged, flight, filled))
            else:
                plan.new_flights.append(flight)
        elif resync.is_open(row, now):
            changed = resync.differences(row, flight)
            plan.updates.append((row, flight, changed))
            if resync.restored(row) and not flight.cancelled:
                plan.restorations.append(row)
        elif resync.upgradable(row) and not (
            flight.identity
            and _stored_owner(
                by_identity.get(flight.identity, []),
                flight,
                members[key],
                feed_evidence,
                claimed,
                [],
            )
        ):
            # Departed, but it never had a figure to freeze: the source could
            # not be parsed when the row was written, and now can. Priced once,
            # a route average for a departed flight, and frozen from then on.
            # Not when another row already counts the flight, as one source's
            # priced row beside another's placeholder may: that would be a
            # second figure for one flight, so the placeholder stays as it is.
            plan.updates.append((row, flight, resync.differences(row, flight)))
            plan.upgrades.append(row)
        else:
            # Departed, so the route, the date and the figures are settled. A
            # blank is not: adding a Flighty export to a log built from TripIt is
            # exactly how years of past rows learn which cabin they were flown
            # in, and refusing that would refuse the point of the export.
            merged, filled = resync.backfill(pending.get(row_key(row), row), flight)
            if filled:
                pending[row_key(row)] = merged
                plan.duplicates.append((merged, flight, filled))
            # Nor is a cancellation the row's own source states under the row's
            # own key. See ``resync.called_off``.
            if resync.called_off(row, calls_off):
                plan.stated_cancellations.append(row)

    # Checked for every stored row rather than where a surviving record matched
    # it: another source's record of the same flight may survive the collapse
    # and be filed against that source's own row, leaving this one unvisited.
    plan.stated_flown = [
        row
        for row in existing_rows
        if not resync.is_open(row, now) and resync.stated_flown(row, says_flew)
    ]

    _place_unparsed(plan, feed_unparsed, by_key, existing_rows)

    # A row another source still reports is not a row that vanished, even if the
    # source that owns it went quiet. Cancelling it would drop a flight from the
    # total that contrail has just been told is happening.
    still_reported = (
        feed_keys
        | {row_key(row) for row, _, _ in plan.duplicates}
        | {row_key(row) for row, _, _ in plan.unparsed_links}
    )

    for key, row in by_key.items():
        if key in still_reported or resync.is_cancelled(row):
            continue
        if row.get("source") not in contributing:
            continue  # that source told us nothing this run, so absence proves nothing
        if resync.can_cancel(row, now):
            plan.cancellations.append(row)

    # Only a pair this run adds a row for. Both may already be in the file, one
    # of them through another source's alias, and repeating the warning on
    # every sync would bury it.
    added = {flight.key for flight in plan.new_flights}
    survivor_of = {e.key: survivor for survivor, group in members.items() for e in group}
    plan.kept_apart = [
        (a, b) for a, b in apart if survivor_of[a.key] in added or survivor_of[b.key] in added
    ]
    plan.near_misses = _near_misses(plan.new_flights, feed_flights, by_identity)
    return plan


def _stored_owner(
    rows: list[dict],
    flight: FlightRecord,
    evidence: list[Evidence],
    feed: dict[str, Evidence],
    claimed: dict[str, list[Evidence]],
    unlinks: list[tuple[dict, str]],
) -> dict | None:
    """Which stored row on a flight's route and day, if any, is this flight.

    Across sources one identity is one flight, so a row qualifies unless one of
    its sources has said otherwise. Its rivals are everything that already
    speaks for it: the row's own reading, this run's record for each key it
    lists in ``also_seen_as``, and whatever this run has already filed against
    it. A row qualifies when every rival of the same source as one of this
    flight's records is one flight with it (``_one_flight``), each compared on
    what that source itself said (``evidence``), never on the survivor's merged
    fields. A listed key with no record this run says nothing, so a record that
    was re-keyed can still find its row.

    A row already linked to one of the flight's keys is preferred. If its own
    source contradicts the link, the link came from an older sync that folded a
    route flown twice in a day; it is queued in ``unlinks`` and the flight is
    placed as if it were not there.
    """

    def qualifies(row: dict, ignore: set[str]) -> bool:
        rivals = [
            Evidence.of_row(row),
            *(feed[k] for k in resync.links(row) if k in feed and k not in ignore),
            *claimed.get(row_key(row), []),
        ]
        return all(_one_flight(r, e) for r in rivals for e in evidence)

    keys = {e.key for e in evidence}
    linked = [r for r in rows if keys & set(resync.links(r))]
    for row in linked:
        if qualifies(row, keys):
            return row
        unlinks += [(row, k) for k in sorted(keys & set(resync.links(row)))]
    return next((r for r in rows if r not in linked and qualifies(r, keys)), None)


def _unlinked(row: dict, keys) -> dict:
    """A row without some of its ``also_seen_as`` links, and nothing else changed."""
    kept = [link for link in resync.links(row) if link not in set(keys)]
    return {**row, "also_seen_as": " ".join(kept)}


def _event_identity(event: UnparsedEvent) -> tuple[str, str, str] | None:
    """An unparsed event's identity, from whatever it recovered."""
    partial = event.partial
    flight_date = partial.get("flight_date")
    return resync.identity(
        {
            "flight_date": flight_date.isoformat() if flight_date else "",
            "origin": partial.get("origin") or "",
            "destination": partial.get("destination") or "",
        }
    )


def _source_of(key: str) -> str:
    return key.split(":", 1)[0]


def _place_unparsed(plan: Reconciliation, feed_unparsed: dict, by_key: dict, rows) -> None:
    """Queue each unparsed event as a new row, or link it to the flight it repeats.

    A parsed record that misses by key falls back to its identity; this is the
    same fallback for an unparsed one. Without it, a second source that also
    fails on a flight, a letter-suffixed charter number say, writes that flight
    again, and so does one that fails on a flight the first source parsed.

    Any row may absorb an unparsed event, parsed or not: the event carries no
    figure, so nothing is lost, and the row keeps whatever it had. The reverse
    is what ``reconcile`` keeps unparsed rows out of ``by_identity`` for, and
    that still holds. Flights and events this run is about to write count too,
    so two sources read together for the first time write one row between them.

    A key some row already lists in ``also_seen_as`` is that row's, whatever the
    event recovered this time. Otherwise matching is by identity, and a row is
    matched as this run leaves it: an open row the feed has rerouted is found on
    its new route, and one the feed now calls cancelled claims nothing, nor does
    a departed one its own source calls off.

    Only a source not already on the flight. Two of one source's entries on one
    route and day are one flight only on positive evidence, a shared departure
    or flight number (``resync.same_flight``), and an unparsed event carries
    neither: it has no time, and its number is what failed to parse. So an event
    never joins a row its own source owns or has already been linked to, by an
    earlier run or this one.
    """
    aliases = {link: row for row in rows for link in resync.links(row)}
    updated = {row_key(row): flight for row, flight, _ in plan.updates}
    # Departed rows this run cancels on their own source's word. Like a row the
    # feed cancels while open, they claim nothing by identity, though a key one
    # of them already lists stays with it.
    called_off = {row_key(row) for row in plan.stated_cancellations}

    # The sources each owner already speaks for, keyed by the owner's key.
    sources: dict[str, set[str]] = {}

    def speak_for(owner_key: str, keys) -> None:
        sources.setdefault(owner_key, {_source_of(owner_key)}).update(map(_source_of, keys))

    stored: dict[tuple, list[dict]] = {}
    for row in rows:
        key = row_key(row)
        speak_for(key, resync.links(row))
        if flight := updated.get(key):
            speak_for(key, [flight.key, *flight.also_seen])
            identity = None if flight.cancelled else flight.identity
        else:
            cancelled = resync.is_cancelled(row) or key in called_off
            identity = None if cancelled else resync.identity(row)
        if identity:
            stored.setdefault(identity, []).append(row)
    for row, flight, _ in plan.duplicates:
        speak_for(row_key(row), [flight.key, *flight.also_seen])

    pending: dict[tuple, list[FlightRecord | UnparsedEvent]] = {}
    for flight in plan.new_flights:
        speak_for(flight.key, flight.also_seen)
        if flight.identity and not flight.cancelled:
            pending.setdefault(flight.identity, []).append(flight)

    def name_airline(owner: FlightRecord | UnparsedEvent, event: UnparsedEvent) -> None:
        """Give an entry not yet written the ICAO code an event has for its airline."""
        carrier = event.partial.get("carrier_code")
        icao = event.partial.get("carrier_icao_code")
        if isinstance(owner, UnparsedEvent):
            if icao and owner.partial.get("carrier_code") == carrier:
                owner.partial.setdefault("carrier_icao_code", icao)
        elif owner.pricing_carrier_code == carrier:
            owner.carrier_icao_code = owner.carrier_icao_code or icao

    def fill_icao(row: dict, event: UnparsedEvent) -> None:
        # An open row takes its airline, and so its code, from this run's record.
        if flight := updated.get(row_key(row)):
            name_airline(flight, event)
            return
        icao = resync.icao_for(
            row, event.partial.get("carrier_code"), event.partial.get("carrier_icao_code")
        )
        if icao and not (row.get("carrier_icao_code") or "").strip():
            plan.icao_fills.append((row, icao))

    def link(row: dict, event: UnparsedEvent) -> None:
        fill_icao(row, event)
        speak_for(row_key(row), [event.key])
        plan.unparsed_links.append((row, event, event.key not in resync.links(row)))

    for key, event in feed_unparsed.items():
        if key in by_key:
            fill_icao(by_key[key], event)
            continue
        if key in aliases:
            link(aliases[key], event)
            continue
        identity = _event_identity(event)
        if identity is None:
            plan.new_unparsed.append(event)
            continue
        if row := next(
            (r for r in stored.get(identity, []) if event.source not in sources[row_key(r)]),
            None,
        ):
            link(row, event)
        elif owner := next(
            (o for o in pending.get(identity, []) if event.source not in sources[o.key]), None
        ):
            speak_for(owner.key, [key])
            owner.also_seen.append(key)
            name_airline(owner, event)
        else:
            plan.new_unparsed.append(event)
            speak_for(key, [])
            pending.setdefault(identity, []).append(event)


def _near_misses(
    new_flights, feed_flights: dict, rows: dict
) -> list[tuple[FlightRecord, str, str]]:
    """New flights one day off another source's flight on the same route.

    Identity is route and date, so a flight one source dates a day wrong never
    matches the other source's reading of it: both are kept and it is counted
    twice. A departure just after midnight entered under the day before is the
    usual way to get there, and a hand-typed log is where it happens.

    Report it and change nothing. A route flown on two consecutive days is
    ordinary, so this cannot decide. Pairs from one source are skipped
    outright: a source that lists two days is describing two flights, and a
    commuter's daily shuttle would otherwise warn on every run.

    Only new flights are checked, so a pair is reported on the run that would
    add it, which is the run ``--dry-run`` is there to preview, and not on
    every sync after.
    """
    others: dict[tuple, list[tuple[str, str]]] = {}
    for identity, stored in rows.items():
        for row in stored:
            others.setdefault(identity, []).append((_row_label(row), row.get("source", "")))
    for flight in feed_flights.values():
        if flight.identity and not flight.cancelled:
            others.setdefault(flight.identity, []).append((_label(flight), flight.source))

    found, reported = [], set()
    for flight in new_flights:
        if flight.cancelled:
            continue  # never counted, so it can't be half of a double count
        day = flight.flight_date
        for offset in (-1, 1):
            identity = ((day + timedelta(days=offset)).isoformat(), *flight.identity[1:])
            for label, source in others.get(identity, []):
                pair = frozenset((_label(flight), label))
                if source != flight.source and pair not in reported:
                    reported.add(pair)
                    found.append((flight, label, source))
    return found


def _row_label(row: dict) -> str:
    return (
        f"{row.get('carrier_code', '')}{row.get('flight_number', '')} "
        f"{row.get('origin', '')}->{row.get('destination', '')} on {row.get('flight_date', '')} "
        f"[{row.get('source', '')}]"
    )


def _user_entered(source: str) -> bool:
    return getattr(IMPORTERS.get(source), "user_entered", False)


def _flight_row(flight: FlightRecord, result, now_iso: str) -> dict:
    row = {
        "sync_timestamp": now_iso,
        "source": flight.source,
        "source_id": flight.source_id,
        "also_seen_as": " ".join(sorted(set(flight.also_seen))),
        "flight_date": flight.flight_date.isoformat(),
        "carrier_code": flight.carrier_code,
        "flight_number": flight.flight_number,
        "operating_carrier_code": flight.operating_carrier_code or "",
        "operating_flight_number": flight.operating_flight_number or "",
        "carrier_icao_code": flight.carrier_icao_code or "",
        "origin": flight.origin,
        "destination": flight.destination,
        "departure_time": flight.departure_time.isoformat() if flight.departure_time else "",
        "arrival_time": flight.arrival_time.isoformat() if flight.arrival_time else "",
        "status": STATUS_CANCELLED if flight.cancelled else "",
        "cabin_class_known": flight.cabin_class or "",
        "aircraft_type": flight.aircraft_type or "",
        "flight_reason": flight.flight_reason or "",
        "emissions_source": result.method if result else "no_data",
        "model_version": (result.model_version if result else "") or "",
        "emissions_data_source": (result.data_source if result else "") or "",
        "contrails_impact": (result.contrails_impact if result else "") or "",
        "distance_km": str(result.distance_km) if result and result.distance_km else "",
        "aircraft_match": (result.aircraft_match if result else "") or "",
        "emissions_kg_first": _grams_to_kg(result.grams_first if result else None),
        "emissions_kg_business": _grams_to_kg(result.grams_business if result else None),
        "emissions_kg_premium_economy": _grams_to_kg(
            result.grams_premium_economy if result else None
        ),
        "emissions_kg_economy": _grams_to_kg(result.grams_economy if result else None),
        "raw_summary": flight.raw.get("summary", ""),
    }
    row["emissions_kg_actual"] = actual_kg(row)
    return row


def _merge_row(row: dict, flight: FlightRecord, result, now_iso: str, changed: bool) -> dict:
    """Fold a fresh reading of an upcoming flight into the row already stored.

    Two things survive regardless of what the feed says. The back-fill fields
    (cabin, aircraft, reason) are only ever filled in, never replaced: a stored
    value may be a hand edit or a source fact, and either way it is the only
    copy. And a worse emissions figure is refused on an unchanged flight, so a
    transient TIM miss can't downgrade a good number. If the flight's details
    changed, it is a different flight and whatever comes back is the truth.

    Arrival is neither, and `resync.corrections` is what makes it neither: the
    feed corrects it like any other scheduling fact, but a feed that states none
    leaves the stored one alone. Filling it in here as well as correcting it
    would pin it to the first value seen — `differences` would report the same
    disagreement on every sync forever, and each of those runs would count as a
    changed flight, which is exactly what lets a worse figure replace a better.
    """
    fresh = _flight_row(flight, result, now_iso)
    merged = {**row, **resync.corrections(fresh)}
    # Cancellation is the source's to state, and its absence from a feed is the
    # only other way a row gets marked. Present and not called off means open.
    merged["status"] = STATUS_CANCELLED if flight.cancelled else ""
    # Its own key as well as the folded ones: when the stored row is owned by a
    # record that got folded in, the winner's key is the only new information,
    # and `linked` drops whichever of them is the row's own.
    merged["also_seen_as"] = resync.linked(row, [flight.key, *flight.also_seen])["also_seen_as"]
    for field in resync.BACKFILL_FIELDS:
        merged[field] = row.get(field) or fresh[field]
    # The ICAO code follows the airline. What the source states wins, since two
    # airlines can share the IATA code. A source that states none leaves the
    # stored one alone, unless the airline it belonged to is no longer this one.
    # `differences` never reports it: it prices nothing, so filling it in must
    # not let a worse figure replace a better one.
    same_airline = resync.row_carrier(row) == resync.row_carrier(merged)
    merged["carrier_icao_code"] = fresh["carrier_icao_code"] or (
        (row.get("carrier_icao_code") or "") if same_airline else ""
    )
    # Keep the source text in step with the details, or a rerouted row reads
    # MAD while its raw_summary still says PFO — and that column is the first
    # thing anyone checks when a row looks wrong.
    merged["raw_summary"] = fresh["raw_summary"]

    method = fresh["emissions_source"]
    # An answer carrying no figures at all never overwrites one that has them.
    # TIM returns nothing for a flight it cannot price, and the README tells
    # people to fill exactly those rows in by hand — blanking that is pure loss,
    # not a correction, even when the flight itself changed.
    priced = any(
        fresh[field]
        for field in (
            "emissions_kg_first",
            "emissions_kg_business",
            "emissions_kg_premium_economy",
            "emissions_kg_economy",
        )
    )
    has_figures = any(
        row.get(field)
        for field in (
            "emissions_kg_first",
            "emissions_kg_business",
            "emissions_kg_premium_economy",
            "emissions_kg_economy",
        )
    )
    if (priced or not has_figures) and (
        changed or resync.is_better(method, row.get("emissions_source", ""))
    ):
        for field in (
            "emissions_source",
            "model_version",
            "emissions_data_source",
            "contrails_impact",
            "distance_km",
            "aircraft_match",
            "emissions_kg_first",
            "emissions_kg_business",
            "emissions_kg_premium_economy",
            "emissions_kg_economy",
        ):
            merged[field] = fresh[field]
    merged["emissions_kg_actual"] = actual_kg(merged)

    # The timestamp marks a real change, not merely that a sync looked at the
    # row. Bumping it every run would rewrite the file daily for nothing.
    if merged != {**row, "emissions_kg_actual": merged["emissions_kg_actual"]}:
        merged["sync_timestamp"] = now_iso
    return merged


def _unparsed_row(event: UnparsedEvent, now_iso: str) -> dict:
    partial = event.partial
    flight_date = partial.get("flight_date")
    return {
        "sync_timestamp": now_iso,
        "source": event.source,
        "source_id": event.source_id,
        "also_seen_as": " ".join(sorted(set(event.also_seen))),
        "flight_date": flight_date.isoformat() if flight_date else "",
        "carrier_code": partial.get("carrier_code") or "",
        "flight_number": partial.get("flight_number") or "",
        "operating_carrier_code": "",
        "operating_flight_number": "",
        "carrier_icao_code": partial.get("carrier_icao_code") or "",
        "origin": partial.get("origin") or "",
        "destination": partial.get("destination") or "",
        "departure_time": "",
        "arrival_time": "",
        "status": "",
        "cabin_class_known": "",
        "aircraft_type": "",
        "flight_reason": "",
        "emissions_source": "unparsed",
        "model_version": "",
        "emissions_data_source": "",
        "contrails_impact": "",
        "distance_km": "",
        "aircraft_match": "",
        "emissions_kg_first": "",
        "emissions_kg_business": "",
        "emissions_kg_premium_economy": "",
        "emissions_kg_economy": "",
        "emissions_kg_actual": "",
        "raw_summary": event.raw_text,
    }


def _label(flight: FlightRecord) -> str:
    """How a source labels a flight. The source is part of it: two sources
    usually agree on the number, so without it a collapse reads as a no-op."""
    return (
        f"{flight.carrier_code}{flight.flight_number} "
        f"{flight.origin}->{flight.destination} on {flight.flight_date} [{flight.source}]"
    )


def _describe(plan: Reconciliation) -> None:
    filled = [d for d in plan.duplicates if d[2]]

    if plan.collapsed and (plan.new_flights or filled):
        # Only when the collapse bears on something the run is actually doing,
        # and then a summary rather than a line each. Sources overlapping is the
        # steady state, not news: every flight in a directory of exports
        # collapses on every run, and repeating that daily would bury whatever
        # did change. `--dry-run` prints the detail.
        print(
            f"{len(plan.collapsed)} record(s) matched a flight another source had already "
            "reported; kept one row each."
        )
    for a, b in plan.kept_apart:
        marks_a, marks_b = resync.flight_marks(a), resync.flight_marks(b)
        if marks_a[0] is not None and marks_b[0] is not None:
            reason = (
                "their departure times differ, and when both state a time the time "
                "decides, whatever the flight numbers say"
            )
        else:
            reason = "they share neither a departure time nor a flight number"
        print(
            f"WARNING: {a.source} lists {_label(a)} and {_label(b)}.\n"
            f"  Both are being kept as two flights: {reason}. If they are one flight "
            f"entered twice, remove the duplicate entry in {a.source} itself; deleting "
            "a row from the log does not stick, because the next sync writes it again.",
            file=sys.stderr,
        )
    for flight, row in plan.key_clashes:
        print(
            f"WARNING: {flight.source} lists {_label(flight)} under the key of the stored "
            f"{_row_label(row)}, which departs at another time.\n"
            "  contrail cannot tell which stored row is which, because two entries on that "
            "route and day share a departure time, or flights were added or removed there "
            "while others changed time. So the flight is matched by its number, and one of "
            "them may be counted twice. Check the log for that route and day, and delete a "
            "duplicated row by hand.",
            file=sys.stderr,
        )
    for flight, row in plan.order_guesses:
        print(
            f"WARNING: {flight.source} lists {_label(flight)}, and no stored row departs at "
            f"its time. It is matched to the stored {_row_label(row)} in departure order, "
            "since more than one flight on that route and day changed time.\n"
            "  If that pairs the wrong flights, correct departure_time on the stored rows "
            "so each matches its flight.",
            file=sys.stderr,
        )
    for flight, row in plan.untimed_repeats:
        print(
            f"WARNING: {flight.source} lists {_label(flight)} as a new flight, on the same "
            f"route and day as the stored {_row_label(row)}.\n"
            "  One of them has no departure time, so contrail cannot check which is which. "
            "If an earlier flight was added after the stored one, the stored flight may now "
            "be logged twice and the earlier one not at all. Check the log for that route "
            "and day, and delete a duplicated row by hand.",
            file=sys.stderr,
        )
    for label, legs, through in plan.conflicts:
        print(
            f"WARNING: {label} is reported both as {len(legs)} legs "
            f"({' + '.join(f'{leg.origin}-{leg.destination}' for leg in legs)}) and as one "
            f"through flight {through[1]}-{through[2]}.\n"
            "  Both are being kept, so this journey is counted about twice. contrail can't "
            "tell which is right — the legs may have been flown in different cabins, which a "
            "single row can't express — so delete whichever you don't want.",
            file=sys.stderr,
        )
    for row in plan.stated_flown:
        print(
            f"WARNING: {row['flight_date']} {row['origin']}->{row['destination']} is stored as "
            f"cancelled, but {row.get('source')} now says it was not.\n"
            "  A flight that has departed is never changed by a sync, so the row stays "
            "cancelled and the flight stays out of the total. To count it, clear `status` on "
            "the row, and if its cabin figures are blank, fill `emissions_kg_economy` (or the "
            "cabin flown): a departed flight cannot be priced again, and "
            "`emissions_kg_actual` is re-derived from them. This repeats on every sync "
            "until you do.",
            file=sys.stderr,
        )
    for flight, label, source in plan.near_misses:
        if _user_entered(flight.source) == _user_entered(source):
            advice = "Check which date is right"
        else:
            hand = flight.source if _user_entered(flight.source) else source
            advice = f"{hand} is typed by hand, so check its date first"
        print(
            f"WARNING: {_label(flight)} is one day off {label}.\n"
            "  If they are one flight, it is about to be counted twice, because "
            f"a flight is matched by route and date. {advice} and correct it at the "
            "source. A sync also writes the row, and a departed row is never removed "
            "by a later one, so delete the wrongly dated row from the log as well. "
            "If they are two flights, ignore this.",
            file=sys.stderr,
        )
    if filled:
        print(f"{len(filled)} stored flight(s) gained details from another source:")
        for row, _flight, fields in filled:
            print(f"  {row['carrier_code']}{row['flight_number']}: {', '.join(fields)}")
    new_links = [link for link in plan.unparsed_links if link[2]]
    if new_links:
        print(
            f"{len(new_links)} event(s) that could not be parsed matched a flight already "
            "stored; linked, no new row."
        )
    if plan.icao_fills:
        print(
            f"{len(plan.icao_fills)} stored flight(s) gained an ICAO airline code from an event "
            "that could not be parsed."
        )
    if plan.new_flights or plan.new_unparsed:
        print(
            f"Found {len(plan.new_flights) + len(plan.new_unparsed)} new flight event(s): "
            f"{len(plan.new_flights)} parsed, {len(plan.new_unparsed)} could not be parsed."
        )
    changed = [u for u in plan.updates if u[2]]
    if changed:
        print(f"{len(changed)} upcoming flight(s) changed in the feed:")
        for row, flight, fields in changed:
            print(
                f"  {row['carrier_code']}{row['flight_number']}: "
                f"{', '.join(fields)} — now {flight.flight_date} "
                f"{flight.origin}->{flight.destination}"
            )
    if plan.unlinks:
        print(
            f"{len(plan.unlinks)} link(s) from an earlier sync joined two flights its own "
            "source lists separately; separated, and each flight keeps or gets its own row."
        )
    if plan.upgrades:
        print(
            f"{len(plan.upgrades)} past flight(s) stored unparsed can now be read; "
            "pricing them once."
        )
    if plan.restorations:
        print(f"{len(plan.restorations)} cancelled flight(s) reappeared and were restored.")
    if plan.cancellations:
        print(f"{len(plan.cancellations)} upcoming flight(s) left the feed, marking cancelled:")
        for row in plan.cancellations:
            print(f"  {row['flight_date']}  {row['carrier_code']}{row['flight_number']}")
    if plan.stated_cancellations:
        print(
            f"{len(plan.stated_cancellations)} departed flight(s) were called off by their own "
            "source, marking cancelled:"
        )
        for row in plan.stated_cancellations:
            print(f"  {row['flight_date']}  {row['carrier_code']}{row['flight_number']}")


def _dry_run_report(plan: Reconciliation, csv_path: str) -> int:
    print(f"\nDry run — nothing written to {csv_path}, no emissions API calls made.\n")
    for kept, folded in plan.collapsed:
        print(
            f"  MATCHED   {_label(folded)} is the same flight as {_label(kept)}; "
            f"keeping one row, linked as {folded.key}."
        )
    for flight in plan.new_flights:
        print(
            f"  NEW       {flight.flight_date}  "
            f"{flight.carrier_code}{flight.flight_number:>5}  "
            f"{flight.origin} -> {flight.destination}  [{flight.source}]"
        )
    for event in plan.new_unparsed:
        print(f"  UNPARSED  [{event.source}]  {event.raw_text[:100]}")
    for row, event, _new in plan.unparsed_links:
        print(
            f"  LINKED    [{event.source}]  {event.raw_text[:60]}  "
            f"(already stored as {row.get('source')})"
        )
    for row, flight, fields in plan.duplicates:
        print(
            f"  LINKED    {flight.flight_date}  "
            f"{flight.carrier_code}{flight.flight_number:>5}  "
            f"{flight.origin} -> {flight.destination}  "
            f"(already stored as {row.get('source')}"
            + (f"; fills {', '.join(fields)}" if fields else "")
            + ")"
        )
    for _row, flight, fields in plan.updates:
        label = "CHANGED" if fields else "REPRICE"
        print(
            f"  {label:<9} {flight.flight_date}  "
            f"{flight.carrier_code}{flight.flight_number:>5}  "
            f"{flight.origin} -> {flight.destination}"
            + (f"  ({', '.join(fields)})" if fields else "")
        )
    for row in plan.cancellations:
        print(f"  CANCEL    {row['flight_date']}  {row['carrier_code']}{row['flight_number']}")
    for row in plan.stated_cancellations:
        print(
            f"  CANCEL    {row['flight_date']}  {row['carrier_code']}{row['flight_number']}  "
            f"(called off by {row.get('source')} after departure)"
        )
    for flight, label, _source in plan.near_misses:
        print(f"  DAY OFF?  {_label(flight)} is one day off {label}")
    for a, b in plan.kept_apart:
        print(f"  TWICE?    {_label(a)} and {_label(b)} kept as two flights")
    for flight, row in plan.key_clashes:
        print(f"  CLASH?    {_label(flight)} matched by key to {_row_label(row)}")
    for flight, row in plan.order_guesses:
        print(f"  ORDER?    {_label(flight)} matched in departure order to {_row_label(row)}")
    for flight, row in plan.untimed_repeats:
        print(f"  UNTIMED?  {_label(flight)} added beside {_row_label(row)}, no time to check")
    return 0


# `sync --passport` saved the log but could not build the page. Distinct from
# 1, where the sync itself failed, so a workflow can still commit the log and
# fail the run afterwards.
EXIT_PASSPORT_FAILED = 3

# `check` reached the API with a working key, and the answer was still wrong:
# the probe flight has gone stale, or TIM has changed under the provider.
# Distinct from 1, a rejected key or no answer at all, so a workflow can fail
# on the instance's own problems and only warn about contrail's.
EXIT_CHECK_NOT_YOUR_SETUP = 4


def cmd_sync(args) -> int:
    config = load_config(config_path=args.config, csv_path=args.csv_path)
    status = _sync(args, config)
    # Only after a successful save, so a render can never cost a figure already
    # fetched. Also when nothing changed: departed flags move with the clock.
    if status != 0 or not args.passport:
        return status
    try:
        _write_passport(config, skip_empty=True)
    except (ConfigError, ValueError, OSError) as exc:
        print(f"Passport not built: {exc}", file=sys.stderr)
        return EXIT_PASSPORT_FAILED
    except Exception:
        # A bug, not a bad input, but the log is saved all the same, so this is
        # still 3. Anything else reads as a failed sync, and a workflow stops
        # before its commit: this run's figures would be lost, and TIM will not
        # price a flight again once it has departed. The traceback is for the
        # bug report.
        print("Passport not built: unexpected error", file=sys.stderr)
        traceback.print_exc()
        return EXIT_PASSPORT_FAILED
    return 0


def _sync(args, config: Config) -> int:
    storage = get_storage(config.storage_type)(config.csv_path)
    existing_rows = storage.load()
    # Snapshot before anything mutates a row, so the file is only rewritten when
    # its content genuinely changed. Re-pricing every upcoming flight on every
    # run would otherwise bump sync_timestamp daily and commit in contrail-gh
    # even when not one figure moved.
    snapshot = [dict(row) for row in existing_rows]
    # After the snapshot, so a key or code rewritten here reaches the file.
    existing_rows = migrate_fallback_keys(existing_rows)
    existing_rows, corrected_codes = migrate_carrier_codes(existing_rows)

    flights, unparsed, vouched = collect(config)

    # A feed that yields nothing, and that no source vouched for, is far more
    # likely to be broken than to mean every trip was called off. A dry run
    # cannot cancel anything, and inspecting a feed that legitimately holds no
    # flights is precisely what it is for, so let that through.
    if not flights and not unparsed and not vouched and existing_rows and not args.dry_run:
        print(
            "The feed returned no flights at all, which usually means a broken or "
            "expired feed URL rather than a genuinely empty calendar.\n"
            "Refusing to cancel anything. Nothing was written.",
            file=sys.stderr,
        )
        return 1

    now = _now()
    plan = reconcile(existing_rows, flights, unparsed, now, vouched)

    # A source that vouched but returned nothing may still be a revoked URL
    # serving a valid empty calendar, so it cancels only a little on its own.
    returned = {item.source for item in [*flights, *unparsed]}
    for source in sorted(vouched - returned):
        count = sum(1 for row in plan.cancellations if row.get("source") == source)
        if count <= EMPTY_SOURCE_CANCEL_LIMIT or args.force:
            continue
        print(
            f"{source} was read and holds no flights at all, which would cancel {count} "
            "upcoming flight(s). A revoked or replaced feed URL can look exactly like this.\n"
            + (
                "A real sync would refuse."
                if args.dry_run
                else "Refusing to cancel anything. Nothing was written."
            )
            + " If those flights really were all called off, run the sync again with --force.",
            file=sys.stderr,
        )
        if not args.dry_run:
            return 1

    if not plan:
        print("No new or changed flights found.")
    if corrected_codes:
        print(
            f"{corrected_codes} stored Flighty row(s) that could not be parsed held an ICAO "
            "airline code; corrected to IATA."
        )

    _describe(plan)

    if args.dry_run:
        return _dry_run_report(plan, config.csv_path)

    results = {}
    if plan.repriceable:
        provider_cls = get_provider(config.provider_name)
        provider = provider_cls(config.require_api_key())
        results = provider.compute(plan.repriceable, now=now)
        fallback = sum(1 for r in results.values() if r.method == "typical_route_average")
        if fallback:
            print(f"{fallback} flight(s) had no exact figure; used the route-average fallback.")

        # Keep everything the provider said, not only what the CSV has columns
        # for: TIM will not price a departed flight again, so this is the only
        # chance to record the provenance behind each figure.
        raw_log = get_raw_log(config.raw_log_type)(
            config.raw_path or default_raw_path(config.csv_path), enabled=config.raw_log_enabled
        )
        captured = raw_log.append(
            [
                {"key": key, "method": result.method, "response": result.raw}
                for key, result in results.items()
                if result.raw
            ]
        )
        if captured:
            print(f"  Recorded {captured} provider response(s) in {raw_log.path}.")

    now_iso = datetime.now(UTC).isoformat()
    replacements: dict[str, dict] = {}

    for flight in plan.new_flights:
        replacements[flight.key] = _flight_row(flight, results.get(flight.key), now_iso)
    for event in plan.new_unparsed:
        replacements[event.key] = _unparsed_row(event, now_iso)
    for row, flight, fields in plan.updates:
        merged = _merge_row(row, flight, results.get(flight.key), now_iso, bool(fields))
        if merged.get("cabin_class_known") and fields:
            print(
                f"  Kept cabin_class_known='{merged['cabin_class_known']}' on "
                f"{merged['carrier_code']}{merged['flight_number']} — a stored cabin is never "
                "overwritten, so check it still applies after this change."
            )
        replacements[row_key(row)] = merged
    # Duplicates carry no new figures, only links and fills, so a row that gained
    # neither must not have its timestamp bumped — that would rewrite the file
    # every run for nothing.
    for row, _flight, fields in plan.duplicates:
        replacements[row_key(row)] = {**row, "sync_timestamp": now_iso} if fields else row
    # On top of any update or fill this run already made to the row, which
    # starting again from the stored row would throw away.
    for row, event, new in plan.unparsed_links:
        if new:
            base = replacements.get(row_key(row), row)
            replacements[row_key(row)] = {
                **resync.linked(base, [event.key]),
                "sync_timestamp": now_iso,
            }
    for row, icao in plan.icao_fills:
        base = replacements.get(row_key(row), row)
        replacements[row_key(row)] = {
            **base,
            "carrier_icao_code": base.get("carrier_icao_code") or icao,
            "sync_timestamp": now_iso,
        }
    # On top of any fill, for a departed row its own source called off: the
    # same record can name the cabin and say the flight never went.
    for row in plan.cancellations + plan.stated_cancellations:
        base = replacements.get(row_key(row), row)
        replacements[row_key(row)] = resync.cancel({**base, "sync_timestamp": now_iso})

    # Last, on top of anything else this run did to the row. Only the link goes:
    # whatever the older sync filled in from the other flight cannot be told
    # from the row's own values, so it stays.
    for row, key in plan.unlinks:
        base = replacements.get(row_key(row), row)
        replacements[row_key(row)] = {**_unlinked(base, [key]), "sync_timestamp": now_iso}

    added_rows = [replacements[item.key] for item in plan.new_flights + plan.new_unparsed]
    all_rows = [replacements.get(row_key(row), row) for row in existing_rows]
    all_rows += added_rows

    all_rows = normalize_rows(all_rows)

    # Only write when something actually moved. Re-pricing runs unconditionally,
    # so most days produce an identical file — and an identical file must not
    # become a commit.
    # Compare against the rows exactly as they were read, not a normalized copy:
    # re-deriving emissions_kg_actual from a hand-edited figure is itself a
    # change that has to reach the file.
    if all_rows == snapshot:
        print(f"  CSV is already up to date. Total: {total_kg(all_rows):.1f} kg CO2e.")
        return 0

    storage.save(all_rows)

    print(f"Wrote {config.csv_path}.")
    if added_rows:
        print(f"  +{sum(kg_value(row) for row in added_rows):.1f} kg CO2e from new flights.")
    print(f"  Total across {len(all_rows)} row(s): {total_kg(all_rows):.1f} kg CO2e.")
    if plan.new_unparsed:
        print(
            f"  {len(plan.new_unparsed)} event(s) could not be parsed automatically — check rows "
            "with emissions_source='unparsed' and fill them in manually if you want them counted."
        )
    return 0


def cmd_sources(args) -> int:
    try:
        config = load_config(config_path=args.config)
        configured = [s.get("type") for s in config.sources]
    except ConfigError as exc:
        print(f"(could not read config: {exc})\n", file=sys.stderr)
        configured = []

    print("Available importers:")
    for name in sorted(IMPORTERS):
        mark = "configured" if name in configured else "not configured"
        print(f"  {name:<16} {mark}")

    unknown = [t for t in configured if t not in IMPORTERS]
    for name in unknown:
        print(f"  {name:<16} CONFIGURED BUT UNKNOWN — no importer by that name")
    return 1 if unknown else 0


def cmd_passport(args) -> int:
    """Generate one private, offline HTML dashboard from the stored CSV."""
    config = load_config(
        config_path=args.config,
        csv_path=args.csv_path,
        passport_output=args.output,
        passport_format=args.format,
    )
    output = _write_passport(config)
    if args.open and config.passport_format == "site":
        # fetch() refuses file: URLs, so a site opened from disk draws nothing.
        print(
            "  A Passport site has to be served to open: "
            f"python3 -m http.server --bind 127.0.0.1 -d {output}",
            file=sys.stderr,
        )
    elif args.open and not webbrowser.open(output.as_uri()):
        print(f"  Could not open a browser automatically. Open {output} by hand.", file=sys.stderr)
    return 0


def _write_passport(config: Config, skip_empty: bool = False) -> Path | None:
    """Build Passport from the stored log, leaving the file alone when only its
    timestamp would change. `skip_empty` is for `sync --passport`: every new
    setup starts with a header-only log, which is not a failure there."""
    csv_path = Path(config.csv_path)
    if not csv_path.exists():
        raise ValueError(f"Flight log not found: {csv_path}")

    rows = get_storage(config.storage_type)(str(csv_path)).load()
    if not rows:
        if skip_empty:
            print("No flights in the log yet, so no Passport this run.")
            return None
        raise ValueError(f"Flight log is empty: {csv_path}")

    mode = config.passport_format
    output_path = Path(config.passport_output)
    if output_path.resolve() == csv_path.resolve():
        raise ValueError("Passport output must not overwrite the flight log")
    # A site owns its whole folder: it overwrites data.json and removes what
    # it no longer ships from assets/, either of which could be the log.
    if mode == "site" and csv_path.resolve().is_relative_to(output_path.resolve()):
        raise ValueError("Passport output must not be a folder that holds the flight log")

    output, written = render_passport(rows, output_path, now=_now(), mode=mode)
    if written:
        print(f"Wrote {output}.")
        kept = "folder" if mode == "site" else "HTML"
        print(f"  Passport embeds your flight history. Keep the {kept} private.")
    else:
        print(f"Passport unchanged apart from its timestamp: {output}.")
    return output


def cmd_check(args) -> int:
    """Ask the emissions API about two fixed synthetic flights, and write nothing.

    Reads the key the way a sync does, and no feed, export or log at all.
    """
    config = load_config(config_path=args.config)
    provider = get_provider(config.provider_name)(config.require_api_key())
    try:
        outcome = probe.run(provider, _now())
    except requests.RequestException as exc:
        print(probe.unreachable(exc), file=sys.stderr)
        print("check failed")
        return 1
    for line in outcome.lines:
        print(line)
    for problem in outcome.problems:
        print(problem, file=sys.stderr)
    if outcome.passed:
        print("check passed: TIM priced both probes as expected")
        return 0
    print("check failed")
    return EXIT_CHECK_NOT_YOUR_SETUP


def cmd_init(args) -> int:
    """Write the shipped example config, so a pip install has one to edit."""
    name = "config.yaml" if args.yaml else "config.json"
    output = Path(args.output or name)
    example = files("contrail.data").joinpath(f"config.example.{name.rsplit('.', 1)[1]}")
    # Exclusive create, so it never overwrites: the file it would replace holds
    # a feed URL and an API key, and deleting it by hand is the deliberate step.
    try:
        with output.open("xb") as handle:
            handle.write(example.read_bytes())
    except FileExistsError:
        raise ValueError(f"{output} already exists; not overwriting it") from None
    except OSError as exc:
        raise ValueError(f"Could not write {output}: {exc.strerror}") from None
    print(f"Wrote {output}. Fill in your feed URL and TIM API key.")
    print("  It holds secrets: never commit it.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="contrail",
        description="Estimate the CO2e emissions of flights you've taken or booked.",
    )
    parser.add_argument("--version", action="version", version=f"contrail {__version__}")
    # An explicit metavar so the hidden `sources` alias stays out of the usage
    # line, which is otherwise generated from every key in the parser map.
    # Nothing keeps it out of the invalid-choice message, and that is fine:
    # that line only appears beside a mistake, where naming a command that
    # does work is the useful answer.
    subparsers = parser.add_subparsers(
        dest="command", required=True, metavar="{init,sync,check,importers,passport}"
    )

    init = subparsers.add_parser("init", help="write a starter config file to edit")
    init.add_argument(
        "--yaml",
        action="store_true",
        help='write commented YAML (reading it needs pip install "contrails[yaml]")',
    )
    init.add_argument(
        "--output",
        metavar="PATH",
        help="file to write (default: ./config.json, or ./config.yaml with --yaml)",
    )
    init.set_defaults(func=cmd_init)

    sync = subparsers.add_parser("sync", help="fetch flights, price them, update the CSV")
    sync.add_argument("--config", metavar="PATH", help="path to a config.json/config.yaml")
    sync.add_argument(
        "--csv-path",
        metavar="PATH",
        help=f"where to write the log (default: ./{DEFAULT_CSV_PATH})",
    )
    sync.add_argument(
        "--force",
        action="store_true",
        help=(
            f"let a source that holds no flights cancel more than "
            f"{EMPTY_SOURCE_CANCEL_LIMIT} upcoming ones"
        ),
    )
    # A dry run writes nothing, so there is no saved log to build a page from.
    after = sync.add_mutually_exclusive_group()
    after.add_argument(
        "--dry-run",
        action="store_true",
        help="parse and report only: no emissions API calls, no writes",
    )
    after.add_argument(
        "--passport",
        action="store_true",
        help=(
            "then build the Passport at passport.output_path; exits "
            f"{EXIT_PASSPORT_FAILED} if the log was saved but the page failed"
        ),
    )
    sync.set_defaults(func=cmd_sync)

    check = subparsers.add_parser(
        "check",
        help="ask the emissions API about two fixed flights; writes nothing",
        description=(
            "Exits 0 when both probes pass, 1 when the key is missing or rejected or the "
            f"API cannot be reached, and {EXIT_CHECK_NOT_YOUR_SETUP} when the API answered "
            "but not as expected, which is contrail's problem rather than yours."
        ),
    )
    check.add_argument("--config", metavar="PATH", help="path to a config.json/config.yaml")
    check.set_defaults(func=cmd_check)

    for name, listing in (
        ("importers", {"help": "list available and configured importers"}),
        # The name this command had while the config section was `sources:`.
        # A hidden second parser rather than argparse `aliases=`, which prints
        # "importers (sources)" in --help and keeps teaching the old word.
        #
        # No `help` key at all, rather than help=SUPPRESS: `add_parser` tests
        # `'help' in kwargs` and wraps whatever it finds in a pseudo-action
        # without ever comparing it to SUPPRESS, so passing the sentinel puts
        # a literal "==SUPPRESS==" in `--help`. Only omission hides a
        # subcommand.
        ("sources", {}),
    ):
        importers = subparsers.add_parser(name, **listing)
        importers.add_argument("--config", metavar="PATH", help="path to a config.json/config.yaml")
        importers.set_defaults(func=cmd_sources)

    passport = subparsers.add_parser(
        "passport", help="build a private, offline HTML dashboard from the CSV"
    )
    passport.add_argument("--config", metavar="PATH", help="path to a config.json/config.yaml")
    passport.add_argument(
        "--csv-path",
        metavar="PATH",
        help=f"flight log to read (default: ./{DEFAULT_CSV_PATH})",
    )
    passport.add_argument(
        "--output",
        metavar="PATH",
        # No argparse default: the flag has to be distinguishable from an
        # unset one, or it would beat `passport.output_path` in every run.
        help=(
            f"HTML file to write (default: ./{DEFAULT_OUTPUT_PATH}), "
            f"or folder for --format site (default: ./{DEFAULT_PASSPORT_SITE}/)"
        ),
    )
    passport.add_argument(
        "--format",
        choices=PASSPORT_FORMATS,
        # No default, for the reason --output has none.
        help="standalone: one file that opens from disk (default); "
        "site: a folder of linked files for a server",
    )
    passport.add_argument(
        "--open",
        action="store_true",
        help="open the generated Passport in the default browser",
    )
    passport.set_defaults(func=cmd_passport)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 1
    except requests.RequestException as exc:
        # Report the failure, not a traceback: a 403 or a quota error is an
        # ordinary outcome, and cron setups routinely pipe stderr to a log file.
        # Never str(exc): requests puts the URL in it, and a feed URL is a secret.
        print(f"Network error talking to an API: {describe(exc)}", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
