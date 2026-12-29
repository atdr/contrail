"""End-to-end tests for the CLI, with the emissions provider mocked out."""

import csv
import json
import pathlib
from dataclasses import replace
from datetime import UTC, date, datetime
from unittest.mock import patch

import pytest
import requests

from contrail.cli import (
    _collapse,
    _describe,
    _dry_run_report,
    _now,
    _through_conflicts,
    main,
    reconcile,
)
from contrail.models import EmissionsResult, FlightRecord, UnparsedEvent
from contrail.schema import CSV_FIELDS
from contrail.storage import LocalCSVStorage, total_kg

# Captured at import, before the autouse fixture below replaces the module
# attribute: `_now` exists to be monkeypatched, so this is the only handle on
# the real one.
REAL_NOW = _now


class FakeProvider:
    """Stands in for TIM: prices everything as exact, and counts what it was asked."""

    id = "fake"
    seen: list = []

    def __init__(self, api_key):
        self.api_key = api_key

    def compute(self, flights, now=None):
        FakeProvider.seen = list(flights)
        return {
            f.key: EmissionsResult(
                method="exact",
                model_version="1",
                grams_first=400000,
                grams_business=300000,
                grams_premium_economy=200000,
                grams_economy=100000,
            )
            for f in flights
        }

    RAW = {"stub": True}


@pytest.fixture(autouse=True)
def reset_provider():
    FakeProvider.seen = []


