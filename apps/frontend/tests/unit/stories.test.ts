import { describe, expect, it } from "vitest";
import type { Block, Run, SimulateResult } from "@/lib/api";
import { parseMarkdown, readInline, safeLink } from "@/lib/markdown";
import { createLabelLookup } from "@/lib/names";
import { chartsOf, planPanels } from "@/lib/panels";
import { blockForPanel, blockProblem, bodyOf, changeInWords, dropPlace, findRuns, fitBlock, moveEntry, newBlock, sliderBase, sliderRequest, specsOf } from "@/lib/stories";

describe("links in stories", () => {
  it("lead only to the web or to a mailbox", () => {
    expect(safeLink("https://example.org/a?b=c")).toBe("https://example.org/a?b=c");
    expect(safeLink("mailto:a@example.org")).toBe("mailto:a@example.org");
    for (const bad of ["javascript:alert(1)", "JaVaScRiPt:alert(1)", "java\nscript:alert(1)", " javascript:alert(1)", "data:text/html,x", "vbscript:x", "file:///etc", "/runs/1", "//example.org", ""]) {
      expect(safeLink(bad), bad).toBeNull();
    }
  });

  it("lose their address but keep their text when it is not allowed", () => {
    expect(readInline("[press](javascript:alert(1)) me")).toEqual([{ kind: "text", text: "press" }, { kind: "text", text: " me" }]);
    expect(readInline("see <https://a.org> or https://b.org/x.")).toEqual([
      { kind: "text", text: "see " },
      { kind: "link", href: "https://a.org/", children: [{ kind: "text", text: "https://a.org" }] },
      { kind: "text", text: " or " },
      { kind: "link", href: "https://b.org/x", children: [{ kind: "text", text: "https://b.org/x" }] },
      { kind: "text", text: "." },
    ]);
    expect(readInline('[a *b*](https://a.org/x_(y) "title")')[0]).toMatchObject({ kind: "link", href: "https://a.org/x_(y)" });
  });
});

describe("markdown", () => {
  it("keeps tags as text", () => {
    expect(parseMarkdown("<script>alert(1)</script>")).toEqual([{ kind: "paragraph", children: [{ kind: "text", text: "<script>alert(1)</script>" }] }]);
  });

  it("reads emphasis but not arithmetic or names with underscores", () => {
    expect(readInline("**a *b* c** and `x*y`")).toEqual([
      { kind: "strong", children: [{ kind: "text", text: "a " }, { kind: "em", children: [{ kind: "text", text: "b" }] }, { kind: "text", text: " c" }] },
      { kind: "text", text: " and " },
      { kind: "code", text: "x*y" },
    ]);
    for (const plain of ["2 * 3 * 4", "birth_rate_now", "a * b", "**open", "_", "[x", "`x"]) expect(readInline(plain)).toEqual([{ kind: "text", text: plain }]);
    expect(readInline("\\*a\\*")).toEqual([{ kind: "text", text: "*a*" }]);
    expect(readInline("a  \nb\nc")).toEqual([{ kind: "text", text: "a" }, { kind: "break" }, { kind: "text", text: "b c" }]);
  });

  it("reads blocks and nested lists", () => {
    const text = "# One #\nText\non\n\n- a\n- b\n  1. c\n  2. d\n\n> quote\n> more\n\n---\n```js\n# no\n```\n#### Deep";
    expect(parseMarkdown(text)).toMatchObject([
      { kind: "heading", level: 1, children: [{ text: "One" }] },
      { kind: "paragraph", children: [{ text: "Text on" }] },
      { kind: "list", ordered: false, items: [[{ kind: "paragraph" }], [{ kind: "paragraph" }, { kind: "list", ordered: true, items: [[{}], [{}]] }]] },
      { kind: "quote", children: [{ children: [{ text: "quote more" }] }] },
      { kind: "rule" },
      { kind: "code", text: "# no" },
      { kind: "heading", level: 3 },
    ]);
    expect(parseMarkdown("3. x\n4. y")).toMatchObject([{ ordered: true, start: 3, items: [{}, {}] }]);
    expect(parseMarkdown("")).toEqual([]);
  });

  it("answers quickly on unfriendly input", () => {
    const began = performance.now();
    for (const piece of ["*a", "[", "[a](", "> ", "- ", "`", "_a ", "<https://"]) parseMarkdown(piece.repeat(4000));
    parseMarkdown(`${"> ".repeat(3000)}x`);
    expect(performance.now() - began).toBeLessThan(2000);
  });
});

