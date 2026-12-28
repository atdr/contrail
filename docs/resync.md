# What a sync may change

**A flight that hasn't departed is contrail's to correct. One that has is left
alone.** (`resync.py`)

That is not only caution. TripIt's feed carries only recent and upcoming trips,
so "absent from the feed" is ambiguous between _cancelled_ and _aged out of the
window_. Confining every change to future flights removes the ambiguity
outright: a future flight cannot have aged out.

## The freeze boundary

The departure instant, from `departure_time` when the source states one. Falling
back, in order:

1. Stored `departure_time` — exact to the minute.
2. The local date **at the origin** (`airports.today_at`).
3. The UTC date, only when the origin can't be resolved.

Never the UTC date alone: it is wrong for part of every day by the origin's
offset, in both directions. At 08:00 in Tokyo the UTC date is still yesterday, so
a flown flight would stay cancellable; at 18:00 in Los Angeles it is already
tomorrow, so a flight departing that evening would freeze before it left.

## While a flight is open

- Date, route, times and flight numbers are corrected from the feed. Arrival is
  the one field a feed may say nothing about — an iCal `VEVENT` need not carry a
  `DTEND` — and silence is not a correction, so a stored arrival survives a feed
  that omits one. A _stated_ arrival does replace it: leaving it fill-only pins
  it while `departure_time` moves, and a rescheduled flight would end up with
  two endpoints that describe no single flight.
- It is re-priced on every run — see [emissions.md](emissions.md) for why even an
  `exact` figure is worth re-asking.
- `cabin_class_known`, `aircraft_type` and `flight_reason` are only ever filled
  in, never overwritten. A stored value is either a hand edit or the one source
  that reports it, and in both cases it is the only copy; a warning names the row
  when a re-synced flight had a cabin set.
- `carrier_icao_code` belongs to the airline the row is priced under,
  `operating_carrier_code` or else `carrier_code`. A source that states one for
  that airline corrects it, since QFA and QJE are both QF. A source that states
  none leaves it alone, unless the airline changes, which clears it. A code
  stated for another airline is ignored: a stale export can name the airline a
  flight was booked with before. It is never reported as a changed field,
  because it prices nothing.
- Disappearing from the feed marks it `cancelled` rather than deleting it. The
  per-cabin figures stay because TIM will never price a past flight again; only
  `emissions_kg_actual` is cleared, which is the single point that drops it out
  of every total. Reappearing restores it.

## The things a past row will accept

`resync.backfill()` may fill a **blank** `arrival_time`, `cabin_class_known`,
`aircraft_type`, `flight_reason` or `carrier_icao_code`, and add to
`also_seen_as`, on a row of any age. A row's own source may mark it `cancelled`
after departure (see below). And a departed `unparsed` row with no figures is
priced once when its own record, matched by key, finally parses
(`resync.upgradable()`). That happens wherever a source keys a row stably: a
TripIt UID, an OpenFlights date and route, a Flighty row with no ID. The freeze
protects figures and the row has none; it takes the route average, as any late
discovery does, and keeps anything typed into it by hand. A row whose figures
were filled in by hand, the README's repair for an unparsed row, is not
repriced, and neither is one whose flight another row already counts (a second
source's priced row beside this one's placeholder): that would be two figures
for one flight. Nothing else in this module touches a departed flight.

One correction happens before any of this, as the log is loaded. An `unparsed`
Flighty row from 0.13 or earlier may hold the airline's ICAO code (`TOM`), and
`flighty_csv.migrate_carrier_codes()` replaces it with the IATA code (`BY`) that
every other row uses, and moves the ICAO code to `carrier_icao_code`. The
bundled table decides, so it needs no network and no export. It changes no
figure and no match: an unparsed row is never matched by its flight number.

Back-filling is safe because it isn't what the freeze protects against. The
freeze exists for two reasons — absence from a feed is ambiguous for a past
flight, and TIM will not re-price one — and neither is in play. A back-fill
re-prices nothing and re-fetches nothing. Arrival only makes scheduled duration
available; setting a cabin changes which of the per-cabin figures the row
_already holds_ feeds `emissions_kg_actual`, which is precisely the hand edit
the README documents.

