/** Development stand-in for the backend: `npm run mock`, same routes and shapes as its contract. */
import { readdirSync, readFileSync } from "node:fs";
import { createServer } from "node:http";
import { isCollection, isMap, isScalar, parseDocument } from "yaml";
import { resultsOf } from "./analyses.mjs";
import { importOf, previewOf, readForm } from "./tables.mjs";
import { tippingOf } from "./tipping.mjs";
import { causesOf, compile, equationsOf, graphOf, loopScores } from "./engine.mjs";

const PORT = Number(process.env.PORT ?? 8000);
const PREFIX = "/api/v1";
/** Above this number of steps times variables, the live endpoint sends people to a normal run. */
const LIVE_LIMIT = 400_000;
const now = () => new Date().toISOString();
let serial = 0;

class Refusal extends Error {
  constructor(status, detail) {
    super(typeof detail === "string" ? detail : "invalid");
    Object.assign(this, { status, detail });
  }
}

function read({ source, format }) {
  if (format === "toml") throw new Refusal(422, [{ path: "", message: "The mock server reads YAML and JSON only" }]);
  const document = parseDocument(source);
  if (document.errors.length > 0) throw new Refusal(422, [{ path: "", message: `cannot read ${format.toUpperCase()}: ${document.errors[0].message}` }]);
  const definition = document.toJS();
  if (typeof definition !== "object" || definition === null) throw new Refusal(422, [{ path: "", message: "the document must be a mapping of sections" }]);
  return definition;
}

function prepare(doc) {
  const definition = read(doc);
  try {
    return compile(definition);
  } catch (error) {
    throw new Refusal(422, error.issues ?? [{ path: "", message: error.message }]);
  }
}

const models = new Map();
const runs = new Map();
const watchers = new Map();

function store(id, { source, format }, builtin = false) {
  const model = prepare({ source, format });
  const { name, title, description = "", tags = [] } = model.definition;
  const count = (section) => Object.keys(model.definition[section] ?? {}).length;
  const old = models.get(id);
  const versions = old?.versions ?? [];
  const shown = title || name;
  const saved = {
    id, name, title: shown, description, tags, builtin, format, created_at: old?.created_at ?? now(), updated_at: now(), source, model,
    counts: { stocks: count("stocks"), flows: count("flows"), auxiliaries: count("auxiliaries"), constants: count("constants"), lookups: count("lookups") },
    versions: versions[0]?.source === source ? versions : [{ number: versions.length + 1, created_at: now(), title: shown, format, source }, ...versions],
  };
  models.set(id, saved);
  return saved;
}
const without = (object, ...names) => Object.fromEntries(Object.entries(object).filter(([name]) => !names.includes(name)));
const summary = (stored) => without(stored, "source", "model", "versions");
const detail = (stored) => ({ ...summary(stored), source: stored.source, definition: stored.model.definition, problems: [] });

const folder = new URL("./models/", import.meta.url);
for (const file of readdirSync(folder)) {
  store(file.replace(".yaml", ""), { source: readFileSync(new URL(file, folder), "utf8").replaceAll("\r\n", "\n"), format: "yaml" }, true);
}

function validate(doc) {
  try {
    const model = prepare(doc);
    const text = JSON.stringify(without(model.definition, "constants", "layout"));
    const unused = Object.keys(model.definition.constants ?? {}).filter((name) => !new RegExp(`\\b${name}\\b`).test(text));
    return { valid: true, errors: [], warnings: unused.map((name) => ({ path: `constants.${name}`, message: "never used" })) };
  } catch (error) {
    if (!(error instanceof Refusal)) throw error;
    return { valid: false, errors: error.detail, warnings: [] };
  }
}

/** Applies the differences between two documents to a YAML tree, so that comments stay. */
function patch({ source, format, definition }) {
  if (format === "json") return { source: `${JSON.stringify(definition, null, 2)}\n`, format };
  read({ source, format });
  const document = parseDocument(source);
  const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
  const merge = (node, value) => {
    const flow = node.flow;
    for (const pair of [...node.items]) if (!(String(pair.key) in value)) node.delete(pair.key);
    for (const [key, next] of Object.entries(value)) {
      const old = node.get(key, true);
      if (old && same(old.toJSON(), next)) continue;
      if (isMap(old) && typeof next === "object" && next !== null && !Array.isArray(next)) merge(old, next);
      else if (isScalar(old) && typeof next !== "object") old.value = next;
      else {
        const made = document.createNode(next);
        if (typeof next === "object" && next !== null) made.flow = Array.isArray(next) || flow || document.contents !== node;
        // A new section is a block whose entries stay on one line each.
        if (isMap(made) && !made.flow) for (const pair of made.items) if (isCollection(pair.value)) pair.value.flow = true;
        node.set(key, made);
      }
    }
  };
  merge(document.contents, definition);
  return { source: document.toString({ lineWidth: 0, flowCollectionPadding: false }), format };
}

