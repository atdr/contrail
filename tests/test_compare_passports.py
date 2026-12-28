"""The Passport comparison command, without a browser.

What the page does in Chrome is not proved here: the browser is a stand-in that
answers the script's questions. What is proved is what the script makes of the
answers, and that it keeps a real log out of this repo and the terminal.
"""

import csv
import re
import sys
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock

import pytest

from contrail.storage.local_csv import CSV_FIELDS

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "compare_passports.py"
SPEC = spec_from_file_location("compare_passports", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
script = module_from_spec(SPEC)
SPEC.loader.exec_module(script)

TWO_PAGE_PDF = b"<</Type /Pages /Count 2>> <</Type /Page>> <</Type /Page>>"


class FakePage:
    """A page that answers each script by name, and records what was done to it."""

    def __init__(self, answers=None):
        self.answers = {
            script.READY: True,
            script.DRAWN: ["same"],
            script.SIDEWAYS: 0,
            **(answers or {}),
        }
        self.handlers = {}
        self.routes = []
        self.waits = 0

    def evaluate(self, source, argument=None):
        answer = self.answers[source]
        return answer(argument) if callable(answer) else answer

    def on(self, event, handler):
        self.handlers.setdefault(event, []).append(handler)

    def emit(self, event, value):
        for handler in self.handlers[event]:
            handler(value)

    def route(self, pattern, handler):
        self.routes.append((pattern, handler))

    def goto(self, url, wait_until):
        self.url = url

    def screenshot(self, full_page, path):
        path.write_bytes(b"png")

    def pdf(self, format, path):
        path.write_bytes(TWO_PAGE_PDF)
        return TWO_PAGE_PDF

    def set_viewport_size(self, size):
        self.width = size["width"]

    def wait_for_timeout(self, milliseconds):
        self.waits += 1


def browser_with(*pages):
    """A browser whose contexts hand out `pages` in order."""
    remaining = iter(pages)
    context = MagicMock()
    context.new_page.side_effect = lambda: next(remaining)
    return MagicMock(**{"new_context.return_value": context})


@pytest.fixture
def log(tmp_path):
    path = tmp_path / "log.csv"
    row = dict.fromkeys(CSV_FIELDS, "")
    row.update(
        source="tripit_ical",
        source_id="one",
        flight_date="2025-05-10",
        carrier_code="BA",
        flight_number="1",
        origin="LHR",
        destination="JFK",
        emissions_source="exact",
        emissions_kg_actual="1500",
    )
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, CSV_FIELDS)
        writer.writeheader()
        writer.writerow(row)
    return path


# -- building -----------------------------------------------------------------


def test_a_ref_resolves_to_a_full_sha():
    assert re.fullmatch(r"[0-9a-f]{40}", script.resolve("HEAD"))


@pytest.mark.parametrize("ref", ["no-such-ref", "--all"])
def test_an_unknown_ref_is_explained(ref):
    """`--all` is a git option, and must be read as a name all the same."""
    with pytest.raises(SystemExit, match="is not a commit in this clone"):
        script.resolve(ref)


def test_build_runs_the_code_at_the_commit_and_names_the_page(tmp_path, log, monkeypatch):
    """The commit's own code is run, not the copy this venv has installed, and
    a caller who publishes a site still gets a standalone page."""
    ran = {}
    real = script.subprocess.run

    def run(command, **options):
        if command[0] == sys.executable:
            source = Path(options["env"]["PYTHONPATH"])
            ran["source"] = source
            ran["has_code"] = (source / "contrail" / "cli.py").is_file()
        return real(command, **options)

    monkeypatch.setattr(script.subprocess, "run", run)
    monkeypatch.setenv("PASSPORT_FORMAT", "site")
    output = tmp_path / "old.html"
    script.build(script.resolve("HEAD"), "OLD abc1234", log, output)

    page = output.read_text(encoding="utf-8")
    assert "<title>OLD abc1234: Contrail Passport</title>" in page
    assert '"LHR"' in page
    assert ran["has_code"] and not ran["source"].is_relative_to(script.ROOT)
    assert not ran["source"].exists(), "the extracted code is cleaned up"


def test_a_build_that_fails_says_where_its_message_is(tmp_path):
    """The message itself can quote a flight, so it is not printed."""
    with pytest.raises(SystemExit, match="could not build the Passport at") as stopped:
        script.build(script.resolve("HEAD"), "OLD", tmp_path / "missing.csv", tmp_path / "old.html")
    reason = tmp_path / "old.build.txt"
    assert str(stopped.value).endswith(f"see {reason}")
    assert reason.read_text(encoding="utf-8").strip()


# -- comparing ----------------------------------------------------------------


