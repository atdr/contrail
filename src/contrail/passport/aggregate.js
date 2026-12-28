// Aggregation: scoping to a period, filtering, grouping, metric buckets and
// rankings. Pure functions over the embedded flight list; nothing here touches
// the page.
Passport.aggregate = (() => {
  "use strict";

  const {
    LAST_12_MONTHS,
    byCategory,
    visualCategory,
    monthOf,
    weekdayOf,
    MONTHS,
    WEEKDAYS,
    UNKNOWN,
    unknownLast,
  } = Passport.format;

  const sum = (rows, field) => rows.reduce((total, row) => total + (row[field] || 0), 0);
  const withEmissions = (rows) => rows.filter((flight) => flight.kg !== null);
  const completed = (rows) => rows.filter((flight) => flight.departed);
  // A flight with no date is neither flown nor upcoming.
  const upcoming = (rows) => rows.filter((flight) => !flight.departed && flight.date);
  const pricedCompleted = (rows) => withEmissions(completed(rows));

  // The same day `years` earlier, for comparing with ISO dates as text. It may
  // name a 29 February that year lacks, which still sorts between the 28th
  // and 1 March.
  const yearsBefore = (today, years) => `${Number(today.slice(0, 4)) - years}${today.slice(4)}`;

  // The flights of a period: null for all time, a calendar year, or the 12
  // months up to and including `today`, the ISO date the page was generated.
  // A flight that has left counts even if its local date is already tomorrow.
  function scoped(flights, period, today) {
    if (period === null) return flights;
    if (period !== LAST_12_MONTHS) return flights.filter((flight) => flight.year === period);
    const start = yearsBefore(today, 1);
    return flights.filter(
      (flight) => flight.date && flight.date > start && (flight.departed || flight.date <= today),
    );
  }

  // The 12 months before those, for comparison.
  function previous12Months(flights, today) {
    const start = yearsBefore(today, 2);
    const end = yearsBefore(today, 1);
    return flights.filter((flight) => flight.date && flight.date > start && flight.date <= end);
  }

  const metricRows = (rows, field) =>
    pricedCompleted(rows).filter((flight) => flight[field] !== null);

  function emptyMetricBucket() {
    return { totalKg: 0, distanceKg: 0, distanceKm: 0, durationKg: 0, durationHours: 0 };
  }

  // `weight` is the part of the flight this bucket takes: 1 for the whole of
  // it, 1/2 for one end of it. kg, distance and hours all scale together, so
  // a bucket's per-km and per-hour values are those of the flight itself.
  function addToMetricBucket(bucket, row, weight = 1) {
    const kg = row.kg * weight;
    bucket.totalKg += kg;
    if (row.distanceKm !== null) {
      bucket.distanceKg += kg;
      bucket.distanceKm += row.distanceKm * weight;
    }
    if (row.durationHours !== null) {
      bucket.durationKg += kg;
      bucket.durationHours += row.durationHours * weight;
    }
  }

  function metricValue(bucket, metric) {
    if (metric === "distance")
      return bucket.distanceKm ? (bucket.distanceKg * 1000) / bucket.distanceKm : null;
    if (metric === "duration")
      return bucket.durationHours ? bucket.durationKg / bucket.durationHours : null;
    return bucket.totalKg;
  }

  // Every priced, completed flight counted once under each distinct label
  // `labelsFor` gives it. `value` keeps that label, which is what the flight
  // panel filters on, for callers that relabel an entry for display. Each
  // entry has its flight count, a metric bucket for the
  // whole entry and one per cabin and per reason. Heaviest first, with Unknown last.
  //
  // With `split`, a flight that touches several labels (its two airports, its
  // two countries) gives each an equal part of its CO2e, distance and hours,
  // so the entries add up to the period's total rather than twice it, and an
  // end with no label takes its half as Unknown. A label
  // given twice, a domestic flight's one country, takes both parts. The
  // flight still counts once in every entry it touches, in full.
  function aggregateBy(rows, labelsFor, { split = false } = {}) {
    const values = new Map();
    pricedCompleted(rows).forEach((flight) => {
      // Split, an end with no label keeps its half under Unknown, so the
      // entries still add up to the total.
      const given = split
        ? labelsFor(flight).map((label) => label || UNKNOWN)
        : labelsFor(flight).filter(Boolean);
      const weight = split ? 1 / given.length : 1;
      const counted = new Set();
      (split ? given : [...new Set(given)]).forEach((label) => {
        const entry = values.get(label) || {
          label,
          value: label,
          total: 0,
          flights: 0,
          metrics: emptyMetricBucket(),
          cabin: new Map(),
          reason: new Map(),
        };
        addToMetricBucket(entry.metrics, flight, weight);
        if (!counted.has(label)) entry.flights += 1;
        counted.add(label);
        entry.total = entry.metrics.totalKg;
        ["cabin", "reason"].forEach((kind) => {
          const category = visualCategory(flight, kind);
          const bucket = entry[kind].get(category) || emptyMetricBucket();
          addToMetricBucket(bucket, flight, weight);
          entry[kind].set(category, bucket);
        });
        values.set(label, entry);
      });
    });
    return [...values.values()].sort((a, b) => unknownLast(a.label, b.label) || b.total - a.total);
  }

  // One label per flight, "Unknown" where it has none.
  const rankAll = (rows, labeler) => aggregateBy(rows, (row) => [labeler(row) || UNKNOWN]);

  // [category, kg] pairs for the cabins or reasons of `rows`, in the order
  // charts stack them.
  function categoryTotals(rows, kind) {
    const totals = new Map();
    withEmissions(rows).forEach((row) => {
      const category = visualCategory(row, kind);
      totals.set(category, (totals.get(category) || 0) + row.kg);
    });
    return [...totals.entries()].sort(byCategory(kind));
  }

  const breakdownCategories = (rows, breakdown) =>
    breakdown === "total" ? ["Total"] : categoryTotals(rows, breakdown).map(([label]) => label);

  function rankingMetricValue(entry, metric) {
    if (entry.metrics) return metricValue(entry.metrics, metric);
    return metric === "total" ? entry.total : null;
  }

  function rankingCategoryValue(entry, breakdown, category, metric) {
    const bucket = entry[breakdown].get(category);
    if (!bucket) return 0;
    if (metric === "total") return bucket.totalKg;
    const denominator =
      metric === "distance" ? entry.metrics.distanceKm : entry.metrics.durationHours;
    if (!denominator) return 0;
    return metric === "distance"
      ? (bucket.distanceKg * 1000) / denominator
      : bucket.durationKg / denominator;
  }

  function rankForMetric(entries, metric) {
    return entries
      .map((entry) => ({ entry, value: rankingMetricValue(entry, metric) }))
      .filter((item) => item.value !== null)
      .sort((a, b) => unknownLast(a.entry.label, b.entry.label) || b.value - a.value)
      .map((item) => item.entry);
  }

  const PATTERNS = {
    month: { labels: MONTHS, value: (flight) => monthOf(flight.date) },
    weekday: { labels: WEEKDAYS, value: (flight) => weekdayOf(flight.date) },
  };

  // Completed CO2e by month or weekday, split by category: the labels in
  // chart order, the categories in stacking order, a Map of label to a Map of
  // category to kg, and each label's total.
  function patternBuckets(rows, pattern, breakdown) {
    const validDates = pricedCompleted(rows).filter((flight) => flight.date);
    const definition = PATTERNS[pattern];
    const categories = breakdownCategories(validDates, breakdown);
    const values = new Map(
      definition.labels.map((label) => [
        label,
        new Map(categories.map((category) => [category, 0])),
      ]),
    );
    validDates.forEach((flight) => {
      const label = definition.value(flight);
      const category = breakdown === "total" ? "Total" : visualCategory(flight, breakdown);
      values.get(label).set(category, values.get(label).get(category) + flight.kg);
    });
    const totals = definition.labels.map((label) =>
      sum(
        [...values.get(label).values()].map((kg) => ({ kg })),
        "kg",
      ),
    );
    return { labels: definition.labels, categories, values, totals };
  }

  // Each year oldest first, with its flights and its completed and planned kg.
  function yearSeries(flights, years) {
    return [...years]
      .sort((a, b) => a - b)
      .map((year) => {
        const rows = flights.filter((flight) => flight.year === year);
        return {
          year,
          rows,
          completed: sum(withEmissions(rows.filter((flight) => flight.departed)), "kg"),
          planned: sum(withEmissions(rows.filter((flight) => !flight.departed)), "kg"),
        };
      });
  }

  // [flight, value] pairs sorted lightest first, for each headline measure.
  function extremes(rows) {
    const done = pricedCompleted(rows);
    return {
      total: done.map((flight) => [flight, flight.kg]).sort((a, b) => a[1] - b[1]),
      distance: done
        .filter((flight) => flight.distanceKm)
        .map((flight) => [flight, (flight.kg * 1000) / flight.distanceKm])
        .sort((a, b) => a[1] - b[1]),
      duration: done
        .filter((flight) => flight.durationHours)
        .map((flight) => [flight, flight.kg / flight.durationHours])
        .sort((a, b) => a[1] - b[1]),
    };
  }

  const hasReason = (flight) => Boolean(flight.reason) && flight.reason.toLowerCase() !== "unknown";
  const isExact = (flight) => flight.emissionsSource === "exact";
  const isTypical = (flight) => flight.emissionsSource === "typical_route_average";

  // What a figure's CO2e counts. The Travel Impact Model includes short-lived
  // pollutants from 4.0 on. An EASA label counts greenhouse gases only, and
  // the version on its row is that of the response that carried it, not of
  // the figure. No figure, or no version that reads, is neither kind.
  const majorVersion = (flight) => Number(/^(\d+)\./.exec(flight.modelVersion || "")?.[1] ?? NaN);
  const countsPollutants = (flight) =>
    flight.kg !== null && !flight.easaLabel && majorVersion(flight) >= 4;
  const countsGasesOnly = (flight) =>
    flight.kg !== null && (Boolean(flight.easaLabel) || majorVersion(flight) < 4);

  // The partitions Estimate quality counts completed flights into, keyed as
  // the flight panel names them. One table, so a count and the list it opens
  // can never disagree.
  const QUALITY = {
    "emissions:exact": { label: "Exact TIM estimate", test: isExact },
    "emissions:typical": { label: "Route average estimate", test: isTypical },
    "emissions:missing": {
      label: "No emissions estimate",
      test: (flight) => !isExact(flight) && !isTypical(flight),
    },
    "distance:available": { label: "Distance available", test: (f) => f.distanceKm !== null },
    "distance:missing": { label: "Distance missing", test: (f) => f.distanceKm === null },
    "duration:available": { label: "Block time available", test: (f) => f.durationHours !== null },
    "duration:missing": { label: "Block time missing", test: (f) => f.durationHours === null },
    "cabin:known": { label: "Cabin known", test: (f) => f.cabinKnown },
    "cabin:assumed": { label: "Cabin assumed economy", test: (f) => !f.cabinKnown },
    "reason:known": { label: "Reason known", test: hasReason },
    "reason:missing": { label: "Reason missing", test: (f) => !hasReason(f) },
    "pollutants:included": { label: "Short-lived pollutants included", test: countsPollutants },
    "pollutants:excluded": { label: "Greenhouse gases only", test: countsGasesOnly },
  };

  // The payload holds each airport and each airline's name once, and leaves out
  // what follows from a flight's other fields. This puts all of it back on
  // every flight, so nothing after it needs to know how the data is stored.
  // A flight that states its own `carrierName`, null included, keeps it: its
  // code is shared, and the table's name is another airline's.
  function expand(payload) {
    const { airports, airlines } = payload;
    const airportAt = (code) => (airports[code] ? { iata: code, ...airports[code] } : null);
    const flights = payload.flights.map((flight) => {
      const { date, origin, destination, carrier } = flight;
      return {
        carrierName: airlines[carrier] ?? null,
        ...flight,
        year: date ? Number(date.slice(0, 4)) : null,
        route: origin && destination ? [origin, destination].sort().join(" ↔ ") : UNKNOWN,
        start: airportAt(origin),
        end: airportAt(destination),
      };
    });
    return { ...payload, flights };
  }

  // Give each flight an `id`: what a flight panel filter, and so a link to
  // one flight, names it by. It is the repo's flight identity, date and
  // route ("2026-03-04.LHR-JFK"), never the flight number, so a link keeps
  // naming the same flight after a sync adds or drops others. A second
  // flight with the same identity, which resync would normally have merged,
  // gets "~2" and so on in payload order. A flight missing its date or an
  // airport has no identity: it gets "n<index>", good for opening it from
  // this page, and `linkable` false so the URL never carries it.
  function assignIds(flights) {
    const seen = new Map();
    flights.forEach((flight, index) => {
      const linkable = Boolean(flight.date && flight.origin && flight.destination);
      const base = linkable ? `${flight.date}.${flight.origin}-${flight.destination}` : `n${index}`;
      const count = (seen.get(base) || 0) + 1;
      seen.set(base, count);
      flight.id = count > 1 ? `${base}~${count}` : base;
      flight.linkable = linkable;
    });
  }

  return {
    expand,
    assignIds,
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
    rankingMetricValue,
    rankingCategoryValue,
    rankForMetric,
    patternBuckets,
    yearSeries,
    extremes,
  };
})();
