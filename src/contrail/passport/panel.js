// The flight panel: one dialog listing the flights behind whatever was chosen,
// a bar, a key entry, a card, a count or a map route, with each flight's facts
// a click away. A filter is a string, "<kind>:<value>", so it can sit in
// state, in a data-open-panel attribute and in the URL hash alike. Every
// flight carries `id`, its index in the payload, which main.js assigns.
Passport.panel = (() => {
  "use strict";

  const {
    formatNumber,
    formatMassText,
    formatDate,
    formatDuration,
    periodName,
    MONTHS,
    WEEKDAYS,
    monthOf,
    weekdayOf,
    monthName,
    weekdayName,
    countryName,
    routeName,
    airportTitle,
    airportLabel,
    visualCategory,
    carrierLabel,
    UNKNOWN,
  } = Passport.format;
  const { QUALITY, completed, upcoming, pricedCompleted, sum, aggregateBy } = Passport.aggregate;

  const $ = (id) => document.getElementById(id);

  let flights = [];
  let byId = new Map();
  let onClose = () => {};

  const flightLabel = (flight) =>
    `${flight.flight || "Flight"} · ${routeName(flight)} · ${flight.date ? formatDate(flight.date) : "date unknown"}`;
  const flightAt = (value) => byId.get(value);

  // What each kind of filter is called, which flights it draws from, and
  // which of those it keeps. `pool` is "completed" unless stated, the flights
  // every chart counts; `scope` is "year", the chosen period, unless stated.
  // `valid` refuses a value no control could produce, so a hand-edited hash
  // opens nothing rather than an empty panel under an invented heading. A
  // kind without `valid` takes any non-empty value; `bare` kinds take none.
  // `figures` marks a part of the period's CO2e, whose share the heading gives.
  const KINDS = {
    route: { figures: true, eyebrow: "Route", match: (value) => (f) => f.route === value },
    airport: {
      figures: true,
      eyebrow: "Airport",
      label: (code) => airportLabel(flights, code),
      // A missing code is the Unknown entry the split rankings give its half.
      ends: (f) => [f.origin || UNKNOWN, f.destination || UNKNOWN],
      match: (value) => (f) =>
        (f.origin || UNKNOWN) === value || (f.destination || UNKNOWN) === value,
    },
    country: {
      figures: true,
      eyebrow: "Country",
      label: countryName,
      ends: (f) => [f.start?.country || UNKNOWN, f.end?.country || UNKNOWN],
      match: (value) => (f) =>
        (f.start?.country || UNKNOWN) === value || (f.end?.country || UNKNOWN) === value,
    },
    carrier: {
      figures: true,
      eyebrow: "Operating airline",
      label: (code) => carrierLabel(flights, code),
      match: (value) => (f) => f.carrier === value,
    },
    aircraft: { figures: true, eyebrow: "Aircraft", match: (value) => (f) => f.aircraft === value },
    cabin: {
      figures: true,
      eyebrow: "Cabin",
      match: (value) => (f) => visualCategory(f, "cabin") === value,
    },
    reason: {
      figures: true,
      eyebrow: "Reason",
      match: (value) => (f) => visualCategory(f, "reason") === value,
    },
    month: {
      figures: true,
      eyebrow: "Month",
      valid: (value) => MONTHS.includes(value),
      label: monthName,
      match: (value) => (f) => Boolean(f.date) && monthOf(f.date) === value,
    },
    weekday: {
      figures: true,
      eyebrow: "Weekday",
      valid: (value) => WEEKDAYS.includes(value),
      label: weekdayName,
      match: (value) => (f) => Boolean(f.date) && weekdayOf(f.date) === value,
    },
    year: {
      eyebrow: "Year",
      scope: "all",
      valid: (value) => /^\d{4}$/.test(value),
      match: (value) => (f) => f.year === Number(value),
    },
    quality: {
      eyebrow: "Estimate quality",
      valid: (value) => Object.hasOwn(QUALITY, value),
      label: (value) => QUALITY[value].label,
      match: (value) => QUALITY[value].test,
    },
    flight: {
      figures: true,
      eyebrow: "Flight",
      pool: "any",
      scope: "all",
      valid: (value) => Boolean(flightAt(value)),
      label: (value) => flightLabel(flightAt(value)),
      match: (value) => (f) => f === flightAt(value),
    },
    upcoming: {
      eyebrow: "Booked",
      pool: "upcoming",
      bare: true,
      label: () => "Upcoming flights",
      match: () => () => true,
    },
    all: {
      eyebrow: "Completed",
      bare: true,
      label: () => "All flights",
      match: () => () => true,
    },
  };

  // The annual trajectory charts every dated flight, flown and booked, in
  // every year, so its key opens its categories in that scope rather than
  // the chosen period's completed flights: "trend.cabin:Business". Only the
  // kinds its key can hold take the prefix.
  const TREND = "trend.";
  const TREND_KINDS = new Set(["cabin", "reason", "upcoming"]);
  function trendDefinition(kind) {
    const base = KINDS[kind];
    return {
      ...base,
      scope: "all",
      figures: false, // booked flights too, which no period's total counts
      pool: kind === "upcoming" ? "upcoming" : "dated",
      eyebrow: `${base.eyebrow} · all years, ${kind === "upcoming" ? "booked" : "flown and booked"}`,
    };
  }

  // The filter a key names, or null for one that names nothing.
  function describe(key) {
    if (typeof key !== "string" || key.length > 300) return null;
    const split = key.indexOf(":");
    if (split < 1) return null;
    let kind = key.slice(0, split);
    const value = key.slice(split + 1);
    const trend = kind.startsWith(TREND);
    if (trend) kind = kind.slice(TREND.length);
    if (!Object.hasOwn(KINDS, kind) || (trend && !TREND_KINDS.has(kind))) return null;
    const definition = trend ? trendDefinition(kind) : KINDS[kind];
    if (definition.bare ? value : definition.valid ? !definition.valid(value) : !value) return null;
    return {
      kind,
      value,
      definition,
      eyebrow: definition.eyebrow,
      label: definition.label ? definition.label(value) : value,
    };
  }

  function matching(filter, rows) {
    const { definition, value } = filter;
    const source = definition.scope === "all" ? flights : rows;
    const pool =
      definition.pool === "any"
        ? source
        : definition.pool === "upcoming"
          ? upcoming(source)
          : definition.pool === "dated"
            ? source.filter((flight) => flight.date)
            : completed(source);
    return pool.filter(definition.match(value));
  }

  const intensity = (f) => (f.kg !== null && f.distanceKm ? (f.kg * 1000) / f.distanceKm : null);
  const SOURCES = {
    exact: ["Exact", 0, "Exact TIM estimate"],
    typical_route_average: ["Route avg", 1, "Typical route average"],
    no_data: ["None", 2, "No estimate"],
    unparsed: ["None", 2, "No estimate"],
  };
  // A newer contrail may have written a kind this page does not know.
  const source = (f) => SOURCES[f.emissionsSource] || SOURCES.no_data;
  const dash = "—";
  // Table figures to one fixed decimal, so a column of them lines up.
  const tenths = new Intl.NumberFormat(undefined, {
    minimumFractionDigits: 1,
    maximumFractionDigits: 1,
  });

  // The table's columns. `value` is what a column sorts by, null last in
  // either direction; `first` the direction a first click sorts it;
  // `orders` names each direction for the phone's sort select, which is
  // built from this table so it offers every order the headings can;
  // `tie` is what equal values sort by, in the same direction.
  const COLUMNS = [
    {
      key: "date",
      label: "Date",
      first: "descending",
      orders: { descending: "Newest first", ascending: "Oldest first" },
      value: (f) => f.date,
      // The instant, not the wall time: two legs of one day can leave from
      // different time zones.
      tie: (f) => (f.departure ? Date.parse(f.departure) : null),
      text: (f) => (f.date ? formatDate(f.date) : "Date unknown"),
    },
    {
      key: "flight",
      label: "Flight",
      orders: { ascending: "Flight, A to Z", descending: "Flight, Z to A" },
      value: (f) => f.flight || null,
      text: (f) => f.flight || dash,
    },
    {
      key: "route",
      label: "Route",
      orders: { ascending: "Route, A to Z", descending: "Route, Z to A" },
      value: routeName,
      text: routeName,
    },
    {
      key: "cabin",
      label: "Cabin",
      orders: { ascending: "Cabin, A to Z", descending: "Cabin, Z to A" },
      value: (f) => f.cabin,
      text: (f) => f.cabin,
    },
    {
      key: "kg",
      label: "kg CO₂e",
      numeric: true,
      first: "descending",
      orders: { descending: "Most CO₂e", ascending: "Least CO₂e" },
      value: (f) => f.kg,
      text: (f) => (f.kg === null ? dash : tenths.format(f.kg)),
    },
    {
      key: "intensity",
      label: "g/km",
      numeric: true,
      first: "descending",
      orders: { descending: "Most CO₂e per km", ascending: "Least CO₂e per km" },
      value: intensity,
      text: (f) => {
        const value = intensity(f);
        return value === null ? dash : tenths.format(value);
      },
    },
    {
      key: "duration",
      label: "Block",
      numeric: true,
      first: "descending",
      orders: { descending: "Longest block time", ascending: "Shortest block time" },
      value: (f) => f.durationHours,
      text: (f) => (f.durationHours === null ? dash : formatDuration(f.durationHours)),
    },
    {
      key: "source",
      label: "Estimate",
      orders: { ascending: "Exact estimates first", descending: "Missing estimates first" },
      value: (f) => source(f)[1],
      text: (f) => source(f)[0],
    },
  ];
  const COLUMN = Object.fromEntries(COLUMNS.map((column) => [column.key, column]));

  // The panel as last drawn: its filter, the period it was drawn for, its
  // flights, and what the reader has done to the list since.
  const view = {
    key: null,
    year: null,
    list: [],
    sort: "date",
    direction: "descending",
    query: "",
    expanded: new Set(),
  };
  let opener = null;

  // Where focus returns to. A redraw, for a new colour scheme or for print, can
  // replace an element that has focus, or that opened the panel: `home`, the
  // element with an id that held it, then has a new one for the same flights.
  const placeOf = (element) => ({ element, home: element.closest("[id]") });
  function returnTo({ element: back, home }) {
    if (back.isConnected) return back;
    const { openPanel, iata } = back.dataset; // a map's airport has a code only
    const same = openPanel
      ? `[data-open-panel="${CSS.escape(openPanel)}"]`
      : `[data-iata="${CSS.escape(iata)}"]`;
    return home?.querySelector(same);
  }

  // Lower case without accents or punctuation, so "zurich" finds Zürich,
  // "tromso" Tromsø, "st johns" St. John's and "lhr-jfk" the route. The letters
  // listed are those that are not a plain letter plus an accent.
  const LETTERS = { ø: "o", đ: "d", ð: "d", ł: "l", ı: "i", þ: "th", æ: "ae", œ: "oe", ß: "ss" };
  const plain = (text) =>
    text
      .toLowerCase()
      .normalize("NFD")
      .replace(/\p{M}/gu, "")
      .replace(/[øđðłıþæœß]/g, (letter) => LETTERS[letter])
      .replace(/['’‘`]/g, "")
      .replace(/[^\p{L}\p{N}]+/gu, " ")
      .trim();

  // The plain text a search matches against, made once per flight: `any` for a
  // plain word, and one for each operator. Each starts and ends with a space, so
  // that a word can be looked for whole.
  const searchText = new WeakMap();
  function searchable(flight) {
    if (!searchText.has(flight)) {
      const text = (...parts) => ` ${plain(parts.filter(Boolean).join(" "))} `;
      searchText.set(flight, {
        any: text(
          flight.flight,
          flight.route,
          routeName(flight),
          flight.start?.name,
          flight.end?.name,
          flight.carrier,
          flight.carrierName,
          flight.aircraft,
        ),
        airline: text(flight.carrier, flight.carrierName),
        from: text(flight.origin, flight.start?.name),
        to: text(flight.destination, flight.end?.name),
        aircraft: text(flight.aircraft),
      });
    }
    return searchText.get(flight);
  }

  // What each operator looks for. An airline or an airport is a whole code or
  // whole words of a name, whatever is typed, so "airline:ba" is never Air
  // Baltic. An aircraft is the start of a word, so "a320" has the A320neo too.
  const OPERATORS = {
    airline: (text, value) => text.airline.includes(` ${value} `),
    from: (text, value) => text.from.includes(` ${value} `),
    to: (text, value) => text.to.includes(` ${value} `),
    airport: (text, value) => OPERATORS.from(text, value) || OPERATORS.to(text, value),
    aircraft: (text, value) => text.aircraft.includes(` ${value}`),
  };
  const OPERATOR = `(?:${Object.keys(OPERATORS).join("|")}):`;
  // One term: an operator if there is one, then words in quotes or one word. A
  // phone may put a space after the colon. The last quote may not be typed yet.
  const TERM = new RegExp(
    `(${OPERATOR})?\\s*(?:"([^"]*)"?|(?!${OPERATOR})(\\S+))|${OPERATOR}`,
    "gi",
  );

  // A query as the tests a flight has to pass. Words are split before they are
  // made plain: "787-8" is one term, not "787" and an 8 found anywhere. An
  // operator with nothing after it asks for nothing yet.
  function parse(query) {
    return [...query.replace(/[“”„«»]/g, '"').matchAll(TERM)]
      .map(([, operator, quoted, word]) => ({
        operator: operator?.slice(0, -1).toLowerCase(),
        value: plain(quoted ?? word ?? ""),
      }))
      .filter(({ value }) => value)
      .map(({ operator, value }) => ({
        whole: Boolean(operator) && operator !== "aircraft",
        test: operator
          ? (text) => OPERATORS[operator](text, value)
          : (text) => text.any.includes(value),
      }));
  }

  const missing = (value) => value === null || value === undefined;
  function compare(column, direction) {
    const sign = direction === "ascending" ? 1 : -1;
    const order = (left, right) => {
      if (missing(left)) return missing(right) ? 0 : 1;
      if (missing(right)) return -1;
      if (typeof left === "number") return sign * (left - right);
      return sign * String(left).localeCompare(String(right));
    };
    return (a, b) =>
      order(column.value(a), column.value(b)) ||
      (column.tie ? order(column.tie(a), column.tie(b)) : 0);
  }

  const element = (tag, className = "", text = "") => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text) node.textContent = text;
    return node;
  };

  // Roles stated outright: the stylesheet lays the table out as grid rows,
  // and a table element that is not displayed as one loses its semantics.
  const role = (node, name) => {
    node.setAttribute("role", name);
    return node;
  };

  function buildHead() {
    const row = role(element("tr", "flight-head-row"), "row");
    COLUMNS.forEach((column) => {
      const cell = role(element("th", column.numeric ? "numeric" : ""), "columnheader");
      cell.scope = "col";
      cell.dataset.sort = column.key;
      const button = element("button", "sort-button", column.label);
      button.type = "button";
      cell.append(button);
      row.append(cell);
    });
    $("flight-panel-head").replaceChildren(row);
    // Every column in both directions, its first-click direction first.
    const options = COLUMNS.flatMap((column) => {
      const first = column.first || "ascending";
      const second = first === "ascending" ? "descending" : "ascending";
      return [first, second].map((direction) => {
        const option = element("option", "", column.orders[direction]);
        option.value = `${column.key}:${direction}`;
        return option;
      });
    });
    $("flight-panel-sort").replaceChildren(...options);
  }

  function syncSort() {
    document.querySelectorAll("#flight-panel-head th").forEach((cell) => {
      if (cell.dataset.sort === view.sort) cell.setAttribute("aria-sort", view.direction);
      else cell.removeAttribute("aria-sort");
    });
    $("flight-panel-sort").value = `${view.sort}:${view.direction}`;
  }

  // "20:30 · 4 Mar 2026 (UTC−05:00)" from "2026-03-04T20:30-05:00": the
  // airport's own clock, unconverted, so nothing moves a day.
  function formatScheduled(instant) {
    const match = /^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})(?::[\d.]+)?(Z|[+-]\d{2}:\d{2})$/.exec(
      instant || "",
    );
    if (!match) return null;
    const offset = match[3] === "Z" ? "+00:00" : match[3];
    return `${match[2]} · ${formatDate(match[1])} (UTC${offset.replace("-", "−")})`;
  }

  const CABIN_FIGURES = [
    ["economy", "economy"],
    ["premiumEconomy", "premium economy"],
    ["business", "business"],
    ["first", "first"],
  ];
  function flownCabin(flight) {
    const cabin = visualCategory(flight, "cabin").toLowerCase();
    if (cabin.includes("premium")) return "premiumEconomy";
    return CABIN_FIGURES.some(([key]) => key === cabin) ? cabin : null;
  }

  // Everything known about one flight as a term list, then what TIM gives
  // for each cabin not flown.
  function detail(flight) {
    const facts = element("dl", "flight-facts");
    const add = (term, description) => {
      if (missing(description) || description === "") return;
      const group = element("div");
      group.append(element("dt", "", term), element("dd", "", description));
      facts.append(group);
    };
    const perKm = intensity(flight);
    add("Status", flight.departed ? "Flown" : "Upcoming");
    add("Flight", flight.flight || "Unknown");
    add(
      "Operated by",
      flight.carrierName ? `${flight.carrierName} (${flight.carrier})` : flight.carrier,
    );
    add(
      "Route",
      `${routeName(flight)}${flight.distanceKm ? ` · ${formatNumber(flight.distanceKm)} km great-circle` : ""}`,
    );
    if (flight.start?.name) add("From", airportTitle(flight.start));
    if (flight.end?.name) add("To", airportTitle(flight.end));
    add("Scheduled departure", formatScheduled(flight.departure) || "Not stated");
    add("Scheduled arrival", formatScheduled(flight.arrival) || "Not stated");
    add(
      "Block time",
      flight.durationHours === null ? "Needs both times" : formatDuration(flight.durationHours),
    );
    add("Cabin", flight.cabin);
    add("Aircraft", flight.aircraft);
    add("Reason", flight.reason);
    // One flight reads in kilograms, as the table beside it does.
    add("CO₂e", flight.kg === null ? "No estimate" : `${formatMassText(flight.kg, "kg")} CO₂e`);
    add("Per km", perKm === null ? null : `${formatNumber(perKm, 1)} g CO₂e / passenger-km`);
    add(
      "Per block hour",
      flight.kg !== null && flight.durationHours
        ? `${formatNumber(flight.kg / flight.durationHours, 1)} kg CO₂e / hour`
        : null,
    );
    if (flight.contrailsImpact) {
      const impact = flight.contrailsImpact;
      add("Contrail impact", `${impact[0].toUpperCase()}${impact.slice(1)}`);
    }
    add("Estimate", source(flight)[2]);
    add("Figure from", flight.easaLabel ? "EASA Flight Emissions Label" : null);
    add("Model version", flight.modelVersion ? `TIM ${flight.modelVersion}` : null);

    const body = element("div", "flight-detail-body");
    body.append(facts);
    const figures = flight.cabinKg || {};
    const flown = flownCabin(flight);
    const others = CABIN_FIGURES.filter(([key]) => key !== flown && !missing(figures[key]));
    if (others.length) {
      const list = element("ul", "cabin-figures");
      list.setAttribute("aria-label", "Other cabins on this flight");
      others.forEach(([key, name]) => {
        list.append(
          element(
            "li",
            "",
            `In ${name} this flight would have been ${formatMassText(figures[key], "kg")} CO₂e.`,
          ),
        );
      });
      body.append(list);
    }
    return body;
  }

  // A flight's row, and its detail row beneath when it is open.
  function flightRows(flight) {
    const id = flight.id;
    const row = role(element("tr", "flight-row"), "row");
    row.dataset.flight = id;
    const open = view.expanded.has(id);
    COLUMNS.forEach((column) => {
      const cell = role(
        element("td", `cell-${column.key}${column.numeric ? " numeric" : ""}`),
        "cell",
      );
      cell.dataset.label = column.label;
      if (column.key === "route") {
        const toggle = element("button", "flight-toggle", column.text(flight));
        toggle.type = "button";
        toggle.setAttribute("aria-expanded", String(open));
        toggle.setAttribute("aria-controls", `flight-detail-${id}`);
        cell.append(toggle);
      } else {
        cell.textContent = column.text(flight);
      }
      row.append(cell);
    });
    if (!open) return [row];
    row.classList.add("expanded");
    const more = role(element("tr", "flight-detail"), "row");
    more.id = `flight-detail-${id}`;
    const cell = role(element("td"), "cell");
    cell.colSpan = COLUMNS.length;
    cell.append(detail(flight));
    more.append(cell);
    return [row, more];
  }

  function drawRows() {
    const terms = parse(view.query);
    const shown = view.list.filter((flight) => terms.every(({ test }) => test(searchable(flight))));
    shown.sort(compare(COLUMN[view.sort], view.direction));
    const fragment = document.createDocumentFragment();
    shown.forEach((flight) => {
      fragment.append(...flightRows(flight));
    });
    $("flight-panel-rows").replaceChildren(fragment);
    const empty = $("flight-panel-empty");
    empty.hidden = shown.length > 0;
    // Its headings are left out on a phone, and a table of nothing says nothing.
    $("flight-panel-table").hidden = !shown.length;
    const whole = terms.some((term) => term.whole)
      ? " An airline or airport after a colon needs its code or whole words of its name."
      : "";
    empty.textContent = view.list.length
      ? `No flights match that search.${whole}`
      : "No flights in this period.";
    $("flight-panel-status").textContent =
      terms.length && view.list.length ? `Showing ${shown.length} of ${view.list.length}` : "";
    syncSort();
  }

  // The share and averages the tooltip of the bar for `filter` gives, over the
  // same flights: the period's, so a flight outside `rows` has none.
  function figures({ definition, value }, rows) {
    if (!definition.figures) return [];
    const { ends } = definition;
    const list =
      definition.scope === "all" ? view.list.filter((flight) => rows.includes(flight)) : view.list;
    const entry = aggregateBy(list, ends || (() => [value]), { split: Boolean(ends) }).find(
      (item) => item.value === value,
    );
    return entry
      ? Passport.charts.entryFigures(entry, "total", sum(pricedCompleted(rows), "kg"))
      : [];
  }

  function drawHead(filter, year, rows) {
    const list = view.list;
    const priced = list.filter((flight) => flight.kg !== null);
    // An airport or a country takes half of each flight per end, as its ranking does, so
    // the total matches the figure it was opened from. Each row still shows its flight whole.
    const ends = filter.definition.ends;
    const share = (flight) =>
      ends ? ends(flight).filter((label) => label === filter.value).length / 2 : 1;
    const kg = priced.reduce((total, flight) => total + flight.kg * share(flight), 0);
    $("flight-panel-kind").textContent =
      filter.definition.scope === "all" || year === null
        ? filter.eyebrow
        : `${filter.eyebrow} · ${periodName(year)}`;
    $("flight-panel-title").textContent = filter.label;
    $("flight-panel-count").textContent =
      `${formatNumber(list.length)} flight${list.length === 1 ? "" : "s"}`;
    $("flight-panel-total").textContent = `${formatMassText(kg)} CO₂e`;
    const unpriced = list.length - priced.length;
    const note = $("flight-panel-note");
    note.textContent = unpriced ? `${formatNumber(unpriced)} without an estimate` : "";
    note.hidden = !unpriced;
    const parts = figures(filter, rows);
    $("flight-panel-figures").replaceChildren(
      ...parts.map(({ label, value }) => element("span", "", `${label} ${value}`)),
    );
    $("flight-panel-figures").hidden = !parts.length;
    // A list of one needs neither search nor sorting.
    $("flight-panel-tools").hidden = list.length < 2;
    $("flight-panel-hint").hidden = list.length < 2;
  }

  // Show the panel for `key` over `rows`, the chosen period's flights.
  // Drawn again only when the filter or the period changed, so a redraw of
  // the page behind it keeps the reader's sort, search and open rows.
  // Returns false for a key that names nothing.
  function show(key, rows, year, from = null) {
    const filter = describe(key);
    if (!filter) return false;
    const dialog = $("flight-panel");
    if (from && !dialog.open) opener = placeOf(from);
    if (view.key !== key || view.year !== year || !dialog.open) {
      if (view.key !== key) {
        view.query = "";
        view.sort = "date";
        view.direction = "descending";
        $("flight-panel-search").value = "";
      }
      view.key = key;
      view.year = year;
      view.list = matching(filter, rows);
      view.expanded = new Set(view.list.length === 1 ? view.list.map((flight) => flight.id) : []);
      drawHead(filter, year, rows);
      drawRows();
    }
    if (!dialog.open) {
      dialog.showModal();
      dialog.querySelector(".panel-scroll").scrollTop = 0;
    }
    return true;
  }

  function hide() {
    const dialog = $("flight-panel");
    if (dialog.open) dialog.close();
  }

  function sortBy(key) {
    const column = COLUMN[key];
    if (view.sort === column.key) {
      view.direction = view.direction === "ascending" ? "descending" : "ascending";
    } else {
      view.sort = column.key;
      view.direction = column.first || "ascending";
    }
    drawRows();
  }

  function toggle(row) {
    const id = row.dataset.flight;
    if (view.expanded.has(id)) view.expanded.delete(id);
    else view.expanded.add(id);
    const next = row.nextElementSibling;
    if (next?.classList.contains("flight-detail")) next.remove();
    const replacement = flightRows(byId.get(id));
    row.replaceWith(...replacement);
    replacement[0].querySelector(".flight-toggle").focus();
  }

  function setup(options) {
    flights = options.flights;
    byId = new Map(flights.map((flight) => [flight.id, flight]));
    onClose = options.onClose;
    buildHead();
    const dialog = $("flight-panel");
    dialog.addEventListener("close", () => {
      view.key = null;
      const back = opener;
      opener = null;
      onClose();
      if (back) returnTo(back)?.focus();
    });
    // A click on the backdrop lands on the dialog itself; the sheet inside
    // fills every other point of it.
    dialog.addEventListener("click", (event) => {
      if (event.target === dialog) dialog.close();
    });
    $("flight-panel-close").addEventListener("click", () => dialog.close());
    $("flight-panel-head").addEventListener("click", (event) => {
      const cell = event.target.closest("th[data-sort]");
      if (cell) sortBy(cell.dataset.sort);
    });
    $("flight-panel-sort").addEventListener("change", (event) => {
      const [sort, direction] = event.target.value.split(":");
      if (!Object.hasOwn(COLUMN, sort)) return;
      view.sort = sort;
      view.direction = direction === "ascending" ? "ascending" : "descending";
      drawRows();
    });
    $("flight-panel-search").addEventListener("input", (event) => {
      view.query = event.target.value;
      drawRows();
    });
    $("flight-panel-rows").addEventListener("click", (event) => {
      const row = event.target.closest("tr.flight-row");
      if (row) toggle(row);
    });
  }

  // Whether `key` may go in the URL: everything but a flight that has no
  // stable identity, whose id would name another flight after a sync.
  function linkable(key) {
    const filter = describe(key);
    return filter !== null && (filter.kind !== "flight" || flightAt(filter.value).linkable);
  }

  return { setup, describe, show, hide, linkable, placeOf, returnTo };
})();