And refusing it would refuse the point. A Flighty export is typically two decades
of flights, essentially all in the past; if the correction only applied to
upcoming ones, adding an export to an existing log would fix nothing.

### A cancellation stated after departure

A cancellation on the day of travel is the ordinary kind, and a Flighty export
is taken by hand, so it nearly always arrives after the scheduled departure. A
record matched to a departed row **by key**, so from the row's own source, that
**states** `cancelled` marks the row cancelled (`resync.called_off()`). It
re-prices nothing, and `resync.cancel()` keeps the per-cabin figures as it does
for any cancellation, so clearing `status` by hand undoes it.

The freeze has nothing to protect here: this is a statement, not an absence.
Only the row's own record counts. A second source's cancellation still does not
reach a departed row, and neither does one that collapsing folded into the
row's record from another source, since `cli.reconcile` reads which keys stated
it before collapsing.

A row its own record calls off claims no identity in the same run, departed or
not, so a same day rebooking on the same route gets a row of its own rather
than being filed against the flight that never flew, whether it parses or not.
A replacement first seen after departure prices to the route average, like any
late discovery.

The reverse is deliberately not done: a departed cancelled row is **not
restored** when its source lists it again uncancelled. A record that says
nothing about cancellation (TripIt never states one) looks the same as a record
that says the flight went, and a departed row's `status` may be a hand edit, so
restoring would overwrite it on every sync. Restoring stays confined to open
rows.

What a sync does instead is **say so**. A departed row stored as cancelled whose
own source now states the flight was not cancelled is reported as a `WARNING`
on every sync and dry run (`resync.stated_flown()`,
`Reconciliation.stated_flown`), naming the flight by date and route. Only a
source whose records state
cancellation either way can trigger it, which today is Flighty alone, through
its `Canceled` column (`states_not_cancelled` on the importer, read by
`cli._states_flew`, which counts only an explicit `false`, never a blank cell).
A TripIt or OpenFlights record never says "not cancelled", only nothing, so it
cannot. The same rule as a stated cancellation
applies to whose word counts: the record under the row's own key, or one of its
own source's earlier keys an edited row carries, and a cancellation stated for
that key anywhere beats it. The warning writes nothing and is not a changed
flight, so it repeats until the row is fixed by hand: clear `status`, and set
the cabin figures if they are blank (`emissions_kg_economy`, or the cabin
flown), because a departed flight cannot be priced again and
`emissions_kg_actual` is re-derived from them.

## One flight, two sources

Identity is `(flight_date, origin, destination)`. The first source to report a
flight owns its row; a second one reporting the same flight never creates a
second row.

Within **one** source the identity is not enough, because a route can be flown
twice in a day: LHR–EDI in the morning, back at midday, and LHR–EDI again in
the evening. Two of one source's entries sharing an identity are one flight only
on positive evidence (`resync.same_flight()`):

1. **The same departure, when both state one.** A codeshare listed twice shares
   its schedule; a repeated route cannot. When both state a time it decides,
   since a diversion flown again keeps its flight number but not its departure.
2. **Otherwise, a shared flight number**, one entry's number equal to the
   other's or to its operating number.

Failing both they stay two rows, and the run says so (`TWICE?` in a dry run) on
the run that adds them. If they really are one flight entered twice, the fix is
to remove the duplicate in the source: a row deleted from the log is written
again by the next sync. Keeping a pair apart wrongly leaves two visible rows;
folding wrongly loses a figure, and possibly a cabin, silently. When the two
disagree about cancellation, only a shared number counts: that is a flight
called off and rebooked on the same route, two flights with one of them flown.

- **Within a run**, two records with one identity are collapsed before
  reconciliation, keeping the first. The winner takes any field the loser knew
  and it didn't, and records the loser's key. This is what stops a Flighty export
  that lists a codeshare under both its marketing and operating number from
  counting the flight twice. A record joins a winner only if it is one flight
  with every record already folded into it, so a second source cannot carry one
  source's two flights into a single row.
