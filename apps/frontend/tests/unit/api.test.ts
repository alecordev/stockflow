import { afterEach, describe, expect, it, vi } from "vitest";
import { api, ApiError, isActive, isTooLarge, parseApiError, urls } from "@/lib/api";

describe("parseApiError", () => {
  it("reads a plain message", () => {
    expect(parseApiError(409, '{"detail":"Run has not finished"}')).toMatchObject({
      status: 409,
      message: "Run has not finished",
      issues: [],
    });
  });

  it("keeps validation issues and summarises them", () => {
    const body = JSON.stringify({
      detail: [
        { path: "flows.births", message: "Unknown name: x" },
        { path: "", message: "No stocks" },
      ],
    });
    const error = parseApiError(422, body);
    expect(error.issues).toHaveLength(2);
    expect(error.message).toBe("flows.births: Unknown name: x (and 1 more)");
  });

  it("understands request validation errors of FastAPI", () => {
    const body = JSON.stringify({ detail: [{ loc: ["body", "kind"], msg: "Field required", type: "missing" }] });
    expect(parseApiError(422, body).issues).toEqual([{ path: "kind", message: "Field required" }]);
  });

  it.each(["", "<html>Bad gateway</html>", "null", "{}", '{"detail":[]}'])("falls back to the status for %j", (body) => {
    expect(parseApiError(502, body).message).toBe("The server answered with status 502.");
  });
});

describe("isTooLarge", () => {
  it("tells a refusal for size from wrong values", () => {
    expect(isTooLarge(parseApiError(413, JSON.stringify({ detail: "the simulation takes too long to run live" })))).toBe(true);
    expect(isTooLarge(parseApiError(422, JSON.stringify({ detail: [{ path: "time", message: "more than 2,000,000 steps" }] })))).toBe(false);
    expect(isTooLarge(new Error("offline"))).toBe(false);
  });
});

describe("api", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("rejects with ApiError and escapes ids", async () => {
    const fetch = vi.fn(async () => new Response('{"detail":"Not found"}', { status: 404 }));
    vi.stubGlobal("fetch", fetch);
    await expect(api.getModel("a/b")).rejects.toBeInstanceOf(ApiError);
    expect(fetch).toHaveBeenCalledWith("/api/v1/models/a%2Fb", expect.anything());
    expect(urls.chart("r 1", "c", "svg", "dark")).toBe("/api/v1/runs/r%201/charts/c.svg?theme=dark");
  });

  it("sends only the fields of the contract", async () => {
    const fetch = vi.fn<(url: string, init: RequestInit) => Promise<Response>>(async () => new Response("{}"));
    vi.stubGlobal("fetch", fetch);
    const imported = { source: "a: 1", format: "yaml", warnings: [], fileName: "x.mdl" } as const;
    await api.createModel(imported);
    expect(fetch.mock.calls[0]![1].body).toBe('{"source":"a: 1","format":"yaml"}');
  });

  it("explains an unreachable server and accepts empty answers", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => Promise.reject(new TypeError("Failed to fetch"))));
    await expect(api.listModels()).rejects.toMatchObject({ status: 0 });
    vi.stubGlobal("fetch", vi.fn(async () => new Response(null, { status: 204 })));
    await expect(api.deleteModel("x")).resolves.toBeUndefined();
  });
});

