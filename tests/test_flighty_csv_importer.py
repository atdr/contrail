"""Tests for the Flighty CSV importer. No test makes a real network call.

Every airline in the fixture resolves from the table shipped with contrail, so
the resolver is constructed with ``lookup=False`` throughout: if a lookup ever
does escape to the network, these tests fail rather than quietly passing.
"""

import csv
import io

import pytest

from contrail.airlines import AirlineResolver
from contrail.importers.flighty_csv import FlightyCSVImporter, export_files
from contrail.models import FlightRecord, UnparsedEvent


@pytest.fixture
def importer():
    return FlightyCSVImporter(AirlineResolver(lookup=False))


@pytest.fixture
def items(importer, sample_flighty_path):
    return list(importer.fetch({"path": str(sample_flighty_path)}))


@pytest.fixture
def flights(items):
    return [i for i in items if isinstance(i, FlightRecord)]


def edited(path, row=2, **cells):
    """The export with named columns of one data row replaced.

    By column name and through the csv module: editing the text by hand shifts
    every column after the one being changed, and the row still parses, so the
    test quietly asserts against the wrong cells.
    """
    rows = list(csv.reader(path.read_text().splitlines()))
    for column, value in cells.items():
        rows[row][rows[0].index(column)] = value
    out = io.StringIO()
    csv.writer(out, lineterminator="\n").writerows(rows)
    return out.getvalue().splitlines(keepends=True)


def only_sfo(importer, lines) -> FlightRecord:
    parsed = [item for item in importer.parse(lines) if isinstance(item, FlightRecord)]
    return find(parsed, "SFO", "LHR")


def find(flights, origin, destination, date=None):
    matches = [
        f
        for f in flights
        if f.origin == origin
        and f.destination == destination
        and (date is None or f.flight_date.isoformat() == date)
    ]
    assert len(matches) == 1, f"expected one {origin}->{destination}, got {len(matches)}"
    return matches[0]


# -- parsing ------------------------------------------------------------------


def test_reads_every_row(items, flights):
    assert len(items) == 11
    assert len(flights) == 10


def test_maps_the_columns_contrail_needs(flights):
    flight = find(flights, "SFO", "LHR")
    assert flight.source == "flighty_csv"
    assert flight.source_id == "00000000-0000-4000-8000-000000000002"
    assert flight.flight_date.isoformat() == "2019-05-17"
    assert flight.carrier_code == "BA"  # BAW in the export; TIM wants IATA
    assert flight.flight_number == "286"
    assert flight.cabin_class == "business"
    assert flight.aircraft_type == "Boeing 777-200"
    assert flight.flight_reason == "business"
    assert flight.cancelled is False


def test_keeps_the_whole_source_row_for_joining_back(flights):
    """Seat and PNR get no column of their own; the raw dict is how they stay
    reachable, and the Flighty id is how the CSV row joins to them."""
    flight = find(flights, "SFO", "LHR")
    assert flight.raw["Seat"] == "2A"
    assert flight.raw["PNR"] == "BBB222"


def test_departure_time_is_localized_to_the_origin(flights):
    """Flighty writes naive local wall-clock. Attaching the origin's zone is what
    lets the freeze boundary be exact instead of a date comparison."""
    flight = find(flights, "SFO", "LHR")
    assert flight.departure_time.isoformat() == "2019-05-17T16:25:00-07:00"


def test_arrival_time_is_localized_to_the_destination(flights):
    """The other endpoint, in its own zone: an overnight flight lands on the
    following local date, and both instants are needed for a block time."""
    flight = find(flights, "SFO", "LHR")
    assert flight.arrival_time.isoformat() == "2019-05-18T10:50:00+01:00"
    assert flight.arrival_time > flight.departure_time


def test_arrival_is_refused_unless_the_gate_departure_parses(importer, sample_flighty_path):
    """`departure_datetime` falls through to takeoff and actual columns; the
    arrival column has no such fallback. Pairing the two would report a
    takeoff-to-gate figure as scheduled gate-to-gate block time, so a scheduled
    gate departure that does not parse means no arrival either — the same answer
    a blank one gets."""
    lines = edited(
        sample_flighty_path,
        **{"Gate Departure (Scheduled)": "not-a-time", "Take off (Scheduled)": "2019-05-17T16:40"},
    )
    flight = only_sfo(importer, lines)

    assert flight.raw["Gate Arrival (Scheduled)"] == "2019-05-18T10:50"  # still stated
    assert flight.departure_time.isoformat() == "2019-05-17T16:40:00-07:00"  # fell through
    assert flight.arrival_time is None


