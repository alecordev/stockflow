// The script of standalone pages. Python writes the text and the controls; this file simulates and
// draws. `programs` holds one function for each model, and #page-data what to show.
const data = JSON.parse(document.getElementById("page-data").textContent);
const MAX_POINTS = 800;
const MAX_SERIES = 8;
const MAX_ROWS = 60;

/** Texts always become text nodes, so nothing in a model can turn into markup. */
function fill(element, attributes, children) {
  for (const [name, value] of Object.entries(attributes)) {
    if (value === true) element.setAttribute(name, "");
    else if (value !== null && value !== false && value !== undefined) {
      element.setAttribute(name, value);
    }
  }
  element.append(...children.flat().filter((child) => child !== null));
  return element;
}
const html = (tag, attributes = {}, ...children) =>
  fill(document.createElement(tag), attributes, children);
const svg = (tag, attributes = {}, ...children) =>
  fill(document.createElementNS("http://www.w3.org/2000/svg", tag), attributes, children);

// -- numbers and dates -----------------------------------------------------------------------

const known = (value) => typeof value === "number" && Number.isFinite(value);
const minus = (text) => text.replace("-", "\u2212");

/** Significant digits with thousands separators, and exponents only at the extremes. */
function format(value, digits = 4) {
  if (!known(value)) return "\u2013";
  if (value === 0) return "0";
  const size = Math.abs(value);
  if (size >= 1e15 || size < 1e-4) {
    const [mantissa, exponent] = value.toExponential(2).split("e");
    return minus(`${Number(mantissa)}e${Number(exponent)}`);
  }
  const maximumFractionDigits = Math.max(0, digits - Math.floor(Math.log10(size)) - 1);
  return minus(value.toLocaleString("en-US", { maximumFractionDigits }));
}

/** Labels of an axis: all with the same scale and as many decimals as the step needs. */
function tickLabels(ticks, step) {
  const size = Math.max(...ticks.map(Math.abs));
  if (size >= 1e15 || size < 1e-3) return ticks.map((tick) => format(tick, 3));
  const scales = [
    [1e12, "T"],
    [1e9, "B"],
    [1e6, "M"],
    [1e3, "K"],
  ];
  const [scale, suffix] = scales.find(([least]) => size >= Math.max(least, 1e4)) ?? [1, ""];
  const digits = Math.max(0, Math.ceil(-Math.log10(step / scale) - 1e-9));
  const options = { minimumFractionDigits: digits, maximumFractionDigits: digits };
  return ticks.map((tick) => {
    if (Math.abs(tick) < step / 1e6) return "0";
    return minus((tick / scale).toLocaleString("en-US", options)) + suffix;
  });
}

function niceTicks(low, high, count) {
  const rough = (high - low) / count;
  const power = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 5, 10].find((factor) => factor * power >= rough * 0.999) * power;
  const ticks = [];
  for (let k = Math.ceil(low / step - 1e-6); k <= high / step + 1e-6; k += 1) ticks.push(k * step);
  return { ticks, step };
}

const instant = (iso) => Date.parse(iso.includes("T") ? `${iso}Z` : iso);
const [HOUR, DAY] = [3600e3, 86400e3];
const FIXED = [1, 5, 15, 30, 60, 300, 900, 1800, 3600, 10800, 21600, 43200, 86400, 172800, 604800, 1209600];

/** Ticks where a calendar changes: at full hours, days, months or years. */
function dateTicks(low, high, count) {
  const rough = (high - low) / count;
  const write = (options) => (moment) =>
    new Date(moment).toLocaleString("en-GB", { timeZone: "UTC", ...options });
  const size = FIXED.map((seconds) => seconds * 1000).find((step) => step >= rough);
  const ticks = [];
  if (size) {
    for (let at = Math.ceil(low / size) * size; at <= high; at += size) ticks.push(at);
    const clock = { hour: "2-digit", minute: "2-digit" };
    const day = write({ day: "numeric", month: "short" });
    if (size >= DAY) {
      const year = (at) => new Date(at).getUTCFullYear();
      const labels = ticks.map((at, i) =>
        i && year(at) === year(ticks[i - 1]) ? day(at) : `${day(at)} ${year(at)}`,
      );
      return { ticks, labels };
    }
    if (size < 60e3) clock.second = "2-digit";
    return {
      ticks,
      labels: ticks.map((at) => (at % DAY === 0 ? day(at) : write(clock)(at))),
    };
  }
  const months = rough / (30.4 * DAY);
  const steps = [1, 2, 3, 6, 12, 24, 60, 120, 240, 600, 1200, 2400, 6000, 12000, 60000, 120000];
  const step = steps.find((item) => item >= months * 0.99) ?? 120000;
  const from = new Date(low);
  let index = from.getUTCFullYear() * 12 + from.getUTCMonth();
  index = Math.ceil(index / step) * step;
  for (; ; index += step) {
    const moment = new Date(0);
    moment.setUTCFullYear(Math.floor(index / 12), index % 12, 1);
    if (moment.getTime() > high || Number.isNaN(moment.getTime())) break;
    if (moment.getTime() >= low) ticks.push(moment.getTime());
  }
  const options = step >= 12 ? { year: "numeric" } : { month: "short", year: "numeric" };
  return { ticks, labels: ticks.map(write(options)) };
}

