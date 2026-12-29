"""Re-syncing: what a sync may and may not change about a stored flight.

The rule under test throughout: a flight that hasn't departed is contrail's to
correct; one that has is left alone.
"""

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest

from contrail.cli import _collapse, _dedup, _merge_row, reconcile
from contrail.models import EmissionsResult, FlightRecord, UnparsedEvent
from contrail.resync import backfill, can_cancel, differences, identity, is_better, is_open
from contrail.schema import Status
from contrail.storage import normalize_rows, total_kg
from contrail.storage.local_csv import CSV_FIELDS, actual_kg

NOW = datetime(2026, 8, 14, 12, 0, tzinfo=UTC)
PAST = "2026-05-01"
FUTURE = "2026-12-01"


def row(source_id="uid-1", flight_date=FUTURE, **extra):
    data = {field: "" for field in CSV_FIELDS}
    data.update(
        sync_timestamp="2026-01-01T00:00:00+00:00",
        source="tripit_ical",
        source_id=source_id,
        flight_date=flight_date,
        carrier_code="BA",
        flight_number="896",
        origin="LHR",
        destination="PFO",
        emissions_source="typical_route_average",
        emissions_kg_economy="247.027",
        emissions_kg_actual="247.027",
    )
    data.update(extra)
    return data


def flight(source_id="uid-1", flight_date=date(2026, 12, 1), **extra):
    kwargs = dict(
        source="tripit_ical",
        source_id=source_id,
        flight_date=flight_date,
        carrier_code="BA",
        flight_number="896",
        origin="LHR",
        destination="PFO",
    )
    kwargs.update(extra)
    return FlightRecord(**kwargs)


def result(method="exact", economy=200000):
    return EmissionsResult(
        method=method,
        model_version="3" if method == "exact" else None,
        grams_first=800000,
        grams_business=600000,
        grams_premium_economy=400000,
        grams_economy=economy,
    )


# -- the open/frozen boundary ------------------------------------------------


def test_a_flight_departing_today_is_still_open():
    """TIM still answers for a flight departing today, so it can still improve."""
    assert is_open(row(flight_date="2026-08-14"), NOW)


def test_yesterdays_flight_is_frozen():
    assert not is_open(row(flight_date="2026-08-13"), NOW)


def test_a_row_with_no_date_stays_open_but_is_never_cancelled():
    """Usually an unparsed event still in the feed: keep it eligible to upgrade,
    but absence can't be read as cancellation when we can't date it."""
    dateless = row(flight_date="")
    assert is_open(dateless, NOW)
    assert not can_cancel(dateless, NOW)


# -- reconciliation ----------------------------------------------------------


def test_departed_flights_are_never_touched():
    stored = [row(flight_date=PAST)]
    changed = flight(flight_date=date(2026, 5, 2), destination="MAD")

    plan = reconcile(stored, [changed], [], NOW)

    assert plan.updates == []
    assert plan.cancellations == []
    assert not plan


def test_an_upcoming_flight_still_in_the_feed_is_repriced():
    """Even with nothing changed. Short-haul aircraft swap right up to
    departure, so an exact figure from weeks ago can be stale."""
    stored = [row(emissions_source="exact")]
    plan = reconcile(stored, [flight()], [], NOW)

    assert len(plan.updates) == 1
    _, _, fields = plan.updates[0]
    assert fields == []  # nothing differs, but it is still re-priced
    assert plan.repriceable


def test_a_changed_upcoming_flight_reports_which_fields_moved():
    stored = [row()]
    moved = flight(flight_date=date(2026, 12, 3), destination="MAD")

    plan = reconcile(stored, [moved], [], NOW)
    _, _, fields = plan.updates[0]

    assert set(fields) == {"flight_date", "destination"}


def test_an_upcoming_flight_missing_from_the_feed_is_cancelled():
    """The source did report other flights, so this one's absence means something."""
    stored = [row(source_id="gone"), row(source_id="kept")]
    plan = reconcile(stored, [flight(source_id="kept")], [], NOW)

    assert [r["source_id"] for r in plan.cancellations] == ["gone"]


def test_a_source_that_returned_nothing_cancels_none_of_its_rows():
    """A rotated feed URL, or a source dropped from the config, must not read as
    'every one of those flights was called off'."""
    stored = [
        row(source_id="tripit-a"),
        {**row(source_id="flighty-b"), "source": "flighty_csv"},
    ]
    plan = reconcile(stored, [flight(source_id="tripit-a")], [], NOW)

    assert plan.cancellations == []  # flighty_csv said nothing at all this run


def test_an_entirely_empty_feed_cancels_nothing():
    plan = reconcile([row()], [], [], NOW)
    assert plan.cancellations == []


def test_a_key_arriving_as_both_parsed_and_unparsed_is_written_once():
    """Two UID-less events can hash alike while only one parses. Writing both
    would duplicate a dedup key forever and discard the priced flight."""
    event = UnparsedEvent(source="tripit_ical", source_id="uid-1", raw_text="same key")
    plan = reconcile([], [flight()], [event], NOW)

    assert len(plan.new_flights) == 1
    assert plan.new_unparsed == []  # the parsed reading wins


def test_a_departed_flight_missing_from_the_feed_is_left_alone():
    """TripIt only exposes recent trips, so a past flight leaving the feed means
    it aged out — not that it was cancelled."""
    plan = reconcile([row(flight_date=PAST)], [], [], NOW)
    assert plan.cancellations == []


def test_a_cancelled_flight_that_reappears_is_restored():
    stored = [row(status=Status.CANCELLED)]
    plan = reconcile(stored, [flight()], [], NOW)

    assert len(plan.restorations) == 1
    assert len(plan.updates) == 1


def test_an_already_cancelled_flight_is_not_cancelled_again():
    plan = reconcile([row(status=Status.CANCELLED)], [], [], NOW)
    assert plan.cancellations == []


def test_a_flight_not_yet_stored_is_new():
    plan = reconcile([], [flight()], [], NOW)
    assert len(plan.new_flights) == 1
    assert plan.updates == []


# -- merging -----------------------------------------------------------------


def test_a_better_figure_replaces_a_worse_one():
    merged = _merge_row(row(), flight(), result("exact"), "NOW", changed=False)
    assert merged["emissions_source"] == "exact"
    assert merged["emissions_kg_economy"] == "200.0"
    assert merged["sync_timestamp"] == "NOW"


def test_a_worse_figure_is_refused_on_an_unchanged_flight():
    """A transient TIM miss must not downgrade a good stored figure."""
    stored = row(emissions_source="exact", emissions_kg_economy="97.125", model_version="3")
    merged = _merge_row(stored, flight(), None, "NOW", changed=False)

    assert merged["emissions_source"] == "exact"
    assert merged["emissions_kg_economy"] == "97.125"
    assert merged["sync_timestamp"] == stored["sync_timestamp"]  # nothing moved


def test_a_worse_figure_is_accepted_when_the_flight_itself_changed():
    """Rebooked to a different route, so the old figure describes another
    flight and has to go even if the replacement is weaker."""
    stored = row(emissions_source="exact", emissions_kg_economy="97.125")
    rerouted = flight(destination="MAD")
    merged = _merge_row(stored, rerouted, result("typical_route_average"), "NOW", changed=True)

    assert merged["emissions_source"] == "typical_route_average"
    assert merged["destination"] == "MAD"