const stories = new Map();
const RUN_KINDS = new Set(["chart", "numbers", "sliders", "map", "diagram"]);

function saveStory(id, { title, description = "", blocks }) {
  const issues = [];
  if (!title?.trim()) issues.push({ path: "title", message: "give the story a title" });
  blocks.forEach((block, index) => {
    const run = runs.get(block.run_id);
    if (!RUN_KINDS.has(block.kind)) return;
    if (!run) issues.push({ path: `blocks.${index}`, message: `unknown run '${block.run_id}'` });
    else if (run.kind !== "simulate" || run.status !== "succeeded") issues.push({ path: `blocks.${index}`, message: "only finished simulations can be shown" });
  });
  if (issues.length > 0) throw new Refusal(422, issues);
  const story = { id, title, description, blocks, created_at: stories.get(id)?.created_at ?? now(), updated_at: now() };
  stories.set(id, story);
  return storyDetail(story);
}
const runsOf = (story) => [...new Set(story.blocks.flatMap((block) => block.run_id ?? []))];
const storyDetail = (story) => ({ ...story, runs: Object.fromEntries(runsOf(story).map((id) => [id, runs.get(id)])) });
function refuseIfTold(ids, what) {
  const told = [...stories.values()].filter((story) => runsOf(story).some((id) => ids.includes(id)));
  if (told.length > 0) throw new Refusal(409, `${what} is shown in ${told.map((story) => `the story "${story.title}"`).join(" and ")}. Remove it there first.`);
}

function live(body) {
  const model = prepare(body);
  const { start, stop, step } = { ...model.time, ...body.time };
  if (((stop - start) / step) * model.nodes.size > LIVE_LIMIT) {
    throw new Refusal(413, "the simulation takes too long to run live: start a normal run");
  }
  const decided = Object.entries(body.decisions ?? {}).map(([id, pairs]) => {
    const before = body.overrides?.[id] ?? model.nodes.get(id)?.value;
    return [id, (time) => pairs.reduce((value, [from, next]) => (time >= from ? next : value), before)];
  });
  const result = resultsOf(model, { kind: "simulate", ...body, decisions: Object.fromEntries(decided) });
  for (const variable of result.variables) if (variable.id in (body.decisions ?? {})) variable.kind = "auxiliary";
  if (!body.variables) return result;
  const pick = (values) => Object.fromEntries(Object.entries(values).filter(([name]) => body.variables.includes(name.split("[")[0]) || body.variables.includes(name)));
  return { ...result, datasets: result.datasets.map((item) => ({ ...item, series: pick(item.series), summary: pick(item.summary) })) };
}

function equilibria(model, overrides) {
  const { name, constants } = model.definition;
  if (name !== "predator-prey") {
    if (!Object.keys(model.definition.stocks ?? {}).length) throw new Refusal(422, "The model has no stocks, so it has no steady state");
    return { points: [], message: "No equilibrium was found." };
  }
  const value = (id) => overrides[id] ?? constants[id].value ?? constants[id];
  const [birth, hunt, yield_, death] = ["prey_birth_fraction", "predation", "predator_efficiency", "predator_death_fraction"].map(value);
  const speed = Math.sqrt(birth * death);
  return {
    message: "",
    points: [
      { values: { prey: 0, predators: 0 }, stability: "saddle", oscillating: false, period: null, eigenvalues: [{ real: birth, imaginary: 0 }, { real: -death, imaginary: 0 }], exact: { prey: "0", predators: "0" } },
      {
        values: { prey: death / (yield_ * hunt), predators: birth / hunt }, stability: "neutral", oscillating: true, period: (2 * Math.PI) / speed,
        eigenvalues: [{ real: 0, imaginary: speed }, { real: 0, imaginary: -speed }],
        exact: {
          prey: "\\frac{\\mathrm{predator\\_death\\_fraction}}{\\mathrm{predation}\\,\\mathrm{predator\\_efficiency}}",
          predators: "\\frac{\\mathrm{prey\\_birth\\_fraction}}{\\mathrm{predation}}",
        },
      },
    ],
  };
}

