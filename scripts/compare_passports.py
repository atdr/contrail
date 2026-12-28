#!/usr/bin/env python3
"""Build the Passport at two commits from one log, and report what differs.

For reviewing a Passport change against a real log, which the browser suite's
small synthetic one cannot stand in for:

    ./venv/bin/python scripts/compare_passports.py main HEAD --csv-path LOG.csv

It writes both pages, their printouts, phone and desktop screenshots,
``differences.txt`` and ``faults.txt`` to a new temporary folder, then opens
the pages and the printouts. For each page it also reports script errors, network requests,
sideways scrolling, and whether printing leaves the screen as it was.

The figures are read in every reporting period, under every combination of
measure and breakdown. A difference is not a fault: a commit that means to
change the page will have some, and a chart redrawn as HTML reads differently
throughout. Not compared: the shape of the map, the full ranking dialogs, and
the flight panel. Look at those yourself.

Everything it writes holds the flight history in the log, so it refuses to
write inside this repo, which is public, and the terminal gets counts only.

Needs the ``browser`` extra and an installed Chrome, or ``--channel chromium``
for the browser Playwright installs. Exits 1 when the newer page has a fault.
"""

from __future__ import annotations

import argparse
import io
import itertools
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from importlib.util import find_spec
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

DESKTOP = {"width": 1440, "height": 900}
PHONE = {"width": 390, "height": 844}
WIDTHS = (320, 390, 768, 1440)
PAPER = ("A4", "Letter")
EXAMPLES = 3

# Schemes a standalone page may load from; anything else is a request it
# should not make.
LOCAL_SCHEMES = ("file:", "data:", "blob:", "about:")

# {control: [value, ...]}, in page order. The page builds one button per
# reporting period under the control `year`.
CONTROLS = """() => {
  const controls = {};
  for (const { dataset } of document.querySelectorAll("button[data-control]"))
    (controls[dataset.control] ??= []).push(dataset.value);
  return controls;
}"""

# Set the controls given, then read every visible element that has an id and
# holds no other. A canvas has no text, so read what Chart.js was given.
READ = """(settings) => {
  for (const [control, value] of settings)
    document.querySelector(
      `button[data-control="${control}"][data-value="${value}"]`).click();
  const tidy = (text) => (text ?? "").replace(/\\s+/g, " ").trim();
  const round = (value) => typeof value === "number" ? +value.toPrecision(9) : value;
  const read = {};
  for (const element of document.querySelectorAll("body [id]:not(script, #generated)")) {
    if (element.querySelector("[id]") || !element.checkVisibility()) continue;
    const chart = element.matches("canvas") && Chart.getChart(element);
    read[element.id] = chart
      ? JSON.stringify([chart.data.labels,
          chart.data.datasets.map((set) => [set.label, set.data.map(round)])])
      : [element, ...element.querySelectorAll("[aria-label]")]
          .map((part) => tidy(part.getAttribute("aria-label")))
          .concat(tidy(element.textContent)).filter(Boolean).join(" | ");
  }
  return read;
}"""

# A page object in a PDF, and not the /Pages tree that holds them.
PDF_PAGE = re.compile(rb"/Type\s*/Page\b")

# What the page has drawn. Not a screenshot: two of those, taken with nothing
# in between, can differ by a few pixels along the edges of the map.
DRAWN = """() => [
  document.documentElement.scrollWidth, document.documentElement.scrollHeight,
  ...[...document.querySelectorAll("canvas")].map((canvas) => canvas.toDataURL()),
  document.getElementById("route-map")?.outerHTML,
  ...[...document.querySelectorAll("main *:not(svg *)")].map((element) => {
    const { color, backgroundColor, visibility } = getComputedStyle(element);
    const { x, y, width, height } = element.getBoundingClientRect();
    const own = [...element.childNodes].filter((node) => node.nodeType === Node.TEXT_NODE);
    return [own.map((node) => node.data).join(""), color, backgroundColor, visibility,
      ...[x + scrollX, y + scrollY, width, height].map(Math.round)].join("|");
  }),
]"""

READY = "() => Boolean(document.getElementById('hero-value')?.textContent.trim())"

SIDEWAYS = "() => document.documentElement.scrollWidth - document.documentElement.clientWidth"


def git(*args: str) -> bytes:
    return subprocess.run(["git", "-C", str(ROOT), *args], check=True, capture_output=True).stdout


def resolve(ref: str) -> str:
    """The full SHA of a commit, branch or tag."""
    try:
        sha = git("rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}")
    except subprocess.CalledProcessError:
        raise SystemExit(f"error: {ref!r} is not a commit in this clone; fetch it first") from None
    return sha.decode().strip()


