import type { SourceFormat, ValidationIssue } from "./api";

const escape = (text: string) => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

function keyPattern(key: string, format: SourceFormat): RegExp {
  const name = escape(key);
  if (format === "json") return new RegExp(`"${name}"\\s*:`);
  if (format === "toml") {
    return new RegExp(`^\\s*(?:\\[+\\s*(?:[^\\]]*\\.)?"?${name}"?\\s*\\]+|"?${name}"?\\s*(?:=|\\.))`);
  }
  return new RegExp(`(?:^\\s*(?:-\\s+)?|[{,]\\s*)["']?${name}["']?\\s*:`);
}

/**
 * Best-effort 1-based line for an issue path such as `flows.births`: each part is searched
 * after the line of the previous one. Returns null when not even the first part is found.
 */
export function findIssueLine(source: string, format: SourceFormat, path: string): number | null {
  const parts = path.split(/[.[\]]+/).filter((part) => part && !/^\d+$/.test(part));
  if (parts.length === 0) return null;
  const lines = source.split("\n");
  if (format === "toml") {
    const table = lines.findIndex((line) => {
      const header = /^\s*\[+\s*([^\]]+?)\s*\]+/.exec(line)?.[1]?.replaceAll('"', "");
      return header === parts.join(".");
    });
    if (table !== -1) return table + 1;
  }
  let from = 0;
  let found: number | null = null;
  for (const part of parts) {
    const pattern = keyPattern(part, format);
    let line = -1;
    for (let index = from; index < lines.length; index += 1) {
      if (pattern.test(lines[index]!)) {
        line = index;
        break;
      }
    }
    if (line === -1) break;
    found = line + 1;
    from = line;
  }
  return found;
}

/** Line of an issue: from its path, else from a "line 18" in the message of a syntax error. */
export function locateIssue(source: string, format: SourceFormat, issue: ValidationIssue): number | null {
  const byPath = findIssueLine(source, format, issue.path);
  if (byPath !== null) return byPath;
  const mentioned = /\bline (\d+)/i.exec(issue.message)?.[1];
  return mentioned === undefined ? null : Number(mentioned);
}
