# The CSV, and what it is for

**It is a record of flights, not an analysis of them.**

It is also not a copy of its sources. A row carries what contrail needs to price
a flight and identify it again; seat, PNR, tail number and terminals stay in the
export they came from. `also_seen_as` is the join back to them — see the README.
Widening the schema to absorb another source's columns is the thing this file
exists to argue against.

`arrival_time` is one deliberate addition beyond pricing and identity. Together
with `departure_time`, it lets Passport calculate scheduled block duration
without estimating time from route length. Both values are instants with the
source airport's local offset. Either may be blank when the source does not
state it.

Passport's route distance is deliberately not another CSV column. It applies
one reproducible Haversine great-circle calculation to the bundled coordinates
for every airport pair when the HTML is generated. `distance_km` remains the
distance TIM reported as provenance for its emissions calculation, and Passport
does not overwrite or substitute it.

## Where the columns are defined

`LogRow` in `src/contrail/schema.py` is a [Pydantic](https://docs.pydantic.dev/)
model of one row. It gives each column its type and meaning, and its fields are
the columns in order: `CSV_FIELDS` is built from it. The fixed values, such as
the kinds of estimate, are enums beside it. Add a column or a value there, then
in the README's table and, for a kind of estimate, in Passport's `panel.js`.
Tests fail if either is missed. A row is built from a flight in `rows.py`.

The model only describes and checks. Sync still reads, compares and writes dicts
of strings. When a log is loaded, `unrecognized()` lists the values the model
does not accept, and the CLI prints them as warnings. It never refuses a log or
changes a value, because a newer contrail or Google may have written something
this version does not know. Each column accepts whatever the code that reads it
accepts, so a value that works draws no warning: `Business` is a cabin.

## No running total

There is no `cumulative_*` column, and one shouldn't be added. A stored
aggregate goes stale the moment a row is hand-edited, and one backfilled flight
rewrites every row after it — noise in a file that lives in git. `total_kg()`
computes a total for display; readers sum the column themselves.

Never document that sum by column _number_. Adding the operating columns once
turned the README's `$16` into `emissions_kg_premium_economy`, a 23%
overstatement that looked entirely plausible. The documented one-liner looks the
column up by header name.

## Invariants

- **The file is UTF-8.** A byte order mark is accepted on read, since Excel adds
  one, and never written. A save always rewrites the file through the csv
  module with LF line endings, so a file saved with CRLF or unusual quoting is
  normalized; dropping the mark is just one more part of that.
- **Every value in a row dict is a string**, so a freshly built row compares
  equal to the same row loaded back from the CSV. The no-op-write check depends
  on it, which is why every row builder must set every column.
- **`normalize_rows` re-derives `emissions_kg_actual` on every pass.** That is
  what makes hand-editing work: fill in a figure on an `unparsed` row, or correct
  `cabin_class_known`, and the next sync picks it up.
- **A cancelled row keeps its per-cabin figures**; only `emissions_kg_actual` is
  cleared, via `actual_kg`. That single point is what drops it from every total,
  including the README's one-liner, with no reader needing to know the `status`
  column exists.
- **Columns the user added are preserved.** Hand-editing is documented, so a
  `notes` column survives a sync. Columns contrail has retired are dropped on
  read so they don't linger as if hand-added.
- **`also_seen_as` is space-separated and sorted.** Space rather than comma so
  the column needs no quoting and survives both hand-editing and the README's
  `awk` one-liner; sorted so a row whose content hasn't changed stays
  byte-identical between runs, and contrail-gh doesn't commit a reshuffled
  column every day.
- **`save` writes to a temp file and `os.replace`s it**, with an `fsync`. TripIt's
  feed only exposes recent and upcoming trips, so a half-written CSV would lose
  history that cannot be re-fetched.

## Older files

A CSV using the pre-v0.1.0 schema (`tripit_uid`, `cumulative_kg_economy`) is
migrated in memory on read. Without it, pointing contrail at one would fail to
recognise any row, re-import every flight and re-price the lot.

This stays for all of 1.x, as [stability.md](stability.md#the-flight-log)
promises. The next save writes the file in the current format. It carries over
only the columns contrail owns, so copy the file first if you added your own.

## Seams

`normalize_rows`, `kg_value` and `total_kg` live in `storage/__init__.py`, not on
the `Storage` protocol, so a future S3/GCS backend inherits the sort-and-derive
invariants for free. The protocol itself is deliberately two methods. No such
backend exists yet, so a serverless run has nowhere durable to keep the log
(atdr/contrail#9).

The raw log (`storage/raw_log.py`) is kept off that protocol: `Storage` is about
rows, and the CLI drives both. It has a registry of its own (`RAW_LOGS`) rather
than a row in `STORAGES`, so a config cannot name one where the other belongs.
The config file groups them anyway, under `storage.flights` and
`storage.raw_log`, because that is where someone looks for "where does contrail
write" — see [config.md](config.md).
