import { describe, expect, it } from "vitest";
import { countChanges, diffLines, foldDiff } from "@/lib/diff";

const sides = (before: string, after: string) => diffLines(before, after).map(({ left, right }) => [left?.text, right?.text]);

describe("diffLines", () => {
  it("puts a changed line beside its replacement", () => {
    expect(sides("a\nb\nc", "a\nB\nc")).toEqual([["a", "a"], ["b", "B"], ["c", "c"]]);
  });

  it("shows added and removed lines with a gap and keeps line numbers", () => {
    const rows = diffLines("a\nb\nc\nd", "a\nc\nx\nd");
    expect(rows).toEqual([
      { left: { number: 1, text: "a" }, right: { number: 1, text: "a" }, changed: false },
      { left: { number: 2, text: "b" }, right: null, changed: true },
      { left: { number: 3, text: "c" }, right: { number: 2, text: "c" }, changed: false },
      { left: null, right: { number: 3, text: "x" }, changed: true },
      { left: { number: 4, text: "d" }, right: { number: 4, text: "d" }, changed: false },
    ]);
    expect(countChanges(rows)).toEqual({ removed: 1, added: 1 });
  });

  it("ignores line-end styles and reproduces both texts", () => {
    expect(diffLines("a\r\nb\r\n", "a\nb").some((row) => row.changed)).toBe(false);
    const lines = (seed: number) => Array.from({ length: 60 }, (_, index) => `l${(index * seed) % 7}`);
    const [before, after] = [lines(3), lines(5)];
    const rows = diffLines(before.join("\n"), after.join("\n"));
    expect(rows.flatMap((row) => row.left?.text ?? [])).toEqual(before);
    expect(rows.flatMap((row) => row.right?.text ?? [])).toEqual(after);
    expect(rows.filter((row) => !row.changed).every((row) => row.left!.text === row.right!.text)).toBe(true);
  });
});

describe("foldDiff", () => {
  it("folds unchanged stretches", () => {
    const text = Array.from({ length: 20 }, (_, index) => `line ${index}`);
    const blocks = foldDiff(diffLines(text.join("\n"), text.with(10, "new").join("\n")), 2);
    expect(blocks.map(({ kind, rows }) => [kind, rows.length])).toEqual([["gap", 8], ["rows", 5], ["gap", 7]]);
  });
});