def test_cabin_class_survives_a_rebuild():
    """No importer reports cabin, so overwriting it would destroy the only copy."""
    stored = row(cabin_class_known="business", emissions_kg_business="600.0")
    merged = _merge_row(stored, flight(destination="MAD"), result(), "NOW", changed=True)

    assert merged["cabin_class_known"] == "business"
    assert merged["emissions_kg_actual"] == merged["emissions_kg_business"]


def test_an_unchanged_row_keeps_its_original_timestamp():
    """Otherwise every daily sync rewrites the file and commits for nothing."""
    stored = row(
        emissions_source="exact",
        model_version="3",
        emissions_kg_first="800.0",
        emissions_kg_business="600.0",
        emissions_kg_premium_economy="400.0",
        emissions_kg_economy="200.0",
        emissions_kg_actual="200.0",
    )
    merged = _merge_row(stored, flight(), result("exact"), "NOW", changed=False)

    assert merged == stored
    assert merged["sync_timestamp"] == stored["sync_timestamp"]


def test_a_moved_figure_does_bump_the_timestamp():
    """The mirror of the above: a genuine change must be recorded."""
    stored = row(
        emissions_source="exact",
        model_version="3",
        emissions_kg_first="800.0",
        emissions_kg_business="600.0",
        emissions_kg_premium_economy="400.0",
        emissions_kg_economy="200.0",
        emissions_kg_actual="200.0",
    )
    swapped = _merge_row(stored, flight(), result("exact", economy=180000), "NOW", changed=False)

    assert swapped["emissions_kg_economy"] == "180.0"
    assert swapped["sync_timestamp"] == "NOW"


# -- cancelled rows and the total --------------------------------------------


def test_a_cancelled_row_keeps_its_figures_but_leaves_the_total():
    """The per-cabin numbers stay recoverable: once the date passes TIM will
    never price that flight again."""
    rows = [
        row(source_id="flown", flight_date=PAST, emissions_kg_economy="100.0"),
        row(source_id="scrapped", status=Status.CANCELLED),
    ]
    normalize_rows(rows)

    cancelled = next(r for r in rows if r["source_id"] == "scrapped")
    assert cancelled["emissions_kg_actual"] == ""
    assert cancelled["emissions_kg_economy"] == "247.027"  # preserved
    assert total_kg(rows) == 100.0


def test_actual_kg_is_blank_for_a_cancelled_row_whatever_the_cabin():
    assert actual_kg(row(status=Status.CANCELLED, cabin_class_known="business")) == ""


def test_restoring_a_row_brings_it_back_into_the_total():
    stored = row(status=Status.CANCELLED)
    merged = _merge_row(stored, flight(), result("exact"), "NOW", changed=False)
    normalize_rows([merged])

    assert merged["status"] == ""
    assert merged["emissions_kg_actual"] == "200.0"


# -- small helpers -----------------------------------------------------------


@pytest.mark.parametrize(
    ("new", "old", "expected"),
    [
        ("exact", "typical_route_average", True),
        ("exact", "exact", True),
        ("typical_route_average", "exact", False),
        ("no_data", "typical_route_average", False),
        ("typical_route_average", "unparsed", True),
    ],
)
def test_quality_ordering(new, old, expected):
    assert is_better(new, old) is expected


def test_differences_ignores_cabin_class():
    """cabin_class_known is never compared: the feed has no opinion on it."""
    stored = row(cabin_class_known="business")
    assert differences(stored, flight()) == []


def test_a_blank_answer_never_erases_hand_entered_figures():
    """TIM returns nothing for a flight it can't price, and the README tells
    people to fill exactly those rows in themselves."""
    stored = row(
        emissions_source="no_data",
        emissions_kg_economy="250.0",
        emissions_kg_actual="250.0",
    )
    merged = _merge_row(stored, flight(), None, "NOW", changed=False)

    assert merged["emissions_kg_economy"] == "250.0"
    assert merged["emissions_kg_actual"] == "250.0"


def test_a_blank_answer_does_not_erase_them_even_when_the_flight_changed():
    stored = row(
        emissions_source="unparsed",
        emissions_kg_economy="250.0",
        emissions_kg_actual="250.0",
    )
    merged = _merge_row(stored, flight(destination="MAD"), None, "NOW", changed=True)

    assert merged["destination"] == "MAD"  # details still corrected
    assert merged["emissions_kg_economy"] == "250.0"  # the figure survives


def test_a_blank_answer_is_fine_on_a_row_that_had_no_figures():
    stored = row(emissions_source="", emissions_kg_economy="", emissions_kg_actual="")
    merged = _merge_row(stored, flight(), None, "NOW", changed=False)
    assert merged["emissions_source"] == "no_data"


def test_raw_summary_follows_a_reroute():
    stored = row(raw_summary="BA896 LHR to PFO")
    rerouted = flight(destination="MAD", raw={"summary": "BA896 LHR to MAD"})
    merged = _merge_row(stored, rerouted, result(), "NOW", changed=True)

    assert merged["raw_summary"] == "BA896 LHR to MAD"


# -- the freeze boundary, in the origin's timezone ---------------------------


def at(tzname, y, m, d, hh, mm=0):
    from zoneinfo import ZoneInfo

    return datetime(y, m, d, hh, mm, tzinfo=ZoneInfo(tzname))


def test_a_departed_flight_east_of_utc_is_frozen():
    """At 08:00 in Tokyo the UTC date is still yesterday. Comparing against it
    left a flown flight looking upcoming — and therefore cancellable."""
    flown = row(flight_date="2026-10-11", origin="HND", departure_time="")
    now = at("Asia/Tokyo", 2026, 10, 12, 8)

    assert not is_open(flown, now)
    assert not can_cancel(flown, now)


def test_an_upcoming_flight_west_of_utc_stays_open():
    """At 18:00 in Los Angeles the UTC date is already tomorrow, which used to
    freeze a flight hours before it left."""
    upcoming = row(flight_date="2026-10-11", origin="LAX", departure_time="")
    assert is_open(upcoming, at("America/Los_Angeles", 2026, 10, 11, 18))


def test_a_stored_departure_time_is_exact_to_the_minute():
    flight_row = row(
        flight_date="2026-10-11",
        origin="LAX",
        departure_time="2026-10-11T20:00:00-07:00",
    )
    assert is_open(flight_row, at("America/Los_Angeles", 2026, 10, 11, 19, 59))
    assert not is_open(flight_row, at("America/Los_Angeles", 2026, 10, 11, 20, 1))


def test_an_unknown_airport_falls_back_to_the_utc_date():
    unknown = row(flight_date="2026-10-11", origin="QQQ", departure_time="")
    assert is_open(unknown, datetime(2026, 10, 11, 23, 0, tzinfo=UTC))
    assert not is_open(unknown, datetime(2026, 10, 12, 1, 0, tzinfo=UTC))


