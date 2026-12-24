export type DiffRow = {
  /** 1-based line numbers; null where the line does not exist on that side. */
  left: { number: number; text: string } | null;
  right: { number: number; text: string } | null;
  changed: boolean;
};

type Step = { kind: "same" | "old" | "new"; text: string };

/** Beyond this many differences the middle part is shown as replaced, to keep the browser quick. */
const MAX_DISTANCE = 1500;

/** Shortest edit script between two lists of lines (Myers, 1986). */
function editScript(a: readonly string[], b: readonly string[]): Step[] {
  const replaced = () => [
    ...a.map<Step>((text) => ({ kind: "old", text })),
    ...b.map<Step>((text) => ({ kind: "new", text })),
  ];
  if (a.length === 0 || b.length === 0) return replaced();
  const furthest = new Map<number, number>([[1, 0]]);
  const trace: Map<number, number>[] = [];
  const limit = Math.min(a.length + b.length, MAX_DISTANCE);
  let found = false;
  for (let distance = 0; distance <= limit && !found; distance += 1) {
    trace.push(new Map(furthest));
    for (let k = -distance; k <= distance; k += 2) {
      const down = k === -distance || (k !== distance && furthest.get(k - 1)! < furthest.get(k + 1)!);
      let x = down ? furthest.get(k + 1)! : furthest.get(k - 1)! + 1;
      while (x < a.length && x - k < b.length && a[x] === b[x - k]) x += 1;
      furthest.set(k, x);
      if (x >= a.length && x - k >= b.length) {
        found = true;
        break;
      }
    }
  }
  if (!found) return replaced();

  const steps: Step[] = [];
  let x = a.length;
  let y = b.length;
  for (let distance = trace.length - 1; distance >= 0; distance -= 1) {
    const reach = trace[distance]!;
    const k = x - y;
    const down = k === -distance || (k !== distance && reach.get(k - 1)! < reach.get(k + 1)!);
    const previous = down ? k + 1 : k - 1;
    const fromX = distance === 0 ? 0 : reach.get(previous)!;
    const fromY = distance === 0 ? 0 : fromX - previous;
    while (x > fromX && y > fromY) {
      x -= 1;
      y -= 1;
      steps.push({ kind: "same", text: a[x]! });
    }
    if (distance === 0) break;
    if (down) steps.push({ kind: "new", text: b[(y -= 1)]! });
    else steps.push({ kind: "old", text: a[(x -= 1)]! });
  }
  return steps.reverse();
}

/** Lines of two texts side by side; changed lines of one block share rows. */
export function diffLines(before: string, after: string): DiffRow[] {
  const split = (text: string) => text.replace(/\r\n?/g, "\n").replace(/\n$/, "").split("\n");
  const a = split(before);
  const b = split(after);
  let head = 0;
  while (head < a.length && head < b.length && a[head] === b[head]) head += 1;
  let tail = 0;
  while (tail < a.length - head && tail < b.length - head && a[a.length - 1 - tail] === b[b.length - 1 - tail]) tail += 1;
  const same = (text: string): Step => ({ kind: "same", text });
  const steps = [
    ...a.slice(0, head).map(same),
    ...editScript(a.slice(head, a.length - tail), b.slice(head, b.length - tail)),
    ...a.slice(a.length - tail).map(same),
  ];

  const rows: DiffRow[] = [];
  let left = 0;
  let right = 0;
  let olds: DiffRow["left"][] = [];
  let news: DiffRow["right"][] = [];
  const flush = () => {
    for (let index = 0; index < Math.max(olds.length, news.length); index += 1) {
      rows.push({ left: olds[index] ?? null, right: news[index] ?? null, changed: true });
    }
    olds = [];
    news = [];
  };
  for (const { kind, text } of steps) {
    if (kind === "old") olds.push({ number: (left += 1), text });
    else if (kind === "new") news.push({ number: (right += 1), text });
    else {
      flush();
      rows.push({ left: { number: (left += 1), text }, right: { number: (right += 1), text }, changed: false });
    }
  }
  flush();
  return rows;
}

export type DiffBlock = { kind: "rows"; rows: DiffRow[] } | { kind: "gap"; rows: DiffRow[] };

/** Folds long unchanged stretches, keeping some lines around every change. */
export function foldDiff(rows: readonly DiffRow[], context = 3): DiffBlock[] {
  const near = rows.map(() => false);
  rows.forEach((row, index) => {
    if (!row.changed) return;
    for (let at = Math.max(0, index - context); at <= Math.min(rows.length - 1, index + context); at += 1) near[at] = true;
  });
  const blocks: DiffBlock[] = [];
  rows.forEach((row, index) => {
    const kind = near[index] ? "rows" : "gap";
    const last = blocks.at(-1);
    if (last?.kind === kind) last.rows.push(row);
    else blocks.push({ kind, rows: [row] });
  });
  return blocks;
}

export function countChanges(rows: readonly DiffRow[]): { removed: number; added: number } {
  const changed = rows.filter((row) => row.changed);
  return { removed: changed.filter((row) => row.left).length, added: changed.filter((row) => row.right).length };
}
