/** Undo and redo over immutable values. */
export type History<T> = { past: readonly T[]; present: T; future: readonly T[]; tag: string | null };

const LIMIT = 200;

export const startHistory = <T>(present: T): History<T> => ({ past: [], present, future: [], tag: null });

/** Adds a step. Consecutive steps with the same tag, such as typing in one field, become one. */
export function record<T>(history: History<T>, next: T, tag: string | null = null): History<T> {
  if (Object.is(next, history.present)) return history;
  if (tag !== null && tag === history.tag) return { ...history, present: next, future: [] };
  return { past: [...history.past, history.present].slice(-LIMIT), present: next, future: [], tag };
}

export function undo<T>(history: History<T>): History<T> {
  const present = history.past.at(-1);
  if (history.past.length === 0) return history;
  return { past: history.past.slice(0, -1), present: present as T, future: [history.present, ...history.future], tag: null };
}

export function redo<T>(history: History<T>): History<T> {
  if (history.future.length === 0) return history;
  const [present, ...future] = history.future;
  return { past: [...history.past, history.present], present: present as T, future, tag: null };
}