def test_a_naive_or_unparseable_departure_time_is_ignored():
    """Falls through to the date comparison rather than guessing at an offset."""
    for value in ("2026-10-11T20:00:00", "not a timestamp"):
        r = row(flight_date="2026-10-11", origin="LAX", departure_time=value)
        assert is_open(r, at("America/Los_Angeles", 2026, 10, 11, 18))


def test_gaining_a_column_is_not_a_flight_change():
    """The first sync after an upgrade must not treat every stored row as
    changed: `changed` is what lets a worse figure replace a better one, so a
    whole file of exact figures would be downgraded and then frozen that way."""
    stored = row()
    del stored["departure_time"]  # written before the column existed

    upgraded = flight(departure_time=datetime(2026, 12, 1, 9, 0, tzinfo=UTC))
    assert differences(stored, upgraded) == []


def test_an_upgraded_row_keeps_its_exact_figure():
    stored = row(emissions_source="exact", emissions_kg_economy="300.0")
    del stored["departure_time"]
    upgraded = flight(departure_time=datetime(2026, 12, 1, 9, 0, tzinfo=UTC))

    merged = _merge_row(
        stored,
        upgraded,
        result("typical_route_average"),
        "NOW",
        changed=bool(differences(stored, upgraded)),
    )

    assert merged["emissions_source"] == "exact"
    assert merged["emissions_kg_economy"] == "300.0"
    assert merged["departure_time"]  # but the new column is back-filled


def test_a_real_change_is_still_detected_on_an_upgraded_row():
    stored = row()
    del stored["departure_time"]
    assert differences(stored, flight(destination="MAD")) == ["destination"]


# -- arrival, the one field a feed may leave out ------------------------------

DEPARTURE = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
ARRIVAL = datetime(2026, 12, 1, 13, 30, tzinfo=UTC)


def timed(**extra):
    """A stored row that knows both its endpoints."""
    return row(
        departure_time=DEPARTURE.isoformat(),
        arrival_time=ARRIVAL.isoformat(),
        **extra,
    )


def test_a_retimed_arrival_is_corrected_and_then_agrees():
    """A field the feed disagrees about has to be a field the merge settles.
    Reported but not applied, it is reported again on every sync to departure —
    and each of those runs counts as a changed flight, which is precisely what
    lets a worse figure replace a better one."""
    later = ARRIVAL + timedelta(hours=1)
    retimed = flight(departure_time=DEPARTURE, arrival_time=later)

    assert differences(timed(), retimed) == ["arrival_time"]

    merged = _merge_row(timed(), retimed, result(), "NOW", changed=True)
    assert merged["arrival_time"] == later.isoformat()
    assert differences(merged, retimed) == []  # converged


def test_a_rescheduled_flight_moves_both_of_its_endpoints():
    """Correcting the departure while pinning the arrival leaves a pair that
    describes no single flight, and scheduled block time is read off that pair."""
    moved = flight(
        departure_time=DEPARTURE + timedelta(hours=2),
        arrival_time=ARRIVAL + timedelta(hours=2),
    )
    merged = _merge_row(timed(), moved, result(), "NOW", changed=True)

    assert merged["departure_time"] == (DEPARTURE + timedelta(hours=2)).isoformat()
    assert merged["arrival_time"] == (ARRIVAL + timedelta(hours=2)).isoformat()


def test_a_feed_that_states_no_arrival_does_not_blank_the_stored_one():
    """An iCal VEVENT need not carry a DTEND, and the value may have come from a
    source that does state one. Silence is not a correction."""
    silent = flight(departure_time=DEPARTURE)

    assert differences(timed(), silent) == []

    merged = _merge_row(timed(), silent, result(), "NOW", changed=False)
    assert merged["arrival_time"] == ARRIVAL.isoformat()


def test_an_arrival_from_a_second_source_survives_the_owner_resyncing():
    """The two rules meeting: `backfill` fills the arrival the owning feed never
    states, and the next sync of that feed neither wipes it nor calls the flight
    changed — which would have downgraded the stored exact figure."""
    stored = row(
        departure_time=DEPARTURE.isoformat(),
        emissions_source="exact",
        emissions_kg_economy="300.0",
    )
    filled, changed = backfill(stored, other(arrival_time=ARRIVAL))
    assert filled["arrival_time"] == ARRIVAL.isoformat()
    assert "arrival_time" in changed

    owner = flight(departure_time=DEPARTURE)
    assert differences(filled, owner) == []

    merged = _merge_row(filled, owner, result("typical_route_average"), "NOW", changed=False)
    assert merged["arrival_time"] == ARRIVAL.isoformat()
    assert merged["emissions_source"] == "exact"
    assert merged["emissions_kg_economy"] == "300.0"


def test_backfill_fills_a_blank_arrival_but_never_replaces_one():
    stored = row(flight_date=PAST)
    merged, changed = backfill(stored, other(flight_date=date(2026, 5, 1), arrival_time=ARRIVAL))
    assert merged["arrival_time"] == ARRIVAL.isoformat()
    assert "arrival_time" in changed

    again, changed = backfill(merged, other(source_id="flighty-2", arrival_time=DEPARTURE))
    assert again["arrival_time"] == ARRIVAL.isoformat()
    assert changed == ["also_seen_as"]


# -- one flight, two sources -------------------------------------------------


def other(source_id="flighty-1", **extra):
    """A record of the same flight, found by a different source."""
    return flight(source="flighty_csv", source_id=source_id, **extra)


def test_identity_ignores_the_carrier_and_number():
    """Two sources can disagree about how a flight is labelled — one has the
    marketing number, one the operating one — and still mean the same flight."""
    assert identity(row()) == ("2026-12-01", "LHR", "PFO")
    assert identity(row()) == other(carrier_code="IB", flight_number="3643").identity


def test_a_row_with_no_route_has_no_identity():
    """Otherwise every undatable unparsed row would match every other one."""
    assert identity(row(origin="", destination="")) is None
    assert identity(row(flight_date="")) is None


def test_backfill_records_the_other_sources_key():
    merged, changed = backfill(row(), other())
    assert merged["also_seen_as"] == "flighty_csv:flighty-1"
    assert changed == ["also_seen_as"]


def test_backfill_fills_a_blank_but_never_overwrites():
    stored = row(cabin_class_known="economy", aircraft_type="")
    merged, changed = backfill(stored, other(cabin_class="business", aircraft_type="A320"))

    assert merged["cabin_class_known"] == "economy"  # a stored value is the only copy
    assert merged["aircraft_type"] == "A320"
    assert changed == ["also_seen_as", "aircraft_type"]


