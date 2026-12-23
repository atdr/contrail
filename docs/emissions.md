# How emissions are computed

## Exact, or a route average

Every flight that hasn't departed goes to `computeDetailedFlightEmissions`.
Anything that comes back without figures falls to `computeTypicalFlightEmissions`,
a route/market average that works for any date. `emissions_source` records which
answered.

**"Hasn't departed" is necessary but not sufficient.** Verified against a real
feed: two Iberia flights three weeks out came back empty while two BA long-hauls
seven weeks out priced exactly. TIM has to recognise the specific flight. The
fallback is the shape of the API, not a bug to fix.

## The detailed endpoint rejects past dates

`computeDetailedFlightEmissions` enforces the documented "must be a date in the
present or future" with a **400**, where the plain endpoint merely returns an
empty result — and one past flight fails the entire batch. So `compute()` never
asks about a flight that has already departed, and if a batch is refused anyway
it bisects to find the offender, dropping only that one flight to the plain
endpoint. Falling a whole batch back would lose the provenance for every good
flight in it, and provenance cannot be re-fetched later.

## A flight or market TIM refuses outright

A request that is malformed rather than merely past is refused by the plain
endpoint as well. That flight then gets no exact figure and falls to the route
average like any other unpriced flight. `computeTypicalFlightEmissions` is
narrowed the same way: a 400 splits the batch until the one market at fault is
found, and its flights are recorded as `no_data`. Either refusal is named on
stderr (carrier and number, route, date) so the row can be fixed at its source.
Only a 400 is narrowed. Any other error still fails the sync, because it says
nothing about which entry is at fault. So does a 400 whose body gives the reason
`API_KEY_INVALID`: Google answers a key that is not valid at all with a 400 rather
than a 401 or 403, and narrowed as a refusal it would record every flight as
`no_data` and report success.

Before any of that, a code TIM cannot take is never sent. A flight whose
airport is not a three letter IATA code (OpenFlights records an airport that has
none under its four letter ICAO code) is not asked about at all and is recorded
as `no_data`, to be filled in by hand. A flight whose operating carrier is not a
two character IATA designator (Flighty keeps the ICAO code of an airline the
bundled table cannot resolve) skips only the exact call, since the route average
needs no carrier. Both are named on stderr too.

## Transient failures are retried

A 429, a 500, 502, 503 or 504, a dropped connection or a read timeout is retried
before the sync gives up, for all three TIM endpoints and the TripIt feed alike
(`contrail.net`). Four attempts in all: the second straight away, then after 4
and 8 seconds, or after whatever `Retry-After` asks for, capped at 20 seconds,
so the waiting stays within a minute. A 400 is never retried, since it is TIM
refusing an entry, handled above. A connection that drops while the answer is
being read is retried too, from the same three retries rather than a fresh set,
and so is each hop of a redirected feed. A POST answered with a redirect is not
followed, so the API key is never sent anywhere TIM did not ask to be called.
When the attempts run out the sync fails as it always did, naming the last
status. This matters more here than for most tools:
the last sync before a departure is the last chance at an exact figure.

## Checking the live API: `contrail check`

The test suite mocks every request, and `sync --dry-run` never prices, so
neither says whether a key still works or whether TIM still answers the way the
provider expects. `contrail check` does, without touching anyone's data. It
sends two made-up flights through the provider's own `compute()`, in one call,
as a sync would:

- **LH400 FRA-JFK, 30 days ahead**, which must come back with an exact figure
  from `computeDetailedFlightEmissions`. A daily scheduled flight that has kept
  its number for decades. TIM covers flights departing in the next 11 months,
  but schedules are filed and revised a season at a time, so a month out sits
  well inside what is filed and never close to departure.
- **LHR-JFK, 30 days ago**, which must come back as a route average from
  `computeTypicalFlightEmissions`. The date is what sends it there, as it does a
  flight first seen after departure.

The constants and the reasoning sit together in `src/contrail/probe.py`. It
reports one line per probe, with the figure and the endpoint that answered, then
a pass or fail line, and exits 0 only on a pass. The failures say where to look,
and so does the exit status: 1 for the instance, 4 for the probe or contrail, so
a workflow can fail on the first and only warn on the second.

| What happened                                      | Points at                              | Exit |
| -------------------------------------------------- | -------------------------------------- | ---- |
| 401 or 403, or a 400 for an invalid key            | the instance: the key, or the API off  | 1    |
| No answer at all, or another error status          | the instance's network, or TIM itself  | 1    |
| No exact figure for LH400, route average fine      | the probe: the flight was renumbered   | 4    |
| The detailed endpoint refused, the plain priced    | contrail: TIM's validation has changed | 4    |
| No route average for LHR-JFK                       | contrail: the typical endpoint changed | 4    |
| The right endpoint answered with no economy figure | contrail: TIM's answer changed shape   | 4    |