const showDate = (moment, span) => {
  const text = new Date(moment).toISOString();
  return span < 3 * DAY || moment % DAY !== 0
    ? text.slice(0, span < 3 * HOUR ? 19 : 16).replace("T", " ")
    : text.slice(0, 10);
};

/** Rows for a chart: in each group the one that departs most from the mean, to keep spikes. */
function thin(columns, limit) {
  const count = columns[0].length;
  if (count <= limit) return Array.from({ length: count }, (_, index) => index);
  const spreads = columns.map((values) => {
    let [low, high] = [Infinity, -Infinity];
    for (const value of values) {
      if (value < low) low = value;
      if (value > high) high = value;
    }
    return high - low || 1;
  });
  const rows = [0];
  let from = 1;
  for (let k = 1; k <= limit - 2; k += 1) {
    const to = Math.floor(1 + (k * (count - 2)) / (limit - 2));
    let [best, farthest] = [from, -1];
    columns.forEach((values, column) => {
      let mean = 0;
      for (let i = from; i < to; i += 1) mean += values[i] / (to - from);
      for (let i = from; i < to; i += 1) {
        const far = Math.abs(values[i] - mean) / spreads[column];
        if (far > farthest) [best, farthest] = [i, far];
      }
    });
    rows.push(best);
    from = to;
  }
  rows.push(count - 1);
  return rows;
}

// -- charts ----------------------------------------------------------------------------------

