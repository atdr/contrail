# contrail

Estimates the CO2e of flights taken or booked and keeps a log. Reads a TripIt
iCal feed and Flighty CSV exports, prices each flight with Google's Travel Impact
Model, writes a CSV.

## Commands

```bash
python3.13 -m venv venv && ./venv/bin/pip install -e ".[dev]"
./venv/bin/pytest -q
./venv/bin/pytest -q --cov --cov-report=term-missing   # what CI reports to Codecov
./venv/bin/ruff check . && ./venv/bin/ruff format .
./venv/bin/pip install -e ".[dev,browser]" && ./venv/bin/python -m playwright install chromium
./venv/bin/pytest tests_browser --browser-channel chrome   # Passport in a browser; see CONTRIBUTING.md
TRIPIT_ICAL_URL=tests/fixtures/sample_feed.ics \
  FLIGHTY_CSV_PATH=tests/fixtures/sample_flighty.csv ./venv/bin/contrail sync --dry-run
./venv/bin/python scripts/refresh_airline_codes.py   # needs network; run by hand
./venv/bin/python scripts/refresh_airport_names.py   # needs network; run by hand
./venv/bin/python scripts/compare_passports.py main HEAD --csv-path LOG.csv   # review a Passport change; see CONTRIBUTING.md
```

Python 3.11+ to run, 3.13 to develop: `.mdformat.toml` sets `exclude`, which
errors below 3.13, so a 3.12 venv would put an `mdformat` on `PATH` that cannot
read its own config. The published floor is unchanged, and the matrix tests
every supported minor through 3.15. The default `python3` on this machine is
3.7. Use `/usr/local/bin/python3.13` explicitly.

## Architecture

Three protocol seams:

| Seam         | Protocol                                                                | Implementations                                 |
| ------------ | ----------------------------------------------------------------------- | ----------------------------------------------- |
| `importers/` | `Importer.fetch(config) -> Iterable[FlightRecord \| UnparsedEvent]`     | `tripit_ical`, `flighty_csv`, `openflights_csv` |
| `emissions/` | `EmissionsProvider.compute(flights, now) -> dict[key, EmissionsResult]` | `tim`                                           |
| `storage/`   | `Storage.load() -> list[dict]`, `save(rows)`                            | `local_csv`                                     |

Each seam has a registry keyed by the implementation's own `id`, and one
`lookup_type` in `config.py` resolves a config `type:` against it. The raw log
(`storage/raw_log.py`) has a registry of its own rather than a row in `STORAGES`:
it appends provider answers and has no `load`/`save` pair, so it is not a
`Storage` and must not be namable where one belongs.

`cli.py` owns the flow: load config → load storage → collect from every source →
collapse records that are the same flight → reconcile against what's stored →
price → build rows → normalize → save.

Two keys, and the difference matters:

- **`f"{source}:{source_id}"`** identifies a _record_. It is the dedup key and
  what `also_seen_as` stores.
- **`(flight_date, origin, destination)`** identifies a _flight_, across sources.
  `resync.identity()`. Never the flight number — see the gotchas.

## Conventions

- Conventional commits. release-please owns versions, tags and `CHANGELOG.md` —
  never hand-edit the changelog or the version in `pyproject.toml`.

- `__version__` is read from installed package metadata, so `pyproject.toml` is
  the single source of truth. Code that needs the version imports `__version__`
  rather than spelling it out — see the gotcha on version pins for the two
  literals that remain.

- **No test may make a real network call.** Mock `requests` in both directions.

- **Codecov's statuses can fail.** The `coverage` job, which `ci.yml` runs
  from atdr/github-boilerplate's `python-ci` workflow along with ruff and the
  pytest matrix, re-runs the suite once under `pytest --cov` and uploads
  `coverage.xml` to Codecov, which supplies the README badge, per-PR comments
  and history. The pytest matrix is what proves the suite passes. Codecov's
  own two status checks must not be `informational` in `codecov.yml`, and the
  `project` one needs a `threshold`: the boilerplate conventions check (0.4.0)
  fails otherwise, because a status that cannot fail says nothing. They are
  not in the branch ruleset, so they do not gate a merge by themselves. The
  upload step is `continue-on-error` because an outage there says nothing
  about the change under review. The coverage run itself stays blocking: a
  step that cannot fail is a check that proves nothing.

  `[tool.coverage.run]` in `pyproject.toml`, not the CI command line, is what
  sets the scope, so a local `--cov` run measures what CI measures. Two
  settings there are load-bearing. `source = ["src/contrail", "scripts"]`
  measures the package and its maintainer tooling rather than what the tests
  imported: it keeps `tests/` out of the report, and it reports a module no test
  imports at all at 0% instead of omitting it, which is the difference between
  a visible gap and an invisible one. `branch = true` counts the untaken side
  of a condition, which is where the parsing and resync code actually hides its
  gaps.
  `tests/test_coverage_config.py` guards the arrangement.

