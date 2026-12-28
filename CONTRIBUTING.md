# Contributing

Bug reports, feature requests and pull requests are all welcome.

- **Something's wrong?**
  [Open a bug report](https://github.com/atdr/contrail/issues/new?template=bug_report.yml).
- **Missing a capability?**
  [Open a feature request](https://github.com/atdr/contrail/issues/new?template=feature_request.yml).
- **Sending code?** Read on.

Everyone taking part is expected to follow the
[Code of Conduct](CODE_OF_CONDUCT.md). Security issues go through the
[security policy](SECURITY.md), not a public issue.

## Development setup

```bash
git clone https://github.com/atdr/contrail.git && cd contrail
python3.12 -m venv venv && ./venv/bin/pip install -e ".[dev]"
./venv/bin/pytest -q
./venv/bin/ruff check . && ./venv/bin/ruff format .
```

### Browser tests

`tests_browser/` opens a rendered Passport in Chromium. It is outside the
default test path, so the commands above never need a browser:

```bash
./venv/bin/pip install -e ".[dev,browser]"
./venv/bin/python -m playwright install chromium
./venv/bin/pytest tests_browser
```

Where Playwright ships no Chromium build for the OS (macOS 13, for one), use
an installed Chrome instead:

```bash
./venv/bin/pytest tests_browser --browser-channel chrome
```

Every test opens the standalone page. A test marked `both_formats` runs again
against a site folder served from a loopback `http.server`, since a site cannot
fetch its data from a `file:` URL. Mark a test that way when it covers loading,
the policy, or layout, where the two formats could differ; the rest of the page
is the same script either way, and running everything twice would add a minute
for nothing.

### Comparing two Passports

To review a Passport change against a real log, build the page at two commits
and compare them:

```bash
./venv/bin/python scripts/compare_passports.py main HEAD --csv-path LOG.csv
```

It takes any commit, branch or tag in your clone, and needs no checkout. It
reads the figures in every reporting period, under every measure and breakdown,
and lists the ones that differ in `differences.txt`. It also prints both pages,
takes screenshots, and opens the two pages and their A4 printouts (`--no-open`
skips that). Faults, such as script errors and sideways scrolling, are listed in
`faults.txt`.

The results hold the flight history in the log. They go to a temporary folder,
never into this repo, and the terminal shows only counts. Keep figures from a
real log out of anything you post.

## Conventions

Commit style, the PR/issue workflow, architecture, and the gotchas most likely
to bite are all in [`AGENTS.md`](AGENTS.md) — read that before sending a PR,
rather than this file duplicating it.
