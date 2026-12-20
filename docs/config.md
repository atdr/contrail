# Configuration

`config.json` or `config.yaml`, read from the directory you run contrail in, or
named with `--config`. Both are gitignored: both hold secrets.
The file is read as UTF-8, with or without the byte order
mark that Notepad and Excel add.

Everything here is optional. Two environment variables are enough to run
contrail, and that is how the GitHub Actions template does it.

## The shape

One section per package under `src/contrail`. A section that names a protocol
seam carries a `type`, because a registry resolves it to a class.

```yaml
importers:
  - type: tripit_ical
    url: https://www.tripit.com/feed/ical/private/YOUR-FEED-ID/tripit.ics
    airline_lookup: true
  - type: flighty_csv
    path: flighty/

emissions:
  type: tim
  api_key: YOUR-GOOGLE-CLOUD-API-KEY

storage:
  flights:
    type: local_csv
    path: flight_emissions.csv
  raw_log:
    type: jsonl
    enabled: true

passport:
  format: standalone
  output_path: passport.html
```

`contrail init` writes this file as `config.json`, and `contrail init --yaml`
writes the commented YAML version. Both ship inside the package, in
`src/contrail/data/`, so a pip install has them. They are the same
configuration in both formats, and a test asserts they stay that way.

## Resolution order

Highest priority first:

1. CLI flags: `--csv-path`, `--output`, `--format`
2. Environment variables
3. `config.json` / `config.yaml` / `config.yml`, first found, in that order
4. Built-in defaults

Environment variables beat the file because that is what every deployment target
injects. GitHub Actions secrets, a cron environment and Lambda variables all
arrive that way, and none of them wants to write a file first.

| Variable               | Sets                                             |
| ---------------------- | ------------------------------------------------ |
| `TRIPIT_ICAL_URL`      | a `tripit_ical` importer's URL                   |
| `FLIGHTY_CSV_PATH`     | a `flighty_csv` importer's path                  |
| `OPENFLIGHTS_CSV_PATH` | an `openflights_csv` importer's path, added last |
| `TIM_API_KEY`          | `emissions.api_key`                              |
| `EMISSIONS_PROVIDER`   | `emissions.type`                                 |
| `CSV_PATH`             | `storage.flights.path`                           |
| `RAW_LOG`              | `storage.raw_log.enabled`                        |
| `RAW_PATH`             | `storage.raw_log.path`                           |
| `PASSPORT_OUTPUT`      | `passport.output_path`                           |
| `PASSPORT_FORMAT`      | `passport.format`                                |

`EMISSIONS_PROVIDER` sets a key now called `type`. The name is kept because
these variables are the contract with the Actions template and every repository
created from it, and renaming one would break a scheduled run for a tidier
spelling.

Setting `TRIPIT_ICAL_URL` or `FLIGHTY_CSV_PATH` with no file at all synthesizes
an importer entry, so a bare pair of variables is a complete configuration. With
a file, the variable updates the matching entry rather than adding a second one:
two entries of one type would import every flight twice.

## Why `importers` is a list

