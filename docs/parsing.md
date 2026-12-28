# Reading a source

Three importers, and most of what follows is about the messiest one. The
Flighty and OpenFlights sections near the end are short because their formats
are fixed columns rather than free text.

## TripIt: the regexes look untidy because real feeds are

`AIRPORT_CODE_RE`, `FROM_TO_RE`, `CODE_PAIR_RE` and `FLIGHT_NO_RE` are validated
against real TripIt feeds and handle their inconsistencies. **Don't rewrite one
without a failing test that proves the current form is wrong** — every oddity in
them is load-bearing for some real event.

`FROM_TO_RE` is compiled with `re.IGNORECASE`, so its `[A-Z]{3}` groups match
lowercase too. Intentional — real feeds are inconsistent — but surprising.

Events are found by TripIt's `[Flight]` marker in DESCRIPTION, with a
regex fallback for other calendar tools. `SUMMARY` is tried alone first (least
chance of a false match) before the noisier SUMMARY + DESCRIPTION + LOCATION blob.

## Dates are local to the origin

`flight_date` is the local date **at the origin airport**, because that is what
TIM's `departureDate` is documented to mean. TripIt states every time in UTC, so
`airports.py` converts using an IATA→IANA mapping (`airportsdata`).

A wrong date costs twice: the row is misdated _and_ the exact lookup misses,
silently downgrading to a route average. This is why `parse()` extracts the
origin **before** computing the date.

`departure_time` is stored alongside, as an instant in the origin's own zone.
All-day events have none; a naive time is RFC 5545 floating, i.e. already local,
so it is left as-is rather than shifted.

`arrival_time` follows the same rule at the destination. TripIt's `DTEND` and
Flighty's scheduled arrival feed it when available. Keeping both instants lets
Passport calculate scheduled gate-to-gate duration across timezones and date
boundaries. A source that states neither arrival nor departure leaves duration
unknown; contrail does not infer it from route distance.

## Codeshares, and why parse() is two-pass

TripIt's DESCRIPTION names the _operating_ flight even when SUMMARY shows only
the marketing one:

```text
SUMMARY:      IB3643 LHR to MAD
DESCRIPTION:  ... British Airways 458, Terminal TERMINAL 5, Gate ...
```

TIM's field is `operatingCarrierCode` and it will only price the operating
flight, so a codeshare priced as booked falls back to a route average — which
overstated the two real Iberia flights by ~18% (118.269 against 97.125 kg).

For a non-codeshare the description simply repeats the marketing flight, so **a
flight-number mismatch is itself the codeshare signal**. No guessing.

Turning "British Airways" into `BA` needs a name→code mapping, and no maintained
PyPI dataset offers one. Two sources, cheapest first:

1. **The feed itself.** A direct segment gives a (name → code) pair for free.
   Ten direct BA segments yield `{"British Airways": "BA"}`, which resolves both
   Iberia codeshares with no network call at all. This is what makes `parse()`
   two-pass: the whole feed has to be read before any record is built.
2. **The bundled table** (`src/contrail/data/airline_codes.csv`), generated from
   Wikidata by `scripts/refresh_airline_codes.py` and shipped in the wheel. It
   carries `iata,icao,display_name,name,aliases`, so the same file answers the
   ICAO lookup Flighty needs and names an airline in Passport.
3. **Wikidata live, property `P229`.** Only for names neither the feed nor the
   table knows. Searching "Iberia" surfaces the Iberian Peninsula first;
   filtering on the presence of a P229 is what disambiguates. Failure is always
   soft — the flight stays priced as booked. `airline_lookup: false` disables
   this step and only this step: it exists to opt out of the network, and the
   table needs none.

The generator drops ambiguity rather than guessing. A name that maps to two IATA
codes — "easyJet" covers U2, EC and DS — is blanked, because resolving it to
whichever sorted first would price a flight confidently against the wrong airline,
which is worse than not resolving it at all.

Only `name` and `aliases` are blanked, because only they are looked up.
`display_name` keeps the name for the opposite direction, from a code to a name,
so Passport still shows U2 as easyJet.

Where several airlines with different names share an IATA code (QF is Qantas and
three others), `carrier_icao_code` decides, and only if the table gives that
airline the same IATA code. A source's ICAO code can belong to the marketing
airline while Passport names the operating one, and then it says nothing about
the name. A flight with no usable ICAO code, such as one from TripIt alone, has
no name of its own. Passport's airline ranking counts by IATA code, so it names
the code if every named flight under it has the same name, and shows the bare
code if two airlines are in the log.

## Reading a Flighty export

Fixed columns, no free text, so there is nothing to regex. Three things still
need care, all verified against a real export rather than assumed:

- **`Airline` is ICAO** (`BAW`), while TIM wants IATA (`BA`). Hence the shared
  table above. An unresolved code is left as-is and costs an exact figure, not
  the row: the route-average fallback is market-based and needs no carrier code.
  A row that cannot be parsed is converted too, so an airline has one code
  throughout the log. The ICAO code itself is kept in `carrier_icao_code`.
