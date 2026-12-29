"""Building a row of the flight log from what a source and a provider said.

Every value is a string and every column is set, so a fresh row compares equal
to the same row loaded back from the file.
"""

from __future__ import annotations

from contrail.models import EmissionsResult, FlightRecord, UnparsedEvent
from contrail.schema import EmissionsSource, Status
from contrail.storage.local_csv import actual_kg


def _grams_to_kg(grams) -> str:
    """Grams to kilograms, as a string.

    Every value in a row dict is a string, so a freshly built row and one loaded
    back from the CSV compare and aggregate identically.
    """
    return "" if grams is None else str(round(grams / 1000, 3))


def flight_row(flight: FlightRecord, result: EmissionsResult | None, now_iso: str) -> dict:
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
        "status": Status.CANCELLED if flight.cancelled else "",
        "cabin_class_known": flight.cabin_class or "",
        "aircraft_type": flight.aircraft_type or "",
        "flight_reason": flight.flight_reason or "",
        "emissions_source": result.method if result else EmissionsSource.NO_DATA,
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


def unparsed_row(event: UnparsedEvent, now_iso: str) -> dict:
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
        "emissions_source": EmissionsSource.UNPARSED,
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