describe("every function of the client", () => {
  afterEach(() => vi.unstubAllGlobals());
  const doc = { source: "a: 1", format: "yaml" } as const;
  const story = { title: "T", blocks: [{ kind: "text" as const, markdown: "a" }] };
  const run = { model_id: "m", kind: "simulate" } as const;
  const calls: [keyof typeof api, () => Promise<unknown>, string, string, string?][] = [
    ["listModels", () => api.listModels(), "GET", "/models"],
    ["getModel", () => api.getModel("m"), "GET", "/models/m"],
    ["getGraph", () => api.getGraph("m"), "GET", "/models/m/graph"],
    ["createModel", () => api.createModel(doc), "POST", "/models", JSON.stringify(doc)],
    ["updateModel", () => api.updateModel("m", doc), "PUT", "/models/m", JSON.stringify(doc)],
    ["deleteModel", () => api.deleteModel("m"), "DELETE", "/models/m"],
    ["duplicateModel", () => api.duplicateModel("m"), "POST", "/models/m/duplicate"],
    ["validateModel", () => api.validateModel(doc), "POST", "/models/validate", JSON.stringify(doc)],
    ["importVensim", () => api.importVensim(new File(["x"], "a.mdl")), "POST", "/models/import/vensim"],
    ["createRun", () => api.createRun(run), "POST", "/runs", JSON.stringify(run)],
    ["listRuns", () => api.listRuns({ modelId: "m", limit: 5 }), "GET", "/runs?limit=5&model_id=m"],
    ["getRun", () => api.getRun("r"), "GET", "/runs/r"],
    ["cancelRun", () => api.cancelRun("r"), "POST", "/runs/r/cancel"],
    ["deleteRun", () => api.deleteRun("r"), "DELETE", "/runs/r"],
    ["getResults", () => api.getResults("r"), "GET", "/runs/r/results"],
    ["importLatex", () => api.importLatex("x = 1", "n"), "POST", "/models/import/latex", '{"text":"x = 1","name":"n"}'],
    ["previewData", () => api.previewData(new File(["x"], "a.csv"), "Data"), "POST", "/models/data/preview"],
    ["importData", () => api.importData(new File(["x"], "a.csv"), doc, { time: "t", series: [{ column: "c", name: "c" }] }), "POST", "/models/data/import"],
    ["getTipping", () => api.getTipping("m", { parameter: "k", from: 0, to: 2 }), "GET", "/models/m/tipping?parameter=k&from=0&to=2&cycles=true"],
    ["listStories", () => api.listStories(), "GET", "/stories"],
    ["getStory", () => api.getStory("s"), "GET", "/stories/s"],
    ["createStory", () => api.createStory(story), "POST", "/stories", JSON.stringify(story)],
    ["updateStory", () => api.updateStory("s", story), "PUT", "/stories/s", JSON.stringify(story)],
    ["deleteStory", () => api.deleteStory("s"), "DELETE", "/stories/s"],
    ["patchModel", () => api.patchModel(doc, { version: 1 }), "POST", "/models/patch", JSON.stringify({ ...doc, definition: { version: 1 } })],
    ["runLive", () => api.runLive({ ...doc, overrides: { k: 1 } }), "POST", "/models/live", JSON.stringify({ ...doc, overrides: { k: 1 } })],
    ["listVersions", () => api.listVersions("m"), "GET", "/models/m/versions"],
    ["getVersion", () => api.getVersion("m", 2), "GET", "/models/m/versions/2"],
    ["restoreVersion", () => api.restoreVersion("m", 2), "POST", "/models/m/versions/2/restore"],
    ["getEquations", () => api.getEquations("m"), "GET", "/models/m/equations"],
    ["getEquilibria", () => api.getEquilibria("m", { k: 1 }), "GET", "/models/m/equilibria?overrides=%7B%22k%22%3A1%7D"],
    ["exportModel", () => api.exportModel("m", "julia"), "GET", "/models/m/export/julia"],
    ["getReadiness", () => api.getReadiness(), "GET", "/ready"],
    ["getDocument", () => api.getDocument("r", "pdf"), "GET", "/runs/r/report.pdf"],
    ["getRunSource", () => api.getRunSource("r"), "GET", "/runs/r/source"],
    ["getLoops", () => api.getLoops("r", "base"), "GET", "/runs/r/loops?dataset=base"],
    ["getCauses", () => api.getCauses("r", { variable: "x", from: 0, to: 2 }), "GET", "/runs/r/causes?variable=x&from=0&to=2&dataset=base"],
  ];

  it("is listed here", () => {
    expect(calls.map(([name]) => name).sort()).toEqual(Object.keys(api).sort());
  });

  it.each(calls)("%s", async (_name, call, method, path, body) => {
    const fetch = vi.fn<(url: string, init?: RequestInit) => Promise<Response>>(async () => new Response("{}"));
    vi.stubGlobal("fetch", fetch);
    await call();
    const [url, init] = fetch.mock.calls[0]!;
    expect([init?.method ?? "GET", url.split("&max_points")[0]!.split("?max_points")[0]]).toEqual([method, `/api/v1${path}`]);
    if (body) expect(init?.body).toBe(body);
  });

  it("builds addresses and knows which runs are active", () => {
    expect(urls.runEvents("r")).toBe("/api/v1/runs/r/events");
    expect(urls.report("r", "light")).toBe("/api/v1/runs/r/report.html?theme=light");
    expect(urls.export("r", "csv")).toBe("/api/v1/runs/r/export.csv");
    expect((["queued", "running", "succeeded", "failed", "cancelled"] as const).map((status) => isActive({ status }))).toEqual(
      [true, true, false, false, false],
    );
  });
});
