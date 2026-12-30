"""The generated Passport, opened and used in Chromium.

The Python suite proves what goes into the page. This proves the page then
shows it: the authored script runs without error, the controls change what
they claim to, and nothing is fetched. Assertions read the DOM, and Chart.js's
own record of the data in the charts it draws, rather than pixels.
"""

from __future__ import annotations

import math
import re
from datetime import UTC, datetime, timedelta

import pytest
from conftest import CSP_REPORT, NOW, fixture_rows, row
from playwright.sync_api import Page, expect

import contrail.passport as passport
from contrail.passport import great_circle_km, render

VIEWPORTS = {
    "desktop": {"width": 1280, "height": 800},
    "mobile": {"width": 390, "height": 844},
    "narrow": {"width": 320, "height": 640},
    # The whole page at once, for a test that hovers: bringing a bar into view
    # scrolls, and a scroll hides the tooltip.
    "whole": {"width": 1280, "height": 5000},
}

# Two airports as the page names them. New York is added because the airport's
# own name leaves it out.
LHR = "LHR · London Heathrow Airport"
CDG = "CDG · Charles de Gaulle International Airport, Paris (Roissy-en-France, Val-d'Oise)"
JFK = "JFK · John F. Kennedy International Airport, New York"


def text(page: Page, selector: str) -> str:
    """Visible text with whitespace collapsed; the hero splits across lines."""
    return " ".join(page.locator(selector).inner_text().split())


def datasets(page: Page, canvas: str) -> dict[str, list[float]]:
    return dict(
        page.evaluate(
            "id => Chart.getChart(id).data.datasets.map(set => [set.label, set.data])",
            canvas,
        )
    )


def ranking_labels(page: Page, key: str) -> list[str]:
    return page.locator(f"#{key} .ranking-label").all_inner_texts()


def ranking_values(page: Page, key: str) -> list[str]:
    return page.locator(f"#{key} .ranking-value").all_inner_texts()


def ranking_text(page: Page, key: str) -> list[str]:
    """What each row of a card's ranking tells a screen reader after its value:
    its breakdown, when there is one, and the details its tooltip shows."""
    return page.locator(f"#{key} .visually-hidden").all_inner_texts()


def total(page: Page, canvas: str) -> float:
    return sum(sum(values) for values in datasets(page, canvas).values())


def sideways_scroll(page: Page) -> int:
    return page.evaluate(
        "document.documentElement.scrollWidth - document.documentElement.clientWidth"
    )


def pressed(page: Page, selector: str):
    return expect(page.locator(selector)).to_have_attribute("aria-pressed", "true")


# -- loading ------------------------------------------------------------------


@pytest.mark.both_formats
def test_the_page_loads_without_errors_or_requests(open_passport, problems):
    """`problems` fails the test on any page error, console error, or request
    that is not the file itself. Asserted here, not only at teardown, so this
    test names the guarantee."""
    page = open_passport()
    expect(page.locator("#generated")).to_contain_text("keep it private")
    assert page.evaluate("typeof d3.geoEqualEarth") == "function"
    assert problems == []


@pytest.mark.both_formats
def test_the_policy_refuses_a_script_the_page_did_not_bring(open_passport, problems):
    """The page runs under its own Content-Security-Policy, and `problems`
    reports each violation. Both halves are proved here: the bundles and
    charts ran without one, and a script added afterwards is refused."""
    page = open_passport()
    assert problems == []
    refused = page.evaluate(
        """() => new Promise((resolve) => {
          document.addEventListener("securitypolicyviolation",
            (event) => resolve(event.effectiveDirective), { once: true });
          const script = document.createElement("script");
          script.textContent = "window.injected = true";
          document.body.append(script);
        })"""
    )
    assert refused == "script-src-elem"
    assert page.evaluate("window.injected") is None
    expect(page.locator("meta[name=robots]")).to_have_attribute("content", "noindex")
    assert any(found.startswith(CSP_REPORT) for found in problems)
    problems.clear()  # the refusal this test caused, and Chrome's console line for it


@pytest.mark.parametrize("passport_format", ["site"])
def test_a_site_fetches_its_own_files_and_nothing_else(open_passport, page, site_origin):
    """The page, its data and each asset once, all from the page's own origin.
    `problems` aborts and reports anything else."""
    requests = []
    page.on("request", lambda request: requests.append(request.url))
    page = open_passport()
    fetched = sorted(url.removeprefix(f"{site_origin}/passport/").split("?")[0] for url in requests)
    assert fetched == [
        "",
        "assets/chart.umd.min.js",
        "assets/countries-110m.json",
        "assets/d3-array.min.js",
        "assets/d3-geo.min.js",
        "assets/passport.css",
        "assets/passport.js",
        "assets/topojson-client.min.js",
        "data.json",
    ]
    assert page.evaluate("typeof d3.geoEqualEarth") == "function"
    assert page.locator("#route-map .map-land").get_attribute("d")


@pytest.mark.both_formats
def test_a_route_reads_the_same_flown_either_way(open_passport):
    """Otherwise a return trip is two routes and neither shows the real total.
    The page works the route out from its two airports."""
    page = open_passport()
    page.locator("[data-ranking=routes]").click()
    labels = page.locator("#ranking-dialog-list .ranking-label").all_inner_texts()
    assert labels == ["JFK ↔ LHR", "CDG ↔ LHR"]
    details = page.locator("#ranking-dialog-list .ranking-details").first
    expect(details).to_contain_text("Flights 2,")


def test_a_site_opened_from_disk_says_it_must_be_served(browser, tmp_path):
    """fetch() refuses file: URLs, so the page explains rather than staying blank."""
    folder = render(fixture_rows(), tmp_path / "passport", NOW, mode="site")
    page = browser.new_page()
    try:
        page.goto((folder / "index.html").as_uri())
        expect(page.locator("#generated")).to_contain_text("has to be served over HTTP")
    finally:
        page.close()


@pytest.mark.both_formats
def test_the_hero_and_summary_match_the_fixture(open_passport):
    page = open_passport()

    assert text(page, "#hero-value") == "1.8 t CO₂e"
    assert text(page, "#hero-context") == (
        "Passenger emissions across 3 of 4 completed flights; 1 has no estimate"
    )
    assert text(page, "#flight-count") == "4"
    assert text(page, "#planned-total") == "900 kg CO₂e"
    assert text(page, "#airport-count") == "4"
    assert text(page, "#country-count") == "3"
    assert total(page, "pattern-chart") == 1810


# -- controls -----------------------------------------------------------------


@pytest.mark.both_formats
def test_choosing_a_year_rescopes_the_totals_and_charts(open_passport):
    page = open_passport()
    assert page.locator("#periods button").all_inner_texts() == [
        "All time",
        "Last 12 months",
        "2026",
        "2025",
    ]

    page.get_by_role("button", name="2026", exact=True).click()
    pressed(page, "#periods button:text-is('2026')")
    assert text(page, "#hero-value") == "310 kg CO₂e"
    assert text(page, "#flight-count") == "3"
    assert total(page, "pattern-chart") == 310
    assert ranking_labels(page, "routes") == ["JFK ↔ LHR", "CDG ↔ LHR"]

    page.get_by_role("button", name="2025", exact=True).click()
    assert text(page, "#hero-value") == "1.5 t CO₂e"
    assert ranking_labels(page, "routes") == ["JFK ↔ LHR"]

    page.get_by_role("button", name="All time").click()
    assert text(page, "#hero-value") == "1.8 t CO₂e"


def test_the_headline_measure_switches(open_passport):
    page = open_passport()

    page.locator("#metric-tabs [data-value=distance]").click()
    pressed(page, "#metric-tabs [data-value=distance]")
    assert re.fullmatch(r"[\d.,]+ g CO₂e / passenger-km", text(page, "#hero-value"))
    expect(page.locator("#hero-context")).to_contain_text("great-circle distance")

    page.locator("#metric-tabs [data-value=duration]").click()
    assert re.fullmatch(r"[\d.,]+ kg CO₂e / block hour", text(page, "#hero-value"))
    expect(page.locator("#hero-context")).to_contain_text("gate-to-gate")

    page.locator("#metric-tabs [data-value=total]").click()
    assert text(page, "#hero-value") == "1.8 t CO₂e"


def test_the_trend_breaks_down_by_cabin_and_reason(open_passport):
    page = open_passport()
    assert datasets(page, "trend-chart") == {"Completed": [1500, 310], "Upcoming": [0, 900]}

    page.locator("#trend-breakdown-tabs [data-value=cabin]").click()
    pressed(page, "#trend-breakdown-tabs [data-value=cabin]")
    by_cabin = datasets(page, "trend-chart")
    assert by_cabin["Business · completed"] == [1500, 0]
    assert by_cabin["Economy · upcoming"] == [0, 900]

    page.locator("#trend-breakdown-tabs [data-value=reason]").click()
    by_reason = datasets(page, "trend-chart")
    assert by_reason["Leisure · completed"] == [0, 60]
    assert by_reason["Unknown · upcoming"] == [0, 900]


def test_patterns_and_rankings_break_down_by_cabin_and_reason(open_passport):
    page = open_passport()

    page.locator("#pattern-breakdown-tabs [data-value=reason]").click()
    assert set(datasets(page, "pattern-chart")) == {"Business", "Unknown", "Leisure"}
    assert total(page, "pattern-chart") == 1810

    page.locator("#pattern-tabs [data-value=weekday]").click()
    pressed(page, "#pattern-tabs [data-value=weekday]")
    assert total(page, "pattern-chart") == 1810

    page.locator("#driver-tabs [data-value=cabin]").click()
    jfk, cdg = ranking_text(page, "routes")
    assert jfk.startswith("Economy 250 kg CO₂e, Business 1.5 t CO₂e; Flights 2, ")
    assert cdg.startswith("Economy 60 kg CO₂e; Flight 1, ")

    expect(page.locator("#cabins-legend")).to_contain_text("Business")
    expect(page.locator("#cabins-legend")).to_contain_text("82.9%")


def test_a_key_appears_only_when_a_chart_is_broken_down(open_passport):
    """Broken down, the stacks were colours with no key on the page; the
    only names were in a tooltip. Each breakdown now has an HTML key in the
    chart's stacking order, and Total, one colour, has none."""
    page = open_passport()
    keys = {
        "#trend-legend": "#trend-breakdown-tabs",
        "#pattern-legend": "#pattern-breakdown-tabs",
        "#driver-legend": "#driver-tabs",
    }
    for key in keys:
        expect(page.locator(key)).to_be_hidden()

    for key, tabs in keys.items():
        page.locator(f"{tabs} [data-value=cabin]").click()
        expect(page.locator(key)).to_be_visible()
    trend = page.locator("#trend-legend li").all_inner_texts()
    assert [entry.split()[-1] for entry in trend] == ["Economy", "Business", "Upcoming"]
    assert page.locator("#trend-legend li .category-icon").count() == 2
    assert [entry.split()[-1] for entry in page.locator("#driver-legend li").all_inner_texts()] == [
        "Economy",
        "Business",
    ]

    page.locator("#pattern-breakdown-tabs [data-value=reason]").click()
    pattern = [entry.split()[-1] for entry in page.locator("#pattern-legend li").all_inner_texts()]
    assert pattern == list(datasets(page, "pattern-chart"))
    swatch = page.locator("#pattern-legend .legend-swatch").first
    assert swatch.evaluate("el => getComputedStyle(el).backgroundColor") == "rgb(220, 128, 68)"

    for key, tabs in keys.items():
        page.locator(f"{tabs} [data-value=total]").click()
        expect(page.locator(key)).to_be_hidden()


def segment_edges(page: Page, selector: str) -> list[list[float]]:
    """The left and right edge of each segment of an HTML bar."""
    return page.locator(selector).evaluate_all(
        "els => els.map(el => el.getBoundingClientRect()).map(box => [box.left, box.right])"
    )


def test_cabins_stack_in_class_order_with_a_gap_between_them(open_passport):
    """Cabins sorted by size gave no order to read them by, and neighbouring
    blues ran together (#161). The heaviest cabin is last here, so an order by
    size would be the reverse."""
    cabins = ["Economy", "Premium Economy", "Business", "First", "Private"]
    page = open_passport(
        [
            row(
                flight_date=f"2026-03-{day:02}",
                origin="LHR",
                destination="JFK",
                cabin_class_known=cabin.lower().replace(" ", "_"),
                emissions_kg_actual=str(day * 100),
            )
            for day, cabin in enumerate(cabins, start=1)
        ]
    )
    # The space before each drawn segment of the first bar with any, in px. The
    # axis itself may sit half a pixel off the bar, so that much is ignored.
    gaps = """id => {
      const chart = Chart.getChart(id);
      const sets = chart.data.datasets;
      const index = sets[0].data.findIndex(value => value > 0);
      const bars = sets.map((set, i) => chart.getDatasetMeta(i).data[index])
        .filter((bar, i) => sets[i].data[index] > 0);
      const zero = chart.scales.y.getPixelForValue(0);
      return bars.map((bar, i) => {
        const space = Math.abs(bar.base - (i ? bars[i - 1].y : zero));
        return space <= 0.5 ? 0 : Math.round(space * 10) / 10;
      });
    }"""
    charts = ["trend-chart", "pattern-chart"]
    for canvas in charts:
        assert page.evaluate(gaps, canvas) == [0], canvas  # a total is one whole bar

    for tabs in ["trend", "pattern", "driver"]:
        page.locator(f"[data-control={tabs}Breakdown][data-value=cabin]").click()
    for canvas in charts:
        drawn = [
            name.removesuffix(" · completed")
            for name, values in datasets(page, canvas).items()
            if sum(values)
        ]
        assert drawn == cabins, canvas
        assert page.evaluate(gaps, canvas) == [0, 2, 2, 2, 2], canvas
    key = page.locator("#cabins-legend .composition-label").all_inner_texts()
    assert [" ".join(entry.split()[1:]) for entry in key] == cabins

    # A redraw measures the bars again rather than shortening them further.
    page.evaluate("() => { const c = Chart.getChart('trend-chart'); c.update(); c.update(); }")
    assert page.evaluate(gaps, "trend-chart") == [0, 2, 2, 2, 2]

    page.locator("[data-ranking=routes]").evaluate("el => el.click()")
    drawn = page.locator("#cabins-chart .composition-segment").evaluate_all(
        "els => els.map(el => el.dataset.openPanel)"
    )
    assert drawn == [f"cabin:{cabin}" for cabin in cabins]
    for bar in [
        "#cabins-chart > *",
        "#routes .ranking-segment",
        "#ranking-dialog .ranking-segment",
    ]:
        segments = segment_edges(page, bar)
        assert len(segments) == 5, bar
        for (_, right), (left, _) in zip(segments, segments[1:], strict=False):
            assert 1.5 < left - right < 2.5, bar


def test_a_tiny_stack_segment_keeps_a_pixel_and_hatched_ones_get_a_gap(open_passport):
    """The gap comes out of the later segment, which must not vanish for it:
    2 kg beside 1.5 t is narrower than the gap itself."""
    priced = dict(origin="LHR", destination="JFK")
    page = open_passport(
        [
            row(flight_date="2026-03-01", emissions_kg_actual="1500", **priced),
            row(
                flight_date="2026-03-02",
                cabin_class_known="business",
                emissions_kg_actual="2",
                **priced,
            ),
            row(flight_date="2026-09-01", emissions_kg_actual="900", **priced),
        ]
    )
    page.locator("[data-control=driverBreakdown][data-value=cabin]").click()
    for bar in ["#routes .ranking-segment", "#cabins-chart > *"]:
        (_, economy_end), (base, end) = segment_edges(page, bar)
        assert 0.9 < end - base <= 1.1 and economy_end <= base, bar
    bars = """id => {
      const chart = Chart.getChart(id);
      return chart.data.datasets.map((set, i) => [set, chart.getDatasetMeta(i).data])
        .flatMap(([set, bars]) => bars.filter((bar, i) => set.data[i] > 0))
        .map(bar => [bar.base, bar.y]);
    }"""

    # Completed below, upcoming hatched above; up the screen is a smaller y.
    (_, completed_top), (upcoming_base, _) = page.evaluate(bars, "trend-chart")
    assert 1.9 < completed_top - upcoming_base < 2.1


def hover(page: Page, canvas: str, index: int) -> None:
    """Move the mouse onto the middle of column `index` of the chart `canvas`."""
    x, y = page.evaluate(
        """([id, index]) => {
          const chart = Chart.getChart(id);
          const box = chart.canvas.getBoundingClientRect();
          return [box.left + chart.getDatasetMeta(0).data[index].x,
                  box.top + (chart.chartArea.top + chart.chartArea.bottom) / 2];
        }""",
        [canvas, index],
    )
    page.mouse.move(x, y)


def tooltip_lines(page: Page) -> list[str]:
    tip = page.locator(".chart-tooltip")
    expect(tip).to_be_visible()
    return [
        " ".join(row.split())
        for row in tip.locator(".tooltip-title, .tooltip-row, .tooltip-total").all_inner_texts()
    ]


@pytest.mark.both_formats
def test_chart_tooltips_are_one_html_element_without_zero_rows(open_passport, page):
    """Chart.js drew its own black box, unlike the map's, and in Cabin mode
    the trend listed every category twice, half of them "upcoming: 0 kg",
    each in its own unit. One HTML tooltip now serves every chart, shows
    only what is there in one unit, and totals a stack."""
    page.set_viewport_size(VIEWPORTS["desktop"])
    page = open_passport()
    assert page.evaluate(
        "Object.values(Chart.instances).every(c => c.options.plugins.tooltip.enabled === false)"
    )
    page.locator("#trend-breakdown-tabs [data-value=cabin]").click()
    page.locator("#trend-chart").scroll_into_view_if_needed()
    hover(page, "trend-chart", 1)  # 2026: 310 kg flown, 900 kg booked, all economy
    assert tooltip_lines(page) == [
        "2026",
        "Economy · upcoming 0.9 t",
        "Economy · completed 0.3 t",
        "Total 1.2 t",
    ]
    assert page.locator(".chart-tooltip").count() == 1

    # It stays on screen, and goes when the page scrolls.
    box = page.locator(".chart-tooltip").bounding_box()
    assert box["x"] >= 0 and box["x"] + box["width"] <= VIEWPORTS["desktop"]["width"]
    page.mouse.wheel(0, 200)
    expect(page.locator(".chart-tooltip")).to_be_hidden()


def test_a_ranking_tooltip_gives_the_entry_in_full(open_passport, page):
    page.set_viewport_size(VIEWPORTS["whole"])
    page = open_passport()
    page.locator("#driver-tabs [data-value=cabin]").click()
    first = page.locator("#routes .ranking-row").first  # JFK-LHR: 1.5 t business, 250 kg economy
    first.locator(".ranking-label").hover()  # the row answers, not only its bar
    assert tooltip_lines(page)[:6] == [
        "JFK ↔ LHR",
        "Economy 0.3 t",
        "Business 1.5 t",
        "Total 1.8 t",
        "Flights 2",
        "Share of CO₂e 96.7%",
    ]
    details = page.locator(".chart-tooltip .tooltip-details").inner_text()
    assert "g/km" in details and "kg/hr" in details
    # The tooltip is hidden from assistive technology, so the same details
    # are in the row's own text.
    assert "Flights 2, Share of CO₂e 96.7%" in ranking_text(page, "routes")[0]
    page.keyboard.press("Escape")
    expect(page.locator(".chart-tooltip")).to_be_hidden()

    # The keyboard gets it on focus, and it goes with the focus.
    page.locator("[data-ranking=routes]").focus()
    page.keyboard.press("Tab")
    assert tooltip_lines(page)[0] == "JFK ↔ LHR"
    page.keyboard.press("Shift+Tab")
    expect(page.locator(".chart-tooltip")).to_be_hidden()

    # A composition segment has one too.
    page.locator("#cabins-chart > *").last.hover()
    assert tooltip_lines(page) == ["Business", "CO₂e 1.5 t", "Share 82.9%"]

    # The chart tooltip and the map's are one style.
    style = """el => {
      const s = getComputedStyle(el);
      return [s.backgroundColor, s.borderRadius, s.fontSize];
    }"""
    chart_style = page.locator(".chart-tooltip").evaluate(style)
    page.locator("#route-map .airport").last.hover()
    expect(page.locator(".chart-tooltip")).to_contain_text("CO₂e")
    assert page.locator(".chart-tooltip").count() == 1
    assert page.locator(".chart-tooltip").evaluate(style) == chart_style


