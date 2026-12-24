/** Preview and import of measured data. Reads simple CSV; an Excel file gets a made-up workbook. */
const WORKBOOK = {
  Cases: "date,region,cases (person)\n2020-03-04,north,4\n2020-03-04,south,2\n2020-03-11,north,19\n2020-03-11,south,\n2020-03-18,north,61\n2020-03-18,south,33\n2020-03-25,north,140\n2020-03-25,south,90\n",
  Beds: "day,beds in use\n0,12\n7,18\n14,41\n21,88\n",
};
const DATE = /^\d{4}-\d{2}-\d{2}/;

/** Fields of a `multipart/form-data` body, with the file as text and its name. */
export async function readForm(request, raw) {
  const form = await new Response(raw, { headers: { "content-type": request.headers["content-type"] } }).formData();
  const file = form.get("file");
  return { name: file.name, text: await file.text(), sheet: form.get("sheet"), body: JSON.parse(form.get("body") ?? "null") };
}

function readTable({ name, text, sheet }) {
  const excel = name.endsWith(".xlsx");
  const sheets = excel ? Object.keys(WORKBOOK) : [];
  const chosen = excel ? (sheet ?? sheets[0]) : null;
  const lines = (excel ? WORKBOOK[chosen] : text.replace(/^\uFEFF/, "")).split(/\r?\n/).filter((line) => line.trim());
  if (lines.length < 2) throw Object.assign(new Error(), { detail: "The file has no rows below the header." });
  const mark = [";", "\t", ","].find((item) => lines[0].includes(item)) ?? ",";
  const [header, ...rows] = lines.map((line) => line.split(mark).map((cell) => cell.trim()));
  return { sheets, sheet: chosen, header, rows };
}

export function previewOf(file) {
  const { sheets, sheet, header, rows } = readTable(file);
  const columns = header.map((name, at) => {
    const cells = rows.map((row) => row[at] ?? "").filter(Boolean);
    const kind = cells.every((cell) => DATE.test(cell)) ? "date" : cells.every((cell) => Number.isFinite(Number(cell))) ? "number" : "text";
    const values = [...new Set(cells)];
    return { name, kind, missing: rows.length - cells.length, examples: cells.slice(0, 3), values: values.length <= 50 ? values : null };
  });
  const time = (columns.find((column) => column.kind === "date") ?? columns.find((column) => column.kind === "number"))?.name ?? null;
  return {
    sheets, sheet, rows: rows.length, columns, preview: rows.slice(0, 20).map((row) => header.map((_, at) => row[at] || null)),
    suggestion: { time, series: columns.filter((column) => column.kind === "number" && column.name !== time).map((column) => column.name) },
    warnings: [],
  };
}

/** `patch` writes the changed definition into the text; `read` gives the definition of a text. */
export function importOf(file, { read, patch }) {
  const { source, format, options } = file.body;
  const definition = structuredClone(read({ source, format }));
  const { header, rows } = readTable({ ...file, sheet: options.sheet });
  const at = (name) => header.indexOf(name);
  const warnings = [];
  const dated = rows.some((row) => DATE.test(row[at(options.time)]));
  definition.time ??= {};
  if (dated && !definition.time.unit) {
    definition.time.unit = options.unit ?? "day";
    warnings.push(`The model had no unit of time. It is now '${definition.time.unit}'.`);
  }
  if (dated && !definition.time.origin) {
    definition.time.origin = options.origin ?? rows.map((row) => row[at(options.time)]).sort()[0];
    if (!options.origin) warnings.push(`The model had no date for time 0. It is now ${definition.time.origin}, the first date of the data (time.origin).`);
  }
  const origin = new Date(definition.time.origin ?? 0).getTime();
  const series = options.series.map((item) => {
    const own = rows.filter((row) => !options.split || row[at(options.split)] === item.split_value);
    const cells = own.map((row) => [row[at(options.time)], row[at(item.column)]]);
    const full = cells.filter(([, cell]) => cell || options.missing === "zero");
    if (full.length < cells.length && options.missing === "error") throw Object.assign(new Error(), { detail: [{ path: `options.series.${item.name}`, message: `column '${item.column}' has ${cells.length - full.length} empty cell(s)` }] });
    const seen = new Set();
    for (const [time] of full) {
      if (seen.has(time) && options.duplicates === "error") throw Object.assign(new Error(), { detail: [{ path: `options.series.${item.name}`, message: `${time} appears more than once. Choose what to do with such rows, or separate the series by a column` }] });
      seen.add(time);
    }
    const times = [...seen].map((time) => (dated ? time : Number(time)));
    const values = [...seen].map((time) => {
      const all = full.filter(([other]) => other === time).map(([, cell]) => Number(cell || 0) * (item.factor ?? 1));
      return { sum: all.reduce((a, b) => a + b, 0), mean: all.reduce((a, b) => a + b, 0) / all.length, first: all[0], last: all.at(-1) }[options.duplicates] ?? all[0];
    });
    const replaced = item.name in (definition.data ?? {});
    definition.data = { ...definition.data, [item.name]: { label: item.label, unit: item.unit, mode: item.mode, times, values } };
    const numbers = dated ? times.map((time) => (new Date(time).getTime() - origin) / 86_400_000) : times;
    return { name: item.name, points: times.length, skipped: cells.length - full.length, first: numbers[0], last: numbers.at(-1), minimum: Math.min(...values), maximum: Math.max(...values), replaced };
  });
  definition.data = JSON.parse(JSON.stringify(definition.data));
  return { ...patch({ source, format, definition }), series, warnings };
}