- **`Date` is already the local date at the origin**, matching the scheduled gate
  departure on every row of a 261-flight export. No conversion is applied to it.
- **Times are naive local wall-clock** (`2026-09-02T07:50`), with no offset.
  `departure_datetime` attaches the origin's zone, which is what lets the freeze
  boundary be exact to the minute rather than a date comparison. Departure may
  fall back to takeoff or actual time for that boundary. Passport duration is
  stricter: arrival uses only the scheduled gate time, in the destination's
  zone, so it never mixes gate, airborne, scheduled or actual endpoints. That
  is also why a scheduled gate departure that does not _parse_ yields no
  arrival — a blank one and an unusable one send the departure down the same
  fallbacks, and pairing either with a gate arrival is the mixture being
  refused.

`PRIVATE` appears as a cabin class and is deliberately not mapped. TIM's
per-cabin figures describe a seat on a scheduled airliner and say nothing useful
about a charter, so the honest answer is that the cabin is unknown.

An export is a full-history snapshot rather than a rolling window, so a
re-export repeats everything. Flighty's own UUID keeps each flight's key stable
across exports, which is what makes a re-import idempotent. Multiple export files
are read newest first, by filename, because the CLI keeps the first record it
sees for a key — Flighty names them `FlightyExport-YYYY-MM-DD.csv`, and a repo
checkout gives every file the same mtime.

## Reading an OpenFlights backup

Fixed columns like Flighty's, but every value was typed by a person, and that
decides most of what the importer does. Verified against a real 253-row backup:

- **`Date` is local departure**, `YYYY-MM-DD HH:MM:SS` or a bare date. A time
  gets the origin's zone, as for Flighty; a bare date leaves `departure_time`
  empty and the freeze boundary falls back to the date.
- **`Airline` is a display name.** It goes through the same resolver as a
  TripIt codeshare, and 21 of 25 names in that backup resolve from the shipped
  table. A prefix on the flight number beats the name, because whoever typed
  `U28001` said which airline the number is: two characters with a letter in
  them (`U2`, `E4`, never the `01` of a zero-padded `0123A`), or three letters
  that resolve as ICAO (`BAW`). Leading zeros go after that.
- **No row gets an arrival.** `Duration` may be OpenFlights' own estimate from
  the distance or a time the user entered, and nothing in the file marks which.
  It is used only to check one leg against the next.