def test_a_tooltip_stays_above_the_bottom_of_the_viewport(open_passport, page):
    """With a chart only partly on screen, index interaction could pick a
    point whose caret sat below the viewport, and the tooltip followed it
    off the bottom edge."""
    page.set_viewport_size({"width": 1280, "height": 500})
    page = open_passport()
    page.evaluate(
        """() => {
          const box = document.getElementById('pattern-chart').getBoundingClientRect();
          window.scrollBy(0, box.top - window.innerHeight + 60);
        }"""
    )
    # A scroll hides the tooltip, and its event lands a frame later.
    page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
    page.evaluate(
        """() => {
          const chart = Chart.getChart('pattern-chart');
          const index = chart.data.datasets[0].data.findIndex((value) => value > 0);
          chart.tooltip.setActiveElements([{ datasetIndex: 0, index }],
            { x: chart.getDatasetMeta(0).data[index].x, y: chart.chartArea.bottom });
          chart.update('none');
        }"""
    )
    tip = page.locator(".chart-tooltip")
    expect(tip).to_be_visible()
    box = tip.bounding_box()
    assert box["y"] + box["height"] <= 500 - 8


@pytest.mark.both_formats
def test_the_ranking_dialog_opens_and_closes(open_passport):
    destinations = ["JFK", "CDG", "SIN", "AMS", "DXB", "HND", "SYD", "LAX"]
    rows = [
        row(
            flight_date=f"2026-0{month}-01",
            origin="LHR",
            destination=destination,
            emissions_kg_actual=str(100 * month),
        )
        for month, destination in enumerate(destinations, start=1)
    ]
    page = open_passport(rows)
    dialog = page.locator("#ranking-dialog")
    see_all = page.locator("[data-ranking=routes]")

    see_all.click()
    expect(dialog).to_be_visible()
    expect(page.locator("#ranking-dialog-title")).to_have_text("All routes · total CO₂e")
    rows_shown = page.locator("#ranking-dialog-list > li")
    expect(rows_shown).to_have_count(len(destinations))
    expect(rows_shown.first.locator(".ranking-rank")).to_have_text("1")
    expect(rows_shown.first.locator(".ranking-label")).to_have_text("LAX ↔ LHR")
    expect(rows_shown.first.locator(".ranking-value")).to_have_text("800 kg")
    # What a hover gives on the chart, a row gives as text.
    expect(rows_shown.first.locator(".ranking-details")).to_contain_text("Flight 1, Share of CO₂e")
    assert dialog.locator("canvas").count() == 0
    page.locator("#ranking-dialog-close").click()
    expect(dialog).to_be_hidden()

    see_all.click()
    expect(dialog).to_be_visible()
    page.keyboard.press("Escape")
    expect(dialog).to_be_hidden()

    see_all.click()
    page.mouse.click(5, 5)  # the backdrop
    expect(dialog).to_be_hidden()


def test_the_ranking_dialog_lists_every_flight_with_its_breakdown(open_passport):
    """The dialog drew one canvas 34px per entry. A long log passed iOS
    Safari's canvas size limit and showed nothing, so it is an HTML list: a
    row per entry, with a bar segment per category when broken down."""
    rows = [
        row(
            flight_date=f"2025-{1 + index % 12:02d}-{1 + index // 12:02d}",
            origin="LHR",
            destination="JFK",
            flight_number=str(index),
            cabin_class_known="business" if index % 3 == 0 else "economy",
            emissions_kg_actual=str(100 + index),
        )
        for index in range(240)
    ]
    page = open_passport(rows)
    page.locator("#driver-tabs [data-value=cabin]").click()
    page.locator("[data-ranking=flights]").click()

    expect(page.locator("#ranking-dialog-title")).to_have_text(
        "All flights by impact · total CO₂e by cabin"
    )
    rows_shown = page.locator("#ranking-dialog-list > li")
    expect(rows_shown).to_have_count(240)
    expect(rows_shown.first.locator(".ranking-label")).to_have_text("BA239 · LHR–JFK · 20 Dec 2025")
    expect(rows_shown.first.locator(".ranking-segment")).to_have_count(1)
    assert rows_shown.locator(".ranking-segment").count() == 240
    # The figures are visible text, since a touch screen never shows a title.
    expect(rows_shown.first.locator(".ranking-breakdown")).to_have_text("Economy 339 kg")
    expect(page.locator("#ranking-dialog-list")).to_have_attribute("role", "list")


def test_flight_dates_read_in_the_locale(open_passport):
    """Cards and flight labels showed ISO dates while the footer used the
    reader's locale. They all use the locale now."""
    page = open_passport()
    expect(page.locator("#heaviest-total p")).to_have_text("1.5 t CO₂e · BA1 · 10 May 2025")
    assert ranking_labels(page, "flights")[0] == "BA1 · LHR–JFK · 10 May 2025"


@pytest.mark.parametrize("timezone", ["America/Los_Angeles", "Pacific/Kiritimati"])
def test_a_flight_date_never_moves_a_day(browser, tmp_path, timezone):
    """A calendar day read as local midnight shows as the day before west of
    UTC. It is read and written as UTC, so it reads the same everywhere."""
    output = render(fixture_rows(), tmp_path / "passport.html", NOW)
    context = browser.new_context(locale="en-GB", timezone_id=timezone)
    try:
        page = context.new_page()
        page.goto(output.as_uri())
        expect(page.locator("#heaviest-total p")).to_contain_text("10 May 2025")
    finally:
        context.close()


def test_ranking_bars_start_together_under_their_full_labels(open_passport, page):
    """At 390px the ranking axes cut long labels off on the left, and each
    chart sized its own gutter, so neighbouring bars started at different x.
    Every bar now starts at its card's edge, the longest as wide as the card,
    and a long label wraps above its bar rather than being cut."""
    page.set_viewport_size(VIEWPORTS["mobile"])
    long_name = "Boeing 787-10 Dreamliner with a very long name"
    rows = [
        row(
            flight_date="2026-03-04",
            origin="DXB",
            destination="GRU",
            carrier_code="EK",
            flight_number="2107",
            aircraft_type=long_name,
            emissions_kg_actual="2500",
        ),
        *fixture_rows(),
    ]
    page = open_passport(rows)
    for key in ["routes", "carriers", "aircraft", "flights", "airports", "countries"]:
        card = page.locator(".ranking", has=page.locator(f"#{key}")).bounding_box()
        edges = segment_edges(page, f"#{key} .ranking-segment")
        assert all(left == pytest.approx(card["x"], abs=0.5) for left, _ in edges), key
        assert max(right for _, right in edges) == pytest.approx(card["x"] + card["width"], abs=0.5)
        overflow = page.locator(f"#{key} .ranking-row").evaluate_all(
            "rows => rows.filter(row => row.scrollWidth > row.clientWidth).length"
        )
        assert overflow == 0, key

    assert ranking_labels(page, "aircraft")[0] == long_name
    assert ranking_labels(page, "flights")[0].startswith("EK2107")


def test_unknown_ranks_last_and_grey_whatever_its_size(open_passport):
    """A heavy "Unknown" aircraft topped the ranking in the same teal as a
    real aircraft. It is no one aircraft, so it sorts after every known
    entry, in the chart and in See all, and its bar is grey."""
    known = [f"Airbus A3{20 + index}" for index in range(7)]
    rows = [
        row(
            flight_date=f"2026-0{index + 1}-01",
            origin="LHR",
            destination="JFK",
            flight_number=str(index),
            aircraft_type=name,
            emissions_kg_actual=str(100 + index),
        )
        for index, name in enumerate([*known, ""])
    ]
    rows[-1]["emissions_kg_actual"] = "5000"
    page = open_passport(rows)

    colour = "segments => segments.map(segment => getComputedStyle(segment).backgroundColor)"
    labels = ranking_labels(page, "aircraft")
    assert labels[0] == "Airbus A326"
    assert "Unknown" not in labels  # the top six are all known
    colours = page.locator("#aircraft .ranking-segment").evaluate_all(colour)
    assert len(set(colours)) == 1

    page.locator("[data-ranking=aircraft]").click()
    shown = page.locator("#ranking-dialog-list .ranking-label").all_inner_texts()
    assert shown[-1] == "Unknown" and len(shown) == 8
    fills = page.locator("#ranking-dialog-list .ranking-segment").evaluate_all(colour)
    assert fills[-1] == "rgb(118, 130, 123)" and fills[0] != fills[-1]

    page = open_passport(rows[-2:], name="two.html")
    assert ranking_labels(page, "aircraft") == ["Airbus A326", "Unknown"]
    colours = page.locator("#aircraft .ranking-segment").evaluate_all(colour)
    assert colours[1] == "rgb(118, 130, 123)" and colours[0] != colours[1]


def test_unknown_reason_is_the_last_category(open_passport):
    page = open_passport()
    reasons = page.locator("#reasons-legend .composition-label").all_inner_texts()
    assert reasons[-1].endswith("Unknown"), reasons
    page.locator("#pattern-breakdown-tabs [data-value=reason]").click()
    assert list(datasets(page, "pattern-chart"))[-1] == "Unknown"


def test_country_charts_name_countries_without_flags(open_passport):
    """Windows draws a flag emoji as two letters, so the card showed
    "GB United Kingdom". The card names the country; the See all list,
    where the name is also shown, keeps the flag."""
    rows = [
        row(
            flight_date=f"2026-0{index + 1}-01",
            origin="LHR",
            destination=destination,
            flight_number=str(index),
            emissions_kg_actual=str(100 * (index + 1)),
        )
        for index, destination in enumerate(["JFK", "CDG", "AMS", "FRA", "MAD", "FCO", "DXB"])
    ]
    page = open_passport(rows)
    labels = ranking_labels(page, "countries")
    assert labels[:3] == ["United Kingdom", "United Arab Emirates", "Italy"]
    assert all(label.isascii() for label in labels), labels

    page.locator("[data-ranking=countries]").click()
    first = page.locator("#ranking-dialog-list .ranking-label").first
    expect(first).to_have_text("🇬🇧 United Kingdom")
    assert first.locator(".ranking-flag").get_attribute("aria-hidden") == "true"


def test_a_short_ranking_still_has_see_all_for_the_keyboard(open_passport):
    """See all writes out what the card leaves to a tooltip, so a ranking has
    it however short it is. Only a ranking with nothing in it has none."""
    page = open_passport()
    see_all = page.locator("[data-ranking=routes]")
    expect(see_all).to_be_visible()
    see_all.focus()
    page.keyboard.press("Enter")
    expect(page.locator("#ranking-dialog-list > li")).to_have_count(2)
    page.keyboard.press("Tab")  # from the close button to the first row
    page.keyboard.press("Enter")
    panel_says(page, "JFK ↔ LHR", "2 flights")

    page = open_passport([], name="empty.html")
    expect(page.locator("[data-ranking=routes]")).to_be_hidden()


@pytest.mark.both_formats
def test_charts_follow_a_scheme_change_while_open(open_passport, page):
    """Chart colours were fixed hex picked once, so switching the OS between
    light and dark left the charts in the old scheme's ink."""
    page.emulate_media(color_scheme="light")
    page = open_passport()
    tick = "id => Chart.getChart(id).options.scales.x.ticks.color"
    assert page.evaluate(tick, "trend-chart") == "rgb(93, 105, 97)"
    light_grid = page.evaluate("Chart.getChart('trend-chart').options.scales.y.grid.color")

    page.emulate_media(color_scheme="dark")
    page.wait_for_function(
        "() => Chart.getChart('trend-chart').options.scales.x.ticks.color === 'rgb(165, 178, 170)'"
    )
    assert page.evaluate(tick, "pattern-chart") == "rgb(165, 178, 170)"
    segment = page.locator("#cabins-chart > *").first  # Economy
    expect(segment).to_have_css("background-color", "rgb(163, 224, 254)")
    assert page.evaluate("Chart.getChart('trend-chart').options.scales.y.grid.color") != light_grid


def test_every_chart_ticks_at_one_size_in_a_system_font(open_passport):
    """The trend's year axis was 11px against 12px elsewhere, and the stack
    began with Inter, which is not bundled, so charts measured their labels
    in whichever font a machine happened to have."""
    page = open_passport()
    sizes = page.evaluate(
        """() => Object.values(Chart.instances).flatMap(chart =>
             Object.values(chart.scales)
               .filter(scale => scale.options.display !== false)
               .map(scale => [chart.canvas.id, scale.id, scale._resolveTickFontOptions(0).size]))"""
    )
    assert sizes and {size for _, _, size in sizes} == {12}, sizes
    font = page.evaluate("getComputedStyle(document.documentElement).fontFamily")
    assert "Inter" not in font and font.startswith("ui-sans-serif")


def test_flight_tags_have_a_dark_scheme_of_their_own(open_passport, page):
    """In dark mode the tags kept their light pastel fills and white ring,
    bright stickers on a dark card. Each now has a dark variant."""
    # Each colour's relative luminance, 0 to 255. Chrome reports a plain
    # colour as rgb() and a color-mix() as color(srgb r g b) with 0 to 1
    # channels; both are parsed here.
    styles = """() => {
      const luminance = colour => {
        const srgb = colour.match(/^color\\(srgb ([\\d.]+) ([\\d.]+) ([\\d.]+)/);
        const [r, g, b] = srgb
          ? srgb.slice(1, 4).map(channel => Number(channel) * 255)
          : colour.match(/[\\d.]+/g).slice(0, 3).map(Number);
        return 0.2126 * r + 0.7152 * g + 0.0722 * b;
      };
      return [...document.querySelectorAll(".flight-tag")].map(el => {
        const style = getComputedStyle(el);
        return [el.className, luminance(style.backgroundColor), luminance(style.color),
                style.boxShadow];
      });
    }"""

    page.emulate_media(color_scheme="light")
    page = open_passport()
    light = page.evaluate(styles)
    # The scheme change redraws the page and replaces every tag, and a tag read
    # after it is detached reports no colour at all. So mark the light tags,
    # wait until the redraw has replaced them, and read the new ones in one step.
    page.evaluate(
        "() => document.querySelectorAll('.flight-tag').forEach(el => { el.dataset.light = '' })"
    )
    page.emulate_media(color_scheme="dark")
    page.wait_for_function("() => !document.querySelector('.flight-tag[data-light]')")
    dark = page.evaluate(styles)

    assert {name for name, *_ in light} >= {
        "flight-tag cabin-business",
        "flight-tag cabin-economy",
        "flight-tag reason-business",
    }
    for (name, light_fill, light_ink, light_ring), (_, fill, ink, ring) in zip(
        light, dark, strict=True
    ):
        assert ring != light_ring, name
        # Dark ink on a light fill becomes light ink on a dark one.
        assert light_fill > 180 > light_ink, (name, light_fill, light_ink)
        assert fill < 90 < ink, (name, fill, ink)


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_every_cabin_badge_letter_meets_aa_contrast(open_passport, page, scheme):
    """White letters fell to 2.19:1 on the lighter blues (#160). axe skips
    text of one character, so each badge is measured here."""
    page.emulate_media(color_scheme=scheme)
    cabins = ["economy", "premium_economy", "business", "first", "private"]
    page = open_passport(
        [
            row(
                flight_date=f"2026-03-{day:02}",
                origin="LHR",
                destination="JFK",
                cabin_class_known=cabin,
                emissions_kg_actual=str(day * 100),
            )
            for day, cabin in enumerate(cabins, start=1)
        ]
    )
    badges = page.locator(".category-icon:not(.reason-icon)").evaluate_all(
        """els => els.map(el => {
          const luminance = colour => {
            const [r, g, b] = colour.match(/[\\d.]+/g).slice(0, 3).map(Number).map(channel => {
              const c = channel / 255;
              return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
            });
            return 0.2126 * r + 0.7152 * g + 0.0722 * b;
          };
          const style = getComputedStyle(el);
          const [dark, light] = [style.color, style.backgroundColor].map(luminance)
            .sort((a, b) => a - b);
          return [el.textContent, (light + 0.05) / (dark + 0.05)];
        })"""
    )
    assert {letter for letter, _ in badges} == {"E", "E+", "B", "F", "VIP"}
    assert [badge for badge in badges if badge[1] < 4.5] == []


# -- incomplete data ----------------------------------------------------------


def test_planned_unpriced_and_incomplete_flights_are_counted_honestly(open_passport):
    """The upcoming flight is planned, not completed; the dateless one is
    neither in a year nor departed; the unpriced one is completed but missing
    a figure; the unknown airport is counted but cannot be mapped."""
    page = open_passport()

    assert text(page, "#quality-total") == "4"
    assert text(page, "#missing-count") == "1 · 25%"
    assert text(page, "#duration-available") == "2 · 50%"
    assert text(page, "#duration-missing") == "2 · 50%"
    assert text(page, "#planned-total") == "900 kg CO₂e"
    assert page.locator("#route-map .airport").count() == 3  # LHR, JFK, CDG


def test_a_period_without_durations_says_so(open_passport):
    page = open_passport(
        [row(flight_date="2026-06-01", origin="LHR", destination="CDG", emissions_kg_actual="60")]
    )
    page.locator("#metric-tabs [data-value=duration]").click()
    assert text(page, "#hero-value") == "Needs scheduled times"
    assert text(page, "#duration-total") == "Needs scheduled times"


@pytest.mark.both_formats
def test_an_empty_log_renders_without_error(open_passport):
    page = open_passport([])
    assert text(page, "#hero-value") == "No completed flights"
    expect(page.locator("#map-caption-text")).to_have_text("No priced routes in this period")


# -- layout -------------------------------------------------------------------


@pytest.mark.both_formats
@pytest.mark.parametrize("viewport", VIEWPORTS.values(), ids=VIEWPORTS.keys())
def test_core_interactions_fit_the_viewport(open_passport, page, viewport):
    page.set_viewport_size(viewport)
    page = open_passport()
    overflow = sideways_scroll(page)
    assert overflow <= 0, f"page scrolls sideways by {overflow}px on load"

    page.get_by_role("button", name="2026", exact=True).click()
    page.locator("#metric-tabs [data-value=distance]").click()
    page.locator("#trend-breakdown-tabs [data-value=cabin]").click()
    assert text(page, "#flight-count") == "3"

    overflow = sideways_scroll(page)
    assert overflow <= 0, f"page scrolls sideways by {overflow}px"


@pytest.mark.parametrize("viewport", VIEWPORTS.values(), ids=VIEWPORTS.keys())
def test_period_charts_fit_their_card(open_passport, page, viewport):
    """The trend and pattern charts had a minimum width, so on a phone they
    scrolled inside the card from the oldest year. They fit the card now,
    with level ticks, and months as initials when the chart is narrow."""
    page.set_viewport_size(viewport)
    page = open_passport()
    for canvas in ["trend-chart", "pattern-chart"]:
        chart = page.evaluate(
            """id => {
              const chart = Chart.getChart(id);
              const card = chart.canvas.closest('section');
              const style = getComputedStyle(card);
              const inner = card.clientWidth - parseFloat(style.paddingLeft)
                - parseFloat(style.paddingRight);
              return { width: chart.width, inner, rotation: chart.scales.x.labelRotation,
                       ticks: chart.scales.x.ticks.map(tick => tick.label) };
            }""",
            canvas,
        )
        assert chart["width"] <= chart["inner"] + 0.5, canvas
        assert chart["rotation"] == 0, canvas
    months = page.evaluate("Chart.getChart('pattern-chart').scales.x.ticks.map(t => t.label)")
    narrow = page.evaluate("Chart.getChart('pattern-chart').width") < 420
    assert months[:3] == (["J", "F", "M"] if narrow else ["Jan", "Feb", "Mar"])