/** Panel: {title, kind, x_label, y_label, dated, series, bands, references, marks, note}. */
function drawPanel(host, panel, name) {
  const { series, bands, references } = panel;
  const phase = panel.kind === "phase";
  const stacked = panel.kind === "stacked";
  const current = series.filter((item) => !item.before);
  const layers = [];
  if (stacked) {
    let below = current[0].y.map(() => 0);
    for (const item of current) {
      const top = item.y.map((value, i) => (value ?? 0) + below[i]);
      layers.push({ item, below, top });
      below = top;
    }
  }

  const width = Math.max(240, Math.round(host.clientWidth));
  const height = width < 480 ? 220 : 270;
  const ys = [];
  const take = (values) => values.forEach((value) => known(value) && ys.push(value));
  for (const item of stacked ? series.filter((other) => other.before) : series) take(item.y);
  for (const layer of layers) take(layer.top);
  for (const band of bands) [band.low, band.high].forEach(take);
  for (const [, value] of references) ys.push(value);
  const xs = series.flatMap((item) => item.x).filter(known);
  const range = (values) =>
    values.reduce(([a, b], v) => [Math.min(a, v), Math.max(b, v)], [Infinity, -Infinity]);
  let [x0, x1] = xs.length ? range(xs) : [0, 1];
  let [y0, y1] = ys.length ? range(ys) : [0, 1];
  if (stacked || panel.kind === "area" || (!phase && y0 > 0 && y0 < y1 / 2)) y0 = Math.min(0, y0);
  if (stacked || panel.kind === "area") y1 = Math.max(0, y1);
  if (y1 - y0 <= Math.abs(y1) * 1e-9) {
    const pad = Math.abs(y1) * 0.1 || 1;
    [y0, y1] = [y0 - pad, y1 + pad];
  } else {
    const pad = (y1 - y0) * 0.06;
    [y0, y1] = [y0 === 0 ? 0 : y0 - pad, y1 === 0 ? 0 : y1 + pad];
  }
  if (x1 === x0) [x0, x1] = [x0 - 1, x1 + 1];
  if (phase) [x0, x1] = [x0 - (x1 - x0) * 0.04, x1 + (x1 - x0) * 0.04];

  const vertical = niceTicks(y0, y1, 5);
  const yLabels = tickLabels(vertical.ticks, vertical.step);
  const left = 12 + 6.6 * Math.max(...yLabels.map((text) => text.length));
  const [right, top, bottom] = [14, 10, 38];
  const X = (value) => left + ((value - x0) / (x1 - x0)) * (width - left - right);
  const Y = (value) => height - bottom - ((value - y0) / (y1 - y0)) * (height - top - bottom);
  const wanted = Math.max(2, Math.floor((width - left) / 90));
  let horizontal;
  if (panel.dated) horizontal = dateTicks(x0, x1, wanted);
  else {
    const found = niceTicks(x0, x1, wanted);
    horizontal = { ticks: found.ticks, labels: tickLabels(found.ticks, found.step) };
  }

  const path = (x, y) => {
    let [text, open] = ["", false];
    for (let i = 0; i < x.length; i += 1) {
      if (!known(y[i]) || !known(x[i])) open = false;
      else {
        text += `${open ? "L" : "M"}${X(x[i]).toFixed(1)},${Y(y[i]).toFixed(1)}`;
        open = true;
      }
    }
    return text;
  };
  const between = (x, low, high) => {
    const back = [...x].reverse();
    return `${path(x, high)}${path(back, [...low].reverse()).replace("M", "L")}z`;
  };

  const marks = [];
  vertical.ticks.forEach((tick, i) => {
    const y = Y(tick);
    marks.push(svg("line", { class: "grid", x1: left, x2: width - right, y1: y, y2: y }));
    const at = { class: "tick", x: left - 6, y: y + 4, "text-anchor": "end" };
    marks.push(svg("text", at, yLabels[i]));
  });
  marks.push(
    svg("line", { class: "base", x1: left, x2: width - right, y1: height - bottom, y2: height - bottom }),
  );
  horizontal.ticks.forEach((tick, i) => {
    const text = horizontal.labels[i];
    const half = text.length * 3.2;
    const x = Math.min(Math.max(X(tick), left - 6 + half), width - half);
    const at = { class: "tick", x, y: height - bottom + 16, "text-anchor": "middle" };
    marks.push(svg("text", at, text));
  });
  marks.push(
    svg("text", { class: "tick", x: width - right, y: height - 4, "text-anchor": "end" }, panel.x_label),
  );
  for (const band of bands) {
    const shape = svg("path", { class: `fill c${band.color ?? 0}`, d: between(band.x, band.low, band.high) });
    shape.style.opacity = band.alpha;
    marks.push(shape);
  }
  for (const { item, below, top: above } of layers) {
    marks.push(svg("path", { class: `layer c${item.color}`, d: between(item.x, below, above) }));
  }
  for (const [label, value] of references) {
    const y = Y(value);
    marks.push(svg("line", { class: "reference", x1: left, x2: width - right, y1: y, y2: y }));
    const at = { class: "tick", x: width - right, y: y - 4, "text-anchor": "end" };
    marks.push(svg("text", at, label));
  }
  for (const [label, value] of panel.marks) {
    const x = X(value);
    if (x < left || x > width - right) continue;
    marks.push(svg("line", { class: "reference", x1: x, x2: x, y1: top, y2: height - bottom }));
    const near = x > width / 2;
    const at = { class: "tick", x: near ? x - 5 : x + 5, y: top + 10 };
    marks.push(svg("text", { ...at, "text-anchor": near ? "end" : "start" }, label));
  }
  for (const item of [...series].sort((a, b) => Number(Boolean(b.before)) - Number(Boolean(a.before)))) {
    if (stacked && !item.before) continue;
    if (item.points) {
      item.x.forEach((x, i) => {
        if (known(item.y[i])) {
          marks.push(svg("circle", { class: `point c${item.color}`, cx: X(x), cy: Y(item.y[i]), r: 3.5 }));
        }
      });
      continue;
    }
    if (panel.kind === "area" && !item.before) {
      const zero = item.y.map(() => Math.max(y0, 0));
      marks.push(svg("path", { class: `fill c${item.color}`, d: between(item.x, zero, item.y) }));
    }
    const kind = `curve c${item.color}${item.before ? " before" : ""}`;
    marks.push(svg("path", { class: kind, d: path(item.x, item.y) }));
    if (phase && !item.before) {
      const last = item.x.length - 1;
      const at = (i, more) =>
        svg("circle", { class: `point${more} c${item.color}`, cx: X(item.x[i]), cy: Y(item.y[i]), r: 4.5 });
      marks.push(at(0, " start"), at(last, ""));
    }
  }

  const cross = svg("g", {});
  const label = `${name}${panel.title ? `, ${panel.title}` : ""}. ${panel.y_label} against ${panel.x_label}. The arrow keys show values; a table follows.`;
  const picture = svg(
    "svg",
    { viewBox: `0 0 ${width} ${height}`, role: "img", tabindex: 0, "aria-label": label },
    marks,
    cross,
  );
  const tip = html("div", { class: "tip", role: "status", hidden: true });

  const nearest = (values, x) => {
    let [low, high] = [0, values.length - 1];
    while (high - low > 1) {
      const middle = (low + high) >> 1;
      if (values[middle] <= x) low = middle;
      else high = middle;
    }
    return x - values[low] <= values[high] - x ? low : high;
  };
  const lead = current.find((item) => !item.points) ?? current[0];
  let place = 0;
  const show = (index) => {
    place = Math.min(Math.max(index, 0), lead.x.length - 1);
    const x = lead.x[place];
    const rows = [];
    const dots = [];
    const dot = (item, i, y) =>
      dots.push(svg("circle", { class: `point c${item.color}`, cx: X(item.x[i]), cy: Y(y), r: 4 }));
    const row = (color, text, value) =>
      rows.push(html("span", { class: `c${color}` }, html("i"), text, html("em", {}, value)));
    let head = "";
    if (phase) {
      head = lead.when ? lead.when[place] : "";
      for (const item of current) {
        const i = Math.min(place, item.x.length - 1);
        row(item.color, item.label, `${format(item.x[i])}, ${format(item.y[i])}`);
        dot(item, i, item.y[i]);
      }
    } else {
      head = panel.dated ? showDate(x, x1 - x0) : `${panel.x_label}: ${format(x, 5)}`;
      dots.push(svg("line", { class: "cross", x1: X(x), x2: X(x), y1: top, y2: height - bottom }));
      for (const item of current) {
        const i = nearest(item.x, x);
        if (item.points && Math.abs(X(item.x[i]) - X(x)) > 6) continue;
        const layer = layers.find((other) => other.item === item);
        row(item.color, item.label, format(item.y[i]));
        const y = layer ? layer.top[i] : item.y[i];
        if (known(y)) dot(item, i, y);
      }
      for (const band of bands) {
        const i = nearest(band.x, x);
        row(band.color ?? 0, band.label, `${format(band.low[i])} \u2013 ${format(band.high[i])}`);
      }
      const old = series.find((item) => item.before);
      if (old && current.length === 1) row(old.color, "Before", format(old.y[nearest(old.x, x)]));
    }
    cross.replaceChildren(...dots);
    tip.replaceChildren(...(head ? [html("b", {}, head)] : []), ...rows);
    tip.hidden = false;
    const scale = picture.clientWidth / width;
    const at = X(x) * scale;
    const room = host.clientWidth - tip.offsetWidth;
    const beside = at + 14 <= room ? at + 14 : at - 14 - tip.offsetWidth;
    tip.style.left = `${Math.max(0, Math.min(beside, room))}px`;
    tip.style.top = `${picture.offsetTop + 4}px`;
  };
  const hide = () => {
    cross.replaceChildren();
    tip.hidden = true;
  };
  const follow = (event) => {
    const box = picture.getBoundingClientRect();
    const [px, py] = [event.clientX - box.left, event.clientY - box.top].map(
      (value) => (value * width) / box.width,
    );
    if (!phase) {
      show(nearest(lead.x, x0 + ((px - left) / (width - left - right)) * (x1 - x0)));
      return;
    }
    let [best, least] = [0, Infinity];
    lead.x.forEach((x, i) => {
      const far = (X(x) - px) ** 2 + (Y(lead.y[i]) - py) ** 2;
      if (far < least) [best, least] = [i, far];
    });
    show(best);
  };
  if (lead) {
    picture.addEventListener("pointermove", follow);
    picture.addEventListener("pointerdown", follow);
    picture.addEventListener("pointerleave", hide);
    picture.addEventListener("blur", hide);
    picture.addEventListener("keydown", (event) => {
      const jump = Math.max(1, Math.round(lead.x.length / 50));
      const goal = {
        ArrowRight: place + jump,
        ArrowLeft: place - jump,
        Home: 0,
        End: lead.x.length - 1,
      }[event.key];
      if (event.key === "Escape") hide();
      if (goal === undefined) return;
      event.preventDefault();
      show(goal);
    });
  }

  const legend = [];
  if (current.length + bands.length > 1 || series.length > current.length) {
    for (const item of current) {
      const shape = item.points ? "dot" : stacked ? "block" : "";
      legend.push(html("li", { class: `c${item.color}` }, html("i", { class: shape }), item.label));
    }
    for (const band of bands) {
      const patch = html("i", { class: "block" });
      patch.style.opacity = band.alpha;
      legend.push(html("li", { class: `c${band.color ?? 0}` }, patch, band.label));
    }
    if (series.length > current.length) {
      legend.push(html("li", {}, html("i", { class: "dashed" }), "Before the last change"));
    }
  }
  host.replaceChildren(
    ...(panel.title ? [html("h4", {}, panel.title)] : []),
    ...(legend.length ? [html("ul", { class: "legend" }, legend)] : []),
    html("div", { class: "axis" }, panel.y_label),
    picture,
    tip,
    ...(panel.note ? [html("p", { class: "note" }, panel.note)] : []),
  );
}