def test_a_row_with_no_arrival_stated_has_none(importer, sample_flighty_path):
    lines = edited(sample_flighty_path, **{"Gate Arrival (Scheduled)": ""})
    assert only_sfo(importer, lines).arrival_time is None


def test_a_cancelled_flight_is_reported_as_such(flights):
    assert find(flights, "LGW", "EDI").cancelled is True


def test_private_is_not_a_cabin_contrail_knows(flights):
    """TIM's per-cabin figures describe a seat on an airliner and say nothing
    useful about a charter, so the honest answer is 'unknown'."""
    flight = find(flights, "STN", "IBZ")
    assert flight.cabin_class is None
    assert flight.raw["Cabin Class"] == "PRIVATE"


def test_a_row_that_cannot_be_parsed_keeps_what_it_had(items):
    unparsed = [i for i in items if isinstance(i, UnparsedEvent)]
    assert len(unparsed) == 1
    assert unparsed[0].partial["flight_date"].isoformat() == "2024-01-01"
    assert unparsed[0].partial["origin"] == "LHR"
    assert "destination" not in unparsed[0].partial
    assert "LHR" in unparsed[0].raw_text


def test_a_non_numeric_flight_number_does_not_parse(importer, sample_flighty_path):
    """TIM sends the number as an integer and fails a whole batch over one bad
    entry, so a number it cannot take is not a successful parse."""
    lines = sample_flighty_path.read_text().splitlines(keepends=True)
    lines[1] = lines[1].replace(",8001,", ",N/A,")
    items = list(importer.parse(lines))
    assert isinstance(items[0], UnparsedEvent)
    assert items[0].partial["flight_number"] == "N/A"


def test_a_row_that_does_not_parse_still_gets_an_iata_code(importer, sample_flighty_path):
    """atdr/contrail#191: kept as ICAO, the airline is one Passport counts apart
    from its own other flights. An unknown code is kept as the export has it."""
    known = edited(sample_flighty_path, **{"Flight": "12A"})
    unknown = edited(sample_flighty_path, **{"Flight": "12A", "Airline": "ALB"})

    def carrier(lines):
        return next(
            i.partial["carrier_code"]
            for i in importer.parse(lines)
            if isinstance(i, UnparsedEvent) and i.partial["flight_number"] == "12A"
        )

    assert carrier(known) == "BA"
    assert carrier(unknown) == "ALB"


def test_the_icao_code_is_kept_whether_or_not_the_row_parses(importer, sample_flighty_path):
    def first(**cells):
        return next(iter(importer.parse(edited(sample_flighty_path, row=1, **cells))))

    assert first(Airline="QFA").carrier_icao_code == "QFA"
    assert first(Airline="qfa").carrier_icao_code == "QFA"
    assert first(Airline="QFA", Flight="12A").partial["carrier_icao_code"] == "QFA"
    # Not the form of an ICAO code, so not stored as one.
    assert first(Airline="QF").carrier_icao_code is None
    assert "carrier_icao_code" not in first(Airline="", Flight="12A").partial


def test_a_stored_unparsed_row_gets_its_iata_code():
    """Only Flighty's unparsed rows: nothing else was stored with an ICAO code."""
    from contrail.importers.flighty_csv import migrate_carrier_codes

    def stored(code, source="flighty_csv", method="unparsed"):
        return {"source": source, "emissions_source": method, "carrier_code": code}

    rows = [
        stored("TOM"),
        stored("BY"),
        stored("ALB"),  # not in the table
        stored(""),
        stored("TOM", method="typical_route_average"),
        stored("TOM", source="openflights_csv"),
    ]

    migrated, corrected = migrate_carrier_codes(rows)

    assert [r["carrier_code"] for r in migrated] == ["BY", "BY", "ALB", "", "TOM", "TOM"]
    assert corrected == 1
    assert [r.get("carrier_icao_code") for r in migrated] == ["TOM", None, None, None, None, None]
    assert rows[0]["carrier_code"] == "TOM"  # the snapshot must still differ
    assert migrate_carrier_codes(migrated) == (migrated, 0)