@pytest.mark.parametrize("viewport", VIEWPORTS.values(), ids=VIEWPORTS.keys())
def test_segmented_controls_stay_one_row(open_passport, page, viewport):
    """Below 620px a wrapped pill turned into a lopsided blob. Each control
    is one row no wider than its section, and is a labelled group."""
    page.set_viewport_size(viewport)
    page = open_passport()
    controls = page.locator(".metric-tabs, .pattern-tabs")
    for index in range(controls.count()):
        control = controls.nth(index)
        name = control.get_attribute("id")
        box = control.bounding_box()
        button = control.locator("button").first.bounding_box()
        section = control.evaluate("el => el.closest('section').getBoundingClientRect().right")
        assert box["height"] < button["height"] * 1.5, name
        assert box["x"] + box["width"] <= section, name
        # It may scroll inside itself rather than wrap, but every control
        # Passport ships fits down to 320px without that.
        assert control.evaluate("el => el.scrollWidth <= el.clientWidth"), name
    expect(page.get_by_role("group", name="Headline measure")).to_be_visible()
    expect(page.get_by_role("group", name="Carbon impact grouping")).to_be_visible()


TAP_TARGETS = ".see-all, .metric-tabs button, .pattern-tabs button, .map-button"


def tap_target_sizes(page: Page) -> list[tuple[str, float, float]]:
    # See all buttons hide on a short ranking, and the map's focus bar
    # until an airport is focused; measure them shown.
    page.evaluate("document.querySelectorAll('.see-all').forEach(b => { b.hidden = false; })")
    page.evaluate("document.getElementById('map-focus').hidden = false")
    return page.locator(TAP_TARGETS).evaluate_all(
        """els => els.map(el => {
          const box = el.getBoundingClientRect();
          return [el.className || el.textContent.trim(), box.width, box.height];
        })"""
    )


def test_touch_screens_get_44px_tap_targets(browser, tmp_path):
    """See all was 63x28 and segmented buttons 36px tall: under a fingertip
    on a phone. Where the pointer is coarse each is at least 44px tall, the
    map's focus bar buttons included."""
    output = render(fixture_rows(), tmp_path / "passport.html", NOW)
    context = browser.new_context(
        viewport=VIEWPORTS["mobile"], has_touch=True, is_mobile=True, locale="en-GB"
    )
    try:
        page = context.new_page()
        page.goto(output.as_uri())
        page.locator("#hero-value").filter(has_text="CO").wait_for()
        sizes = tap_target_sizes(page)
        # Seven See all and the map's, the headline measure, six segmented
        # controls, the map's two focus buttons.
        assert len(sizes) == 8 + 3 + 17 + 2, sizes
        assert [size for size in sizes if size[2] < 44] == []
    finally:
        context.close()


def test_a_mouse_keeps_the_compact_controls(open_passport, page):
    page.set_viewport_size(VIEWPORTS["desktop"])
    page = open_passport()
    heights = {name: height for name, _, height in tap_target_sizes(page)}
    assert max(heights.values()) < 44, heights


def test_the_year_arrows_card_buttons_and_close_button_are_44px_on_touch(browser, tmp_path):
    """The coarse pointer rules left these out, and a long title squeezed the
    dialog's close button further (#163)."""
    output = render(fixture_rows(), tmp_path / "passport.html", NOW)
    context = browser.new_context(
        viewport=VIEWPORTS["narrow"], has_touch=True, is_mobile=True, locale="en-GB"
    )
    try:
        page = context.new_page()
        page.goto(output.as_uri())
        page.locator("#hero-value").filter(has_text="CO").wait_for()
        size = "els => els.map(el => [el.offsetWidth, el.offsetHeight])"
        arrows = page.locator("#period-newer, #period-older").evaluate_all(size)
        cards = page.locator(".card-open").evaluate_all(size)
        assert len(arrows) == 2 and cards
        page.locator("[data-ranking=routes]").evaluate("el => el.click()")
        close = page.locator("#ranking-dialog-close").evaluate_all(size)
        small = [box for box in arrows + cards + close if min(box) < 44]
        assert small == [], (arrows, cards, close)
    finally:
        context.close()


def test_a_long_dialog_title_leaves_the_close_button_round(open_passport, page):
    page.set_viewport_size(VIEWPORTS["narrow"])
    page = open_passport()
    page.locator("#ranking-dialog-title").evaluate("el => el.closest('dialog').showModal()")
    page.locator("#ranking-dialog-title").evaluate("el => { el.textContent = 'Long '.repeat(30) }")
    box = page.locator("#ranking-dialog-close").bounding_box()
    assert (box["width"], box["height"]) == (40, 40)


def test_the_year_arrows_jump_when_reduced_motion_is_requested(open_passport, page):
    """They always scrolled smoothly (#163). A jump has moved the row by the
    time the click returns; a smooth scroll has yet to start. The setting is
    changed with the page open, so it must be read at each click."""
    page.set_viewport_size(VIEWPORTS["mobile"])
    page.emulate_media(reduced_motion="no-preference")
    page = open_passport(
        [
            row(flight_date=f"{year}-05-10", origin="LHR", destination="JFK")
            for year in range(2012, 2027)
        ]
    )
    click = """id => {
      const nav = document.getElementById("periods");
      const before = nav.scrollLeft;
      document.getElementById(id).click();
      return nav.scrollLeft - before;
    }"""
    page.evaluate("""() => document.getElementById("periods").addEventListener(
      "scrollend", () => { window.scrollEnded = true }, { once: true })""")
    assert page.evaluate(click, "period-older") == 0
    # To its end: a smooth scroll still under way can undo the reset below.
    page.wait_for_function("() => window.scrollEnded")

    page.emulate_media(reduced_motion="reduce")
    page.evaluate("() => { document.getElementById('periods').scrollLeft = 0 }")
    page.wait_for_function("() => document.getElementById('period-newer').disabled")
    assert page.evaluate(click, "period-older") > 100
    page.wait_for_function("() => !document.getElementById('period-newer').disabled")
    assert page.evaluate(click, "period-newer") < -100


def test_the_trajectory_note_is_not_a_landmark_inside_another(open_passport):
    page = open_passport()
    expect(page.get_by_role("note").filter(has=page.locator("#trend-note-value"))).to_be_visible()
    expect(page.get_by_role("complementary")).to_have_count(0)


@pytest.mark.parametrize(
    ("viewport", "columns"),
    [(VIEWPORTS["desktop"], 3), ({"width": 768, "height": 1024}, 3), (VIEWPORTS["mobile"], 2)],
    ids=["desktop", "tablet", "mobile"],
)
def test_the_summary_is_an_even_grid(open_passport, page, viewport, columns):
    """The six stats wrapped five and one, leaving Countries alone on a row."""
    page.set_viewport_size(viewport)
    page = open_passport()
    boxes = page.locator(".summary-item").evaluate_all(
        "els => els.map(el => [Math.round(el.getBoundingClientRect().left),"
        " Math.round(el.getBoundingClientRect().top)])"
    )
    assert len({left for left, _ in boxes}) == columns
    assert len({top for _, top in boxes}) == 6 // columns


@pytest.mark.parametrize("width", [320, 390, 901, 980, 1101, 1440])
def test_long_figures_stay_on_one_line_inside_their_cards(open_passport, page, width):
    """The airport and country column ran past its card, long distances wrapped
    and pushed their tile out of line, and See all and the map's key wrapped
    at 320px (#162). A log this long also makes the counts four digits."""
    page.set_viewport_size({"width": width, "height": 900})
    start = NOW.date() - timedelta(days=1200)
    page = open_passport(
        [
            row(
                flight_date=str(start + timedelta(days=day)),
                origin="LHR",
                destination="SYD" if day % 2 else "JFK",
                departure_time=f"{start + timedelta(days=day)}T08:00:00+00:00",
                arrival_time=f"{start + timedelta(days=day)}T20:30:00+00:00",
                cabin_class_known=["economy", "premium_economy", "business"][day % 3],
                emissions_kg_actual="1500",
            )
            for day in range(1100)
        ]
    )
    assert re.fullmatch(r"\d\d,\d{3},\d{3} km", text(page, "#distance-total"))
    faults = page.evaluate(
        """() => {
          const faults = [];
          const shown = selector =>
            [...document.querySelectorAll(selector)].filter(el => el.getClientRects().length);
          const textBox = el => {
            const range = document.createRange();
            range.selectNodeContents(el);
            return range.getBoundingClientRect();
          };
          // Past the right padding edge of the card it sits in.
          const inside = (selector, card) => {
            for (const el of shown(selector)) {
              const box = el.closest(card);
              const edge = box.getBoundingClientRect().right
                - parseFloat(getComputedStyle(box).paddingRight);
              const right = Math.max(el.getBoundingClientRect().right, textBox(el).right);
              if (right > edge + 0.6) faults.push(`${selector} passes its card by ${right - edge}`);
            }
          };
          inside(".network-cuts > *, .network-cuts .see-all", "section");
          inside(".network-cuts .ranking-row", "section");
          inside(".quality-group h3, .quality-group span, .quality-group strong", ".quality-group");
          inside(".quality-total strong", ".quality-total");
          inside(".summary-item strong", "section");
          for (const el of shown(".summary-item strong, .see-all, .map-legend > span")) {
            const line = parseFloat(getComputedStyle(el).fontSize) * 1.8;
            if (textBox(el).height > line) faults.push(`wraps: ${el.textContent}`);
          }
          for (const el of shown(".composition-label")) {
            if (el.scrollWidth > el.clientWidth) faults.push(`cut off: ${el.textContent}`);
          }
          // Tiles that share a row share the height of their label and figure.
          const rows = new Map();
          for (const tile of shown(".summary-item")) {
            const top = Math.round(tile.getBoundingClientRect().top);
            const figure = Math.round(textBox(tile.querySelector("strong")).bottom);
            rows.set(top, [...(rows.get(top) || []), figure]);
          }
          for (const figures of rows.values()) {
            if (Math.max(...figures) - Math.min(...figures) > 2) faults.push(`uneven: ${figures}`);
          }
          return faults;
        }"""
    )
    assert faults == []


def test_the_trend_note_sits_level_with_the_chart(open_passport, page):
    """The note was pinned to the bottom of its column, with empty space
    above it beside the chart."""
    page.set_viewport_size(VIEWPORTS["desktop"])
    page = open_passport()
    note = page.locator(".trend-note").bounding_box()
    chart = page.locator(".trend-chart").bounding_box()
    assert abs(note["y"] - chart["y"]) < 1


# -- drill-down ---------------------------------------------------------------


def panel_says(page: Page, title: str, count: str) -> None:
    expect(page.locator("#flight-panel")).to_be_visible()
    expect(page.locator("#flight-panel-title")).to_have_text(title)
    expect(page.locator("#flight-panel-count")).to_have_text(count)


def close_panel(page: Page) -> None:
    page.keyboard.press("Escape")
    expect(page.locator("#flight-panel")).to_be_hidden()
    # It hides at once but fires "close" a task later, which would also close a
    # panel opened in between. The address loses the panel only after that.
    page.wait_for_function("() => !location.hash.includes('panel=')")


def click_bar(page: Page, bars: str, index: int) -> None:
    """Click a ranking's row `index`, or the column `index` of a chart."""
    rows = page.locator(f"#{bars} .ranking-row")
    if rows.count():
        rows.nth(index).click()
        return
    page.locator(f"#{bars}").scroll_into_view_if_needed()
    x, y = page.evaluate(
        """([id, index]) => {
          const chart = Chart.getChart(id);
          const box = chart.canvas.getBoundingClientRect();
          return [box.left + chart.getDatasetMeta(0).data[index].x,
                  box.top + chart.chartArea.bottom - 2];
        }""",
        [bars, index],
    )
    page.mouse.click(x, y)


def test_a_chart_bar_opens_the_flights_behind_it(open_passport, page):
    """Nothing on the page could be clicked for detail. Every chart now
    opens the flight panel for what was clicked: a ranking row, a month and
    a cabin's share of the composition bar."""
    page.set_viewport_size(VIEWPORTS["desktop"])
    page = open_passport()

    click_bar(page, "routes", 0)
    panel_says(page, "JFK ↔ LHR", "2 flights")
    expect(page.locator("#flight-panel-kind")).to_have_text("Route")
    expect(page.locator("#flight-panel-total")).to_have_text("1.8 t CO₂e")
    close_panel(page)

    click_bar(page, "pattern-chart", 4)  # May
    panel_says(page, "May", "1 flight")
    close_panel(page)

    page.get_by_role("button", name="2026", exact=True).click()
    click_bar(page, "carriers", 0)
    panel_says(page, "British Airways (BA)", "3 flights")
    expect(page.locator("#flight-panel-kind")).to_have_text("Operating airline · 2026")
    # An unpriced flight is listed, and the heading says it has no figure.
    expect(page.locator("#flight-panel-note")).to_have_text("1 without an estimate")


def test_an_airline_is_named_only_where_its_flights_agree(open_passport, page):
    """QF is counted once, under the name its Flighty rows give, though a TripIt
    row has no name. LX was Crossair and is Swiss: with both in the log, naming
    the total after either would be wrong, so it stays a bare code."""
    page.set_viewport_size(VIEWPORTS["desktop"])

    def flown(day, carrier, icao, kg):
        return row(
            flight_date=day,
            origin="LHR",
            destination="JFK",
            carrier_code=carrier,
            carrier_icao_code=icao,
            emissions_kg_actual=kg,
        )

    page = open_passport(
        [
            flown("2026-01-01", "QF", "QFA", "900"),
            flown("2026-02-01", "QF", "", "800"),
            flown("2001-01-01", "LX", "CRX", "100"),
            flown("2026-03-01", "LX", "SWR", "200"),
        ]
    )
    assert ranking_labels(page, "carriers") == ["Qantas Airways (QF)", "LX"]
    click_bar(page, "carriers", 0)
    panel_says(page, "Qantas Airways (QF)", "2 flights")
    close_panel(page)
    click_bar(page, "carriers", 1)
    panel_says(page, "LX", "2 flights")


def test_a_flight_whose_airline_is_not_known_is_not_given_another_s_name(open_passport):
    """The data holds one name for a code, here QF's from its Flighty row. A
    flight that states it has none must not take it: QF is several airlines."""
    page = open_passport(
        [
            row(
                flight_date=day,
                origin="LHR",
                destination="JFK",
                carrier_code="QF",
                carrier_icao_code=icao,
            )
            for day, icao in (("2026-01-01", "QFA"), ("2026-02-01", ""))
        ]
    )
    page.locator("#flight-count").click()
    for index, operator in enumerate(("QF", "Qantas Airways (QF)")):  # newest first
        page.locator(".flight-toggle").nth(index).click()
        fact = page.locator(".flight-facts > div", has_text="Operated by").nth(index)
        expect(fact).to_have_text(f"Operated by{operator}")


def test_a_see_all_row_opens_its_flights_and_escape_returns_to_it(open_passport):
    """The dialog's rows are buttons, as the card's are. The panel opens over the dialog, and
    Escape closes only the panel and puts focus back on the row."""
    destinations = ["JFK", "CDG", "SIN", "AMS", "DXB", "HND", "SYD", "LAX"]
    rows = [
        row(
            flight_date=f"2026-0{month}-01",
            origin="LHR",
            destination=destination,
            emissions_kg_actual=str(100 * month),
        )
        for month, destination in enumerate(destinations, start=1)
    ]
    page = open_passport(rows)
    page.locator("[data-ranking=routes]").click()
    first = page.locator("#ranking-dialog-list > li button").first
    first.focus()
    page.keyboard.press("Enter")
    panel_says(page, "LAX ↔ LHR", "1 flight")

    close_panel(page)
    expect(page.locator("#ranking-dialog")).to_be_visible()
    expect(first).to_be_focused()


def test_the_keyboard_reaches_each_month_and_weekday(open_passport, page):
    """The pattern chart's columns opened their flights only to a pointer:
    the canvas cannot take focus, and its key opens cabins and reasons, not
    periods. A See all under it lists the periods with flights, in calendar
    order and unranked, each a button that opens its flights."""
    page.set_viewport_size(VIEWPORTS["narrow"])
    page = open_passport()
    see_all = page.locator("[data-ranking=pattern]")
    expect(see_all).to_have_accessible_name("See all months")
    see_all.focus()
    page.keyboard.press("Enter")
    expect(page.locator("#ranking-dialog-title")).to_have_text("All months · total CO₂e")
    rows_shown = page.locator("#ranking-dialog-list > li")
    expect(rows_shown.locator(".ranking-label")).to_have_text(["March", "May", "June"])
    expect(rows_shown.first.locator(".ranking-rank")).to_have_text("")
    page.keyboard.press("Tab")
    page.keyboard.press("Tab")  # past March to May
    page.keyboard.press("Enter")
    panel_says(page, "May", "1 flight")
    close_panel(page)
    page.keyboard.press("Escape")
    assert sideways_scroll(page) <= 0

    page.locator("#pattern-tabs [data-value=weekday]").click()
    expect(see_all).to_have_accessible_name("See all weekdays")
    see_all.click()
    labels = page.locator("#ranking-dialog-list .ranking-label").all_inner_texts()
    weekdays = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    assert labels == [day for day in weekdays if day in labels]
    rows_shown.first.locator("button").click()
    expect(page.locator("#flight-panel-kind")).to_have_text("Weekday")


def test_a_key_entry_and_a_composition_row_open_their_category(open_passport):
    page = open_passport()
    page.locator("#trend-breakdown-tabs [data-value=cabin]").click()
    page.locator("#trend-legend button", has_text="Business").click()
    panel_says(page, "Business", "1 flight")
    expect(page.locator("#flight-panel-kind")).to_have_text("Cabin · all years, flown and booked")
    close_panel(page)

    page.locator("#trend-legend button", has_text="Upcoming").click()
    panel_says(page, "Upcoming flights", "1 flight")
    close_panel(page)

    page.locator("#reasons-legend button", has_text="Leisure").click()
    panel_says(page, "Leisure", "1 flight")


def test_the_trend_key_opens_the_trend_s_own_scope(open_passport):
    """The trend charts every year, flown and booked, but its key opened the
    chosen year's completed flights: a category with only bookings read 0
    flights, and with a year chosen the key opened that year alone. Its key
    now opens every dated flight in the category, and says so; every other
    chart's key keeps the chosen period."""
    rows = [
        row(
            flight_date="2025-05-10",
            origin="LHR",
            destination="JFK",
            cabin_class_known="business",
            flight_reason="business",
            emissions_kg_actual="1500",
        ),
        row(
            flight_date="2026-03-04",
            origin="JFK",
            destination="LHR",
            cabin_class_known="business",
            flight_reason="business",
            emissions_kg_actual="1400",
        ),
        row(
            flight_date="2026-09-01",
            origin="LHR",
            destination="SIN",
            flight_reason="leisure",
            emissions_kg_actual="900",
        ),
    ]
    page = open_passport(rows)
    page.locator("#trend-breakdown-tabs [data-value=reason]").click()
    page.locator("#trend-legend button", has_text="Leisure").click()
    panel_says(page, "Leisure", "1 flight")  # booked only: it read 0 before
    expect(page.locator("#flight-panel-kind")).to_have_text("Reason · all years, flown and booked")
    expect(page.locator("#flight-panel-total")).to_have_text("900 kg CO₂e")
    close_panel(page)

    page.get_by_role("button", name="2025", exact=True).click()
    page.locator("#trend-legend button", has_text="Business").click()
    panel_says(page, "Business", "2 flights")  # both years, not 2025 alone
    assert "panel=trend.reason%3ABusiness" in page.evaluate("location.href")
    page.reload(wait_until="networkidle")
    panel_says(page, "Business", "2 flights")
    close_panel(page)

    # The drivers' key still opens the chosen year.
    page.locator("#reasons-legend button", has_text="Business").click()
    panel_says(page, "Business", "1 flight")
    expect(page.locator("#flight-panel-kind")).to_have_text("Reason · 2025")
    close_panel(page)

    # Only the kinds the trend key holds take the prefix.
    assert page.evaluate(
        "['trend.cabin:Economy', 'trend.upcoming:', 'trend.route:JFK ↔ LHR', 'trend.flight:x']"
        ".map(key => Passport.panel.describe(key) !== null)"
    ) == [True, True, False, False]