def build(sha: str, title: str, csv_path: Path, output: Path) -> None:
    """Write the Passport as the code at `sha` does, without a checkout.

    It runs from an empty folder, so no config file is picked up, and with this
    venv's dependencies whatever the commit asked for."""
    with tempfile.TemporaryDirectory() as folder:
        with tarfile.open(fileobj=io.BytesIO(git("archive", sha, "src"))) as archive:
            archive.extractall(folder, filter="data")
        run = "import sys; from contrail.cli import main; sys.exit(main())"
        command = [sys.executable, "-c", run]
        command += ["passport", "--csv-path", str(csv_path), "--output", str(output)]
        # The format is pinned, or a caller who publishes a site gets no page.
        env = {
            **os.environ,
            "PYTHONPATH": str(Path(folder, "src")),
            "PASSPORT_FORMAT": "standalone",
        }
        done = subprocess.run(command, cwd=folder, env=env, capture_output=True, text=True)
    if done.returncode or not output.is_file():
        # Not printed: like a fault in the page, it can quote a flight.
        reason = output.with_suffix(".build.txt")
        reason.write_text(done.stderr, encoding="utf-8")
        raise SystemExit(f"error: could not build the Passport at {sha}; see {reason}")
    # Named in the tab and on the printout, so the two cannot be mixed up.
    page = output.read_text(encoding="utf-8")
    output.write_text(page.replace("<title>", f"<title>{title}: ", 1), encoding="utf-8")


def states(old: dict[str, list[str]], new: dict[str, list[str]]) -> list[list[tuple[str, str]]]:
    """Every combination of the control values both pages have.

    Controls offering the same values, such as the measure on each card, move
    together: a card answers only to its own, so nothing is missed."""
    groups: dict[tuple[str, ...], list[str]] = {}
    for control, values in old.items():
        if shared := tuple(value for value in values if value in new.get(control, ())):
            groups.setdefault(shared, []).append(control)
    choices = [
        [[(control, value) for control in controls] for value in values]
        for values, controls in groups.items()
    ]
    return [list(itertools.chain(*choice)) for choice in itertools.product(*choices)]


def compare(browser, folder: Path) -> tuple[str, dict[str, list[str]]]:
    """Write each element that reads differently. Return a one-line count, and
    each page's faults: a view other than the first can have its own."""
    faults: dict[str, list[str]] = {"old": [], "new": []}
    context = browser.new_context(viewport=DESKTOP, reduced_motion="reduce")
    old, new = (open_page(context, folder / f"{name}.html", faults[name]) for name in faults)
    if not (old and new):
        summary = "not compared, because a page did not draw"
        (folder / "differences.txt").write_text(f"{summary}\n", encoding="utf-8")
        return summary, faults
    found: dict[str, list[str]] = {}
    combinations = states(old.evaluate(CONTROLS), new.evaluate(CONTROLS))
    readings = 0
    for settings in combinations:
        before, after = old.evaluate(READ, settings), new.evaluate(READ, settings)
        for key in {**before, **after}:
            readings += 1
            if before.get(key) != after.get(key):
                where = ", ".join(f"{control}={value}" for control, value in settings)
                found.setdefault(key, []).append(
                    f"  [{where}]\n    old: {before.get(key, '(not shown)')}\n"
                    f"    new: {after.get(key, '(not shown)')}\n"
                )
    lines = []
    for key, differences in found.items():
        lines.append(f"#{key}: differs in {len(differences)} of {len(combinations)} views\n")
        lines += differences[:EXAMPLES]
    (folder / "differences.txt").write_text(
        "\n".join(lines) or "No differences.\n", encoding="utf-8"
    )
    names = f": {', '.join(f'#{key}' for key in found)}" if found else ""
    summary = (
        f"{readings} readings in {len(combinations)} views, "
        f"{sum(map(len, found.values()))} differ{names}"
    )
    return summary, faults