def test_an_icao_code_is_filled_in_and_is_not_a_change():
    """Counting it as a change would let a worse figure replace a better one."""
    stored = row(emissions_source="exact")
    fresh = flight(icao_codes={"BA": "BAW"})
    assert differences(stored, fresh) == []
    merged = _merge_row(stored, fresh, result("typical_route_average"), "NOW", changed=False)
    assert merged["carrier_icao_code"] == "BAW"
    assert merged["emissions_source"] == "exact"

    past, changed = backfill(row(flight_date=PAST), other(icao_codes={"BA": "BAW"}))
    assert past["carrier_icao_code"] == "BAW"
    assert "carrier_icao_code" in changed

    # A second source's code for another airline is not this flight's: the
    # marketing airline's on a codeshare, or a stale one's after a rebooking.
    other_airline = other(carrier_code="QF", icao_codes={"QF": "QFA"})
    past, changed = backfill(row(flight_date=PAST), other_airline)
    assert (past["carrier_icao_code"], changed) == ("", ["also_seen_as"])

    # A source that gives none leaves the stored code alone, and one that names
    # another airline under the same IATA code corrects it.
    for icao, expected in ((None, "BAW"), ("SHT", "SHT")):
        kept = _merge_row(
            merged,
            flight(icao_codes={"BA": icao} if icao else {}),
            result(),
            "LATER",
            changed=False,
        )
        assert kept["carrier_icao_code"] == expected


@pytest.mark.parametrize("icao", ["QFA", None])
def test_a_flight_that_changes_airline_does_not_keep_the_old_icao_code(icao):
    stored = row(carrier_icao_code="BAW")
    moved = flight(carrier_code="QF", icao_codes={"QF": icao} if icao else {})
    merged = _merge_row(stored, moved, result(), "NOW", changed=True)
    assert (merged["carrier_code"], merged["carrier_icao_code"]) == ("QF", icao or "")


def test_naming_the_operating_airline_keeps_the_icao_code_of_the_same_one():
    """The feed adding ``operating_carrier_code=BA`` to a BA flight changes a
    column, not the airline."""
    stored = row(carrier_icao_code="BAW")
    named = flight(operating_carrier_code="BA", operating_flight_number="2658")
    merged = _merge_row(stored, named, result(), "NOW", changed=True)
    assert (merged["operating_carrier_code"], merged["carrier_icao_code"]) == ("BA", "BAW")


@pytest.mark.parametrize(
    ("feed", "expected"),
    [
        ({"carrier_code": "BA"}, "BAW"),
        ({"carrier_code": "ba"}, "BAW"),
        # Rebooked onto Qantas since the export was taken.
        ({"carrier_code": "QF"}, None),
        # Sold by Iberia, flown by British Airways.
        ({"carrier_code": "IB", "operating_carrier_code": "BA"}, "BAW"),
        ({"carrier_code": "BA", "operating_carrier_code": "QF"}, None),
    ],
)
def test_folding_two_sources_keeps_an_icao_code_only_for_the_same_airline(feed, expected):
    ours = flight(**feed)
    survivors, _, _ = _collapse(_dedup([ours, other(icao_codes={"BA": "BAW"})]))
    assert [f.carrier_icao_code for f in survivors.values()] == [expected]


def test_a_flighty_flight_found_to_be_flown_by_another_airline_drops_its_icao_code():
    marketed = other(carrier_code="IB", icao_codes={"IB": "IBE"})
    ours = flight(carrier_code="IB", operating_carrier_code="BA", operating_flight_number="458")
    survivors, _, _ = _collapse(_dedup([marketed, ours]))
    (kept,) = survivors.values()
    assert (kept.source, kept.operating_carrier_code) == ("flighty_csv", "BA")
    assert kept.carrier_icao_code is None


def test_a_folded_icao_code_waits_for_the_airline_to_be_settled():
    """The feed calls the flight BA until a third source says QF flies it, and a
    past row already on QF takes the code whatever the feed calls the flight."""
    ours = flight()
    qantas = other(carrier_code="QF", icao_codes={"QF": "QFA"})
    survivors, _, _ = _collapse(_dedup([ours, qantas]))
    (kept,) = survivors.values()
    assert kept.carrier_icao_code is None

    past, _ = backfill(row(flight_date=PAST, carrier_code="QF"), kept)
    assert past["carrier_icao_code"] == "QFA"
    assert replace(kept, operating_carrier_code="QF").carrier_icao_code == "QFA"


def test_an_unparsed_row_that_parses_keeps_the_icao_code_it_has():
    """It may have departed, and a past row's code is only ever filled in."""
    fresh = flight(icao_codes={"BA": "SHT"})
    for stored, expected in (("BAW", "BAW"), ("", "SHT")):
        old = row(flight_date=PAST, emissions_source="unparsed", carrier_icao_code=stored)
        merged = _merge_row(old, fresh, result(), "NOW", changed=True)
        assert merged["carrier_icao_code"] == expected


def test_a_log_without_the_icao_column_does_not_gain_it_blank():
    old = row()
    del old["carrier_icao_code"]
    assert "carrier_icao_code" not in _merge_row(old, flight(), result(), "NOW", changed=False)


def test_a_blank_operating_airline_is_no_airline():
    """A hand edited cell can hold a space, and Passport reads that as blank."""
    old = row(operating_carrier_code=" ", carrier_icao_code="BAW")
    merged = _merge_row(old, flight(), result(), "NOW", changed=False)
    assert merged["carrier_icao_code"] == "BAW"


def test_backfilling_a_cabin_changes_what_the_flight_counts_as():
    """The whole point of the exercise: the per-cabin figures were already
    stored, and the cabin decides which one is the flight's actual emissions."""
    stored = row(emissions_kg_business="600.0")
    assert actual_kg(stored) == "247.027"

    merged, _ = backfill(stored, other(cabin_class="business"))
    assert actual_kg(merged) == "600.0"


def test_backfill_is_allowed_on_a_frozen_row():
    """The one exception to the freeze. It re-prices nothing and re-fetches
    nothing; it only picks a different figure the row already holds."""
    stored = row(flight_date=PAST, emissions_kg_business="600.0")
    assert not is_open(stored, NOW)

    merged, changed = backfill(stored, other(flight_date=date(2026, 5, 1), cabin_class="business"))
    assert "cabin_class_known" in changed
    assert actual_kg(merged) == "600.0"


def test_links_are_sorted_and_never_repeated():
    """An unchanged row has to stay byte-identical, or contrail-gh commits a
    reshuffled column every day for nothing."""
    stored = row(also_seen_as="flighty_csv:b")
    merged, _ = backfill(stored, other(source_id="a"))
    twice, changed = backfill(merged, other(source_id="a"))

    assert twice["also_seen_as"] == "flighty_csv:a flighty_csv:b"
    assert changed == []


def test_a_second_source_does_not_create_a_second_row():
    stored = [row(flight_date=PAST)]
    plan = reconcile(stored, [other(flight_date=date(2026, 5, 1), cabin_class="business")], [], NOW)

    assert plan.new_flights == []
    assert len(plan.duplicates) == 1
    assert plan.duplicates[0][0]["cabin_class_known"] == "business"


def test_a_duplicate_is_never_sent_for_pricing():
    """The row already has its figure from whichever source owns it."""
    stored = [row(flight_date=PAST)]
    plan = reconcile(stored, [other(flight_date=date(2026, 5, 1))], [], NOW)
    assert plan.repriceable == []


def test_a_cancelled_row_does_not_claim_its_identity():
    """One source called it off, another says it flew. The flight that happened
    deserves a row rather than being filed against one that counts for nothing."""
    stored = [row(status=Status.CANCELLED)]
    plan = reconcile(stored, [other()], [], NOW)

    assert len(plan.new_flights) == 1
    assert plan.duplicates == []