Because order decides ownership. Where two importers report the same flight, the
first one listed keeps the row and the second fills in the blanks it can, such
as the cabin that only a Flighty export knows. See
[resync.md](resync.md#one-flight-two-sources).

A mapping keyed by type would read more tidily and would quietly change that,
and would also make two feeds of one type impossible to express. It is refused
rather than interpreted, for the same reason.

## Why `storage` is keyed by role

`storage/` holds two classes, and they are not interchangeable. `LocalCSVStorage`
implements the `Storage` protocol, which is `load()` and `save(rows)`.
`JSONLRawLog` deliberately does not: it appends what the emissions API returned
and is never read back as rows. See the Seams section of
[storage.md](storage.md).

So the key is the role and the `type` is the implementation. A list would
promise the two are peers and ordered, neither of which is true, and would leave
`[{type: local_csv}, {type: local_csv}]` expressible with no answer to which one
`load()` should read. Anything other than `flights` and `raw_log` is refused.

`storage.raw_log.path` defaults to the flights path with a `.raw.jsonl` suffix,
so `flight_emissions.csv` gets `flight_emissions.raw.jsonl` beside it.

An absent `raw_log` section is not a disabled one, and neither is an `enabled:`
with nothing after it. Only a stated `false` switches the raw log off. Every key
in the file reads an empty value as "use the default", and this is the one where
the wrong guess cannot be undone: TIM will not price a flight once it has
departed, so a provenance record skipped is gone rather than deferred.

## Why `passport` has no `type`

The log is state. TIM will not price a flight that has departed, so a stored row
is the only copy of a figure that can ever exist, and the raw log is kept for the
same reason. Passport is neither. It is a view, rebuilt from the CSV whenever you
ask, which is why `contrail passport` needs no API key, no feed and no network.

`contrail sync --passport` does not change that. It renders the same view once
the log is saved, so a failed page can never cost a figure already fetched, and
it reads `passport.output_path` and `passport.format` like `contrail passport`
does. It is a flag on the command, not a third output of the pipeline.

A `type` there would be an invented choice: there is no protocol and no registry
behind it. The rule the file follows is that a section naming a seam carries a
type because something resolves it, and a section naming a package with one
implementation carries only that implementation's options.

## `passport.format`

The same page in one of two shapes. `standalone`, the default, is one HTML file
with everything inline, which opens from disk and is what `--open` shows.
`site` is a folder for a server: `index.html`, `data.json` with the flights,
and each script, style and the map's land as a file of its own under
`assets/`, fetched from the page's own origin. A browser caches those across
days, so a daily rebuild costs a visitor only the data, and a version control
history only the files that changed. A site cannot open from disk, because
browsers refuse to fetch a `file:` URL; serve the folder, even if only with
`python3 -m http.server --bind 127.0.0.1 -d passport`.

Each format has its own default `output_path`: `passport.html` for a file,
`passport` for a folder. A path that plainly names the other shape is refused
rather than written: a site at a path ending `.html`, or a standalone page at
one ending `/`. Both are checked only when Passport is built, never as the file
loads, so a mistake there can fail the page but never a sync.

A site owns its folder. It removes the assets an earlier version shipped and
this one does not, so it refuses a folder holding anything it did not write,
and writes nothing there. Hidden files such as `.gitkeep` are left alone. Point
it at a new or empty folder, never at a directory that holds anything else.

Both formats carry a Content-Security-Policy that loads nothing from anywhere
else, and a `noindex` robots tag.

## What contrail does not check

**Any entry that carries a `type` keeps its own keys.** `type` is the only
reserved one, and contrail never inspects the rest: `config.py` does not know
what a `url` is, which importer takes a `path`, or what a future `bucket` would
mean. That is what lets a new implementation define its own shape, including an
importer that needs OAuth credentials rather than a URL, without the schema
having to anticipate it. See `src/contrail/importers/base.py`.

The consequence is that a misspelled key inside an entry is silently ignored,
and the implementation reports the field it wanted as missing.

**Every closed set is checked**, which is the rest of the file: the section
names, the `storage` roles, and the keys under `passport`. `passport` is in that
list precisely because it has no `type`, so nothing behind it owns the
leftovers. It is also where a typo hides best, since the flag is spelled
`--output` and `output:` is the natural thing to write, so `output_path` and
`format` are named rather than ignored.

A shape that cannot mean anything is refused outright rather than warned about:
`importers` as a mapping, `storage` or one of its roles as anything but a
mapping, an `importers` entry that is not a mapping, or a `storage` role that is
not `flights` or `raw_log`.

## Keys replaced in 0.5.0

All of these still work. Each prints one line to stderr naming its replacement,
and where a file carries both spellings the new one wins, so a config can be
migrated a key at a time.

The line also names whatever is actually beating the old key on that run, which
is not always its replacement: an environment variable or a flag overrides both.
Being told a value is "still honoured" while the run uses a different one would
send you to edit the line that was never the cause.

| Was                                       | Now                       |
| ----------------------------------------- | ------------------------- |
| `sources`                                 | `importers`               |
| `csv_path`, `CSV_PATH`                    | `storage.flights.path`    |
| `raw_log: true`                           | `storage.raw_log.enabled` |
| `raw_path`                                | `storage.raw_log.path`    |
| `emissions.provider`                      | `emissions.type`          |
| `TIM_API_KEY` as a top-level file key     | `emissions.api_key`       |
| `TRIPIT_ICAL_URL` as a top-level file key | an `importers` entry      |

The last two date from before v0.1.0 and were accepted in silence for four minor
versions. **They are all removed at 1.0.** The warning is what makes that fair
notice, and the whole compatibility layer is one block at the foot of
`config.py` so removing it is a single edit.

Environment variables are not deprecated and do not warn.