/** Runs `draw` now and whenever the width of the element changes. */
function onWidth(element, draw) {
  let width = element.clientWidth;
  new ResizeObserver(() => {
    if (element.clientWidth === width || element.clientWidth === 0) return;
    width = element.clientWidth;
    draw();
  }).observe(element);
}

function table(head, rows, caption) {
  const cell = (tag) => (value, column) =>
    html(tag, { class: column ? "n" : null, scope: tag === "th" ? "col" : null }, String(value));
  return html(
    "div",
    { class: "scroll", tabindex: 0, role: "region", "aria-label": caption },
    html(
      "table",
      {},
      html("thead", {}, html("tr", {}, head.map(cell("th")))),
      html("tbody", {}, rows.map((row) => html("tr", {}, row.map(cell("td"))))),
    ),
  );
}

/** A figure with one plot for each panel and a table of its numbers. */
function chartView(root) {
  const plots = root.querySelector(".plots");
  const values = root.querySelector("details.values");
  const name = root.dataset.name;
  let panels = [];
  const draw = () => {
    while (plots.children.length > panels.length) plots.lastChild.remove();
    while (plots.children.length < panels.length) plots.append(html("div", { class: "plot" }));
    panels.forEach((panel, index) => drawPanel(plots.children[index], panel, name));
  };
  const list = () => {
    if (!values?.open) return;
    const parts = panels.map((panel) => {
      const shown = panel.series.filter((item) => !item.before);
      const x = shown[0].x;
      const every = Math.max(1, Math.ceil(x.length / MAX_ROWS));
      const rows = x.map((_, i) => i).filter((i) => i % every === 0 || i === x.length - 1);
      const when = (i) => (panel.dated ? showDate(x[i], x.at(-1) - x[0]) : format(x[i], 6));
      const same = shown.filter((item) => item.x.length === x.length);
      const head = [panel.x_label, ...same.map((item) => item.label)];
      const body = rows.map((i) => [when(i), ...same.map((item) => format(item.y[i], 6))]);
      const more = every > 1 ? html("p", { class: "note" }, `${rows.length} of ${x.length} points`) : null;
      return [table(head, body, `${name}, values`), more];
    });
    values.querySelector(".table").replaceChildren(...parts.flat().filter(Boolean));
  };
  values?.addEventListener("toggle", list);
  onWidth(plots, draw);
  return (next) => {
    panels = next;
    draw();
    list();
  };
}

