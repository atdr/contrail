"""The model of a flight log row, and everything that has to agree with it."""

import re
from datetime import UTC, date, datetime
from decimal import Decimal
from importlib.resources import files
from pathlib import Path

import pytest

import contrail.storage
import contrail.storage.local_csv
from contrail.models import EmissionsResult, FlightRecord, UnparsedEvent
from contrail.resync import QUALITY
from contrail.rows import flight_row, unparsed_row
from contrail.schema import (
    CABIN_KG_FIELDS,
    CSV_FIELDS,
    CabinClass,
    ContrailsImpact,
    EmissionsDataSource,
    EmissionsSource,
    FlightReason,
    LogRow,
    Status,
    unrecognized,
)

README = Path(__file__).parent.parent / "README.md"
NOW = "2026-08-01T12:00:00+00:00"

FIXED_VALUES = {
    "status": Status,
    "cabin_class_known": CabinClass,
    "flight_reason": FlightReason,
    "emissions_source": EmissionsSource,
    "emissions_data_source": EmissionsDataSource,
    "contrails_impact": ContrailsImpact,
}


def readme_columns() -> dict[str, str]:
    """Each column named in the README's table, with what the table says of it."""
    section = README.read_text(encoding="utf-8").split("## CSV columns", 1)[1].split("\n#", 1)[0]
    columns = {}
    for line in section.splitlines():
        if not line.startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        names = re.findall(r"`(\w+)`", cells[0])
        for name in names:
            # `emissions_kg_first` / `_business` gives the later ones by suffix.
            full = f"emissions_kg{name}" if name.startswith("_") else name
            columns[full] = cells[1]
    return columns


def test_the_header_is_exactly_this():
    """Spelled out on purpose. The names and their order are promised for 1.x,
    and contrail-gh ships this header, so changing it has to be a decision."""
    assert ",".join(CSV_FIELDS) == (
        "sync_timestamp,source,source_id,also_seen_as,flight_date,carrier_code,flight_number,"
        "operating_carrier_code,operating_flight_number,carrier_icao_code,origin,destination,"
        "departure_time,arrival_time,status,cabin_class_known,aircraft_type,flight_reason,"
        "emissions_source,model_version,emissions_data_source,contrails_impact,distance_km,"
        "aircraft_match,emissions_kg_first,emissions_kg_business,emissions_kg_premium_economy,"
        "emissions_kg_economy,emissions_kg_actual,raw_summary"
    )


def test_the_names_contrail_gh_imports_are_the_same_list():
    assert contrail.storage.CSV_FIELDS is CSV_FIELDS
    assert contrail.storage.local_csv.CSV_FIELDS is CSV_FIELDS


def test_every_column_says_what_it_means():
    assert [name for name, field in LogRow.model_fields.items() if not field.description] == []
    assert set(CABIN_KG_FIELDS) <= set(CSV_FIELDS)


def test_the_readme_lists_every_column_in_order():
    assert list(readme_columns()) == CSV_FIELDS


@pytest.mark.parametrize("column", FIXED_VALUES)
def test_the_readme_lists_every_fixed_value(column):
    meaning = readme_columns()[column]
    assert [value for value in FIXED_VALUES[column] if f"`{value}`" not in meaning] == []


def test_passport_handles_every_kind_of_estimate():
    panel = files("contrail.passport").joinpath("panel.js").read_text(encoding="utf-8")
    table = re.search(r"const SOURCES = \{(.*?)\};", panel, re.DOTALL).group(1)
    assert set(re.findall(r"^\s*(\w+):", table, re.MULTILINE)) == set(EmissionsSource)


def test_every_kind_of_estimate_has_a_rank():
    """One without a rank would count as the worst, and any other replace it."""
    assert set(QUALITY) - {""} == set(EmissionsSource)


def test_passport_compares_only_with_kinds_that_exist():
    folder = files("contrail.passport")
    scripts = [f.read_text(encoding="utf-8") for f in folder.iterdir() if f.name.endswith(".js")]
    compared = re.findall(r'emissionsSource === "(\w+)"', "\n".join(scripts))
    assert compared
    assert set(compared) <= set(EmissionsSource)


def test_a_row_contrail_builds_sets_every_column_and_is_recognized():
    flight = FlightRecord(
        source="flighty_csv",
        source_id="uuid-1",
        flight_date=date(2026, 8, 5),
        carrier_code="BA",
        flight_number="896",
        origin="LHR",
        destination="JFK",
        departure_time=datetime(2026, 8, 5, 9, 30, tzinfo=UTC),
        cabin_class=CabinClass.BUSINESS,
        flight_reason=FlightReason.LEISURE,
        cancelled=True,
    )
    result = EmissionsResult(
        method=EmissionsSource.EXACT,
        model_version="3.0.0+20260814",
        grams_economy=253123,
        grams_business=812500,
        data_source="TIM",
        contrails_impact="moderate",
        distance_km=5540,
    )
    event = UnparsedEvent("tripit_ical", "uid-1", "Flight\nto somewhere")

    for built in (
        flight_row(flight, result, NOW),
        flight_row(flight, None, NOW),
        unparsed_row(event, NOW),
    ):
        assert set(built) == set(CSV_FIELDS)
        assert all(isinstance(value, str) for value in built.values())
        assert unrecognized(built) == []


def test_the_model_reads_a_stored_row_as_typed_values():
    row = LogRow.model_validate(
        {"flight_date": "2026-08-05", "distance_km": "126.0", "emissions_kg_economy": "253.123"}
    )
    assert row.flight_date == date(2026, 8, 5)
    assert row.distance_km == 126
    assert row.emissions_kg_economy == Decimal("253.123")
    assert row.cabin_class_known is None


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("cabin_class_known", "Business "),
        ("cabin_class_known", "private"),
        ("status", "Cancelled"),
        ("flight_reason", "Personal"),
        ("emissions_data_source", "easa"),
        ("contrails_impact", "Severe"),
        ("emissions_kg_economy", " 1e2 "),
        ("distance_km", "126.0"),
        ("departure_time", "2026-08-05T09:30:00+01:00"),
        ("sync_timestamp", "2026-08-05T09:30:00"),  # nothing reads its offset
        ("flight_date", "  "),
        ("source", "a_newer_importer"),
        ("notes", "a column of someone's own"),
    ],
)
def test_a_value_contrail_can_use_is_recognized(column, value):
    assert unrecognized({column: value}) == []


@pytest.mark.parametrize(
    ("column", "value", "expected"),
    [
        ("cabin_class_known", "Busness", "'premium_economy'"),
        ("status", "canceled", "'cancelled'"),
        ("emissions_source", "Exact", "'exact'"),  # sync compares it exactly
        ("flight_date", "05/08/2026", "2026-08-05"),
        ("flight_date", "20260805", "2026-08-05"),
        ("departure_time", "2026-08-05T09:30:00", "offset"),
        ("departure_time", "2026-08-05T09:30:00+01:00 ", "2026-08-05T09:30:00"),  # lost in Passport
        ("arrival_time", "half nine", "2026-08-05T09:30:00"),
        ("emissions_kg_actual", "1,204.5", "decimal"),
        ("emissions_kg_first", "-3", "greater than or equal to 0"),
        ("emissions_kg_first", "nan", "finite"),
        ("distance_km", "far", "integer"),
    ],
)
def test_a_value_contrail_cannot_use_is_named_as_typed(column, value, expected):
    row = {column: value}
    (found,) = unrecognized(row)
    assert (found.column, found.value) == (column, value)
    assert found.expected.startswith("should")
    assert expected in found.expected
    assert row == {column: value}
