![contrail: the carbon cost of every flight you take](https://raw.githubusercontent.com/atdr/contrail/main/docs/assets/banner.png)

# contrail

[![PyPI](https://img.shields.io/pypi/v/contrails.svg?style=flat-square)](https://pypi.org/project/contrails/)
[![Downloads](https://img.shields.io/pepy/dt/contrails?style=flat-square)](https://pepy.tech/project/contrails)
[![GitHub last commit](https://img.shields.io/github/last-commit/atdr/contrail.svg?style=flat-square)](https://github.com/atdr/contrail)
[![CI](https://img.shields.io/github/actions/workflow/status/atdr/contrail/ci.yml?style=flat-square&label=CI)](https://github.com/atdr/contrail/actions/workflows/ci.yml)
[![Coverage](https://img.shields.io/codecov/c/github/atdr/contrail?style=flat-square&label=coverage)](https://codecov.io/gh/atdr/contrail)

Estimate the CO2e emissions of flights you've taken or booked, and keep a running log of them.

contrail pulls flights from one or more _sources_ (a TripIt calendar feed, a Flighty export, an
OpenFlights backup),
prices each one using Google's [Travel Impact Model](https://travelimpactmodel.org/about-tim)
(TIM) API, and writes the result to a CSV.

- **This repo** is the installable package. All the logic, no secrets, no personal data.
- **[atdr/contrail-gh](https://github.com/atdr/contrail-gh)** is a template repo that runs
  contrail for you on a schedule via GitHub Actions, in your own private repo. If you don't want
  to manage a machine, start there.

## Install

<!-- x-release-please-start-version -->

```bash
pip install contrails==0.15.1
```

<!-- x-release-please-end -->

The distribution is `contrails` — the `contrail` name was already taken on PyPI by an
unrelated project — but the import name and the CLI command are still `contrail`.

Pin an exact version rather than a floor or `main`, so a change here can never surprise a
running instance. [docs/stability.md](docs/stability.md) says what a new version may change, and
what stays the same for all of 1.x. Python 3.11 or newer.

For local development:

```bash
git clone https://github.com/atdr/contrail.git && cd contrail
python3 -m venv venv && ./venv/bin/pip install -e ".[dev]"
```

## Quickstart

You need two things:

1. **A TripIt calendar feed URL.** In TripIt: profile icon → Settings → enable Calendar Sync if
   needed → Calendar Feed → copy the URL. **Treat this as a secret** — anyone holding it can read
   your itineraries.
2. **A Travel Impact Model API key** (free, no billing required). At
   [console.cloud.google.com](https://console.cloud.google.com): create or pick a project →
   APIs & Services → Library → search "Travel Impact Model API" → Enable → Credentials → Create
   Credentials → API key. Restricting the key to just that API is recommended.

Then:

```bash
export TRIPIT_ICAL_URL="https://www.tripit.com/feed/ical/private/.../tripit.ics"
export TIM_API_KEY="..."
contrail sync
```

That writes `./flight_emissions.csv` in the current directory. Running it again only adds flights
it hasn't seen before — nothing is ever double-counted or re-priced.

```text
contrail init [--yaml] [--output PATH]
contrail sync [--config PATH] [--csv-path PATH] [--force] [--dry-run | --passport]
contrail check [--config PATH]
contrail passport [--config PATH] [--csv-path PATH] [--output PATH] [--format FORMAT] [--open]
contrail importers
```

`--dry-run` fetches and parses flights and prints what _would_ be written, without calling the
emissions API or touching the CSV. Use it when testing a parsing change, or when you'd rather not
spend API calls. It doesn't need `TIM_API_KEY` set.

`--force` lets a source that was read but holds no flights at all cancel more than two upcoming
ones; see "What a sync may change".

`contrail check` asks the emissions API about two fixed, made-up flights and exits non-zero unless
both come back as expected: an upcoming one with an exact figure, a past one with a route average.
It reads `TIM_API_KEY` the way `sync` does, reads no feed or log and writes nothing, so it is safe
to run anywhere, in CI included. Its failure message says whether the fault is your setup (a
rejected key, no answer from the API) or the probe itself (the airline renumbered the probe
flight), and so does its exit status: 1 for your setup, 4 for contrail's side. See
[docs/emissions.md](docs/emissions.md).

```text
ok    exact    LH400 FRA-JFK 2027-01-20: 412.3 kg CO2e economy, model 3.0.0+20261101, from computeDetailedFlightEmissions
ok    average  BA117 LHR-JFK 2026-11-21: 398.6 kg CO2e economy, model 3.0.0+20261101, from computeTypicalFlightEmissions
check passed: TIM priced both probes as expected
```

`contrail importers` lists which importers exist and which are configured.

## Passport

`contrail passport` turns the flight log into a private, interactive emissions
dashboard:

```bash
contrail passport
```

It reads `./flight_emissions.csv` and writes `./passport.html` by default. Use
`--csv-path` to read another log, `--output` to choose another HTML path, and
`--open` to open the result in your default browser after writing it:

```bash
contrail passport --csv-path archive/flights.csv --output reports/passport.html --open
```

Either way, an existing page is left alone when the only difference would be the
time it was generated, so a daily rebuild doesn't rewrite the file for nothing.

To rebuild it after every sync, add `--passport`:

```bash
contrail sync --passport
```

It builds the page only once the log is safely saved, at `passport.output_path`
in the config file (or `PASSPORT_OUTPUT`), and skips a log with no flights yet.
It exits 0 when both worked, 1 when the sync failed (no page is attempted), and
3 when the log was saved but the page could not be built, whatever the reason.
A workflow can rely on that: on 3, commit the log and fail the run afterwards.

Passport comes in two formats. `standalone`, the default, is the one HTML file
described below, to open from disk. `--format site` (or `passport.format: site`,
or `PASSPORT_FORMAT`) writes a folder instead, `./passport/` by default, for a
server: the page, `data.json` and each asset as its own cacheable file. A site
has to be served to open, even if only by `python3 -m http.server --bind 127.0.0.1 -d passport`,
and it owns its folder, so point it at a new or empty one. Both formats carry a
Content-Security-Policy that loads nothing from anywhere else. See
[docs/config.md](docs/config.md#passportformat).

The result is one self-contained HTML file. It embeds the flight data and
styles, Chart.js 4.5.1 for the charts, d3-geo 3.1.1 and topojson-client 3.1.0 for
the map, and Natural Earth 1:110m country boundaries from world-atlas 2.0.2. It
requests no external scripts or map tiles, so it works offline and makes no
network requests. That also means the
HTML contains your itinerary, so keep it as private as the log itself. If you
commit it, commit it only to a private repo, the way the
[contrail-gh](https://github.com/atdr/contrail-gh) template does.

Passport shows all time, the last 12 months or one calendar year: total CO2e, CO2e per kilometre and
CO2e per scheduled block hour, alongside the flights and routes that drove them. The last 12 months
count back from the UTC day the page was generated and are compared with the 12 months before. They
leave out later bookings, which all time and their own year still show. An unchanged log leaves the
page as it is, so they keep ending on the day in its footer until a build has something new to
write.

The annual trajectory and the month or weekday carbon patterns can each be split by cabin or reason.
Airport and country connection counts appear in the overview, their CO2e contributions are ranked in
the patterns section by total, per-kilometre or per-hour impact, and the lightest and heaviest
individual flights are compared by total, per-kilometre and per-hour impact. Contributor rankings
can use those same three measures and can be broken down by cabin or reason. A flight's CO2e is
split equally between its two airports and its two countries in the airport and country rankings and
on the map's airport dots, so each set of shares adds up to the whole, and a domestic flight gives
both halves to its one country. Each of those entries still counts the flight in full, and each
flight's own per-kilometre and per-hour figures are unchanged, though an entry that mixes domestic
flights, which count in full, with international ones, which count at half, can show a different
average than before. Opening an airport or a country lists its flights, each at its full figure,
under a total that is the same half share the ranking shows. Every other ranking counts a flight
once, in full. Operating airlines are named from the bundled airline table. Where airlines share a
code, the ICAO code in a Flighty export says which one is meant; without it, or if your flights
under one code were with different airlines, the code is shown alone. The route map uses the Equal
Earth projection, which keeps areas true, and fits itself to the routes of the chosen period. Line
area is a route's CO2e and each airport is coloured by its share of the CO2e. Choosing an airport
fits the map to its routes; choosing it again opens its flights.

Pointing at a bar, or moving to a ranking's with the keyboard, shows its figures. Every bar, key
entry, card, count and map route opens a panel listing
the flights behind it, headed by the share of CO2e and the averages the bar's tooltip gives, so a
touch screen has them too. The flights can be sorted and searched, and each one expands
to show its airports' names, its scheduled times, TIM's figure for every cabin,
the contrail impact and the model version. A search matches the flight number,
airport code, airport name, city, airline and aircraft, with or without accents
and punctuation: "zurich" finds Zürich.

An operator narrows a search to one thing, and quotes keep words together:

| Operator          | Finds flights                            | Example                  |
| ----------------- | ---------------------------------------- | ------------------------ |
| `airline:`        | operated by the airline                  | `airline:ba`             |
| `from:` and `to:` | leaving or reaching the airport or city  | `from:lhr to:"new york"` |
| `airport:`        | with the airport or city at either end   | `airport:barcelona`      |
| `aircraft:`       | on the aircraft type, or one starting so | `aircraft:787-8`         |

Operators and plain words can be mixed, and a flight has to match all of them. An airline or airport
is given by its code or by whole words of its name, so `airline:ba` finds British Airways and not Air
Baltic, while a plain "ba" finds every flight with those letters anywhere, Barcelona's included.

Charts show airports by code; tooltips, the airports "See
all" list and the panel add the name, then the city where the name leaves it out. Names and cities
are copied from [OurAirports](https://ourairports.com/data/), in English as a rule, and the local
spelling of the city follows where it differs: "Seville Airport, Sevilla". A search finds either. An
airport that OurAirports lacks, or places more than 30 km away under the same code, is named from
[airportsdata](https://pypi.org/project/airportsdata/), which also gives every airport's
coordinates, country and time zone. An airport airportsdata does not have is shown by code alone.

The chosen period, measures, breakdowns and open panel are kept in the page's address, so a reload
or a bookmarked link opens the same view.

Printing Passport, or saving it as a PDF from the browser's print dialog, gives about four pages of
A4 or US Letter for a full log, in light colours whatever the page is showing. The buttons are left
out, and the chosen period, measures and breakdowns are written as text. An open panel or list is not
printed.

Distance is calculated consistently for every flight as the Haversine
great-circle distance between the bundled airport coordinates. It is labelled
as an estimated route distance and does not replace or modify TIM's
`distance_km`. Scheduled block duration is calculated from the stored departure
and arrival instants where both are available. Flights without a reported cabin
are shown as Economy in charts. The estimate quality section discloses those
assumptions and partitions the completed flights by emissions source, distance,
duration, cabin and reason availability.

From version 4.0, released on 9 December 2026, the Travel Impact Model's CO2e also counts
short-lived pollutants (nitrogen oxides, sulphur oxides, water vapour and soot). Earlier versions,
and EASA labels, count greenhouse gases only. Years priced on either side of the change are
therefore not like for like: the later one can look worse for the same flying. Nothing is converted.
Where the completed flights in view include both kinds of figure, the estimate quality section says
so, and each count opens its flights. See
[docs/emissions.md](docs/emissions.md#what-the-co2e-figure-counts-changed-in-tim-40).

## How emissions are computed

contrail uses a hybrid approach, because of how the TIM API behaves:

1. Every new flight goes into `computeFlightEmissions` first. That returns real, flight-specific
   numbers **only for flights that haven't departed yet, and only for flights TIM actually knows
   about**. Not having departed is necessary but not sufficient: an upcoming flight outside TIM's
   schedule coverage comes back empty too. This is a property of Google's API, not a limitation
   of contrail.
2. Anything that comes back empty falls back to `computeTypicalFlightEmissions`, a route/market
   average that works for any date.
3. The `emissions_source` column records which method produced each row.

Responses carry a dataset stamp in `model_version` (the `+dated` part). It doesn't move daily,
which suggests a call shortly before departure returns what the morning's call returned — though
whether TIM can refresh a flight's aircraft _within_ a stamp hasn't been tested. Either way,
re-pricing on every run already captures whatever the last sync before departure can see.

**So run it regularly.** A daily sync gives each flight the most chances to be priced exactly
while it is still upcoming. Flights first discovered _after_ they've flown — an initial backfill
of your history, say — get the route average instead.

A row is re-priced on every run until it departs, so a flight TIM didn't recognise the day it was
first seen can still improve later. Once it has departed the figure is frozen, because TIM will not
price a past flight again. In practice a long-haul on a major carrier tends to resolve to `exact`;
a codeshare or a flight several weeks out may not.

## Configuration

Resolution order, highest priority first:

1. CLI flags (`--csv-path`, `--output`, `--format`, `--config`)
2. Environment variables (`TRIPIT_ICAL_URL`, `FLIGHTY_CSV_PATH`, `OPENFLIGHTS_CSV_PATH`,
   `TIM_API_KEY`, `CSV_PATH`, `RAW_LOG`, `RAW_PATH`, `EMISSIONS_PROVIDER`, `PASSPORT_OUTPUT`,
   `PASSPORT_FORMAT`)
3. `config.json` or `config.yaml` in the current directory
4. Built-in defaults

Environment variables come before the file because that's how a scheduled run gets its settings:
GitHub Actions secrets and a cron environment both arrive that way.

Write out the example that ships with contrail, then edit it:

```bash
contrail init           # config.json, no extra dependencies
contrail init --yaml    # config.yaml, commented; needs pip install "contrails[yaml]"
```

`init` never overwrites an existing file. The config holds secrets, so never commit it: this
repository gitignores both names, and your own should too. A config file also lets you run
several importers in one sync. It has one section per package under `src/contrail`, and a section
that names a protocol seam carries the `type` a registry resolves:

```json
{
  "importers": [
    { "type": "tripit_ical", "url": "https://www.tripit.com/feed/ical/private/.../tripit.ics" },
    { "type": "flighty_csv", "path": "flighty/" }
  ],
  "emissions": { "type": "tim", "api_key": "..." },
  "storage": {
    "flights": { "type": "local_csv", "path": "flight_emissions.csv" },
    "raw_log": { "type": "jsonl", "enabled": true }
  },
  "passport": { "output_path": "passport.html" }
}
```

`config.yaml` works identically but needs PyYAML: `pip install "contrails[yaml]"`.

Each entry in `importers` is passed to its importer as-is, so importers are free to define
whatever shape they need (a URL, OAuth credentials, a file path) without the schema having to
anticipate it. Only `type` is reserved.

Files written for 0.4.x still work: `sources`, `csv_path`, `raw_log`, `raw_path` and
`emissions.provider` are all still read, and each names its replacement once on stderr. They are
removed at 1.0. [docs/config.md](docs/config.md) is the full reference.

**Never commit `config.json`.** It's in this repo's `.gitignore` for that reason.

## CSV columns

| Column                                                               | Meaning                                                                                                    |
| -------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------- |
| `sync_timestamp`                                                     | When the row was added                                                                                     |
| `source`                                                             | Importer id, e.g. `tripit_ical`                                                                            |
| `source_id`                                                          | Importer-specific id. `source:source_id` is the dedup key                                                  |
| `also_seen_as`                                                       | Other sources' keys for this same flight, space-separated. See "Joining to a Flighty export"               |
| `flight_date`                                                        | Departure date                                                                                             |
| `carrier_code` / `flight_number`                                     | e.g. `BA` / `896` — as booked (the marketing flight)                                                       |
| `operating_carrier_code` / `operating_flight_number`                 | Who actually flies it. Differs from the above on a codeshare, and is what gets priced                      |
| `carrier_icao_code`                                                  | e.g. `BAW`, if the source gives one. Tells apart airlines that share an IATA code                          |
| `origin` / `destination`                                             | IATA airport codes                                                                                         |
| `departure_time`                                                     | Departure as an instant, in the origin's own timezone. Blank for all-day events                            |
| `arrival_time`                                                       | Arrival as an instant, in the destination's own timezone. Blank when the source does not state one         |
| `status`                                                             | Blank normally; `cancelled` if an upcoming flight vanished from the feed, or its source says it was        |
| `cabin_class_known`                                                  | `first`, `business`, `premium_economy`, `economy` or `private`, if known, else blank                       |
| `aircraft_type`                                                      | The airframe, as the source names it. TIM never names one                                                  |
| `flight_reason`                                                      | `business`, `leisure`, `personal` or `crew`, if the source says                                            |
| `emissions_source`                                                   | `exact`, `typical_route_average`, `unparsed`, or `no_data`                                                 |
| `model_version`                                                      | Full TIM version, e.g. `3.0.0+20260814`. `+dated` is the dataset. From 4.0 includes short-lived pollutants |
| `emissions_data_source`                                              | `TIM` or `EASA`                                                                                            |
| `contrails_impact`                                                   | TIM's contrails warming bucket: `negligible`, `moderate` or `severe`                                       |
| `distance_km`                                                        | Distance TIM used for its calculation; distinct from Passport's estimated great-circle route distance      |
| `aircraft_match`                                                     | How well TIM matched an airframe. It never names the aircraft                                              |
| `emissions_kg_first` / `_business` / `_premium_economy` / `_economy` | Per-passenger CO2e by cabin, in kg                                                                         |
| `emissions_kg_actual`                                                | The cabin actually flown if known, else economy — **the per-flight figure to sum**                         |
| `raw_summary`                                                        | Original source text, useful for `unparsed` rows                                                           |

A value contrail does not recognize, such as a cabin of `busness`, gets a warning on stderr that names
the line, the column and the value. The value stays in the file and the exit code does not change.

### What a sync may change

**A flight that hasn't departed is contrail's to correct. One that has is left
alone.** Concretely, while `flight_date` is today or later:

- Its date, route, times and flight numbers are updated if TripIt now says
  something different — a retimed flight, or a destination changed on the same
  booking. A source that states no `arrival_time` leaves the stored one alone
  rather than blanking it, since it may have come from a source that does.
- It is **re-priced on every run**, even if it already has an `exact` figure.
  That figure depends on the aircraft, and short-haul equipment changes right up
  to departure (A319/A320/A321, ceo against neo), so a number from three weeks
  ago can be stale on the day. A worse answer is never accepted for an unchanged
  flight, so a momentary API blank can't undo a good figure.
- If it disappears from the feed it is marked `cancelled` rather than deleted,
  keeping its per-cabin figures — TIM will never price a past flight again, so a
  mistaken cancellation would otherwise destroy them permanently. Only
  `emissions_kg_actual` is cleared, which is what drops it out of any total. If
  it reappears, it is restored automatically.
- `cabin_class_known`, `aircraft_type` and `flight_reason` are filled in when
  blank and never overwritten. A stored value is either your own edit or the one
  source that reports it, so it is the only copy.
- `carrier_icao_code` follows the airline: a source that gives one corrects it,
  and it is cleared if the flight moves to another airline.

From the day after departure a row is frozen, and only your own edits change it
— with a few exceptions. If a _second_ source turns out to know a flight already in
the log, it may fill in a blank `arrival_time`, `cabin_class_known`,
`aircraft_type`, `flight_reason` or `carrier_icao_code`, and record its own key
in `also_seen_as`. That re-prices nothing and re-fetches nothing: arrival only
makes scheduled duration available, while setting the cabin decides which of the per-cabin
figures the row already holds counts as its actual emissions. It is what lets a
log built from TripIt over months have its past rows corrected the day you first
point contrail at a Flighty export. And a source may mark its _own_ past row
`cancelled` when it states the flight was called off, which is how an export
taken after a cancellation on the day of travel takes the flight out of the
total. The figures stay, so clearing `status` undoes it. A past `unparsed` row
you have not filled in is priced once, at the route average, when its source
can finally read it, for instance after you correct a flight number at the
source.
That boundary is also what makes cancellation safe to infer at all: TripIt's
feed only carries recent and upcoming trips, so a _past_ flight leaving it just
means it aged out, while a _future_ one leaving it genuinely means something.

A feed that is a valid calendar with no flights left in it is read as exactly
that: cancelling the last trip you had booked marks it cancelled, and a few
quiet months with nothing upcoming are a normal, successful sync. Two guards
remain. If nothing could be read at all (a feed that is not a calendar, an
export path that matches no file), contrail refuses to cancel anything and exits
non-zero. And a source that was read but holds no flights may cancel at most
two upcoming flights in one run, since a revoked feed URL might look the same as
an empty calendar; past that the sync refuses and asks for `--force`.

**There is deliberately no cumulative column.** The CSV is a record of flights; totalling it is
the job of whatever reads it. `contrail sync` prints the current total, and one line of your tool
of choice gets it from the file:

```bash
awk -F, 'NR==1{for(i=1;i<=NF;i++)if($i=="emissions_kg_actual")c=i;next} $c!=""{t+=$c} END{printf "%.1f kg CO2e\n",t}' flight_emissions.csv
```

(It finds the column by name rather than by position, so it keeps working when
the schema gains a column.)

A stored running total would go stale the moment you hand-edited a row, and would rewrite every
later row whenever an older flight was backfilled — noisy in a file that lives in git.

`unparsed` rows are events that looked like a flight but couldn't be confidently parsed. They're
rare. Check `raw_summary`, and fill the emissions in by hand if you want them counted — the figure
counts from the next sync. The same goes for correcting `cabin_class_known` on a row:
`emissions_kg_actual` is re-derived from the per-cabin columns on every run, not frozen when the
row was first written.

Columns you add yourself (a `notes` column, say) are preserved across syncs. Rows are kept sorted
by flight date.

`emissions_kg_actual` falls back to economy whenever no source knows the cabin. TripIt's feed
never does; a Flighty export does, which is what the `flighty_csv` importer is for.

## Importers

Three ship today:

- **`tripit_ical`** — reads a TripIt calendar feed. Finds events tagged `[Flight]` in the
  description (TripIt's own marker), with a regex fallback for other calendar tools. Extracts the
  carrier, flight number, and airports from `SUMMARY` first, then `DESCRIPTION` + `LOCATION`.
- **`flighty_csv`** — reads a CSV exported from the [Flighty](https://flighty.com) app. The only
  source that reports **the cabin you actually flew**, which on a long-haul business seat is
  roughly a fourfold difference against the economy assumption. It also carries your whole flight
  history, where TripIt's feed only exposes recent and upcoming trips.
- **`openflights_csv`** — reads a CSV backup from [OpenFlights](https://openflights.org), often
  the only record of flights logged years before anything else. Every value in it was typed by
  hand, so it belongs **last** in `importers:`.

### Using a Flighty export

Export from the app (Settings → export), which emails you a CSV. Then either:

```bash
# One-off: price the lot and write the log
FLIGHTY_CSV_PATH=~/Downloads/FlightyExport-2026-08-15.csv contrail sync

# Or keep exports in a directory and re-export whenever you like
FLIGHTY_CSV_PATH=flighty/ contrail sync
```

`path` takes a file, a directory, or a glob. A directory is the useful shape: drop each new export
in and the newest wins, since Flighty names them `FlightyExport-YYYY-MM-DD.csv` and contrail reads
them newest-first. Re-importing the same flight is free — Flighty's own id keeps its key stable, so
nothing is re-priced and nothing is rewritten.

Keep the older exports too. A flight changed with Flighty's "edit any flight" is exported without
its id and with cabin, reason, seat and PNR blank, though the app still shows them. contrail fills
those from the export before the edit and says so on every sync, and that older file is then the
only one holding them (see [docs/parsing.md](docs/parsing.md#an-edited-flight-loses-fields-in-the-export)).

**An export is your entire flight history in one file.** Keep it out of any public repository.

Two details worth knowing:

- Flighty names airlines by ICAO code (`BAW`); TIM wants IATA (`BA`). A table shipped with contrail
  does that offline, falling back to [Wikidata](https://www.wikidata.org) for anything it doesn't
  know. `"airline_lookup": false` disables only the network fallback. The ICAO code is kept in
  `carrier_icao_code`.
- `PRIVATE` isn't a cabin contrail records. TIM's per-cabin figures describe a seat on a scheduled
  airliner and say nothing useful about a charter, so those rows are left blank and fall back to
  economy — worth correcting by hand if you have a better number.

### Using an OpenFlights backup

Download it from OpenFlights (Settings → Backup to CSV), then point contrail at it, ideally with a
dry run first:

```bash
OPENFLIGHTS_CSV_PATH=~/Downloads/openflights-backup-2026-10-22-1914.csv contrail sync --dry-run
```

`path` takes a file, a directory, or a glob, as for Flighty, but **only the newest backup is
read**. Each one is your whole account, and an older one would bring back a row whose date you have
since corrected. Like a Flighty export, **a backup is your entire flight history**: keep it out of
any public repository.

OpenFlights is a log people type in themselves, not schedule data, and the importer treats it that
way:

- **List it after any other source.** The first source listed owns a flight two of them report,
  so a flight Flighty or TripIt also knows keeps their data, and OpenFlights only fills in what
  they left blank (cabin, reason, aircraft). `OPENFLIGHTS_CSV_PATH` is added last for you. A
  flight only OpenFlights knows keeps what you typed, and a schedule-backed source added later can
  only fill its blanks, since past rows are never rewritten. So add OpenFlights after your other
  sources have synced.
- **No arrival time.** OpenFlights may have estimated `Duration` from the distance, and nothing in
  the file says which, so contrail never presents it as a schedule.
- **Check the warnings.** A departure just after midnight is easily entered under the day before,
  and then it matches no other source's reading of the flight and is counted twice. contrail warns
  when a leg in the backup departs before the previous one lands, and when a new flight is one day
  off another source's flight on the same route (`DAY OFF?` in a dry run). Both only warn: fix
  the date in OpenFlights and export again. If a sync has already written the wrongly dated row,
  delete it from the CSV too. Correcting the date changes the row's key, and a departed row is
  never removed by a later sync, so the old one would otherwise keep counting.
- **Flight numbers are normalized.** `BA0123` and `0123` both become `123`; a prefix names the
  airline when the `Airline` name doesn't resolve. A letter-suffixed charter number (`714K`)
  can't be sent to TIM and lands as `unparsed`, unless another source already has the flight on
  that date and route, in which case it links to that row instead of adding one.
- **The key is the date and route** (`openflights_csv:2019-05-17:SFO-LHR`), since OpenFlights has
  no flight id. Correcting a row's number, cabin or time keeps its key; correcting its date or
  route does not.

### Running more than one source

Sources overlap. Flighty and TripIt will both know your upcoming trips, so contrail matches them
up rather than logging the flight twice.

- **A flight is identified by its date, origin and destination** — not its flight number. `BA16`
  can be SYD–SIN and SIN–LHR on the same day, flown in two different cabins, and those are two
  flights, two figures and two rows.
- **The first source listed owns the row.** A second source reporting the same flight never adds a
  row and is never priced; it fills in blanks and leaves its key in `also_seen_as`.
- If one source lists a flight twice — a codeshare entered under both its marketing and operating
  number, say — the same matching collapses it, and says so. Within one source that takes evidence,
  since a route can be flown twice in a day: the two must share a departure time, or a flight
  number when either has no time. Otherwise both are kept, with a warning.
- OpenFlights rows, and Flighty rows without an ID, are keyed on date and route and numbered `#2`
  onwards in departure order, so an earlier flight added later shifts the numbers. A stored flight
  keeps its row by its departure time. Without a time to go by, or when two entries share one, it
  can't, and a stored flight may be added again; contrail warns where it can tell.
- If a new flight is one day off another source's flight on the same route, contrail can't tell a
  mistyped date from two flights, so it warns and keeps both.
- If one source reports a journey as a single through segment while another reports its legs,
  contrail **can't** tell which is right, warns that the journey is being counted twice, and leaves
  both. Delete whichever you don't want.

### Joining to a Flighty export

contrail stores what it needs to price a flight and no more, so seat, PNR, tail number and
terminals stay in the export. `also_seen_as` is what joins the two back together — whichever
source ended up owning a row, its Flighty id is in either `source_id` or `also_seen_as`:

```sql
-- DuckDB: emissions by seat, cabin and airframe
SELECT c.flight_date, c.carrier_code || c.flight_number AS flight,
       c.cabin_class_known, c.emissions_kg_actual,
       f.Seat, f."Seat Type", f."Tail Number"
FROM 'flight_emissions.csv' c
JOIN 'FlightyExport-2026-08-15.csv' f
  ON f."Flight Flighty ID" = regexp_extract(
       c.source || ':' || c.source_id || ' ' || c.also_seen_as,
       'flighty_csv:([0-9a-f-]{36})', 1)
ORDER BY c.flight_date;
```

```python
# pandas, same idea
import pandas as pd

log = pd.read_csv("flight_emissions.csv", keep_default_na=False)
export = pd.read_csv("FlightyExport-2026-08-15.csv", keep_default_na=False)

keys = log["source"] + ":" + log["source_id"] + " " + log["also_seen_as"]
log["flighty_id"] = keys.str.extract(r"flighty_csv:([0-9a-f-]{36})")

joined = log.merge(export, left_on="flighty_id", right_on="Flight Flighty ID")
```

`BA16` is the example that shows why this is worth having: its two legs join to seat 13K in
business and seat 1A in first, against two separate emissions figures.

A flight edited in Flighty has no id in exports taken after the edit, so join an older export to
find its seat and PNR: the old id stays in `source_id` or `also_seen_as`.

A collapsed codeshare puts one Flighty id in `source_id` and the other in `also_seen_as`. Both
describe the same physical flight, so either joins to the same seat and PNR — taking the first
match is correct.

### Everything else TIM said

Alongside the CSV, contrail appends each provider response in full to
`flight_emissions.raw.jsonl` — the well-to-tank/tank-to-wake split, load factors,
cargo mass fraction, seat-area ratios, source versions, the calculator permalink.

This exists because **TIM cannot be asked twice.** It refuses to price a flight
that has departed, so anything not captured while the flight was upcoming is
gone permanently. The sidecar is append-only and records an answer only when it
differs from the last one for that flight, so it accumulates the history of what
changed rather than a copy per run.

Both live under `storage.raw_log`: `"enabled": false` switches it off, `"path"` moves
it. (`RAW_LOG` and `RAW_PATH` work as environment variables too.)

### Codeshares

A ticket often shows a marketing flight that someone else actually operates — `IB3643` really
being `BA458`. TIM's field is `operatingCarrierCode` and it will only price the operating flight,
so a codeshare priced as booked silently falls back to a route average, typically overstating it.

TripIt names the operating flight in the event description, so contrail reads it from there and
prices that instead. Turning "British Airways" into `BA` uses three sources, cheapest first:

1. **The feed itself.** On a direct flight the description restates the flight already in the
   summary, which gives an airline-name-to-code pair for free. If you fly a carrier directly and
   also hold a codeshare it operates, this resolves with no network call at all.
2. **A table shipped with contrail** (`src/contrail/data/airline_codes.csv`), generated from
   [Wikidata](https://www.wikidata.org) and covering around 2,200 airlines by name, alias and ICAO
   code. Offline, so it costs nothing to consult. Regenerate it with
   `./venv/bin/python scripts/refresh_airline_codes.py`.
3. **Wikidata live** (property `P229`, the IATA airline designator), for names neither the feed nor
   the table knows. Set `"airline_lookup": false` on a source to switch **this step** off — the
   shipped table needs no network and keeps working. An unresolved airline just leaves the flight
   priced as booked, exactly as before.

The same table answers the ICAO codes a Flighty export uses, which is why it carries both.
Wikidata is CC0.

Adding another means writing one module implementing the `Importer` protocol
(`src/contrail/importers/base.py`) and adding one line to the registry in
`src/contrail/importers/__init__.py`. Nothing else changes.

One more is anticipated but not built:

- **`tripit_api`** — TripIt's official API instead of the calendar feed. Needs OAuth, which the
  per-source config dict can already express.

## Running it on a schedule

### GitHub Actions (recommended if you don't want to manage a machine)

Use the **[atdr/contrail-gh](https://github.com/atdr/contrail-gh)** template. Click "Use this
template", make your new repo **private**, add `TRIPIT_ICAL_URL` and `TIM_API_KEY` as Actions
secrets, and it syncs daily and commits the updated CSV and its Passport back to your own repo.

### Raspberry Pi, VPS, or any host with cron

<!-- x-release-please-start-version -->

```bash
python3 -m venv ~/contrail-venv
~/contrail-venv/bin/pip install contrails==0.15.1
crontab -e
```

<!-- x-release-please-end -->

```cron
0 6 * * * TRIPIT_ICAL_URL="..." TIM_API_KEY="..." ~/contrail-venv/bin/contrail sync --csv-path ~/flight_emissions.csv >> ~/contrail.log 2>&1
```

A `config.json` sitting next to the CSV works instead of inline environment variables, and keeps
your secrets out of the crontab.

**Raspberry Pi OS (Bookworm and newer) blocks a bare `pip install`** under
[PEP 668](https://peps.python.org/pep-0668/). Use a venv as above, or
`pip install --break-system-packages` if you know what you're trading away.

Fly.io, Render, and similar cron jobs work exactly the same way: install the package, run it on a
schedule.

### Serverless (AWS Lambda, Google Cloud Functions) — does not work yet

Don't run contrail on a serverless function today. **The missing piece is durable storage.** The
only `Storage` that exists is `LocalCSVStorage`, which writes to the local filesystem, and a
Lambda's or Cloud Function's filesystem offers only writable temporary storage that may be
discarded at any time (cold start, scale out, redeploy), so the log is not durable, and a flight
TIM has already priced cannot be priced again once it departs. The supported ways to run are a
machine with a persistent disk (the cron section above) and [atdr/contrail-gh](https://github.com/atdr/contrail-gh).

The shape would be a handler that calls the same sync path the CLI uses, with an EventBridge or
Cloud Scheduler trigger. What it needs first is an S3 or GCS backed implementation of the `Storage`
protocol (`src/contrail/storage/base.py`, two methods: `load` and `save`). That class doesn't exist
yet; the seam is there deliberately, and it is tracked in
[atdr/contrail#9](https://github.com/atdr/contrail/issues/9).

## Development

See [CONTRIBUTING.md](CONTRIBUTING.md) for the contribution workflow. Quick start:

```bash
./venv/bin/pytest              # no test makes a real network call
./venv/bin/ruff check .
./venv/bin/ruff format .
TRIPIT_ICAL_URL=tests/fixtures/sample_feed.ics \
FLIGHTY_CSV_PATH=tests/fixtures/sample_flighty.csv \
  ./venv/bin/contrail sync --dry-run
```

That last one is also run in CI: both importers accept a local file path, so a broken parser is
caught here before it can reach anyone's production instance through a version tag. Running both
also exercises the matching between them, which is the part with no single source of truth.

`./venv/bin/python scripts/refresh_airline_codes.py` regenerates the bundled airline table from
Wikidata. Run it from the dev venv — it imports contrail for its version. It needs network, so CI
never runs it — do it by hand when the table looks stale. It lists every name the old table could
look up that the new one drops or gives to another airline: check those, then commit the result.
Don't hand-edit the CSV: fix it upstream in Wikidata and re-run, or the next refresh silently reverts
you.

`./venv/bin/python scripts/refresh_airport_names.py` regenerates the bundled airport names from
OurAirports, in the same way: by hand, with network. It copies names and cities as they are and only
chooses rows, so fix a wrong one at [OurAirports](https://ourairports.com/) and re-run. Check the
diff before committing it.

Commits follow [Conventional Commits](https://www.conventionalcommits.org/); releases and the
changelog are handled by release-please.

## Limitations

- The TIM API only returns exact emissions for flights that haven't departed yet. Hence the
  route-average fallback. See "How emissions are computed" above.
- Departure date is the **local date at the origin airport**, which is what TIM asks for. Feeds
  that state times in UTC (TripIt's does) are converted using the origin's timezone, so an evening
  departure from the US is recorded on the day the traveller would say, not the following one.
  Airports contrail can't identify fall back to the date exactly as the feed gave it. The same
  applies to the point a row freezes: it is the moment of departure in the origin's timezone,
  not a UTC date, which would be a day out for part of every day.
- A row that has departed is never re-fetched or re-priced, so historical figures never shift
  under you. Rows that haven't departed are corrected and re-priced on every run, since a flight
  can be retimed, rerouted, or flown by different equipment right up to departure.
- Flight detection leans on TripIt's `[Flight]` description tag, with a regex fallback for other
  calendar tools. Anything it can't confidently parse is written as an `unparsed` row rather than
  guessed at.
- Matching a flight across sources uses its date, origin and destination. Two flights on the same
  route on the same day would be treated as one — not something one person can do, but worth
  knowing it is the assumption.
- A journey reported as a single through segment by one source and as separate legs by another is
  counted twice. contrail says so and leaves both, because the legs may have been flown in
  different cabins, which one row can't express.
- Flighty's `PRIVATE` cabin is recorded as unknown, so those rows fall back to economy. TIM's
  per-cabin figures describe a seat on a scheduled airliner; a charter is a different question
  contrail can't answer.

## License

MIT — see [LICENSE](LICENSE).

The bundled data keeps its own terms: airline codes come from [Wikidata](https://www.wikidata.org)
(CC0), and airport names from [OurAirports](https://ourairports.com/data/) (public domain).

<!-- This file is wrapped at 100, not the 80 the rest of the repo uses. -->

<!-- The banner image sits above the heading, so MD041 is off here. -->

<!-- markdownlint-configure-file {
  "MD013": { "line_length": 100, "tables": false, "code_blocks": false },
  "MD041": false
} -->