def test_an_invalid_date_falls_back_to_the_departure(importer, sample_flighty_path):
    """The scheduled departure still supplies the local flight date when the
    redundant Date column is malformed."""
    lines = edited(sample_flighty_path, **{"Date": "not-a-date"})

    assert only_sfo(importer, lines).flight_date.isoformat() == "2019-05-17"


def test_a_missing_flighty_id_gets_a_stable_content_id(importer, sample_flighty_path):
    """A row without Flighty's UUID still needs a repeatable nonempty key, or
    separate flights mask one another and every sync imports them again."""
    lines = edited(sample_flighty_path, **{"Flight Flighty ID": ""})

    assert only_sfo(importer, lines).source_id == "row:2019-05-17:SFO-LHR"


@pytest.mark.parametrize(
    "correction",
    [{"Flight": "287"}, {"Airline": "VIR"}, {"Cabin Class": "FIRST"}, {"Flight": "0286"}],
)
def test_correcting_a_row_without_an_id_keeps_its_key(importer, sample_flighty_path, correction):
    """atdr/contrail#89: the key is date and route only, so fixing the number or
    the airline, or Flighty stripping a leading zero, does not re-key the row.
    For an unparsed row a new key would be a second row."""
    lines = edited(sample_flighty_path, **{"Flight Flighty ID": "", **correction})

    assert only_sfo(importer, lines).source_id == "row:2019-05-17:SFO-LHR"


def test_an_unparsed_row_without_an_id_is_keyed_on_date_and_route(importer, sample_flighty_path):
    lines = edited(sample_flighty_path, **{"Flight Flighty ID": "", "Flight": "714K"})
    unparsed = [i for i in importer.parse(lines) if isinstance(i, UnparsedEvent)]

    assert [e.source_id for e in unparsed if e.source_id.startswith("row:")] == [
        "row:2019-05-17:SFO-LHR"
    ]


def test_the_same_route_twice_without_ids_is_numbered_in_departure_order(
    importer, sample_flighty_path
):
    """Mirrors openflights_csv: `#2` onwards, by departure rather than file
    order, so moving a row in the file does not swap the keys."""
    rows = list(csv.reader(sample_flighty_path.read_text().splitlines()))
    header, sfo = rows[0], rows[2]
    at = {column: header.index(column) for column in header}

    evening = list(sfo)
    evening[at["Flight Flighty ID"]] = ""
    evening[at["Flight"]] = "284"
    evening[at["Gate Departure (Scheduled)"]] = "2019-05-17T21:00"
    morning = list(sfo)
    morning[at["Flight Flighty ID"]] = ""
    morning[at["Gate Departure (Scheduled)"]] = "2019-05-17T08:00"

    out = io.StringIO()
    csv.writer(out, lineterminator="\n").writerows([header, evening, morning])
    parsed = list(importer.parse(out.getvalue().splitlines(keepends=True)))

    assert [(f.flight_number, f.source_id) for f in parsed] == [
        ("284", "row:2019-05-17:SFO-LHR#2"),
        ("286", "row:2019-05-17:SFO-LHR"),
    ]


def test_a_row_without_an_id_or_a_route_keeps_the_legible_fallback(importer, sample_flighty_path):
    """Nothing stable to key on, so every legible column, as before."""
    lines = edited(sample_flighty_path, **{"Flight Flighty ID": "", "To": ""})
    unparsed = [i for i in importer.parse(lines) if isinstance(i, UnparsedEvent)]

    assert [e.source_id for e in unparsed if e.source_id.startswith("row:")] == [
        "row:2019-05-17-BAW-286-SFO-?"
    ]