def test_controls_with_the_same_values_move_together():
    """Only values both pages have, and controls both pages have, are used."""
    old = {
        "metric": ["total", "distance"],
        "networkMetric": ["total", "distance"],
        "year": ["all", "2025", "2024"],
        "gone": ["x"],
    }
    new = {**old, "year": ["all", "2025"], "gone": [], "added": ["y"]}

    combinations = script.states(old, new)

    assert len(combinations) == 4
    assert [("metric", "distance"), ("networkMetric", "distance"), ("year", "2025")] in combinations


def comparison(tmp_path, old, new):
    controls = {"year": ["2023", "2024", "2025", "2026"]}
    pages = [FakePage({script.CONTROLS: controls, script.READ: read}) for read in (old, new)]
    summary, faults = script.compare(browser_with(*pages), tmp_path)
    assert faults == {"old": [], "new": []}
    return summary, (tmp_path / "differences.txt").read_text(encoding="utf-8")


def test_two_pages_that_read_the_same_have_no_differences(tmp_path):
    read = {"flight-count": "3"}
    summary, report = comparison(tmp_path, read, read)
    assert summary == "4 readings in 4 views, 0 differ"
    assert report == "No differences.\n"


def test_differences_are_written_down_and_only_counted_on_the_terminal(tmp_path):
    summary, report = comparison(
        tmp_path,
        {"flight-count": "3", "lost": "SECRET"},
        lambda settings: {"flight-count": "4" if settings == [("year", "2025")] else "3"},
    )
    assert summary == "8 readings in 4 views, 5 differ: #lost, #flight-count"
    assert "#flight-count: differs in 1 of 4 views" in report
    assert "[year=2025]\n    old: 3\n    new: 4" in report
    assert report.count("old: SECRET\n    new: (not shown)") == script.EXAMPLES


def test_an_error_in_a_view_other_than_the_first_is_a_fault(tmp_path):
    new = FakePage({script.CONTROLS: {"year": ["all", "2025"]}})

    def read(settings):
        if settings == [("year", "2025")]:
            new.emit("pageerror", "boom")
        return {}

    new.answers[script.READ] = read
    old = FakePage({script.CONTROLS: {"year": ["all", "2025"]}, script.READ: {}})
    _, faults = script.compare(browser_with(old, new), tmp_path)
    assert faults == {"old": [], "new": ["page error: boom"]}


def test_a_page_that_never_draws_is_a_fault_and_not_a_crash(tmp_path):
    broken = [FakePage({script.READY: False}) for _ in range(2)]
    assert script.inspect(browser_with(broken[0]), "new", tmp_path) == ["the page did not draw"]
    summary, faults = script.compare(browser_with(FakePage(), broken[1]), tmp_path)
    assert summary == "not compared, because a page did not draw"
    assert faults == {"old": [], "new": ["the page did not draw"]}
    assert "not compared" in (tmp_path / "differences.txt").read_text(encoding="utf-8")


def test_a_phone_page_that_never_draws_is_a_fault(tmp_path):
    pages = [FakePage(), FakePage(), FakePage({script.READY: False})]
    assert script.inspect(browser_with(*pages), "new", tmp_path) == ["the page did not draw"]


# -- inspecting ---------------------------------------------------------------


def test_a_sound_page_has_no_faults(tmp_path, capsys):
    faults = script.inspect(browser_with(FakePage(), FakePage(), FakePage()), "new", tmp_path)
    assert faults == []
    assert "new: printed pages: light A4 2, light Letter 2, dark A4 2" in capsys.readouterr().out
    assert (tmp_path / "new-phone.png").is_file()
    assert (tmp_path / "new-dark-Letter.pdf").is_file()


def test_a_page_that_overflows_or_does_not_recover_from_printing_is_reported(tmp_path):
    draws = iter(range(100))
    light = FakePage({script.DRAWN: lambda _: next(draws)})
    light.answers[script.SIDEWAYS] = lambda _: 12 if light.width == 320 else 0
    faults = script.inspect(browser_with(light, FakePage(), FakePage()), "new", tmp_path)
    assert faults == [
        "light: the screen is not the same after printing",
        "scrolls 12px sideways at 320px wide",
    ]


def test_a_page_is_given_time_to_settle():
    page = FakePage()
    answers = iter([False, False, True])
    assert script.settles(page, lambda: next(answers))
    assert page.waits == 2


def test_opening_a_page_blocks_the_network_and_notes_what_goes_wrong(tmp_path):
    faults = []
    page = script.open_page(browser_with(FakePage()).new_context(), tmp_path / "new.html", faults)
    page.emit("pageerror", "boom")
    page.emit("console", SimpleNamespace(type="error", text="refused"))
    page.emit("console", SimpleNamespace(type="info", text="fine"))
    page.emit("request", SimpleNamespace(url=page.url))
    page.emit("request", SimpleNamespace(url="https://example.com/x"))
    assert faults == [
        "page error: boom",
        "console: refused",
        "request: https://example.com/x",
    ]
    ((pattern, handler),) = page.routes
    route = MagicMock()
    handler(route)
    assert pattern == "http*://**"
    route.abort.assert_called_once_with()