# Pinned so the suite doesn't quietly start failing once the fixture's dates
# fall into the past: the open/frozen boundary is a comparison against now.
FROZEN_NOW = datetime(2026, 8, 14, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def frozen_clock(monkeypatch):
    monkeypatch.setattr("contrail.cli._now", lambda: FROZEN_NOW)


@pytest.fixture
def env(tmp_path, sample_feed_path, monkeypatch):
    """A working configuration pointing at the fixture feed."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TRIPIT_ICAL_URL", str(sample_feed_path))
    monkeypatch.setenv("TIM_API_KEY", "test-key")
    return tmp_path


def read_csv(path):
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def run_sync(args):
    with patch("contrail.cli.get_provider", return_value=FakeProvider):
        return main(args)


def test_sync_writes_the_default_csv_in_the_cwd(env):
    """Unconfigured beyond the two secrets, `contrail sync` must just work."""
    assert run_sync(["sync"]) == 0

    rows = read_csv(env / "flight_emissions.csv")
    assert len(rows) == 6  # 5 parsed flights + 1 unparsed event
    assert rows[0]["flight_date"] <= rows[-1]["flight_date"]  # sorted by date


def test_sync_prices_flights_and_reports_a_total(env):
    run_sync(["sync", "--csv-path", "out.csv"])
    rows = read_csv(env / "out.csv")

    priced = [r for r in rows if r["emissions_source"] == "exact"]
    assert len(priced) == 5
    assert all(r["emissions_kg_economy"] == "100.0" for r in priced)
    assert all(r["emissions_kg_actual"] == "100.0" for r in priced)  # economy fallback
    assert total_kg(rows) == 500.0
    # The total is reported, never stored.
    assert "cumulative_kg_actual" not in rows[0]


def test_codeshare_columns_are_recorded(env):
    """The row records both what was booked and what was actually priced."""
    run_sync(["sync", "--csv-path", "out.csv"])
    rows = read_csv(env / "out.csv")

    codeshare = next(r for r in rows if r["flight_number"] == "999")
    assert codeshare["carrier_code"] == "YY"  # as booked
    assert codeshare["operating_carrier_code"] == "XX"
    assert codeshare["operating_flight_number"] == "456"

    direct = next(r for r in rows if r["flight_number"] == "123")
    assert direct["operating_carrier_code"] == "XX"


def test_unparsed_rows_are_written_with_their_raw_text(env):
    run_sync(["sync", "--csv-path", "out.csv"])
    rows = read_csv(env / "out.csv")

    unparsed = next(r for r in rows if r["emissions_source"] == "unparsed")
    assert unparsed["flight_date"] == "2026-07-22"  # partial date kept it in sequence
    assert unparsed["emissions_kg_actual"] == ""
    assert "QWERTY" in unparsed["raw_summary"]


def test_second_run_adds_nothing(env, capsys):
    run_sync(["sync", "--csv-path", "out.csv"])
    before = (env / "out.csv").read_text()

    assert run_sync(["sync", "--csv-path", "out.csv"]) == 0
    assert "already up to date" in capsys.readouterr().out
    assert (env / "out.csv").read_text() == before  # byte-identical


def test_hand_edits_are_picked_up_on_a_later_run(env):
    """The README promises a hand-filled figure reaches the total on the next
    sync. That run finds no new flights, so it must still recompute and save."""
    run_sync(["sync", "--csv-path", "out.csv"])

    rows = read_csv(env / "out.csv")
    unparsed_index = next(i for i, r in enumerate(rows) if r["emissions_source"] == "unparsed")
    rows[unparsed_index]["emissions_kg_economy"] = "250.0"
    with open(env / "out.csv", "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

    assert run_sync(["sync", "--csv-path", "out.csv"]) == 0

    updated = read_csv(env / "out.csv")
    assert updated[unparsed_index]["emissions_kg_actual"] == "250.0"
    assert total_kg(updated) == 750.0  # 500 priced + 250 by hand


def test_an_untouched_rerun_leaves_the_file_alone(env, capsys):
    """Recomputing on every run must not mean rewriting on every run — that
    would produce a daily empty commit in contrail-gh."""
    run_sync(["sync", "--csv-path", "out.csv"])
    before = (env / "out.csv").stat().st_mtime_ns

    run_sync(["sync", "--csv-path", "out.csv"])

    assert (env / "out.csv").stat().st_mtime_ns == before
    assert "already up to date" in capsys.readouterr().out


def test_dry_run_writes_nothing_and_prices_nothing(env, capsys):
    assert run_sync(["sync", "--csv-path", "out.csv", "--dry-run"]) == 0

    assert not (env / "out.csv").exists()
    assert FakeProvider.seen == []
    out = capsys.readouterr().out
    assert "Dry run" in out
    assert "JFK -> LHR" in out


def test_dry_run_does_not_need_an_api_key(env, monkeypatch, capsys):
    """CI runs this against the fixture with no secret available."""
    monkeypatch.delenv("TIM_API_KEY")
    assert main(["sync", "--csv-path", "out.csv", "--dry-run"]) == 0
    assert "Dry run" in capsys.readouterr().out


def test_sync_without_an_api_key_fails_with_a_useful_message(env, monkeypatch, capsys):
    monkeypatch.delenv("TIM_API_KEY")
    assert main(["sync", "--csv-path", "out.csv"]) == 1
    assert "TIM_API_KEY" in capsys.readouterr().err


def test_sync_without_a_source_fails_with_a_useful_message(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("TRIPIT_ICAL_URL", raising=False)
    monkeypatch.setenv("TIM_API_KEY", "test-key")
    assert main(["sync"]) == 1
    assert "TRIPIT_ICAL_URL" in capsys.readouterr().err


def test_multiple_sources_run_in_one_invocation(tmp_path, sample_feed_path, monkeypatch):
    """Two sources feeding one CSV: the same UID from each must not collide or dedup away."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("TRIPIT_ICAL_URL", raising=False)
    monkeypatch.setenv("TIM_API_KEY", "test-key")
    (tmp_path / "config.json").write_text(
        json.dumps(
            {
                "sources": [
                    {"type": "tripit_ical", "url": str(sample_feed_path)},
                    {"type": "tripit_ical", "url": str(sample_feed_path)},
                ]
            }
        )
    )

    run_sync(["sync", "--csv-path", "out.csv"])
    rows = read_csv(tmp_path / "out.csv")
    # Both sources use the same importer id, so the second pass is deduped away.
    assert len(rows) == 6


def test_unknown_importer_type_is_reported(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("TRIPIT_ICAL_URL", raising=False)
    monkeypatch.setenv("TIM_API_KEY", "test-key")
    (tmp_path / "config.json").write_text(json.dumps({"sources": [{"type": "nope"}]}))

    assert main(["sync"]) == 1
    err = capsys.readouterr().err
    assert "Unknown importer type" in err
    assert "tripit_ical" in err  # tells you what is available


def test_sources_command_marks_what_is_configured(env, capsys):
    assert main(["sources"]) == 0
    out = capsys.readouterr().out
    assert "tripit_ical      configured" in out
    assert "flighty_csv      not configured" in out


# -- re-sync at the CLI level -------------------------------------------------

FIXTURE_FEED = pathlib.Path(__file__).parent / "fixtures" / "sample_feed.ics"


def doctored_feed(tmp_path, drop_uid=None, drop_all=False):
    """The fixture with one VEVENT removed, or every one of them."""
    kept, block = [], None
    for line in FIXTURE_FEED.read_text().splitlines(keepends=True):
        if line.startswith("BEGIN:VEVENT"):
            block = [line]
            continue
        if block is not None:
            block.append(line)
            if line.startswith("END:VEVENT"):
                text = "".join(block)
                if not drop_all and (drop_uid is None or drop_uid not in text):
                    kept.append(text)
                block = None
            continue
        kept.append(line)  # calendar header/footer

    path = tmp_path / "doctored.ics"
    path.write_text("".join(kept))
    return path


# The fixture's YY999 LHR->CDG departs 2026-09-20, i.e. after "today" (2026-08-14).
UPCOMING_UID = "item-88888888-hhhh@example.invalid"


def test_a_vanished_upcoming_flight_is_cancelled(env, monkeypatch, capsys):
    run_sync(["sync", "--csv-path", "out.csv"])
    before_total = total_kg(read_csv(env / "out.csv"))

    monkeypatch.setenv("TRIPIT_ICAL_URL", str(doctored_feed(env, drop_uid=UPCOMING_UID)))
    assert run_sync(["sync", "--csv-path", "out.csv"]) == 0

    rows = read_csv(env / "out.csv")
    gone = next(r for r in rows if r["source_id"] == UPCOMING_UID)
    assert gone["status"] == "cancelled"
    assert gone["emissions_kg_actual"] == ""  # out of the total
    assert gone["emissions_kg_economy"] == "100.0"  # but recoverable
    assert total_kg(rows) == before_total - 100.0
    assert "marking cancelled" in capsys.readouterr().out


def test_a_restored_flight_returns_to_the_total(env, monkeypatch):
    run_sync(["sync", "--csv-path", "out.csv"])
    full_total = total_kg(read_csv(env / "out.csv"))

    monkeypatch.setenv("TRIPIT_ICAL_URL", str(doctored_feed(env, drop_uid=UPCOMING_UID)))
    run_sync(["sync", "--csv-path", "out.csv"])
    monkeypatch.setenv("TRIPIT_ICAL_URL", str(FIXTURE_FEED))  # back to the real feed
    assert run_sync(["sync", "--csv-path", "out.csv"]) == 0

    rows = read_csv(env / "out.csv")
    back = next(r for r in rows if r["source_id"] == UPCOMING_UID)
    assert back["status"] == ""
    assert total_kg(rows) == full_total


def test_a_departed_flight_leaving_the_feed_is_left_alone(env, monkeypatch):
    """The fixture's XX123 is in the past; TripIt drops old trips routinely."""
    run_sync(["sync", "--csv-path", "out.csv"])
    past_uid = "item-11111111-aaaa@example.invalid"

    monkeypatch.setenv("TRIPIT_ICAL_URL", str(doctored_feed(env, drop_uid=past_uid)))
    run_sync(["sync", "--csv-path", "out.csv"])

    rows = read_csv(env / "out.csv")
    still_there = next(r for r in rows if r["source_id"] == past_uid)
    assert still_there["status"] == ""
    assert still_there["emissions_kg_actual"] == "100.0"


def test_a_feed_that_is_not_a_calendar_refuses_to_cancel_anything(env, monkeypatch, capsys):
    """A body that does not parse as a calendar vouches for nothing: a broken
    feed, not a cancelled life."""
    run_sync(["sync", "--csv-path", "out.csv"])
    before = (env / "out.csv").read_text()

    broken = env / "broken.ics"
    broken.write_text("BEGIN:VEVENT\r\nEND:VEVENT\r\n")
    monkeypatch.setenv("TRIPIT_ICAL_URL", str(broken))
    assert main(["sync", "--csv-path", "out.csv"]) == 1

    assert (env / "out.csv").read_text() == before
    assert "Refusing to cancel" in capsys.readouterr().err


def test_cancelling_the_last_trip_in_the_feed_is_recorded(env, monkeypatch, capsys):
    """atdr/contrail#105. The feed is a valid calendar with no flights left in
    it: the fixture's two upcoming flights were called off, a return trip."""
    run_sync(["sync", "--csv-path", "out.csv"])
    before_total = total_kg(read_csv(env / "out.csv"))

    monkeypatch.setenv("TRIPIT_ICAL_URL", str(doctored_feed(env, drop_all=True)))
    assert run_sync(["sync", "--csv-path", "out.csv"]) == 0

    rows = read_csv(env / "out.csv")
    assert sorted(r["flight_date"] for r in rows if r["status"] == "cancelled") == [
        "2026-09-20",
        "2026-11-18",
    ]
    assert total_kg(rows) == before_total - 200.0
    assert "marking cancelled" in capsys.readouterr().out


def add_upcoming_row(path, source_id="extra-upcoming"):
    rows = read_csv(path)
    extra = {**next(r for r in rows if r["source_id"] == UPCOMING_UID), "source_id": source_id}
    extra["flight_date"], extra["departure_time"] = "2026-10-01", "2026-10-01T07:30:00+00:00"
    with open(path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows([*rows, extra])


def test_an_empty_calendar_cancelling_too_much_refuses(env, monkeypatch, capsys):
    """A revoked feed URL might return a valid empty calendar. More upcoming
    flights than the cap from a source that returned nothing is refused, as
    before, and the message names the way through."""
    run_sync(["sync", "--csv-path", "out.csv"])
    add_upcoming_row(env / "out.csv")
    before = (env / "out.csv").read_text()

    monkeypatch.setenv("TRIPIT_ICAL_URL", str(doctored_feed(env, drop_all=True)))
    assert main(["sync", "--csv-path", "out.csv"]) == 1

    assert (env / "out.csv").read_text() == before
    err = capsys.readouterr().err
    assert "would cancel 3 upcoming flight(s)" in err
    assert "--force" in err


def test_force_lets_an_empty_calendar_cancel_them_all(env, monkeypatch):
    run_sync(["sync", "--csv-path", "out.csv"])
    add_upcoming_row(env / "out.csv")

    monkeypatch.setenv("TRIPIT_ICAL_URL", str(doctored_feed(env, drop_all=True)))
    assert run_sync(["sync", "--csv-path", "out.csv", "--force"]) == 0

    assert len([r for r in read_csv(env / "out.csv") if r["status"] == "cancelled"]) == 3


def test_a_dry_run_says_a_real_sync_would_refuse(env, monkeypatch, capsys):
    run_sync(["sync", "--csv-path", "out.csv"])
    add_upcoming_row(env / "out.csv")

    monkeypatch.setenv("TRIPIT_ICAL_URL", str(doctored_feed(env, drop_all=True)))
    assert run_sync(["sync", "--csv-path", "out.csv", "--dry-run"]) == 0

    assert "A real sync would refuse" in capsys.readouterr().err


def test_a_quiet_stretch_is_a_green_run(env, monkeypatch, capsys):
    """Months without travel empty TripIt's feed. With nothing upcoming stored
    from it, there is nothing to cancel and nothing wrong."""
    monkeypatch.setattr("contrail.cli._now", lambda: datetime(2026, 12, 1, tzinfo=UTC))
    run_sync(["sync", "--csv-path", "out.csv"])  # every fixture flight now past
    before = (env / "out.csv").read_text()

    monkeypatch.setenv("TRIPIT_ICAL_URL", str(doctored_feed(env, drop_all=True)))
    assert run_sync(["sync", "--csv-path", "out.csv"]) == 0

    assert (env / "out.csv").read_text() == before
    assert "Refusing" not in capsys.readouterr().err


def test_a_hand_edited_future_row_is_corrected_back(env):
    """Upcoming rows belong to contrail, so a wrong date is put right."""
    run_sync(["sync", "--csv-path", "out.csv"])
    rows = read_csv(env / "out.csv")
    target = next(i for i, r in enumerate(rows) if r["source_id"] == UPCOMING_UID)
    rows[target]["flight_date"] = "2026-10-01"
    with open(env / "out.csv", "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

    run_sync(["sync", "--csv-path", "out.csv"])

    fixed = next(r for r in read_csv(env / "out.csv") if r["source_id"] == UPCOMING_UID)
    assert fixed["flight_date"] == "2026-09-20"


def test_a_hand_edited_past_row_is_respected(env):
    """Past rows are the user's. contrail must not argue with them."""
    run_sync(["sync", "--csv-path", "out.csv"])
    rows = read_csv(env / "out.csv")
    past_uid = "item-11111111-aaaa@example.invalid"
    target = next(i for i, r in enumerate(rows) if r["source_id"] == past_uid)
    rows[target]["flight_date"] = "2026-03-01"
    with open(env / "out.csv", "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

    run_sync(["sync", "--csv-path", "out.csv"])

    kept = next(r for r in read_csv(env / "out.csv") if r["source_id"] == past_uid)
    assert kept["flight_date"] == "2026-03-01"


def test_dry_run_reports_cancellations_without_writing(env, monkeypatch, capsys):
    run_sync(["sync", "--csv-path", "out.csv"])
    before = (env / "out.csv").read_text()

    monkeypatch.setenv("TRIPIT_ICAL_URL", str(doctored_feed(env, drop_uid=UPCOMING_UID)))
    assert run_sync(["sync", "--csv-path", "out.csv", "--dry-run"]) == 0

    assert (env / "out.csv").read_text() == before
    assert "CANCEL" in capsys.readouterr().out


# -- two sources describing the same flights ---------------------------------

FIXTURE_FLIGHTY = pathlib.Path(__file__).parent / "fixtures" / "sample_flighty.csv"


@pytest.fixture
def both_sources(env, monkeypatch):
    """The iCal feed and the Flighty export, in that order.

    They overlap on one flight: the feed's `XX123 JFK to LHR` departs
    2026-03-05T01:30Z, which is the evening of 2026-03-04 in New York, and the
    export lists a JFK-LHR on that date. The carrier and number differ between
    them on purpose — identity is route and date, not how a source labels it.
    """
    monkeypatch.setenv("FLIGHTY_CSV_PATH", str(FIXTURE_FLIGHTY))
    return env


def test_the_same_flight_from_two_sources_is_one_row(both_sources, capsys):
    assert run_sync(["sync"]) == 0
    rows = read_csv(both_sources / "flight_emissions.csv")

    jfk = [r for r in rows if (r["origin"], r["destination"]) == ("JFK", "LHR")]
    assert len(jfk) == 1
    assert jfk[0]["source"] == "tripit_ical"  # the first source listed owns it
    assert jfk[0]["also_seen_as"] == "flighty_csv:00000000-0000-4000-8000-000000000009"


def test_a_duplicate_backfills_the_owning_row(both_sources):
    """The feed cannot report a cabin; the export can. The row is frozen — the
    flight is months past — and this is the one thing allowed to change on it."""
    run_sync(["sync"])
    rows = read_csv(both_sources / "flight_emissions.csv")
    jfk = next(r for r in rows if r["origin"] == "JFK")

    assert jfk["cabin_class_known"] == "business"
    assert jfk["aircraft_type"] == "Boeing 777-300 ER"
    assert jfk["flight_reason"] == "business"
    # The per-cabin figures were already stored; the cabin decides which counts.
    assert jfk["emissions_kg_actual"] == jfk["emissions_kg_business"] == "300.0"


def test_a_log_from_before_the_icao_column_gains_it_once(both_sources):
    """atdr/contrail#191: the export fills the code on past rows and prices
    nothing again. A second sync then has nothing to write."""
    path = both_sources / "flight_emissions.csv"
    run_sync(["sync"])
    current = read_csv(path)
    old = [{k: v for k, v in r.items() if k != "carrier_icao_code"} for r in current]
    for r in old:
        if (r["source"], r["emissions_source"]) == ("flighty_csv", "unparsed"):
            r["carrier_code"] = "BAW"  # as 0.13 stored it
    write_csv(path, old)

    run_sync(["sync"])

    def settled(rows):
        return [{k: v for k, v in r.items() if k != "sync_timestamp"} for r in rows]

    upgraded = read_csv(path)
    assert settled(upgraded) == settled(current)
    jfk = next(r for r in upgraded if r["origin"] == "JFK")
    assert jfk["source"] == "tripit_ical"
    # The feed calls this one XX, so the export's code is another airline's.
    assert jfk["carrier_icao_code"] == ""
    assert all(r["carrier_icao_code"] for r in upgraded if r["source"] == "flighty_csv")

    before = path.read_bytes()
    run_sync(["sync"])
    assert path.read_bytes() == before


def test_a_duplicate_is_never_priced_again(both_sources):
    run_sync(["sync"])
    assert not [f for f in FakeProvider.seen if f.origin == "JFK" and f.source == "flighty_csv"]


def test_a_codeshare_listed_twice_becomes_one_row(both_sources, capsys):
    """The export has 2023-04-02 LHR-MAD as both IB3643 and BA458 — one flight,
    entered twice. Two rows would count it twice."""
    run_sync(["sync"])
    rows = read_csv(both_sources / "flight_emissions.csv")

    mad = [r for r in rows if r["destination"] == "MAD"]
    assert len(mad) == 1
    assert mad[0]["also_seen_as"] == "flighty_csv:00000000-0000-4000-8000-000000000008"
    # The row kept is the first listed, and it takes what the second knew.
    assert (mad[0]["carrier_code"], mad[0]["flight_number"]) == ("IB", "3643")
    assert mad[0]["cabin_class_known"] == "business"
    assert "matched a flight another source had already reported" in capsys.readouterr().out


def test_legs_of_one_flight_number_stay_two_rows(both_sources):
    """BA16 SYD-SIN-LHR, flown in different cabins. Collapsing them would lose a
    first-class leg and its emissions figure."""
    run_sync(["sync"])
    rows = read_csv(both_sources / "flight_emissions.csv")

    legs = [r for r in rows if r["flight_number"] == "16"]
    assert [(r["origin"], r["destination"]) for r in legs] == [("SYD", "SIN"), ("SIN", "LHR")]
    assert {r["cabin_class_known"] for r in legs} == {"business", "first"}
    assert [r["emissions_kg_actual"] for r in legs] == ["300.0", "400.0"]


def test_a_cancelled_flight_the_source_reports_counts_for_nothing(both_sources):
    run_sync(["sync"])
    rows = read_csv(both_sources / "flight_emissions.csv")

    cancelled = next(r for r in rows if r["destination"] == "EDI")
    assert cancelled["status"] == "cancelled"
    assert cancelled["emissions_kg_actual"] == ""
    assert cancelled["emissions_kg_economy"] == "100.0"  # kept: TIM won't say again


def test_a_second_sync_changes_nothing(both_sources, capsys):
    """Two sources reporting the same flight must not make the file churn."""
    run_sync(["sync"])
    before = (both_sources / "flight_emissions.csv").read_text()

    capsys.readouterr()
    run_sync(["sync"])
    assert (both_sources / "flight_emissions.csv").read_text() == before
    assert "already up to date" in capsys.readouterr().out


def test_an_icao_code_on_a_stored_unparsed_row_is_corrected_once(env, monkeypatch, capsys):
    """atdr/contrail#191: a row 0.13 stored with Flighty's own code is departed,
    so nothing else would ever put it right. Only the code moves."""
    export = env / "FlightyExport-2026-07-01.csv"
    export.write_text(FIXTURE_FLIGHTY.read_text().replace("BAW,286,", "BAW,12A,"))
    monkeypatch.setenv("FLIGHTY_CSV_PATH", str(export))
    log = env / "flight_emissions.csv"
    run_sync(["sync"])
    expected = log.read_text()
    assert ",BA,12A," in expected

    old = expected.replace(",BA,12A,", ",BAW,12A,")
    log.write_text(old)
    capsys.readouterr()
    run_sync(["sync", "--dry-run"])
    assert "1 stored Flighty row(s)" in capsys.readouterr().out
    assert log.read_text() == old

    run_sync(["sync"])
    assert log.read_text() == expected
    assert "1 stored Flighty row(s)" in capsys.readouterr().out

    run_sync(["sync"])
    assert log.read_text() == expected
    assert "stored Flighty row(s)" not in capsys.readouterr().out


def test_a_through_flight_alongside_its_legs_is_reported(env, tmp_path, monkeypatch, capsys):
    """A source that reports BA16 as one SYD-LHR segment describes the same
    journey as the two legs, and nothing matches them up. contrail can't pick a
    winner — the legs were two different cabins, which one row can't express — so
    it says so loudly and keeps both."""
    rows = list(csv.DictReader(FIXTURE_FLIGHTY.open()))
    through = {**rows[4], "To": "LHR", "Flight Flighty ID": "through-1"}
    export = tmp_path / "with-through-flight.csv"
    with open(export, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows([*rows, through])
    monkeypatch.setenv("FLIGHTY_CSV_PATH", str(export))

    assert run_sync(["sync"]) == 0

    err = capsys.readouterr().err
    assert "BA16 on 2022-09-01" in err
    assert "SYD-SIN + SIN-LHR" in err
    assert "counted about twice" in err

    written = read_csv(env / "flight_emissions.csv")
    assert len([r for r in written if r["flight_number"] == "16"]) == 3  # nothing removed


def test_the_dry_run_lists_what_it_would_link(env, monkeypatch, capsys):
    """The link is only visible before it happens, so the dry run has to show it."""
    run_sync(["sync"])  # the feed alone, so the JFK row exists and is owned by it
    monkeypatch.setenv("FLIGHTY_CSV_PATH", str(FIXTURE_FLIGHTY))
    capsys.readouterr()

    run_sync(["sync", "--dry-run"])

    out = capsys.readouterr().out
    assert "LINKED" in out
    assert "already stored as tripit_ical" in out
    assert "fills also_seen_as, cabin_class_known, aircraft_type, flight_reason" in out


def test_adding_an_export_later_fills_in_frozen_rows(env, monkeypatch, capsys):
    """The upgrade path, and the whole point of the feature: a log built from
    TripIt over months has every past row assuming economy. Pointing contrail at
    a Flighty export has to correct them, even though they are frozen."""
    run_sync(["sync"])
    before = read_csv(env / "flight_emissions.csv")
    jfk_before = next(r for r in before if r["origin"] == "JFK")
    assert jfk_before["cabin_class_known"] == ""
    assert jfk_before["emissions_kg_actual"] == "100.0"  # economy, assumed

    monkeypatch.setenv("FLIGHTY_CSV_PATH", str(FIXTURE_FLIGHTY))
    assert run_sync(["sync"]) == 0

    after = read_csv(env / "flight_emissions.csv")
    jfk = next(r for r in after if r["origin"] == "JFK")
    assert jfk["source"] == "tripit_ical"  # still owned by the source that found it
    assert jfk["cabin_class_known"] == "business"
    assert jfk["emissions_kg_actual"] == "300.0"  # a figure it already had
    assert jfk["also_seen_as"] == "flighty_csv:00000000-0000-4000-8000-000000000009"


def test_a_frozen_row_is_not_repriced_when_it_is_filled_in(env, monkeypatch):
    """Filling a blank must not become an excuse to re-ask about a past flight —
    TIM refuses, and the stored figures are all there will ever be."""
    run_sync(["sync"])
    monkeypatch.setenv("FLIGHTY_CSV_PATH", str(FIXTURE_FLIGHTY))
    run_sync(["sync"])

    assert not [f for f in FakeProvider.seen if (f.origin, f.destination) == ("JFK", "LHR")]


def test_the_flighty_id_is_always_reachable_for_a_join(env, monkeypatch):
    """Whichever source owns a row, the Flighty id is in source_id or in
    also_seen_as — which is what the README's join recipe relies on."""
    monkeypatch.setenv("FLIGHTY_CSV_PATH", str(FIXTURE_FLIGHTY))
    run_sync(["sync"])

    rows = read_csv(env / "flight_emissions.csv")
    from_flighty = [
        r for r in rows if r["source"] == "flighty_csv" or "flighty_csv:" in r["also_seen_as"]
    ]
    assert len(from_flighty) == 10  # 9 rows of its own + the one it linked to

    for row in from_flighty:
        keys = f"{row['source']}:{row['source_id']} {row['also_seen_as']}"
        assert "flighty_csv:00000000-0000-4000-8000-" in keys


def test_a_stated_cancellation_survives_being_folded(env, tmp_path, monkeypatch):
    """Which record wins a collapse is decided by config order. That must not be
    what decides whether a called-off flight counts toward the total."""
    rows = list(csv.DictReader(FIXTURE_FLIGHTY.open()))
    # Same flight as the feed's XX123 JFK->LHR, but Flighty says it was cancelled.
    rows[8]["Canceled"] = "true"
    export = tmp_path / "cancelled.csv"
    with open(export, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    monkeypatch.setenv("FLIGHTY_CSV_PATH", str(export))

    run_sync(["sync"])

    jfk = next(r for r in read_csv(env / "flight_emissions.csv") if r["origin"] == "JFK")
    assert jfk["status"] == "cancelled"
    assert jfk["emissions_kg_actual"] == ""


def test_a_settled_rerun_says_nothing_it_did_not_do(both_sources, capsys):
    """Sources overlapping is the steady state, not news. A line per matched
    flight every run would bury whatever actually changed."""
    run_sync(["sync"])
    capsys.readouterr()

    run_sync(["sync"])

    out = capsys.readouterr().out
    assert "already up to date" in out
    assert "gained details" not in out
    assert "matched a flight" not in out
    assert "is the same flight as" not in out  # detail belongs to --dry-run


def test_the_link_is_recorded_on_an_upcoming_flight(env, monkeypatch):
    """The join has to work before departure, not only after. When the stored row
    is owned by a record that got folded in, the surviving record's own key is the
    only new information there is."""
    monkeypatch.delenv("TRIPIT_ICAL_URL")
    monkeypatch.setenv("FLIGHTY_CSV_PATH", str(FIXTURE_FLIGHTY))
    run_sync(["sync"])  # Flighty alone, so it owns every row

    # Now a feed that also reports the upcoming 2026-03-04 JFK->LHR. It is listed
    # first, so it wins the collapse while Flighty still owns the stored row.
    monkeypatch.setenv("TRIPIT_ICAL_URL", str(FIXTURE_FEED))
    run_sync(["sync"])

    rows = read_csv(env / "flight_emissions.csv")
    jfk = next(r for r in rows if (r["origin"], r["destination"]) == ("JFK", "LHR"))
    assert jfk["source"] == "flighty_csv"  # first to find it keeps it
    assert jfk["also_seen_as"] == "tripit_ical:item-11111111-aaaa@example.invalid"


def test_a_through_flight_conflict_survives_a_lower_case_feed(env, tmp_path, monkeypatch, capsys):
    """TripIt's FROM_TO_RE is IGNORECASE. Comparing raw codes against normalized
    rows meant the double-count warning silently never fired."""
    rows = list(csv.DictReader(FIXTURE_FLIGHTY.open()))
    for r in rows[4:6]:  # the two BA16 legs
        r["From"], r["To"] = r["From"].lower(), r["To"].lower()
    through = {**rows[4], "To": "lhr", "Flight Flighty ID": "through-1"}
    export = tmp_path / "lower.csv"
    with open(export, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows([*rows, through])
    monkeypatch.setenv("FLIGHTY_CSV_PATH", str(export))

    run_sync(["sync"])

    assert "counted about twice" in capsys.readouterr().err


# -- the passport command -----------------------------------------------------


def test_passport_writes_a_dashboard_from_the_log(env, capsys):
    run_sync(["sync"])
    capsys.readouterr()

    assert main(["passport"]) == 0

    document = (env / "passport.html").read_text(encoding="utf-8")
    assert "Contrail Passport" in document
    assert '"origin":"JFK"' in document  # the log, embedded rather than linked
    assert "Keep the HTML private" in capsys.readouterr().out


def test_passport_needs_no_source_and_no_api_key(env, monkeypatch):
    """It reads the CSV and nothing else. Requiring the sync configuration would
    stop anyone looking at a log they were handed."""
    run_sync(["sync"])
    monkeypatch.delenv("TRIPIT_ICAL_URL")
    monkeypatch.delenv("TIM_API_KEY")

    assert main(["passport", "--output", "elsewhere/passport.html"]) == 0
    assert (env / "elsewhere" / "passport.html").exists()


def test_passport_without_a_log_says_so(env, capsys):
    assert main(["passport"]) == 1
    assert "not found" in capsys.readouterr().err


def test_passport_of_an_empty_log_says_so(env, capsys):
    run_sync(["sync"])
    header = (env / "flight_emissions.csv").read_text().splitlines()[0]
    (env / "flight_emissions.csv").write_text(header + "\n")

    assert main(["passport"]) == 1
    assert "empty" in capsys.readouterr().err


def test_passport_refuses_to_write_over_the_log(env, capsys):
    """One mistyped --output would destroy years of figures TIM will not re-price."""
    run_sync(["sync"])
    before = read_csv(env / "flight_emissions.csv")

    assert main(["passport", "--output", "flight_emissions.csv"]) == 1

    assert "must not overwrite" in capsys.readouterr().err
    assert read_csv(env / "flight_emissions.csv") == before


def test_passport_opens_a_browser_only_when_asked(env):
    run_sync(["sync"])

    with patch("contrail.cli.webbrowser.open", return_value=True) as opener:
        assert main(["passport"]) == 0
        opener.assert_not_called()

        assert main(["passport", "--open"]) == 0
        opener.assert_called_once()


def test_the_sources_alias_works_but_is_not_advertised(env, capsys):
    """`sources` is kept working for anyone whose muscle memory or script has
    it, and kept out of `--help` so nothing goes on teaching the old word.

    argparse cannot express that with `help=SUPPRESS`: `add_parser` tests
    `'help' in kwargs` and wraps whatever it finds in a pseudo-action without
    ever comparing it to the sentinel, so passing SUPPRESS printed a literal
    "==SUPPRESS==" as the subcommand's help text. Only omitting the key hides
    it, which is easy to undo by accident, hence this test.
    """
    assert main(["sources"]) == 0
    assert "tripit_ical" in capsys.readouterr().out

    with pytest.raises(SystemExit):
        main(["--help"])
    help_text = capsys.readouterr().out

    assert "SUPPRESS" not in help_text
    assert "\n    sources" not in help_text
    assert "\n    importers" in help_text


# -- edges of the sync flow ---------------------------------------------------


def test_a_source_entry_without_a_type_is_reported(tmp_path, monkeypatch, capsys):
    """A config that lists a source but never says what kind must name the entry,
    not fail somewhere further down with a KeyError."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("TRIPIT_ICAL_URL", raising=False)
    monkeypatch.setenv("TIM_API_KEY", "test-key")
    (tmp_path / "config.json").write_text(
        json.dumps({"importers": [{"url": "https://example.invalid/feed.ics"}]})
    )

    assert main(["sync"]) == 1
    err = capsys.readouterr().err
    assert "missing a 'type'" in err
    assert "example.invalid" in err  # says which entry


def test_a_network_failure_is_reported_without_a_traceback(env, capsys):
    """A 403 or a quota error is an ordinary outcome, and cron setups routinely
    pipe stderr to a log file."""

    class Unreachable:
        def __init__(self, api_key):
            pass

        def compute(self, flights, now=None):
            raise requests.ConnectionError("travelimpactmodel.googleapis.com unreachable")

    with patch("contrail.cli.get_provider", return_value=Unreachable):
        assert main(["sync"]) == 1

    assert "Network error talking to an API" in capsys.readouterr().err


def test_the_route_average_fallback_is_counted(env, capsys):
    """Route averages are a materially worse figure, so a run that used one has
    to say how often."""

    class Typical(FakeProvider):
        def compute(self, flights, now=None):
            return {
                f.key: EmissionsResult(method="typical_route_average", grams_economy=90000)
                for f in flights
            }

    with patch("contrail.cli.get_provider", return_value=Typical):
        assert main(["sync"]) == 0

    assert "had no exact figure" in capsys.readouterr().out


def test_provider_responses_are_recorded_in_the_raw_log(env, capsys):
    """TIM will not price a departed flight again, so the whole answer is kept,
    not only the columns the CSV has."""

    class WithRaw(FakeProvider):
        def compute(self, flights, now=None):
            return {
                f.key: EmissionsResult(
                    method="exact", grams_economy=100000, raw={"stub": True, "key": f.key}
                )
                for f in flights
            }

    with patch("contrail.cli.get_provider", return_value=WithRaw):
        assert main(["sync"]) == 0

    out = capsys.readouterr().out
    assert "provider response(s) in" in out
    assert (env / "flight_emissions.raw.jsonl").exists()


def test_a_stored_cabin_is_flagged_when_the_row_changes(env, capsys):
    """A stored cabin is never overwritten, so a row that changed around one has
    to say the cabin stayed put. Whether it still applies after a reschedule is
    a question only the traveller can answer."""
    run_sync(["sync"])
    path = env / "flight_emissions.csv"
    rows = read_csv(path)
    target = next(r for r in rows if r["source_id"] == UPCOMING_UID)
    target["cabin_class_known"] = "business"
    target["flight_date"] = "2026-10-01"  # a disagreement the feed will correct
    with open(path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    capsys.readouterr()

    run_sync(["sync"])

    assert "Kept cabin_class_known='business'" in capsys.readouterr().out


def test_the_real_clock_is_what_now_returns():
    """`_now` exists to be monkeypatched, which is why nothing else executes its
    body. It still has to return a tz-aware instant."""
    instant = REAL_NOW()
    assert instant.tzinfo is not None
    assert abs((instant - datetime.now(UTC)).total_seconds()) < 60


# -- the importers command ----------------------------------------------------


def test_importers_command_survives_an_unreadable_config(tmp_path, monkeypatch, capsys):
    """Listing what contrail can do must not need a working config: a broken one
    is exactly when someone runs this."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("TRIPIT_ICAL_URL", raising=False)
    (tmp_path / "config.json").write_text(json.dumps({"emissions": [{"type": "tim"}]}))

    assert main(["importers"]) == 0
    captured = capsys.readouterr()
    assert "could not read config" in captured.err
    assert "tripit_ical      not configured" in captured.out


def test_importers_command_flags_a_type_it_has_never_heard_of(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("TRIPIT_ICAL_URL", raising=False)
    (tmp_path / "config.json").write_text(json.dumps({"importers": [{"type": "nope"}]}))

    assert main(["importers"]) == 1  # non-zero: the config names something unusable
    assert "CONFIGURED BUT UNKNOWN" in capsys.readouterr().out


def test_passport_writes_a_site_folder_with_format_site(env, capsys):
    run_sync(["sync"])
    capsys.readouterr()

    assert main(["passport", "--format", "site"]) == 0

    assert (env / "passport" / "index.html").is_file()
    assert '"origin":"JFK"' in (env / "passport" / "data.json").read_text(encoding="utf-8")
    assert "Keep the folder private" in capsys.readouterr().out
    assert not (env / "passport.html").exists()


def test_passport_format_comes_from_the_environment_too(env, monkeypatch):
    run_sync(["sync"])
    monkeypatch.setenv("PASSPORT_FORMAT", "site")

    assert main(["passport", "--output", "public"]) == 0
    assert (env / "public" / "data.json").is_file()

    assert main(["passport", "--format", "standalone", "--output", "page.html"]) == 0
    assert (env / "page.html").is_file()


def test_passport_refuses_a_site_named_like_a_file(env, capsys):
    run_sync(["sync"])
    assert main(["passport", "--format", "site", "--output", "passport.html"]) == 1
    assert "names an HTML file" in capsys.readouterr().err
    assert not (env / "passport.html").exists()


def test_passport_refuses_a_site_in_a_folder_that_is_not_its_own(env, capsys):
    """The working directory holds the log, so a site there would own it."""
    run_sync(["sync"])
    before = read_csv(env / "flight_emissions.csv")

    assert main(["passport", "--format", "site", "--output", "."]) == 1

    assert "holds the flight log" in capsys.readouterr().err
    assert read_csv(env / "flight_emissions.csv") == before


@pytest.mark.parametrize("inside", ["data.json", "assets/flight_emissions.csv"])
def test_passport_refuses_a_site_folder_that_holds_the_log(env, capsys, inside):
    """A site overwrites data.json and removes stale files from assets/, so a
    log at either place would be lost. Refused before anything is written."""
    run_sync(["sync"])
    log = env / "public" / inside
    log.parent.mkdir(parents=True)
    log.write_bytes((env / "flight_emissions.csv").read_bytes())
    before = read_csv(log)

    args = ["passport", "--format", "site", "--output", "public", "--csv-path", str(log)]
    assert main(args) == 1

    assert "holds the flight log" in capsys.readouterr().err
    assert read_csv(log) == before
    assert not (env / "public" / "index.html").exists()


def test_passport_rejects_an_unknown_format_flag(env, capsys):
    with pytest.raises(SystemExit):
        main(["passport", "--format", "zip"])
    assert "invalid choice" in capsys.readouterr().err


def test_passport_open_explains_that_a_site_must_be_served(env, capsys):
    run_sync(["sync"])
    capsys.readouterr()

    with patch("contrail.cli.webbrowser.open") as opener:
        assert main(["passport", "--format", "site", "--open"]) == 0

    opener.assert_not_called()
    assert "http.server" in capsys.readouterr().err


def test_sync_passport_with_a_bad_format_still_keeps_the_log(env, monkeypatch, capsys):
    """The page fails, exit 3, and the figures this run fetched are saved."""
    monkeypatch.setenv("PASSPORT_FORMAT", "zip")

    assert run_sync(["sync", "--passport"]) == 3

    assert "Passport not built: passport.format" in capsys.readouterr().err
    assert read_csv(env / "flight_emissions.csv")


def test_sync_passport_site_writes_nothing_when_only_the_clock_moved(env, monkeypatch, capsys):
    monkeypatch.setenv("PASSPORT_FORMAT", "site")
    run_sync(["sync", "--passport"])
    folder = env / "passport"
    before = {path: path.stat().st_mtime_ns for path in folder.rglob("*") if path.is_file()}
    monkeypatch.setattr("contrail.cli._now", lambda: FROZEN_NOW.replace(hour=13))
    capsys.readouterr()

    assert run_sync(["sync", "--passport"]) == 0

    assert "Passport unchanged apart from its timestamp" in capsys.readouterr().out
    assert {path: path.stat().st_mtime_ns for path in folder.rglob("*") if path.is_file()} == (
        before
    )


def test_passport_says_so_when_it_cannot_open_a_browser(env, capsys):
    """A headless box has no browser to open. The path is still on disk, so say
    where rather than failing the command."""
    run_sync(["sync"])
    capsys.readouterr()

    with patch("contrail.cli.webbrowser.open", return_value=False):
        assert main(["passport", "--open"]) == 0

    assert "Could not open a browser automatically" in capsys.readouterr().err


def test_a_run_with_nothing_to_do_says_so(env, tmp_path, monkeypatch, capsys):
    """Silence reads as a failed run, so a sync that found nothing new says that
    it looked. An export of flights that have all gone is the ordinary case:
    every row is frozen, so there is nothing to change and nothing to re-price."""
    rows = list(csv.DictReader(FIXTURE_FLIGHTY.open()))
    export = tmp_path / "past-only.csv"
    with open(export, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(r for r in rows if r["Date"] < "2026-08-14")
    monkeypatch.delenv("TRIPIT_ICAL_URL")
    monkeypatch.setenv("FLIGHTY_CSV_PATH", str(export))

    run_sync(["sync"])
    capsys.readouterr()
    FakeProvider.seen = []
    run_sync(["sync"])

    out = capsys.readouterr().out
    assert "No new or changed flights found." in out
    assert "already up to date" in out
    assert FakeProvider.seen == []  # the API is not called to learn nothing


# -- folding records that are the same flight ---------------------------------


def record(source="tripit_ical", source_id="1", origin="LHR", destination="JFK", number="16", **kw):
    """One record, with only the fields these folding tests care about set."""
    return FlightRecord(
        source=source,
        source_id=source_id,
        flight_date=date(2026, 9, 20),
        carrier_code="BA",
        flight_number=number,
        origin=origin,
        destination=destination,
        **kw,
    )


def keyed(*records):
    return {r.key: r for r in records}


def test_a_half_parsed_record_is_folded_into_nothing():
    """Identity is None when a field is missing, which is what keeps two
    unparseable records from matching each other and losing one."""
    a = record(source_id="1", destination="")
    b = record(source_id="2", destination="")
    assert a.identity is None

    survivors, collapsed, _ = _collapse(keyed(a, b))

    assert len(survivors) == 2
    assert collapsed == []


def test_a_link_already_recorded_is_not_recorded_twice():
    """also_seen_as is rebuilt from scratch on every sync, so a second pass must
    not append the same key again and grow the column forever."""
    winner = record(source_id="1", also_seen=["flighty_csv:dup"])
    loser = record(source="flighty_csv", source_id="dup")

    survivors, collapsed, _ = _collapse(keyed(winner, loser))

    assert list(survivors) == ["tripit_ical:1"]
    assert len(collapsed) == 1
    assert winner.also_seen == ["flighty_csv:dup"]


def test_a_same_number_round_trip_is_not_a_through_flight():
    """Two legs sharing a number only describe one journey if they chain. A
    rotation out and back has no single origin and no single destination, so
    there is nothing a through entry could be double-counting."""
    out = record(source_id="1", origin="LHR", destination="JFK")
    back = record(source_id="2", origin="JFK", destination="LHR")

    assert _through_conflicts(keyed(out, back), {}) == []


def test_the_conflict_check_ignores_records_it_cannot_identify():
    a = record(source_id="1", destination="")
    b = record(source_id="2", destination="")

    assert _through_conflicts(keyed(a, b), {}) == []


def stored(source="flighty_csv", flight_date="2026-09-21", **kw):
    """A stored row on the same route as `record`, enough for reconcile."""
    return {
        "source": source,
        "source_id": "stored",
        "flight_date": flight_date,
        "carrier_code": "BA",
        "flight_number": "16",
        "origin": "LHR",
        "destination": "JFK",
        "emissions_source": "typical_route_average",
        **kw,
    }


def test_a_new_flight_a_day_off_a_stored_one_is_reported():
    """The post-midnight trap: a hand-typed date a day early matches nothing,
    so the flight would be added and counted a second time."""
    flight = record(source="openflights_csv", source_id="x")

    plan = reconcile([stored()], [flight], [], FROZEN_NOW)

    assert plan.new_flights == [flight]
    assert [(f, source) for f, _, source in plan.near_misses] == [(flight, "flighty_csv")]


def test_two_new_flights_a_day_apart_are_reported_once():
    """The first import of a backup alongside a source already configured."""
    a = record(source="flighty_csv", source_id="a")
    b = replace(record(source="openflights_csv", source_id="b"), flight_date=date(2026, 9, 21))

    plan = reconcile([], [a, b], [], FROZEN_NOW)

    assert len(plan.near_misses) == 1


@pytest.mark.parametrize("flight_date", ["2026-09-20", "2026-09-22"])
def test_a_same_day_match_or_two_days_off_is_not_a_near_miss(flight_date):
    flight = record(source="openflights_csv", source_id="x")

    assert reconcile([stored(flight_date=flight_date)], [flight], [], FROZEN_NOW).near_misses == []


def test_one_source_on_consecutive_days_is_not_a_near_miss():
    """A source listing two days is describing two flights: a daily shuttle."""
    flight = record(source="flighty_csv", source_id="x")

    assert reconcile([stored()], [flight], [], FROZEN_NOW).near_misses == []


def test_a_cancelled_flight_is_no_near_miss():
    """A flight called off was never going to be counted, so it cannot be the
    other half of a double count."""
    called_off = record(source="tripit_ical", source_id="a", cancelled=True)
    flight = replace(record(source="flighty_csv", source_id="b"), flight_date=date(2026, 9, 21))

    assert reconcile([], [called_off, flight], [], FROZEN_NOW).near_misses == []


def test_a_near_miss_between_schedule_backed_sources_doubts_neither(capsys):
    flight = record(source="tripit_ical", source_id="x")

    _describe(reconcile([stored()], [flight], [], FROZEN_NOW))

    assert "Check which date is right" in capsys.readouterr().err


def test_a_dry_run_lists_a_near_miss(capsys):
    flight = record(source="openflights_csv", source_id="x")

    _dry_run_report(reconcile([stored()], [flight], [], FROZEN_NOW), "log.csv")

    assert "DAY OFF?  BA16 LHR->JFK on 2026-09-20 [openflights_csv] is one day off" in (
        capsys.readouterr().out
    )


def test_a_near_miss_warning_doubts_the_hand_typed_side(capsys):
    flight = record(source="openflights_csv", source_id="x")

    _describe(reconcile([stored()], [flight], [], FROZEN_NOW))

    err = capsys.readouterr().err
    assert "is one day off BA16 LHR->JFK on 2026-09-21 [flighty_csv]" in err
    assert "openflights_csv is typed by hand, so check its date first" in err
    # A real sync writes the row in the same run, and no later sync removes it.
    assert "delete the wrongly dated row from the log" in err


@pytest.mark.parametrize(
    ("flags", "name"), [([], "config.json"), (["--yaml"], "config.yaml")], ids=["json", "yaml"]
)
def test_init_writes_the_shipped_example(tmp_path, monkeypatch, flags, name):
    """A pip install has no checkout to copy an example from, so `init` writes
    the one packaged with contrail, byte for byte."""
    monkeypatch.chdir(tmp_path)
    data = pathlib.Path(__file__).parent.parent / "src/contrail/data"
    shipped = data / f"config.example.{name[7:]}"

    assert main(["init", *flags]) == 0

    assert (tmp_path / name).read_bytes() == shipped.read_bytes()


def test_init_writes_where_it_is_told(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    assert main(["init", "--output", "setup/contrail.json"]) == 1  # no such directory
    (tmp_path / "setup").mkdir()
    assert main(["init", "--output", "setup/contrail.json"]) == 0

    assert json.loads((tmp_path / "setup/contrail.json").read_text())["emissions"]["type"] == "tim"


def test_init_never_overwrites_a_config(tmp_path, monkeypatch, capsys):
    """The file it would replace holds a feed URL and an API key."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config.json").write_text("{}")

    assert main(["init"]) == 1

    assert (tmp_path / "config.json").read_text() == "{}"
    assert "already exists" in capsys.readouterr().err


# -- sync --passport -----------------------------------------------------------

EMPTY_FEED = "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//contrail//empty//EN\r\nEND:VCALENDAR\r\n"


def test_sync_passport_builds_the_page_after_saving(env, capsys):
    assert run_sync(["sync", "--passport"]) == 0

    out = capsys.readouterr().out
    assert out.index("Wrote flight_emissions.csv") < out.index("passport.html")
    assert '"origin":"JFK"' in (env / "passport.html").read_text(encoding="utf-8")


def test_sync_passport_leaves_a_page_that_only_changed_its_stamp(env, capsys, monkeypatch):
    """The CSV's rule, applied to the page: a daily rebuild with nothing new in
    it must not become an ~800 KB commit."""
    run_sync(["sync", "--passport"])
    page = env / "passport.html"
    before = page.read_bytes()
    later = FROZEN_NOW.replace(hour=13)  # the stamp moves, no flight departs
    monkeypatch.setattr("contrail.cli._now", lambda: later)
    capsys.readouterr()

    assert run_sync(["sync", "--passport"]) == 0

    out = capsys.readouterr().out
    assert "already up to date" in out  # built even when the log did not move
    assert "Passport unchanged apart from its timestamp" in out
    assert page.read_bytes() == before


def test_a_flight_departing_is_a_change_worth_writing(env, monkeypatch):
    """Each flight's departed flag depends on the clock too, and that one is real."""
    run_sync(["sync", "--passport"])
    page = env / "passport.html"
    before = page.read_text(encoding="utf-8")
    after_departure = datetime(2026, 9, 21, 12, 0, tzinfo=UTC)  # the fixture's 20 Sep flight
    monkeypatch.setattr("contrail.cli._now", lambda: after_departure)

    assert main(["passport"]) == 0

    assert page.read_text(encoding="utf-8") != before


def test_sync_passport_skips_a_log_with_no_flights(env, monkeypatch, capsys):
    """Where every new setup starts: a header row and nothing else."""
    run_sync(["sync"])
    header = (env / "flight_emissions.csv").read_text().splitlines()[0]
    (env / "flight_emissions.csv").write_text(header + "\n")
    feed = env / "empty.ics"
    feed.write_text(EMPTY_FEED)
    monkeypatch.setenv("TRIPIT_ICAL_URL", str(feed))

    assert run_sync(["sync", "--passport"]) == 0

    assert "no Passport this run" in capsys.readouterr().out
    assert not (env / "passport.html").exists()


def test_sync_passport_is_not_attempted_when_the_sync_fails(env, monkeypatch):
    run_sync(["sync"])
    feed = env / "broken.ics"
    feed.write_text("BEGIN:VEVENT\r\nEND:VEVENT\r\n")
    monkeypatch.setenv("TRIPIT_ICAL_URL", str(feed))  # refused: not a calendar at all

    with patch("contrail.cli._write_passport") as write:
        assert run_sync(["sync", "--passport"]) == 1
        write.assert_not_called()


def test_a_failed_page_exits_3_with_the_log_saved(env, monkeypatch, capsys):
    """Distinct from 1, so a workflow can commit the log and still go red."""
    (env / "taken").mkdir()
    monkeypatch.setenv("PASSPORT_OUTPUT", "taken")  # a directory: the write fails

    assert run_sync(["sync", "--passport"]) == 3

    assert "Passport not built" in capsys.readouterr().err
    assert len(read_csv(env / "flight_emissions.csv")) == 6


def test_an_unexpected_page_error_still_exits_3_with_the_log_saved(env, capsys):
    """A rendering bug must not read as a failed sync: a workflow stops before
    committing on any exit but 0 or 3, and the run's figures would be lost."""
    with patch("contrail.cli.render_passport", side_effect=KeyError("cabin_class")):
        assert run_sync(["sync", "--passport"]) == 3

    err = capsys.readouterr().err
    assert "Passport not built: unexpected error" in err
    assert "KeyError" in err
    assert len(read_csv(env / "flight_emissions.csv")) == 6


def test_sync_passport_and_dry_run_are_exclusive(env, capsys):
    """A dry run writes nothing, so there is no saved log to build from."""
    with pytest.raises(SystemExit) as exit_:
        main(["sync", "--dry-run", "--passport"])

    assert exit_.value.code == 2
    assert "not allowed with" in capsys.readouterr().err


# -- an unparsed event that repeats a flight already known (#91) --------------


def unparsed_event(source="openflights_csv", source_id="x", **partial):
    return UnparsedEvent(
        source=source,
        source_id=source_id,
        raw_text="Flight_Number=16A",
        partial={
            "flight_date": date(2026, 9, 21),
            "origin": "LHR",
            "destination": "JFK",
            **partial,
        },
    )


@pytest.mark.parametrize("emissions_source", ["unparsed", "typical_route_average"])
def test_an_unparsed_event_links_to_another_sources_row_for_the_flight(emissions_source):
    """A letter-suffixed charter number fails in every CSV importer, so a second
    source would otherwise write the flight again, whether the first source
    stored it unparsed or managed to parse it."""
    row = stored(emissions_source=emissions_source)
    event = unparsed_event()

    plan = reconcile([row], [], [event], FROZEN_NOW)

    assert plan.new_unparsed == []
    assert plan.unparsed_links == [(row, event, True)]
    assert plan


def test_a_link_already_recorded_on_an_unparsed_match_is_no_change():
    row = stored(also_seen_as="openflights_csv:x")

    plan = reconcile([row], [], [unparsed_event()], FROZEN_NOW)

    assert plan.unparsed_links == [(row, unparsed_event(), False)]
    assert not plan


def test_an_unparsed_row_still_never_absorbs_a_parsed_reading():
    """The parsed reading would never be priced, so the flight would sit at 0 kg."""
    flight = replace(record(source="openflights_csv", source_id="x"), flight_date=date(2026, 9, 21))

    plan = reconcile([stored(emissions_source="unparsed")], [flight], [], FROZEN_NOW)

    assert plan.new_flights == [flight]


def test_one_sources_unparsed_events_on_one_route_and_day_stay_two_flights():
    """The same route flown twice in a day, which only a stored row of the same
    source under another key could otherwise swallow."""
    events = [unparsed_event(source_id="a"), unparsed_event(source_id="b")]

    plan = reconcile([stored(source="openflights_csv")], [], events, FROZEN_NOW)

    assert plan.new_unparsed == events
    assert plan.unparsed_links == []


def test_a_row_absorbs_one_unparsed_event_per_source():
    """Two events from one source are two flights, so only one of them can be
    the reading of a flight another source has stored once."""
    events = [unparsed_event(source_id="a"), unparsed_event(source_id="b")]

    plan = reconcile([stored()], [], events, FROZEN_NOW)

    assert [event.key for _, event, _ in plan.unparsed_links] == ["openflights_csv:a"]
    assert plan.new_unparsed == [events[1]]


@pytest.mark.parametrize("partial", [{"origin": ""}, {"flight_date": None}])
def test_an_unparsed_event_without_a_whole_identity_is_added(partial):
    event = unparsed_event(**partial)

    plan = reconcile([stored(emissions_source="unparsed")], [], [event], FROZEN_NOW)

    assert plan.new_unparsed == [event]


def test_a_cancelled_row_does_not_absorb_an_unparsed_event():
    event = unparsed_event()

    plan = reconcile([stored(status="cancelled")], [], [event], FROZEN_NOW)

    assert plan.new_unparsed == [event]


def test_an_unparsed_event_links_to_a_flight_the_same_run_adds():
    """Two sources read together for the first time write one row between them."""
    flight = replace(record(source="flighty_csv", source_id="f"), flight_date=date(2026, 9, 21))
    first = unparsed_event(source="flighty_csv", source_id="u")
    second = unparsed_event(source="openflights_csv", source_id="u", destination="BOS")
    third = unparsed_event(source="openflights_csv", source_id="v")
    again = unparsed_event(source="tripit_ical", source_id="w", destination="BOS")

    plan = reconcile([], [flight], [first, second, third, again], FROZEN_NOW)

    # Flighty's own unparsed event is another flight of Flighty's, so it gets a
    # row; each later source's reading joins whichever written entry it repeats.
    assert plan.new_flights == [flight]
    assert plan.new_unparsed == [first, second]
    assert flight.also_seen == ["openflights_csv:v"]
    assert second.also_seen == ["tripit_ical:w"]


def test_an_unparsed_event_under_a_linked_key_stays_with_its_row():
    """Once linked, the key is the row's, even if that source can no longer
    recover the route it did before."""
    row = stored(also_seen_as="openflights_csv:x")
    event = unparsed_event(origin="")

    plan = reconcile([row], [], [event], FROZEN_NOW)

    assert plan.new_unparsed == []
    assert plan.unparsed_links == [(row, event, False)]


def test_an_unparsed_event_skips_a_row_its_source_is_already_linked_to():
    """OpenFlights already has one flight on this row, so a second OpenFlights
    entry on the route that day is another flight."""
    event = unparsed_event(source_id="y")

    plan = reconcile([stored(also_seen_as="openflights_csv:x")], [], [event], FROZEN_NOW)

    assert plan.new_unparsed == [event]


def test_an_unparsed_event_skips_a_flight_its_source_reported_this_run():
    """Two OpenFlights entries, one parsed and folded into Flighty's flight, the
    other not: the second is a second flight."""
    flighty = replace(record(source="flighty_csv", source_id="f"), flight_date=date(2026, 9, 21))
    openflights = replace(flighty, source="openflights_csv", source_id="o")
    event = unparsed_event(source_id="u")

    plan = reconcile([], [flighty, openflights], [event], FROZEN_NOW)

    assert plan.new_unparsed == [event]
    assert event.key not in flighty.also_seen


def upcoming(**kw):
    return stored(
        source="tripit_ical",
        flight_date="2026-09-21",
        departure_time="2026-09-21T10:00:00+00:00",
        **kw,
    )


def test_an_unparsed_event_finds_an_open_row_on_its_new_route():
    """The feed moving a flight moves the row, so the event that repeats it
    is matched against where it goes, not where it was."""
    rerouted = replace(record(source_id="stored", destination="BOS"), flight_date=date(2026, 9, 21))
    on_old_route = unparsed_event(source_id="old")
    on_new_route = unparsed_event(source_id="new", destination="BOS")

    plan = reconcile([upcoming()], [rerouted], [on_old_route, on_new_route], FROZEN_NOW)

    assert plan.new_unparsed == [on_old_route]
    assert [event for _, event, _ in plan.unparsed_links] == [on_new_route]


def test_an_open_row_the_feed_cancels_absorbs_no_unparsed_event():
    called_off = replace(record(source_id="stored", cancelled=True), flight_date=date(2026, 9, 21))
    event = unparsed_event()

    plan = reconcile([upcoming()], [called_off], [event], FROZEN_NOW)

    assert plan.new_unparsed == [event]


def test_a_departed_row_its_source_cancels_absorbs_no_unparsed_event():
    """The departed counterpart (atdr/contrail#106): a row its own source calls
    off after departure is about to be cancelled, so another source's unparsed
    same day rebooking gets a row of its own rather than a link to it."""
    day = date(2026, 8, 10)
    called_off = replace(record(source_id="stored", cancelled=True), flight_date=day)
    event = unparsed_event(flight_date=day)

    plan = reconcile(
        [stored(source="tripit_ical", flight_date=day.isoformat())],
        [called_off],
        [event],
        FROZEN_NOW,
    )

    assert [r["source_id"] for r in plan.stated_cancellations] == ["stored"]
    assert plan.new_unparsed == [event]
    assert plan.unparsed_links == []


def charter(source="flighty_csv", **partial):
    event = unparsed_event(source=source, source_id="c")
    event.partial.update({"carrier_code": "QF", "carrier_icao_code": "QFA", **partial})
    return event


def test_an_unparsed_event_gives_the_flight_it_repeats_its_icao_code():
    """Copilot on atdr/contrail#197: the export covers the flight, whether or
    not its number can be read."""
    row = stored(source="tripit_ical", carrier_code="QF")
    assert reconcile([row], [], [charter()], FROZEN_NOW).icao_fills == [(row, "QFA")]

    # Its own row, one with a code already, and one for another airline.
    own = {**row, "source": "flighty_csv", "source_id": "c", "emissions_source": "unparsed"}
    assert reconcile([own], [], [charter()], FROZEN_NOW).icao_fills == [(own, "QFA")]
    for other in ({"carrier_icao_code": "QJE"}, {"carrier_code": "BA"}):
        assert reconcile([{**row, **other}], [], [charter()], FROZEN_NOW).icao_fills == []


def test_an_unparsed_event_names_the_airline_an_open_row_moves_to():
    """The feed moves the flight to Qantas on the run that also reads the event,
    so the code goes with this run's record, not with the row as stored."""
    moved = replace(record(source_id="stored"), flight_date=date(2026, 9, 21), carrier_code="QF")
    plan = reconcile([upcoming(carrier_code="BA")], [moved], [charter()], FROZEN_NOW)
    assert plan.icao_fills == []
    assert moved.carrier_icao_code == "QFA"


@pytest.mark.parametrize(("carrier", "expected"), [("QF", "QFA"), ("BA", None)])
def test_an_unparsed_event_gives_a_flight_the_same_run_adds_its_icao_code(carrier, expected):
    day = date(2026, 9, 21)
    parsed = replace(record(source_id="t"), flight_date=day, carrier_code=carrier)
    reconcile([], [parsed], [charter()], FROZEN_NOW)
    assert parsed.carrier_icao_code == expected

    first = unparsed_event(source="tripit_ical", source_id="t")
    first.partial["carrier_code"] = carrier
    plan = reconcile([], [], [first, charter()], FROZEN_NOW)
    assert plan.new_unparsed == [first]
    assert first.partial.get("carrier_icao_code") == expected


def write_csv(path, rows):
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def test_a_backup_that_cannot_parse_a_flighty_flight_adds_no_row(
    env, monkeypatch, tmp_path, capsys
):
    """End to end, and on the second run as well, which is where a duplicate
    would otherwise appear: the first run with both sources is a fresh file."""
    rows = list(csv.DictReader(FIXTURE_FLIGHTY.open()))
    parsed, charter = rows[0], {**rows[1], "Flight": "714K", "Flight Flighty ID": "charter"}
    flighty = tmp_path / "flighty.csv"
    write_csv(flighty, [parsed, charter])
    monkeypatch.setenv("FLIGHTY_CSV_PATH", str(flighty))
    monkeypatch.delenv("TRIPIT_ICAL_URL")

    def openflights_row(row, number):
        return {
            "Date": row["Date"],
            "From": row["From"],
            "To": row["To"],
            "Flight_Number": number,
            "Airline": "",
        }

    backup = tmp_path / "openflights.csv"
    write_csv(backup, [openflights_row(parsed, "8001A"), openflights_row(charter, "714K")])

    assert run_sync(["sync"]) == 0
    first = read_csv(env / "flight_emissions.csv")
    assert len(first) == 2

    monkeypatch.setenv("OPENFLIGHTS_CSV_PATH", str(backup))
    assert run_sync(["sync", "--dry-run"]) == 0
    assert capsys.readouterr().out.count("LINKED    [openflights_csv]") == 2
    # A fill from Flighty on the same run, which the link must not undo.
    first[0]["flight_reason"] = ""
    write_csv(env / "flight_emissions.csv", first)

    assert run_sync(["sync"]) == 0
    second = read_csv(env / "flight_emissions.csv")
    assert len(second) == 2
    assert all(row["also_seen_as"].startswith("openflights_csv:") for row in second)
    assert second[0]["flight_reason"] == "leisure"

    assert run_sync(["sync"]) == 0
    assert read_csv(env / "flight_emissions.csv") == second


# -- a cancellation stated after departure (atdr/contrail#106) ---------------

FLIGHTY_HEADER = (
    "Date,Airline,Flight,From,To,Canceled,Gate Departure (Scheduled),"
    "Gate Arrival (Scheduled),Cabin Class,Flight Flighty ID"
)


def test_a_departed_flight_its_export_calls_off_leaves_the_total(env, monkeypatch, capsys):
    """Synced while upcoming, then the export taken after the day of travel says
    it was cancelled. The row leaves the total and keeps its figures; the
    same-day rebooking gets its own row."""
    export = env / "flighty.csv"
    monkeypatch.delenv("TRIPIT_ICAL_URL")
    monkeypatch.setenv("FLIGHTY_CSV_PATH", str(export))

    export.write_text(
        f"{FLIGHTY_HEADER}\n2026-08-20,BAW,1432,LHR,EDI,false,2026-08-20T07:00,"
        "2026-08-20T08:25,ECONOMY,uuid-1\n"
    )
    assert run_sync(["sync", "--csv-path", "out.csv"]) == 0

    monkeypatch.setattr("contrail.cli._now", lambda: datetime(2026, 8, 25, tzinfo=UTC))
    export.write_text(
        f"{FLIGHTY_HEADER}\n2026-08-20,BAW,1432,LHR,EDI,true,2026-08-20T07:00,"
        "2026-08-20T08:25,ECONOMY,uuid-1\n"
        "2026-08-20,BAW,1462,LHR,EDI,false,2026-08-20T17:00,"
        "2026-08-20T18:25,ECONOMY,uuid-2\n"
    )
    assert run_sync(["sync", "--csv-path", "out.csv", "--dry-run"]) == 0
    assert "(called off by flighty_csv after departure)" in capsys.readouterr().out

    assert run_sync(["sync", "--csv-path", "out.csv"]) == 0

    rows = {r["source_id"]: r for r in read_csv(env / "out.csv")}
    assert rows["uuid-1"]["status"] == "cancelled"
    assert rows["uuid-1"]["emissions_kg_actual"] == ""
    assert rows["uuid-1"]["emissions_kg_economy"] == "100.0"  # recoverable
    assert rows["uuid-2"]["status"] == ""
    assert [f.key for f in FakeProvider.seen] == ["flighty_csv:uuid-2"]
    assert "called off by their own source" in capsys.readouterr().out


def test_a_departed_cancelled_flight_its_export_says_flew_warns_and_writes_nothing(
    env, monkeypatch, capsys
):
    """The row was cancelled while Flighty wrongly called the flight off; the
    owner has since corrected it there. A sync says so and leaves the row alone
    (atdr/contrail#138), in a dry run as in a real one, and the file is not
    rewritten, however many times it runs."""
    export = env / "flighty.csv"
    monkeypatch.delenv("TRIPIT_ICAL_URL")
    monkeypatch.setenv("FLIGHTY_CSV_PATH", str(export))
    line = "2026-08-20,BAW,1432,LHR,EDI,{},2026-08-20T07:00,2026-08-20T08:25,ECONOMY,uuid-1\n"

    export.write_text(FLIGHTY_HEADER + "\n" + line.format("false"))
    assert run_sync(["sync", "--csv-path", "out.csv"]) == 0
    monkeypatch.setattr("contrail.cli._now", lambda: datetime(2026, 8, 25, tzinfo=UTC))
    export.write_text(FLIGHTY_HEADER + "\n" + line.format("true"))
    assert run_sync(["sync", "--csv-path", "out.csv"]) == 0
    assert read_csv(env / "out.csv")[0]["status"] == "cancelled"

    export.write_text(FLIGHTY_HEADER + "\n" + line.format("false"))
    before = (env / "out.csv").read_bytes()
    capsys.readouterr()

    for args in (["--dry-run"], [], []):
        assert run_sync(["sync", "--csv-path", "out.csv", *args]) == 0
        captured = capsys.readouterr()
        assert "WARNING: 2026-08-20 LHR->EDI" in captured.err
        assert "clear `status`" in captured.err
        assert "emissions_kg_economy" in captured.err
        assert "No new or changed flights found." in captured.out
        assert (env / "out.csv").read_bytes() == before

    assert read_csv(env / "out.csv")[0]["status"] == "cancelled"


def test_a_departed_cancelled_flight_its_export_still_calls_off_does_not_warn(
    env, monkeypatch, capsys
):
    export = env / "flighty.csv"
    monkeypatch.delenv("TRIPIT_ICAL_URL")
    monkeypatch.setenv("FLIGHTY_CSV_PATH", str(export))
    line = "2026-08-20,BAW,1432,LHR,EDI,true,2026-08-20T07:00,2026-08-20T08:25,ECONOMY,uuid-1\n"

    export.write_text(FLIGHTY_HEADER + "\n" + line)
    assert run_sync(["sync", "--csv-path", "out.csv"]) == 0
    monkeypatch.setattr("contrail.cli._now", lambda: datetime(2026, 8, 25, tzinfo=UTC))
    capsys.readouterr()
    assert run_sync(["sync", "--csv-path", "out.csv"]) == 0

    assert "WARNING" not in capsys.readouterr().err


def test_a_source_that_vouched_cancels_its_rows_with_nothing_returned():
    """atdr/contrail#105: with a Flighty export alongside, TripIt's empty but
    valid calendar used to leave its one upcoming row counted."""
    row = upcoming(source_id="t-1")
    history = replace(record(source="flighty_csv", source_id="f"), flight_date=date(2019, 5, 1))

    quiet = reconcile([row], [history], [], FROZEN_NOW)
    vouched = reconcile([row], [history], [], FROZEN_NOW, vouched={"tripit_ical"})

    assert quiet.cancellations == []
    assert [r["source_id"] for r in vouched.cancellations] == ["t-1"]


def test_correcting_an_unparsed_flighty_row_without_an_id_adds_no_row(env, monkeypatch, tmp_path):
    """atdr/contrail#89: an edited Flighty row has no ID. Correcting its number
    used to re-key it, and an unparsed row claims no identity, so the old row
    stayed and a second one was added."""
    row = {**next(csv.DictReader(FIXTURE_FLIGHTY.open())), "Flight Flighty ID": ""}
    flighty = tmp_path / "flighty.csv"
    monkeypatch.setenv("FLIGHTY_CSV_PATH", str(flighty))
    monkeypatch.delenv("TRIPIT_ICAL_URL")

    write_csv(flighty, [{**row, "Flight": "8001K"}])
    assert run_sync(["sync"]) == 0
    write_csv(flighty, [{**row, "Flight": "8001L"}])
    assert run_sync(["sync"]) == 0

    rows = read_csv(env / "flight_emissions.csv")
    assert [(r["source_id"], r["emissions_source"]) for r in rows] == [
        ("row:2019-05-10:LGW-BCN", "unparsed")
    ]


def test_a_row_stored_under_the_old_fallback_key_is_not_duplicated(env, monkeypatch, tmp_path):
    """The transition the new key costs, absorbed on load: the stored key is
    rewritten, so the unparsed row is recognised rather than added again."""
    row = {**next(csv.DictReader(FIXTURE_FLIGHTY.open())), "Flight Flighty ID": ""}
    flighty = tmp_path / "flighty.csv"
    write_csv(flighty, [{**row, "Flight": "8001K"}])
    monkeypatch.setenv("FLIGHTY_CSV_PATH", str(flighty))
    monkeypatch.delenv("TRIPIT_ICAL_URL")
    assert run_sync(["sync"]) == 0

    stored = read_csv(env / "flight_emissions.csv")
    stored[0]["source_id"] = "row:2019-05-10-EZY-8001K-LGW-BCN"  # the old fallback
    write_csv(env / "flight_emissions.csv", stored)

    assert run_sync(["sync"]) == 0

    rows = read_csv(env / "flight_emissions.csv")
    assert [r["source_id"] for r in rows] == ["row:2019-05-10:LGW-BCN"]


def test_a_flight_an_older_sync_folded_away_gets_its_row_back(env, monkeypatch, capsys):
    """Review of atdr/contrail#124: an older collapse folded the evening LHR-EDI
    into the morning row and left its key in also_seen_as. The link is dropped,
    the evening flight is written, and the morning row keeps its figures."""
    export = env / "flighty.csv"
    monkeypatch.delenv("TRIPIT_ICAL_URL")
    monkeypatch.setenv("FLIGHTY_CSV_PATH", str(export))
    morning = "2026-08-20,BAW,1432,LHR,EDI,false,2026-08-20T07:00,2026-08-20T08:25,ECONOMY,uuid-1"
    evening = "2026-08-20,BAW,1462,LHR,EDI,false,2026-08-20T17:00,2026-08-20T18:25,BUSINESS,uuid-2"

    export.write_text(f"{FLIGHTY_HEADER}\n{morning}\n")
    assert run_sync(["sync", "--csv-path", "out.csv"]) == 0
    rows = read_csv(env / "out.csv")
    rows[0]["also_seen_as"] = "flighty_csv:uuid-2"  # what the old collapse wrote
    write_csv(env / "out.csv", rows)
    before = dict(rows[0])

    export.write_text(f"{FLIGHTY_HEADER}\n{morning}\n{evening}\n")
    assert run_sync(["sync", "--csv-path", "out.csv"]) == 0

    after = {r["source_id"]: r for r in read_csv(env / "out.csv")}
    assert after["uuid-1"]["also_seen_as"] == ""
    assert after["uuid-1"]["emissions_kg_actual"] == before["emissions_kg_actual"]
    assert after["uuid-2"]["cabin_class_known"] == "business"
    assert "link(s) from an earlier sync joined two flights" in capsys.readouterr().out


def test_the_warning_names_both_missing_kinds_of_evidence(capsys):
    a = record(source="flighty_csv", source_id="a", number="1432")
    b = record(source="flighty_csv", source_id="b", number="1462")

    _describe(reconcile([], [a, b], [], FROZEN_NOW))

    assert "share neither a departure time nor a flight number" in capsys.readouterr().err


def test_a_departed_unparsed_row_is_priced_once_it_parses(env, monkeypatch, tmp_path):
    """Review of atdr/contrail#126: an ID-less Flighty row first imported as
    unparsed (8001K), then corrected (8001), keeps its key now, so it is matched
    by key to a departed row and used to stay unpriced for good. It is upgraded:
    priced once, with what was typed into the row by hand kept."""
    row = {**next(csv.DictReader(FIXTURE_FLIGHTY.open())), "Flight Flighty ID": ""}
    flighty = tmp_path / "flighty.csv"
    monkeypatch.setenv("FLIGHTY_CSV_PATH", str(flighty))
    monkeypatch.delenv("TRIPIT_ICAL_URL")

    write_csv(flighty, [{**row, "Flight": "8001K"}])
    assert run_sync(["sync"]) == 0
    stored = read_csv(env / "flight_emissions.csv")
    stored[0]["cabin_class_known"] = "business"  # a hand edit
    write_csv(env / "flight_emissions.csv", stored)

    write_csv(flighty, [{**row, "Flight": "8001"}])
    assert run_sync(["sync"]) == 0

    (upgraded,) = read_csv(env / "flight_emissions.csv")
    assert [f.key for f in FakeProvider.seen] == ["flighty_csv:row:2019-05-10:LGW-BCN"]
    assert upgraded["emissions_source"] == "exact"
    assert upgraded["flight_number"] == "8001"
    assert upgraded["cabin_class_known"] == "business"
    assert upgraded["emissions_kg_actual"] == "300.0"

    FakeProvider.seen = []
    assert run_sync(["sync"]) == 0
    assert FakeProvider.seen == []  # priced once: now an ordinary departed row


def test_an_unparsed_row_filled_in_by_hand_is_not_repriced(env, monkeypatch, tmp_path):
    """The README's repair for an unparsed row is filling its figures in by
    hand. A later parse must not replace them."""
    row = {**next(csv.DictReader(FIXTURE_FLIGHTY.open())), "Flight Flighty ID": ""}
    flighty = tmp_path / "flighty.csv"
    monkeypatch.setenv("FLIGHTY_CSV_PATH", str(flighty))
    monkeypatch.delenv("TRIPIT_ICAL_URL")

    write_csv(flighty, [{**row, "Flight": "8001K"}])
    assert run_sync(["sync"]) == 0
    stored = read_csv(env / "flight_emissions.csv")
    stored[0]["emissions_kg_economy"] = "123.0"
    write_csv(env / "flight_emissions.csv", stored)

    write_csv(flighty, [{**row, "Flight": "8001"}])
    assert run_sync(["sync"]) == 0

    (kept,) = read_csv(env / "flight_emissions.csv")
    assert FakeProvider.seen == []
    assert kept["emissions_kg_economy"] == "123.0"


# -- a numbered date and route key that shifts (atdr/contrail#130) -----------

OPENFLIGHTS_HEADER = "Date,From,To,Flight_Number,Airline"


def _openflights_line(number, time, day):
    return f"{day}{f' {time}:00' if time else ''},LHR,JFK,BA{number},"


def _flighty_line(number, time, day):
    departure = f"{day}T{time}" if time else ""
    return f"{day},BAW,{number},LHR,JFK,false,{departure},,ECONOMY,"


ORDINAL_SOURCES = {
    "openflights_csv": ("OPENFLIGHTS_CSV_PATH", OPENFLIGHTS_HEADER, _openflights_line, ""),
    "flighty_csv": ("FLIGHTY_CSV_PATH", FLIGHTY_HEADER, _flighty_line, "row:"),
}


def _ordinal_export(env, monkeypatch, source, day="2026-03-01"):
    variable, header, line, prefix = ORDINAL_SOURCES[source]
    export = env / "export.csv"
    monkeypatch.delenv("TRIPIT_ICAL_URL")
    monkeypatch.setenv(variable, str(export))

    def write(*flights):
        export.write_text("\n".join([header, *(line(n, t, day) for n, t in flights)]) + "\n")

    return write, f"{prefix}{day}:LHR-JFK"


@pytest.mark.parametrize("source", sorted(ORDINAL_SOURCES))
def test_an_earlier_flight_added_later_on_the_route_gets_its_own_row(
    env, monkeypatch, source, capsys
):
    """The four steps in atdr/contrail#130: the evening flight is stored, the
    morning one on the same route and day is added later and takes the
    evening's number. The evening row keeps its key and its figures, and the
    morning flight gets a row of its own."""
    write, base = _ordinal_export(env, monkeypatch, source)

    write(("117", "18:00"))
    assert run_sync(["sync", "--csv-path", "out.csv"]) == 0
    rows = read_csv(env / "out.csv")
    assert [r["source_id"] for r in rows] == [base]
    rows[0]["emissions_kg_economy"] = "555.0"  # a figure only the stored row holds
    write_csv(env / "out.csv", rows)

    write(("175", "08:00"), ("117", "18:00"))
    assert run_sync(["sync", "--csv-path", "out.csv"]) == 0

    after = {r["flight_number"]: r for r in read_csv(env / "out.csv")}
    assert sorted(after) == ["117", "175"]
    assert after["117"]["source_id"] == base
    assert after["117"]["emissions_kg_economy"] == "555.0"
    assert after["175"]["source_id"] == f"{base}#2"
    assert [f.flight_number for f in FakeProvider.seen] == ["175"]
    assert "under the key of" not in capsys.readouterr().err

    snapshot = (env / "out.csv").read_text()
    assert run_sync(["sync", "--csv-path", "out.csv"]) == 0
    assert (env / "out.csv").read_text() == snapshot


def test_with_no_times_the_numbered_key_still_shifts(env, monkeypatch, capsys):
    """Where neither side states a departure there is nothing to remap on,
    and the limit in docs/parsing.md stands: the evening flight is matched
    to the morning one's key, and stored again under #2. The sync that adds
    it says so, and the next one, with nothing new, does not."""
    write, base = _ordinal_export(env, monkeypatch, "openflights_csv")

    write(("117", None))
    assert run_sync(["sync", "--csv-path", "out.csv"]) == 0
    assert "no departure time" not in capsys.readouterr().err
    write(("175", None), ("117", None))
    assert run_sync(["sync", "--csv-path", "out.csv"]) == 0
    err = capsys.readouterr().err
    assert "BA117 LHR->JFK on 2026-03-01 [openflights_csv] as a new flight" in err
    assert "One of them has no departure time" in err
    assert run_sync(["sync", "--csv-path", "out.csv"]) == 0
    assert "no departure time" not in capsys.readouterr().err

    rows = read_csv(env / "out.csv")
    assert sorted((r["source_id"], r["flight_number"]) for r in rows) == [
        (base, "117"),
        (f"{base}#2", "117"),
    ]


def _at(hour, source="openflights_csv", source_id="2026-09-20:LHR-JFK", **kw):
    """A numbered record departing at ``hour`` on the route of ``record``."""
    departure = datetime(2026, 9, 20, hour, tzinfo=UTC)
    return record(source=source, source_id=source_id, departure_time=departure, **kw)


def _stored_at(hour, source_id="2026-09-20:LHR-JFK", source="openflights_csv", **kw):
    departure = f"2026-09-20T{hour:02d}:00:00+00:00" if hour is not None else ""
    return stored(
        source=source,
        source_id=source_id,
        flight_date="2026-09-20",
        departure_time=departure,
        **kw,
    )


def test_a_numbered_key_follows_the_stored_departure():
    """The remap itself: the evening record takes the stored row's key, and the
    morning one the first number left free."""
    morning, evening = _at(8, number="175"), _at(18, source_id="2026-09-20:LHR-JFK#2")

    plan = reconcile([_stored_at(18)], [morning, evening], [], FROZEN_NOW)

    assert [(r["source_id"], f.flight_number) for r, f, _ in plan.updates] == [
        ("2026-09-20:LHR-JFK", "16")
    ]
    assert [f.key for f in plan.new_flights] == ["openflights_csv:2026-09-20:LHR-JFK#2"]
    assert plan.key_clashes == []


def test_a_record_keeps_a_stored_number_the_source_no_longer_gives():
    """A stored #3 with the same departure is kept even though the source now
    numbers only two, and the morning record keeps the key nobody holds."""
    row = _stored_at(18, source_id="2026-09-20:LHR-JFK#3")
    morning, evening = _at(8, number="175"), _at(18, source_id="2026-09-20:LHR-JFK#2")

    plan = reconcile([row], [morning, evening], [], FROZEN_NOW)

    assert [r["source_id"] for r, _, _ in plan.updates] == ["2026-09-20:LHR-JFK#3"]
    assert [f.key for f in plan.new_flights] == ["openflights_csv:2026-09-20:LHR-JFK"]


def test_a_displaced_record_skips_every_number_already_stored():
    rows = [_stored_at(8), _stored_at(18, source_id="2026-09-20:LHR-JFK#2")]
    dawn = _at(6, number="101")
    morning = _at(8, source_id="2026-09-20:LHR-JFK#2")
    evening = _at(18, source_id="2026-09-20:LHR-JFK#3")

    plan = reconcile(rows, [dawn, morning, evening], [], FROZEN_NOW)

    assert sorted(r["source_id"] for r, _, _ in plan.updates) == [
        "2026-09-20:LHR-JFK",
        "2026-09-20:LHR-JFK#2",
    ]
    assert [f.key for f in plan.new_flights] == ["openflights_csv:2026-09-20:LHR-JFK#3"]


def test_a_stored_route_the_feed_no_longer_lists_is_left_alone():
    """A numbered row on a route and day this run's records never mention takes
    no part in the remap, and does not disturb a route the feed does list."""
    gone = stored(
        source="openflights_csv",
        source_id="2026-09-21:LHR-JFK",
        flight_date="2026-09-21",
        departure_time="2026-09-21T09:00:00+00:00",
    )
    morning, evening = _at(8, number="175"), _at(18, source_id="2026-09-20:LHR-JFK#2")

    plan = reconcile([gone, _stored_at(18)], [morning, evening], [], FROZEN_NOW)

    assert [r["source_id"] for r, _, _ in plan.updates] == ["2026-09-20:LHR-JFK"]
    assert [f.key for f in plan.new_flights] == ["openflights_csv:2026-09-20:LHR-JFK#2"]
    assert plan.key_clashes == []


def test_an_unparsed_entry_that_took_the_stored_number_is_renumbered():
    """An earlier flight that cannot be parsed takes the stored key too, and
    without a number of its own it would be dropped as a key that parsed."""
    event = unparsed_event(source_id="2026-09-20:LHR-JFK", flight_date=date(2026, 9, 20))
    evening = _at(18, source_id="2026-09-20:LHR-JFK#2")

    plan = reconcile([_stored_at(18)], [evening], [event], FROZEN_NOW)

    assert [r["source_id"] for r, _, _ in plan.updates] == ["2026-09-20:LHR-JFK"]
    assert [e.key for e in plan.new_unparsed] == ["openflights_csv:2026-09-20:LHR-JFK#2"]


def test_an_unparsed_reading_of_a_remapped_key_follows_it():
    """An older export's unparsed reading of a key that also parsed is dropped,
    whichever key the parsed record ends up under."""
    evening = _at(18, source="flighty_csv", source_id="row:2026-09-20:LHR-JFK#2")
    older = unparsed_event(source="flighty_csv", source_id="row:2026-09-20:LHR-JFK#2")
    row = _stored_at(18, source="flighty_csv", source_id="row:2026-09-20:LHR-JFK")

    plan = reconcile([row], [evening], [older], FROZEN_NOW)

    assert [r["source_id"] for r, _, _ in plan.updates] == ["row:2026-09-20:LHR-JFK"]
    assert plan.new_unparsed == []


def test_a_new_flight_without_a_time_beside_a_stored_one_is_reported(capsys):
    untimed = record(source="openflights_csv", source_id="2026-09-20:LHR-JFK#2", number="175")
    row = _stored_at(18)

    plan = reconcile([row], [untimed], [], FROZEN_NOW)

    assert [f.key for f in plan.new_flights] == [untimed.key]
    assert plan.untimed_repeats == [(untimed, row)]
    _dry_run_report(plan, "out.csv")
    assert "UNTIMED?  BA175 LHR->JFK" in capsys.readouterr().out


def test_a_new_timed_flight_beside_an_untimed_row_is_reported():
    """The stored row is the side without a time: it names the row."""
    timed, untimed = _stored_at(6, source_id="2026-09-20:LHR-JFK#2"), _stored_at(None)
    dawn = _at(6, source_id="2026-09-20:LHR-JFK#2")
    morning = _at(8, source_id="2026-09-20:LHR-JFK#3", number="175")

    plan = reconcile([timed, untimed], [dawn, morning], [], FROZEN_NOW)

    assert plan.untimed_repeats == [(morning, untimed)]


def test_a_shared_departure_does_not_hide_a_new_untimed_flight():
    """A codeshare listed twice at the stored departure leaves the numbering
    as it is, and a new flight with no time beside it is still reported."""
    evening = _at(18)
    codeshare = _at(18, source_id="2026-09-20:LHR-JFK#2", number="6110")
    untimed = record(source="openflights_csv", source_id="2026-09-20:LHR-JFK#3", number="175")
    row = _stored_at(18, also_seen_as="openflights_csv:2026-09-20:LHR-JFK#2")

    plan = reconcile([row], [evening, codeshare, untimed], [], FROZEN_NOW)

    assert plan.untimed_repeats == [(untimed, row)]


def test_a_new_flight_is_not_reported_where_the_times_decide():
    """Both sides state a time, so the remap has settled it; and a route with
    no stored row has nothing to repeat."""
    morning, evening = _at(8, number="175"), _at(18, source_id="2026-09-20:LHR-JFK#2")
    other = record(source="openflights_csv", source_id="2026-09-20:LHR-BOS", destination="BOS")

    plan = reconcile([_stored_at(18)], [morning, evening, other], [], FROZEN_NOW)

    assert len(plan.new_flights) == 2
    assert plan.untimed_repeats == []


def test_a_shared_departure_keeps_the_numbering_and_reports_the_clash(capsys):
    """A codeshare listed twice shares one departure, so which of its two keys
    owns the stored row has no single answer. The numbering stands, and the
    morning flight filed against the evening row is reported."""
    morning = _at(8, number="175")
    evening = _at(18, source_id="2026-09-20:LHR-JFK#2")
    codeshare = _at(18, source_id="2026-09-20:LHR-JFK#3", number="6110")
    row = _stored_at(18, also_seen_as="openflights_csv:2026-09-20:LHR-JFK#2")

    plan = reconcile([row], [morning, evening, codeshare], [], FROZEN_NOW)

    assert [f.flight_number for _, f, _ in plan.updates] == ["175"]
    assert plan.key_clashes == [(morning, row)]
    _describe(plan)
    assert "under the key of the stored BA16 LHR->JFK on 2026-09-20" in capsys.readouterr().err
    _dry_run_report(plan, "out.csv")
    assert "CLASH?    BA175 LHR->JFK" in capsys.readouterr().out


def test_two_stored_rows_on_one_departure_keep_the_numbering():
    rows = [_stored_at(18), _stored_at(18, source_id="2026-09-20:LHR-JFK#2")]
    evening = _at(18)

    plan = reconcile(rows, [evening], [], FROZEN_NOW)

    assert [r["source_id"] for r, _, _ in plan.updates] == ["2026-09-20:LHR-JFK"]
    assert plan.key_clashes == []


def test_a_shared_departure_already_numbered_alike_is_not_a_clash():
    evening = _at(18)
    codeshare = _at(18, source_id="2026-09-20:LHR-JFK#2", number="6110")
    row = _stored_at(18, also_seen_as="openflights_csv:2026-09-20:LHR-JFK#2")

    plan = reconcile(
        [row, _stored_at(None, source_id="2026-09-20:LHR-JFK#3")],
        [evening, codeshare],
        [],
        FROZEN_NOW,
    )

    assert plan.key_clashes == []
    assert [r["source_id"] for r, _, _ in plan.updates] == ["2026-09-20:LHR-JFK"]


def test_a_displaced_record_skips_a_number_a_row_links_to():
    """A codeshare once listed under #2 and since removed from the source still
    has its key on the evening row. The morning flight must not take it."""
    row = _stored_at(18, also_seen_as="openflights_csv:2026-09-20:LHR-JFK#2")
    morning, evening = _at(8, number="175"), _at(18, source_id="2026-09-20:LHR-JFK#2")

    plan = reconcile([row], [morning, evening], [], FROZEN_NOW)

    assert [f.key for f in plan.new_flights] == ["openflights_csv:2026-09-20:LHR-JFK#3"]
    assert plan.unlinks == []


def _remapped_pair(env, monkeypatch, source):
    """Two upcoming flights stored out of the importer's order: the evening one
    on the unnumbered key, the morning one, added later, on #2, carrying a
    reason set by hand."""
    write, base = _ordinal_export(env, monkeypatch, source, day="2026-09-01")
    write(("117", "18:00"))
    assert run_sync(["sync", "--csv-path", "out.csv"]) == 0
    write(("175", "08:00"), ("117", "18:00"))
    assert run_sync(["sync", "--csv-path", "out.csv"]) == 0
    rows = read_csv(env / "out.csv")
    assert {r["flight_number"]: r["source_id"] for r in rows} == {"117": base, "175": f"{base}#2"}
    for row in rows:
        row["flight_reason"] = "business" if row["flight_number"] == "175" else "leisure"
    write_csv(env / "out.csv", rows)
    return write, base


@pytest.mark.parametrize("source", sorted(ORDINAL_SOURCES))
def test_a_retimed_flight_stored_out_of_order_keeps_its_row(env, monkeypatch, source):
    """Review of atdr/contrail#131: the morning flight on #2 is retimed. Its
    departure matches no row, and it used to be given #3 and stored twice."""
    write, base = _remapped_pair(env, monkeypatch, source)

    write(("175", "09:00"), ("117", "18:00"))
    assert run_sync(["sync", "--csv-path", "out.csv"]) == 0

    rows = {r["source_id"]: r for r in read_csv(env / "out.csv")}
    assert sorted(rows) == [base, f"{base}#2"]
    assert rows[f"{base}#2"]["departure_time"].startswith("2026-09-01T09:00")
    assert rows[f"{base}#2"]["flight_reason"] == "business"


@pytest.mark.parametrize("source", sorted(ORDINAL_SOURCES))
def test_two_retimed_flights_stored_out_of_order_keep_their_rows(env, monkeypatch, source, capsys):
    """Both flights retimed: neither departure matches, and the importer's
    numbering used to swap them, moving each hand-set reason onto the other
    flight. Paired in departure order instead, with a warning that it is."""
    write, base = _remapped_pair(env, monkeypatch, source)
    capsys.readouterr()

    write(("175", "09:00"), ("117", "19:00"))
    assert run_sync(["sync", "--csv-path", "out.csv"]) == 0

    rows = {r["flight_number"]: r for r in read_csv(env / "out.csv")}
    assert sorted(rows) == ["117", "175"]
    assert rows["175"]["source_id"] == f"{base}#2"
    assert rows["175"]["flight_reason"] == "business"
    assert rows["117"]["flight_reason"] == "leisure"
    assert "in departure order" in capsys.readouterr().err


def test_flights_retimed_in_the_source_order_are_not_a_guess():
    """Paired in departure order, but as the source numbers them anyway, so
    nothing is overridden and there is nothing to report."""
    rows = [_stored_at(8), _stored_at(18, source_id="2026-09-20:LHR-JFK#2")]
    morning, evening = _at(9), _at(19, source_id="2026-09-20:LHR-JFK#2")

    plan = reconcile(rows, [morning, evening], [], FROZEN_NOW)

    assert [(r["source_id"], f.key) for r, f, _ in plan.updates] == [
        ("2026-09-20:LHR-JFK", morning.key),
        ("2026-09-20:LHR-JFK#2", evening.key),
    ]
    assert plan.order_guesses == []
    assert plan.key_clashes == []


def test_a_guess_in_departure_order_is_reported(capsys):
    rows = [_stored_at(18), _stored_at(8, source_id="2026-09-20:LHR-JFK#2")]
    morning, evening = _at(9, number="175"), _at(19, source_id="2026-09-20:LHR-JFK#2")

    plan = reconcile(rows, [morning, evening], [], FROZEN_NOW)

    assert sorted((r["source_id"], f.flight_number) for r, f, _ in plan.updates) == [
        ("2026-09-20:LHR-JFK", "16"),
        ("2026-09-20:LHR-JFK#2", "175"),
    ]
    assert len(plan.order_guesses) == 2
    _dry_run_report(plan, "out.csv")
    assert "ORDER?    BA175 LHR->JFK" in capsys.readouterr().out


def test_a_flight_added_while_another_is_retimed_is_a_clash():
    """One more record than rows left over: which record is the retimed
    flight has no answer, so the numbering stands and the mismatch is reported."""
    morning = _at(8, number="175")
    evening = _at(19, source_id="2026-09-20:LHR-JFK#2")

    plan = reconcile([_stored_at(18)], [morning, evening], [], FROZEN_NOW)

    assert [f.flight_number for _, f, _ in plan.updates] == ["175"]
    assert [(f.flight_number, r["source_id"]) for f, r in plan.key_clashes] == [
        ("175", "2026-09-20:LHR-JFK")
    ]
    assert plan.order_guesses == []


def test_a_leftover_departure_two_records_share_is_not_paired():
    """A codeshare listed twice, retimed: one departure, two records, so the
    leftovers cannot be paired one to one."""
    evening = _at(19)
    codeshare = _at(19, source_id="2026-09-20:LHR-JFK#2", number="6110")

    plan = reconcile([_stored_at(18)], [evening, codeshare], [], FROZEN_NOW)

    assert [r["source_id"] for r, _, _ in plan.updates] == ["2026-09-20:LHR-JFK"]
    assert [f.key for f, _ in plan.key_clashes] == [evening.key]


# -- a flight edited in Flighty loses fields in the export (atdr/contrail#132) -

EDIT_HEADER = (
    "Date,Airline,Flight,From,To,Canceled,Gate Departure (Scheduled),"
    "Gate Arrival (Scheduled),PNR,Seat,Cabin Class,Flight Reason,Flight Flighty ID"
)


def _edit_line(day="2020-07-19", time="07:00", number="6157", cabin="", flight_id="", **kw):
    """One BRS-GVA row; ``cabin`` and a reason only before Flighty's edit blanks them."""
    cancelled = kw.get("cancelled", "false")
    reason = kw.get("reason", "LEISURE" if cabin else "")
    pnr, seat = ("ABC123", "1A") if cabin else ("", "")
    return (
        f"{day},EZY,{number},BRS,GVA,{cancelled},{day}T{time},,{pnr},{seat},{cabin},"
        f"{reason},{flight_id}"
    )


def _exports(directory, *exports):
    """Write each export, oldest first, dated a month apart."""
    directory.mkdir(exist_ok=True)
    for month, lines in enumerate(exports, 1):
        (directory / f"FlightyExport-2026-{month:02d}-01.csv").write_text(
            "\n".join([EDIT_HEADER, *lines]) + "\n"
        )


@pytest.fixture
def exports(env, monkeypatch):
    monkeypatch.delenv("TRIPIT_ICAL_URL")
    monkeypatch.setenv("FLIGHTY_CSV_PATH", str(env / "flighty"))
    return env / "flighty"


def test_a_log_rebuilt_after_an_edit_keeps_the_cabin_and_the_correction(env, exports, capsys):
    """The issue's flight: wrongly marked cancelled, then corrected with
    Flighty's edit, which drops the ID and blanks the cabin and reason. Rebuilt
    from both exports it was priced as cancelled, the older export's reading."""
    _exports(
        exports,
        [_edit_line(cabin="BUSINESS", flight_id="uuid-1", cancelled="true")],
        [_edit_line()],
    )

    assert run_sync(["sync"]) == 0

    (row,) = read_csv(env / "flight_emissions.csv")
    assert (row["source_id"], row["also_seen_as"]) == (
        "row:2020-07-19:BRS-GVA",
        "flighty_csv:uuid-1",
    )
    assert (row["status"], row["cabin_class_known"], row["flight_reason"]) == (
        "",
        "business",
        "leisure",
    )
    assert row["emissions_kg_actual"] == "300.0"
    assert "1 flight edited in Flighty lost" in capsys.readouterr().err


def test_a_stored_flight_keeps_its_id_and_counts_after_an_edit(env, exports):
    """Stored from the export before the edit. An export between that called it
    off stays the older reading, so it no longer cancels the departed row."""
    _exports(exports, [_edit_line(cabin="BUSINESS", flight_id="uuid-1")])
    assert run_sync(["sync"]) == 0
    FakeProvider.seen = []

    _exports(
        exports,
        [_edit_line(cabin="BUSINESS", flight_id="uuid-1")],
        [_edit_line(cabin="BUSINESS", flight_id="uuid-1", cancelled="true")],
        [_edit_line()],
    )
    assert run_sync(["sync"]) == 0

    (row,) = read_csv(env / "flight_emissions.csv")
    assert (row["source_id"], row["also_seen_as"]) == (
        "uuid-1",
        "flighty_csv:row:2020-07-19:BRS-GVA",
    )
    assert (row["status"], row["cabin_class_known"]) == ("", "business")
    assert row["emissions_kg_actual"] == "300.0"
    assert FakeProvider.seen == []  # nothing re-priced

    assert run_sync(["sync"]) == 0
    assert read_csv(env / "flight_emissions.csv") == [row]


@pytest.mark.parametrize("edited_first", [True, False], ids=["edit earlier", "edit later"])
def test_an_edit_beside_a_flight_that_never_had_an_id(env, exports, edited_first):
    """atdr/contrail#130's numbered keys: both rows lack an ID after the edit,
    so the edited flight joins the numbering. An earlier one takes the stored
    manual flight's key, which reconciliation moves back."""
    edit_time, manual_time = ("07:00", "19:00") if edited_first else ("19:00", "07:00")
    manual = _edit_line(time=manual_time, number="6159", cabin="ECONOMY")
    _exports(exports, [_edit_line(time=edit_time, cabin="BUSINESS", flight_id="uuid-e"), manual])
    assert run_sync(["sync"]) == 0
    stored = read_csv(env / "flight_emissions.csv")
    FakeProvider.seen = []

    _exports(
        exports,
        [_edit_line(time=edit_time, cabin="BUSINESS", flight_id="uuid-e"), manual],
        [_edit_line(time=edit_time), manual],
    )
    assert run_sync(["sync"]) == 0

    rows = {r["flight_number"]: r for r in read_csv(env / "flight_emissions.csv")}
    assert len(rows) == 2
    assert rows["6157"]["source_id"] == "uuid-e"
    assert rows["6157"]["cabin_class_known"] == "business"
    assert {k: rows[k]["source_id"] for k in rows} == {
        r["flight_number"]: r["source_id"] for r in stored
    }
    assert FakeProvider.seen == []
    after = read_csv(env / "flight_emissions.csv")
    assert run_sync(["sync"]) == 0
    assert read_csv(env / "flight_emissions.csv") == after

    # Rebuilt from the same exports, the edited flight is still business.
    (env / "flight_emissions.csv").unlink()
    assert run_sync(["sync"]) == 0
    rebuilt = {r["flight_number"]: r for r in read_csv(env / "flight_emissions.csv")}
    assert {k: r["cabin_class_known"] for k, r in rebuilt.items()} == {
        "6157": "business",
        "6159": "economy",
    }


def test_only_the_edited_of_two_flights_on_one_day_changes_key(env, exports):
    """Both had IDs; only the evening one was edited. The morning keeps its ID,
    so it is matched by key and the evening by its old ID through the link."""
    morning = _edit_line(time="07:00", cabin="ECONOMY", flight_id="uuid-m")
    _exports(exports, [morning, _edit_line(time="19:00", cabin="BUSINESS", flight_id="uuid-e")])
    assert run_sync(["sync"]) == 0
    FakeProvider.seen = []

    _exports(
        exports,
        [morning, _edit_line(time="19:00", cabin="BUSINESS", flight_id="uuid-e")],
        [morning, _edit_line(time="19:00")],
    )
    assert run_sync(["sync"]) == 0

    rows = read_csv(env / "flight_emissions.csv")
    assert [(r["source_id"], r["cabin_class_known"], r["also_seen_as"]) for r in rows] == [
        ("uuid-m", "economy", ""),
        ("uuid-e", "business", "flighty_csv:row:2020-07-19:BRS-GVA"),
    ]
    assert FakeProvider.seen == []

    (env / "flight_emissions.csv").unlink()
    assert run_sync(["sync"]) == 0
    rebuilt = read_csv(env / "flight_emissions.csv")
    assert [(r["source_id"], r["cabin_class_known"]) for r in rebuilt] == [
        ("uuid-m", "economy"),
        ("row:2020-07-19:BRS-GVA", "business"),
    ]


def test_a_displaced_record_keeps_the_number_its_own_row_links():
    """The unit form of the churn above: a record matched to its row by
    another key takes back the number that row already links, past links on
    other keys, rather than the next spare number."""
    base = "row:2026-09-20:LHR-JFK"
    edit = _at(8, source="flighty_csv", source_id=base, also_seen=["flighty_csv:uuid-e"])
    manual = _at(19, source="flighty_csv", source_id=f"{base}#2", number="175")
    rows = [
        _stored_at(19, source="flighty_csv", source_id=base, flight_number="175"),
        _stored_at(
            8,
            source="flighty_csv",
            source_id="uuid-e",
            also_seen_as=f"flighty_csv:codeshare flighty_csv:{base}#3",
        ),
    ]

    plan = reconcile(rows, [edit, manual], [], FROZEN_NOW)

    assert {f.key: r["source_id"] for r, f, _ in plan.updates} == {
        f"flighty_csv:{base}": base,
        f"flighty_csv:{base}#3": "uuid-e",
    }


def test_a_flight_deleted_in_flighty_is_still_read_from_an_older_export(env, exports):
    """An ID gone from the newest export with no edit to replace it, beside one
    that was edited: the deleted flight is read from the older export, as before."""
    deleted = "2020-07-20,EZY,6158,GVA,BRS,false,2020-07-20T10:00,,,,ECONOMY,,uuid-2"
    _exports(exports, [_edit_line(cabin="BUSINESS", flight_id="uuid-1"), deleted], [_edit_line()])

    assert run_sync(["sync"]) == 0

    rows = read_csv(env / "flight_emissions.csv")
    assert [(r["source_id"], r["cabin_class_known"]) for r in rows] == [
        ("row:2020-07-19:BRS-GVA", "business"),
        ("uuid-2", "economy"),
    ]


def test_a_numbered_alias_on_another_sources_row_keeps_its_number(env, monkeypatch):
    """Review of atdr/contrail#131: the evening OpenFlights flight keeps the
    unnumbered key, and the morning one is folded into TripIt's row as #2. Its
    number was not counted as stored, so every sync gave the morning flight a
    fresh one, #3, #4, and appended it to the TripIt row's links."""
    write, base = _ordinal_export(env, monkeypatch, "openflights_csv")
    write(("117", "18:00"))
    assert run_sync(["sync", "--csv-path", "out.csv"]) == 0

    feed = env / "tripit.ics"
    feed.write_text(
        "BEGIN:VCALENDAR\nVERSION:2.0\nBEGIN:VEVENT\nUID:morning@example.invalid\n"
        "DTSTART:20260301T080000Z\nDTEND:20260301T160000Z\nSUMMARY:BA175 LHR to JFK\n"
        "DESCRIPTION:[Flight] LHR to JFK\nEND:VEVENT\nEND:VCALENDAR\n"
    )
    monkeypatch.setenv("TRIPIT_ICAL_URL", str(feed))
    write(("175", "08:00"), ("117", "18:00"))
    assert run_sync(["sync", "--csv-path", "out.csv"]) == 0

    rows = {r["source"]: r for r in read_csv(env / "out.csv")}
    assert rows["openflights_csv"]["source_id"] == base
    assert rows["tripit_ical"]["also_seen_as"] == f"openflights_csv:{base}#2"

    snapshot = (env / "out.csv").read_text()
    for _ in range(2):
        assert run_sync(["sync", "--csv-path", "out.csv"]) == 0
        assert (env / "out.csv").read_text() == snapshot


def test_several_numbered_aliases_of_one_row_are_one_stored_flight():
    """A TripIt row holding two of the route's OpenFlights keys, one of them
    stale, is one flight at its departure, not two sharing it."""
    morning_row = _stored_at(
        8,
        source="tripit_ical",
        source_id="uid-morning",
        also_seen_as="openflights_csv:2026-09-20:LHR-JFK#2 openflights_csv:2026-09-20:LHR-JFK#3",
    )
    rows = [morning_row, _stored_at(18)]
    morning, evening = _at(8, number="175"), _at(18, source_id="2026-09-20:LHR-JFK#2")

    plan = reconcile(rows, [morning, evening], [], FROZEN_NOW)

    assert [(r["source_id"], f.key) for r, f, _ in plan.updates] == [
        ("2026-09-20:LHR-JFK", "openflights_csv:2026-09-20:LHR-JFK")
    ]
    assert [(r["source_id"], f.key) for r, f, _ in plan.duplicates] == [
        ("uid-morning", "openflights_csv:2026-09-20:LHR-JFK#2")
    ]
    assert plan.new_flights == []
    assert plan.key_clashes == []


def test_an_edit_that_calls_the_flight_off_cancels_the_row_stored_under_the_old_id(env, exports):
    """The edited row is the flight's only reading, so its cancellation speaks
    for the row stored under the ID it replaced."""
    _exports(exports, [_edit_line(cabin="BUSINESS", flight_id="uuid-1")])
    assert run_sync(["sync"]) == 0

    _exports(
        exports,
        [_edit_line(cabin="BUSINESS", flight_id="uuid-1")],
        [_edit_line(cancelled="true")],
    )
    assert run_sync(["sync"]) == 0

    (row,) = read_csv(env / "flight_emissions.csv")
    assert (row["source_id"], row["status"]) == ("uuid-1", "cancelled")


def test_a_survivor_keeps_what_the_record_it_folds_was_also_seen_as():
    """TripIt read first keeps the row; the edited Flighty record's old ID has
    to come with its key, or the join to the older export is lost."""
    tripit = record(source_id="t")
    flighty = record(source="flighty_csv", source_id="row:x", also_seen=["flighty_csv:uuid-1"])

    survivors, _, _ = _collapse(keyed(tripit, flighty))

    assert survivors[tripit.key].also_seen == ["flighty_csv:row:x", "flighty_csv:uuid-1"]


def test_a_hand_corrected_unparsed_row_gains_its_icao_code_once(env, monkeypatch, tmp_path, capsys):
    """A row 0.13 could not parse, whose airline its owner has corrected to IATA
    by hand, so the migration that moves an ICAO code finds none to move."""
    flight = {**next(csv.DictReader(FIXTURE_FLIGHTY.open())), "Airline": "QFA", "Flight": "12A"}
    export = tmp_path / "flighty.csv"
    write_csv(export, [flight])
    monkeypatch.setenv("FLIGHTY_CSV_PATH", str(export))
    monkeypatch.delenv("TRIPIT_ICAL_URL")
    path = env / "flight_emissions.csv"
    run_sync(["sync"])
    (stored_row,) = read_csv(path)
    assert (stored_row["carrier_code"], stored_row["carrier_icao_code"]) == ("QF", "QFA")
    write_csv(path, [{**stored_row, "carrier_icao_code": " ", "emissions_kg_economy": "50.0"}])
    capsys.readouterr()

    run_sync(["sync"])
    assert "1 stored flight(s) gained an ICAO airline code" in capsys.readouterr().out
    (filled,) = read_csv(path)
    assert (filled["carrier_icao_code"], filled["emissions_kg_economy"]) == ("QFA", "50.0")

    before = path.read_bytes()
    run_sync(["sync"])
    assert path.read_bytes() == before


def test_a_log_from_before_the_icao_column_is_left_alone_with_no_code_to_add(env, monkeypatch):
    """TripIt states no ICAO code, so a sync that changes nothing else must not
    rewrite the log just to add an empty column."""
    monkeypatch.delenv("FLIGHTY_CSV_PATH", raising=False)
    path = env / "flight_emissions.csv"
    run_sync(["sync"])
    write_csv(
        path, [{k: v for k, v in r.items() if k != "carrier_icao_code"} for r in read_csv(path)]
    )
    before = path.read_bytes()
    run_sync(["sync"])
    assert path.read_bytes() == before


def test_a_misspelt_cabin_is_warned_about_once_and_kept(env, capsys):
    run_sync(["sync"])
    path = env / "flight_emissions.csv"
    rows = read_csv(path)
    rows[0]["cabin_class_known"] = "busness"
    LocalCSVStorage(str(path)).save(rows)
    capsys.readouterr()

    assert run_sync(["sync", "--passport"]) == 0

    err = capsys.readouterr().err
    assert err.count("line 2: cabin_class_known is 'busness'") == 1
    assert read_csv(path)[0]["cabin_class_known"] == "busness"

    assert main(["passport"]) == 0
    assert "'busness'" in capsys.readouterr().err


def test_a_column_wrong_on_every_row_does_not_fill_the_screen(env, capsys):
    row = dict.fromkeys(CSV_FIELDS, "") | {"source": "tripit_ical", "flight_date": "05/08/2026"}
    path = env / "flight_emissions.csv"
    LocalCSVStorage(str(path)).save([{**row, "source_id": str(n)} for n in range(12)])

    assert main(["passport"]) == 0

    err = capsys.readouterr().err
    assert "12 value(s)" in err
    assert err.count("flight_date is") == 10
    assert "and 2 more" in err
