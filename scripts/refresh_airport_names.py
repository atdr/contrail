#!/usr/bin/env python3
"""Regenerate ``src/contrail/data/airport_names.csv`` from OurAirports.

Passport shows airport names and cities from this table. ``airportsdata`` keeps
cities in the local language on purpose ("Sevilla", "Roma"), so its names alone
miss the ones a reader searches for in English. It stays the source of time
zones, coordinates and countries, and of the name of any airport this table
lacks.

OurAirports (https://ourairports.com/data/) is public domain, so the result can
be vendored. Names and cities are copied as they are, apart from outer
whitespace: this script only chooses rows. There is no corrections list. Fix a
wrong name at OurAirports and re-run.

A code is kept only where both sources put it at about the same place. Where
they do not, it means a different airport in each, and the ``airportsdata`` name
is the right one.

Run it by hand when the table looks stale; it needs network, so CI never does:

    ./venv/bin/python scripts/refresh_airport_names.py
"""

from __future__ import annotations

import csv
import io
import math
import os
import re
from collections import defaultdict
from pathlib import Path

import airportsdata
import requests

from contrail import __version__

SOURCE_URL = "https://davidmegginson.github.io/ourairports-data/airports.csv"
OUTPUT = Path(__file__).resolve().parent.parent / "src" / "contrail" / "data" / "airport_names.csv"
USER_AGENT = f"contrail/{__version__} (https://github.com/atdr/contrail)"
REQUEST_TIMEOUT = 180

# Further apart than this, the two sources mean different airports by one code.
MAX_DISTANCE_KM = 30
# A full run keeps several thousand airports. Far fewer means a truncated or
# changed download, which must not replace a good table.
MINIMUM_ROWS = 6000

# Which of several rows under one code wins: scheduled service first, then size.
TYPE_RANK = {"large_airport": 3, "medium_airport": 2, "small_airport": 1}


def fetch() -> list[dict]:
    resp = requests.get(SOURCE_URL, headers={"User-Agent": USER_AGENT}, timeout=REQUEST_TIMEOUT)
    resp.raise_for_status()
    # Decoded here rather than from resp.text, which guesses when no charset is sent.
    return list(csv.DictReader(io.StringIO(resp.content.decode("utf-8"), newline="")))


def distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance, by the haversine formula."""
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    haversine = (
        math.sin((phi2 - phi1) / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    )
    return 2 * 6371.0088 * math.asin(math.sqrt(min(1.0, haversine)))


def rank(source: dict) -> tuple[bool, int]:
    return source["scheduled_service"] == "yes", TYPE_RANK.get(source["type"], 0)


def build_rows(sources: list[dict], known: dict) -> tuple[list[dict], dict]:
    """Choose one row per code in ``known``, and count the codes left out.

    ``known`` is ``airportsdata.load("IATA")``.
    """
    present: set[str] = set()
    nearby: dict[str, list[dict]] = defaultdict(list)
    for source in sources:
        code = source["iata_code"].strip()
        if not re.fullmatch(r"[A-Z0-9]{3}", code) or source["type"] == "closed":
            continue
        entry = known.get(code)
        if entry is None:
            continue
        present.add(code)
        apart = distance_km(
            float(entry["lat"]),
            float(entry["lon"]),
            float(source["latitude_deg"]),
            float(source["longitude_deg"]),
        )
        if apart <= MAX_DISTANCE_KM:
            nearby[code].append(source)

    rows: list[dict] = []
    ambiguous: list[str] = []
    for code, candidates in sorted(nearby.items()):
        best = max(rank(candidate) for candidate in candidates)
        winners = [candidate for candidate in candidates if rank(candidate) == best]
        if len(winners) > 1:
            ambiguous.append(code)
            continue
        rows.append(
            {
                "iata": code,
                "name": winners[0]["name"].strip(),
                "city": winners[0]["municipality"].strip(),
            }
        )

    left_out = {
        "missing": sorted(set(known) - present - {""}),
        "distant": sorted(present - set(nearby)),
        "ambiguous": ambiguous,
    }
    return rows, left_out


def write_table(rows: list[dict]) -> None:
    """Replace the table whole, so an interrupted run leaves the old one."""
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    partial = OUTPUT.with_name(f"{OUTPUT.name}.partial")
    try:
        # LF, not the csv module's default CRLF, for the reason given in
        # refresh_airline_codes.py.
        with open(partial, "w", newline="\n", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=["iata", "name", "city"], lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
        os.replace(partial, OUTPUT)
    finally:
        partial.unlink(missing_ok=True)


def main() -> int:
    print(f"Downloading {SOURCE_URL} ...")
    sources = fetch()
    print(f"  {len(sources)} row(s) returned.")

    rows, left_out = build_rows(sources, airportsdata.load("IATA"))
    if len(rows) < MINIMUM_ROWS:
        print(f"Only {len(rows)} airport(s), fewer than {MINIMUM_ROWS}: not overwriting {OUTPUT}.")
        return 1
    write_table(rows)

    print(f"Wrote {len(rows)} airport(s) to {OUTPUT}.")
    print(f"  {len(left_out['missing'])} airportsdata code(s) are not in OurAirports.")
    print(f"  {len(left_out['distant'])} dropped as over {MAX_DISTANCE_KM} km apart.")
    print(f"  {len(left_out['ambiguous'])} dropped as ambiguous.")
    for code in left_out["ambiguous"]:
        print(f"    {code}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