const axis = (label, unit) => (unit ? `${label} (${unit})` : label);

/** The panels of a chart from live results: one unit on each axis, colours follow the variable. */
function livePanels(spec, lab, now, before) {
  const info = lab.info;
  const dated = now.dates !== null;
  const moments = (result) => (dated ? result.dates.map(instant) : result.time);
  const units = [...new Set(spec.y.map((id) => info.get(id).unit))];
  const phase = spec.kind === "phase";
  return units.map((unit) => {
    const members = spec.y.filter((id) => info.get(id).unit === unit);
    const shown = members.slice(0, MAX_SERIES);
    const lines = (result, old) => {
      const columns = shown.map((id) => result.series[id]);
      const across = phase ? result.series[spec.x] : moments(result);
      const rows = thin(phase ? [...columns, across] : columns, MAX_POINTS);
      const x = rows.map((i) => across[i]);
      if (old && spec.kind === "stacked") {
        const total = rows.map((i) => columns.reduce((sum, values) => sum + values[i], 0));
        return [{ label: "Total", x, y: total, color: spec.y.indexOf(shown.at(-1)) % MAX_SERIES, before: true }];
      }
      const when = phase && rows.map((i) => result.dates?.[i] ?? `Time: ${format(result.time[i], 5)}`);
      return shown.map((id, column) => ({
        label: info.get(id).label,
        x,
        y: rows.map((i) => columns[column][i]),
        when,
        color: spec.y.indexOf(id) % MAX_SERIES,
        before: old,
      }));
    };
    const single = members.length === 1 ? info.get(members[0]).label : "Value";
    const left = members.length - shown.length;
    return {
      title: "",
      kind: spec.kind,
      x_label: phase ? axis(info.get(spec.x).label, info.get(spec.x).unit) : dated ? "Date" : lab.time,
      y_label: axis(single, unit),
      dated: dated && !phase,
      series: [...lines(now, false), ...(before ? lines(before, true) : [])],
      bands: [],
      references: [],
      marks: [],
      note: left > 0 ? `${left} more series are not shown` : "",
    };
  });
}

// -- maps ------------------------------------------------------------------------------------