/** Reads `\frac{dS}{dt} = ...`, `S(0) = 1` and `k = 2`, with products written as `\,`, `\cdot` or a space. */
function importLatex({ text, name = "imported" }) {
  const definition = { version: 1, name, title: "Imported equations", time: { start: 0, stop: 100, step: 0.125, method: "rk4" }, constants: {}, stocks: {}, auxiliaries: {} };
  const plain = (latex) => {
    let result = latex.replace(/\\(mathrm|text|operatorname)\{([^{}]*)\}/g, "$2").replace(/\\(left|right)/g, "").replace(/\\([a-zA-Z]+)(?=[^a-zA-Z{]|$)/g, (all, word) => ({ cdot: "*", times: "*" })[word] ?? ` ${word} `);
    for (let depth = 0; depth < 5; depth += 1) result = result.replace(/\\frac\{([^{}]*)\}\{([^{}]*)\}/g, "(($1)/($2))");
    return result.replace(/\^\{([^{}]*)\}/g, "**($1)").replace(/\^(\w)/g, "**$1").replace(/_\{([^{}]*)\}/g, "_$1").replace(/\\,/g, " ")
      .replace(/([\w)])\s+(?=[\w(])/g, "$1 * ").replace(/\)\s*\(/g, ") * (").replace(/\s+/g, " ").trim();
  };
  const warnings = [];
  for (const line of text.split(/\\\\|\n/).map((item) => item.replace(/\\begin\{\w+\*?\}|\\end\{\w+\*?\}|&|\$/g, "").trim()).filter(Boolean)) {
    const [left = "", ...right] = line.split("=");
    const rate = /^\\frac\{d\s*(.+?)\}\{d\s*t\}$/.exec(left.trim()) ?? /^\\frac\{d\}\{d\s*t\}\s*(.+)$/.exec(left.trim());
    const start = /^(.+)\(0\)$/.exec(left.trim());
    const value = plain(right.join("="));
    const id = plain(rate?.[1] ?? start?.[1] ?? left);
    if (right.length === 0 || !/^\w+$/.test(id)) warnings.push(`Not understood: ${line}`);
    else if (rate) definition.stocks[id] = { initial: 0, ...definition.stocks[id], net_flow: value };
    else if (start) definition.stocks[id] = { ...definition.stocks[id], initial: value };
    else if (Number.isFinite(Number(value))) definition.constants[id] = Number(value);
    else definition.auxiliaries[id] = value;
  }
  if (Object.keys(definition.stocks).length === 0) throw new Refusal(422, [{ path: "", message: "No differential equation was found. Write at least one as \\frac{dS}{dt} = ..." }]);
  const document = parseDocument("{}");
  document.contents = document.createNode(definition);
  return { source: document.toString(), format: "yaml", warnings };
}

function exportModel({ model, name }, target) {
  const extensions = { latex: "tex", python: "py", julia: "jl", matlab: "m", r: "R", javascript: "js", html: "html" };
  if (!(target in extensions)) throw new Refusal(404, "Unknown target");
  if (target === "html") return { file: `${name}.html`, text: `<!DOCTYPE html><title>${name}</title><p>The real server puts the model with its sliders here.</p>` };
  if (model.definition.agents) throw new Refusal(422, "Agents and processes have no equivalent in this format.");
  return { file: `${name}.${extensions[target]}`, text: equationsOf(model).map(({ id, text, latex }) => (target === "latex" ? `${latex} \\\\` : `# ${id} = ${text}`)).join("\n") };
}

function announce(run) {
  for (const response of watchers.get(run.id) ?? []) {
    response.write(`event: run\ndata: ${JSON.stringify(run)}\n\n`);
    if (!["queued", "running"].includes(run.status)) response.end();
  }
}

const sources = new Map();
function start(request) {
  const stored = models.get(request.model_id);
  if (!stored) throw new Refusal(404, "Not found");
  const id = `run-${(serial += 1)}`;
  const named = [request.sensitivity, request.optimization, request.calibration, request.policy, request.forecast, request.discovery, request.information].find((item) => typeof item === "string");
  const run = {
    id, model_id: stored.id, model_title: stored.title, kind: request.kind, name: request.name ?? named ?? "", status: "queued", progress: 0,
    message: "", error: null, request, created_at: now(), started_at: null, finished_at: null, duration_ms: null,
  };
  runs.set(id, run);
  sources.set(id, { source: stored.source, format: stored.format, model: stored.model });
  const began = Date.now();
  const timer = setInterval(() => {
    if (run.status === "cancelled") return clearInterval(timer);
    run.status = "running";
    run.started_at ??= now();
    run.progress = Math.min(1, run.progress + 0.08);
    if (run.progress >= 1) {
      clearInterval(timer);
      Object.assign(run, { status: "succeeded", finished_at: now(), duration_ms: Date.now() - began });
    }
    announce(run);
  }, Number(process.env.MOCK_TICK ?? 250));
  return run;
}

const overridesOf = (run, dataset) => ({
  ...(dataset === "base" ? {} : run.request.overrides),
  ...sources.get(run.id).model.definition.scenarios?.[dataset]?.set,
});

const bodyOf = (request) =>
  new Promise((resolve) => {
    const chunks = [];
    request.on("data", (chunk) => chunks.push(chunk));
    request.on("end", () => resolve(Buffer.concat(chunks)));
  });

async function handle(request, response) {
  const url = new URL(request.url, "http://mock");
  const [resource, id, action, item, verb] = url.pathname.replace(`${PREFIX}/`, "").split("/").map(decodeURIComponent);
  const send = (status, body) => {
    response.writeHead(status, { "content-type": "application/json" });
    response.end(body === undefined ? undefined : JSON.stringify(body));
  };
  const raw = await bodyOf(request);
  const text = raw.toString("utf8");
  const json = () => JSON.parse(text);
  const { method } = request;
  const missing = () => new Refusal(404, "Not found");

  if (resource === "health") return send(200, { status: "ok", version: "mock" });
  // Without Pandoc and LaTeX, as the real API answers where they are not installed.
  if (resource === "ready") return send(200, { ready: true, database: true, queue: "local", redis: null, documents: [] });
  if (resource === "models" && method === "POST") {
    if (!id) return send(201, detail(store(`model-${(serial += 1)}`, json())));
    if (id === "validate") return send(200, validate(json()));
    if (id === "patch") return send(200, patch(json()));
    if (id === "live") return send(200, live(json()));
    if (id === "data") {
      const file = await readForm(request, raw);
      try {
        return send(200, action === "preview" ? previewOf(file) : importOf(file, { read, patch }));
      } catch (error) {
        throw error.detail ? new Refusal(422, error.detail) : error;
      }
    }
    if (id === "import" && action === "latex") return send(200, importLatex(json()));
    if (id === "import") {
      return send(200, { format: "yaml", source: "version: 1\nname: imported\ntitle: Imported\nstocks:\n  level: {initial: 1}\n", warnings: ["Sketch information was ignored."] });
    }
  }
  if (resource === "models") {
    if (!id) return send(200, [...models.values()].map(summary));
    const stored = models.get(id);
    if (!stored) throw missing();
    if (action === "graph") return send(200, graphOf(stored.model));
    if (action === "duplicate") return send(201, detail(store(`model-${(serial += 1)}`, stored)));
    if (action === "equations") return send(200, { equations: equationsOf(stored.model) });
    if (action === "equilibria") return send(200, equilibria(stored.model, JSON.parse(url.searchParams.get("overrides") ?? "{}")));
    if (action === "tipping") {
      const query = url.searchParams;
      const { status, detail: refused, body } = tippingOf(stored.model, {
        parameter: query.get("parameter"), from: Number(query.get("from")), to: Number(query.get("to")), overrides: JSON.parse(query.get("overrides") ?? "{}"),
      });
      if (status !== 200) throw new Refusal(status, refused);
      return send(200, body);
    }
    if (action === "export") {
      const { file, text: content } = exportModel(stored, item);
      response.writeHead(200, { "content-type": "text/plain", "content-disposition": `attachment; filename="${file}"` });
      return response.end(content);
    }
    if (action === "versions") {
      if (!item) return send(200, stored.versions.map((version) => without(version, "source")));
      const version = stored.versions.find(({ number }) => number === Number(item));
      if (!version) throw missing();
      if (verb !== "restore") return send(200, version);
      if (stored.builtin) throw new Refusal(403, "Bundled models are read-only");
      return send(200, detail(store(id, version)));
    }
    if (method === "GET") return send(200, detail(stored));
    if (stored.builtin) throw new Refusal(403, "Bundled models are read-only");
    if (method === "PUT") return send(200, detail(store(id, json())));
    refuseIfTold([...runs.values()].filter((run) => run.model_id === id).map((run) => run.id), "A run of this model");
    models.delete(id);
    return send(204);
  }
  if (resource === "stories") {
    if (method === "POST") return send(201, saveStory(`story-${(serial += 1)}`, json()));
    if (!id) {
      const all = [...stories.values()].sort((a, b) => b.updated_at.localeCompare(a.updated_at));
      return send(200, all.map((story) => ({ ...story, blocks: story.blocks.length })));
    }
    const story = stories.get(id);
    if (!story) throw missing();
    if (method === "PUT") return send(200, saveStory(id, json()));
    if (method === "DELETE") return send(204, void stories.delete(id));
    if (action !== "export.html") return send(200, storyDetail(story));
    response.writeHead(200, { "content-type": "text/html", "content-disposition": `attachment; filename="${id}.html"` });
    return response.end("<!DOCTYPE html><title>Story</title><p>The real server puts the whole story here.</p>");
  }
  if (resource === "runs") {
    if (method === "POST" && !id) return send(202, start(json()));
    if (!id) {
      const wanted = url.searchParams.get("model_id");
      return send(200, [...runs.values()].filter((run) => !wanted || run.model_id === wanted).reverse());
    }
    const run = runs.get(id);
    if (!run) throw missing();
    if (action === "cancel") {
      Object.assign(run, { status: "cancelled", finished_at: now() });
      announce(run);
      return send(200, run);
    }
    if (action === "events") {
      response.writeHead(200, { "content-type": "text/event-stream" });
      watchers.set(id, [...(watchers.get(id) ?? []), response]);
      return announce(run);
    }
    const { model, source, format } = sources.get(id);
    if (action === "source") return send(200, { source, format, definition: model.definition, graph: graphOf(model) });
    if (action && run.status !== "succeeded") throw new Refusal(409, "The run has not finished");
    if (action === "results") return send(200, resultsOf(model, run.request));
    if (action === "loops" || action === "causes") {
      if (run.kind !== "simulate") throw new Refusal(409, "Only simulations can be explained");
      const overrides = overridesOf(run, url.searchParams.get("dataset") ?? "base");
      if (action === "loops") return send(200, loopScores(model, overrides));
      const [variable, from, to] = ["variable", "from", "to"].map((name) => url.searchParams.get(name));
      return send(200, causesOf(model, overrides, variable, Number(from), Number(to)));
    }
    if (method === "DELETE") {
      refuseIfTold([id], "This run");
      return send(204, void runs.delete(id));
    }
    if (!action) return send(200, run);
  }
  throw missing();
}

/** One finished run with a story around it, so that these pages are not empty. */
function example() {
  const run = start({ model_id: "regional-epidemic", kind: "simulate", name: "With and without distancing", scenarios: ["base", "no_distancing"] });
  Object.assign(run, { status: "succeeded", progress: 1, started_at: now(), finished_at: now(), duration_ms: 40 });
  const base = { run_id: run.id, caption: "" };
  saveStory("example", {
    title: "Four regions, one epidemic",
    description: "What a simple rule does to an epidemic that travels. All numbers are invented.",
    blocks: [
      { kind: "text", markdown: "An epidemic starts in the **harbour** and reaches the other regions with travellers.\n\n## The rule\n\nPeople meet less while more than 600 are ill, and return to normal below 150:\n\n- it starts late enough to be *accepted*\n- it lasts at least two weeks\n\nRead more about [compartment models](https://en.wikipedia.org/wiki/Compartmental_models_in_epidemiology)." },
      { ...base, kind: "chart", chart: null, variables: ["total_infected"], datasets: [], caption: "The rule cuts the peak and makes the epidemic longer." },
      { ...base, kind: "numbers", variables: ["total_recovered", "total_infected"], dataset: "base", caption: "At the end, with the rule." },
      { ...base, kind: "map", map: "spread", dataset: "base", caption: "Press play to see the wave move inland." },
      { ...base, kind: "sliders", constants: ["trigger", "contacts"], variables: ["total_infected"], caption: "Try it: when should the rule start?" },
      { ...base, kind: "diagram", caption: "How it works inside." },
    ],
  });
}
example();

createServer((request, response) => {
  handle(request, response).catch((error) => {
    if (!(error instanceof Refusal)) console.error(error);
    response.writeHead(error.status ?? 500, { "content-type": "application/json" });
    response.end(JSON.stringify({ detail: error.detail ?? error.message }));
  });
}).listen(PORT, () => console.log(`Mock API on http://localhost:${PORT}${PREFIX}`));