def test_old_fallback_keys_are_migrated_to_date_and_route():
    """The transition: a row stored under the old key would otherwise be
    reported under a new one once, and an unparsed row duplicated."""
    from contrail.importers.flighty_csv import migrate_fallback_keys

    rows = [
        {"source": "flighty_csv", "source_id": "row:2019-05-17-BAW-286-sfo-LHR"},
        {
            "source": "tripit_ical",
            "source_id": "t",
            "also_seen_as": "flighty_csv:row:2019-05-17-BAW-286-sfo-LHR",
        },
        {"source": "flighty_csv", "source_id": "row:2019-05-17-BAW-286-SFO-?"},
        {"source": "flighty_csv", "source_id": "uuid-1"},
        {"source": "openflights_csv", "source_id": "row:2019-05-17-BAW-286-SFO-LHR"},
    ]

    migrated = migrate_fallback_keys(rows)

    assert [r["source_id"] for r in migrated] == [
        "row:2019-05-17:SFO-LHR",
        "t",
        "row:2019-05-17-BAW-286-SFO-?",  # no route: the fallback is unchanged
        "uuid-1",
        "row:2019-05-17-BAW-286-SFO-LHR",  # another importer's key is not Flighty's
    ]
    assert migrated[1]["also_seen_as"] == "flighty_csv:row:2019-05-17:SFO-LHR"
    assert migrate_fallback_keys(migrated) == migrated


def test_old_keys_sharing_a_date_and_route_are_left_alone():
    """Which one is `#2` depends on departure order in the export, which the
    stored rows cannot always say, so an ambiguous pair keeps its old keys."""
    from contrail.importers.flighty_csv import migrate_fallback_keys

    rows = [
        {"source": "flighty_csv", "source_id": "row:2019-05-17-BAW-286-SFO-LHR"},
        {"source": "flighty_csv", "source_id": "row:2019-05-17-BAW-284-SFO-LHR"},
        {"source": "flighty_csv", "source_id": "row:2019-05-18-BAW-286-SFO-LHR"},
        {"source": "flighty_csv", "source_id": "row:2019-05-18:SFO-LHR"},
    ]

    assert migrate_fallback_keys(rows) == rows


# -- identity -----------------------------------------------------------------


def test_legs_of_one_flight_number_stay_separate(flights):
    """BA16 flies SYD-SIN-LHR. Two legs, two cabins, two emissions figures — so
    two identities. Matching on the flight number would fold them into one."""
    first = find(flights, "SYD", "SIN")
    second = find(flights, "SIN", "LHR")

    assert first.flight_number == second.flight_number == "16"
    assert first.identity != second.identity
    assert (first.cabin_class, second.cabin_class) == ("business", "first")


def test_a_codeshare_listed_twice_shares_one_identity(flights):
    """The same flight under both its marketing and operating number. The
    importer reports both; collapsing them is reconciliation's job."""
    pair = [f for f in flights if f.identity == ("2023-04-02", "LHR", "MAD")]
    assert {f.carrier_code + f.flight_number for f in pair} == {"IB3643", "BA458"}


# -- where the file comes from ------------------------------------------------


def test_accepts_a_directory_and_reads_newest_first(tmp_path, importer, sample_flighty_path):
    """The CLI keeps the first record it sees for a key, so the newest export has
    to come first for it to win. Flighty names exports by date, and a checkout
    gives every file the same mtime, so ordering is by name."""
    rows = list(csv.DictReader(sample_flighty_path.open()))
    header = ",".join(rows[0]) + "\n"

    def export(name, cabin):
        row = {**rows[0], "Cabin Class": cabin}
        (tmp_path / name).write_text(header + ",".join(row.values()) + "\n")

    export("FlightyExport-2024-01-01.csv", "ECONOMY")
    export("FlightyExport-2026-01-01.csv", "FIRST")

    found = list(importer.fetch({"path": str(tmp_path)}))
    assert [f.cabin_class for f in found] == ["first", "economy"]


def test_accepts_a_glob(tmp_path, importer, sample_flighty_path):
    (tmp_path / "FlightyExport-2026-01-01.csv").write_text(sample_flighty_path.read_text())
    found = list(importer.fetch({"path": str(tmp_path / "Flighty*.csv")}))
    assert len(found) == 11


def test_an_empty_directory_yields_nothing(tmp_path, importer):
    """What makes the contrail-gh template's empty flighty/ inert rather than an
    error on every scheduled run."""
    assert list(importer.fetch({"path": str(tmp_path)})) == []
    assert list(export_files(str(tmp_path))) == []