function mapView(root) {
  const host = root.querySelector(".map");
  const name = root.dataset.name;
  const id = `${root.id}-time`;
  const slider = html("input", { type: "range", id, min: 0, step: 1 });
  const output = html("output", { for: id });
  const canvas = html("div");
  const scale = html("div", { class: "scale" });
  const values = html("details", { class: "values" }, html("summary", {}, "Values at this time"));
  const list = html("div");
  values.append(list);
  host.append(
    canvas,
    scale,
    html("div", { class: "moment" }, html("label", { for: id }, "Time"), slider, output),
    values,
  );
  let [spec, result] = [null, null];

  const extent = (ids) => {
    let [low, high] = [Infinity, -Infinity];
    for (const key of ids) {
      for (const value of result.series[key]) {
        if (known(value)) [low, high] = [Math.min(low, value), Math.max(high, value)];
      }
    }
    return low <= high ? [low, high] : [0, 0];
  };

  /** The page opens at the moment with most to see: the end of an epidemic looks empty. */
  const highest = () => {
    const sums = result.time.map((_, i) =>
      spec.places.reduce((sum, place) => sum + Math.abs(result.series[place.color][i] ?? 0), 0),
    );
    return sums.reduce((best, value, i) => (value > sums[best] ? i : best), 0);
  };

  function draw() {
    if (!result) return;
    const now = Number(slider.value);
    const { places } = spec;
    const geographic = spec.coordinates === "geographic";
    const middle = places.reduce((sum, place) => sum + place.y, 0) / places.length;
    const squeeze = geographic ? Math.max(0.2, Math.cos((middle * Math.PI) / 180)) : 1;
    const every = [...places.map((p) => [p.x, p.y]), ...places.flatMap((p) => p.shape.flat())];
    const bounds = (k) => {
      const start = [Infinity, -Infinity];
      return every.reduce(([a, b], point) => [Math.min(a, point[k]), Math.max(b, point[k])], start);
    };
    const [[x0, x1], [y0, y1]] = [bounds(0), bounds(1)];
    const width = Math.max(240, canvas.clientWidth);
    const pad = 48;
    const [wide, tall] = [(x1 - x0) * squeeze || 1, y1 - y0 || 1];
    const zoom = Math.min((width - 2 * pad) / wide, 420 / tall);
    const height = Math.max(220, tall * zoom + 2 * pad);
    const X = (x) => width / 2 + (x - (x0 + x1) / 2) * squeeze * zoom;
    const Y = (y) => height / 2 - (y - (y0 + y1) / 2) * zoom;

    const [low, high] = extent(places.map((place) => place.color));
    const far = Math.max(Math.abs(low), Math.abs(high)) || 1;
    const mix = (value) => {
      if (!known(value)) return "var(--sunken)";
      if (low < 0) {
        const share = Math.round((Math.abs(value) / far) * 100);
        const end = value < 0 ? "var(--negative)" : "var(--positive)";
        return `color-mix(in oklab, ${end} ${share}%, var(--panel))`;
      }
      const share = high > low ? Math.round(8 + ((value - low) / (high - low)) * 92) : 50;
      return `color-mix(in oklab, var(--water) ${share}%, var(--panel))`;
    };
    const biggest = spec.size ? extent(places.map((place) => place.size))[1] || 1 : 1;
    const radius = (place) => {
      if (!spec.size) return 14;
      const value = result.series[place.size][now];
      return 4 + 24 * Math.sqrt(Math.max(0, known(value) ? value : 0) / biggest);
    };

    const marks = [];
    for (const place of places) {
      if (!place.shape.length) continue;
      const d = place.shape
        .map((ring) => `M${ring.map(([x, y]) => `${X(x).toFixed(1)},${Y(y).toFixed(1)}`).join("L")}z`)
        .join("");
      const shape = svg("path", { class: "place", d, "fill-rule": "evenodd" });
      shape.style.fill = mix(result.series[place.color][now]);
      marks.push(shape);
    }
    if (spec.flows.length) {
      const at = new Map(places.map((place) => [place.name, place]));
      const most = Math.max(...extent(spec.flows.map((flow) => flow.variable)).map(Math.abs)) || 1;
      const strength = (flow) => Math.abs(result.series[flow.variable][now] ?? 0);
      const shown = [...spec.flows].sort((a, b) => strength(b) - strength(a)).slice(0, 200);
      for (const flow of shown) {
        const value = result.series[flow.variable][now];
        if (!known(value) || Math.abs(value) < most * 1e-3) continue;
        const ends = [at.get(flow.from), at.get(flow.to)];
        if (value < 0) ends.reverse();
        const [a, b] = ends.map((place) => ({ x: X(place.x), y: Y(place.y), r: radius(place) }));
        const length = Math.hypot(b.x - a.x, b.y - a.y) || 1;
        const [ux, uy] = [(b.x - a.x) / length, (b.y - a.y) / length];
        const bow = Math.min(40, length * 0.18);
        const c = { x: (a.x + b.x) / 2 - uy * bow, y: (a.y + b.y) / 2 + ux * bow };
        const thick = 1 + (7 * Math.abs(value)) / most;
        const head = 5 + thick;
        const reach = Math.hypot(b.x - c.x, b.y - c.y) || 1;
        const [vx, vy] = [(b.x - c.x) / reach, (b.y - c.y) / reach];
        const tip = { x: b.x - vx * (b.r + 3), y: b.y - vy * (b.r + 3) };
        const neck = { x: tip.x - vx * head, y: tip.y - vy * head };
        const away = Math.hypot(c.x - a.x, c.y - a.y) || 1;
        const from = { x: a.x + ((c.x - a.x) / away) * a.r, y: a.y + ((c.y - a.y) / away) * a.r };
        const d = `M${from.x},${from.y}Q${c.x},${c.y} ${neck.x},${neck.y}`;
        const line = svg("path", { class: "flow", d, "stroke-width": thick });
        const wing = head * 0.6;
        const points = [
          [tip.x, tip.y],
          [neck.x - vy * wing, neck.y + vx * wing],
          [neck.x + vy * wing, neck.y - vx * wing],
        ];
        line.append(svg("title", {}, `${flow.from} to ${flow.to}: ${format(value)} ${spec.flow_unit}`));
        marks.push(line, svg("path", { class: "head", d: `M${points.map(String).join("L")}z` }));
      }
    }
    for (const place of places) {
      const value = result.series[place.color][now];
      const r = radius(place);
      const at = { cx: X(place.x), cy: Y(place.y), r };
      if (!place.shape.length || spec.size) {
        const circle = svg("circle", { class: "place", ...at });
        if (place.shape.length) circle.style.fillOpacity = 0.6;
        circle.style.fill = mix(value);
        circle.append(svg("title", {}, `${place.label}: ${format(value)} ${spec.unit}`));
        marks.push(circle);
      }
      const under = place.shape.length && !spec.size ? 4 : r + 14;
      marks.push(svg("text", { x: at.cx, y: at.cy + under }, `${place.label} ${format(value, 3)}`));
    }
    const moment = result.dates ? result.dates[now].replace("T", " ") : `${format(result.time[now], 5)} ${spec.time_unit}`;
    const about = `${name} at ${moment}. The values follow as a table.`;
    canvas.replaceChildren(
      svg("svg", { viewBox: `0 0 ${width} ${height}`, role: "img", "aria-label": about }, marks),
    );
    output.textContent = moment;
    slider.setAttribute("aria-valuetext", moment);
    slider.style.setProperty("--fill", `${(now / Math.max(1, slider.max)) * 100}%`);
    const bar = html("i");
    const stops = [0, 0.25, 0.5, 0.75, 1].map((share) => mix(low + share * (high - low)));
    bar.style.background = `linear-gradient(to right, ${stops.join(", ")})`;
    scale.replaceChildren(format(low, 3), bar, `${format(high, 3)} ${spec.unit}`);
    const head = ["Place", axis(spec.color_label, spec.unit)];
    const rows = places.map((place) => [place.label, format(result.series[place.color][now])]);
    if (spec.size) {
      head.push(axis(spec.size_label, spec.size_unit));
      rows.forEach((row, i) => row.push(format(result.series[places[i].size][now])));
    }
    list.replaceChildren(table(head, rows, `${name}, values`));
  }
  slider.addEventListener("input", draw);
  onWidth(canvas, draw);
  return (nextSpec, nextResult) => {
    const first = result === null;
    [spec, result] = [nextSpec, nextResult];
    slider.max = result.time.length - 1;
    if (first) slider.value = highest();
    draw();
  };
}

