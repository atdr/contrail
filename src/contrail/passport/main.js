// State, controls and the render loop. Every control writes through
// setState(), and setState() redraws whatever reads the keys that changed.
(() => {
  "use strict";

  const {
    LAST_12_MONTHS,
    periodName,
    inPeriod,
    formatNumber,
    formatChange,
    pct,
    formatKg,
    formatMassText,
    formatDate,
    MONTHS,
    WEEKDAYS,
    monthOf,
    weekdayOf,
    monthName,
    weekdayName,
    countryName,
    countryFlag,
    routeName,
    airportLabel,
    carrierLabel,
    flightTags,
  } = Passport.format;
  const {
    QUALITY,
    sum,
    withEmissions,
    completed,
    upcoming,
    pricedCompleted,
    scoped,
    previous12Months,
    metricRows,
    aggregateBy,
    rankAll,
    categoryTotals,
    breakdownCategories,
    rankForMetric,
    patternBuckets,
    yearSeries,
    extremes,
  } = Passport.aggregate;
  const charts = Passport.charts;
  const map = Passport.map;
  const panel = Passport.panel;

  const $ = (id) => document.getElementById(id);
  // The payload and the land, set by start() once both are read.
  let data;
  let world;
  let flightsById;

  // Each key but `panel` is a segmented control: a button with
  // data-control="<key>" and data-value="<value>" sets it. `year` is a
  // calendar year, LAST_12_MONTHS, or null for all time. `panel` is the open
  // flight panel's filter key, or null.
  const DEFAULTS = {
    year: null,
    metric: "total",
    pattern: "month",
    trendBreakdown: "total",
    patternBreakdown: "total",
    driverBreakdown: "total",
    driverMetric: "total",
    networkMetric: "total",
    panel: null,
  };
  const state = { ...DEFAULTS };
  const parseYear = (value) => (value === LAST_12_MONTHS ? value : Number(value));
  const parseValue = { year: (value) => (value === "all" ? null : parseYear(value)) };
  const controlValue = (value) => (value === null ? "all" : String(value));

  // The periods to choose from besides all time. With no dated flight there
  // is no year to show, and nothing in the last 12 months either.
  const periods = () => (data.years.length ? [LAST_12_MONTHS, ...data.years] : []);
  const generatedOn = () => data.meta.generatedAt.slice(0, 10);
  const inScope = (period) => scoped(data.flights, period, generatedOn());

  // What each state key may hold, for reading the URL hash: a hash is typed
  // or pasted by hand, so anything else in it is ignored.
  const MEASURES = ["total", "distance", "duration"];
  const BREAKDOWNS = ["total", "cabin", "reason"];
  const ALLOWED = {
    year: (value) => periods().includes(parseYear(value)),
    metric: (value) => MEASURES.includes(value),
    pattern: (value) => ["month", "weekday"].includes(value),
    trendBreakdown: (value) => BREAKDOWNS.includes(value),
    patternBreakdown: (value) => BREAKDOWNS.includes(value),
    driverBreakdown: (value) => BREAKDOWNS.includes(value),
    driverMetric: (value) => MEASURES.includes(value),
    networkMetric: (value) => MEASURES.includes(value),
    panel: (value) => panel.describe(value) !== null,
  };

  // The data behind each ranking's "See all" dialog, as last drawn.
  const rankingData = new Map();

  // What a figure per km or per hour lacks where no flight has it.
  const NEEDS = { distance: "Needs airport locations", duration: "Needs scheduled times" };

  // Show `message` in place of what `container`, a section or one ranking,
  // holds under its heading, or bring that back when there is none. Returns
  // whether it is empty, so the caller can leave its charts undrawn: they
  // keep their last size and data until there is something to draw again.
  function showEmpty(container, message) {
    let note = container.querySelector(":scope > .empty");
    if (!note) {
      note = document.createElement("p");
      note.className = "empty";
      container.firstElementChild.after(note);
    }
    note.textContent = message || "";
    container.classList.toggle("is-empty", Boolean(message));
    return Boolean(message);
  }

  const sectionOf = (headingId) => $(headingId).closest("section");

  // Why a period has no completed flights, or none with an estimate, for the
  // sections drawn from those alone. Null where it has some.
  function noneCompleted(rows) {
    if (completed(rows).length) return null;
    return state.year === null
      ? "No completed flights yet"
      : `No completed flights ${inPeriod(state.year)}`;
  }

  function noneEstimated(rows) {
    if (pricedCompleted(rows).length) return null;
    const period = state.year === null ? "" : ` ${inPeriod(state.year)}`;
    return noneCompleted(rows) || `No completed flight${period} has an estimate`;
  }

  // The headline figure for `metric` over `rows`: total kg, g per km or kg
  // per hour, or null where no flight carries what it needs.
  function headline(rows, metric) {
    if (metric === "distance") {
      const measured = metricRows(rows, "distanceKm");
      const km = sum(measured, "distanceKm");
      return km ? (sum(measured, "kg") * 1000) / km : null;
    }
    if (metric === "duration") {
      const measured = metricRows(rows, "durationHours");
      const hours = sum(measured, "durationHours");
      return hours ? sum(measured, "kg") / hours : null;
    }
    const priced = pricedCompleted(rows);
    return priced.length ? sum(priced, "kg") : null;
  }

  // "+12% vs 2024" for the chosen year against the one before, or "" when
  // all time is chosen or either period lacks the figure. The year the page
  // was generated in is still in progress, so its total is compared with
  // the previous year up to the same day ("vs 2025 to date"): against a
  // whole year, every year in progress would read as a fall. Per km and
  // per hour are rates, fair to compare whole year with part year. The last
  // 12 months are compared with the 12 before them.
  function periodOnPeriod(rows) {
    if (state.year === null) return "";
    const generated = generatedOn();
    const trailing = state.year === LAST_12_MONTHS;
    const previous = state.year - 1;
    const toDate = state.metric === "total" && Number(generated.slice(0, 4)) === state.year;
    const against = trailing ? "the 12 months before" : `${previous}${toDate ? " to date" : ""}`;
    const earlier = trailing
      ? previous12Months(data.flights, generated)
      : inScope(previous).filter((flight) => !toDate || flight.date.slice(5) <= generated.slice(5));
    const before = headline(earlier, state.metric);
    const now = headline(rows, state.metric);
    if (!before || now === null) return "";
    return ` · ${formatChange((now - before) / before)} vs ${against}`;
  }

  // What the total covers: a completed flight with no figure adds nothing to
  // it, so the sentence says how many of those there are.
  function emissionsContext(flown, priced) {
    const flights = `${formatNumber(flown)} completed flight${flown === 1 ? "" : "s"}`;
    const missing = flown - priced;
    if (!missing) return `Passenger emissions across ${flights}`;
    if (!priced) {
      return flown === 1
        ? "No estimate for the completed flight"
        : `No estimate for any of ${flights}`;
    }
    return `Passenger emissions across ${formatNumber(priced)} of ${flights}; ${formatNumber(missing)} ${missing === 1 ? "has" : "have"} no estimate`;
  }

  // With nothing flown, what there is instead: the flights still to come.
  function upcomingContext(rows) {
    const booked = upcoming(rows);
    const priced = withEmissions(booked);
    if (!data.flights.length) {
      return "The log has no flights yet. Add some, then regenerate your Passport.";
    }
    if (!booked.length) {
      return data.years.length
        ? `No flights ${inPeriod(state.year)}`
        : "No flight in the log has a date";
    }
    const flights = `${formatNumber(booked.length)} upcoming flight${booked.length === 1 ? "" : "s"}`;
    if (!priced.length) return `${flights}, with no estimate`;
    const some = priced.length < booked.length ? `${formatNumber(priced.length)} of them ` : "";
    return `${flights}, ${some}estimated at ${formatMassText(sum(priced, "kg"))} CO₂e`;
  }

  function renderHero(rows) {
    const completedRows = completed(rows);
    const priced = withEmissions(completedRows);
    const booked = upcoming(rows);
    const planned = withEmissions(booked);
    const distanceRows = metricRows(rows, "distanceKm");
    const durationRows = metricRows(rows, "durationHours");
    const allDistanceRows = completedRows.filter((flight) => flight.distanceKm !== null);
    const allDurationRows = completedRows.filter((flight) => flight.durationHours !== null);
    const totalKg = sum(priced, "kg");
    const distanceKm = sum(distanceRows, "distanceKm");
    const durationHours = sum(durationRows, "durationHours");

    let value;
    let context;
    if (!completedRows.length) {
      value = "No completed flights";
      context = upcomingContext(rows);
    } else if (!priced.length) {
      value = "Not available";
      context = emissionsContext(completedRows.length, 0);
    } else if (state.metric === "distance") {
      value = distanceKm
        ? `${formatNumber((sum(distanceRows, "kg") * 1000) / distanceKm, 1)} <small>g CO₂e / passenger-km</small>`
        : NEEDS.distance;
      context = "Weighted intensity using one consistent great-circle distance method";
    } else if (state.metric === "duration") {
      value = durationHours
        ? `${formatNumber(sum(durationRows, "kg") / durationHours, 1)} <small>kg CO₂e / block hour</small>`
        : NEEDS.duration;
      context = "Weighted intensity using scheduled gate-to-gate time";
    } else {
      value = formatKg(totalKg);
      context = emissionsContext(completedRows.length, priced.length);
    }

    $("hero-value").innerHTML = value;
    $("hero-value").classList.toggle("is-text", !value.includes("<small>"));
    $("hero-context").textContent = `${context}${periodOnPeriod(rows)}`;
    $("flight-count").textContent = formatNumber(completedRows.length);
    // Nothing flown is a true 0 km and 0 h; flights lacking either are not.
    $("distance-total").textContent =
      allDistanceRows.length || !completedRows.length
        ? `${formatNumber(sum(allDistanceRows, "distanceKm"))} km`
        : "Not available";
    $("duration-total").textContent =
      allDurationRows.length || !completedRows.length
        ? `${formatNumber(sum(allDurationRows, "durationHours"), 1)} h`
        : NEEDS.duration;
    $("planned-total").innerHTML =
      booked.length && !planned.length ? "No estimate" : formatKg(sum(planned, "kg"));
    // Any script's digits: figures are written in the reader's locale.
    document.querySelectorAll(".summary-item strong").forEach((tile) => {
      tile.classList.toggle("is-text", !/\p{Nd}/u.test(tile.textContent));
    });
  }

  function renderTrend(rows) {
    const series = yearSeries(data.flights, data.years);
    const nothing = !data.flights.length
      ? "No flights in the log yet"
      : series.length
        ? `No ${withEmissions(data.flights).length ? "dated " : ""}flight in the log has an estimate`
        : "No flight in the log has a date";
    const charted = series.some((item) => withEmissions(item.rows).length);
    if (showEmpty(sectionOf("trend-heading"), charted ? null : nothing)) return;
    const categories = breakdownCategories(withEmissions(data.flights), state.trendBreakdown);
    // A click on a year chooses it; a click on the chosen year goes back to
    // all time. The last 12 months are no one bar, so they dim none.
    const trailing = state.year === LAST_12_MONTHS;
    const chosenYear = trailing ? null : state.year;
    charts.trend(series, categories, state.trendBreakdown, chosenYear, (year) =>
      setState({ year: state.year === year ? null : year }),
    );
    charts.legend("trend-legend", state.trendBreakdown, categories, {
      upcoming: series.some((item) => item.planned),
      scope: "trend.",
    });

    // With no year chosen, the tile reads the newest year anything was flown
    // in: a year holding only bookings would read zero.
    const current = trailing
      ? {
          rows,
          completed: sum(pricedCompleted(rows), "kg"),
          planned: sum(withEmissions(upcoming(rows)), "kg"),
        }
      : state.year
        ? series.find((item) => item.year === state.year)
        : series.findLast((item) => withEmissions(completed(item.rows)).length) || series.at(-1);
    const trendUnit = Math.max(current.completed, current.planned) >= 1000 ? "t" : "kg";
    const unpriced = completed(current.rows).length && !pricedCompleted(current.rows).length;
    $("trend-note-label").textContent = state.year
      ? `${periodName(state.year)}, completed`
      : "Latest year, completed";
    $("trend-note-value").innerHTML = unpriced
      ? "No estimate"
      : formatKg(current.completed, trendUnit);
    const booked = upcoming(current.rows).length;
    const planned = withEmissions(upcoming(current.rows)).length;
    const some = planned < booked ? `${formatNumber(planned)} of ${formatNumber(booked)} ` : "";
    $("trend-note-copy").textContent = planned
      ? `Plus ${formatMassText(current.planned, trendUnit)} CO₂e from ${some}upcoming flights.`
      : booked
        ? `No estimate for ${formatNumber(booked)} upcoming flight${booked === 1 ? "" : "s"}.`
        : trailing
          ? `Up to ${formatDate(generatedOn())}.`
          : "No upcoming impact remains in this period.";
  }

  // Draw a ranking's top six and keep the whole list for its dialog.
  // `periodKg` is the period's completed CO2e, what each entry's share in
  // its tooltip is of. `kind` is the flight panel filter an entry opens.
  function showRanking(key, title, entries, breakdown, metric, periodKg, kind) {
    rankingData.set(key, { title, entries, breakdown, metric, periodKg, kind });
    if (!showEmpty($(key).closest(".ranking"), entries.length ? null : NEEDS[metric])) {
      charts.rankingList(key, entries.slice(0, 6), breakdown, metric, periodKg, kind, {
        compact: true,
      });
    }
    // Shown for a short ranking too: the dialog writes out what the card
    // leaves to a tooltip, which a touch screen never shows.
    document.querySelector(`[data-ranking="${key}"]`).hidden = entries.length === 0;
  }

  function renderPatterns(rows) {
    if (showEmpty(sectionOf("patterns-heading"), noneEstimated(rows))) return;
    const buckets = patternBuckets(rows, state.pattern, state.patternBreakdown);
    charts.pattern(buckets, state.patternBreakdown, state.pattern);
    charts.legend("pattern-legend", state.patternBreakdown, buckets.categories);
    const periodKg = sum(pricedCompleted(rows), "kg");

    // The chart's columns as a list of buttons in calendar order, behind a
    // See all as the rankings have: the canvas cannot take focus, so this
    // is the keyboard's way to a month's or a weekday's flights.
    const months = state.pattern === "month";
    const periodOf = months ? monthOf : weekdayOf;
    const byPeriod = new Map(
      aggregateBy(rows, (flight) => [flight.date ? periodOf(flight.date) : null]).map((entry) => [
        entry.value,
        entry,
      ]),
    );
    const periodEntries = (months ? MONTHS : WEEKDAYS)
      .filter((label) => byPeriod.has(label))
      .map((label) => ({
        ...byPeriod.get(label),
        label: (months ? monthName : weekdayName)(label),
      }));
    rankingData.set("pattern", {
      title: months ? "All months" : "All weekdays",
      entries: periodEntries,
      breakdown: state.patternBreakdown,
      metric: "total",
      periodKg,
      kind: state.pattern,
      numbered: false,
    });
    const periodsButton = document.querySelector('[data-ranking="pattern"]');
    periodsButton.hidden = periodEntries.length === 0;
    periodsButton.setAttribute("aria-label", months ? "See all months" : "See all weekdays");

    // A flight's CO2e is split equally between its two ends, so the entries
    // add up to the period's total: a rank by one label, as a month is, takes
    // the flight whole, but a connection ranking would count it twice.
    const airportEntries = aggregateBy(rows, (flight) => [flight.origin, flight.destination], {
      split: true,
    }).map((entry) => ({
      ...entry,
      // The chart draws the short code. Its tooltip and See all add the name.
      title: airportLabel(data.flights, entry.value),
    }));
    const countryEntries = aggregateBy(
      rows,
      (flight) => [flight.start?.country, flight.end?.country],
      { split: true },
    ).map((entry) => ({
      ...entry,
      // The card shows the name alone: Windows has no flag emoji and shows
      // two letters instead. The flag rides along for the See all list, which
      // has the room, so a missing glyph costs nothing there.
      label: countryName(entry.label),
      flag: countryFlag(entry.label),
    }));
    // The connection rankings sort by their own measure: a control beside
    // them, as each chart's controls are, rather than the drivers' one a
    // section further down that would change them out of sight.
    showRanking(
      "airports",
      "All airport connections",
      rankForMetric(airportEntries, state.networkMetric),
      state.patternBreakdown,
      state.networkMetric,
      periodKg,
      "airport",
    );
    showRanking(
      "countries",
      "All country connections",
      rankForMetric(countryEntries, state.networkMetric),
      state.patternBreakdown,
      state.networkMetric,
      periodKg,
      "country",
    );
  }

  function renderExtreme(id, label, item, formatter, needs) {
    const target = $(id);
    target.replaceChildren();
    const heading = document.createElement("span");
    heading.textContent = label;
    target.append(heading);
    if (!item) {
      const empty = document.createElement("p");
      empty.textContent = needs;
      target.append(empty);
      return;
    }
    const [flight, value] = item;
    // The route is a button stretched over the whole card, so the card opens
    // the flight while its content stays text a card can hold.
    const route = document.createElement("strong");
    const open = document.createElement("button");
    open.type = "button";
    open.className = "card-open";
    open.dataset.openPanel = `flight:${flight.id}`;
    open.textContent = routeName(flight);
    route.append(open);
    const detail = document.createElement("p");
    detail.textContent = `${formatter(value)} · ${flight.flight || "Flight unknown"} · ${flight.date ? formatDate(flight.date) : "Date unknown"}`;
    target.append(route, detail, flightTags(flight));
  }

  function renderExtremes(rows) {
    if (showEmpty(sectionOf("extremes-heading"), noneEstimated(rows))) return;
    const { total, distance, duration } = extremes(rows);
    const mass = (value) => `${formatMassText(value)} CO₂e`;
    const perKm = (value) => `${formatNumber(value, 1)} g CO₂e / passenger-km`;
    const perHour = (value) => `${formatNumber(value, 1)} kg CO₂e / block hour`;
    renderExtreme("lightest-total", "Lightest", total[0], mass);
    renderExtreme("heaviest-total", "Heaviest", total.at(-1), mass);
    renderExtreme("lightest-distance", "Lightest", distance[0], perKm, NEEDS.distance);
    renderExtreme("heaviest-distance", "Heaviest", distance.at(-1), perKm, NEEDS.distance);
    renderExtreme("lightest-duration", "Lightest", duration[0], perHour, NEEDS.duration);
    renderExtreme("heaviest-duration", "Heaviest", duration.at(-1), perHour, NEEDS.duration);
  }

  function renderRankings(rows) {
    if (showEmpty(sectionOf("drivers-heading"), noneEstimated(rows))) return;
    const priced = pricedCompleted(rows);
    charts.composition("cabins", categoryTotals(priced, "cabin"), "cabin");
    charts.composition("reasons", categoryTotals(priced, "reason"), "reason");
    charts.legend(
      "driver-legend",
      state.driverBreakdown,
      breakdownCategories(priced, state.driverBreakdown),
    );
    // Each ranking groups by the value its panel filter matches, then names
    // the entry for display.
    const flightLabel = (row) =>
      `${row.flight || "Unknown"} · ${row.origin || "?"}–${row.destination || "?"} · ${row.date ? formatDate(row.date) : "date unknown"}`;
    [
      ["routes", "All routes", "route", (row) => row.route],
      [
        "carriers",
        "All operating airlines",
        "carrier",
        (row) => row.carrier,
        (code) => carrierLabel(data.flights, code),
      ],
      ["aircraft", "All aircraft", "aircraft", (row) => row.aircraft],
      [
        "flights",
        "All flights by impact",
        "flight",
        (row) => row.id,
        (id) => flightLabel(flightsById.get(id)),
      ],
    ].forEach(([key, title, kind, keyer, name]) => {
      const entries = rankAll(rows, keyer).map((entry) =>
        name ? { ...entry, label: name(entry.value) } : entry,
      );
      showRanking(
        key,
        title,
        rankForMetric(entries, state.driverMetric),
        state.driverBreakdown,
        state.driverMetric,
        sum(pricedCompleted(rows), "kg"),
        kind,
      );
    });
  }

  function renderQuality(rows) {
    const done = completed(rows);
    showEmpty(sectionOf("quality-heading"), noneCompleted(rows));
    const count = (key) => done.filter(QUALITY[key].test).length;
    const airports = new Set(
      done.flatMap((flight) => [flight.origin, flight.destination]).filter(Boolean),
    );
    const countries = new Set(
      done.flatMap((flight) => [flight.start?.country, flight.end?.country]).filter(Boolean),
    );
    $("quality-total").textContent = formatNumber(done.length);
    // Each count is a button opening its bucket, from the same table.
    document.querySelectorAll(".quality-part").forEach((button) => {
      const value = count(button.dataset.openPanel.slice("quality:".length));
      button.querySelector("strong").textContent = `${value} · ${pct(value, done.length)}%`;
    });
    // Totals that add up two kinds of figure say so; one kind needs no note.
    const kinds = ["included", "excluded"].map((kind) => [kind, count(`pollutants:${kind}`)]);
    kinds.forEach(([kind, value]) => {
      const button = $(`pollutants-${kind}`);
      button.textContent = `${formatNumber(value)} flight${value === 1 ? "" : "s"}`;
      // Read out of its sentence, a bare count does not say which kind it is.
      const { label } = QUALITY[`pollutants:${kind}`];
      button.setAttribute("aria-label", `${button.textContent}, ${label.toLowerCase()}`);
    });
    $("pollutants-notice").hidden = kinds.some(([, value]) => value === 0);
    $("airport-count").textContent = String(airports.size);
    $("country-count").textContent = String(countries.size);
    const assumed = count("cabin:assumed");
    $("methodology").textContent =
      `Impact figures are per passenger. Distance intensity uses ${data.meta.distanceMethod}. Time intensity uses ${data.meta.durationMethod}. ${assumed ? `${assumed} flight${assumed === 1 ? "" : "s"} without cabin data ${assumed === 1 ? "is" : "are"} shown as Economy in charts.` : done.length ? "Every flight has cabin data." : ""} Missing values are never extrapolated.`;
  }

  // Each section, in page order, with the state keys it reads. A section is
  // redrawn when one of its keys changes; the first render draws them all.
  const SECTIONS = [
    { draw: renderHero, reads: ["year", "metric"] },
    { draw: map.render, reads: ["year"] },
    { draw: renderTrend, reads: ["year", "trendBreakdown"] },
    { draw: renderPatterns, reads: ["year", "pattern", "patternBreakdown", "networkMetric"] },
    { draw: renderExtremes, reads: ["year"] },
    { draw: renderRankings, reads: ["year", "driverBreakdown", "driverMetric"] },
    { draw: renderQuality, reads: ["year"] },
    { draw: renderPanel, reads: ["year", "panel"] },
  ];

  // The element a panel was opened from, which gets focus back on close.
  let panelOpener = null;

  function renderPanel(rows) {
    if (state.panel === null) {
      panel.hide();
      return;
    }
    // A key that names nothing in this file closes rather than shows empty.
    if (!panel.show(state.panel, rows, state.year, panelOpener)) state.panel = null;
    panelOpener = null;
  }

  function openPanel(key, opener = null) {
    panelOpener = opener;
    setState({ panel: key });
  }

  // The view in the URL hash, so a reload or a shared link keeps it. Only
  // what differs from the default is written; replaceState, so the back
  // button leaves the page rather than stepping through every click.
  function writeHash() {
    const params = new URLSearchParams();
    Object.keys(DEFAULTS).forEach((key) => {
      if (state[key] === DEFAULTS[key]) return;
      // A flight with no stable identity opens here but is not linked to.
      if (key === "panel" && !panel.linkable(state.panel)) return;
      params.set(key, String(state[key]));
    });
    const hash = params.toString();
    try {
      history.replaceState(null, "", hash ? `#${hash}` : `${location.pathname}${location.search}`);
    } catch {
      // A sandboxed frame may refuse; the view simply is not kept.
    }
  }

  function readHash() {
    const patch = {};
    let params;
    try {
      params = new URLSearchParams(location.hash.slice(1));
    } catch {
      return patch;
    }
    Object.keys(DEFAULTS).forEach((key) => {
      const value = params.get(key);
      if (value === null || !ALLOWED[key](value)) return;
      patch[key] = key === "year" ? parseYear(value) : value;
    });
    return patch;
  }

  function syncControls() {
    document.querySelectorAll("button[data-control]").forEach((button) => {
      const { control, value } = button.dataset;
      button.setAttribute("aria-pressed", String(value === controlValue(state[control])));
    });
  }

  function render(changed = null) {
    syncControls();
    const rows = inScope(state.year);
    SECTIONS.forEach(({ draw, reads }) => {
      if (!changed || reads.some((key) => changed.has(key))) draw(rows);
    });
  }

  // A redraw nobody asked for by a control, so focus can be on what it replaces.
  function redraw(changed) {
    const held = panel.placeOf(document.activeElement || document.body);
    render(changed);
    if (!held.element.isConnected) panel.returnTo(held)?.focus({ preventScroll: true });
  }

  function drawForPaper(on) {
    charts.setPaper(on);
    map.setPaper(on);
    redraw(new Set(["trendBreakdown", "patternBreakdown"]));
    // Paper shows only the chosen period, which leaves the row nothing to
    // scroll and takes it back to its start.
    if (!on) revealPeriod();
  }

  function setState(patch) {
    const changed = new Set(Object.keys(patch).filter((key) => state[key] !== patch[key]));
    Object.assign(state, patch);
    if (!changed.size) return;
    render(changed);
    if (changed.has("year")) revealPeriod();
    writeHash();
  }

  // Scrolls the period picker alone, never the page as scrollIntoView() may,
  // and only for a chosen period that is not wholly in view. It stops short of
  // the edge so the neighbouring one shows and the row reads as scrollable.
  function revealPeriod() {
    const nav = $("periods");
    const view = nav.getBoundingClientRect();
    const box = nav.querySelector('[aria-pressed="true"]').getBoundingClientRect();
    const peek = 48;
    if (box.left < view.left - 1) nav.scrollLeft += box.left - view.left - peek;
    else if (box.right > view.right + 1) nav.scrollLeft += box.right - view.right + peek;
  }

  function buildPeriods() {
    const nav = $("periods");
    [["All time", null], ...periods().map((period) => [periodName(period), period])].forEach(
      ([label, year]) => {
        const button = document.createElement("button");
        button.type = "button";
        button.textContent = label;
        button.dataset.control = "year";
        button.dataset.value = controlValue(year);
        button.setAttribute("aria-pressed", String(state.year === year));
        nav.append(button);
      },
    );
    const updateControls = () => {
      $("period-newer").disabled = nav.scrollLeft <= 1;
      $("period-older").disabled = nav.scrollLeft + nav.clientWidth >= nav.scrollWidth - 1;
    };
    // Read at each click, so a setting changed while the page is open counts.
    const page = (direction) => {
      const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      nav.scrollBy({
        left: direction * nav.clientWidth * 0.75,
        behavior: reduced ? "auto" : "smooth",
      });
    };
    $("period-newer").addEventListener("click", () => page(-1));
    $("period-older").addEventListener("click", () => page(1));
    nav.addEventListener("scroll", updateControls, { passive: true });
    window.addEventListener("resize", updateControls);
    requestAnimationFrame(updateControls);
    // Reports once the row is laid out, then only when its own size changes,
    // so a phone's toolbar resizing the window leaves a scrolled row alone.
    new ResizeObserver(revealPeriod).observe(nav);
  }

  function openRanking(key) {
    const ranking = rankingData.get(key);
    if (!ranking?.entries.length) return;
    const metric = ranking.metric || "total";
    const breakdown = ranking.breakdown || "total";
    const metricLabel =
      metric === "distance"
        ? "average CO₂e per km"
        : metric === "duration"
          ? "average CO₂e per hour"
          : "total CO₂e";
    const breakdownLabel = breakdown === "total" ? "" : ` by ${breakdown}`;
    $("ranking-dialog-title").textContent = `${ranking.title} · ${metricLabel}${breakdownLabel}`;
    charts.rankingList(
      "ranking-dialog-list",
      ranking.entries,
      breakdown,
      metric,
      ranking.periodKg,
      ranking.kind,
      { numbered: ranking.numbered !== false },
    );
    $("ranking-dialog").showModal();
    $("ranking-dialog-list").parentElement.scrollTop = 0;
  }

  // The map's See all: the routes it draws, those of the airport in focus
  // when there is one, as the buttons the map's lines cannot be.
  function openMapRoutes(iata) {
    const rows = inScope(state.year);
    const mapped = rows.filter(
      (flight) =>
        flight.start &&
        flight.end &&
        (!iata || flight.origin === iata || flight.destination === iata),
    );
    rankingData.set("map", {
      title: iata ? `Routes at ${iata}` : "All routes on the map",
      entries: rankAll(mapped, (flight) => flight.route),
      breakdown: "total",
      metric: "total",
      periodKg: sum(pricedCompleted(rows), "kg"),
      kind: "route",
    });
    openRanking("map");
  }

  // Draw the page from what read() returned, and only then wire the controls,
  // so nothing can redraw before there is anything to draw.
  function start([payload, land]) {
    data = Passport.aggregate.expand(payload);
    world = land;
    Passport.aggregate.assignIds(data.flights);
    flightsById = new Map(data.flights.map((flight) => [flight.id, flight]));

    // One listener for every segmented control, the period buttons included,
    // and one for everything that opens the flight panel.
    document.addEventListener("click", (event) => {
      const button = event.target.closest("button[data-control]");
      if (!button) return;
      const { control, value } = button.dataset;
      setState({ [control]: (parseValue[control] || String)(value) });
    });
    document.addEventListener("click", (event) => {
      const opener = event.target.closest("[data-open-panel]");
      if (opener) openPanel(opener.dataset.openPanel, opener);
    });

    document.querySelectorAll("[data-ranking]").forEach((button) => {
      button.addEventListener("click", () => openRanking(button.dataset.ranking));
    });
    $("ranking-dialog-close").addEventListener("click", () => $("ranking-dialog").close());
    $("ranking-dialog").addEventListener("click", (event) => {
      if (event.target === $("ranking-dialog")) $("ranking-dialog").close();
    });

    // Charts read their colours when drawn, so a scheme change while the page
    // is open redraws every section rather than leaving last scheme's ink.
    window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => redraw());

    // The browser tells the page as it prints and after. The colours and the
    // rest of the layout are the stylesheet's; this is what is drawn in script.
    window.addEventListener("beforeprint", () => drawForPaper(true));
    window.addEventListener("afterprint", () => drawForPaper(false));

    // A hash edited by hand, or a link followed within the page, applies too.
    window.addEventListener("hashchange", () => setState({ ...DEFAULTS, ...readHash() }));

    charts.onSelect(openPanel);
    map.setup(world, openPanel, openMapRoutes);
    panel.setup({ flights: data.flights, onClose: () => setState({ panel: null }) });
    // After the panel knows the flights, which a flight filter is checked
    // against, and before the period buttons are drawn pressed.
    Object.assign(state, readHash());
    buildPeriods();
    $("generated").textContent =
      `Generated ${new Date(data.meta.generatedAt).toLocaleString()} with contrail ${data.meta.contrailVersion}. It holds your flight history: keep it private.`;
    render();
  }

  // A standalone page holds its JSON inline. A site's elements are empty and
  // name the file beside the page that holds it instead, fetched over the
  // page's own origin. The data is revalidated on every load, since its URL
  // stays the same when it changes; the land's URL carries its version.
  function read(id) {
    const element = $(id);
    const source = element.dataset.src;
    if (!source) return Promise.resolve(JSON.parse(element.textContent));
    return fetch(source, { cache: id === "passport-data" ? "no-cache" : "default" }).then(
      (response) => {
        if (!response.ok) throw new Error(`${source}: HTTP ${response.status}`);
        return response.json();
      },
    );
  }

  // One path for both: a standalone page settles at once, a site after its
  // fetches. A site opened from disk cannot fetch at all, so say why the
  // page is empty rather than leave it blank.
  Promise.all([read("passport-data"), read("world-data")]).then(start, (error) => {
    $("generated").textContent =
      `Passport could not load its data (${error.message}). A Passport site has to be served over HTTP; to open one from disk, build the standalone format instead.`;
    throw error;
  });
})();