def test_fetch_can_override_airline_lookup(tmp_path, importer):
    """The per-source switch must reach the resolver even when an empty export
    directory gives the importer no rows to resolve."""
    assert importer.resolver.lookup is False

    assert list(importer.fetch({"path": str(tmp_path), "airline_lookup": True})) == []
    assert importer.resolver.lookup is True


def test_a_path_that_matches_nothing_warns_rather_than_failing(tmp_path, importer, capsys):
    """An export arrives by hand, so "not there yet" is ordinary. Raising would
    let one unconfigured source take down a sync with a good TripIt feed in it."""
    assert list(importer.fetch({"path": str(tmp_path / "nope" / "*.csv")})) == []
    assert "No Flighty export found" in capsys.readouterr().err


def test_a_missing_path_and_an_empty_directory_behave_alike(tmp_path, importer, capsys):
    assert list(importer.fetch({"path": str(tmp_path)})) == []
    empty_dir = capsys.readouterr().err
    assert list(importer.fetch({"path": str(tmp_path / "gone")})) == []
    assert bool(empty_dir) == bool(capsys.readouterr().err)


def test_a_source_without_a_path_is_an_error(importer):
    with pytest.raises(ValueError, match="needs a 'path'"):
        list(importer.fetch({}))


def test_export_files_sorts_newest_first(tmp_path):
    for name in ("FlightyExport-2024-05-01.csv", "FlightyExport-2026-08-15.csv"):
        (tmp_path / name).touch()
    assert [p.name for p in export_files(str(tmp_path))] == [
        "FlightyExport-2026-08-15.csv",
        "FlightyExport-2024-05-01.csv",
    ]


def test_an_export_found_vouches_and_no_export_does_not(tmp_path, importer, sample_flighty_path):
    """atdr/contrail#105: a path matching no file is the state the old guard was
    written for, so it vouches for nothing; an export found does."""
    assert list(importer.fetch({"path": str(tmp_path)})) == []
    assert importer.vouched is False

    list(importer.fetch({"path": str(sample_flighty_path)}))
    assert importer.vouched is True


# -- review of atdr/contrail#126 ----------------------------------------------


def sfo_rows(sample_flighty_path, *departures, **cells):
    """The fixture's SFO-LHR row once per departure, each without a Flighty ID."""
    rows = list(csv.reader(sample_flighty_path.read_text().splitlines()))
    header, sfo = rows[0], rows[2]
    at = {column: header.index(column) for column in header}
    out = []
    for departure in departures:
        copy = list(sfo)
        copy[at["Flight Flighty ID"]] = ""
        copy[at["Gate Departure (Scheduled)"]] = departure
        for column, value in cells.items():
            copy[at[column]] = value
        out.append(copy)
    return header, out


def write_export(path, header, rows):
    with open(path, "w", newline="") as f:
        csv.writer(f, lineterminator="\n").writerows([header, *rows])


def test_numbering_is_consistent_across_exports(tmp_path, importer, sample_flighty_path):
    """An older export lists morning and evening, a newer one only the evening.
    Numbered per file, the evening took the morning's key in the newer export,
    and keeping the newest reading of each key dropped the morning flight."""
    header, (morning, evening) = sfo_rows(
        sample_flighty_path, "2019-05-17T08:00", "2019-05-17T21:00"
    )
    write_export(tmp_path / "FlightyExport-2019-06-01.csv", header, [morning, evening])
    write_export(tmp_path / "FlightyExport-2019-07-01.csv", header, [evening])

    from contrail.cli import _dedup

    kept = _dedup(importer.fetch({"path": str(tmp_path)}))

    assert {k: f.departure_time.hour for k, f in kept.items() if "SFO-LHR" in k} == {
        "flighty_csv:row:2019-05-17:SFO-LHR": 8,
        "flighty_csv:row:2019-05-17:SFO-LHR#2": 21,
    }


def test_a_codeshare_listed_twice_without_ids_keeps_two_keys(importer, sample_flighty_path):
    header, rows = sfo_rows(sample_flighty_path, "2019-05-17T08:00", "2019-05-17T08:00")
    out = io.StringIO()
    csv.writer(out, lineterminator="\n").writerows([header, *rows])

    keys = [i.source_id for i in importer.parse(out.getvalue().splitlines(keepends=True))]

    assert keys == ["row:2019-05-17:SFO-LHR", "row:2019-05-17:SFO-LHR#2"]