// -- live models -----------------------------------------------------------------------------

/** Simulates in a worker so that the page stays responsive; only the latest wish counts. */
function simulator(index) {
  const PATIENCE = 400; // milliseconds that an outdated run may still take
  let [url, worker, direct, running, waiting, timer] = [null, null, null, null, null, 0];

  const settle = (answer) => {
    const { done } = running;
    running = null;
    clearTimeout(timer);
    timer = 0;
    done(answer, waiting === null);
    next();
  };
  const alone = () => {
    direct = programs[index]();
    waiting = waiting ?? running;
    running = null;
    next();
  };
  const start = () => {
    try {
      url ??= URL.createObjectURL(
        new Blob(
          [
            `const stockflow = (${programs[index]})();
onmessage = ({ data: [overrides, options] }) => {
  let answer;
  try { answer = { result: stockflow.simulate(overrides, options) }; }
  catch (error) { answer = { error: error.message }; }
  postMessage(answer);
};`,
          ],
          { type: "text/javascript" },
        ),
      );
      worker = new Worker(url);
      worker.onmessage = (event) => settle(event.data);
      worker.onerror = () => {
        worker.terminate();
        worker = null;
        alone(); // some browsers allow no workers in files
      };
    } catch {
      alone();
    }
  };
  const next = () => {
    if (running || !waiting) return;
    [running, waiting] = [waiting, null];
    running.since = performance.now();
    if (direct) {
      timer = setTimeout(() => {
        const { overrides, options } = running;
        try {
          settle({ result: direct.simulate(overrides, options) });
        } catch (error) {
          settle({ error: error.message });
        }
      }, 120);
      return;
    }
    if (!worker) start();
    worker?.postMessage([running.overrides, running.options]);
  };
  return (overrides, options, done) => {
    waiting = { overrides, options, done };
    if (running && direct) {
      clearTimeout(timer);
      running = null;
    } else if (running && !timer) {
      timer = setTimeout(
        () => {
          timer = 0;
          if (!running || !waiting) return;
          worker.terminate();
          [worker, running] = [null, null];
          next();
        },
        Math.max(0, PATIENCE - (performance.now() - running.since)),
      );
    }
    next();
  };
}

