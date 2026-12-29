# What a new version may change

From 1.0.0, contrail follows [semantic versioning](https://semver.org/). A
change that breaks something on the stable list below needs a new major version,
such as 2.0.0. A minor version (1.1.0) may add to it, and a patch version (1.0.1)
fixes bugs. Before 1.0.0, any minor version could break any of it.

Pin an exact version anyway. A minor release can still change a figure or the
look of Passport, and you should be the one who decides when that happens.

## Stable for all of 1.x

### The flight log

- **Every column keeps its name and meaning.** They are listed under
  [CSV columns](../README.md#csv-columns) in the README. Removing or renaming one,
  or changing what it means, is a breaking change.
- **The columns keep their order relative to each other, but a minor version may
  add one anywhere among them.** Find a column by its header name, never by its
  position. `emissions_kg_actual` stays the figure to sum.
- **An existing value keeps its meaning**, such as `cancelled` in `status` or
  `exact` in `emissions_source`. A minor version may add a new value, so treat
  one you do not know as unknown rather than as an error.
- **The way a value is written may change in a minor version**, such as `126`
  instead of `126.0`, as long as it means the same. Compare numbers and times by
  what they mean, not as text.
- **The existing `source` values do not change**: `tripit_ical`, `flighty_csv` and
  `openflights_csv`. A minor version that adds an importer adds a value.
- **`source_id` keeps matching the flight it was written for.** It is the
  source's own id where there is one: the event UID from an iCal feed, or
  Flighty's flight id. Otherwise contrail makes one up. If a fix has to change
  how those are made, contrail finds the old ones in the log and updates them,
  except where it cannot tell two flights apart.
- **Columns you add yourself are kept**, except in a log from before 0.1.0.
- **1.x reads a log written by any earlier version**, including
  [one from before 0.1.0](storage.md#older-files). An older version reading a log
  that a newer one wrote is not promised.

### Settings

- **The environment variables** listed in
  [config.md](config.md#resolution-order), and the order in which flags,
  variables, the file and the defaults win.
- **The config file keys** in [config.md](config.md#the-shape), including the
  `type` names. The exceptions are the old keys under
  [Keys replaced in 0.5.0](config.md#keys-replaced-in-050), which 1.0 removes.
- **The default file names**: `flight_emissions.csv`, the raw log beside it
  ending `.raw.jsonl`, `passport.html` for the single file and `passport/` for
  the site.

### Commands

- **The commands and flags** shown by `contrail --help` and by each command's
  own `--help`. `contrail sources`, the hidden old name for `contrail importers`,
  is not covered.
- **The exit codes:**

| Code | Meaning                                                                                  |
| ---- | ---------------------------------------------------------------------------------------- |
| 0    | It worked                                                                                |
| 1    | It failed. What it printed says why                                                      |
| 2    | The command line was wrong, such as an unknown flag                                      |
| 3    | `sync --passport` saved the log but could not build the page                             |
| 4    | `check` got an answer from the API, but not the one expected. That is contrail's problem |

### Installing

The package name `contrails`, the command name `contrail` and the
`contrails[yaml]` extra.

## Not stable

Any release may change these.

- **The emissions figures.** They are Google's, and they change when Google
  updates its model or what it counts. That is not a breaking change in contrail,
  because the column still means "Google's figure for this cabin", and
  `model_version` says which model gave it. It would be a breaking change if
  contrail itself chose to store a different one of Google's figures there.
- **Passport's look, its HTML and the files inside the site folder.**
- **The wording of anything printed to the terminal.** Use the exit code in a
  script, not the text.
- **The Python modules.** contrail is a command, not a library. Importing from
  it may break in any release.
- **What the raw log holds.** It is still one JSON object per line, only ever
  added to, but the response in each line is whatever Google sent.

## Python versions

contrail supports a small set of recent Python versions, not every one that is
still maintained. A minor version may drop one at any time, before it reaches its
end of life and without a warning release first, for example to use a feature
that only newer versions have. This is not a breaking change. A patch version
never drops one.

`pip` does not install a release that your Python is too old for. It picks the
newest one that still supports it, or stops with an error if you pinned a newer
one. Older releases stay available, but fixes go only into the newest.

## How something stable is removed

1. A minor version prints a warning on stderr that names the old thing and what
   to use instead. Both work.
2. The next major version removes it.

So there is always at least one release where the old way still works and tells
you to move.

## What contrail cannot promise

contrail depends on TripIt, Flighty, OpenFlights and Google. If one of them
changes its format or closes its service, a source or a figure may stop working,
whatever the version number says. A security problem may also need a breaking fix
sooner than these steps allow. The release notes will say so.

## For contributors

A pull request that breaks something on the stable list needs `!` in its title
and a `BREAKING CHANGE:` footer. If you are not sure whether a change counts,
say so in the pull request.

This page is about people's logs, settings and scripts. What a change obliges in
the GitHub Actions template is a separate question, answered in
[contrail-gh.md](contrail-gh.md). The template's checks import a few names from
contrail, such as `CSV_FIELDS` and the registries, so moving one of those needs
a matching change there even though it is not a breaking change here.