def test_a_flight_another_source_still_reports_is_not_cancelled():
    """The owning source going quiet is not evidence the flight vanished when
    something else is still reporting it."""
    stored = [row(source="tripit_ical", flight_date=FUTURE)]
    plan = reconcile(stored, [other()], [], NOW)
    assert plan.cancellations == []


def test_a_folded_record_still_finds_the_row_it_owns():
    """Collapsing removes the loser from the feed, so a row *it* owns has to be
    found through the winner. Missing it strands an upcoming flight: never
    corrected from the feed again, and never re-priced."""
    stored = [row(source="flighty_csv", source_id="uuid-1")]
    feed = [flight(source="tripit_ical", source_id="t-1"), other(source_id="uuid-1")]

    plan = reconcile(stored, feed, [], NOW)

    assert len(plan.updates) == 1
    assert [f.key for f in plan.repriceable] == ["tripit_ical:t-1"]
    assert plan.duplicates == []


def test_a_folded_record_does_not_make_its_row_look_cancelled():
    """Its source did report the flight; collapsing is contrail's own doing."""
    stored = [row(source="flighty_csv", source_id="uuid-1")]
    feed = [flight(source="tripit_ical", source_id="t-1"), other(source_id="uuid-1")]

    assert reconcile(stored, feed, [], NOW).cancellations == []


def test_a_row_never_lists_its_own_key():
    """`also_seen_as` means "who else calls this flight something". A row listing
    itself is counted twice by anything joining on it."""
    stored = row(source="flighty_csv", source_id="uuid-1")
    winner = flight(source="tripit_ical", source_id="t-1")
    winner.also_seen = ["flighty_csv:uuid-1"]

    merged, _ = backfill(stored, winner)
    assert merged["also_seen_as"] == "tripit_ical:t-1"


def test_identity_is_case_insensitive():
    """TripIt's FROM_TO_RE is IGNORECASE, so a feed really can yield lower-case
    codes. An unnormalized comparison would write a second row for one flight."""
    lower = other(origin="lhr", destination="pfo")
    assert lower.identity == identity(row())


def test_a_cancellation_and_its_rebooking_stay_two_flights():
    """One source, one day, one route, two flight numbers: a flight called off
    and the one that replaced it. Folding them would put the cancellation on the
    flight that actually flew and zero it out for good."""
    cancelled = other(source_id="u1", cancelled=True, cabin_class="economy")
    flown = other(source_id="u2", flight_number="898", cabin_class="business")

    survivors, _, _ = _collapse(_dedup([cancelled, flown]))

    assert len(survivors) == 2
    assert [f.cancelled for f in survivors.values()] == [True, False]


def test_two_sources_disagreeing_about_a_cancellation_are_one_flight():
    """A stale reading, not a rebooking. The cancellation stands, or else config
    order would decide whether a called-off flight counts."""
    booked = flight(source="tripit_ical", source_id="t-1")
    called_off = other(source_id="u1", cancelled=True)

    survivors, collapsed, _ = _collapse(_dedup([booked, called_off]))

    assert len(survivors) == 1
    assert next(iter(survivors.values())).cancelled is True
    assert len(collapsed) == 1


def test_an_unparsed_row_does_not_absorb_a_parsed_flight():
    """An unparsed row keeps whatever route it recovered, so it has an identity.
    Letting it claim one would file the properly parsed reading another source
    later supplies as a duplicate — never priced, and stuck at 0 kg."""
    stored = [row(emissions_source="unparsed", carrier_code="", flight_number="")]

    plan = reconcile(stored, [other()], [], NOW)

    assert len(plan.new_flights) == 1
    assert plan.duplicates == []


def test_a_collapsed_codeshare_keeps_the_operating_flight():
    """TIM prices only the operating flight. Whichever record knows it, the
    survivor has to carry it, or the row silently drops to a route average."""
    marketing = other(source_id="u1", carrier_code="IB", flight_number="3643")
    operating = flight(
        source="tripit_ical",
        source_id="t-1",
        carrier_code="IB",
        flight_number="3643",
        operating_carrier_code="BA",
        operating_flight_number="458",
    )

    survivors, _, _ = _collapse(_dedup([marketing, operating]))
    kept = next(iter(survivors.values()))

    assert kept.pricing_carrier_code == "BA"
    assert kept.pricing_flight_number == "458"


# -- a cancellation its own source states after departure -------------------


def departed_flighty(source_id="uuid-1", **extra):
    """A Flighty row first synced while upcoming, now departed (atdr/contrail#106)."""
    return row(
        source="flighty_csv",
        source_id=source_id,
        flight_date="2026-08-10",
        carrier_code="BA",
        flight_number="1432",
        origin="LHR",
        destination="EDI",
        emissions_source="exact",
        **extra,
    )


def flighty_record(source_id, flight_number="1432", day=date(2026, 8, 10), **extra):
    extra.setdefault("raw", {"Canceled": "true" if extra.get("cancelled") else "false"})
    return other(
        source_id=source_id,
        flight_date=day,
        carrier_code="BA",
        flight_number=flight_number,
        origin="LHR",
        destination="EDI",
        **extra,
    )


def test_a_departed_row_its_own_source_calls_off_is_cancelled():
    """A Flighty export is taken by hand, so a day-of-travel cancellation nearly
    always arrives after departure. Its own source, under its own key, stating
    it: not an absence, so the freeze has nothing to protect."""
    stored = [departed_flighty()]
    plan = reconcile(stored, [flighty_record("uuid-1", cancelled=True)], [], NOW)

    assert [r["source_id"] for r in plan.stated_cancellations] == ["uuid-1"]
    assert plan.cancellations == []
    assert plan.repriceable == []  # re-prices nothing
    assert plan


def test_the_same_day_rebooking_gets_a_row_of_its_own():
    """The cancelled row stops claiming the identity, so the flight actually
    taken is not folded into the one that never flew."""
    stored = [departed_flighty()]
    feed = [
        flighty_record("uuid-1", cancelled=True),
        flighty_record("uuid-2", flight_number="1462"),
        flighty_record("uuid-3", day=date(2026, 8, 11)),
    ]

    plan = reconcile(stored, feed, [], NOW)

    assert [r["source_id"] for r in plan.stated_cancellations] == ["uuid-1"]
    assert sorted(f.key for f in plan.new_flights) == ["flighty_csv:uuid-2", "flighty_csv:uuid-3"]
    assert not [f for _, f, _ in plan.duplicates if f.key == "flighty_csv:uuid-2"]


def test_the_rebooking_is_not_folded_in_whichever_comes_first():
    stored = [departed_flighty()]
    feed = [
        flighty_record("uuid-2", flight_number="1462"),
        flighty_record("uuid-1", cancelled=True),
    ]

    plan = reconcile(stored, feed, [], NOW)

    assert [f.key for f in plan.new_flights] == ["flighty_csv:uuid-2"]