def test_numbering_reads_the_first_departure_that_parses(importer, sample_flighty_path):
    """An unparseable scheduled cell sends the departure to the next column, and
    the numbering has to follow the same departure the record carries."""
    header, rows = sfo_rows(sample_flighty_path, "0 garbage", "2019-05-17T12:00")
    at = header.index("Take off (Scheduled)")
    rows[0][at] = "2019-05-17T21:00"  # the departure the first record carries
    out = io.StringIO()
    csv.writer(out, lineterminator="\n").writerows([header, *rows])

    parsed = list(importer.parse(out.getvalue().splitlines(keepends=True)))

    assert [(f.departure_time.hour, f.source_id) for f in parsed] == [
        (21, "row:2019-05-17:SFO-LHR#2"),
        (12, "row:2019-05-17:SFO-LHR"),
    ]


def test_a_key_only_in_also_seen_as_is_migrated():
    """Collapsing makes Flighty's key an alias on another source's row; that link
    has to follow the key, or it points at nothing once the export re-keys."""
    from contrail.importers.flighty_csv import migrate_fallback_keys

    rows = [
        {
            "source": "tripit_ical",
            "source_id": "t",
            "also_seen_as": "flighty_csv:row:2019-05-17-BAW-286-SFO-LHR",
        }
    ]

    assert migrate_fallback_keys(rows)[0]["also_seen_as"] == "flighty_csv:row:2019-05-17:SFO-LHR"


def test_a_new_format_alias_blocks_a_colliding_migration():
    from contrail.importers.flighty_csv import migrate_fallback_keys

    rows = [
        {"source": "flighty_csv", "source_id": "row:2019-05-17-BAW-286-SFO-LHR"},
        {
            "source": "tripit_ical",
            "source_id": "t",
            "also_seen_as": "flighty_csv:row:2019-05-17:SFO-LHR",
        },
    ]

    assert migrate_fallback_keys(rows) == rows


def test_an_impossible_date_is_not_migrated():
    """The importer cannot parse 2019-02-30, so it keeps emitting the old key."""
    from contrail.importers.flighty_csv import migrate_fallback_keys

    rows = [{"source": "flighty_csv", "source_id": "row:2019-02-30-BAW-286-SFO-LHR"}]

    assert migrate_fallback_keys(rows) == rows


def test_rows_with_no_departure_at_all_still_get_their_own_keys(importer, sample_flighty_path):
    header, rows = sfo_rows(sample_flighty_path, "", "", **{"Gate Arrival (Scheduled)": ""})
    out = io.StringIO()
    csv.writer(out, lineterminator="\n").writerows([header, *rows])

    keys = [i.source_id for i in importer.parse(out.getvalue().splitlines(keepends=True))]

    assert keys == ["row:2019-05-17:SFO-LHR", "row:2019-05-17:SFO-LHR#2"]


# -- a flight edited in Flighty loses fields in the export (atdr/contrail#132) -

EDIT_HEADER = [
    "Date",
    "Airline",
    "Flight",
    "From",
    "To",
    "Canceled",
    "Gate Departure (Scheduled)",
    "Gate Arrival (Scheduled)",
    "PNR",
    "Seat",
    "Seat Type",
    "Cabin Class",
    "Flight Reason",
    "Flight Flighty ID",
]


def edit_row(flight_id="", departure="2020-07-19T07:00", number="6157", **cells):
    """BRS-GVA on 2020-07-19, blank in every column an edit blanks."""
    row = {
        "Date": "2020-07-19",
        "Airline": "EZY",
        "Flight": number,
        "From": "BRS",
        "To": "GVA",
        "Canceled": "false",
        "Gate Departure (Scheduled)": departure,
        "Gate Arrival (Scheduled)": "",
        "Flight Flighty ID": flight_id,
    }
    return [{**row, **cells}.get(column, "") for column in EDIT_HEADER]


BEFORE_EDIT = {
    "PNR": "ABC123",
    "Seat": "1A",
    "Seat Type": "WINDOW",
    "Cabin Class": "BUSINESS",
    "Flight Reason": "LEISURE",
}