function csv(result, ids) {
  const quote = (value) => (/[",\n]/.test(value) ? `"${value.replaceAll('"', '""')}"` : value);
  const head = ["time", ...(result.dates ? ["date"] : []), ...ids];
  const rows = result.time.map((time, i) =>
    [time, ...(result.dates ? [result.dates[i]] : []), ...ids.map((id) => result.series[id][i])].join(","),
  );
  return `${[head.map(quote).join(","), ...rows].join("\r\n")}\r\n`;
}

function startLab(root) {
  const lab = data.labs[Number(root.dataset.lab)];
  lab.info = new Map(lab.variables.map((item) => [item.id, item]));
  const simulate = simulator(lab.program);
  const values = new Map(lab.constants.map((item) => [item.id, item.value]));
  const places = new Map(lab.constants.map((item) => [item.id, item]));
  const status = root.querySelector(".status");
  const views = [...root.querySelectorAll("[data-chart]")].map((element) => {
    const set = chartView(element);
    const spec = lab.charts[Number(element.dataset.chart)];
    return () => set(livePanels(spec, lab, latest, before));
  });
  for (const element of root.querySelectorAll("[data-map]")) {
    const set = mapView(element);
    const spec = lab.maps[Number(element.dataset.map)];
    views.push(() => set(spec, withConstants(spec, latest)));
  }
  let [latest, before, moving, slow] = [null, null, false, 0];
  let used = new Map(values); // constants of the latest result

  /** A map may show constants too, such as the area of a region. */
  const withConstants = (spec, result) => {
    const ids = spec.places.flatMap((place) => [place.color, place.size]);
    const steady = ids.filter((id) => id !== null && !Object.hasOwn(result.series, id));
    if (!steady.length) return result;
    const added = steady.map((id) => [id, result.time.map(() => used.get(id))]);
    return { ...result, series: { ...result.series, ...Object.fromEntries(added) } };
  };

  const run = () => {
    clearTimeout(slow);
    slow = setTimeout(() => {
      status.className = "status";
      status.textContent = "Simulating\u2026";
    }, 500);
    const changed = lab.constants.filter((item) => values.get(item.id) !== item.model);
    // A null prototype, because an id may be __proto__; entries keep it an own property.
    const overrides = Object.create(null);
    for (const item of changed) overrides[item.id] = values.get(item.id);
    const wanted = new Map(values);
    simulate(overrides, lab.options, ({ result, error }, last) => {
      if (last) {
        clearTimeout(slow);
        status.className = error ? "status failed" : "status";
        status.textContent = error ? `The model cannot run with these values: ${error}` : "";
        root.classList.toggle("stale", Boolean(error));
      }
      if (!result) return;
      [latest, used] = [result, wanted];
      requestAnimationFrame(() => views.forEach((draw) => draw()));
    });
  };
  const change = () => {
    if (!moving && latest) before = latest;
  };

  const controls = [...root.querySelectorAll("[data-constant]")].map((element) => {
    const item = places.get(element.dataset.constant);
    const number = element.querySelector("input[type=number]");
    const range = element.querySelector("input[type=range]");
    const show = () => {
      const value = values.get(item.id);
      if (document.activeElement !== number || Number(number.value) !== value) number.value = value;
      number.removeAttribute("aria-invalid");
      if (!range) return;
      // A typed value may lie outside the usual range; the slider stretches to include it.
      range.min = Math.min(item.low, value);
      range.max = Math.max(item.high, value);
      range.value = value;
      const share = (value - range.min) / (range.max - range.min || 1);
      range.style.setProperty("--fill", `${share * 100}%`);
    };
    const set = (value) => {
      change();
      values.set(item.id, value);
      show();
      mark();
      run();
    };
    range?.addEventListener("input", () => {
      set(Number(range.value));
      moving = true;
    });
    // Until a drag ends, or typing, the curve to compare with is the one from before it.
    element.addEventListener("change", () => {
      moving = false;
    });
    number.addEventListener("input", () => {
      const value = number.valueAsNumber;
      if (Number.isFinite(value)) {
        set(value);
        moving = true;
      } else number.setAttribute("aria-invalid", "true");
    });
    number.addEventListener("blur", show);
    return show;
  });

  const buttons = [...root.querySelectorAll("[data-scenario]")];
  const about = root.querySelector(".about");
  const preset = (index) =>
    new Map([
      ...lab.constants.map((item) => [item.id, item.value]),
      ...(index < 0 ? [] : lab.scenarios[index].set),
    ]);
  const mark = () => {
    let chosen = null;
    for (const button of buttons) {
      const goal = preset(Number(button.dataset.scenario));
      const same = chosen === null && [...goal].every(([id, value]) => values.get(id) === value);
      if (same) chosen = Number(button.dataset.scenario);
      button.setAttribute("aria-pressed", String(same));
    }
    if (about) about.textContent = lab.scenarios[chosen]?.description ?? "";
  };
  const apply = (index) => {
    moving = false;
    change();
    for (const [id, value] of preset(index)) values.set(id, value);
    controls.forEach((show) => show());
    mark();
    run();
  };
  for (const button of buttons) {
    button.addEventListener("click", () => apply(Number(button.dataset.scenario)));
  }
  root.querySelector("[data-action=reset]").addEventListener("click", () => {
    apply(-1);
  });
  root.querySelector("[data-action=download]").addEventListener("click", () => {
    if (!latest) return;
    const text = csv(latest, lab.variables.map((item) => item.id));
    const link = html("a", {
      href: URL.createObjectURL(new Blob([text], { type: "text/csv" })),
      download: `${lab.name}.csv`,
    });
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 10000);
  });
  controls.forEach((show) => show());
  mark();
  run();
}

// -- start -----------------------------------------------------------------------------------

for (const element of document.querySelectorAll("[data-static-chart]")) {
  const panels = data.charts[Number(element.dataset.staticChart)].map((panel) => {
    const axes = panel.x.map((values) => (panel.dated ? values.map(instant) : values));
    const place = (item) => ({ ...item, x: axes[item.x] });
    const marks = panel.marks.map(([label, at]) => [label, panel.dated ? instant(at) : at]);
    return { ...panel, marks, series: panel.series.map(place), bands: panel.bands.map(place) };
  });
  chartView(element)(panels);
}
for (const element of document.querySelectorAll("[data-static-map]")) {
  const { spec, result } = data.maps[Number(element.dataset.staticMap)];
  mapView(element)(spec, result);
}
for (const element of document.querySelectorAll("[data-lab]")) startLab(element);
