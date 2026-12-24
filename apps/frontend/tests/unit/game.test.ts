import { describe, expect, it } from "vitest";
import { advance, decisionsAt, defaultEvery, fitEvery, defaultDecisions, gameRequest, gameRun, readDashboard, startGame, stepBack, writeDashboard } from "@/lib/game";

const definition = {
  time: { start: 0, stop: 10, step: 0.25 },
  constants: { tax: { value: 2, unit: "%" }, other: 1 },
  auxiliaries: { income: "tax * other" },
  scenarios: { high: { set: { tax: 9 } } },
  optimization: { best: { parameters: { tax: [0, 1] } } },
};

describe("a game", () => {
  it("moves in turns that fit the integration step and ends at the stop time", () => {
    expect(defaultEvery(definition)).toBe(1);
    expect(defaultEvery({ time: { start: 0, stop: 24, step: 0.03125 } })).toBe(2);
    expect(fitEvery(definition, 0.6)).toBe(0.5);
    expect(fitEvery(definition, 99)).toBe(10);
    let game = startGame(definition, 4);
    const times = [1, 2, 3, 4].map(() => (game = advance(game, {})).now);
    expect(times).toEqual([4, 8, 10, 10]);
  });

  it("goes on from the present time when the length of a turn changes", () => {
    const game = advance(startGame(definition, 2), {});
    const longer = advance({ ...game, every: 5 }, {});
    expect([game.now, longer.now, longer.turns]).toEqual([2, 7, [0, 2]]);
    expect(stepBack(longer).now).toBe(2);
    expect(stepBack(stepBack(longer))).toMatchObject({ now: 0, turns: [] });
  });

  it("remembers changes only, and takes back a turn with its decisions", () => {
    let game = advance(startGame(definition, 4), { tax: 3 });
    game = advance(game, { tax: 3 });
    expect(game.moves).toEqual([{ time: 0, values: { tax: 3 } }]);
    game = advance(stepBack(game), { tax: 5 });
    expect(game.moves).toEqual([{ time: 0, values: { tax: 3 } }, { time: 4, values: { tax: 5 } }]);
    expect(decisionsAt(game, 3)).toEqual({ tax: 3 });
    expect(decisionsAt(game, 4)).toEqual({ tax: 5 });
    game = stepBack(advance(advance(game, {}), {}));
    expect([game.now, game.moves.length]).toEqual([8, 2]);
    expect(stepBack(game)).toMatchObject({ now: 4, moves: [{ time: 0 }] });
  });

  it("sends all decisions up to now with the unchanged model", () => {
    const doc = { source: "x", format: "yaml", title: "not part of the request" } as const;
    const start = startGame(definition, 4);
    expect(gameRequest(definition, start, doc)).toEqual({ source: "x", format: "yaml", time: { stop: 0.25, save_step: 0.25 }, max_points: 1000 });
    const later = advance(advance(advance(start, { tax: 3 }), { tax: 3, other: 2 }), { tax: 4 });
    expect(gameRequest(definition, later, doc)).toMatchObject({
      time: { stop: 10 },
      decisions: { tax: [[0, 3], [8, 4]], other: [[4, 2]] },
    });
    expect(gameRun("m", later)).toEqual({
      model_id: "m",
      kind: "simulate",
      name: "Game",
      time: { stop: 10 },
      decisions: { tax: [[0, 3], [8, 4]], other: [[4, 2]] },
    });
  });

  it("offers what the model treats as a choice", () => {
    const constants = ["people", "tax", "rate", "size"];
    const model = {
      policies: { a: { parameters: { tax: [0, 1] } } },
      optimization: { b: { goal: "fit", parameters: { size: [0, 1] } } },
      scenarios: { c: { set: { tax: 1, rate: 2, "pop[a]": 3 } } },
    };
    expect(defaultDecisions(model, constants)).toEqual(["tax", "rate"]);
    expect(defaultDecisions({}, constants)).toEqual(["people", "tax", "rate"]);
  });

  it("keeps the dashboard in the address", () => {
    const board = { charts: ["0", "pop[a,b]"], numbers: ["x"], decisions: ["tax"], every: 2 };
    expect(readDashboard(new URLSearchParams(writeDashboard(board)))).toEqual(board);
    expect(readDashboard(new URLSearchParams("every=no"))).toEqual({ charts: undefined, numbers: undefined, decisions: undefined });
  });
});