def with_browser(channel: str, job, *args):
    """Run `job` in a browser of its own: Playwright's sync API belongs to one
    thread, so two jobs at once cannot share one."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=channel)
        try:
            return job(browser, *args)
        finally:
            browser.close()


def settles(page, check, tries: int = 10) -> bool:
    """Whether `check` comes true within about two seconds. The charts redraw
    a moment after the window changes size, so the first look can be too soon."""
    for _ in range(tries):
        if check():
            return True
        page.wait_for_timeout(200)
    return False


def inspect(browser, name: str, folder: Path) -> list[str]:
    """Print and photograph one page, and return what is wrong with it."""
    faults: list[str] = []
    pages = []
    for scheme in ("light", "dark"):
        context = browser.new_context(
            viewport=DESKTOP, color_scheme=scheme, reduced_motion="reduce"
        )
        page = open_page(context, folder / f"{name}.html", faults)
        if not page:
            return list(dict.fromkeys(faults))
        page.screenshot(full_page=True, path=folder / f"{name}-{scheme}.png")
        before = page.evaluate(DRAWN)
        for paper in PAPER:
            pdf = page.pdf(format=paper, path=folder / f"{name}-{scheme}-{paper}.pdf")
            pages.append(f"{scheme} {paper} {len(PDF_PAGE.findall(pdf))}")
        if not settles(page, lambda page=page, before=before: page.evaluate(DRAWN) == before):
            faults.append(f"{scheme}: the screen is not the same after printing")
        if scheme == "light":
            for width in WIDTHS:
                page.set_viewport_size({"width": width, "height": 900})
                if not settles(page, lambda page=page: page.evaluate(SIDEWAYS) <= 0):
                    extra = page.evaluate(SIDEWAYS)
                    faults.append(f"scrolls {extra}px sideways at {width}px wide")
        context.close()
    context = browser.new_context(
        viewport=PHONE, device_scale_factor=2, is_mobile=True, has_touch=True
    )
    if page := open_page(context, folder / f"{name}.html", faults):
        page.screenshot(full_page=True, path=folder / f"{name}-phone.png")
    context.close()
    print(f"{name}: printed pages: {', '.join(pages)}")
    return list(dict.fromkeys(faults))


def open_page(context, path: Path, faults: list[str]):
    """Open a page with the network cut off, noting errors and requests.

    Returns None, and notes that too, for a page that never draws."""
    page = context.new_page()
    page.route("http*://**", lambda route: route.abort())
    page.on("pageerror", lambda error: faults.append(f"page error: {error}"))
    page.on(
        "console",
        lambda message: message.type == "error" and faults.append(f"console: {message.text}"),
    )
    page.on(
        "request",
        lambda request: (
            request.url.startswith(LOCAL_SCHEMES) or faults.append(f"request: {request.url}")
        ),
    )
    page.goto(path.as_uri(), wait_until="networkidle")
    if settles(page, lambda: page.evaluate(READY)):
        return page
    faults.append("the page did not draw")
    return None


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("old", help="commit, branch or tag to compare from")
    parser.add_argument("new", help="commit, branch or tag to compare to")
    parser.add_argument("--csv-path", required=True, type=Path, help="the log to build from")
    parser.add_argument(
        "--output-dir", type=Path, help="empty folder to write to (default: a new temporary one)"
    )
    parser.add_argument("--channel", default="chrome", help="browser to use (default: chrome)")
    parser.add_argument("--no-open", action="store_true", help="do not open the results")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if not find_spec("playwright"):
        raise SystemExit("error: needs the browser extra: pip install -e '.[browser]'")
    if not args.csv_path.is_file():
        raise SystemExit(f"error: no log at {args.csv_path}")
    # The temporary folder too: TMPDIR can point anywhere.
    folder = (args.output_dir or Path(tempfile.gettempdir())).resolve()
    if folder.is_relative_to(ROOT):
        raise SystemExit(f"error: {folder} is inside this public repo; choose another --output-dir")
    # An old result left in place could be opened as if it were this run's.
    if args.output_dir and folder.exists() and (not folder.is_dir() or any(folder.iterdir())):
        raise SystemExit(f"error: {folder} is not an empty folder; choose another --output-dir")
    commits = {"old": resolve(args.old), "new": resolve(args.new)}
    if args.output_dir:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    else:
        folder = Path(tempfile.mkdtemp(prefix="passports-", dir=folder))

    for name, sha in commits.items():
        title = f"{name.upper()} {sha[:7]}"
        build(sha, title, args.csv_path.resolve(), folder / f"{name}.html")
        print(f"{name}: {sha}")

    # Two at a time, not three: this runs on the machine someone is working on.
    with ThreadPoolExecutor(max_workers=2) as pool:
        inspections = {
            name: pool.submit(with_browser, args.channel, inspect, name, folder) for name in commits
        }
        figures = pool.submit(with_browser, args.channel, compare, folder)
        faults = {name: inspection.result() for name, inspection in inspections.items()}
        summary, more = figures.result()
    faults = {name: list(dict.fromkeys(faults[name] + more[name])) for name in commits}
    print(f"figures: {summary}")

    # An error or a URL can quote a flight, so the words go to a file.
    lines = [f"{name}: {fault}\n" for name, found in faults.items() for fault in found]
    (folder / "faults.txt").write_text("".join(lines) or "No faults.\n", encoding="utf-8")
    for name, found in faults.items():
        print(f"{name}: {f'{len(found)} fault(s), see faults.txt' if found else 'no faults'}")
    print(f"results: {folder} (holds your flight history: keep it private)")
    if not args.no_open:
        for result in ("old.html", "new.html", "old-light-A4.pdf", "new-light-A4.pdf"):
            if (folder / result).is_file():
                webbrowser.open((folder / result).as_uri())
    return 1 if faults["new"] else 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