def fetch_exports(tmp_path, importer, *exports):
    """Write each export, oldest first, dated a month apart, and read them back."""
    for month, rows in enumerate(exports, 1):
        write_export(tmp_path / f"FlightyExport-2026-{month:02d}-01.csv", EDIT_HEADER, rows)
    return list(importer.fetch({"path": str(tmp_path)}))


def test_an_edited_flight_takes_blank_fields_from_the_export_before_the_edit(
    tmp_path, importer, capsys
):
    """The issue's reproduction: Flighty's edit drops the ID and blanks cabin,
    reason, seat and PNR in the export. The older export still holds them."""
    items = fetch_exports(
        tmp_path,
        importer,
        [edit_row("uuid-1", Canceled="true", **BEFORE_EDIT)],
        [edit_row()],
    )

    (flight,) = items
    assert flight.source_id == "row:2020-07-19:BRS-GVA"
    assert (flight.cabin_class, flight.flight_reason) == ("business", "leisure")
    assert [flight.raw[c] for c in ("PNR", "Seat", "Seat Type")] == ["ABC123", "1A", "WINDOW"]
    # Every other fact follows the newest export: the edit is what corrected it.
    assert flight.cancelled is False
    # The older reading is not yielded on its own, but its key stays joinable.
    assert flight.also_seen == ["flighty_csv:uuid-1"]
    err = capsys.readouterr().err
    assert "1 flight edited in Flighty lost PNR, Seat, Seat Type, Cabin Class, Flight Reason" in err
    assert "keep the older export" in err


def test_each_field_comes_from_the_newest_export_that_has_it(tmp_path, importer):
    items = fetch_exports(
        tmp_path,
        importer,
        [edit_row("uuid-1", **BEFORE_EDIT)],
        [edit_row("uuid-1", **{**BEFORE_EDIT, "Seat": "2B", "PNR": ""})],
        [edit_row(**{"Cabin Class": "ECONOMY"})],
    )

    (flight,) = items
    assert (flight.raw["Seat"], flight.raw["PNR"]) == ("2B", "ABC123")
    # A field the edited row states is its own, never replaced.
    assert flight.cabin_class == "economy"


def test_every_export_after_the_edit_is_filled(tmp_path, importer):
    """Two exports since the edit, both blank: the older of them is filled as
    well. Only the newest, the reading the CLI keeps, carries the old ID."""
    items = fetch_exports(
        tmp_path, importer, [edit_row("uuid-1", **BEFORE_EDIT)], [edit_row()], [edit_row()]
    )

    assert [(i.cabin_class, i.also_seen) for i in items] == [
        ("business", ["flighty_csv:uuid-1"]),
        ("business", []),
    ]


def test_a_flight_that_keeps_its_id_follows_the_newest_export(tmp_path, importer, capsys):
    """The narrower trigger from the issue: only the edit drops the ID, so a
    field cleared on a flight that kept its ID was cleared on purpose."""
    items = fetch_exports(
        tmp_path, importer, [edit_row("uuid-1", **BEFORE_EDIT)], [edit_row("uuid-1")]
    )

    assert [(i.cabin_class, i.flight_reason) for i in items] == [
        (None, None),
        ("business", "leisure"),
    ]
    assert "edited in Flighty" not in capsys.readouterr().err


def test_a_flight_that_never_had_an_id_follows_the_newest_export(tmp_path, importer):
    items = fetch_exports(tmp_path, importer, [edit_row(**BEFORE_EDIT)], [edit_row()])

    assert [i.cabin_class for i in items] == [None, "business"]
    assert all(i.also_seen == [] for i in items)


@pytest.mark.parametrize(
    "after",
    [
        pytest.param(edit_row(departure="2020-07-19T19:00"), id="another departure"),
        pytest.param(edit_row(departure="", number="6158"), id="no time, another number"),
        pytest.param(edit_row(number="6157K"), id="a row that does not parse"),
    ],
)
def test_a_row_that_may_be_another_flight_takes_nothing(tmp_path, importer, after):
    items = fetch_exports(tmp_path, importer, [edit_row("uuid-1", **BEFORE_EDIT)], [after])

    assert len(items) == 2
    assert all(i.also_seen == [] for i in items)