def test_a_card_opens_its_flight_with_the_detail_shown(open_passport):
    page = open_passport()
    page.locator("#heaviest-total").click()
    panel_says(page, "BA1 · LHR → JFK · 10 May 2025", "1 flight")
    expect(page.locator(".flight-detail")).to_contain_text("Business")
    # A list of one needs no search.
    expect(page.locator("#flight-panel-tools")).to_be_hidden()


def test_a_quality_count_opens_its_bucket(open_passport):
    page = open_passport()
    expect(page.locator("#missing-count")).to_have_text("1 · 25%")
    page.locator("#missing-count").click()
    panel_says(page, "No emissions estimate", "1 flight")
    expect(page.locator("#flight-panel-total")).to_have_text("0 kg CO₂e")
    expect(page.locator("#flight-panel-rows .cell-route")).to_have_text("▸ CDG → XXX".lstrip("▸ "))
    close_panel(page)

    page.locator("#cabin-assumed").click()
    panel_says(page, "Cabin assumed economy", "3 flights")


def versioned(day: str, destination: str, version: str, **extra) -> dict:
    """A priced flight from LHR whose figure came from one model version."""
    return row(
        flight_date=day,
        origin="LHR",
        destination=destination,
        **{"emissions_kg_actual": "100", "model_version": version, **extra},
    )


def mixed_versions() -> list[dict]:
    """2025 holds one kind of figure, 2026 both, and rows that are neither."""
    return [
        versioned("2025-05-10", "JFK", "3.0.0+20250501"),
        versioned("2026-01-10", "CDG", "3.0.2+20260101"),
        versioned("2026-02-10", "AMS", "4.0.0+20260201"),
        versioned("2026-03-10", "SIN", "4.0.0+20260201", emissions_source="typical_route_average"),
        versioned("2026-03-20", "FRA", "10.1.0"),
        # An EASA label counts greenhouse gases only, whatever version of the
        # model was serving when it was fetched.
        versioned("2026-04-10", "MAD", "4.0.0+20260201", emissions_data_source="EASA"),
        # Neither kind: no version, one that does not read, and no figure.
        versioned("2026-05-10", "DUB", ""),
        versioned("2026-05-20", "OSL", "unknown"),
        versioned("2026-06-10", "ARN", "4.0.0+20260201", emissions_kg_actual=""),
        # Not flown yet, so in no completed total.
        versioned("2026-09-10", "HEL", "4.0.0+20260201"),
    ]


def panel_routes(page: Page) -> set[str]:
    # textContent, not innerText: that is blank until the browser has drawn a
    # row, which content-visibility puts off.
    return set(page.locator("#flight-panel-rows .cell-route").all_text_contents())


@pytest.mark.both_formats
def test_totals_that_mix_kinds_of_figure_say_so_and_open_each(open_passport):
    page = open_passport(mixed_versions())
    assert text(page, "#pollutants-notice") == (
        "These totals mix two kinds of figure: 3 flights with short-lived pollutants included "
        "(Travel Impact Model 4.0 and later) and 3 flights with greenhouse gases only "
        "(earlier versions and EASA labels)."
    )
    page.locator("#pollutants-included").click()
    panel_says(page, "Short-lived pollutants included", "3 flights")
    assert panel_routes(page) == {"LHR → AMS", "LHR → SIN", "LHR → FRA"}
    close_panel(page)
    expect(page.locator("#pollutants-included")).to_be_focused()

    page.locator("#pollutants-excluded").click()
    panel_says(page, "Greenhouse gases only", "3 flights")
    assert panel_routes(page) == {"LHR → JFK", "LHR → CDG", "LHR → MAD"}
    page.locator("#flight-panel").get_by_role("button", name="LHR → MAD").click()
    expect(page.locator(".flight-detail")).to_contain_text("EASA Flight Emissions Label")
    assert "panel=quality%3Apollutants%3Aexcluded" in page.evaluate("location.href")

    page.reload(wait_until="networkidle")
    panel_says(page, "Greenhouse gases only", "3 flights")


def test_the_mixed_figures_notice_follows_the_chosen_year(open_passport):
    page = open_passport(mixed_versions())
    notice = page.locator("#pollutants-notice")
    page.get_by_role("button", name="2025", exact=True).click()
    expect(notice).to_be_hidden()
    page.get_by_role("button", name="2026", exact=True).click()
    expect(notice).to_be_visible()
    expect(page.locator("#pollutants-excluded")).to_have_text("2 flights")
    page.locator("#pollutants-excluded").click()
    panel_says(page, "Greenhouse gases only", "2 flights")


@pytest.mark.parametrize(
    ("figures", "shown"),
    [
        ([("3.0.0", ""), ("3.0.2", "TIM"), ("", "")], False),
        ([("4.0.0", "TIM"), ("4.1.0", ""), ("", "")], False),
        ([("3.0.0", "TIM"), ("4.0.0", "EASA")], False),
        ([("4.0.0", "TIM"), ("4.0.0", "EASA")], True),
    ],
    ids=["before 4.0", "from 4.0", "before 4.0 and EASA", "from 4.0 and EASA"],
)
def test_one_kind_of_figure_needs_no_notice(open_passport, figures, shown):
    page = open_passport(
        [
            versioned(f"2026-01-{day:02}", "CDG", version, emissions_data_source=source)
            for day, (version, source) in enumerate(figures, start=1)
        ]
    )
    expect(page.locator("#pollutants-notice")).to_be_visible(visible=shown)
    if shown:
        expect(page.locator("#pollutants-included")).to_have_text("1 flight")


def test_the_hero_stats_open_completed_and_upcoming_flights(open_passport):
    page = open_passport()
    page.locator("#flight-count").click()
    panel_says(page, "All flights", f"{text(page, '#flight-count')} flights")
    close_panel(page)
    expect(page.locator("button:has(#flight-count)")).to_be_focused()

    page.locator("#planned-total").click()
    panel_says(page, "Upcoming flights", "1 flight")
    expect(page.locator("#flight-panel-total")).to_have_text("900 kg CO₂e")


def airport(page: Page, iata: str):
    return page.locator(f'#route-map .airport[data-iata="{iata}"]')


def route(page: Page, label: str):
    return page.locator(f'#route-map .route[data-route="{label}"]')


def map_bounds(page: Page, selector: str) -> dict:
    """The box around every element `selector` matches, in the map's own
    coordinates, and the map's size."""
    return page.evaluate(
        """selector => {
          const frame = document.getElementById("route-map").getBoundingClientRect();
          const boxes = [...document.querySelectorAll(selector)]
            .map(el => el.getBoundingClientRect());
          return {
            left: Math.min(...boxes.map(b => b.left)) - frame.left,
            right: Math.max(...boxes.map(b => b.right)) - frame.left,
            top: Math.min(...boxes.map(b => b.top)) - frame.top,
            bottom: Math.max(...boxes.map(b => b.bottom)) - frame.top,
            width: frame.width,
            height: frame.height,
          };
        }""",
        selector,
    )


def airport_gap(page: Page, first: str, second: str) -> float:
    """How far apart two airports are drawn, in pixels."""
    boxes = [airport(page, iata).locator(".airport-dot").bounding_box() for iata in (first, second)]
    (x1, y1), (x2, y2) = [(b["x"] + b["width"] / 2, b["y"] + b["height"] / 2) for b in boxes]
    return math.hypot(x2 - x1, y2 - y1)


@pytest.mark.both_formats
def test_a_map_airport_focuses_first_and_opens_its_flights_second(open_passport):
    """The panel is a modal sheet, so the first click on an airport fits the
    map to its routes rather than covering the map at once; a second click,
    or the focus bar's Flights, opens its flights."""
    page = open_passport()
    expect(page.locator("#map-focus")).to_be_hidden()
    airport(page, "LHR").click()
    expect(page.locator("#map-focus")).to_be_visible()
    expect(page.locator("#map-focus-label")).to_have_text("LHR · 905 kg CO₂e · 2 routes")
    expect(page.locator("#flight-panel")).not_to_be_visible()
    expect(airport(page, "LHR")).to_have_attribute("aria-current", "true")

    airport(page, "LHR").click()
    panel_says(page, LHR, "3 flights")
    expect(page.locator("#flight-panel-kind")).to_have_text("Airport")
    close_panel(page)
    expect(airport(page, "LHR")).to_be_focused()

    page.locator("#map-focus-flights").click()
    panel_says(page, LHR, "3 flights")


def test_a_map_route_opens_its_flights(open_passport):
    page = open_passport()
    # A route's middle can sit under an airport, so the click goes to the line.
    route(page, "JFK ↔ LHR").locator(".route-hit").dispatch_event("click")
    panel_says(page, "JFK ↔ LHR", "2 flights")
    expect(page.locator("#flight-panel-kind")).to_have_text("Route")


@pytest.mark.both_formats
def test_hovering_a_route_lights_it_and_dims_the_rest(open_passport, page):
    page.set_viewport_size(VIEWPORTS["desktop"])
    page = open_passport()
    route(page, "CDG ↔ LHR").locator(".route-hit").dispatch_event(
        "pointermove", {"clientX": 0, "clientY": 0}
    )
    expect(page.locator("#route-map")).to_have_class(re.compile("has-highlight"))
    expect(route(page, "CDG ↔ LHR")).to_have_class(re.compile("is-lit"))
    expect(route(page, "JFK ↔ LHR")).not_to_have_class(re.compile("is-lit"))
    # Opacity eases, so wait for it to settle rather than read it mid-way.
    page.wait_for_function(
        """() => {
          const opacity = label => Number(getComputedStyle(document.querySelector(
            `#route-map .route[data-route="${label}"] .route-line`)).opacity);
          return opacity("JFK ↔ LHR") < 0.2 && opacity("CDG ↔ LHR") === 1;
        }"""
    )
    expect(page.locator(".chart-tooltip")).to_contain_text("CDG ↔ LHR")


def test_the_map_fits_the_year_s_routes(open_passport, page):
    """All time spans London to Sydney; 2025 is London to New York alone.
    Each choice refits the map to what it draws, so the year's routes fill
    the frame rather than sitting small in a world view."""
    page.set_viewport_size(VIEWPORTS["desktop"])
    page = open_passport(
        [
            *fixture_rows(),
            row(
                flight_date="2026-05-01",
                origin="LHR",
                destination="SYD",
                emissions_kg_actual="3000",
            ),
        ]
    )

    def filled():
        bounds = map_bounds(page, "#route-map .route-line")
        return max(
            (bounds["right"] - bounds["left"]) / bounds["width"],
            (bounds["bottom"] - bounds["top"]) / bounds["height"],
        )

    assert filled() > 0.6
    whole = airport_gap(page, "LHR", "JFK")
    page.locator("#periods [data-value='2025']").click()
    expect(page.locator("#route-map .route")).to_have_count(1)
    assert filled() > 0.6
    assert airport_gap(page, "LHR", "JFK") > 1.5 * whole
    # Every airport sits inside the frame.
    dots = map_bounds(page, "#route-map .airport-dot")
    assert dots["left"] >= 0 and dots["right"] <= dots["width"]
    assert dots["top"] >= 0 and dots["bottom"] <= dots["height"]


def test_focusing_an_airport_fits_its_routes_and_reset_shows_all(open_passport, page):
    """All time spans London to Sydney, so a hop from Paris to Nice is a
    few pixels; focusing Nice fits the map to that one hop instead."""
    page.set_viewport_size(VIEWPORTS["desktop"])
    rows = [
        *fixture_rows(),
        row(flight_date="2026-05-01", origin="LHR", destination="SYD", emissions_kg_actual="3000"),
        row(flight_date="2026-06-02", origin="CDG", destination="NCE", emissions_kg_actual="40"),
    ]
    page = open_passport(rows)
    before = airport_gap(page, "CDG", "NCE")
    airport(page, "NCE").click()
    expect(page.locator("#map-focus-label")).to_contain_text("NCE")
    # Zoomed in on the one short hop: CDG and NCE sit far further apart.
    assert airport_gap(page, "CDG", "NCE") > 3 * before
    expect(route(page, "CDG ↔ NCE")).to_have_class(re.compile("is-lit"))
    expect(route(page, "JFK ↔ LHR")).not_to_have_class(re.compile("is-lit"))

    page.locator("#map-reset").click()
    expect(page.locator("#map-focus")).to_be_hidden()
    expect(airport(page, "NCE")).to_be_focused()
    assert airport_gap(page, "CDG", "NCE") == pytest.approx(before, abs=1)


def test_the_pointer_leaves_a_focused_airport_s_routes_lit(open_passport, page):
    """In a fitted view nearly every point is over some route. Passing over
    one that is not the focus's own kept lighting it instead, so the focus's
    routes went out as soon as the pointer moved."""
    page.set_viewport_size(VIEWPORTS["desktop"])
    rows = [
        *fixture_rows(),
        row(flight_date="2026-06-02", origin="CDG", destination="NCE", emissions_kg_actual="40"),
    ]
    page = open_passport(rows)
    airport(page, "NCE").click()
    expect(route(page, "CDG ↔ NCE")).to_have_class(re.compile("is-lit"))

    route(page, "JFK ↔ LHR").locator(".route-hit").dispatch_event(
        "pointermove", {"clientX": 0, "clientY": 0}
    )
    expect(route(page, "CDG ↔ NCE")).to_have_class(re.compile("is-lit"))
    expect(route(page, "JFK ↔ LHR")).not_to_have_class(re.compile("is-lit"))
    expect(page.locator(".chart-tooltip")).to_contain_text("JFK ↔ LHR")

    route(page, "CDG ↔ NCE").locator(".route-hit").dispatch_event(
        "pointermove", {"clientX": 0, "clientY": 0}
    )
    expect(route(page, "CDG ↔ NCE")).to_have_class(re.compile("is-lit"))

    # CDG is at the far end of NCE's route, but its other routes stay dark.
    page.locator("#route-map").dispatch_event("pointerleave")
    airport(page, "CDG").locator(".airport-dot").dispatch_event(
        "pointermove", {"clientX": 0, "clientY": 0}
    )
    expect(page.locator(".chart-tooltip")).to_contain_text("CDG")
    expect(route(page, "CDG ↔ NCE")).to_have_class(re.compile("is-lit"))
    expect(route(page, "CDG ↔ LHR")).not_to_have_class(re.compile("is-lit"))


def test_a_click_on_a_dot_selects_it_under_a_heavier_neighbour_s_target(open_passport, page):
    """An airport's target is wider than its dot, and the heaviest is drawn
    on top, so London City's dot sat under Heathrow's target: clicking it
    selected Heathrow. The nearest airport to the click wins."""
    page.set_viewport_size(VIEWPORTS["desktop"])
    rows = [
        row(flight_date="2025-05-01", origin="LHR", destination="SYD", emissions_kg_actual="3000"),
        row(flight_date="2025-06-01", origin="LCY", destination="EDI", emissions_kg_actual="50"),
    ]
    page = open_passport(rows)
    dot = airport(page, "LCY").locator(".airport-dot").bounding_box()
    centre = (dot["x"] + dot["width"] / 2, dot["y"] + dot["height"] / 2)
    hit = page.evaluate(
        "([x, y]) => document.elementFromPoint(x, y).closest('.airport').dataset.iata", centre
    )
    assert hit == "LHR"  # the case this guards: Heathrow's target is on top

    page.mouse.click(*centre)
    expect(page.locator("#map-focus-label")).to_contain_text("LCY")
    expect(airport(page, "LCY")).to_have_attribute("aria-current", "true")


def test_a_click_between_two_close_dots_selects_the_airport_the_tooltip_names(open_passport, page):
    """Chrome reports a click in whole pixels, rounded down, and a hover with
    its fraction. The click here is nearest London City as aimed and nearest
    Heathrow once rounded, so it selected the one the tooltip did not name."""
    page.set_viewport_size(VIEWPORTS["desktop"])
    rows = [
        row(flight_date="2025-05-01", origin="LHR", destination="SYD", emissions_kg_actual="3000"),
        row(flight_date="2025-06-01", origin="LCY", destination="EDI", emissions_kg_actual="50"),
    ]
    page = open_passport(rows)

    def centre(iata: str) -> tuple[float, float]:
        box = airport(page, iata).locator(".airport-dot").bounding_box()
        return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2

    lcy, lhr = centre("LCY"), centre("LHR")

    def lead(x: float, y: float) -> float:
        """How much nearer a point is to London City than to Heathrow."""
        return math.dist((x, y), lhr) - math.dist((x, y), lcy)

    # Of the points around the two dots, the one that rounding flips furthest.
    left, top = math.floor(lhr[0]) - 1, math.floor(lhr[1]) - 1
    points = [(left + i / 10, top + j / 10) for i in range(50) for j in range(30)]
    aim = max(points, key=lambda p: min(lead(*p), -lead(math.floor(p[0]), math.floor(p[1]))))
    assert lead(*aim) > 0.1
    assert lead(math.floor(aim[0]), math.floor(aim[1])) < -0.1

    # Pressed nearest Heathrow and released, within the same pixel, nearest
    # London City: the tooltip follows the pointer, so the click does too.
    page.mouse.move(math.floor(aim[0]), math.floor(aim[1]))
    expect(page.locator(".chart-tooltip")).to_contain_text("LHR")
    page.mouse.down()
    page.mouse.move(*aim)
    expect(page.locator(".chart-tooltip")).to_contain_text("LCY")
    page.mouse.up()
    expect(page.locator("#map-focus-label")).to_contain_text("LCY")


def test_the_keyboard_reaches_and_operates_the_map(open_passport, page):
    """The airports are one tab stop, entered at the heaviest; arrow keys
    move between them, Enter focuses and then opens, Escape shows all. See
    all lists the routes as buttons, the keyboard's way to a route."""
    page.set_viewport_size(VIEWPORTS["desktop"])
    page = open_passport()
    assert page.locator('#route-map .airport[tabindex="0"]').count() == 1
    airport(page, "LHR").focus()
    expect(page.locator(".chart-tooltip")).to_contain_text("LHR")
    page.keyboard.press("ArrowRight")  # CDG is east of LHR
    expect(airport(page, "CDG")).to_be_focused()
    expect(airport(page, "CDG")).to_have_attribute("tabindex", "0")
    expect(airport(page, "LHR")).to_have_attribute("tabindex", "-1")
    page.keyboard.press("ArrowLeft")
    page.keyboard.press("ArrowLeft")  # past LHR, across the Atlantic
    expect(airport(page, "JFK")).to_be_focused()

    page.keyboard.press("Enter")
    expect(page.locator("#map-focus-label")).to_contain_text("JFK")
    expect(airport(page, "JFK")).to_be_focused()
    page.keyboard.press("Escape")
    expect(page.locator("#map-focus")).to_be_hidden()
    expect(airport(page, "JFK")).to_be_focused()

    page.keyboard.press("Enter")
    page.keyboard.press("Enter")
    panel_says(page, JFK, "2 flights")
    close_panel(page)
    expect(airport(page, "JFK")).to_be_focused()

    # Closing the panel restores focus in a later task; let it land first, or
    # on a slow runner it can take focus back from See all after we move it.
    page.evaluate("() => new Promise(r => setTimeout(() => requestAnimationFrame(r)))")
    page.locator("#map-list").focus()
    expect(page.locator("#map-list")).to_be_focused()
    page.keyboard.press("Enter")
    expect(page.locator("#ranking-dialog-title")).to_contain_text("Routes at JFK")
    rows = page.locator("#ranking-dialog-list .ranking-row")
    expect(rows).to_have_count(1)
    rows.first.focus()
    page.keyboard.press("Enter")
    panel_says(page, "JFK ↔ LHR", "2 flights")


