# Keeping contrail-gh in step

[atdr/contrail-gh](https://github.com/atdr/contrail-gh) is a public **template
repository** holding no logic: a workflow, a header-only CSV, and setup docs. It
installs contrail from a pinned release tag. Users create their own private repo
from it, so the template is the thing every instance starts from.

Nothing in this repo can enforce that, because it's a separate repository. The
coupling is enforced from the other side by `check-template.yml` there, and this
page is the list of things that break it.

An instance gets a second check, `check-instance.yml`, which dry-runs the sync on
every pull request against that repo's own log. It's the first place a contrail
release meets someone's real data before it is committed to, so a change here that
breaks a real feed or export surfaces there rather than in a scheduled run. It
installs the tag `sync.yml` pins and runs `--dry-run`, so it never reaches the
emissions API — which keeps it to a few seconds and means it says nothing about
whether an instance's TIM key still works. `contrail check` is the command for
that: it prices two fixed synthetic flights and writes nothing, so a step running
it with `TIM_API_KEY` is the template's side of it.

Whether a change here breaks people's logs, settings or scripts, and so needs a
new major version, is a separate question: see [stability.md](stability.md).

## Changes here that require a change there

| Change in contrail                                               | What contrail-gh needs                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| ---------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `CSV_FIELDS` gains, loses or reorders a column                   | Regenerate `flight_emissions.csv` (header row only)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| `contrail sync` writes a new durable output file                 | Add it to `file_pattern` in `sync.yml`'s commit step                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| contrail gains an importer that reads a **file**                 | A directory for it, the env var in _both_ `sync.yml` and `check-instance.yml`, and a guard in `check-template.yml` that the public template never carries one                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| A new column or behaviour users should know about                | Update the template's README                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| contrail generates a private derived artifact                    | Treat it like the CSV: the sync commits it in an instance (add it to `sync.yml`'s `file_pattern`), and `check-template.yml` keeps it out of the public template                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| The config **file** schema changes                               | Nothing, as long as the environment variable names hold. The template ships no config file and configures contrail entirely by env, so those names are the contract                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| contrail gains or loses an importer or emissions-provider id     | Caught mechanically by the surface-diff check (`surface-check.yml`, called from both `check-template.yml` and `check-instance.yml`) — it fails the pin-bump PR until `contrail-surface.json` is regenerated. Default posture: scaffold it, don't just acknowledge it — an env var in `sync.yml` and `check-instance.yml` at minimum, plus a directory, a `.gitignore` entry, and a `check-template.yml` guard if it reads a file (`flighty_csv`/`flighty/` is the pattern). Never requires configuring or testing the new source itself, since an importer nothing in config references is never invoked (see `config.py`'s `lookup_type`) |
| contrail gains or loses a storage or raw-log id                  | Caught the same way. Wire it (an env var) if contrail exposes a way to select it, but unlike importers this doesn't need repo-tree scaffolding by default — a non-local storage or raw log doesn't write into the template. Exception: a raw log that turns out to be file-based, the way `jsonl` is, needs the same treatment as a file-reading importer                                                                                                                                                                                                                                                                                  |
| contrail gains or loses a CLI subcommand                         | Caught the same way, but with no default action — this is a judgment call every time. Read what the new command actually does (its own `--help`, the CHANGELOG entry for the release) before deciding whether instance owners should be actively shown how to use it (Passport is the worked example: built and committed by the sync, kept out of the template, documented) or whether it's internal or diagnostic tooling that needs no template reaction. Don't assume either answer just because a subcommand changed                                                                                                                  |
| `sync --passport`'s exit codes or Passport's default path change | `sync.yml`'s Sync step reads exit 3 as "log saved, page failed" and still commits; any other non-zero stops it before the commit. So every failure after the save must stay 3, or a page bug costs that run's figures. `sync.yml`'s `file_pattern` and `publish-passport.yml` both expect `passport.html`, or the `passport/` folder where an instance sets `passport.format` to `site`. Change either and update the template in the same pin bump                                                                                                                                                                                        |
| A release is cut                                                 | Dependabot opens the version-bump PR automatically — that's the trigger, not the whole story. Check whether the release also hit one of the rows above (or below) before merging it                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| `requires-python` rises above the workflow's version             | Raise `python-version` in `sync.yml`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |

The release row used to be the one release-please couldn't take off your
hands: it rewrites the version pins in this repo's own README, because
they're listed under `extra-files`, but it had no reach into another
repository, so `sync.yml` stayed a hand edit after every release. Publishing
to PyPI closes that gap indirectly — contrail-gh pins a plain version in
`requirements.txt` rather than a git tag in a shell command, so Dependabot
can see and bump it. contrail's only obligation is that the release actually
reaches PyPI, which the `publish` job in `release-please.yml` now does on
its own. Someone still has to review and merge the Dependabot PR — see
contrail-gh's own README for that side of it. The reactions this table
calls for go on the Dependabot branch, and the PR is squash merged;
[contrail-gh's AGENTS.md](https://github.com/atdr/contrail-gh/blob/main/AGENTS.md#when-contrail-changes)
is the canonical statement of why.

Two of those reactions are made for you in contrail-gh. `pin-bump.yml` there
commits the quoted `contrails==X.Y.Z` pins and the regenerated
`flight_emissions.csv` header to Dependabot's branch, so a release that changes
nothing else arrives green. It never writes `contrail-surface.json`: when the
surface changed, it comments the diff and the regenerated file instead, and the
surface check stays red until a person has made the rest of the reaction.

Dependabot closes the mechanical gap — a bump PR always opens, unprompted. It
does not close the content gap: whether that release also needs one of the other
changes in this table is a judgment call, and until the surface-diff check
existed, nothing forced anyone to make it before merging. That check narrows the
content gap without closing it — it can tell that `contrail.cli`'s subcommand set
or a registry's ids changed, which is a mechanical fact, but not that the new
thing is _sensitive_ the way Passport's private output is. It's a gate that
forces a human to look at this table, not a substitute for reading it.

The `flighty_csv` importer is the first of the file-reading kind, and it is the
reason that third row exists. An export is a manual file rather than a feed URL,
so an instance commits its exports to `flighty/` and points `FLIGHTY_CSV_PATH` at
the directory. An empty directory yields nothing rather than erroring, which is
what keeps the setting inert in the template itself.

Passport is the first private derived artifact. `contrail passport` writes a
self-contained `passport.html` with the itinerary embedded in it, so it is as
private as the CSV and handled the same way. An instance commits it: `sync.yml`
runs `contrail sync --passport`, which rebuilds it every run and replaces the
committed copy only when something besides its `generatedAt` stamp changed. That
covers a changed log, a flight departing and a contrail upgrade without a new
copy in history every day. `check-instance.yml` builds one too, so a release that
breaks Passport fails the pin-bump PR. The template itself must never hold one.
An instance can also opt in to publishing it behind Cloudflare Access with
`publish-passport.yml`, which deploys whatever `passport.html` is on `main`.

`passport.format: site` (or `PASSPORT_FORMAT=site`) writes the same page as a
folder instead, `passport/` by default: `index.html`, `data.json` holding the
itinerary, and the scripts, styles and map under `assets/`. It suits the
published copy better, since a browser caches the assets and only the data
moves day to day. The template stays on standalone by default, and an instance
switches with a repository variable, `PASSPORT_FORMAT`, never by editing its
workflows, since a template pull overwrites `.github/workflows/` wholesale. The
template's workflows read that variable, so a change to either format's output
shape touches them:

- `sync.yml` passes the variable to `contrail sync --passport`, and its
  `file_pattern` names both `passport.html` and `passport/`. A site removes
  assets a newer contrail no longer ships, and the commit step stages those
  removals with everything else. It also sets `status.showUntrackedFiles all`,
  because the commit step reads `git status`, which otherwise reports a new
  folder as one entry rather than its files.
- `publish-passport.yml` stages by the variable, not by which files exist: the
  folder whole into `_publish/site` for a site, `passport.html` as
  `_publish/site/index.html` otherwise. The page fetches `data.json` and its
  assets from its own origin, which the Worker serves, and its policy allows
  nothing else. Only the default folder name is supported.
- `check-instance.yml` builds the Passport in the variable's format.
- `check-template.yml` rejects the `passport/` folder and any `data.json`, in
  the tree and in history, as well as any HTML file. `data.json` is the whole
  itinerary and is not HTML, so a guard that matches `.html` alone would catch
  `index.html` and let the data through.

Regenerating the header, from a checkout of contrail:

```bash
./venv/bin/python -c 'from contrail.storage.local_csv import CSV_FIELDS; print(",".join(CSV_FIELDS))' \
  > ../contrail-gh/flight_emissions.csv
```

Regenerating `contrail-surface.json`, from the same checkout. contrail-gh's
`surface-check.yml` and `pin-bump.yml` compute the surface the same way, so a
change to its shape changes all three:

```bash
./venv/bin/python -c '
import json, re, subprocess
from contrail.emissions import PROVIDERS
from contrail.importers import IMPORTERS
from contrail.storage import CSV_FIELDS

def optional_import(module, name):
    # None means the pin predates this registry, not an error — see
    # surface-check.yml, which reads the result the same way.
    try:
        mod = __import__(module, fromlist=[name])
        return sorted(getattr(mod, name))
    except (ImportError, AttributeError):
        return None

help_text = subprocess.run(["./venv/bin/contrail", "--help"], capture_output=True, text=True).stdout
subcommands = sorted(re.search(r"\{([\w,-]+)\}", help_text).group(1).split(","))
print(json.dumps({
    "csv_fields": list(CSV_FIELDS),
    "importers": sorted(IMPORTERS),
    "providers": sorted(PROVIDERS),
    "storages": optional_import("contrail.storage", "STORAGES"),
    "raw_logs": optional_import("contrail.storage", "RAW_LOGS"),
    "subcommands": subcommands,
}, indent=2, sort_keys=True))
' > ../contrail-gh/contrail-surface.json
```

Both must match the **pinned** version's shape, not `main`'s. If a schema or
surface change hasn't been released yet, regenerate both in the same change that
bumps the pin — not before, or the template ships a shape no released contrail
matches.

## Why the pin is never `main`

A derived repo runs whatever version it pins. Tracking `main` would push every
commit here straight into people's private repos unannounced, including the ones
that turn out to be wrong. Bumping is still deliberate — reviewing and merging a
Dependabot pull request rather than hand-editing a tag — and the template's
README explains how to re-apply a personal pin after pulling template updates.

This also means **a schema change reaches users only when they bump.** Their CSV
may sit on an older schema for a while; contrail handles that — a column a row
doesn't have is treated as back-fill, not as a changed flight
(see [resync.md](resync.md)).

## Tagging contrail-gh by version

contrail-gh's `tag-pin.yml` tags its `main` with `vX.Y.Z` when the pin in
`requirements.txt` moves to a new version, but **only for a minor or major bump,
never a patch-only one.** It runs on two occasions:

- **A person merges the pin bump.** The push to `main` starts it, and the tag
  appears straight away.
- **Auto-merge merges the pin bump.** GitHub starts no workflows for a merge its
  own bot makes with `GITHUB_TOKEN`, so the next daily run adds the tag, or
  someone starts `tag-pin.yml` by hand. That run tags the latest commit on
  `main` with the version pinned there, so if two bumps merge before it, only
  the newer version is tagged.

That split is reliable because of how contrail is released:
`release-please-config.json` sets `bump-minor-pre-major: true` and
`bump-patch-for-minor-pre-major: false`. While contrail is pre-1.0, `feat:` and
breaking changes both bump the minor version (major stays `0` until a deliberate
1.0 cut), and `fix:`/`perf:` bump patch only. So "minor-or-major" already reliably
means "something feature-level or breaking landed," and "patch" reliably means
"pure fix" — the tag doesn't need to inspect commit messages itself, just compare
version numbers.

The tag is a convenience pointer for humans — "this template state targets
contrail vX.Y" — not a substitute for the surface-diff check above, which still
runs on every bump regardless of size: a patch-only release cannot add a
subcommand or a registry id under this scheme, but the check doesn't take that on
faith.

contrail-gh has no semver of its own; the tag borrows contrail's version purely
for traceability across two repos with no other way to correlate history.

## What must never appear in the template

Real flight data. `flight_emissions.csv` is the header row and nothing else,
`flight_emissions.raw.jsonl` must not exist there at all, and `flighty/` must
hold no CSV. All three are guarded by CI in that repo.

Passport adds a fourth sensitive artifact: `passport.html` must not exist in the
public template either. `check-template.yml` rejects any HTML file in the tree
or in history, since `--output` can give it any name. A site's `data.json` is
not HTML, which is why the site format needs that guard widened to the whole
folder (see above).

`flighty/` is the sharpest of the three: a Flighty export is someone's entire
flight history in one file, and unlike the log it is a file a user puts there by
hand, so nothing else would catch it.

## The Markdown config is duplicated, not shared

`.markdownlint-cli2.yaml` and `.mdformat.toml` exist in this repo, in the
template, and in every instance created from it. They are copies: three separate
repositories can't share a config file, and neither tool reads one from a
package. Change a rule here and the same edit has to be made in the template, or
the two repos start disagreeing about what correct Markdown is.

The template's copies ship to instances through "Use this template", so its
`README.md` names them in the recipe for pulling template updates — the workflow
that runs markdownlint and the config it reads have to arrive together.

## Three repos, briefly

- **atdr/contrail** (public) — this one. All the logic, no data, no secrets.
- **atdr/contrail-gh** (public) — the template. Scaffolding only.
- **`octocat/my-contrail`** (private) — an instance created from the template.
  Real itineraries, real secrets. Created _through_ GitHub's "Use this template"
  so that path stays exercised, rather than by copying files. Instances are
  personal: don't name a real one in public docs.