def test_without_a_time_the_number_pairs_the_edit(tmp_path, importer):
    """Flighty strips a leading zero, which is no reason to miss the edit."""
    items = fetch_exports(
        tmp_path,
        importer,
        [edit_row("uuid-1", departure="", number="0617", **BEFORE_EDIT)],
        [edit_row(departure="", number="617")],
    )

    (flight,) = items
    assert flight.cabin_class == "business"


def test_two_candidates_for_one_edit_take_nothing(tmp_path, importer):
    """A codeshare listed twice at the departure: which row is the edit is a
    guess, so neither takes the older fields."""
    items = fetch_exports(
        tmp_path,
        importer,
        [edit_row("uuid-1", **BEFORE_EDIT)],
        [edit_row(), edit_row(number="1234")],
    )

    assert len(items) == 3
    assert all(i.also_seen == [] for i in items)


def test_only_the_edited_flight_of_two_on_one_day_is_filled(tmp_path, importer):
    """Two flights on one route and day, only the evening one edited. The
    morning keeps its ID in the newest export, so it is no candidate."""
    morning = {"departure": "2020-07-19T07:00", "number": "6157"}
    evening = {"departure": "2020-07-19T19:00", "number": "6159"}
    items = fetch_exports(
        tmp_path,
        importer,
        [
            edit_row("uuid-m", **morning, **{"Cabin Class": "ECONOMY"}),
            edit_row("uuid-e", **evening, **BEFORE_EDIT),
        ],
        [edit_row("uuid-m", **morning, **{"Cabin Class": "ECONOMY"}), edit_row(**evening)],
    )

    from contrail.cli import _dedup

    kept = _dedup(items).values()
    assert sorted((i.source_id, i.cabin_class, tuple(i.also_seen)) for i in kept) == [
        ("row:2020-07-19:BRS-GVA", "business", ("flighty_csv:uuid-e",)),
        ("uuid-m", "economy", ()),
    ]


# -- review of atdr/contrail#135 ----------------------------------------------


def test_rows_with_no_date_do_not_pair_across_routes(tmp_path, importer):
    """No Date on either row leaves no date and route to compare, so the
    departure alone would pair two different routes."""
    items = fetch_exports(
        tmp_path,
        importer,
        [edit_row("uuid-1", Date="", **BEFORE_EDIT)],
        [edit_row(Date="", From="LHR", To="JFK")],
    )

    assert len(items) == 2
    assert all(i.also_seen == [] for i in items)


def test_without_a_time_another_airline_is_another_flight(tmp_path, importer):
    """BAW16 and UAL16 on one route and day share a number and nothing else."""
    items = fetch_exports(
        tmp_path,
        importer,
        [edit_row("uuid-1", departure="", number="16", Airline="BAW", **BEFORE_EDIT)],
        [edit_row(departure="", number="16", Airline="UAL")],
    )

    assert len(items) == 2
    assert all(i.also_seen == [] for i in items)


def test_an_edit_matched_only_in_a_reading_dedup_drops_keeps_the_old_id(tmp_path, importer):
    """The newest export lists two rows at the departure, so its edit is
    ambiguous. The middle export's match is dropped under the newest row's key,
    so the old ID has to stay readable or the cabin and the link are lost."""
    from contrail.cli import _dedup

    items = fetch_exports(
        tmp_path,
        importer,
        [edit_row("uuid-1", **BEFORE_EDIT)],
        [edit_row()],
        [edit_row(), edit_row(number="1234")],
    )

    kept = _dedup(items)
    assert "flighty_csv:uuid-1" in kept
    assert kept["flighty_csv:uuid-1"].cabin_class == "business"


def test_no_warning_once_the_newest_export_has_the_fields_again(tmp_path, importer, capsys):
    items = fetch_exports(
        tmp_path,
        importer,
        [edit_row("uuid-1", **BEFORE_EDIT)],
        [edit_row()],
        [edit_row(**BEFORE_EDIT)],
    )

    # The older copy after the edit is still filled.
    assert [i.cabin_class for i in items] == ["business", "business"]
    assert "edited in Flighty" not in capsys.readouterr().err
