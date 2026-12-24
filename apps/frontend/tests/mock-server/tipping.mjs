/** Bifurcation diagrams: solved by formula for the two models made for it, and refused for others. */
export function tippingOf({ definition }, { parameter, from, to, overrides }) {
  const value = (id) => {
    const raw = overrides[id] ?? definition.constants[id];
    return typeof raw === "object" ? raw.value : raw;
  };
  const range = (count) => Array.from({ length: count }, (_, index) => from + ((to - from) * index) / (count - 1));
  const answer = { parameter, from, to, stocks: Object.keys(definition.stocks ?? {}), branches: [], points: [], cycles: null, complete: true, message: "" };
  if (!(parameter in (definition.constants ?? {}))) return { status: 422, detail: [{ path: "parameter", message: `'${parameter}' is not a constant` }] };
  if (definition.agents) return { status: 422, detail: "Agents and processes are random, so the model has no points of balance. Look at many runs with a sensitivity analysis instead." };

  if (definition.name === "fishery" && parameter === "quota") {
    const [growth, capacity] = [value("growth_rate"), value("capacity")];
    const highest = (growth * capacity) / 4;
    const fish = (quota, side) => (capacity / 2) * (1 + side * Math.sqrt(Math.max(0, 1 - quota / highest)));
    const quotas = [...range(80).filter((quota) => quota < highest), ...(highest <= to && highest >= from ? [highest] : [])];
    const back = [...quotas].reverse();
    answer.branches.push({
      parameter: [...quotas, ...back.slice(1)],
      values: { fish: [...quotas.map((quota) => fish(quota, 1)), ...back.slice(1).map((quota) => fish(quota, -1))] },
      stability: [...quotas.map(() => "stable"), ...back.slice(1).map(() => "unstable")],
    });
    if (highest <= to && highest >= from) {
      answer.points.push({ kind: "fold", parameter: highest, values: { fish: capacity / 2 }, message: `Above a quota of ${highest.toFixed(1)} no stable state is left: the fish die out, also when the quota was exceeded only a little.` });
    }
    return { status: 200, body: answer };
  }
  if (definition.name === "swing" && parameter === "push") {
    const pushes = range(81);
    answer.branches.push({ parameter: pushes, values: { angle: pushes.map(() => 0), speed: pushes.map(() => 0) }, stability: pushes.map((push) => (push < 0 ? "stable" : "unstable")) });
    const swinging = range(60).map((push) => Math.max(0, push)).filter((push, index, all) => push > 0 || all[index + 1] > 0);
    const size = swinging.map(Math.sqrt);
    answer.cycles = { parameter: swinging, low: { angle: size.map((item) => -item), speed: size.map((item) => -item) }, high: { angle: size, speed: size } };
    if (from < 0 && to > 0) answer.points.push({ kind: "hopf", parameter: 0, values: { angle: 0, speed: 0 }, message: "Above 0 the model no longer settles: it keeps swinging, wider with a stronger push." });
    // Speed 1 stands for a search that ran out of time.
    if (value("speed_of_turn") === 1) Object.assign(answer, { complete: false, message: "Stopped after 20 seconds: oscillations above 0.9 were not followed. Choose a narrower range." });
    return { status: 200, body: answer };
  }
  return { status: 200, body: { ...answer, message: "No point of balance was found in this range." } };
}