const variable = (id: string, kind: "stock" | "flow" | "constant", unit: string) => ({ id, label: id, unit, kind, doc: "" });
const dataset = (name: string) => ({
  name, title: name, parameters: { rate: 1, "size[a]": 2 }, summary: {},
  series: { prey: [1, 2], cats: [3, 4], births: [5, 6] },
});
const result: SimulateResult = {
  kind: "simulate",
  time: { unit: "day", values: [0, 1], dates: null },
  variables: [variable("prey", "stock", "animal"), variable("cats", "stock", "animal"), variable("births", "flow", "animal/day")], // the API lists no constants here
  charts: [
    { id: "c1", title: "Both", kind: "line", x: "time", y: ["prey", "cats"] },
    { id: "c2", title: "Cycle", kind: "phase", x: "prey", y: ["cats"] },
  ],
  maps: [],
  datasets: [dataset("base"), dataset("fast")],
};
const labels = createLabelLookup(result.variables);

describe("blocks", () => {
  it("start with something to see, and keep what another run also has", () => {
    expect(fitBlock(newBlock("chart", "r"), result)).toMatchObject({ chart: "c1", variables: [] });
    expect(fitBlock(newBlock("numbers", "r"), result)).toMatchObject({ variables: ["prey", "cats"], dataset: "fast" });
    expect(fitBlock(newBlock("sliders", "r"), result)).toMatchObject({ constants: ["rate"], variables: ["prey"] });
    expect(blockProblem(fitBlock(newBlock("map", "r"), result))).toContain("no map");
    const kept: Block = { kind: "chart", run_id: "r", chart: "gone", variables: ["births", "gone"], datasets: ["base", "gone"], caption: "c" };
    expect(fitBlock(kept, result)).toEqual({ ...kept, chart: null, variables: ["births"], datasets: ["base"] });
  });

  it("say what is missing", () => {
    expect(blockProblem(newBlock("text"))).toContain("Write something");
    for (const kind of ["chart", "numbers", "sliders", "map", "diagram"] as const) expect(blockProblem(newBlock(kind))).toBe("Choose a run.");
    expect(blockProblem(newBlock("diagram", "r"))).toBeNull();
    expect(blockProblem(newBlock("sliders", "r"))).toContain("constant");
  });

  it("never draw two units on one axis", () => {
    expect(specsOf({ chart: null, variables: ["prey", "births", "cats"] }, result, labels).map((spec) => spec.y)).toEqual([["prey", "cats"], ["births"]]);
    expect(specsOf({ chart: "c2", variables: [] }, result, labels).map((spec) => spec.id)).toEqual(["c2"]);
  });

  it("come from the charts of a run page", () => {
    const panels = (names: string[]) => chartsOf(result).flatMap((spec) => planPanels(spec, result.datasets, new Set(names), labels));
    const [whole, cycle] = panels(["fast"]);
    const all = ["base", "fast"];
    expect(blockForPanel(whole!, "r", ["fast"], all)).toMatchObject({ chart: "c1", variables: [], datasets: ["fast"] });
    expect(blockForPanel(cycle!, "r", ["fast"], all)).toMatchObject({ chart: "c2" });
    const [prey] = panels(all);
    expect(blockForPanel(prey!, "r", all, all)).toMatchObject({ chart: null, variables: ["prey"], datasets: [] });
    expect(blockForPanel({ ...cycle!, chartId: null }, "r", all, all)).toBeNull();
  });
});

