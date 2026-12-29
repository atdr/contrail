"""CSV storage backend. The columns and their values are in ``contrail.schema``.

Three schema decisions worth knowing:

- ``emissions_kg_actual`` records the cabin actually flown where the source
  knows it, falling back to economy. The per-cabin reference columns are all
  still there beside it, so a cabin-aware importer improves this number
  without the file gaining a second, competing notion of "the" figure.
- ``also_seen_as`` carries the keys *other* sources use for the same flight, not
  the row's own — that is already in ``source``/``source_id``. It is there to be
  joined on: the row keeps only what contrail needs to price a flight, and the
  link is what reaches everything else the original export holds (seat, PNR, tail
  number). Space-separated rather than comma, so the column survives hand editing
  and the README's ``awk`` one-liner; sorted, so an unchanged row stays
  byte-identical between runs.
- There is **no** running-total column. This file is a record of flights;
  totalling it is the job of whatever reads it.
  A stored aggregate would go stale against hand edits and would rewrite every
  row after any backfilled flight.
"""

from __future__ import annotations

import contextlib
import csv
import os
import re
import tempfile
from collections.abc import Sequence

from contrail.schema import CSV_FIELDS, PRICED_CABINS, Status, unrecognized

# Columns that identify a pre-v0.1.0 CSV.
LEGACY_ID_FIELD = "tripit_uid"
LEGACY_CUMULATIVE_FIELD = "cumulative_kg_economy"

# Columns contrail used to write and no longer does. Dropped on read, so they
# don't survive indefinitely as if they were a column someone added by hand.
RETIRED_FIELDS = frozenset({LEGACY_CUMULATIVE_FIELD, "cumulative_kg_actual"})


def is_legacy_row(row: dict) -> bool:
    """True if this row uses the pre-v0.1.0 schema."""
    return LEGACY_ID_FIELD in row and "source_id" not in row


def migrate_legacy_row(row: dict) -> dict:
    """Bring a pre-v0.1.0 row up to the current schema, in memory.

    Without this, pointing contrail at such a CSV would fail to recognise any of
    its rows, re-import every flight, and re-price the lot.
    """
    migrated = {field: row.get(field, "") for field in CSV_FIELDS}
    migrated["source"] = "tripit_ical"
    migrated["source_id"] = row.get(LEGACY_ID_FIELD, "")
    migrated["cabin_class_known"] = ""
    # That schema had no notion of an "actual" cabin, so economy is the honest
    # carry-over.
    migrated["emissions_kg_actual"] = row.get("emissions_kg_economy", "")
    return migrated


def row_key(row: dict) -> str:
    """Namespaced dedup key for a stored row."""
    return f"{row.get('source', '')}:{row.get('source_id', '')}"


def extra_fields(rows: Sequence[dict]) -> list[str]:
    """Columns present in the data that contrail doesn't own.

    Hand-editing the CSV is a documented workflow, so a column someone added
    themselves (``notes``, say) is preserved rather than silently dropped on the
    next sync.
    """
    known = set(CSV_FIELDS) | RETIRED_FIELDS
    extra: list[str] = []
    for row in rows:
        for field in row:
            if field not in known:
                known.add(field)
                extra.append(field)
    return extra


def is_cancelled(row: dict) -> bool:
    return (row.get("status") or "").strip().lower() == Status.CANCELLED


def actual_kg(row: dict) -> str:
    """Pick the per-cabin column matching ``cabin_class_known``, else economy.

    A cancelled flight yields nothing, which is the whole mechanism for keeping
    it out of any total: ``normalize_rows`` stops re-deriving the column,
    ``total_kg`` stops summing it, and so does anything else reading the CSV.
    The per-cabin figures are deliberately left intact — once a flight is in the
    past TIM will never price it again, so a figure discarded on a mistaken
    cancellation could not be recovered.
    """
    if is_cancelled(row):
        return ""
    cabin = (row.get("cabin_class_known") or "").strip().lower()
    if cabin in PRICED_CABINS:
        value = row.get(f"emissions_kg_{cabin}", "")
        if value not in (None, ""):
            return value
    return row.get("emissions_kg_economy", "")


def _first_line(last_line: int, row: dict) -> int:
    """The line a row starts on. The reader knows only the one it ended on, and
    ``raw_summary`` can hold line breaks. So can cells past the end of the
    header, which it keeps in a list, while a missing cell is None."""
    cells = []
    for value in row.values():
        cells += value if isinstance(value, list) else [value or ""]
    return last_line - sum(len(re.findall(r"\r\n|\r|\n", cell)) for cell in cells)


class LocalCSVStorage:
    """Reads and writes the flight log as a CSV file on local disk."""

    id = "local_csv"

    def __init__(self, path: str):
        self.path = path
        # What the last load found that contrail does not recognize, each as a
        # line to show. For the caller to print, because `sync --passport` loads
        # the log twice and should say it once.
        self.warnings: list[str] = []

    def load(self) -> list[dict]:
        self.warnings = []
        if not os.path.exists(self.path):
            return []
        rows = []
        with open(self.path, newline="", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            for raw in reader:
                if is_legacy_row(raw):
                    row = migrate_legacy_row(raw)
                else:
                    row = {k: v for k, v in raw.items() if k not in RETIRED_FIELDS}
                rows.append(row)
                self.warnings += [
                    f"line {_first_line(reader.line_num, raw)}: "
                    f"{found.column} is {found.value!r}, {found.expected}"
                    for found in unrecognized(row)
                ]
        return rows

    def save(self, rows: Sequence[dict]) -> None:
        parent = os.path.dirname(os.path.abspath(self.path))
        os.makedirs(parent, exist_ok=True)

        fieldnames = CSV_FIELDS + extra_fields(rows)

        # Write to a temp file in the same directory, then rename over the
        # target. Opening the CSV directly with "w" truncates it before a single
        # row is written, so a crash, a cron timeout, or a full disk mid-write
        # would leave nothing behind — and a TripIt feed only exposes recent and
        # upcoming trips, so older history could not be re-fetched.
        fd, tmp_path = tempfile.mkstemp(dir=parent, prefix=".contrail-", suffix=".csv")
        try:
            with os.fdopen(fd, "w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(
                    f, fieldnames=fieldnames, extrasaction="ignore", lineterminator="\n"
                )
                writer.writeheader()
                for row in rows:
                    writer.writerow({field: row.get(field, "") for field in fieldnames})
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, self.path)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp_path)
            raise