- **Against the file**, a record whose key is unknown but whose identity is
  already stored back-fills that row instead of adding one. It is never sent for
  pricing: the row already has its figure. Several rows may share an identity,
  so each candidate row is checked against everything that already speaks for
  it: its own reading, this run's record for each key in its `also_seen_as`,
  and whatever this run has already filed against it. Every one of those from
  the same source as one of the record's must pass the same evidence test, each
  compared on what that source itself said, never on fields merged in from
  another source. Otherwise a re-keyed second flight would be filed against the
  first, or two flights of one source against one row. A row already linked to
  the record's key is preferred, unless its own source now contradicts the
  link: that is a route flown twice that an older sync folded into one row, so
  the link is dropped and the flight gets a row of its own. Whatever the older
  sync filled in from the other flight stays, since it cannot be told from the
  row's own values; the figures are untouched.
- **A numbered key follows the stored departure.** A source with no ids of its
  own, `openflights_csv` and a Flighty row without a UUID, numbers a route flown
  twice in a day `#2` onwards in departure order, afresh on every read. So an
  earlier flight added later takes a stored flight's number. Before anything is
  matched, `cli._remap_ordinals` gives a record the key of the stored row of its
  source, date and route with exactly its departure. The stored row keeps its
  key, so a row's number may no longer follow the source's. The records and rows
  left over, those stating a time, are then paired in departure order when there
  are as many of each: that is how a retimed flight finds its row. One of each
  is a flight retimed; several is a guess, warned about (`ORDER?` in a dry run)
  where it overrides the source's numbering. A record left holding a key that
  went elsewhere takes the first number not stored, linked or in use. A side
  with no time takes no part, and a flight added beside a stored row where
  either states no time is warned about once, on the sync that adds it
  (`UNTIMED?` in a dry run), since it may be that row again. A departure two
  entries share keeps the source's numbering, and a different count of records
  and rows left over (a flight added or removed while another was retimed) keeps
  only the exact matches; in both, a flight then filed against a row departing
  at another time is warned about (`CLASH?` in a dry run). A numbered key
  folded into another source's row, in its `also_seen_as`, counts as a stored
  flight at that row's departure, and several of one row's keys count as one;
  otherwise a flight folded into a TripIt row would take a fresh number on
  every sync. See [parsing.md](parsing.md#identity).
- **An unparsed event links by identity too**, when it recovered a whole
  route and date. Any row of another source may absorb it, parsed or unparsed,
  and records its key; so may a flight or event the same run is writing. A
  letter-suffixed charter number that two sources both fail on, or that one
  parses and the other cannot, is then one row. The reverse never happens: an
  unparsed row does not absorb a parsed reading, which would never be priced.
  A key a row already lists in `also_seen_as` stays with that row, and an open
  row is matched on the route and status the feed gives it this run. An event
  never joins a flight its own source already owns or is linked to: it carries
  none of the evidence above, having no time and a number that did not parse.
- **A cancelled row does not claim its identity.** If one source called a flight
  off and another says it flew, the flight that happened deserves a row rather
  than being filed against one that counts for nothing.
- **A row another source still reports is never cancelled**, even if the source
  that owns it went quiet.

Ordering decides ownership, so it is the order they appear in `importers:`. That
is deterministic and stable, which matters more than which source is "better":
the row is the same flight either way, and `also_seen_as` reaches the rest. The
one ordering that does matter is `openflights_csv` last. Everything in it is
hand typed, so it should fill blanks on a flight a schedule-backed source has,
never own it; `OPENFLIGHTS_CSV_PATH` is appended after the others for that
reason.

**Not the flight number.** `BA16` can be SYD–SIN and SIN–LHR on one day, in two
different cabins. See [parsing.md](parsing.md).

## A flight one day off another source's

Identity includes the date, so a flight one source dates a day wrong matches
nothing and is counted twice. A hand-typed post-midnight departure is the usual
cause. `reconcile` checks each _new_ flight against stored rows and other new
flights from a different source on the same route a day either side, and warns
(`DAY OFF?` in a dry run). It changes nothing: a route flown on consecutive days
is ordinary. Pairs from one source are skipped, since a source listing two days
is describing two flights. Only new flights are checked, so the warning appears
on the run that would add the flight and not on every sync after, which is why
the README says to dry-run a backup first. A real sync writes the row in the
same run that warns, and correcting the date afterwards cannot take it back:
the date is in an OpenFlights key, so the corrected flight arrives under a new
key, and the old row has departed and is never removed. The warning says to
delete it by hand. When one side comes from an importer marked `user_entered`,
the warning says to doubt that side.

## Open: a through flight alongside its legs

If a source reports `BA16` as one SYD–LHR segment while another reports the two
legs, nothing matches them and the journey is counted about twice. contrail
detects the chain and prints a warning naming both, then changes nothing.

Deliberately not resolved automatically. Which representation is right depends on
what actually happened, and the legs can carry two cabins that a single through
row cannot express — so an automatic answer would sometimes destroy the better
data. It needs a real capture to settle: **does TripIt emit a through flight as
one VEVENT or two?** Unknown. Until that is answered, a visible clash beats a
confident guess.

The legs are the better data whichever way that lands: TIM prices a leg and
returns nothing at all for a published through route
(see [emissions.md](emissions.md)), so a through row could never be priced
exactly. The cost of the clash is double counting, not a wrong figure.

## Guards worth knowing

- **A column the row doesn't have is back-fill, not a feed change.**
  `differences()` skips absent fields. Gaining a column would otherwise mark
  every stored row changed on the first sync after an upgrade — and `changed` is
  what bypasses the no-downgrade guard, which would replace a whole file of exact
  figures with route averages and then freeze them that way.

- **Only a source that returned something, or vouched for its emptiness, may
  cancel its own rows.** With several sources configured, one silently empty
  source would otherwise cancel every flight it owns while the others kept a
  global guard happy. An importer vouches (its `vouched` attribute, read by
  `cli.collect`) when it was really read: `tripit_ical` when the body parsed as
  a `VCALENDAR`, `flighty_csv` and `openflights_csv` when the path matched at
  least one export. Without that, cancelling the last upcoming flight in a feed
  could never be recorded, since the feed then returns no records at all.
  Granularity is the
  importer id, so two sources of the same _type_ still cannot be told apart —
  known, not solved; it needs a per-source identity in the row
  ([#10](https://github.com/atdr/contrail/issues/10)).

  Two sources of _different_ types — the ordinary `tripit_ical` plus
  `flighty_csv` pairing — are told apart correctly, so the common case is safe.
  The trap is two of a kind, and `flighty_csv` makes that easier to reach than it
  used to be: a path matching no export warns and yields nothing rather than
  raising, so "this source returned nothing" is now an ordinary state instead of
  a hard failure.

- **A run in which no source returned or vouched for anything refuses to cancel
  anything** and exits non-zero. `--dry-run` is exempt: it can neither write nor
  cancel. A quiet stretch, where TripIt vouches for an empty calendar and nothing
  upcoming is stored from it, is an ordinary successful run.

- **A source that vouched but returned nothing cancels at most two upcoming rows**
  (`cli.EMPTY_SOURCE_CANCEL_LIMIT`) unless the sync is run with `--force`; past
  that the run refuses, writes nothing and names `--force`. A dry run reports the
  refusal and exits 0. The cap exists for an open question: whether a revoked
  TripIt URL returns an error or a valid empty calendar. Two admits a cancelled
  return trip, the usual shape of a last trip, and a wrong cancellation of an
  open row keeps its figures and is restored if the flight reappears.

- **The file is written only when content actually changed.** Re-pricing runs
  unconditionally, so `_merge_row` keeps the original `sync_timestamp` on a no-op
  and `cmd_sync` compares against the rows as loaded. Otherwise contrail-gh would
  commit every single day for nothing.

## Open: does TripIt reuse the calendar UID?

Unknown, and it decides which path a changed itinerary takes. If the UID is
reused, a change is an update. If TripIt mints a new one, the old row looks
cancelled and the new one looks new — a cancelled row plus a fresh row rather
than an edit.

Both are handled and neither loses data, so no decision is needed. It wants a
real before/after `.ics` capture the next time a trip actually moves. The cases
to design against: a same-day time change, a whole trip cancelled, a destination
changed within the week on the same PNR.
