import { describe, expect, it } from "vitest";
import { nameProblem, namesIn, nameUses, renameInExpression, toName } from "@/lib/expression";

describe("namesIn", () => {
  it("leaves out functions, built-in names, operators, numbers and subscripts", () => {
    expect(namesIn("if_then_else(time > start and not done, 1e5 * rate, min(a, 2.5E-3))")).toEqual(["start", "done", "rate", "a"]);
    expect(namesIn("sum(pop[:]) * growth[region] if x else y")).toEqual(["pop", "growth", "x", "y"]);
  });

  it("knows table functions and parts of modules", () => {
    expect(nameUses("effect(prey / 100) + upper.water")).toMatchObject([
      { name: "effect", called: true, member: null },
      { name: "prey", called: false, member: null },
      { name: "upper", called: false, member: "water" },
    ]);
  });
});

describe("renameInExpression", () => {
  const rename = (text: string) => renameInExpression(text, "rate", "speed");

  it("changes every use and keeps spacing and line breaks", () => {
    expect(rename("rate *  (1+rate)\n - rate[north]")).toBe("speed *  (1+speed)\n - speed[north]");
  });

  it("does not touch longer names, subscripts, parts or numbers", () => {
    for (const text of ["birth_rate + rate_2 + rates", "pop[rate]", "pop[rate, north]", "tank.rate", "2e5"]) {
      expect(rename(text)).toBe(text);
    }
  });

  it("does not touch a function with the same name, but renames a table function", () => {
    expect(renameInExpression("max(a, max_a) + min(a, b)", "max", "x")).toBe("max(a, max_a) + min(a, b)");
    expect(renameInExpression("e5 + 1e5 + .5e5", "e5", "x")).toBe("x + 1e5 + .5e5");
    expect(renameInExpression("effect (effect_input)", "effect", "table")).toBe("table (effect_input)");
  });
});

describe("names", () => {
  it("explains what is wrong with a name", () => {
    const taken = new Set(["prey"]);
    expect(nameProblem("hares", taken)).toBeNull();
    expect(nameProblem("prey", taken)).toContain("already exists");
    expect(nameProblem("step", taken)).toContain("equation language");
    expect(nameProblem("lambda", taken)).toContain("equation language");
    expect(nameProblem("2nd", taken)).toContain("start with a letter");
    expect(nameProblem("", taken)).toBe("Enter a name.");
  });

  it("makes names from free text", () => {
    expect(toName("Birth rate (%)")).toBe("Birth_rate");
    expect(toName(" Población 2 ")).toBe("Poblacion_2");
    expect(toName("2nd wave")).toBe("_2nd_wave");
  });
});