- **The key is `YYYY-MM-DD:FROM-TO`**, numbered `#2` on for the same route
  twice in one day, in departure order. There is no flight id, and keying on
  the number or the time would re-key a row each time it was corrected, which
  for an unparsed row means a second row. The two are kept as two flights unless
  they share a departure time or a flight number (see
  [resync.md](resync.md#one-flight-two-sources)).

A post-midnight departure entered under the previous day is the trap that
motivated the checks. The importer warns when a leg departs before the previous
leg's departure plus `Duration`, and the CLI warns when a new flight is one day
off another source's (see [resync.md](resync.md)).

## One flight number, two legs

`BA16` flies SYD–SIN–LHR: two legs on one day, under one number, and they can be
two different cabins. Flighty exports them as two rows, which is the only
representation that can express that, and contrail keeps them as two rows.

This is why identity is `(flight_date, origin, destination)` and **not** the
flight number. Matching on the number would fold the legs into one row and lose
an emissions figure — and, in the case that motivated the check, a first-class
leg. Two flights on the same route on the same calendar day is a thing one person
cannot do, so route and date are safe.

The reverse case is not resolvable and so is not resolved: a source that reports
the published route SYD–LHR as a single segment describes the same journey as the
legs, and nothing matches them up. contrail detects the chain, warns that the
journey is counted about twice, and changes nothing — see
[resync.md](resync.md).

## Identity

The dedup key is `f"{source}:{source_id}"` everywhere, namespaced so two
importers can write to one CSV without their IDs colliding. TripIt always sets a
UID; other exporters don't, so a UID-less event falls back to a content hash of
DTSTART + SUMMARY. Without it every such event would share the key
`tripit_ical:` and mask all the others, permanently.

A key that parsed is never also queued as unparsed — that would write two rows
under one key and discard the priced flight.

Flighty's `Flight Flighty ID` is a UUID, present and unique on every row of a
real export that hasn't been edited. A manual record, or a flight changed with
Flighty's "edit any flight", has none, so there is a fallback:
`row:YYYY-MM-DD:FROM-TO`, numbered `#2` on for the same route twice in a day in
departure order, exactly as `openflights_csv` keys its rows. Date and route
only, so correcting the number, airline, cabin or time keeps the key; a new key
would be a second row for an unparsed flight, which claims no identity to be
matched on. Whether two such rows are one flight is reconciliation's call (see
[resync.md](resync.md#one-flight-two-sources)). A row with no date or route
keeps the older fallback of every legible column.

The numbering runs across every export read together, not file by file, so a
flight listed in several exports at one departure has one key in all of them;
numbered per file, an older export listing a morning and an evening flight and a
newer one listing only the evening would give the evening the morning's key.
The departure is the first one that parses, the same one the record carries. A
departure that changed between two exports is two keys, reported as two flights
of one source on one route. Removing the older export is the remedy for that
case, and only once the newest lists every flight in it with the same detail:
after an edit, an older export can hold fields the newest has lost (below).

The numbers are ordinal, as OpenFlights' are, and are recomputed on every read.
A flight added later on the same date and route with an _earlier_ departure than
one already stored takes the earlier number, and the stored flight's moves to
`#2`. Reconciliation puts it back: a record whose departure is exactly a stored
row's, in one source, date and route, takes that row's key, and the new flight
the first number nothing else holds. The stored row keeps its key, so the file
is not rewritten for it, and a flight retimed later is found by its place in
departure order rather than its number (see
[resync.md](resync.md#one-flight-two-sources)).

What remains is where the departures cannot decide, in either importer: a row
with a bare date, which OpenFlights rows often are, a departure that two entries
share, or a flight added or removed in the same sync as another on that route
and day is retimed. There the numbering stands, and the next sync finds the new
flight under the stored flight's key and adds the stored flight again under the
new one. It takes two flights on one route and day, entered at different times.
The last two are reported when they file a flight against a row departing at
another time. A missing time is reported on the sync that adds a flight beside a
stored row on its route and day, when either side states no time (`UNTIMED?` in
a dry run): contrail cannot check whether the new flight is the stored one
again, so it says so once, whether or not it is. Correcting it means deleting
the duplicated row by hand.

Rows stored under that older fallback (`row:<Date>-<Airline>-<Flight>-<From>-<To>`,
written by earlier releases) are rewritten to the new key as the log is loaded
(`flighty_csv.migrate_fallback_keys`), along with any `also_seen_as` link to
them. The one exception is a date and route held by two such rows, or by one
beside a row already on the new key: which is `#2` depends on the export's
departure order, so those keep their old keys. A parsed one then gains an
`also_seen_as` entry on the next sync; an unparsed one is written a second time,
once, and the older copy can be deleted by hand.

The UUID is also the join key: `also_seen_as` carries it onto whichever row ends
up owning the flight, so a contrail row can be joined back to the seat, PNR and
tail number that only the export holds. See the README.

### An edited flight loses fields in the export

"Edit any flight" does more than drop the UUID. The edited flight is exported
with `PNR`, `Seat`, `Seat Type`, `Cabin Class` and `Flight Reason` blank, though
the app still shows them, while every export taken before the edit still holds
them under the old UUID. Read on its own, the newest export would price the
flight as economy, up to about four times too low for long-haul business, and an
older export that called the flight off would keep calling it off through the
old UUID, overruling the edit that corrected it.

So `flighty_csv.carry_over_edits` recognises that shape: a row without a UUID in
one export, matched to a UUID that export no longer lists but an older one
does, on date and route and then the departure, or the airline and flight
number when either side has no time. Each of those five columns left blank is
filled from the newest export before the edit that has a value. Everything
else, the cancellation and the times above all, follows the edited row. The
rows under the old UUID are not read on their own; the edited row carries the
old UUID in `also_seen_as` instead, so a row stored under it keeps its key, a
cancellation the edit states reaches that row, and the export join still finds
the seat and PNR. While the newest export is missing any of those columns, the
sync says so on every run, naming them.

Only that shape. A field cleared on a flight that kept its UUID, or on one that
never had one, was cleared on purpose and stays clear. Two rows that could be
the edit, or two vanished UUIDs one row could replace, take nothing, as does a
row with no date or one that would not parse. Nor does an edit matched only in
an older export whose key a newer, unmatched row holds: that reading is not
the one kept, so the old UUID stays readable as before.

A flight Flighty wrongly marked cancelled, then corrected with that edit, is
exported with `Canceled=false`. A row already stored as cancelled and departed is
never changed by a sync, so it stays out of the total; the sync warns about it
on every run instead, and the fix is by hand: clear `status`, and set
the cabin figures if they are blank (`emissions_kg_economy`, or the cabin flown),
as `emissions_kg_actual` is re-derived from them. See "A cancellation stated after
departure" in [resync.md](resync.md).

**Keep the older export.** It is the only file holding those fields: the CSV
stores the cabin and the reason but not the seat or the PNR, and a log rebuilt
without it prices the flight from the blank row.

## The test fixture's airport codes are real

JFK, LHR, CDG and FRA, deliberately, so CI exercises the timezone conversion —
plus QQQ/ZZZ which are genuinely unassigned so the fallback is covered too. An
earlier fixture used AAA/BBB/CCC believing them fake; they are Anaa, Benson and
Jardines del Rey, and adopting real timezone handling silently shifted its dates.

`tripit_ical` accepts a local path or `file://` URL, which is what lets CI run
`--dry-run` against the fixture with no network and no mocking. `--dry-run`
deliberately doesn't require `TIM_API_KEY`, for the same reason.
