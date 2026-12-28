// Charts: Chart.js defaults, theme, plugins, and every chart Passport draws.
// Each canvas gets one chart, made on its first draw and updated in place on
// every draw after. The rankings and the cabin and reason bars have no axis to
// draw, so they are HTML, which the keyboard reaches and paper reflows.
Passport.charts = (() => {
  "use strict";

  const {
    formatNumber,
    formatMassText,
    formatMassAxisTick,
    formatRankingValue,
    massUnit,
    MONTHS,
    cssColor,
    byCategory,
    categoryColor,
    categoryIcon,
    visualCategory,
    isUnknown,
    tooltipContent,
  } = Passport.format;
  const { sum, withEmissions, rankingMetricValue, rankingCategoryValue } = Passport.aggregate;

  const $ = (id) => document.getElementById(id);

  const chartFont = getComputedStyle(document.documentElement)
    .getPropertyValue("--font-sans")
    .trim();
  // One text scale for every chart: 12px ticks at regular weight. Value
  // labels drawn by the plugins below are the only medium-weight chart text.
  const TICK_SIZE = 12;
  Chart.defaults.font.family = chartFont;
  Chart.defaults.font.size = TICK_SIZE;
  Chart.defaults.font.weight = "normal";

  const totalColor = () => cssColor("--total-value");
  // A total bar's colour: grey for the Unknown entry, which is no one
  // route, airline or aircraft and should not read as one.
  const entryColor = (label) => cssColor(isUnknown(label) ? "--category-unknown" : "--total-value");
  const breakdownColor = (breakdown, category) =>
    breakdown === "total" ? totalColor() : canvasColor(categoryColor(breakdown, category));

  // Chart colours are the stylesheet's, read at each draw. A custom property
  // set with light-dark() computes to that function rather than a colour, so
  // each is resolved through a hidden element's `color`, which applies the
  // active scheme.
  const probe = document.createElement("span");
  probe.hidden = true;
  document.body.append(probe);
  function resolveColor(color, forced = "auto") {
    probe.style.color = color;
    probe.style.forcedColorAdjust = forced;
    return getComputedStyle(probe).color;
  }
  const themeColor = (name) => resolveColor(`var(${name})`);
  // As #rrggbb, which is what hatchPattern() and dim() add an alpha to. These
  // are category colours, which forced colours leave alone so that they still
  // match their key.
  const canvasColor = (color) =>
    `#${resolveColor(color, "none")
      .match(/\d+/g)
      .slice(0, 3)
      .map((channel) => Number(channel).toString(16).padStart(2, "0"))
      .join("")}`;

  function chartTheme() {
    return {
      text: themeColor("--text"),
      muted: themeColor("--muted"),
      grid: themeColor("--chart-grid"),
    };
  }

  const charts = new Map();

  // One HTML tooltip for every chart, every HTML bar and the map, styled by
  // the stylesheet in place of Chart.js's own canvas box: a black 12px panel
  // that matched nothing else on the page. Each chart says what to show with a
  // `build(items)` that returns tooltipContent()'s input, or null for none.
  const tip = document.createElement("div");
  tip.className = "chart-tooltip";
  // Hidden from assistive technology: a canvas carries the same figures in its
  // aria-label and an HTML bar in its text, and a live region would read every
  // hover.
  tip.setAttribute("aria-hidden", "true");
  tip.hidden = true;
  document.body.append(tip);
  // What the tooltip describes: a Chart, or the element that asked for it. As
  // there is one tooltip, showing it for one owner takes it from the last.
  let tipOwner = null;
  const ownerElement = () => tipOwner?.canvas ?? tipOwner;

  // Hides the tooltip, or with an `owner`, only one that is still theirs.
  function hideTooltip(owner = tipOwner) {
    if (tip.hidden || owner !== tipOwner) return;
    tip.hidden = true;
    tipOwner = null;
    // Clear a chart's own active state too, or hovering the same bar
    // again would change nothing and never bring the tooltip back.
    if (owner?.canvas?.isConnected) {
      owner.tooltip.setActiveElements([], { x: 0, y: 0 });
      owner.update("none");
    }
  }

  // Above (x, y) where there is room, below (x, bottom) where not, and always
  // inside the viewport, which on a phone is narrower than a tooltip
  // centred on a bar near the edge.
  function placeAt(x, y, bottom = y) {
    const margin = 8;
    const { width, height } = tip.getBoundingClientRect();
    const left = Math.min(Math.max(x - width / 2, margin), window.innerWidth - width - margin);
    const above = y - height - 12;
    // Index interaction can pick a point whose caret is below the viewport
    // when a chart is only partly on screen, so either choice is clamped to
    // the bottom edge as well as the top.
    const preferred = above >= margin ? above : bottom + 12;
    const top = Math.min(preferred, window.innerHeight - height - margin);
    tip.style.left = `${Math.round(left)}px`;
    tip.style.top = `${Math.floor(Math.max(top, margin))}px`;
  }

  // Beside the point Chart.js chose.
  function placeTooltip(chart, tooltip) {
    const canvas = chart.canvas.getBoundingClientRect();
    placeAt(canvas.left + tooltip.caretX, canvas.top + tooltip.caretY);
  }

  // The same tooltip for something drawn outside Chart.js, the map or an HTML
  // bar: the content tooltipContent() takes, at a point in the viewport, for
  // the element `owner`. `bottom` is where it goes below from, if not `y`.
  function showTooltipAt(content, x, y, owner, bottom = y) {
    hideTooltip();
    tip.replaceChildren(tooltipContent(content));
    tip.hidden = false;
    tipOwner = owner;
    placeAt(x, y, bottom);
  }

  // Gives an HTML bar the tooltip a chart's bar has: while the pointer moves
  // anywhere over `element`, and while the keyboard has focus on it. `build()`
  // returns its content, and `place()` its x, y and bottom.
  function tooltipOn(element, build, place) {
    const show = () => {
      if (tipOwner === element) return;
      const [x, y, bottom] = place();
      showTooltipAt(build(), x, y, element, bottom);
    };
    element.addEventListener("pointermove", (event) => {
      // A finger is on its way to a tap or a scroll, not hovering.
      if (event.pointerType !== "touch") show();
    });
    element.addEventListener("pointerleave", () => hideTooltip(element));
    // Focus can scroll the element into view, and a scroll hides the tooltip.
    // Its event comes before the next frame's callbacks, so show it then.
    element.addEventListener("focus", () => {
      requestAnimationFrame(() => {
        if (element.matches(":focus-visible")) show();
      });
    });
    element.addEventListener("blur", () => hideTooltip(element));
  }

  // A tooltip row's swatch: the bar's own colour, or the dataset's `swatch`
  // where the bar is filled with a pattern, as an upcoming one is.
  const swatchOf = (item) => item.dataset.swatch ?? item.element.options.backgroundColor;
  const hatchedOf = (item) => Boolean(item.dataset.hatched);

  // A stacked bar's tooltip: its non-zero parts, top of the stack first so
  // the list reads in the order the bar does, all in the unit the total
  // needs, and the total beneath when there is more than one part.
  function stackTooltip(items) {
    const title = String(items[0].label);
    const shown = items.filter((item) => item.raw > 0).reverse();
    if (!shown.length) return { title, rows: [{ label: "No CO₂e", value: "" }] };
    const total = shown.reduce((value, item) => value + item.raw, 0);
    const unit = massUnit([total]);
    return {
      title,
      rows: shown.map((item) => ({
        label: item.dataset.label,
        value: formatMassText(item.raw, unit),
        color: swatchOf(item),
        hatched: hatchedOf(item),
      })),
      total: shown.length > 1 ? { label: "Total", value: formatMassText(total, unit) } : null,
    };
  }

  function tooltipOptions(build) {
    return {
      enabled: false,
      external({ chart, tooltip }) {
        const content =
          tooltip.opacity && tooltip.dataPoints?.length ? build(tooltip.dataPoints) : null;
        if (!content) {
          hideTooltip(chart);
          return;
        }
        tip.replaceChildren(tooltipContent(content));
        tip.hidden = false;
        tipOwner = chart;
        placeTooltip(chart, tooltip);
      },
    };
  }

  // A tooltip belongs to where the pointer is: scrolling moves the bar out
  // from under it, and a tap elsewhere on a touch screen means done.
  document.addEventListener("scroll", () => hideTooltip(), { capture: true, passive: true });
  window.addEventListener("resize", () => hideTooltip());
  document.addEventListener("pointerdown", (event) => {
    if (!ownerElement()?.contains(event.target)) hideTooltip();
  });
  document.addEventListener("pointerleave", () => hideTooltip());
  // A dialog takes focus as it opens and covers the tooltip, so hide it then.
  // Escape below can therefore never meet both: with a dialog open it only
  // closes the dialog, and otherwise it only hides the tooltip.
  document.addEventListener("focusin", (event) => {
    if (event.target.closest("dialog")) hideTooltip();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") hideTooltip();
  });

  // What a click on a chart opens: main.js hands in its panel opener, which
  // takes a filter key and the element to return focus to.
  let select = () => {};
  const onSelect = (handler) => {
    select = handler;
  };
  const panelKey = (kind, value) => `${kind}:${value}`;

  // A click handler for a period chart. The category is read from the
  // pointer's position along the x axis, not from the bar under it, so a click
  // above a short bar or on its label counts too. `pick(index)` does the rest.
  function clickAlong(pick) {
    return (event, _elements, chart) => {
      const index = Math.round(chart.scales.x.getValueForPixel(event.x));
      if (!(index >= 0 && index < chart.data.labels.length)) return;
      hideTooltip();
      pick(index, chart);
    };
  }

  // Below this width a period chart shortens its axis: month initials, and
  // value labels a size smaller.
  const narrow = (chart) => chart.width < 420;

  // A period chart's x ticks: never rotated, thinned to what fits, and a
  // month as its initial on a narrow chart.
  const periodTicks = (color, extra = {}) => ({
    autoSkip: true,
    autoSkipPadding: 6,
    maxRotation: 0,
    minRotation: 0,
    color,
    ...extra,
    callback(value) {
      const label = String(this.getLabelForValue(value));
      return narrow(this.chart) && MONTHS.includes(label) ? label[0] : label;
    },
  });

  // Set only while printing; see setPaper(). Undefined is the screen's own.
  let devicePixelRatio;

  // Draw `configuration` on the canvas `id`. The first call makes the chart;
  // later calls swap its data and options and redraw it in place. Plugins are
  // fixed when the chart is made, so a plugin that needs this draw's figures
  // reads them from `chart.data.valueLabels`, which travels with the data.
  function draw(id, configuration) {
    const existing = charts.get(id);
    if (!existing) {
      charts.set(id, new Chart($(id), configuration));
      return;
    }
    existing.data = configuration.data;
    existing.options = { ...configuration.options, devicePixelRatio };
    existing.update("none");
  }

  // A canvas is a picture, which paper would only stretch, in the ink of the
  // screen's scheme. So for paper each chart is resized to about the width of
  // a page, sharp enough for a printer, and its colours are read as light. The
  // caller redraws the charts after, for the colours.
  // `axis` is room for the figures beside a chart.
  const PAPER = { width: 650, height: 175, pixelRatio: 3, axis: 60 };
  function setPaper(on) {
    probe.style.colorScheme = on ? "light" : "";
    devicePixelRatio = on ? PAPER.pixelRatio : undefined;
    charts.forEach((chart) => {
      chart.options.devicePixelRatio = devicePixelRatio;
      if (on) chart.resize(PAPER.width, PAPER.height);
      else chart.resize();
    });
  }

  // A mass above each vertical stack: `totals` and `unit` from
  // chart.data.valueLabels. Drawn newest first, each kept inside the canvas
  // at either edge. When bars are narrow a label is wider than its bar, so
  // one that would overlap a neighbouring bar or a label already drawn is
  // left out rather than drawn as a smear. `upright` labels read up the page.
  const periodValueLabels = {
    id: "passport-period-value-labels",
    afterDatasetsDraw(chart) {
      const { totals, unit, upright = false } = chart.data.valueLabels;
      const { ctx, width } = chart;
      const size = narrow(chart) ? 11 : 12;
      const stacks = totals.map((_, index) =>
        chart.data.datasets
          .map((dataset, datasetIndex) =>
            dataset.data[index] ? chart.getDatasetMeta(datasetIndex).data[index] : null,
          )
          .filter(Boolean)
          .reduce((highest, bar) => (!highest || bar.y < highest.y ? bar : highest), null),
      );
      ctx.save();
      ctx.fillStyle = chartTheme().text;
      ctx.font = `500 ${size}px ${chartFont}`;
      ctx.textAlign = upright ? "left" : "center";
      ctx.textBaseline = upright ? "middle" : "bottom";
      let limit = Number.POSITIVE_INFINITY;
      for (let index = totals.length - 1; index >= 0; index -= 1) {
        const anchor = stacks[index];
        if (!anchor) continue;
        const text = formatMassText(totals[index], unit);
        const half = (upright ? size : ctx.measureText(text).width) / 2;
        const x = Math.min(Math.max(anchor.x, half), width - half);
        const bottom = anchor.y - 7;
        const blocked = stacks.some(
          (bar, other) =>
            bar &&
            other !== index &&
            bar.x + bar.width / 2 > x - half &&
            bar.x - bar.width / 2 < x + half &&
            bar.y < bottom,
        );
        if (blocked || x + half > limit - (upright ? 0 : 4)) continue;
        ctx.save();
        ctx.translate(x, bottom);
        if (upright) ctx.rotate(-Math.PI / 2);
        ctx.fillText(text, 0, 0);
        ctx.restore();
        limit = x - half;
      }
      ctx.restore();
    },
  };

  // How wide the longest of `labels` is drawn on the canvas `id`.
  function widestLabel(id, labels) {
    const ctx = $(id).getContext("2d");
    ctx.save();
    ctx.font = `500 ${TICK_SIZE}px ${chartFont}`;
    const widest = Math.max(0, ...labels.map((label) => ctx.measureText(label).width));
    ctx.restore();
    return widest;
  }

  function hatchPattern(canvas, color, alpha = 1) {
    const hatch = document.createElement("canvas");
    hatch.width = 9;
    hatch.height = 9;
    const context = hatch.getContext("2d");
    context.globalAlpha = alpha;
    context.fillStyle = `${color}42`;
    context.fillRect(0, 0, 9, 9);
    context.strokeStyle = color;
    context.lineWidth = 2.5;
    context.beginPath();
    context.moveTo(-2, 9);
    context.lineTo(9, -2);
    context.stroke();
    return canvas.getContext("2d").createPattern(hatch, "repeat");
  }

  // Separates the segments of a stack: each starts a little after the one
  // before it ends. The bar itself is shortened rather than edged in the
  // card's colour, so the card shows through in either scheme and a hatched
  // segment keeps its outline. A segment is never cut below 1px, and the first
  // of a stack, which is all of an unstacked bar, is left whole. The HTML bars
  // keep the same gap and minimum in the stylesheet.
  const SEGMENT_GAP = 2;
  const segmentGaps = {
    id: "passport-segment-gaps",
    afterDatasetsUpdate(chart) {
      const started = new Set();
      chart.data.datasets.forEach((dataset, datasetIndex) => {
        chart.getDatasetMeta(datasetIndex).data.forEach((bar, index) => {
          if (!(dataset.data[index] > 0)) return;
          if (started.has(index)) {
            const length = bar.y - bar.base;
            const gap = Math.min(SEGMENT_GAP, Math.max(0, Math.abs(length) - 1));
            bar.base += Math.sign(length) * gap;
          }
          started.add(index);
        });
      });
    },
  };

  function stackedBorderRadius(radius = 7) {
    return (context) => {
      const active = context.chart.data.datasets
        .map((dataset, index) => (Number(dataset.data[context.dataIndex]) > 0 ? index : null))
        .filter((index) => index !== null);
      const last = active.at(-1);
      return {
        bottomLeft: 0,
        bottomRight: 0,
        topLeft: context.datasetIndex === last ? radius : 0,
        topRight: context.datasetIndex === last ? radius : 0,
      };
    };
  }

  // A ranking's breakdown categories across its entries, in stacking order;
  // none for the total.
  function rankingCategories(entries, breakdown, metric) {
    const categoryTotals = new Map();
    if (breakdown !== "total") {
      entries.forEach((entry) => {
        entry[breakdown].forEach((_, label) => {
          const value = rankingCategoryValue(entry, breakdown, label, metric);
          categoryTotals.set(label, (categoryTotals.get(label) || 0) + value);
        });
      });
    }
    return [...categoryTotals.entries()].sort(byCategory(breakdown)).map((entry) => entry[0]);
  }

  const MEASURE_NAMES = { total: "Total", distance: "Per km", duration: "Per hour" };

  // What an entry's tooltip gives beyond its value: its share of the period's
  // CO2e, and the measures other than `metric`, where the data allows them.
  // The flight panel shows the same, from here, for a finger never hovers.
  function entryFigures(entry, metric, periodKg) {
    const share = periodKg
      ? [
          {
            label: "Share of CO₂e",
            value: `${formatNumber((entry.metrics.totalKg / periodKg) * 100, 1)}%`,
          },
        ]
      : [];
    const others = ["total", "distance", "duration"]
      .filter((measure) => measure !== metric)
      .map((measure) => [measure, rankingMetricValue(entry, measure)])
      .filter(([, other]) => other !== null && other > 0)
      .map(([measure, other]) => ({
        label: measure === "total" ? "CO₂e" : MEASURE_NAMES[measure],
        value: formatRankingValue(other, measure),
      }));
    return [...share, ...others];
  }

  // A ranking entry's tooltip: its `title` where it has a longer one than the
  // label a card draws, or that label in full, its value or its breakdown, then
  // how many flights it holds and its other figures.
  function rankingTooltip(entry, breakdown, metric, periodKg, color) {
    const value = rankingMetricValue(entry, metric);
    const unit = metric === "total" ? massUnit([value]) : undefined;
    const parts =
      breakdown === "total"
        ? []
        : [...entry[breakdown].keys()]
            .map((category) => [category, rankingCategoryValue(entry, breakdown, category, metric)])
            .filter(([, part]) => part > 0)
            .sort(byCategory(breakdown));
    const rows = parts.length
      ? parts.map(([category, part]) => ({
          label: category,
          value: formatRankingValue(part, metric, false, unit),
          color: categoryColor(breakdown, category),
        }))
      : [
          {
            label: MEASURE_NAMES[metric],
            value: formatRankingValue(value, metric, false, unit),
            color,
          },
        ];
    return {
      title: entry.title ?? entry.label,
      rows,
      total:
        parts.length > 1
          ? { label: MEASURE_NAMES[metric], value: formatRankingValue(value, metric, false, unit) }
          : null,
      details: [
        { label: entry.flights === 1 ? "Flight" : "Flights", value: formatNumber(entry.flights) },
        ...entryFigures(entry, metric, periodKg),
      ],
    };
  }

  // rankingTooltip's details as one line of text, for the places a hover
  // never reaches: each ranking row, for a screen reader on the page and for
  // everyone in the "See all" dialog.
  const rankingDetailsText = (entry, breakdown, metric, periodKg) =>
    rankingTooltip(entry, breakdown, metric, periodKg)
      .details.map((detail) => `${detail.label} ${detail.value}`)
      .join(", ");

  // The breakdown in words, for a screen reader: "Economy 250 kg CO₂e, ...".
  const breakdownText = (parts, metric) =>
    parts
      .map(([category, value]) => `${category} ${formatRankingValue(value, metric, true)}`)
      .join(", ");

  // A ranking as an HTML list in the element `id`: rank, label, value, and a
  // bar sized in CSS, split by category when a breakdown is chosen. HTML
  // rather than a canvas because a canvas cannot take focus or reflow, and one
  // tall enough for every flight in a long log passes iOS Safari's canvas size
  // limit and draws blank. Each row is a button that opens the flight panel
  // for its entry, `kind` being the filter it opens on entry.value.
  // `numbered` false leaves the rank column blank, for a list in its own
  // order, such as months in calendar order, where a rank would mislead.
  // `compact` is a card's short list: no rank or flag, and the figures the
  // dialog spells out are a tooltip, with the same text for screen readers.
  function rankingList(
    id,
    entries,
    breakdown,
    metric,
    periodKg,
    kind,
    { numbered = true, compact = false } = {},
  ) {
    const list = $(id);
    // A redraw replaces every row, so take down a tooltip that would be left
    // describing one, and keep the keyboard on the entry it was on.
    if (list.contains(ownerElement())) hideTooltip();
    const held = list.contains(document.activeElement)
      ? document.activeElement.dataset.openPanel
      : null;
    const totals = entries.map((entry) => rankingMetricValue(entry, metric));
    const maximum = Math.max(0, ...totals);
    const categories = rankingCategories(entries, breakdown, metric);
    const span = (className, text = "") => {
      const element = document.createElement("span");
      element.className = className;
      element.textContent = text;
      return element;
    };
    // Each " · " part of a label wraps as a whole, so a flight breaks between
    // its route and its date rather than inside the date. A title wraps as
    // running text: an airport's name can take several lines on a phone.
    const rankingLabel = ({ label, title, flag }) => {
      const element = span("ranking-label");
      if (flag) {
        const mark = span("ranking-flag", flag);
        mark.setAttribute("aria-hidden", "true");
        element.append(mark, " ");
      }
      if (title) {
        element.append(title);
        return element;
      }
      const parts = label.split(" · ");
      parts.forEach((part, index) => {
        if (index) element.append(" ");
        element.append(span("", index < parts.length - 1 ? `${part} ·` : part));
      });
      return element;
    };
    list.replaceChildren(
      ...entries.map((entry, index) => {
        const total = totals[index];
        const item = document.createElement("li");
        const row = document.createElement("button");
        row.type = "button";
        row.className = "ranking-row";
        row.dataset.openPanel = panelKey(kind, entry.value);
        item.append(row);
        const bar = span("ranking-bar");
        bar.setAttribute("aria-hidden", "true");
        const fill = span("ranking-fill");
        fill.style.width = `${maximum ? (total / maximum) * 100 : 0}%`;
        const parts =
          breakdown === "total"
            ? [["Total", total, entryColor(entry.label)]]
            : categories.map((category) => [
                category,
                rankingCategoryValue(entry, breakdown, category, metric),
                categoryColor(breakdown, category),
              ]);
        const present = parts.filter(([, value]) => value > 0);
        present.forEach(([, value, color]) => {
          const segment = span("ranking-segment");
          segment.style.width = `${total ? (value / total) * 100 : 0}%`;
          segment.style.background = color;
          fill.append(segment);
        });
        bar.append(fill);
        row.append(
          ...(compact ? [] : [span("ranking-rank", numbered ? String(index + 1) : "")]),
          // The card has room for an airport's code alone.
          rankingLabel(compact ? { label: entry.label } : entry),
          span("ranking-value", formatRankingValue(total, metric)),
          bar,
        );
        const details = rankingDetailsText(entry, breakdown, metric, periodKg);
        if (compact) {
          const split = breakdown === "total" ? "" : `${breakdownText(present, metric)}; `;
          const { label, title = label } = entry;
          const name = title === label ? "" : `${title}; `;
          row.append(span("visually-hidden", `${name}${split}${details}`));
          tooltipOn(
            row,
            () => rankingTooltip(entry, breakdown, metric, periodKg, entryColor(entry.label)),
            // Over the bar's end, or the middle of its segments' ends, and
            // clear of the row, whose own label sits above its bar.
            () => {
              const box = row.getBoundingClientRect();
              const ends = [...fill.children].map((part) => part.getBoundingClientRect().right);
              const x = ends.length
                ? ends.reduce((value, end) => value + end, 0) / ends.length
                : bar.getBoundingClientRect().left;
              return [x, box.top + 10, box.bottom - 10];
            },
          );
          return item;
        }
        // A breakdown is spelled out under the bar, not left to colour or a
        // hover title: touch screens never show a title, and screen readers
        // need the figures as text.
        if (breakdown !== "total") {
          const categoryList = span("ranking-breakdown");
          present.forEach(([category, value, color]) => {
            const item = span("ranking-breakdown-item");
            const swatch = span("ranking-swatch");
            swatch.style.background = color;
            swatch.setAttribute("aria-hidden", "true");
            item.append(swatch, `${category} ${formatRankingValue(value, metric)}`);
            categoryList.append(item);
          });
          row.append(categoryList);
        }
        // What a hover shows on the page, visible here, where no hover is.
        row.append(span("ranking-details", details));
        return item;
      }),
    );
    if (held) {
      [...list.querySelectorAll(".ranking-row")]
        .find((row) => row.dataset.openPanel === held)
        ?.focus({ preventScroll: true });
    }
  }

  function composition(id, entries, kind) {
    const total = entries.reduce((value, entry) => value + entry[1], 0);
    const bar = $(`${id}-chart`);
    if (bar.contains(ownerElement())) hideTooltip();
    bar.setAttribute("role", "img");
    bar.setAttribute(
      "aria-label",
      entries
        .map(([label, kg]) => `${label}: ${formatNumber(total ? (kg / total) * 100 : 0, 1)}%`)
        .join(", "),
    );
    // The segments take clicks but no focus: the key's rows below are buttons
    // for the same categories.
    bar.replaceChildren(
      ...entries
        .filter(([, kg]) => kg > 0)
        .map(([label, kg]) => {
          const segment = document.createElement("span");
          segment.className = "composition-segment";
          segment.dataset.openPanel = panelKey(kind, label);
          segment.style.width = `${(kg / total) * 100}%`;
          segment.style.background = categoryColor(kind, label);
          tooltipOn(
            segment,
            () => ({
              title: label,
              rows: [
                { label: "CO₂e", value: formatMassText(kg), color: categoryColor(kind, label) },
                { label: "Share", value: `${formatNumber((kg / total) * 100, 1)}%` },
              ],
            }),
            () => {
              const box = segment.getBoundingClientRect();
              return [box.right, box.top + box.height / 2];
            },
          );
          return segment;
        }),
    );

    const legend = $(`${id}-legend`);
    legend.replaceChildren();
    entries.forEach(([label, kg]) => {
      const percentage = total ? (kg / total) * 100 : 0;
      const row = document.createElement("button");
      row.type = "button";
      row.className = "composition-row";
      row.dataset.openPanel = panelKey(kind, label);
      const swatch = document.createElement("span");
      swatch.className = "composition-swatch";
      swatch.style.background = categoryColor(kind, label);
      const name = document.createElement("span");
      name.className = "composition-label";
      name.append(categoryIcon(kind, label), document.createTextNode(label));
      const value = document.createElement("span");
      value.className = "composition-value";
      value.textContent = formatMassText(kg);
      const share = document.createElement("span");
      share.className = "composition-percent";
      share.textContent = `${formatNumber(percentage, 1)}%`;
      row.append(swatch, name, value, share);
      legend.append(row);
    });
  }

  // The key to a chart broken down by cabin or reason, in the element `id`:
  // a swatch, badge and name per category, in the order the chart stacks
  // them, and the upcoming hatch where the chart draws one. Hidden for the
  // total, which is one colour and needs no key.
  // `scope` prefixes each entry's filter kind, as "trend." does for the
  // annual trajectory, whose key covers every year, flown and booked.
  function legend(id, breakdown, categories, { upcoming = false, scope = "" } = {}) {
    const list = $(id);
    list.hidden = breakdown === "total" || !categories.length;
    if (list.hidden) {
      list.replaceChildren();
      return;
    }
    // Each entry is a button that opens the flight panel for its category.
    const item = (key, swatch, ...content) => {
      const element = document.createElement("li");
      const button = document.createElement("button");
      button.type = "button";
      button.className = "legend-button";
      button.dataset.openPanel = key;
      swatch.className = `legend-swatch${swatch.className ? ` ${swatch.className}` : ""}`;
      swatch.setAttribute("aria-hidden", "true");
      button.append(swatch, ...content);
      element.append(button);
      return element;
    };
    const items = categories.map((category) => {
      const swatch = document.createElement("span");
      swatch.style.background = categoryColor(breakdown, category);
      return item(
        panelKey(`${scope}${breakdown}`, category),
        swatch,
        categoryIcon(breakdown, category),
        category,
      );
    });
    if (upcoming) {
      const hatch = document.createElement("span");
      hatch.className = "upcoming";
      items.push(item(panelKey(`${scope}upcoming`, ""), hatch, "Upcoming"));
    }
    list.replaceChildren(...items);
  }

  // `buckets` is what Passport.aggregate.patternBuckets returns, and `kind`
  // the pattern, month or weekday, a column opens the flight panel for.
  function pattern(buckets, breakdown, kind) {
    const { labels, categories, values, totals } = buckets;
    const maximum = Math.max(0, ...totals);
    const theme = chartTheme();
    $("pattern-chart").setAttribute(
      "aria-label",
      labels
        .map((label, index) => {
          const details =
            breakdown === "total"
              ? ""
              : `; ${categories.map((category) => `${category} ${formatMassText(values.get(label).get(category))}`).join(", ")}`;
          return `${label}: ${formatMassText(totals[index])} CO₂e${details}`;
        })
        .join(", "),
    );
    draw("pattern-chart", {
      type: "bar",
      data: {
        labels,
        datasets: categories.map((category) => ({
          label: category,
          data: labels.map((label) => values.get(label).get(category)),
          backgroundColor: breakdownColor(breakdown, category),
          hoverBackgroundColor: breakdownColor(breakdown, category),
          borderSkipped: false,
          borderRadius: stackedBorderRadius(),
          barPercentage: 0.66,
        })),
        valueLabels: { totals, unit: maximum >= 1000 ? "t" : "kg" },
      },
      plugins: [segmentGaps, periodValueLabels],
      options: {
        animation: false,
        responsive: true,
        maintainAspectRatio: false,
        interaction: { mode: "index", intersect: false },
        onClick: clickAlong((index, chart) => select(panelKey(kind, labels[index]), chart.canvas)),
        layout: { padding: { top: 28 } },
        plugins: {
          legend: { display: false },
          tooltip: tooltipOptions(stackTooltip),
        },
        scales: {
          x: {
            stacked: true,
            grid: { display: false },
            border: { color: theme.grid },
            ticks: periodTicks(theme.muted),
          },
          y: {
            stacked: true,
            beginAtZero: true,
            suggestedMax: maximum * 1.12,
            grid: { color: theme.grid },
            border: { display: false },
            ticks: { color: theme.muted, callback: (value) => formatMassAxisTick(value, maximum) },
          },
        },
      },
    });
  }

  // How strongly a year that is not the chosen one is drawn.
  const DIMMED = 0.3;
  const dim = (color) => {
    const hex = /^#[0-9a-f]{6}$/i.test(color) ? color : null;
    return hex
      ? `${hex}${Math.round(DIMMED * 255)
          .toString(16)
          .padStart(2, "0")}`
      : color;
  };

  // `series` is what Passport.aggregate.yearSeries returns; `categories` the
  // breakdown's categories across every flight. With a year chosen, its bars
  // keep their colour and every other year's are dimmed. A click on a year
  // calls `onYear(year)`.
  function trend(series, categories, breakdown, selectedYear, onYear) {
    const chosen = (item) => selectedYear === null || item.year === selectedYear;
    const maximum = Math.max(0, ...series.map((item) => item.completed + item.planned));
    const totals = series.map((item) => item.completed + item.planned);
    const theme = chartTheme();
    const unit = maximum >= 1000 ? "t" : "kg";
    // A label left out for want of room is in the tooltip, which paper has not
    // got. So where a long log's columns are too narrow for its labels there,
    // the years and the values both stand upright, and every one is drawn.
    const longest = devicePixelRatio
      ? widestLabel("trend-chart", [
          ...series.map((item) => item.year),
          ...totals.map((kg) => formatMassText(kg, unit)),
        ])
      : 0;
    const upright = longest + 6 > (PAPER.width - PAPER.axis) / series.length;
    $("trend-chart").setAttribute(
      "aria-label",
      series
        .map((item) => {
          const details =
            breakdown === "total"
              ? ""
              : `; ${categories
                  .map((category) => {
                    const kg = sum(
                      withEmissions(
                        item.rows.filter((row) => visualCategory(row, breakdown) === category),
                      ),
                      "kg",
                    );
                    return `${category} ${formatMassText(kg)}`;
                  })
                  .join(", ")}`;
          return `${item.year}: ${formatMassText(item.completed)} completed${item.planned ? `, ${formatMassText(item.planned)} upcoming` : ""}${details}`;
        })
        .join(", "),
    );
    const datasets = categories.flatMap((category) => {
      const color = breakdownColor(breakdown, category);
      const fill = series.map((item) => (chosen(item) ? color : dim(color)));
      const full = hatchPattern($("trend-chart"), color);
      const faint = hatchPattern($("trend-chart"), color, DIMMED);
      const upcomingPattern = series.map((item) => (chosen(item) ? full : faint));
      const filterCategory = (row) =>
        breakdown === "total" || visualCategory(row, breakdown) === category;
      return [
        {
          label: breakdown === "total" ? "Completed" : `${category} · completed`,
          data: series.map((item) =>
            sum(
              withEmissions(item.rows.filter((row) => row.departed && filterCategory(row))),
              "kg",
            ),
          ),
          backgroundColor: fill,
          hoverBackgroundColor: fill,
          borderSkipped: false,
          borderRadius: stackedBorderRadius(),
          barPercentage: 0.72,
        },
        {
          label: breakdown === "total" ? "Upcoming" : `${category} · upcoming`,
          data: series.map((item) =>
            sum(
              withEmissions(item.rows.filter((row) => !row.departed && filterCategory(row))),
              "kg",
            ),
          ),
          backgroundColor: upcomingPattern,
          hoverBackgroundColor: upcomingPattern,
          swatch: color,
          hatched: true,
          borderColor: fill,
          borderWidth: 1,
          borderSkipped: false,
          borderRadius: stackedBorderRadius(),
          barPercentage: 0.72,
        },
      ];
    });
    draw("trend-chart", {
      type: "bar",
      data: {
        labels: series.map((item) => item.year),
        datasets,
        valueLabels: { totals, unit, upright },
      },
      plugins: [segmentGaps, periodValueLabels],
      options: {
        animation: false,
        responsive: true,
        maintainAspectRatio: false,
        interaction: { mode: "index", intersect: false },
        onClick: clickAlong((index) => onYear(series[index].year)),
        layout: { padding: { top: upright ? longest + 10 : 28 } },
        plugins: {
          legend: { display: false },
          tooltip: tooltipOptions(stackTooltip),
        },
        scales: {
          x: {
            stacked: true,
            grid: { display: false },
            border: { color: theme.grid },
            ticks: periodTicks(
              theme.muted,
              upright ? { autoSkip: false, minRotation: 90, maxRotation: 90 } : {},
            ),
          },
          y: {
            stacked: true,
            beginAtZero: true,
            grid: { color: theme.grid },
            border: { display: false },
            ticks: { color: theme.muted, callback: (value) => formatMassAxisTick(value, maximum) },
          },
        },
      },
    });
  }

  return {
    onSelect,
    entryFigures,
    rankingList,
    composition,
    legend,
    pattern,
    trend,
    setPaper,
    showTooltipAt,
    hideTooltip,
  };
})();