A renumbered or withdrawn probe flight is the known way this goes stale, and
the "Hasn't departed" note above is a reminder that TIM has to recognise the
specific flight. When it happens, move the probe to another long standing
daily flight in a release.

What it does **not** cover: the 400 handling above. A probe TIM refuses is a
failed probe, so the split and retry path in `_post_detailed` and
`_post_typical`, and the drop to the plain endpoint, are still exercised only by
mocked tests. Nor does it catch a failure that only some instance's own data
would trigger; pricing a sample of real flights (shape B in atdr/contrail#21) is
the idea for that, not built.

## What the CO2e figure counts changed in TIM 4.0

contrail stores TIM's headline per-passenger figure. Up to version 3 that counts
greenhouse gases only. From [4.0](https://github.com/google/travel-impact-model#changelog),
released on 9 December 2026, it also counts short-lived pollutants: nitrogen
oxides, sulphur oxides, water vapour and soot, converted to CO2e over 100 years.
Contrail warming is still not in it.

| Figure                                             | Counts                                      |
| -------------------------------------------------- | ------------------------------------------- |
| TIM before 4.0, exact or route average             | Greenhouse gases                            |
| TIM 4.0 and later, exact or route average          | Greenhouse gases and short-lived pollutants |
| EASA label, whatever `model_version` its row holds | Greenhouse gases                            |
| No `model_version`, and not an EASA label          | Not known                                   |

- **Route averages changed too.** The
  [reference](https://developers.google.com/travel/impact-model/docs/reference/rest/v1/flights/computeTypicalFlightEmissions)
  says of `computeTypicalFlightEmissions` that "tank-to-wake also includes SLCP
  emissions", SLCP being short-lived climate pollutants.
- **EASA labels did not.** A label replaces TIM's own estimate, and the
  [regulation behind it](https://eur-lex.europa.eu/eli/reg_impl/2024/3170/oj)
  counts carbon dioxide, methane and nitrous oxide, and says it does not cover
  nitrogen oxides or particulates. The `model_version` on such a row is the one
  the whole response carried, so `emissions_data_source` decides first.

**Comparing years.** A year priced under 4.0 can look worse than an earlier one
for the same flying, and a year that spans the change is part one and part the
other. In Google's worked example the pollutants add 23,417 kg to the 190,120 kg
from burning the fuel, about 12%, or about 10% once producing the fuel is
counted. The share differs by flight. 4.0 also changed the load factors and the
fuel burn correction, so the pollutants are not the only reason a figure moves.
It can adjust for sustainable fuel mandates as well, though Google lists none as
applied yet.

contrail converts nothing. The older responses do not contain the pollutants, so
raising old rows would be inventing data. From 4.0 on, the raw log keeps the
pollutants separately, in `slcpEmissionsBreakdown`, for a flight the detailed
endpoint priced; a route average comes with no breakdown. Passport's estimate
quality section says when the completed flights in view mix both kinds, with a
count of each that opens its flights. A priced flight of unknown kind is in
neither count.

## Does timing a call help? Probably not, but it isn't settled

Responses carry a dataset stamp in `model_version` — the `+dated` suffix of
`3.0.0+20260814`. Google documents these as "model datasets recreated with
refreshed input data".

**What is actually observed:** `dated` read `20260814` on both 14 and 15 August,
so the stamp does not move daily.

**What is not:** whether a flight-level input — the assigned aircraft above
all — can change _within_ a dataset stamp. If the aircraft is baked in at
rebuild, then a call an hour before departure returns exactly what the morning's
call returned and timing a sync is pointless. If TIM refreshes schedule data
more often than it bumps `dated`, a late run could catch a swap. **This has not
been tested**, and it's the question that decides whether a pre-departure run is
worth scheduling.

The raw sidecar is the instrument for settling it: it records each _distinct_
answer per flight, so a figure that moves while `dated` holds steady is exactly
what would show up. Worth checking after a few upcoming flights have been through
several syncs.

Two things hold regardless. Re-pricing on every run until departure already
captures whatever the last pre-departure sync can see. And GitHub's `schedule:`
is static and best-effort — routinely delayed, occasionally dropped — so
minute-precision isn't available there whatever TIM does.

## TIM is leg-based, so contrail must be too

`BA15` flies LHR–SIN–SYD under one number. Asked about all three routings a month
out (model `3.0.0+20260815`):

| Request                                                        | Result                   |
| -------------------------------------------------------------- | ------------------------ |
| `(LHR, SIN, BA, 15, 2026-09-15)`                               | priced, 540.0 kg economy |
| `(SIN, SYD, BA, 15, 2026-09-16)`                               | priced, 344.5 kg economy |
| `(LHR, SYD, BA, 15, 2026-09-15)` — the published through route | **no figures**           |

So a flight number is not a unit TIM prices; a leg is. Asking for the through
route gets nothing at all, and the two legs are separately priced and additive.

This settles the identity question in [resync.md](resync.md) from the emissions
side as well as the data-model side: the legs _have_ to be separate rows, because
a single through row could not be priced exactly at all. Note the second leg's
local departure date is the day after the first's — the date sent is local at
each leg's own origin, so a leg crossing midnight or the dateline needs its own,
which `airports.departure_date` already handles.

It also bounds the through-flight clash described in resync.md. A source
reporting one SYD–LHR segment would fall back to a route average for a market
nobody flies non-stop, so the risk there is double counting, not a wrong figure
on the legs.

## TIM never names the aircraft

Not even from the detailed endpoint. The closest signal is
`fuelBurnEeaStrategy` (stored as `aircraft_match`), which says how well TIM
matched an airframe without saying which. An equipment swap can therefore only
ever be _inferred_ from a changed figure.

This is why open rows are re-priced on **every** run, including ones already
priced `exact`: the figure depends on the aircraft, and short-haul equipment
changes right up to departure (A319/A320/A321, ceo against neo).

`is_better()` stops a transient blank from downgrading a good figure, and a
response carrying no figures at all never overwrites one that has them — TIM
returns nothing for a flight it cannot price, and that is exactly the row users
are told to fill in by hand.

A Flighty export _does_ name the airframe, and it is stored in `aircraft_type`.
That is a record of what was flown, not an input to any figure: TIM is never told
about it, and it cannot be, since the API takes no aircraft parameter. Its use is
the other direction — a stored airframe beside a moving `exact` figure is
evidence about the equipment-swap question above.

## Watching for a real equipment swap: not yet caught

The question above needs a flight where the airframe actually changes model, not
just tail. Flighty's live app timeline exposes registration changes as they
happen, ahead of departure.

One short-haul flight was checked this way across its pre-departure daily syncs:
`emissions_kg_*` and `aircraft_match` (`AIRCRAFT_MAPPING_EXACT`) were identical
on every run, even though `model_version` bumped daily, confirming contrail
really did re-ask TIM each time. But the app's tail history for that flight
showed several registration changes, all resolving to the same model. So this
was a null result for the test, not for TIM: there was no real equipment change
for it to catch or miss. A stable figure under a non-event does not say whether
TIM tracks a genuine swap promptly, tracks it slowly, or never updates within
the window at all.

**The blocker: Flighty's CSV export carries none of the tail history needed to
find a real case.** Registration changes are only visible in the app's live
timeline. The CSV importer reads a single `Aircraft Type Name` column, one
snapshot value rather than a log, and tail number is explicitly out of storage
scope (see `flighty_csv.py`). This cannot be settled from what contrail stores.
It needs a flight, captured by hand from the app, that swaps model rather than
tail, close enough to departure that a few daily syncs fall on either side of
it. Wait for that flight.

## Keeping everything it returned

TIM refuses to price a departed flight, so whatever is captured while a flight is
upcoming is all there will ever be. Five fields get CSV columns
(`model_version`, `emissions_data_source`, `contrails_impact`, `distance_km`,
`aircraft_match`); the whole response goes to `flight_emissions.raw.jsonl` —
the well-to-tank/tank-to-wake split, load factors, cargo mass fraction,
seat-area ratios, source versions, the calculator permalink.

The sidecar is append-only and records an answer only when it differs from the
last one for that flight. Appending unconditionally would grow the file daily
and commit for no new information. Corrupt lines are skipped on read: it is a
plain append, and every sync reads it back before appending, so raising would
fail every future run.

`raw_log` and `raw_path` live under **`storage.raw_log`** as `enabled` and
`path`, not per-importer. See [config.md](config.md).

`distance_km` is provider provenance: it is the distance TIM used in that
particular calculation, and can be absent from historical route-average rows.
Passport therefore calculates a separate estimated route distance from airport
coordinates for every flight. It uses that one method consistently for its
distance totals and CO2e-per-kilometre metric; it never fills in or changes the
TIM field.

## The API key

Goes in the `x-goog-api-key` header, never the query string. `requests` embeds
the full URL in every `HTTPError` it raises, and the README suggests piping cron
output to a log file.
