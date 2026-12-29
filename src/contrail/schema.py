"""What a row of the flight log may hold: the one place it is written down.

:class:`LogRow` gives every column its type and meaning, in the order the file
has them, and the enums give the values of each column that has a fixed list.
Everything else draws on these.

The model describes and checks. It does not carry the rows: sync reads, compares
and writes plain dicts of strings, so that an unchanged row stays identical to
the byte. :func:`unrecognized` looks at such a dict and changes nothing.

A value the model does not recognize is worth a warning and never an error. A
newer contrail, or Google, can bring a value this version has not heard of, and
docs/stability.md asks every reader to treat one as unknown.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, NamedTuple

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
)


class Status(StrEnum):
    """Blank means an ordinary flight, booked or flown."""

    CANCELLED = "cancelled"


class CabinClass(StrEnum):
    # The first four in the order TIM reports them.
    FIRST = "first"
    BUSINESS = "business"
    PREMIUM_ECONOMY = "premium_economy"
    ECONOMY = "economy"
    # Only ever entered by hand. TIM has no figure for it, so such a flight
    # counts at the economy one, and Passport shows the cabin as Private.
    PRIVATE = "private"


# The cabins TIM gives a figure for, and the column holding each figure.
PRICED_CABINS = (
    CabinClass.FIRST,
    CabinClass.BUSINESS,
    CabinClass.PREMIUM_ECONOMY,
    CabinClass.ECONOMY,
)
CABIN_KG_FIELDS = tuple(f"emissions_kg_{cabin}" for cabin in PRICED_CABINS)


class FlightReason(StrEnum):
    """Why the trip was taken. No figure depends on it: it is there so that
    whatever reads the CSV can split business travel out of a total."""

    BUSINESS = "business"
    LEISURE = "leisure"
    PERSONAL = "personal"
    CREW = "crew"


class EmissionsSource(StrEnum):
    """The kind of estimate a row holds."""

    EXACT = "exact"
    TYPICAL_ROUTE_AVERAGE = "typical_route_average"
    NO_DATA = "no_data"
    UNPARSED = "unparsed"


class EmissionsDataSource(StrEnum):
    TIM = "TIM"
    EASA = "EASA"


class ContrailsImpact(StrEnum):
    NEGLIGIBLE = "negligible"
    MODERATE = "moderate"
    SEVERE = "severe"


def _lower(value):
    return value.strip().lower() if isinstance(value, str) else value


def _upper(value):
    return value.strip().upper() if isinstance(value, str) else value


def _day(value):
    if not isinstance(value, str):
        return value
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        parsed = None
    # Python also reads forms such as 20260805, which contrail does not.
    if parsed is None or parsed.isoformat() != value:
        raise ValueError("should be a date written like 2026-08-05")
    return parsed


def _timestamp(value):
    if not isinstance(value, str):
        return value
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        raise ValueError("should be a time written like 2026-08-05T09:30:00+00:00") from None


def _instant(value):
    # A stray space around it is refused too: sync would strip one from a
    # departure, but Passport would show the flight without its time.
    parsed = _timestamp(value)
    if isinstance(parsed, datetime) and parsed.tzinfo is None:
        raise ValueError("should end with an offset from UTC, like +01:00")
    return parsed


# Each type accepts what the code reading the column accepts, and no more, so a
# value that works never draws a warning: a cabin of "Business" is read as
# business, while an estimate kind is compared exactly.
Text = str | None
Day = Annotated[date | None, BeforeValidator(_day)]
Timestamp = Annotated[datetime | None, BeforeValidator(_timestamp)]
Instant = Annotated[datetime | None, BeforeValidator(_instant)]
Kilograms = Annotated[Decimal | None, Field(ge=0, allow_inf_nan=False)]
Kilometres = Annotated[int | None, Field(ge=0)]


class LogRow(BaseModel):
    """One flight. The order of the fields is the order of the columns.

    Every field may be blank: a row holds what its source stated, and an older
    log lacks the newer columns.
    """

    model_config = ConfigDict(extra="ignore")

    sync_timestamp: Timestamp = Field(None, description="When the row was added, in UTC")
    source: Text = Field(None, description="Importer id, e.g. tripit_ical")
    source_id: Text = Field(None, description="The importer's own id for the flight")
    also_seen_as: Text = Field(
        None, description="Other sources' keys for this same flight, space-separated"
    )
    flight_date: Day = Field(None, description="Departure date, local to the origin")
    carrier_code: Text = Field(None, description="e.g. UA, as booked (the marketing carrier)")
    flight_number: Text = Field(None, description="e.g. 523, as booked")
    operating_carrier_code: Text = Field(
        None, description="Who actually flies it; differs on a codeshare"
    )
    operating_flight_number: Text = Field(None, description="Blank when the source does not say")
    carrier_icao_code: Text = Field(None, description="e.g. UAL, if the source gives one")
    origin: Text = Field(None, description="IATA airport code")
    destination: Text = Field(None, description="IATA airport code")
    departure_time: Instant = Field(
        None, description="In the origin's timezone; blank for all-day events"
    )
    arrival_time: Instant = Field(
        None, description="In the destination's timezone; blank when unstated"
    )
    status: Annotated[Status | None, BeforeValidator(_lower)] = Field(
        None, description="Blank if flown or booked"
    )
    cabin_class_known: Annotated[CabinClass | None, BeforeValidator(_lower)] = Field(
        None, description="The cabin the source reported, else blank"
    )
    aircraft_type: Text = Field(
        None, description="The airframe as the source names it; TIM never names one"
    )
    flight_reason: Annotated[FlightReason | None, BeforeValidator(_lower)] = Field(
        None, description="Why the trip was taken, if the source says"
    )
    emissions_source: EmissionsSource | None = Field(None, description="The kind of estimate")
    model_version: Text = Field(None, description="Full TIM version, e.g. 3.0.0+20260814")
    # Not plain `source`: that is the importer id.
    emissions_data_source: Annotated[EmissionsDataSource | None, BeforeValidator(_upper)] = Field(
        None, description="Whose figure TIM passed on"
    )
    contrails_impact: Annotated[ContrailsImpact | None, BeforeValidator(_lower)] = Field(
        None, description="TIM's contrails warming bucket"
    )
    distance_km: Kilometres = Field(None, description="The distance TIM used")
    aircraft_match: Text = Field(
        None, description="How well TIM matched an airframe; it never names one"
    )
    emissions_kg_first: Kilograms = Field(None, description="Per-passenger CO2e in first")
    emissions_kg_business: Kilograms = Field(None, description="Per-passenger CO2e in business")
    emissions_kg_premium_economy: Kilograms = Field(
        None, description="Per-passenger CO2e in premium economy"
    )
    emissions_kg_economy: Kilograms = Field(None, description="Per-passenger CO2e in economy")
    emissions_kg_actual: Kilograms = Field(
        None, description="The cabin flown if known, else economy"
    )
    raw_summary: Text = Field(None, description="Original source text, for unparsed rows")

    @field_validator("*", mode="before")
    @classmethod
    def _blank_is_unset(cls, value):
        return None if isinstance(value, str) and not value.strip() else value


CSV_FIELDS = list(LogRow.model_fields)


class Unrecognized(NamedTuple):
    column: str
    value: str
    expected: str  # finishes a sentence: "should be ..."


def unrecognized(row: dict) -> list[Unrecognized]:
    """The values in a stored row that contrail cannot make sense of.

    Columns contrail does not own are not looked at, and neither is a missing
    one. The row is left as it is.
    """
    try:
        LogRow.model_validate({field: row.get(field) for field in CSV_FIELDS})
    except ValidationError as exc:
        return [
            Unrecognized(
                str(error["loc"][0]),
                str(row[error["loc"][0]]),
                error["msg"].removeprefix("Value error, ").replace("Input should", "should", 1),
            )
            for error in exc.errors(include_url=False)
        ]
    return []