def test_a_departed_row_cancelled_by_another_source_is_left_alone():
    """A second source's cancellation is not evidence against the source that
    owns the row: a Flighty export can be months stale."""
    stored = [row(flight_date=PAST)]  # tripit_ical owns it
    plan = reconcile(stored, [other(flight_date=date(2026, 5, 1), cancelled=True)], [], NOW)

    assert plan.stated_cancellations == []


def test_a_cancellation_folded_in_from_another_source_does_not_cancel_a_departed_row():
    """Collapsing keeps a stated cancellation from either record, but only the
    row's own record speaks for a departed row."""
    stored = [row(flight_date=PAST)]
    feed = [
        flight(flight_date=date(2026, 5, 1)),
        other(flight_date=date(2026, 5, 1), cancelled=True),
    ]

    plan = reconcile(stored, feed, [], NOW)

    assert plan.stated_cancellations == []


def test_a_departed_row_already_cancelled_is_not_cancelled_again():
    stored = [departed_flighty(status=Status.CANCELLED)]
    plan = reconcile(stored, [flighty_record("uuid-1", cancelled=True)], [], NOW)

    assert plan.stated_cancellations == []
    assert not plan


def test_a_departed_cancelled_row_its_source_reports_as_flown_stays_cancelled():
    """Restoring is deliberately not the mirror image: a record that says
    nothing about cancellation looks identical to one that says it flew, and a
    departed row's status may be a hand edit."""
    stored = [departed_flighty(status=Status.CANCELLED)]
    plan = reconcile(stored, [flighty_record("uuid-1")], [], NOW)

    assert plan.restorations == []
    assert plan.updates == []


# -- a departed row its own source now says flew (atdr/contrail#138) ----------


def test_a_departed_cancelled_row_its_own_source_says_flew_is_flagged():
    """Only flagged: the row is the owner's to fix, and a departed row is never
    written. Flighty states ``Canceled=false`` outright."""
    stored = [departed_flighty(status=Status.CANCELLED)]
    plan = reconcile(stored, [flighty_record("uuid-1")], [], NOW)

    assert [r["source_id"] for r in plan.stated_flown] == ["uuid-1"]
    assert plan.stated_cancellations == []
    assert plan.restorations == []
    assert plan.updates == []
    assert plan.duplicates == []
    assert not plan  # not a changed flight, so no write


def test_a_departed_cancelled_row_its_source_still_calls_off_is_not_flagged():
    stored = [departed_flighty(status=Status.CANCELLED)]
    plan = reconcile(stored, [flighty_record("uuid-1", cancelled=True)], [], NOW)

    assert plan.stated_flown == []


def test_a_departed_row_not_cancelled_is_not_flagged():
    plan = reconcile([departed_flighty()], [flighty_record("uuid-1")], [], NOW)

    assert plan.stated_flown == []


def test_an_upcoming_cancelled_row_is_restored_not_flagged():
    stored = [row(source="flighty_csv", source_id="uuid-1", status=Status.CANCELLED)]
    plan = reconcile(stored, [other("uuid-1", flight_date=date(2026, 12, 1))], [], NOW)

    assert plan.stated_flown == []
    assert len(plan.restorations) == 1


def test_a_source_that_states_nothing_never_flags_a_row():
    """TripIt and OpenFlights have no way to say a flight was not cancelled, so a
    record of theirs that is merely present says nothing."""
    stored = [row(flight_date=PAST, status=Status.CANCELLED)]
    plan = reconcile(stored, [flight(flight_date=date(2026, 5, 1))], [], NOW)

    assert plan.stated_flown == []

    stored = [row(source="openflights_csv", flight_date=PAST, status=Status.CANCELLED)]
    record = flight(source="openflights_csv", flight_date=date(2026, 5, 1))
    assert reconcile(stored, [record], [], NOW).stated_flown == []


def test_another_source_saying_it_flew_does_not_flag_a_row_it_does_not_own():
    """A Flighty record for a flight stored under a TripIt key: the row's own
    source is TripIt, which has said nothing."""
    stored = [row(flight_date=PAST, status=Status.CANCELLED)]
    plan = reconcile(stored, [other(flight_date=date(2026, 5, 1))], [], NOW)

    assert plan.stated_flown == []


def test_a_flight_flagged_by_an_earlier_key_of_its_own_source_counts():
    """An edited Flighty row carries the ID it replaced, which is what the stored
    row is filed under, so the edit speaks for it (atdr/contrail#132)."""
    stored = [departed_flighty("old-id", status=Status.CANCELLED)]
    edited = flighty_record("new-id", also_seen=["flighty_csv:old-id"])
    plan = reconcile(stored, [edited], [], NOW)

    assert [r["source_id"] for r in plan.stated_flown] == ["old-id"]


def test_a_cancellation_beats_a_reading_that_says_it_flew_under_the_same_key():
    """The same ID can appear in two records of one export; a cancellation
    stated anywhere for the key wins, and nothing is flagged."""
    stored = [departed_flighty("old-id", status=Status.CANCELLED)]
    feed = [
        flighty_record("new-id", also_seen=["flighty_csv:old-id"]),
        flighty_record(
            "other", flight_number="1462", cancelled=True, also_seen=["flighty_csv:old-id"]
        ),
    ]
    plan = reconcile(stored, feed, [], NOW)

    assert plan.stated_flown == []


# -- one source, one route, twice in a day (atdr/contrail#107) ---------------


def at_lhr(hh, mm=0):
    return datetime(2026, 12, 1, hh, mm, tzinfo=UTC)


def test_a_route_flown_twice_in_a_day_is_two_flights():
    """Morning BA1432 in economy, evening BA1462 in business. Folding them loses
    one figure and, since the winner only takes fields it lacks, the cabin too."""
    morning = other(
        source_id="u1",
        flight_number="1432",
        departure_time=at_lhr(7),
        cabin_class="economy",
    )
    evening = other(
        source_id="u2",
        flight_number="1462",
        departure_time=at_lhr(17),
        cabin_class="business",
    )

    survivors, collapsed, _ = _collapse(_dedup([morning, evening]))

    assert [(f.key, f.cabin_class) for f in survivors.values()] == [
        ("flighty_csv:u1", "economy"),
        ("flighty_csv:u2", "business"),
    ]
    assert collapsed == []


def test_a_codeshare_listed_twice_shares_its_schedule():
    """The case folding exists for: one departure, two numbers."""
    marketing = other(
        source_id="u1", carrier_code="IB", flight_number="3643", departure_time=at_lhr(7, 50)
    )
    operating = other(source_id="u2", flight_number="458", departure_time=at_lhr(7, 50))

    survivors, collapsed, _ = _collapse(_dedup([marketing, operating]))

    assert list(survivors) == ["flighty_csv:u1"]
    assert len(collapsed) == 1


def test_one_records_number_as_the_others_operating_number_is_one_flight():
    """No times to go on, but the records name each other."""
    marketing = other(
        source_id="u1",
        carrier_code="IB",
        flight_number="3643",
        operating_carrier_code="BA",
        operating_flight_number="458",
    )
    operating = other(source_id="u2", flight_number="458")

    survivors, _, _ = _collapse(_dedup([marketing, operating]))

    assert list(survivors) == ["flighty_csv:u1"]