def test_the_map_has_no_gestures_to_trap_a_scroll(open_passport, page):
    """Leaflet took every touch on the map for a pan, so a phone could not
    scroll past it. The SVG claims no gesture, and the page scrolls."""
    page.set_viewport_size(VIEWPORTS["mobile"])
    page = open_passport()
    action = page.locator("#route-map").evaluate("el => getComputedStyle(el).touchAction")
    assert action == "auto"
    page.locator("#route-map").hover()
    page.mouse.wheel(0, 400)
    page.wait_for_function("() => window.scrollY > 0")


def test_the_map_fits_a_320px_phone(open_passport, page):
    page.set_viewport_size(VIEWPORTS["narrow"])
    page = open_passport()
    assert sideways_scroll(page) == 0
    airport(page, "LHR").click()
    expect(page.locator("#map-focus")).to_be_visible()
    assert sideways_scroll(page) == 0
    frame = page.locator("#route-map-frame").bounding_box()
    for part in ("#map-focus", "#map-list", "#map-caption"):
        box = page.locator(part).bounding_box()
        assert box["x"] >= frame["x"] and box["x"] + box["width"] <= frame["x"] + frame["width"], (
            part
        )


def test_the_page_carries_its_map_inline(open_passport, page, problems):
    """Every byte the map draws from is in the file: the land, the
    projection and the routes. `problems` fails any request beyond it."""
    requests = []
    page.on("request", lambda request: requests.append(request.url))
    page = open_passport()
    assert page.locator("#route-map .map-land").get_attribute("d")
    page.locator("#periods [data-value='2025']").click()
    airport(page, "JFK").click()
    assert [url for url in requests if not url.startswith("file:")] == []
    assert problems == []


def test_a_route_with_no_length_still_draws_the_map(open_passport, page):
    """A route from an airport to itself has bounds of no size, and fitting
    to it divided by zero: an infinite scale, and a map that vanished. The
    fit stops at the zoom cap, centred on the airport."""
    page.set_viewport_size(VIEWPORTS["desktop"])
    page = open_passport(
        [row(flight_date="2026-03-01", origin="LHR", destination="LHR", emissions_kg_actual="50")]
    )
    expect(airport(page, "LHR")).to_have_count(1)
    land = page.locator("#route-map .map-land").get_attribute("d")
    assert land and "NaN" not in land and "Infinity" not in land
    dot = map_bounds(page, "#route-map .airport-dot")
    assert 0 < dot["left"] < dot["right"] < dot["width"]
    assert 0 < dot["top"] < dot["bottom"] < dot["height"]
    # Centred, give or take the bars drawn over the frame.
    middle = (dot["left"] + dot["right"]) / 2
    assert middle == pytest.approx(dot["width"] / 2, abs=2)


def dot_mixes(page: Page) -> dict[str, str]:
    """Each airport's share of the heavy end, as its dot's fill mixes it."""
    return dict(
        page.locator("#route-map .airport").evaluate_all(
            """els => els.map(el => [el.dataset.iata,
              el.querySelector('.airport-dot').style.fill.match(/(\\d+)%/)[1]])"""
        )
    )


def test_the_airport_key_labels_the_colours_the_dots_take(open_passport):
    """The key's light end read as the lightest airport's total, but each
    dot was mixed by its share of the heaviest, so even the lightest sat
    part way to the dark end. Both now read one scale over the airports'
    own minimum and maximum."""
    page = open_passport()
    # CDG takes half of its 60 kg flight, the least; LHR half of all three, the most.
    mixes = dot_mixes(page)
    assert mixes["CDG"] == "0" and mixes["LHR"] == "100"
    assert 0 < int(mixes["JFK"]) < 100
    expect(page.locator("#map-legend-low")).to_have_text("30 kg")
    expect(page.locator("#map-legend-high")).to_have_text("905 kg")


def test_an_airport_key_with_one_total_shows_one_colour(open_passport):
    page = open_passport(
        [row(flight_date="2026-03-01", origin="LHR", destination="CDG", emissions_kg_actual="60")]
    )
    assert set(dot_mixes(page).values()) == {"100"}
    expect(page.locator("#map-legend-low")).to_be_hidden()
    expect(page.locator("#map-legend-high")).to_have_text("30 kg")


def in_frame(page: Page) -> set[str]:
    """The airports whose dots are drawn inside the map's frame."""
    return set(
        page.evaluate(
            """() => {
              const frame = document.getElementById("route-map").getBoundingClientRect();
              return [...document.querySelectorAll("#route-map .airport")]
                .filter(el => {
                  const box = el.querySelector(".airport-dot").getBoundingClientRect();
                  const x = box.left + box.width / 2;
                  const y = box.top + box.height / 2;
                  return x >= frame.left && x <= frame.right
                    && y >= frame.top && y <= frame.bottom;
                })
                .map(el => el.dataset.iata);
            }"""
        )
    )


def test_arrow_keys_never_step_onto_an_airport_outside_the_frame(open_passport, page):
    """Focused on Nice, the map shows Paris to Nice and little else: New York
    and Sydney are drawn far outside the frame. The arrow keys stepped onto
    them anyway, and the tab stop sat on a dot no one could see."""
    page.set_viewport_size(VIEWPORTS["desktop"])
    page = open_passport(
        [
            *fixture_rows(),
            row(
                flight_date="2026-05-01",
                origin="LHR",
                destination="SYD",
                emissions_kg_actual="3000",
            ),
            row(
                flight_date="2026-06-02",
                origin="CDG",
                destination="NCE",
                emissions_kg_actual="40",
            ),
        ]
    )
    airport(page, "NCE").focus()
    page.keyboard.press("Enter")
    expect(page.locator("#map-focus-label")).to_contain_text("NCE")
    visible = in_frame(page)
    assert {"NCE", "CDG"} <= visible and not {"JFK", "SYD"} & visible
    for iata in ("JFK", "SYD"):
        expect(airport(page, iata)).to_have_attribute("tabindex", "-1")
        expect(airport(page, iata)).to_have_attribute("aria-hidden", "true")

    reached = set()
    for key in ["ArrowUp", "ArrowLeft", "ArrowLeft", "ArrowDown", "ArrowRight"] * 3:
        page.keyboard.press(key)
        reached.add(page.evaluate("document.activeElement.dataset.iata"))
    assert reached and reached <= visible, reached
    stops = page.locator('#route-map .airport[tabindex="0"]')
    expect(stops).to_have_count(1)
    assert stops.get_attribute("data-iata") in visible


def test_a_pacific_crossing_is_drawn_whole(open_passport, page):
    """A route across the antimeridian was cut in two and drawn at opposite
    edges. With nothing else to show, the map turns to keep it whole."""
    page.set_viewport_size(VIEWPORTS["desktop"])
    page = open_passport(
        [row(flight_date="2026-03-01", origin="SYD", destination="LAX", emissions_kg_actual="900")]
    )
    d = route(page, "LAX ↔ SYD").locator(".route-line").get_attribute("d")
    assert d.count("M") == 1  # one unbroken line
    bounds = map_bounds(page, "#route-map .route-line")
    assert bounds["left"] > 0 and bounds["right"] < bounds["width"]


@pytest.mark.both_formats
def test_the_flight_list_sorts_and_searches(open_passport):
    destinations = ["JFK", "CDG", "SIN", "AMS", "DXB", "HND", "SYD", "LAX"]
    rows = [
        row(
            flight_date=f"2026-0{month}-01",
            origin="LHR",
            destination=destination,
            operating_carrier_code="QF" if destination == "SYD" else "",
            emissions_kg_actual=str(100 * ((month * 3) % 8 + 1)),
        )
        for month, destination in enumerate(destinations, start=1)
    ]
    page = open_passport(rows)
    page.locator("#flight-count").click()
    kg = page.locator("#flight-panel-rows .cell-kg")
    header = page.locator("#flight-panel-head th[data-sort=kg]")
    date_header = page.locator("#flight-panel-head th[data-sort=date]")

    # Newest first by default.
    expect(date_header).to_have_attribute("aria-sort", "descending")
    expect(page.locator("#flight-panel-rows .cell-date").first).to_have_text("1 Aug 2026")

    header.locator("button").click()
    expect(header).to_have_attribute("aria-sort", "descending")
    expect(date_header).not_to_have_attribute("aria-sort", re.compile("."))
    expect(kg.first).to_have_text("800.0")
    header.locator("button").click()
    expect(header).to_have_attribute("aria-sort", "ascending")
    expect(kg.first).to_have_text("100.0")

    page.locator("#flight-panel-search").fill("qf")  # the operating airline's code
    expect(page.locator("#flight-panel-rows tr")).to_have_count(1)
    expect(page.locator("#flight-panel-rows .cell-route")).to_have_text("LHR → SYD")
    expect(page.locator("#flight-panel-status")).to_have_text("Showing 1 of 8")
    page.locator("#flight-panel-search").fill("lhr hnd")
    expect(page.locator("#flight-panel-rows tr")).to_have_count(1)
    page.locator("#flight-panel-search").fill("zzz")
    expect(page.locator("#flight-panel-empty")).to_have_text("No flights match that search.")

    # An airport's name, and its city where the name leaves it out.
    for query, route_shown in (
        ("gaulle", "LHR → CDG"),
        ("PÁRIS", "LHR → CDG"),
        ("new york", "LHR → JFK"),
    ):
        page.locator("#flight-panel-search").fill(query)
        expect(page.locator("#flight-panel-rows .cell-route")).to_have_text([route_shown])


@pytest.mark.both_formats
def test_an_airport_s_name_is_beside_its_code_and_charts_keep_the_code(open_passport, page):
    """Codes alone sent a reader to look up the less familiar ones. A code the
    bundled data does not have, XXX here, is shown as it is."""
    page.set_viewport_size(VIEWPORTS["whole"])
    rows = [*fixture_rows(), row(flight_date="2026-07-02", origin="LHR", destination="XXX")]
    rows[-1]["emissions_kg_actual"] = "10"
    page = open_passport(rows)
    assert ranking_labels(page, "airports") == ["LHR", "JFK", "CDG", "XXX"]
    text = ranking_text(page, "airports")
    assert text[0].startswith(f"{LHR}; Flights ") and text[-1].startswith("Flight 1, ")
    airport(page, "JFK").hover()
    assert tooltip_lines(page)[0] == JFK
    page.locator("#airports .ranking-row").first.hover()
    assert tooltip_lines(page)[0] == LHR

    assert list(ranking_rows(page, "airports")) == [
        LHR,
        JFK,
        CDG,
        "XXX",
    ]
    page.locator("#ranking-dialog-list button").last.click()
    panel_says(page, "XXX", "2 flights")
    page.locator(".flight-toggle", has_text="LHR → XXX").click()
    facts = page.locator(".flight-facts > div")
    expect(facts.filter(has=page.get_by_text("From", exact=True))).to_have_text(f"From{LHR}")
    expect(facts.filter(has=page.get_by_text("To", exact=True))).to_have_count(0)


def test_the_search_ignores_accents_in_the_name_and_in_the_query(open_passport):
    """The bundled data writes Tromsø and Kraków with accents but Zurich
    without, so a reader cannot know which to type. ø is a letter of its own
    rather than an o with an accent, so it is folded separately."""
    rows = [
        row(flight_date="2026-05-01", origin="LHR", destination=destination)
        for destination in ("TOS", "KRK", "ZRH")
    ]
    page = open_passport(rows)
    page.locator("#flight-count").click()
    for query, code in (
        ("tromso", "TOS"),
        ("TROMSØ", "TOS"),
        ("krakow", "KRK"),
        ("kraków", "KRK"),
        ("zurich", "ZRH"),
        ("Zürich", "ZRH"),
    ):
        page.locator("#flight-panel-search").fill(query)
        expect(page.locator("#flight-panel-rows .cell-route")).to_have_text([f"LHR → {code}"])


def test_the_search_ignores_punctuation_in_the_name_and_in_the_query(open_passport):
    """Dinard is Dinard-Pleurtuit in its airport's name and Dinard/Pleurtuit as
    a city, and only the name is on the page."""
    rows = [
        row(flight_date="2026-05-01", origin="LHR", destination=destination)
        for destination in ("DNR", "YYT", "JFK")
    ]
    page = open_passport(rows)
    page.locator("#flight-count").click()
    for query, code in (
        ("Dinard/Pleurtuit", "DNR"),
        ("dinard pleurtuit", "DNR"),
        ("St. John's", "YYT"),
        ("st johns", "YYT"),
        ("lhr-jfk", "JFK"),
        ("John F Kennedy", "JFK"),
    ):
        page.locator("#flight-panel-search").fill(query)
        expect(page.locator("#flight-panel-rows .cell-route")).to_have_text([f"LHR → {code}"])


def test_a_search_for_a_hyphenated_type_keeps_it_in_one_piece(open_passport):
    """ "787" and "8" apart are both in every 787, whose own name holds an 8."""
    rows = [
        row(flight_date="2026-05-01", origin="LHR", destination=destination, aircraft_type=kind)
        for destination, kind in (
            ("BOS", "Boeing 787-8"),
            ("JFK", "Boeing 787-9"),
            ("ORD", "Boeing 787-10"),
        )
    ]
    page = open_passport(rows)
    page.locator("#flight-count").click()
    for query, codes in (
        ("787-8", ["BOS"]),
        ("787-9", ["JFK"]),
        ("jfk 787-9", ["JFK"]),
        ("787-8 jfk", []),
        ("787", ["BOS", "JFK", "ORD"]),
    ):
        page.locator("#flight-panel-search").fill(query)
        expect(page.locator("#flight-panel-rows .cell-route")).to_have_text(
            [f"LHR → {code}" for code in codes]
        )


def test_search_operators_narrow_a_word_to_one_thing(open_passport):
    """ "ba" alone finds Barcelona as well as British Airways."""
    page = open_passport(
        [
            row(
                flight_date="2026-05-01",
                origin=origin,
                destination=destination,
                carrier_code=carrier,
                aircraft_type=kind,
            )
            for origin, destination, carrier, kind in (
                ("LHR", "JFK", "BA", "Boeing 787-8"),
                ("JFK", "LHR", "AA", "Boeing 787-9"),
                ("LHR", "BCN", "VY", "Airbus A320neo"),
                ("RIX", "ZRH", "BT", "Airbus A320"),
            )
        ]
    )
    page.locator("#flight-count").click()
    ba, aa, vy, bt = "LHR → JFK", "JFK → LHR", "LHR → BCN", "RIX → ZRH"
    for query, routes in (
        ("ba", [ba, vy, bt]),
        ("airline:ba", [ba]),
        ("Airline:BA", [ba]),
        ('airline:"british airways"', [ba]),
        ("airline:airways", [ba]),
        ("airline:brit", []),
        ("from:lhr", [ba, vy]),
        ("to:lhr", [aa]),
        ("airport:lhr", [ba, aa, vy]),
        ('from:lhr to:"new york"', [ba]),
        ("to:“New York”", [ba]),  # as a phone's keyboard types them
        ("from: lhr airline: ba", [ba]),
        ("airport:zürich", [bt]),
        ("aircraft:787-8", [ba]),
        ("aircraft:787", [ba, aa]),
        ("aircraft:a320", [vy, bt]),
        ("barcelona airline:vy", [vy]),
        ('"new york john"', []),
        ("airline:", [ba, aa, vy, bt]),
        ('airline:"', [ba, aa, vy, bt]),
        ("from: to:lhr", [aa]),
        ("plane:787", []),
    ):
        page.locator("#flight-panel-search").fill(query)
        shown = page.locator("#flight-panel-rows .cell-route").all_text_contents()
        assert sorted(shown) == sorted(routes), query


def test_an_airport_is_found_by_its_english_and_local_spellings(open_passport):
    """atdr/contrail#217: airportsdata says "Sevilla" and "Roma" alone."""
    page = open_passport(
        [
            row(flight_date="2026-05-01", origin=origin, destination=destination)
            for origin, destination in (("LHR", "SVQ"), ("LHR", "FCO"), ("LHR", "CIA"))
        ]
    )
    page.locator("#flight-count").click()
    svq, fco, cia = "LHR → SVQ", "LHR → FCO", "LHR → CIA"
    for query, routes in (
        ("airport:seville", [svq]),
        ("airport:sevilla", [svq]),
        ("airport:rome", [fco, cia]),
        ("airport:roma", [cia]),
    ):
        page.locator("#flight-panel-search").fill(query)
        shown = page.locator("#flight-panel-rows .cell-route").all_text_contents()
        assert sorted(shown) == sorted(routes), query


def test_an_operator_that_finds_nothing_says_it_needs_a_whole_word(open_passport):
    page = open_passport()
    page.locator("#flight-count").click()
    empty = page.locator("#flight-panel-empty")
    page.locator("#flight-panel-search").fill("zzz")
    expect(empty).to_have_text("No flights match that search.")
    expect(page.locator("#flight-panel-table")).to_be_hidden()
    page.locator("#flight-panel-search").fill("airport:heathro")
    expect(empty).to_contain_text("whole words of its name")
    page.locator("#flight-panel-search").fill("airport:heathrow")
    expect(empty).to_be_hidden()
    expect(page.locator("#flight-panel-table")).to_be_visible()


@pytest.mark.parametrize("viewport", VIEWPORTS)
def test_the_search_shows_an_example_of_each_kind_of_operator(open_passport, page, viewport):
    page.set_viewport_size(VIEWPORTS[viewport])
    page = open_passport()
    page.locator("#flight-count").click()
    hint = page.locator("#flight-panel-hint")
    expect(hint).to_be_visible()
    expect(page.locator("#flight-panel-search")).to_have_accessible_description(
        hint.inner_text().replace("\n", " ")
    )
    assert hint.evaluate("el => el.scrollWidth <= el.clientWidth")


def name_airport(monkeypatch, code: str, name: str) -> None:
    """Give one bundled airport another name, and a city that name lacks."""
    real_names = passport.names_for
    monkeypatch.setattr(
        passport, "names_for", lambda iata: None if iata == code else real_names(iata)
    )
    real = passport.details_for
    renamed = {**real(code), "name": name, "city": "Nowhere"}
    monkeypatch.setattr(
        passport, "details_for", lambda iata: renamed if iata == code else real(iata)
    )


def test_an_airport_name_that_holds_html_is_shown_as_text(open_passport, page, monkeypatch):
    page.set_viewport_size(VIEWPORTS["desktop"])
    name_airport(monkeypatch, "JFK", "<img src=x onerror=alert(1)></script><b>Field</b>")
    title = "JFK · <img src=x onerror=alert(1)></script><b>Field</b>, Nowhere"
    page = open_passport(one_flight())

    airport(page, "JFK").hover()
    assert tooltip_lines(page)[0] == title
    assert title in ranking_rows(page, "airports")
    page.locator("#ranking-dialog-list button", has_text="JFK").click()
    panel_says(page, title, "1 flight")  # a list of one opens with its facts shown
    fact = page.locator(".flight-facts > div").filter(has=page.get_by_text("To", exact=True))
    expect(fact).to_have_text(f"To{title}")
    assert page.locator("body img").count() == 0