- **Every workflow is named after its own file**, and the description goes on
  the job. GitHub labels a check `<workflow name> / <job name>` and never shows
  the filename, so `ci / playwright` names both the file to open and what it
  did. A matrix job's `name:` has to interpolate the matrix value
  (`pytest ${{ matrix.python-version }}`) or all four legs produce checks
  called the same thing. `tests/test_workflow_naming.py` enforces this, the
  same guard `atdr/contrail-gh#7` added as a shell step in CI there because
  that repo has no test suite to hold it instead. The `Analyze (python)` and
  `Analyze (actions)` checks are the exception and always will be: CodeQL runs
  from default setup, which is a repo setting rather than a file, so its name
  and its timeout are GitHub's to choose.

- **Every job that can carry `timeout-minutes` sets one.** GitHub's default is
  six hours, and the failure that matters is a stall rather than an error: a
  `pip` or `npx` fetch that hangs never fails on its own. Ten minutes
  everywhere except the gate jobs, which get five. A job whose only key is
  `uses:` cannot carry it, which is why the setting lives inside a reusable
  workflow rather than on its callers, and why the guard in
  `tests/test_workflow_naming.py` skips such a job instead of failing it.

- **Branch protection requires the gates, not the jobs.** Each of `ci.yml`,
  `checks.yml` and `pull-request.yml` ends in a gate job (`ci gate`,
  `checks gate`, `pull-request gate`) that fails unless every job before it
  succeeded or was skipped, and the ruleset requires only those three. Adding a
  job means adding it to its gate's `needs`, never to the ruleset. `checks.yml`
  (markdownlint, mdformat and the conventions check) and `pull-request.yml`
  (conventional commit types for commits and the PR title) come from
  [atdr/github-boilerplate](https://github.com/atdr/github-boilerplate),
  pinned by tag, and Dependabot moves the pins together.

- **Markdown is formatted, not hand-aligned.** mdformat owns table padding and
  whitespace; markdownlint-cli2 owns line length and the rest. Run
  `./venv/bin/mdformat .` rather than lining a table up by hand. Prose wraps at
  80, except `README.md`, which wraps at 100 and says so in a
  `markdownlint-configure-file` comment at its foot — a per-file override only
  markdownlint honours, and one reason it is still here.

- **Passport's CSS and JS are Biome's.** `biome.jsonc` scopes it to
  `passport/*.js` and `*.css`, never `vendor/`, and says why each setting is
  there. `pre-commit run biome-ci --all-files` checks without installing Biome
  yourself; `biome check --write` applies fixes. The version is pinned twice,
  in `ci.yml` and `.pre-commit-config.yaml`, and the two move together.

- This repo is public. Never commit a real CSV, a raw log, or `config.json` —
  all are gitignored.

- **When updating docs at the end of a change, skim the open issues**
  (`gh issue list`) for any the change touched. Cheap, and it catches both
  directions: an issue quietly fixed, and one made easier to hit.

  **Findings about your own change belong in the same PR** — that is not two
  things in one PR, it is one change described accurately. A doc line your change
  just made wrong, or an issue whose shape it altered, is part of that change; a
  reviewer needs it in front of them, and splitting it out means `main` is briefly
  wrong on purpose. Only a finding that stands entirely apart from what you built
  earns its own PR; note it on the issue either way.

  The one exception is the release PR: `chore(main): release X.Y.Z` is generated
  by release-please from commit subjects, so anything hand-added there is
  clobbered on the next regeneration.

## Depth

- [docs/config.md](docs/config.md) — the config file: one section per package,
  what each key does, and the 0.4.x keys still read
- [docs/parsing.md](docs/parsing.md) — the ported regexes, local dates,
  codeshares, why `parse()` is two-pass, reading a Flighty export
- [docs/emissions.md](docs/emissions.md) — exact vs route average, the past-date
  400, what gets kept, and the open question about timing
- [docs/resync.md](docs/resync.md) — what a sync may change, the freeze boundary,
  cancellation, matching one flight across two sources
- [docs/storage.md](docs/storage.md) — where the columns and their values
  are defined, CSV invariants, and why there's no total
- [docs/tripit-api.md](docs/tripit-api.md) — investigated, not used, and why
- [docs/stability.md](docs/stability.md) — what 1.x promises not to break, and so
  what needs a new major version
- [docs/contrail-gh.md](docs/contrail-gh.md) — **what a change here obliges in the
  template repo**

## Gotchas most likely to bite

- **The regexes in `importers/tripit_ical.py` are validated against real TripIt
  feeds.** They look untidy because real feeds are. Don't rewrite one without a
  failing test that proves the current form is wrong.
- **Mutation is confined to flights that haven't departed.** Past rows are never
  touched — that's what makes "absent from the feed" unambiguous. One exception:
  `resync.backfill()` fills a _blank_ arrival, cabin, aircraft, reason or ICAO
  code on a row of any age, because a Flighty export is almost entirely past
  flights and it re-prices nothing. Migrations run on load, before that rule
  applies: `flighty_csv.migrate_carrier_codes()` corrects the airline code on an
  old `unparsed` row.
- **No field is both feed-corrected and fill-only.** `differences()` and
  `resync.corrections()` read one list, so a field reported as disagreeing is a
  field the merge then settles. Settle it anywhere else and the row never
  converges: the same disagreement is reported on every sync to departure, and
  each of those counts as a changed flight, which is what lets a worse figure
  replace a better one. `arrival_time` is the awkward case — corrected from the
  feed, but never blanked by a feed that states none.
- **A flight is identified by route and date, never by flight number.** `BA16` is
  SYD-SIN-LHR on one day: two legs, two cabins, two rows. Any "dedup by flight
  number" idea silently merges them and loses a figure.
- **The file is written only when content actually changed**, or contrail-gh
  commits every day for nothing.
- **Every value in a row dict is a string**, so a fresh row compares equal to one
  loaded from the CSV. Every row builder must set every column.
- **TIM cannot be asked twice.** It won't price a departed flight, so anything not
  captured while it was upcoming is gone permanently.
- **`contrail check` probes a real scheduled flight.** The constants in
  `probe.py` name LH400 FRA-JFK; if the airline renumbers it, every check fails
  with "no exact figure" until a release moves the probe. Move it to another
  long standing daily flight, and keep the reasoning comment beside the
  constants current. It must stay a command CI runs, never a test: the suite
  makes no network calls.
- **Never print `str()` of a `requests` exception.** It repeats the URL, and a
  TripIt feed URL is a read credential whose token is its path. A connection
  error splits host and path, so Actions secret masking misses it. Describe a
  failure with `request_errors.describe()`, which names only the host, the
  status and the failure class.
- **A runtime dependency bump must be `fix(deps):`, not `chore(deps):`.**
  `chore` is hidden from the changelog, and a stretch of hidden types alone
  opens no release PR at all, so a `chore(deps)` bump of a runtime dependency
  changes what users install with nothing in the changelog and no release. Dev
  dependencies stay `chore(deps-dev):`.
- **`docs:` cuts a patch release, and that is accepted here.** The `python`
  release type replaces release-please's default changelog sections with
  google-cloud-python's, which make `docs` and `deps` visible; the shared
  default hides `docs`, so the `node` release type would behave differently. Any
  visible type that is not `feat` or breaking bumps a patch, so a single docs
  commit on `main` opens a release PR. The hidden types (`chore`, `ci`, `test`,
  `refactor`, `style`, `build`) render empty notes and are skipped, which is why
  a run of `ci:` commits stays quiet.
- **The two install pins in `README.md`, and the two version placeholders in
  `.github/ISSUE_TEMPLATE/bug_report.yml`, are rewritten by release-please**,
  not by hand. They sit inside `x-release-please-start-version` /
  `x-release-please-end` markers (HTML comments in the Markdown, `#` comments
  in the YAML, since YAML has no other comment syntax), and both files are
  listed under `extra-files` in `release-please-config.json` — every marker
  pair and its file both need to be there. Delete a marker and the pin quietly
  rots to whatever release it was written against, which is exactly how it
  drifted before. A _new_ literal version anywhere else is a bug: import
  `__version__` in code, or wire the file into `extra-files` if it's not code.
- **release-please needs the repo setting "Allow GitHub Actions to create and
  approve pull requests"** (Settings → Actions → General). Granting
  `pull-requests: write` in the workflow is _not_ sufficient on its own, and
  the API can report the flag as enabled while it is still blocked. Without it
  the release job fails with "GitHub Actions is not permitted to create or
  approve pull requests".
- **`CHANGELOG.md` and `CLAUDE.md` are excluded from both Markdown tools.**
  release-please regenerates the changelog from commit subjects, so a
  reformat there is undone on the next release and can desync the manifest;
  `CLAUDE.md` is a symlink to `AGENTS.md`, so linting it reports every line
  twice and formatting it writes the same file twice. Both are named in
  `.markdownlint-cli2.yaml` and `.mdformat.toml`.
- **`cli._now()` exists to be monkeypatched.** Tests that use the real clock rot
  once the fixture's dates fall into the past.
- **`src/contrail/data/airline_codes.csv` is generated, never hand-edited.** Fix
  it upstream in Wikidata and re-run the script, or the next refresh reverts you.
  It must be written with LF: `.gitattributes` normalizes, and the csv module
  defaults to CRLF.
- **`src/contrail/data/airport_names.csv` is generated, never hand-edited**, on
  the same terms: fix a name upstream at OurAirports and re-run
  `scripts/refresh_airport_names.py`. There is no corrections list and no case
  for a particular airport. It gives Passport names only; time zones,
  coordinates and countries stay with `airportsdata`.
- **`tests/fixtures/sample_flighty.csv` is synthetic.** This repo is public and
  a real export is someone's entire travel history.

## Related repos

- `atdr/contrail-gh` — public GitHub Actions template. Pins a contrail release
  tag and ships a header-only CSV that has to match it. **A schema or output
  change here needs a matching change there** — see
  [docs/contrail-gh.md](docs/contrail-gh.md).
- A **private instance** created from that template (`octocat/my-contrail` in the
  docs). Real data and secrets — never referenced by name in anything public.