def test_with_no_evidence_either_way_one_source_keeps_two_rows():
    """Two numbers, no times: nothing says they are one flight, so a visible
    pair beats a silent fold, and the pair is reported."""
    a = other(source_id="u1", flight_number="1432")
    b = other(source_id="u2", flight_number="1462")

    survivors, collapsed, _ = _collapse(_dedup([a, b]))
    plan = reconcile([], [a, b], [], NOW)

    assert len(survivors) == 2
    assert collapsed == []
    assert [(x.key, y.key) for x, y in plan.kept_apart] == [("flighty_csv:u1", "flighty_csv:u2")]


def test_different_departure_times_are_two_flights_even_on_one_number():
    """A diversion flown again keeps its flight number. The schedule is the
    stronger evidence when both records state one."""
    first = other(source_id="u1", departure_time=at_lhr(7))
    again = other(source_id="u2", departure_time=at_lhr(13))

    survivors, _, _ = _collapse(_dedup([first, again]))

    assert len(survivors) == 2


def test_two_sources_on_one_route_and_day_still_collapse():
    """The cross source rule is unchanged: two sources, one identity, one flight."""
    tripit = flight(source_id="t-1", flight_number="1432", departure_time=at_lhr(7))
    flighty = other(source_id="u1", flight_number="9999", departure_time=at_lhr(9))

    survivors, _, _ = _collapse(_dedup([tripit, flighty]))

    assert list(survivors) == ["tripit_ical:t-1"]


def test_a_second_source_does_not_fold_both_of_one_sources_repeats():
    """TripIt knows the morning flight; Flighty knows morning and evening. The
    morning Flighty record joins TripIt's, and the evening one, which Flighty
    itself says is another flight, keeps its own row."""
    tripit = flight(source_id="t-1", flight_number="1432", departure_time=at_lhr(7))
    morning = other(source_id="u1", flight_number="1432", departure_time=at_lhr(7))
    evening = other(source_id="u2", flight_number="1462", departure_time=at_lhr(17))

    survivors, collapsed, _ = _collapse(_dedup([tripit, morning, evening]))

    assert list(survivors) == ["tripit_ical:t-1", "flighty_csv:u2"]
    assert [(k.key, f.key) for k, f in collapsed] == [("tripit_ical:t-1", "flighty_csv:u1")]


@pytest.mark.parametrize(("number", "hour", "owner"), [("1432", 7, "u1"), ("1462", 17, "u2")])
def test_a_rekeyed_record_is_not_filed_against_its_sources_other_flight(number, hour, owner):
    """Stored side: two rows on one route and day. A record whose key changed
    falls back to identity, and must find the flight it is, not whichever row
    happens to hold the identity."""
    stored = [
        row(
            source="flighty_csv",
            source_id="u1",
            flight_number="1432",
            departure_time=at_lhr(7).isoformat(),
        ),
        row(
            source="flighty_csv",
            source_id="u2",
            flight_number="1462",
            departure_time=at_lhr(17).isoformat(),
        ),
    ]
    rekeyed = other(source_id="row:x", flight_number=number, departure_time=at_lhr(hour))

    plan = reconcile(stored, [rekeyed], [], NOW)

    assert [r["source_id"] for r, _, _ in plan.duplicates] == [owner]
    assert plan.new_flights == []


def test_a_new_flight_of_one_source_is_not_filed_against_its_stored_repeat():
    stored = [
        row(
            source="flighty_csv",
            source_id="u1",
            flight_number="1432",
            departure_time=at_lhr(7).isoformat(),
        )
    ]
    evening = other(source_id="u2", flight_number="1462", departure_time=at_lhr(17))

    plan = reconcile(stored, [evening], [], NOW)

    assert [f.key for f in plan.new_flights] == ["flighty_csv:u2"]
    assert plan.duplicates == []


def test_a_record_a_row_already_links_stays_with_that_row():
    """The steady state: TripIt owns the row and has linked Flighty's reading.
    The two state slightly different times, which is not evidence of a second
    flight when the row already names this very record."""
    stored = [
        row(
            source="tripit_ical",
            source_id="t-1",
            flight_number="1432",
            departure_time=at_lhr(7, 5).isoformat(),
            also_seen_as="flighty_csv:u1",
        )
    ]
    again = other(source_id="u1", flight_number="1432", departure_time=at_lhr(7))

    plan = reconcile(stored, [again], [], NOW)

    assert [r["source_id"] for r, _, _ in plan.duplicates] == ["t-1"]
    assert plan.new_flights == []


def test_a_pair_kept_apart_is_reported(capsys):
    """Said once, on the run that adds the rows, in the summary and the dry run."""
    from contrail.cli import _describe, _dry_run_report

    a = other(source_id="u1", flight_number="1432")
    b = other(source_id="u2", flight_number="1462")
    plan = reconcile([], [a, b], [], NOW)

    _describe(plan)
    _dry_run_report(plan, "log.csv")
    captured = capsys.readouterr()

    assert "Both are being kept as two flights" in captured.err
    assert "TWICE?" in captured.out
    stored = [row(source="flighty_csv", source_id=s) for s in ("u1", "u2")]
    assert reconcile(stored, [a, b], [], NOW).kept_apart == []


# -- review of atdr/contrail#124 ----------------------------------------------


def tripit_at(source_id, hour, minute=0, **extra):
    return flight(
        source_id=source_id, flight_number="1432", departure_time=at_lhr(hour, minute), **extra
    )


def flighty_at(source_id, hour, minute=0, number="1432", **extra):
    return other(
        source_id=source_id, flight_number=number, departure_time=at_lhr(hour, minute), **extra
    )


def timed_row(source, source_id, hour, minute=0, number="1432", **extra):
    return row(
        source=source,
        source_id=source_id,
        flight_number=number,
        departure_time=at_lhr(hour, minute).isoformat(),
        **extra,
    )


def test_a_folded_cancellation_does_not_change_what_a_survivor_matches_on():
    """The survivor's cancelled flag is merged from what it absorbed. Matching a
    later record against the merged flag lets TripIt's 17:00 BA1432 pass the
    shared number test and vanish into the cancelled 07:00 row."""
    morning = tripit_at("t-1", 7)
    called_off = other(source_id="u1", flight_number="1432", cancelled=True)
    evening = tripit_at("t-2", 17)

    survivors, _, _ = _collapse(_dedup([morning, called_off, evening]))

    assert list(survivors) == ["tripit_ical:t-1", "tripit_ical:t-2"]
    assert survivors["tripit_ical:t-2"].cancelled is False


def test_an_old_alias_joining_two_of_one_sources_flights_is_separated():
    """An older sync folded the evening flight into the morning row and left its
    key in also_seen_as. Flighty itself says they are two flights, so the link
    is dropped and the evening flight gets a row of its own."""
    stored = [timed_row("flighty_csv", "u1", 7, also_seen_as="flighty_csv:u2")]
    feed = [flighty_at("u1", 7), flighty_at("u2", 17, number="1462")]

    plan = reconcile(stored, feed, [], NOW)

    assert [f.key for f in plan.new_flights] == ["flighty_csv:u2"]
    assert [(r["source_id"], key) for r, key in plan.unlinks] == [("u1", "flighty_csv:u2")]
    assert plan