def test_a_long_airport_name_fits_a_320px_phone(open_passport, page, monkeypatch):
    """The longest bundled names are about 115 characters, and some hold one
    long hyphenated word. Each place that shows one wraps it instead."""
    page.set_viewport_size(VIEWPORTS["narrow"])
    name = f"{'Abdulaziz' * 6} International Airport (under construction, opening late 2026)"
    assert len(name) >= 115
    name_airport(monkeypatch, "JFK", name)
    page = open_passport(one_flight())
    fits = "el => el.scrollWidth <= el.clientWidth"

    # Sent to the dot where it is: hovering would scroll to the map first, and
    # a scroll takes the tooltip down.
    dot = airport(page, "JFK").locator(".airport-dot")
    at = dot.bounding_box()
    dot.dispatch_event("pointermove", {"clientX": at["x"], "clientY": at["y"]})
    assert tooltip_lines(page)[0] == f"JFK · {name}, Nowhere"
    tip = page.locator(".chart-tooltip")
    box = tip.bounding_box()
    assert box["x"] >= 0 and box["x"] + box["width"] <= VIEWPORTS["narrow"]["width"]
    assert tip.evaluate(fits)

    page.locator("[data-ranking=airports]").click()
    entry = page.locator("#ranking-dialog-list .ranking-label", has_text="JFK")
    expect(entry).to_be_visible()
    assert entry.evaluate(fits)
    assert page.locator("#ranking-dialog-list").evaluate(
        "el => el.parentElement.scrollWidth <= el.parentElement.clientWidth"
    )

    entry.click()
    expect(page.locator("#flight-panel-title")).to_contain_text(name)
    for part in ("#flight-panel-title", ".panel-scroll"):
        assert page.locator(part).evaluate(fits), part
    fact = page.locator(".flight-facts > div").filter(has=page.get_by_text("To", exact=True))
    assert fact.evaluate(fits)
    assert sideways_scroll(page) <= 0


def test_flights_on_one_day_are_listed_in_the_order_they_left(open_passport):
    """They kept the log's order whichever way the dates were sorted. The
    second flight leaves at an earlier time on the clock than the first, but
    after it, so it is the instant that has to be compared."""
    day = {"flight_date": "2026-04-06"}
    page = open_passport(
        [
            row(**day, origin="LHR", destination="CDG"),  # no time: last either way
            row(**day, origin="AKL", destination="HNL", departure_time="2026-04-06T20:00:00+12:00"),
            row(**day, origin="HNL", destination="OGG", departure_time="2026-04-06T09:00:00-10:00"),
        ]
    )
    page.locator("#flight-count").click()
    routes = page.locator("#flight-panel-rows .cell-route")
    expect(routes).to_have_text(["HNL → OGG", "AKL → HNL", "LHR → CDG"])
    page.locator("#flight-panel-head th[data-sort=date] button").click()
    expect(routes).to_have_text(["AKL → HNL", "HNL → OGG", "LHR → CDG"])


def test_the_phone_sort_select_offers_every_header_order(open_passport, page):
    """The phone's select offered seven orders, missing Flight, Cabin and
    Estimate and most reverse directions, so after a header sort on a wide
    screen and a resize it showed one order while the rows had another.
    It is built from the columns now: every column, both directions, and
    it follows a header sort."""
    page.set_viewport_size(VIEWPORTS["desktop"])
    page = open_passport()
    page.locator("#flight-count").click()
    select = page.locator("#flight-panel-sort")
    values = select.locator("option").evaluate_all("els => els.map(el => el.value)")
    columns = page.locator("#flight-panel-head th").evaluate_all(
        "els => els.map(el => el.dataset.sort)"
    )
    assert sorted(values) == sorted(
        f"{column}:{direction}" for column in columns for direction in ("ascending", "descending")
    )

    cabin = page.locator("#flight-panel-head th[data-sort=cabin]")
    cabin.locator("button").click()
    cabin.locator("button").click()
    expect(cabin).to_have_attribute("aria-sort", "descending")
    page.set_viewport_size(VIEWPORTS["mobile"])
    expect(select).to_be_visible()
    expect(select).to_have_value("cabin:descending")

    select.select_option("source:ascending")
    expect(page.locator("#flight-panel-head th[data-sort=source]")).to_have_attribute(
        "aria-sort", "ascending"
    )
    expect(page.locator("#flight-panel-rows .cell-source").first).to_have_text("Exact")


def test_flight_detail_shows_every_cabin_and_the_contrail_impact(open_passport):
    page = open_passport(
        [
            row(
                flight_date="2026-03-04",
                origin="JFK",
                destination="LHR",
                flight_number="112",
                departure_time="2026-03-04T20:30:00-05:00",
                arrival_time="2026-03-05T08:15:00+00:00",
                cabin_class_known="business",
                emissions_kg_actual="716.4",
                emissions_kg_economy="247",
                emissions_kg_business="716.4",
                emissions_kg_first="1004.5",
                contrails_impact="moderate",
                model_version="3.0.0+20260814",
            ),
            row(
                flight_date="2026-04-01", origin="LHR", destination="CDG", emissions_kg_actual="60"
            ),
        ]
    )
    page.locator("#flight-count").click()
    page.locator("#flight-panel").get_by_role("button", name="JFK → LHR").click()
    detail = page.locator(".flight-detail")
    expect(detail).to_be_visible()
    expect(page.locator("#flight-panel").get_by_role("button", name="JFK → LHR")).to_have_attribute(
        "aria-expanded", "true"
    )
    figures = detail.locator(".cabin-figures li").all_inner_texts()
    assert figures == [
        "In economy this flight would have been 247 kg CO₂e.",
        "In first this flight would have been 1,004.5 kg CO₂e.",
    ]
    facts = dict(
        zip(
            detail.locator("dt").all_inner_texts(),
            detail.locator("dd").all_inner_texts(),
            strict=True,
        )
    )
    assert facts["Contrail impact"] == "Moderate"
    assert facts["Model version"] == "TIM 3.0.0+20260814"
    assert facts["Estimate"] == "Exact TIM estimate"
    assert facts["Scheduled departure"] == "20:30 · 4 Mar 2026 (UTC−05:00)"
    assert facts["Scheduled arrival"] == "08:15 · 5 Mar 2026 (UTC+00:00)"
    assert facts["Block time"] == "6 h 45 min"

    page.locator("#flight-panel").get_by_role("button", name="JFK → LHR").click()
    expect(detail).to_have_count(0)


def test_a_trend_bar_chooses_its_year_and_stands_out(open_passport, page):
    page.set_viewport_size(VIEWPORTS["desktop"])
    page = open_passport()
    click_bar(page, "trend-chart", 0)
    pressed(page, "#periods button:text-is('2025')")
    assert text(page, "#hero-value") == "1.5 t CO₂e"
    fills = page.evaluate("Chart.getChart('trend-chart').data.datasets[0].backgroundColor")
    assert fills[0] == "#0b8071"
    assert fills[1].startswith("#0b8071") and fills[1] != fills[0]  # dimmed

    click_bar(page, "trend-chart", 0)  # the chosen year again: back to all time
    pressed(page, "#periods button:text-is('All time')")
    fills = page.evaluate("Chart.getChart('trend-chart').data.datasets[0].backgroundColor")
    assert fills == ["#0b8071", "#0b8071"]


def test_connection_rankings_have_a_per_km_and_per_hour_measure(open_passport):
    """The airport and country rankings were always total CO2e. They have
    their own measure control now, beside them."""
    page = open_passport()
    page.locator("#network-metric-tabs [data-value=distance]").click()
    pressed(page, "#network-metric-tabs [data-value=distance]")
    labels = ranking_labels(page, "airports")
    by_airport = dict(zip(labels, ranking_values(page, "airports"), strict=True))
    jfk_km = great_circle_km("JFK", "LHR")
    shown = float(by_airport["JFK"].removesuffix(" g/km"))
    assert shown == pytest.approx(1750 * 1000 / (2 * jfk_km), abs=0.05)
    # Ranked by that measure: CDG's short hop is the most per km.
    assert labels[0] == "CDG"
    page.locator("#network-metric-tabs [data-value=duration]").click()
    # Only the two JFK flights have both times.
    assert sorted(ranking_labels(page, "airports")) == ["JFK", "LHR"]
    # The drivers' measure is its own.
    pressed(page, "#driver-metric-tabs [data-value=total]")


def test_a_chosen_year_says_how_it_compares_with_the_one_before(open_passport):
    page = open_passport()
    assert " vs " not in text(page, "#hero-context")
    page.get_by_role("button", name="2026", exact=True).click()
    assert re.fullmatch(
        r"Passenger emissions across 2 of 3 completed flights; 1 has no estimate"
        r" · [-−]79% vs 2025 to date",
        text(page, "#hero-context"),
    )
    page.get_by_role("button", name="2025", exact=True).click()
    assert " vs " not in text(page, "#hero-context")  # 2024 has no flights


def year_in_view(page: Page, label: str) -> bool:
    """Whether a year's button is wholly inside the picker's visible part."""
    return page.evaluate(
        """label => {
          const nav = document.getElementById("periods");
          const view = nav.getBoundingClientRect();
          const button = [...nav.children].find(el => el.textContent === label);
          const box = button.getBoundingClientRect();
          return box.left >= view.left - 1 && box.right <= view.right + 1;
        }""",
        label,
    )


def test_the_chosen_year_stays_in_view_in_the_picker(open_passport, page):
    """With more years than fit, a linked year, or one chosen from the
    trajectory, was selected out of sight (#158). Only the picker scrolls.
    Its buttons are not clicked here: Playwright scrolls those into view."""
    page.set_viewport_size(VIEWPORTS["mobile"])
    rows = [
        row(flight_date=f"{year}-05-10", origin="LHR", destination="JFK", emissions_kg_actual="100")
        for year in range(2012, 2027)
    ]
    page = open_passport(rows)
    base = page.url.split("#")[0]
    assert not year_in_view(page, "2012")  # the row overflows, or this proves nothing

    # Chosen from the trajectory, whose first bar is the oldest year.
    page.locator("#trend-chart").scroll_into_view_if_needed()
    before = page.evaluate("scrollY")
    click_bar(page, "trend-chart", 0)
    pressed(page, "#periods button:text-is('2012')")
    assert year_in_view(page, "2012")
    assert page.evaluate("scrollY") == before

    # Chosen by the address the page opens at.
    page.goto(f"{base}#year=2013", wait_until="networkidle")
    page.evaluate("scrollTo(0, 0)")
    page.reload(wait_until="networkidle")
    pressed(page, "#periods button:text-is('2013')")
    assert year_in_view(page, "2013")
    assert page.evaluate("scrollY") == 0

    # Scrolled away by hand, then the row changes width.
    page.evaluate("document.getElementById('periods').scrollLeft = 0")
    assert not year_in_view(page, "2013")
    page.set_viewport_size(VIEWPORTS["narrow"])
    page.wait_for_function(
        """() => {
          const view = document.getElementById("periods").getBoundingClientRect();
          const box = document.querySelector('#periods [aria-pressed="true"]')
            .getBoundingClientRect();
          return box.left >= view.left - 1 && box.right <= view.right + 1;
        }"""
    )
    assert page.evaluate("scrollY") == 0


@pytest.mark.parametrize(
    ("priced", "unpriced", "sentence"),
    [
        (1, 0, "Passenger emissions across 1 completed flight"),
        (2, 0, "Passenger emissions across 2 completed flights"),
        (1, 2, "Passenger emissions across 1 of 3 completed flights; 2 have no estimate"),
        (0, 1, "No estimate for the completed flight"),
        (0, 2, "No estimate for any of 2 completed flights"),
    ],
)
def test_the_headline_says_which_flights_it_covers(open_passport, priced, unpriced, sentence):
    """It counted flights that add nothing to its total (#157)."""
    figures = ["100"] * priced + [""] * unpriced
    rows = [
        row(
            flight_date=f"2025-05-{day:02}", origin="LHR", destination="JFK", emissions_kg_actual=kg
        )
        for day, kg in enumerate(figures, start=1)
    ]
    assert text(open_passport(rows), "#hero-context") == sentence


def test_the_year_in_progress_is_compared_to_date(open_passport):
    """2026 is the year the page was generated in (14 August), so its total
    so far is set against 2025 up to 14 August, not against all of 2025,
    which would make any year in progress look like a fall. A rate is
    still compared whole year with part year."""
    rows = [
        row(flight_date="2025-03-01", origin="LHR", destination="CDG", emissions_kg_actual="100"),
        row(flight_date="2025-10-01", origin="LHR", destination="CDG", emissions_kg_actual="900"),
        row(flight_date="2026-03-01", origin="LHR", destination="CDG", emissions_kg_actual="150"),
    ]
    page = open_passport(rows)
    page.get_by_role("button", name="2026", exact=True).click()
    assert text(page, "#hero-context").endswith("· +50% vs 2025 to date")
    page.locator("#metric-tabs [data-value=distance]").click()
    # 150 kg over the same distance as 1000 kg over two of them: -70%.
    assert re.search(r"· [-−]70% vs 2025$", text(page, "#hero-context"))


@pytest.mark.both_formats
def test_the_view_survives_a_reload_through_the_hash(open_passport):
    page = open_passport()
    page.get_by_role("button", name="2026", exact=True).click()
    page.locator("#metric-tabs [data-value=distance]").click()
    page.locator("#trend-breakdown-tabs [data-value=cabin]").click()
    page.locator("#pattern-tabs [data-value=weekday]").click()
    click_bar(page, "routes", 0)
    panel_says(page, "JFK ↔ LHR", "1 flight")
    shared = page.evaluate("location.href")
    assert "year=2026" in shared and "panel=route" in shared

    page.reload(wait_until="networkidle")
    panel_says(page, "JFK ↔ LHR", "1 flight")
    pressed(page, "#periods button:text-is('2026')")
    pressed(page, "#metric-tabs [data-value=distance]")
    pressed(page, "#trend-breakdown-tabs [data-value=cabin]")
    pressed(page, "#pattern-tabs [data-value=weekday]")

    close_panel(page)
    # The dialog hides at once but fires "close" a task later, and only then
    # is the hash rewritten. Read it from the page: page.url lags too.
    page.wait_for_function("() => !location.href.includes('panel=')")
    page.get_by_role("button", name="All time").click()
    page.locator("#metric-tabs [data-value=total]").click()
    page.locator("#trend-breakdown-tabs [data-value=total]").click()
    page.locator("#pattern-tabs [data-value=month]").click()
    assert "#" not in page.evaluate("location.href")  # the default view needs no hash


@pytest.mark.both_formats
def test_a_link_to_a_flight_survives_a_regeneration(open_passport):
    """A flight is named in the hash by date and route, the repo's flight
    identity, not by its place in the payload, so a sync that adds a flight
    ahead of it leaves the link pointing at the same one."""
    page = open_passport()
    page.locator("#heaviest-total").click()
    panel_says(page, "BA1 · LHR → JFK · 10 May 2025", "1 flight")
    link = page.evaluate("location.href")
    assert "panel=flight%3A2025-05-10.LHR-JFK" in link

    earlier = row(
        flight_date="2024-01-02", origin="LHR", destination="AMS", emissions_kg_actual="90"
    )
    page = open_passport([earlier, *fixture_rows()], name="later.html")
    page.goto(f"{page.url.split('#')[0]}#{link.split('#', 1)[1]}", wait_until="networkidle")
    page.reload(wait_until="networkidle")
    panel_says(page, "BA1 · LHR → JFK · 10 May 2025", "1 flight")

    # The undated flight has no identity: openable here, never linked to.
    assert page.evaluate(
        "['flight:n6', 'flight:2025-05-10.LHR-JFK'].map(key =>"
        " [Passport.panel.describe(key) !== null, Passport.panel.linkable(key)])"
    ) == [[True, False], [True, True]]


@pytest.mark.both_formats
def test_a_malformed_hash_is_ignored(open_passport, problems):
    page = open_passport()
    base = page.url.split("#")[0]
    page.goto(
        f"{base}#year=abc&metric=%3Cb%3E&panel=route%3A%3Cimg%20src%3Dx%20onerror%3Dalert(1)%3E"
        "&pattern=weekday",
        wait_until="networkidle",
    )
    page.reload(wait_until="networkidle")
    pressed(page, "#pattern-tabs [data-value=weekday]")  # the good part still applies
    pressed(page, "#periods button:text-is('All time')")
    pressed(page, "#metric-tabs [data-value=total]")
    # A route no flight has opens an empty list, its name shown as text.
    expect(page.locator("#flight-panel-title")).to_have_text("<img src=x onerror=alert(1)>")
    assert page.locator("#flight-panel img").count() == 0

    page.goto(f"{base}#panel=flight%3A999&panel=nonsense", wait_until="networkidle")
    page.reload(wait_until="networkidle")
    expect(page.locator("#flight-panel")).to_be_hidden()
    assert problems == []


@pytest.mark.both_formats
def test_the_panel_fits_a_320px_phone(open_passport, page):
    page.set_viewport_size(VIEWPORTS["narrow"])
    page = open_passport()
    page.locator("#flight-count").click()
    expect(page.locator("#flight-panel")).to_be_visible()
    page.locator(".flight-toggle").first.click()
    expect(page.locator(".flight-detail")).to_be_visible()
    assert sideways_scroll(page) <= 0
    scroll = page.locator(".panel-scroll")
    assert scroll.evaluate("el => el.scrollWidth <= el.clientWidth")
    box = page.locator("#flight-panel").bounding_box()
    assert box["x"] >= 0 and box["x"] + box["width"] <= VIEWPORTS["narrow"]["width"]
    # The heading's parts wrap whole, and no wrapped line opens with the
    # dot between them: each dot ends the part before.
    parts = page.locator(".panel-summary span:not([hidden])").evaluate_all(
        """els => els.map(el => [el.getBoundingClientRect().top,
          getComputedStyle(el, '::before').content, getComputedStyle(el, '::after').content])"""
    )
    assert len({round(top) for top, _, _ in parts}) > 1  # it does wrap at 320px
    assert [before for _, before, _ in parts] == ["none"] * len(parts)
    assert [after for _, _, after in parts] == ['" ·"'] * (len(parts) - 1) + ["none"]
    # Stacked rows, not a table with headings.
    expect(page.locator("#flight-panel-head")).to_be_hidden()
    expect(page.locator("#flight-panel-sort")).to_be_visible()


def test_the_panel_is_a_side_sheet_on_a_desktop(open_passport, page):
    page.set_viewport_size(VIEWPORTS["desktop"])
    page = open_passport()
    page.locator("#flight-count").click()
    box = page.locator("#flight-panel").bounding_box()
    assert box["x"] + box["width"] == pytest.approx(VIEWPORTS["desktop"]["width"], abs=1)
    assert box["height"] == pytest.approx(VIEWPORTS["desktop"]["height"], abs=1)
    expect(page.locator("#flight-panel-sort")).to_be_hidden()
    page.mouse.click(10, 400)  # the backdrop
    expect(page.locator("#flight-panel")).to_be_hidden()


def test_a_long_log_opens_quickly(open_passport):
    """1000 flights open in one click. The list opens in about 50 ms on a
    developer laptop, and took 120 to 250 ms before rows skipped layout
    off screen. The bound is loose on purpose: shared CI runners are
    slower and noisy, so it guards against an order-of-magnitude
    regression, such as laying out every row or rebuilding a formatter
    per cell, not against small drifts."""
    rows = [
        row(
            flight_date=f"{2000 + index // 50}-{1 + index % 12:02d}-{1 + index % 28:02d}",
            origin="LHR",
            destination=["JFK", "CDG", "SIN", "SYD"][index % 4],
            flight_number=str(index),
            source_id=str(index),
            emissions_kg_actual=str(100 + index),
        )
        for index in range(1000)
    ]
    page = open_passport(rows)
    elapsed = page.evaluate(
        """() => {
          const start = performance.now();
          document.getElementById('flight-count').click();
          document.body.offsetHeight;  // include layout
          return performance.now() - start;
        }"""
    )
    expect(page.locator("#flight-panel-rows tr")).to_have_count(1000)
    assert elapsed < 1000, elapsed


# -- regressions from shipped fixes -------------------------------------------