def test_each_job_gets_a_browser_of_its_own_and_closes_it(monkeypatch):
    playwright = MagicMock()
    browser = playwright.chromium.launch.return_value
    api = ModuleType("playwright.sync_api")
    api.sync_playwright = MagicMock()
    api.sync_playwright.return_value.__enter__.return_value = playwright
    monkeypatch.setitem(sys.modules, "playwright", ModuleType("playwright"))
    monkeypatch.setitem(sys.modules, "playwright.sync_api", api)

    assert script.with_browser("chrome", lambda given, name: (given, name), "new") == (
        browser,
        "new",
    )
    playwright.chromium.launch.assert_called_once_with(channel="chrome")
    browser.close.assert_called_once_with()


# -- the command --------------------------------------------------------------


@pytest.fixture
def run(monkeypatch, log):
    """Run the command with building, the browser and opening replaced."""
    monkeypatch.setattr(script, "find_spec", lambda name: object())
    monkeypatch.setattr(
        script, "build", lambda sha, title, csv_path, output: output.write_text(title)
    )
    opened = []
    monkeypatch.setattr(script.webbrowser, "open", opened.append)

    def run_(*args, faults=(), csv_path=log):
        def with_browser(channel, job, *rest):
            if job is script.compare:
                return "10 readings in 2 views, 0 differ", {"old": [], "new": list(faults)}
            if not (faults and rest[0] == "new"):
                (rest[1] / f"{rest[0]}-light-A4.pdf").write_bytes(TWO_PAGE_PDF)
            return list(faults) if rest[0] == "new" else []

        monkeypatch.setattr(script, "with_browser", with_browser)
        command = ["compare_passports.py", "HEAD", "HEAD", "--csv-path", str(csv_path), *args]
        monkeypatch.setattr(sys, "argv", command)
        return script.main(), opened

    return run_


def test_results_go_to_a_new_temporary_folder_and_are_opened(run, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(script.tempfile, "tempdir", str(tmp_path))
    status, opened = run()
    out = capsys.readouterr().out
    assert status == 0
    (folder,) = tmp_path.glob("passports-*")
    assert str(folder.resolve()) in out and "keep it private" in out
    assert "new: no faults" in out
    assert [url.rsplit("/", 1)[1] for url in opened] == [
        "old.html",
        "new.html",
        "old-light-A4.pdf",
        "new-light-A4.pdf",
    ]


def test_a_fault_in_the_newer_page_fails_the_command(run, tmp_path, capsys):
    """Its words go to a file: an error can quote a flight."""
    status, opened = run(
        "--no-open", "--output-dir", str(tmp_path / "a" / "b"), faults=["page error: SECRET"]
    )
    out = capsys.readouterr().out
    assert status == 1
    assert "new: 1 fault(s), see faults.txt" in out and "SECRET" not in out
    assert (tmp_path / "a" / "b" / "faults.txt").read_text() == "new: page error: SECRET\n"
    assert (tmp_path / "a" / "b" / "new.html").read_text().startswith("NEW ")
    assert opened == []


def test_a_page_with_no_printout_still_opens_the_rest(run, tmp_path):
    _, opened = run("--output-dir", str(tmp_path / "out"), faults=["the page did not draw"])
    assert [url.rsplit("/", 1)[1] for url in opened] == ["old.html", "new.html", "old-light-A4.pdf"]


def test_it_refuses_to_write_a_real_log_into_this_repo(run, monkeypatch):
    """Whether asked to, or because the temporary folder is in here."""
    folder = script.ROOT / "passport-comparison"
    with pytest.raises(SystemExit, match="inside this public repo"):
        run("--output-dir", str(folder))
    monkeypatch.setattr(script.tempfile, "tempdir", str(script.ROOT))
    with pytest.raises(SystemExit, match="inside this public repo"):
        run()
    assert not folder.exists() and not list(script.ROOT.glob("passports-*"))


def test_it_writes_only_to_an_empty_folder_and_keeps_a_new_one_private(run, tmp_path):
    """A printout left from another run could be opened as if it were this one's."""
    folder = tmp_path / "out"
    run("--output-dir", str(folder))
    if sys.platform != "win32":
        assert folder.stat().st_mode & 0o077 == 0
    with pytest.raises(SystemExit, match="is not an empty folder"):
        run("--output-dir", str(folder))


def test_a_missing_log_or_browser_extra_is_explained(run, tmp_path, monkeypatch):
    with pytest.raises(SystemExit, match="no log at"):
        run(csv_path=tmp_path / "missing.csv")
    monkeypatch.setattr(script, "find_spec", lambda name: None)
    with pytest.raises(SystemExit, match="needs the browser extra"):
        run()