def test_an_old_alias_is_separated_in_the_file_without_touching_figures():
    stored = [timed_row("flighty_csv", "u1", 7, also_seen_as="flighty_csv:u2 tripit_ical:t")]
    plan = reconcile(stored, [flighty_at("u1", 7), flighty_at("u2", 17, number="1462")], [], NOW)
    unlinked = plan_unlinked(plan)

    assert unlinked["also_seen_as"] == "tripit_ical:t"
    assert unlinked["emissions_kg_economy"] == stored[0]["emissions_kg_economy"]


def plan_unlinked(plan):
    from contrail.cli import _unlinked

    (row, key), *_ = plan.unlinks
    return _unlinked(row, [key])


def test_a_rekeyed_record_folded_into_another_source_still_finds_its_row():
    """Flighty's 07:00 record, re-keyed, folds into TripIt's 07:05. Comparing the
    stored Flighty row against TripIt's time would count the flight twice."""
    stored = [timed_row("flighty_csv", "u-old", 7)]

    plan = reconcile(stored, [tripit_at("t-1", 7, 5), flighty_at("row:new", 7)], [], NOW)

    assert plan.new_flights == []
    assert [r["source_id"] for r, _, _ in plan.duplicates] == ["u-old"]


def test_two_survivors_never_share_one_stored_row():
    """TripIt's morning row is stored; Flighty now reports morning and evening.
    Both used to select the TripIt row, and the evening flight was an unpriced
    duplicate."""
    stored = [timed_row("tripit_ical", "t-1", 7)]
    feed = [flighty_at("u1", 7), flighty_at("u2", 17, number="1462")]

    plan = reconcile(stored, feed, [], NOW)

    assert [r["source_id"] for r, f, _ in plan.duplicates if f.key == "flighty_csv:u1"] == ["t-1"]
    assert [f.key for f in plan.new_flights] == ["flighty_csv:u2"]


def test_a_row_matched_by_key_is_not_also_claimed_by_identity():
    stored = [timed_row("flighty_csv", "u1", 7)]
    feed = [flighty_at("u2", 17, number="1462"), flighty_at("u1", 7)]

    plan = reconcile(stored, feed, [], NOW)

    assert [f.key for f in plan.new_flights] == ["flighty_csv:u2"]


def test_a_same_number_repeat_is_not_a_through_flight():
    """Two departures on one number and route, now kept apart, share the route a
    through entry would have. With no legs there is nothing to clash with."""
    plan = reconcile([], [flighty_at("u1", 7), flighty_at("u2", 13)], [], NOW)

    assert len(plan.new_flights) == 2
    assert plan.conflicts == []


def test_the_warning_explains_why_and_points_at_the_source(capsys):
    from contrail.cli import _describe

    _describe(reconcile([], [flighty_at("u1", 7), flighty_at("u2", 13)], [], NOW))
    err = capsys.readouterr().err

    assert "departure times differ" in err
    assert "remove the duplicate entry in flighty_csv" in err


def test_only_the_member_that_blocks_a_fold_is_reported():
    """07:00 BA1432 absorbs an untimed BA1432; 07:00 BA1462 is then kept apart
    because of the untimed one. The 07:00 pair agrees and is not a clash."""
    timed = flighty_at("u1", 7)
    untimed = other(source_id="u2", flight_number="1432")
    third = flighty_at("u3", 7, number="1462")

    _, _, apart = _collapse(_dedup([timed, untimed, third]))

    assert [(a.key, b.key) for a, b in apart] == [("flighty_csv:u2", "flighty_csv:u3")]


def test_a_pair_already_in_the_file_through_an_alias_is_not_reported_again():
    """Both flights are already stored, one under another source's row that
    lists it in also_seen_as. Nothing is added, so there is nothing to warn of."""
    stored = [
        timed_row("flighty_csv", "u1", 7),
        timed_row("tripit_ical", "t-2", 17, number="1462", also_seen_as="flighty_csv:u2"),
    ]
    feed = [flighty_at("u1", 7), flighty_at("u2", 17, number="1462")]

    plan = reconcile(stored, feed, [], NOW)

    assert plan.new_flights == []
    assert plan.kept_apart == []


def test_a_departed_unparsed_row_of_any_source_is_upgraded_once_it_parses():
    """Not Flighty's alone: OpenFlights keys on date and route and TripIt on its
    UID, so either can parse a past flight it once could not."""
    stored = [
        row(
            source="openflights_csv",
            source_id="2026-05-01:LHR-PFO",
            flight_date=PAST,
            emissions_source="unparsed",
            emissions_kg_economy="",
            emissions_kg_actual="",
        )
    ]
    parsed = flight(
        source="openflights_csv", source_id="2026-05-01:LHR-PFO", flight_date=date(2026, 5, 1)
    )

    plan = reconcile(stored, [parsed], [], NOW)

    assert [r["source_id"] for r in plan.upgrades] == ["2026-05-01:LHR-PFO"]
    assert [f.key for f in plan.repriceable] == ["openflights_csv:2026-05-01:LHR-PFO"]


def test_a_placeholder_is_not_priced_when_another_row_already_counts_the_flight():
    """TripIt priced the flight while OpenFlights could only store a placeholder,
    the state `test_an_unparsed_row_does_not_absorb_a_parsed_flight` allows.
    When OpenFlights later parses it, pricing the placeholder would count the
    flight twice."""
    priced = row(flight_date=PAST)  # tripit_ical, figures and all
    placeholder = row(
        source="openflights_csv",
        source_id="2026-05-01:LHR-PFO",
        flight_date=PAST,
        emissions_source="unparsed",
        emissions_kg_economy="",
        emissions_kg_actual="",
    )
    parsed = flight(
        source="openflights_csv", source_id="2026-05-01:LHR-PFO", flight_date=date(2026, 5, 1)
    )

    plan = reconcile([priced, placeholder], [parsed], [], NOW)

    assert plan.upgrades == []
    assert plan.repriceable == []


def test_a_flighty_row_is_flagged_though_its_record_collapses_into_a_tripit_one():
    """TripIt's record of the same flight survives the collapse and matches
    TripIt's own row, so the Flighty row must be checked on its own."""
    stored = [
        row(
            flight_date="2026-08-10",
            flight_number="1432",
            carrier_code="BA",
            origin="LHR",
            destination="EDI",
        ),
        departed_flighty(status=Status.CANCELLED),
    ]
    feed = [
        flight(
            flight_date=date(2026, 8, 10),
            carrier_code="BA",
            flight_number="1432",
            destination="EDI",
        ),
        flighty_record("uuid-1"),
    ]
    plan = reconcile(stored, feed, [], NOW)

    assert [r["source_id"] for r in plan.stated_flown] == ["uuid-1"]


def test_a_record_that_does_not_say_false_outright_never_flags_a_row():
    """A blank ``Canceled`` cell reads as not cancelled, and states nothing."""
    stored = [departed_flighty(status=Status.CANCELLED)]
    blank = flighty_record("uuid-1", raw={"Canceled": ""})
    plan = reconcile(stored, [blank], [], NOW)

    assert plan.stated_flown == []