describe("editing a story", () => {
  it("moves blocks and knows where a dragged one lands", () => {
    expect(moveEntry(["a", "b", "c"], 0, 2)).toEqual(["b", "c", "a"]);
    const same = ["a"];
    expect(moveEntry(same, 0, 1)).toBe(same);
    expect(dropPlace([50, 150, 250], 0, 160)).toBe(1);
    expect(dropPlace([50, 150, 250], 2, 40)).toBe(0);
    expect(dropPlace([50, 150, 250], 1, 100)).toBe(1);
  });

  it("sends only the fields of the contract", () => {
    expect(bodyOf({ title: " T ", description: "", blocks: [], id: "x" } as never)).toEqual({ title: "T", description: "", blocks: [] });
  });

  it("finds finished simulations by model and name", () => {
    const run = (id: string, model_title: string, name: string, more = {}) => ({ id, model_title, name, kind: "simulate", status: "succeeded", ...more }) as Run;
    const runs = [run("1", "Lynx", "fast_growth"), run("2", "Lynx", "", { kind: "sensitivity" }), run("3", "Lynx", "", { status: "failed" }), run("4", "Clinic", "fast")];
    expect(findRuns(runs, "lynx fast growth").map((item) => item.id)).toEqual(["1"]);
    expect(findRuns(runs, "").map((item) => item.id)).toEqual(["1", "4"]);
  });

  it("describes a change", () => {
    expect(changeInWords(100, 150)).toBe("up 50% from 100");
    expect(changeInWords(-100, -150)).toBe("down 50% from −100");
    expect(changeInWords(0, 5)).toBe("0 at the start");
    expect(changeInWords(3, 3)).toBe("unchanged since the start");
  });
});

describe("sliders of a story", () => {
  const base = { name: "base", parameters: { a: 1, b: 2 } };
  const custom = { name: "custom", parameters: { a: 5, b: 2 } };
  const result = { datasets: [base, custom] } as unknown as SimulateResult;
  const asked = (request: Record<string, unknown>) => ({ request }) as unknown as Pick<Run, "request">;

  it("start where the run stood", () => {
    expect(sliderBase(asked({}), result)).toBe(base);
    expect(sliderBase(asked({ overrides: {} }), result)).toBe(base);
    expect(sliderBase(asked({ overrides: { a: 5 } }), result)).toBe(custom);
    expect(sliderBase(asked({ overrides: { a: 5 } }), { datasets: [base] } as unknown as SimulateResult)).toBe(base);
  });

  it("change only what was moved", () => {
    const run = asked({ overrides: { a: 5 }, time: { stop: 9 }, decisions: { a: [[3, 7]] } });
    expect(sliderRequest(run, { source: "x: 1", format: "yaml" }, sliderBase(run, result), { b: 3 }, ["y"])).toEqual({
      source: "x: 1",
      format: "yaml",
      overrides: { a: 5, b: 3 },
      variables: ["y"],
      max_points: 600,
      time: { stop: 9 },
      decisions: { a: [[3, 7]] },
    });
    expect(sliderRequest(asked({}), { source: "x: 1", format: "yaml" }, sliderBase(asked({}), result), {}, ["y"])).not.toHaveProperty("time");
  });
});

it("gives charts of single variables ids of their own, so that a faint earlier line finds its chart", () => {
  const result = { variables: [], datasets: [{ name: "base", title: "Base", parameters: {}, series: { a: [1], b: [2] } }] } as unknown as SimulateResult;
  const labels = createLabelLookup([]);
  const panels = ["a", "b"].flatMap((id) => planPanels({ id: null, title: id, kind: "line", x: "time", y: [id] }, result.datasets, new Set(["base"]), labels));
  expect(new Set(panels.map((panel) => panel.id)).size).toBe(2);
});