def test_the_heaviest_airport_is_drawn_on_top(open_passport):
    """#67: SVG stacks in document order, so the airports are drawn
    lightest first and the heaviest, LHR, sits on top of any neighbour."""
    page = open_passport()
    order = page.locator("#route-map .airport").evaluate_all(
        "els => els.map(el => el.dataset.iata)"
    )
    assert order[-1] == "LHR"
    assert sorted(order) == ["CDG", "JFK", "LHR"]

    page.locator("#route-map .airport").last.hover()
    expect(page.locator(".chart-tooltip")).to_contain_text("LHR")


def test_the_latest_year_tile_skips_a_year_of_bookings_only(open_passport):
    """With no year chosen, a newest year that holds only upcoming flights
    made the tile read zero. It reads the newest year anything was flown in,
    and a chosen year still reads that year."""
    rows = [
        row(flight_date="2025-05-10", origin="LHR", destination="JFK", emissions_kg_actual="1500"),
        row(
            flight_date=f"{NOW.year + 1}-02-01",
            origin="LHR",
            destination="SIN",
            emissions_kg_actual="400",
        ),
    ]
    page = open_passport(rows)
    assert text(page, "#trend-note-label") == "Latest year, completed"
    assert text(page, "#trend-note-value") == "1.5 t CO₂e"

    page.get_by_role("button", name=str(NOW.year + 1), exact=True).click()
    assert text(page, "#trend-note-label") == f"{NOW.year + 1}, completed"
    assert text(page, "#trend-note-value") == "0 kg CO₂e"
    # Extra to the figure above it, not a part of it (#157).
    assert text(page, "#trend-note-copy") == "Plus 400 kg CO₂e from upcoming flights."


def test_a_year_of_bookings_says_so_and_its_charts_come_back(open_passport):
    """A year with nothing flown showed a 0 kg headline, an invented axis and
    headings over blank space (#159). Its sections say why they are empty, and
    a year with flights gets its charts back, at the size and in the colours
    the page has by then."""
    booked = NOW.year + 1
    rows = [
        *fixture_rows(),
        row(
            flight_date=f"{booked}-02-01",
            origin="LHR",
            destination="SIN",
            emissions_kg_actual="400",
        ),
    ]
    page = open_passport(rows)
    page.emulate_media(color_scheme="light")
    page.set_viewport_size(VIEWPORTS["desktop"])
    page.locator("#pattern-tabs [data-value=weekday]").click()
    page.get_by_role("button", name="2026", exact=True).click()
    wide = page.locator("#pattern-chart").bounding_box()["width"]

    page.get_by_role("button", name=str(booked), exact=True).click()
    assert text(page, "#hero-value") == "No completed flights"
    assert text(page, "#hero-context") == "1 upcoming flight, estimated at 400 kg CO₂e"
    for section in ["patterns", "extremes", "drivers", "quality"]:
        empty = page.locator(f"section[aria-labelledby={section}-heading] > .empty")
        expect(empty).to_have_text(f"No completed flights in {booked}")
    for hidden in ["#pattern-chart", "#pattern-tabs", "#airports", "#cabins-chart", "#routes"]:
        expect(page.locator(hidden)).to_be_hidden()
    expect(page.locator("#trend-chart")).to_be_visible()  # other years fill it

    page.set_viewport_size(VIEWPORTS["mobile"])
    page.emulate_media(color_scheme="dark")
    page.get_by_role("button", name="2026", exact=True).click()
    for shown in ["#pattern-chart", "#pattern-tabs", "#airports", "#cabins-chart", "#routes"]:
        expect(page.locator(shown)).to_be_visible()
    expect(page.locator("section > .empty:not(:empty)")).to_have_count(0)
    pressed(page, "#pattern-tabs [data-value=weekday]")
    assert total(page, "pattern-chart") == 310
    page.wait_for_function(
        "() => Chart.getChart('pattern-chart').options.scales.x.ticks.color"
        " === 'rgb(165, 178, 170)'"
    )
    page.wait_for_function(
        """wide => {
          const chart = Chart.getChart("pattern-chart");
          const frame = chart.canvas.parentElement.clientWidth;
          return chart.width > 0 && chart.width < wide && chart.width <= frame;
        }""",
        arg=wide,
    )
    assert sideways_scroll(page) == 0


def test_a_departure_moves_the_flight_from_planned_to_completed(open_passport):
    """#72: a sync either side of a departure rewrites the file. The page
    rendered after it must show the flight as flown, not only differ."""
    departure = NOW.replace(month=9, day=1, hour=20)
    before = open_passport(fixture_rows(), departure - timedelta(hours=1), "before.html")
    assert text(before, "#planned-total") == "900 kg CO₂e"
    assert text(before, "#flight-count") == "4"
    assert text(before, "#airport-count") == "4"

    after = open_passport(fixture_rows(), departure + timedelta(hours=1), "after.html")
    assert text(after, "#planned-total") == "0 kg CO₂e"
    assert text(after, "#flight-count") == "5"
    assert text(after, "#hero-value") == "2.7 t CO₂e"
    assert text(after, "#airport-count") == "5"  # SIN is now flown to


# -- the last 12 months --------------------------------------------------------


def last_12_months(page: Page) -> None:
    page.locator("#periods [data-value=last12]").click()
    pressed(page, "#periods button:text-is('Last 12 months')")


@pytest.mark.parametrize(
    ("today", "too_old", "before", "inside", "booked"),
    [
        (
            "2026-08-14",
            "2024-08-14",
            ["2024-08-15", "2025-08-14"],
            ["2025-08-15", "2026-08-14"],
            "2026-08-15",
        ),
        # Generated on a 29 February, which neither earlier year has.
        (
            "2028-02-29",
            "2026-02-28",
            ["2026-03-01", "2027-02-28"],
            ["2027-03-01", "2028-02-29"],
            "2028-03-01",
        ),
        # A 29 February at the start: after the same day, so inside.
        (
            "2029-02-28",
            "2027-02-28",
            ["2027-03-01", "2028-02-28"],
            ["2028-02-29", "2029-02-28"],
            "2029-03-01",
        ),
    ],
)
def test_the_last_12_months_start_and_end_on_the_right_days(
    open_passport, today, too_old, before, inside, booked
):
    """#168. A flight at each edge of the period and of the 12 months before
    it. A day out at any edge moves a flight, and so the total or the change."""

    def flown(day: str, kg: str) -> dict:
        return row(
            flight_date=day,
            origin="LHR",
            destination="CDG",
            departure_time=f"{day}T08:00:00+00:00",
            emissions_kg_actual=kg,
        )

    rows = [
        flown(too_old, "5000"),
        *(flown(day, "100") for day in before),
        *(flown(day, "150") for day in inside),
        flown(booked, "5000"),
    ]
    page = open_passport(rows, datetime.fromisoformat(f"{today}T12:00:00+00:00"))
    last_12_months(page)
    assert text(page, "#hero-value") == "300 kg CO₂e"
    assert text(page, "#hero-context") == (
        "Passenger emissions across 2 completed flights · +50% vs the 12 months before"
    )
    assert text(page, "#planned-total") == "0 kg CO₂e"


def test_the_last_12_months_count_a_flight_that_left_on_tomorrows_date(open_passport):
    """At 20:00 UTC it is already the 15th in Auckland. A flight that has left
    there is flown, whatever its date; a booking for the 15th is not."""
    rows = [
        row(
            flight_date="2026-08-15",
            origin="AKL",
            destination="SYD",
            departure_time="2026-08-15T06:00:00+12:00",
            emissions_kg_actual="150",
        ),
        row(flight_date="2026-08-15", origin="LHR", destination="JFK", emissions_kg_actual="500"),
    ]
    page = open_passport(rows, datetime(2026, 8, 14, 20, tzinfo=UTC))
    last_12_months(page)
    assert text(page, "#hero-value") == "150 kg CO₂e"
    assert text(page, "#planned-total") == "0 kg CO₂e"


@pytest.mark.both_formats
def test_the_last_12_months_rescope_the_page_and_survive_a_reload(open_passport):
    """The trajectory draws calendar years, so it dims none of them; its note,
    every other section, the map and the panel follow the period."""
    page = open_passport()
    last_12_months(page)
    page.locator("#map-list").click()
    page.locator("#ranking-dialog-list button").first.click()
    panel_says(page, "JFK ↔ LHR", "1 flight")
    assert "year=last12" in page.evaluate("location.hash")

    page.reload(wait_until="networkidle")
    panel_says(page, "JFK ↔ LHR", "1 flight")
    expect(page.locator("#flight-panel-kind")).to_have_text("Route · Last 12 months")
    close_panel(page)
    pressed(page, "#periods button:text-is('Last 12 months')")
    assert text(page, "#hero-value") == "310 kg CO₂e"
    assert re.search(r" · [-−]79% vs the 12 months before$", text(page, "#hero-context"))
    assert total(page, "pattern-chart") == 310
    assert ranking_labels(page, "routes") == ["JFK ↔ LHR", "CDG ↔ LHR"]
    assert text(page, "#heaviest-total strong") == "JFK → LHR"
    assert text(page, "#quality-total") == "3"
    assert text(page, "#trend-note-label") == "Last 12 months, completed"
    assert text(page, "#trend-note-value") == "310 kg CO₂e"
    fills = page.evaluate("Chart.getChart('trend-chart').data.datasets[0].backgroundColor")
    assert fills == ["#0b8071", "#0b8071"]

    click_bar(page, "trend-chart", 0)
    pressed(page, "#periods button:text-is('2025')")
    assert text(page, "#hero-value") == "1.5 t CO₂e"


def test_an_empty_last_12_months_says_so(open_passport):
    """Unlike a year, this period can hold no flights at all. The map lets go
    of an airport it no longer shows, and an open panel says it is empty."""
    rows = [
        row(flight_date="2022-03-01", origin="LHR", destination="CDG", emissions_kg_actual="100"),
        row(flight_date="2027-03-01", origin="LHR", destination="JFK", emissions_kg_actual="300"),
    ]
    page = open_passport(rows)
    airport(page, "CDG").click()
    expect(page.locator("#map-focus")).to_be_visible()
    click_bar(page, "routes", 0)
    panel_says(page, "CDG ↔ LHR", "1 flight")

    # The panel covers the picker, so the period changes by the address.
    page.evaluate("location.hash += '&year=last12'")
    panel_says(page, "CDG ↔ LHR", "0 flights")
    expect(page.locator("#flight-panel-empty")).to_have_text("No flights in this period.")
    close_panel(page)
    assert text(page, "#hero-value") == "No completed flights"
    assert text(page, "#hero-context") == "No flights in the last 12 months"
    for section in ["patterns", "extremes", "drivers", "quality"]:
        empty = page.locator(f"section[aria-labelledby={section}-heading] > .empty")
        expect(empty).to_have_text("No completed flights in the last 12 months")
    expect(page.locator("#map-focus")).to_be_hidden()
    expect(page.locator("#map-caption-text")).to_have_text("No priced routes in this period")
    assert text(page, "#trend-note-value") == "0 kg CO₂e"

    # Let go of, not only hidden: the airport is not back in focus with its routes.
    page.locator("#periods [data-value=all]").click()
    expect(airport(page, "CDG")).to_be_visible()
    expect(page.locator("#map-focus")).to_be_hidden()


@pytest.mark.parametrize("flights", [0, 1], ids=["empty", "undated"])
def test_a_log_with_no_dated_flight_offers_all_time_alone(open_passport, flights):
    page = open_passport([row(flight_date="", origin="SIN", destination="LHR")] * flights)
    assert page.locator("#periods button").all_inner_texts() == ["All time"]


# -- a flight's CO2e is split between its two ends -----------------------------


def ranking_rows(page: Page, key: str) -> dict[str, str]:
    """Each entry's name and its text in the See all list, which carries what
    the tooltip does: the value and the details line."""
    page.locator(f"[data-ranking={key}]").click()
    shown = page.locator("#ranking-dialog-list > li")
    return {
        row.locator(".ranking-label").inner_text().strip(): " ".join(row.inner_text().split())
        for row in shown.all()
    }


def shares(rows: dict[str, str]) -> dict[str, float]:
    return {
        name: float(re.search(r"Share of CO₂e ([\d.]+)%", line).group(1))
        for name, line in rows.items()
    }


def one_flight(destination="JFK", **extra) -> list[dict]:
    return [
        row(
            flight_date="2025-05-10",
            origin="LHR",
            destination=destination,
            departure_time="2025-05-10T10:00:00+01:00",
            arrival_time="2025-05-10T13:00:00-04:00",
            **{"emissions_kg_actual": "1000", **extra},
        )
    ]


def test_one_flights_shares_add_up_to_a_whole_across_airports_and_countries(open_passport):
    """Each end used to be given the whole flight, so the shares added up to
    200%. Each now gets half."""
    page = open_passport(one_flight())

    airports = ranking_rows(page, "airports")
    assert shares(airports) == {LHR: 50.0, JFK: 50.0}
    assert all("500 kg" in line and "Flight 1" in line for line in airports.values())
    page.keyboard.press("Escape")

    countries = ranking_rows(page, "countries")
    assert {name.split(" ", 1)[1]: share for name, share in shares(countries).items()} == {
        "United Kingdom": 50.0,
        "United States": 50.0,
    }


def test_a_domestic_flight_gives_all_of_its_co2e_to_its_one_country(open_passport):
    page = open_passport(one_flight("MAN"))

    assert shares(ranking_rows(page, "airports")) == {
        LHR: 50.0,
        "MAN · Manchester Airport": 50.0,
    }
    page.keyboard.press("Escape")

    countries = ranking_rows(page, "countries")
    assert shares(countries) == {"🇬🇧 United Kingdom": 100.0}
    assert "1 t" in countries["🇬🇧 United Kingdom"]
    assert "Flight 1" in countries["🇬🇧 United Kingdom"]


def test_splitting_a_flight_leaves_per_km_and_per_hour_values_unchanged(open_passport):
    """Distance and hours are halved along with kg, so each airport and each
    country still averages what the flight itself did."""
    page = open_passport(one_flight())
    km = great_circle_km("LHR", "JFK")
    hours = 8  # 10:00 +01:00 to 13:00 -04:00, 09:00 to 17:00 UTC

    page.locator("#network-metric-tabs [data-value=distance]").click()
    for key in ("airports", "countries"):
        values = [float(value.removesuffix(" g/km")) for value in ranking_values(page, key)]
        assert values == pytest.approx([1000 * 1000 / km] * 2, abs=0.05)

    page.locator("#network-metric-tabs [data-value=duration]").click()
    for key in ("airports", "countries"):
        assert ranking_values(page, key) == [f"{1000 / hours:g} kg/hr"] * 2


def test_the_cabin_split_halves_with_the_flight(open_passport):
    page = open_passport(one_flight(cabin_class_known="business"))
    page.locator("#pattern-breakdown-tabs [data-value=cabin]").click()
    for key in ("airports", "countries"):
        rows = ranking_text(page, key)
        assert len(rows) == 2
        assert all("Business 500 kg CO₂e; Flight 1, " in line for line in rows)


def test_the_maps_airport_dots_split_a_flight_between_its_ends(open_passport):
    page = open_passport(one_flight())
    for iata, name in (("LHR", LHR), ("JFK", JFK)):
        expect(airport(page, iata)).to_have_attribute(
            "aria-label", re.compile(rf"^{re.escape(name)}: 500 kg CO₂e,")
        )
    airport(page, "LHR").hover()
    assert "CO₂e 500 kg" in tooltip_lines(page)
    expect(page.locator(".chart-tooltip")).not_to_contain_text("connected")


def test_an_end_with_no_country_gives_its_half_to_unknown(open_passport):
    """The half stays with its end, so the shares still add up to the whole."""
    page = open_passport(one_flight("XXX"))

    assert shares(ranking_rows(page, "airports")) == {LHR: 50.0, "XXX": 50.0}
    page.keyboard.press("Escape")

    countries = shares(ranking_rows(page, "countries"))
    assert countries == {"🇬🇧 United Kingdom": 50.0, "🌐 Unknown": 50.0}
    assert sum(countries.values()) == 100.0


def test_the_unknown_entries_open_the_flight_that_gave_them_half(open_passport):
    """Unknown is a label the rows do not carry, so opening it has to read a
    missing end as Unknown, and never match a flight with both ends known."""
    rows = [
        *one_flight("XXX"),
        *one_flight("JFK", flight_number="2"),
        *one_flight("", flight_number="3"),
    ]
    page = open_passport(rows)

    page.locator("[data-ranking=countries]").click()
    page.locator("#ranking-dialog-list > li", has_text="Unknown").locator("button").click()
    panel_says(page, "Unknown", "2 flights")
    expect(page.locator("#flight-panel-rows")).not_to_contain_text("JFK")
    close_panel(page)
    page.keyboard.press("Escape")

    page.locator("[data-ranking=airports]").click()
    page.locator("#ranking-dialog-list > li", has_text="Unknown").locator("button").click()
    panel_says(page, "Unknown", "1 flight")


def open_entry(page: Page, key: str, name: str) -> str:
    """The ranking's figure for an entry, then open its flights from the same row."""
    page.locator(f"[data-ranking={key}]").click()
    entry = page.locator("#ranking-dialog-list > li", has_text=name)
    figure = entry.locator(".ranking-value").inner_text().strip()
    entry.locator("button").click()
    return figure


def test_a_panel_opened_from_an_airport_or_country_totals_that_entrys_share(open_passport):
    """The panel's total is the figure of the entry it was opened from, half of each flight
    per end, while each row still shows its flight whole."""
    rows = [
        *one_flight("JFK"),
        *one_flight("MAN", flight_number="2", emissions_kg_actual="600"),
        *one_flight("XXX", flight_number="3", emissions_kg_actual="200"),
    ]
    page = open_passport(rows)
    total = page.locator("#flight-panel-total")

    figure = open_entry(page, "airports", "LHR")
    assert figure == "900 kg"  # half of 1,000, 600 and 200
    expect(total).to_have_text("900 kg CO₂e")
    expect(page.locator("#flight-panel-count")).to_have_text("3 flights")
    close_panel(page)
    page.keyboard.press("Escape")

    # The UK has LHR's three flights at one end each and MAN's both ends: 900 + 300 kg.
    assert open_entry(page, "countries", "United Kingdom") == "1.2 t"
    expect(total).to_have_text("1.2 t CO₂e")
    close_panel(page)
    page.keyboard.press("Escape")

    assert open_entry(page, "countries", "Unknown") == "100 kg"  # half of XXX's 200
    expect(total).to_have_text("100 kg CO₂e")
    close_panel(page)
    page.keyboard.press("Escape")

    assert open_entry(page, "airports", "MAN") == "300 kg"
    expect(total).to_have_text("300 kg CO₂e")


# -- HTML bars -----------------------------------------------------------------


def test_the_keyboard_reaches_every_ranking_bar_and_no_segment(open_passport):
    """The rankings were canvases, which take no focus (#164). Each row is a
    button now, and Escape on the panel it opens returns to it. A composition
    segment stays out of the tab order: its key's rows are the buttons."""
    page = open_passport()
    for key in ["airports", "countries", "routes", "carriers", "aircraft", "flights"]:
        page.locator(f"[data-ranking={key}]").focus()
        rows = page.locator(f"#{key} .ranking-row")
        for index in range(rows.count()):
            page.keyboard.press("Tab")
            expect(rows.nth(index)).to_be_focused()
    page.keyboard.press("Enter")
    expect(page.locator("#flight-panel")).to_be_visible()
    expect(page.locator(".chart-tooltip")).to_be_hidden()
    close_panel(page)
    expect(page.locator("#flights .ranking-row").last).to_be_focused()

    segments = page.locator(".composition-segment")
    assert segments.count() == 5
    assert segments.evaluate_all("els => els.every(el => el.tabIndex === -1)")
    segments.first.click()
    panel_says(page, "Economy", "3 flights")


def test_one_tooltip_follows_the_pointer_between_bars_charts_and_the_map(open_passport, page):
    """Each of them shows and hides the one tooltip. None may leave its own
    behind, or take down the tooltip of the one the pointer moved on to."""
    page.set_viewport_size(VIEWPORTS["whole"])
    page = open_passport()
    tip = page.locator(".chart-tooltip")
    title = tip.locator(".tooltip-title")
    stops = {
        "2026": lambda: hover(page, "trend-chart", 1),
        "JFK ↔ LHR": lambda: page.locator("#routes .ranking-row").first.hover(),
        "Business": lambda: page.locator("#cabins-chart > *").last.hover(),
        LHR: lambda: page.locator("#airports .ranking-row").first.hover(),
        CDG: lambda: airport(page, "CDG").hover(),
    }
    for start, first in stops.items():
        for end, second in stops.items():
            if start == end:
                continue
            first()
            expect(title).to_have_text(start)
            second()
            expect(title).to_have_text(end)
            assert tip.count() == 1
    page.locator("#hero-value").hover()
    expect(tip).to_be_hidden()

    # The keyboard leaving the map does not take down a bar's tooltip.
    page.locator("#route-map .airport[tabindex='0']").focus()
    expect(tip).to_be_visible()
    stops["JFK ↔ LHR"]()
    page.locator("#map-list").focus()
    expect(title).to_have_text("JFK ↔ LHR")
    expect(tip).to_be_visible()


def test_a_focused_bar_keeps_its_tooltip_when_focus_scrolls_the_page(open_passport, page):
    """Focus scrolls a bar into view, and a scroll hides the tooltip, so it is
    shown after that scroll. The reader's own scroll still hides it."""
    page.set_viewport_size(VIEWPORTS["desktop"])
    page = open_passport()
    page.locator("[data-ranking=aircraft]").evaluate("el => el.focus({ preventScroll: true })")
    page.keyboard.press("Tab")
    assert page.evaluate("scrollY") > 0
    assert tooltip_lines(page)[0] == "Unknown"
    page.mouse.wheel(0, -200)
    expect(page.locator(".chart-tooltip")).to_be_hidden()


def test_escape_never_has_to_choose_between_a_tooltip_and_a_dialog(open_passport, page):
    """Opening a dialog hides the tooltip, so one Escape closes the dialog
    rather than a tooltip left under it."""
    page.set_viewport_size(VIEWPORTS["whole"])
    page = open_passport()
    page.locator("#routes .ranking-row").first.hover()
    assert tooltip_lines(page)[0] == "JFK ↔ LHR"
    # Held still, so that only the dialog itself can have hidden the tooltip.
    hidden = page.evaluate(
        """() => {
          document.getElementById("ranking-dialog").showModal();
          return document.querySelector(".chart-tooltip").hidden;
        }"""
    )
    assert hidden
    page.keyboard.press("Escape")
    expect(page.locator("#ranking-dialog")).to_be_hidden()


def test_a_redraw_keeps_the_keyboard_s_entry_and_drops_a_stale_tooltip(open_passport, page):
    """A scheme change redraws every ranking, which replaces its rows: focus
    moves to the entry's new row, and no tooltip describes a row that went."""
    page.set_viewport_size(VIEWPORTS["whole"])
    page.emulate_media(color_scheme="light")
    page = open_passport()
    page.locator("#routes .ranking-row").nth(1).focus()
    page.locator("#routes").evaluate("list => { list.firstElementChild.id = 'before'; }")
    page.emulate_media(color_scheme="dark")
    expect(page.locator("#before")).to_have_count(0)
    expect(page.locator("#routes .ranking-row").nth(1)).to_be_focused()

    # The same with the entry's panel open: closing it finds the new row.
    page.keyboard.press("Enter")
    expect(page.locator("#flight-panel")).to_be_visible()
    page.locator("#routes").evaluate("list => { list.firstElementChild.id = 'before'; }")
    page.emulate_media(color_scheme="light")
    expect(page.locator("#before")).to_have_count(0)
    close_panel(page)
    expect(page.locator("#routes .ranking-row").nth(1)).to_be_focused()

    page.locator("#routes .ranking-row").nth(1).blur()
    page.locator("#routes .ranking-row").first.hover()
    assert tooltip_lines(page)[0] == "JFK ↔ LHR"
    page.evaluate("() => { location.hash = 'driverMetric=distance'; }")
    expect(page.locator("#routes .ranking-label").first).to_have_text("CDG ↔ LHR")
    expect(page.locator(".chart-tooltip")).to_be_hidden()


def test_ranking_rows_leave_no_gap_for_the_pointer(open_passport, page):
    """The tooltip answers anywhere on a row, so rows touch, and their corners
    are square: a rounded one takes no pointer."""
    page.set_viewport_size(VIEWPORTS["desktop"])
    page = open_passport()
    missed = page.locator("#flights").evaluate(
        """list => {
          list.scrollIntoView({ block: "center" });
          const box = list.getBoundingClientRect();
          const missed = [];
          for (let y = Math.ceil(box.top) + 1; y < box.bottom - 1; y += 1) {
            for (const x of [box.left + 1, box.left + box.width / 2, box.right - 1]) {
              if (!document.elementFromPoint(x, y).closest(".ranking-row")) missed.push([x, y]);
            }
          }
          return missed;
        }"""
    )
    assert missed == []


def test_forced_colours_and_print_keep_the_bars_and_their_keys(open_passport, page):
    """Forced colours replace every background with the page's own, which left
    the bars blank and the chart's stacks one white. Print leaves backgrounds
    out unless told not to."""
    page.emulate_media(forced_colors="active", color_scheme="dark")
    page = open_passport()
    page.locator("#pattern-breakdown-tabs [data-value=cabin]").click()
    economy = "rgb(163, 224, 254)"
    for fill in [
        "#cabins-chart > *",
        "#cabins-legend .composition-swatch",
        "#pattern-legend .legend-swatch",
        "#airports .ranking-segment",
    ]:
        expect(page.locator(fill).first).to_have_css("background-color", economy)
        expect(page.locator(fill).first).to_have_css("print-color-adjust", "exact")
    fills = page.evaluate(
        "Chart.getChart('pattern-chart').data.datasets.map(set => set.backgroundColor)"
    )
    assert fills[0] == "#a3e0fe" and len(set(fills)) == 2


def test_a_tap_opens_a_ranking_row_and_shows_no_tooltip(browser, tmp_path):
    """A finger cannot hover: a tap opens the flights at once, on a row and a
    segment big enough for it."""
    output = render(fixture_rows(), tmp_path / "passport.html", NOW)
    context = browser.new_context(
        viewport=VIEWPORTS["mobile"], has_touch=True, is_mobile=True, locale="en-GB"
    )
    try:
        page = context.new_page()
        page.goto(output.as_uri())
        page.evaluate(
            """() => {
              window.tooltips = 0;
              const tip = document.querySelector(".chart-tooltip");
              new MutationObserver(() => { window.tooltips += 1; })
                .observe(tip, { attributes: true, childList: true });
            }"""
        )
        first = page.locator("#routes .ranking-row").first
        assert first.bounding_box()["height"] >= 44
        first.tap()
        panel_says(page, "JFK ↔ LHR", "2 flights")
        page.locator("#flight-panel-close").tap()
        expect(page.locator("#flight-panel")).to_be_hidden()

        segment = page.locator("#cabins-chart > *").first
        reach = segment.evaluate(
            """el => {
              el.scrollIntoView({ block: "center" });
              const box = el.getBoundingClientRect();
              const middle = box.top + box.height / 2;
              return [-21, 21].every(y =>
                document.elementFromPoint(box.left + box.width / 2, middle + y) === el);
            }"""
        )
        assert reach
        segment.tap()
        panel_says(page, "Economy", "3 flights")
        close_panel(page)
        # A finger that moves on its way to a scroll is not hovering either.
        first.dispatch_event("pointermove", {"pointerType": "touch"})
        assert page.evaluate("window.tooltips") == 0
    finally:
        context.close()


# -- a bar's figures in its panel ----------------------------------------------


def panel_figures(page: Page) -> list[str]:
    """The share and averages in the open panel's heading."""
    expect(page.locator("#flight-panel")).to_be_visible()
    return page.locator("#flight-panel-figures > span").all_inner_texts()


def test_a_panel_gives_the_figures_of_its_bar_s_tooltip(open_passport, page):
    """A tap opens the panel and never shows the tooltip, so its share and
    averages were out of reach on a touch screen (#165)."""
    page.set_viewport_size(VIEWPORTS["whole"])
    page = open_passport()
    for key in ["airports", "countries", "routes", "carriers", "aircraft", "flights"]:
        for bar in page.locator(f"#{key} .ranking-row").all():
            bar.hover()
            title, _, flights, *figures = tooltip_lines(page)
            assert flights.startswith("Flight") and figures[0].startswith("Share of CO₂e "), title
            bar.click()
            assert panel_figures(page) == figures, title
            close_panel(page)
    for segment in page.locator(".composition-segment").all():
        segment.hover()
        title, _, share = tooltip_lines(page)
        segment.click()
        assert panel_figures(page)[0] == share.replace("Share", "Share of CO₂e"), title
        close_panel(page)


def test_a_panel_s_figures_do_not_depend_on_how_it_was_opened(open_passport, browser, tmp_path):
    page = open_passport()
    figures = ["Share of CO₂e 96.7%", "Per km 158 g/km", "Per hour 118.6 kg/hr"]
    page.locator("#routes .ranking-row").first.press("Enter")
    assert panel_figures(page) == figures
    close_panel(page)
    route(page, "JFK ↔ LHR").dispatch_event("click")
    assert panel_figures(page) == figures

    context = browser.new_context(
        viewport=VIEWPORTS["narrow"], has_touch=True, is_mobile=True, locale="en-GB"
    )
    try:
        phone = context.new_page()
        phone.goto(render(fixture_rows(), tmp_path / "phone.html", NOW).as_uri())
        phone.locator("#routes .ranking-row").first.tap()
        assert panel_figures(phone) == figures
        top = phone.locator(".panel-top")
        assert top.evaluate("el => el.scrollWidth <= el.clientWidth")
    finally:
        context.close()


def test_a_panel_with_no_single_share_gives_no_figures(open_passport):
    """All flights, a quality count, a key entry over every year, and a flight
    outside the chosen year are no part of the period's total."""
    page = open_passport()
    figures = page.locator("#flight-panel-figures")
    flight = "flight:2025-05-10.LHR-JFK"
    for view, shown in [
        (f"panel={flight}", True),
        ("panel=all:", False),
        ("panel=quality:cabin:known", False),
        ("panel=trend.cabin:Economy", False),
        (f"year=2026&panel={flight}", False),
        ("year=2025&panel=cabin:Business", True),
    ]:
        page.evaluate("view => { location.hash = view; }", view)
        expect(page.locator("#flight-panel")).to_be_visible()
        expect(figures).to_be_visible(visible=shown)
        close_panel(page)


# -- printing ------------------------------------------------------------------

# The width of A4 and of US Letter inside the page margin, in CSS pixels, and
# the height of Letter, the shorter of the two.
PAPER_WIDTHS = {"a4": 718, "letter": 740}
PAPER_HEIGHT = 980

# How the charts and the map were last drawn.
DRAWN = """() => ({
  charts: ["trend-chart", "pattern-chart"].map(id => {
    const chart = Chart.getChart(id);
    return [chart.width, chart.height, chart.options.scales.x.ticks.color];
  }),
  map: document.querySelector("#route-map").getAttribute("viewBox"),
})"""


def busy_rows() -> list[dict]:
    """Enough for a year picker that scrolls, and six bars in every ranking."""
    stops = ["JFK", "CDG", "SIN", "SYD", "HND", "DXB", "GRU"]
    cabins = ["economy", "premium_economy", "business", "first"]
    return [
        row(
            flight_date=f"{2005 + index // 3}-{1 + index % 12:02d}-10",
            origin="LHR",
            destination=stops[index % 7],
            departure_time=f"{2005 + index // 3}-{1 + index % 12:02d}-10T10:00:00+00:00",
            arrival_time=f"{2005 + index // 3}-{1 + index % 12:02d}-10T18:00:00+00:00",
            carrier_code=["BA", "AF", "SQ", "QF", "JL", "EK"][index % 6],
            aircraft_type=f"Airbus A3{index % 6}0",
            cabin_class_known=cabins[index % 4],
            flight_reason=["business", "leisure", ""][index % 3],
            emissions_kg_actual=str(500 + 40 * index),
        )
        for index in range(60)
    ]


def test_print_states_the_choices_as_text_and_leaves_the_controls_out(open_passport, page):
    page.emulate_media(color_scheme="dark")
    page = open_passport()
    page.locator("#periods [data-value='2026']").click()
    page.locator("#metric-tabs [data-value=distance]").click()
    page.locator("#pattern-tabs [data-value=weekday]").click()
    page.locator("#driver-tabs [data-value=cabin]").click()
    # An open list, and the panel open over it, are not printed.
    page.locator("[data-ranking=routes]").click()
    page.locator("#ranking-dialog-list .ranking-row").first.click()
    expect(page.locator("#flight-panel")).to_be_visible()
    page.emulate_media(media="print", color_scheme="dark")

    for group, name, choice in [
        ("#periods", "Reporting period", "2026"),
        ("#metric-tabs", "Headline measure", "Per km"),
        ("#trend-breakdown-tabs", "Break down annual impact", "Total"),
        ("#pattern-tabs", "Carbon impact grouping", "Weekday"),
        ("#driver-tabs", "Break down contributor rankings", "Cabin"),
    ]:
        control = page.locator(group)
        assert control.locator("button:visible").all_inner_texts() == [choice]
        shown = control.evaluate(
            "el => { const s = getComputedStyle(el, '::before'); return [s.display, s.content]; }"
        )
        assert shown[0] != "none" and name in shown[1], shown
    for gone in ["dialog", ".chart-tooltip", ".see-all", ".map-button", ".period-scroll"]:
        assert page.locator(f"{gone}:visible").count() == 0, gone
    expect(page.locator("h1")).to_have_css("color", "rgb(19, 32, 25)")
    expect(page.locator("main > section").first).to_have_css(
        "background-color", "rgb(255, 255, 255)"
    )


@pytest.mark.parametrize("width", PAPER_WIDTHS.values(), ids=PAPER_WIDTHS.keys())
def test_every_card_fits_a_printed_page(open_passport, page, width):
    """A card is kept whole, which holds only while it is no taller than the
    page. Every chart and label stays inside its card."""
    page = open_passport(busy_rows())
    for control in ["trend-breakdown", "pattern-breakdown", "driver"]:
        page.locator(f"#{control}-tabs [data-value=cabin]").click()
    page.evaluate("() => window.dispatchEvent(new Event('beforeprint'))")
    page.set_viewport_size({"width": width, "height": PAPER_HEIGHT})
    page.emulate_media(media="print")
    assert sideways_scroll(page) == 0
    cards = page.evaluate(
        """() => [...document.querySelectorAll("main > section")].map(card => {
          const box = card.getBoundingClientRect();
          const outside = [...card.querySelectorAll("*")].filter(el => {
            const own = el.getBoundingClientRect();
            return !el.closest("svg, .visually-hidden") && own.width &&
              (own.right > box.right || own.left < box.left);
          });
          return { height: box.height, whole: getComputedStyle(card).breakInside,
                   outside: outside.map(el => el.className || el.id || el.tagName) };
        })"""
    )
    assert len(cards) == 6
    for card in cards:
        assert card["whole"] == "avoid" and card["height"] <= PAPER_HEIGHT, cards
        assert card["outside"] == []


def test_printing_redraws_the_charts_for_paper_and_puts_them_back(open_passport, page):
    """The canvases and the map are drawn in script, at the screen's width and
    in its scheme, so they printed clipped, and in dark ink from dark mode."""
    page.set_viewport_size(VIEWPORTS["mobile"])
    page.emulate_media(color_scheme="dark")
    page = open_passport(busy_rows())
    page.locator("#periods [data-value='2006']").click()
    assert year_in_view(page, "2006")
    before = page.evaluate(DRAWN)
    page.evaluate(
        f"() => window.addEventListener('beforeprint', () => {{ window.printed = ({DRAWN})(); }})"
    )
    page.pdf(format="A4")
    printed = page.evaluate("() => window.printed")
    for width, _, ink in printed["charts"]:
        assert width == 650 and ink == "rgb(93, 105, 97)"  # the light --muted
    assert printed["map"].startswith("0 0 650 ")
    assert page.evaluate(DRAWN) == before
    assert year_in_view(page, "2006")


# The text each redraw of the yearly chart puts on its canvas from here on.
RECORD_LABELS = """() => {
  const { ctx } = Chart.getChart("trend-chart");
  const draw = ctx.fillText;
  window.drawn = [];
  ctx.fillText = function (text, ...rest) {
    window.drawn.push(text);
    draw.call(this, text, ...rest);
  };
}"""


@pytest.mark.parametrize("years", [6, 14, 20, 35])
def test_paper_names_every_year_and_its_total(open_passport, page, years):
    """Narrow columns leave out labels, which only the tooltip then gives, and
    paper has no tooltip."""
    named = range(2026 - years, 2026)
    rows = [
        row(
            flight_date=f"{year}-03-04",
            origin="LHR",
            destination="JFK",
            emissions_kg_actual=str(1100 + 600 * ((year * 7) % 20)),
        )
        for year in named
    ]
    totals = {f"{(1100 + 600 * ((year * 7) % 20)) / 1000:g} t" for year in named}
    page.set_viewport_size(VIEWPORTS["desktop"])
    page = open_passport(rows)
    page.evaluate(RECORD_LABELS)
    page.evaluate("() => window.dispatchEvent(new Event('beforeprint'))")
    page.evaluate("() => { window.drawn = []; Chart.getChart('trend-chart').draw(); }")
    drawn = page.evaluate("() => window.drawn")
    assert {str(year) for year in named} <= set(drawn)
    assert totals <= set(drawn)
    # Each year once and each total once, beside the axis's own figures.
    assert sum(text in totals for text in drawn) >= years


def test_a_chart_resized_while_printing_stays_sharp(open_passport, page):
    """The browser may resize a chart to the paper after it is redrawn for it."""
    page = open_passport()
    ratio = """() => {
      const chart = Chart.getChart("trend-chart");
      chart.resize();
      return chart.currentDevicePixelRatio;
    }"""
    screen = page.evaluate(ratio)
    page.evaluate("() => window.dispatchEvent(new Event('beforeprint'))")
    assert page.evaluate(ratio) == 3 != screen
    page.evaluate("() => window.dispatchEvent(new Event('afterprint'))")
    assert page.evaluate(ratio) == screen


def test_printing_an_open_airport_panel_keeps_the_keyboard_s_place(open_passport, page):
    """Printing redraws the map, which replaces the airport that opened it."""
    page = open_passport()
    airport(page, "CDG").focus()
    page.keyboard.press("Enter")  # shows its routes
    page.keyboard.press("Enter")  # opens its flights
    expect(page.locator("#flight-panel")).to_be_visible()
    page.pdf(format="A4")
    close_panel(page)
    expect(airport(page, "CDG")).to_be_focused()


@pytest.mark.parametrize("redraw", ["print", "scheme"])
def test_a_redraw_keeps_the_keyboard_s_place_in_a_legend(open_passport, page, redraw):
    """Both replace the legend's buttons, and closing a panel leaves the
    keyboard on the one that opened it."""
    page.emulate_media(color_scheme="light")
    page = open_passport()
    page.locator("#pattern-breakdown-tabs [data-value=cabin]").click()
    entry = page.locator("#pattern-legend button").nth(1)
    entry.focus()
    entry.evaluate("el => { el.dataset.before = ''; }")
    if redraw == "print":
        page.pdf(format="A4")
    else:
        page.emulate_media(color_scheme="dark")
    expect(page.locator("#pattern-legend [data-before]")).to_have_count(0)
    expect(entry).to_be_focused()
