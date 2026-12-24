/**
 * A small Markdown reader for stories. It returns a tree that React renders as elements, so text from a
 * story never becomes HTML: tags stay visible text, and links go only where `safeLink` allows.
 */

export type Inline =
  | { kind: "text"; text: string }
  | { kind: "strong" | "em"; children: Inline[] }
  | { kind: "code"; text: string }
  | { kind: "link"; href: string; children: Inline[] }
  | { kind: "break" };
export type Section =
  | { kind: "heading"; level: 1 | 2 | 3; children: Inline[] }
  | { kind: "paragraph"; children: Inline[] }
  | { kind: "list"; ordered: boolean; start: number; items: Section[][] }
  | { kind: "quote"; children: Section[] }
  | { kind: "code"; text: string }
  | { kind: "rule" };

const ALLOWED = new Set(["http:", "https:", "mailto:"]);

/** The address of a link if it leads to the web or to a mailbox, else null. */
export function safeLink(address: string): string | null {
  // Browsers drop control characters inside a scheme, as in `java\nscript:`.
  if (/[\u0000-\u0020\u007f]/.test(address)) return null;
  try {
    const url = new URL(address);
    return ALLOWED.has(url.protocol) ? url.href : null;
  } catch {
    return null;
  }
}

const DEPTH = 6;
const FENCE = /^ {0,3}(```|~~~)/;
const HEADING = /^ {0,3}(#{1,6})[ \t]+(.*)$/;
const RULE = /^ {0,3}([-*_])[ \t]*(?:\1[ \t]*){2,}$/;
const QUOTE = /^ {0,3}> ?/;
const ITEM = /^( {0,3})(?:([-*+])|(\d{1,9})[.)])[ \t]+(.*)$/;

export function parseMarkdown(text: string): Section[] {
  return readSections(text.replace(/\r\n?/g, "\n").replaceAll("\t", "    ").split("\n"), 0);
}

function readSections(lines: readonly string[], depth: number): Section[] {
  const sections: Section[] = [];
  let at = 0;
  const startsBlock = (line: string) => FENCE.test(line) || HEADING.test(line) || RULE.test(line) || QUOTE.test(line) || ITEM.test(line);
  while (at < lines.length) {
    const line = lines[at]!;
    if (line.trim() === "") {
      at += 1;
      continue;
    }
    const fence = FENCE.exec(line)?.[1];
    if (fence) {
      const from = (at += 1);
      while (at < lines.length && !lines[at]!.trimStart().startsWith(fence)) at += 1;
      sections.push({ kind: "code", text: lines.slice(from, at).join("\n") });
      at += 1;
      continue;
    }
    const heading = HEADING.exec(line);
    if (heading) {
      const level = Math.min(3, heading[1]!.length) as 1 | 2 | 3;
      sections.push({ kind: "heading", level, children: readInline(heading[2]!.replace(/[ \t]#+[ \t]*$/, "").trim()) });
      at += 1;
      continue;
    }
    if (RULE.test(line)) {
      sections.push({ kind: "rule" });
      at += 1;
      continue;
    }
    if (QUOTE.test(line) && depth < DEPTH) {
      const inner: string[] = [];
      while (at < lines.length && QUOTE.test(lines[at]!)) inner.push(lines[at++]!.replace(QUOTE, ""));
      sections.push({ kind: "quote", children: readSections(inner, depth + 1) });
      continue;
    }
    const first = ITEM.exec(line);
    if (first && depth < DEPTH) {
      const ordered = first[3] !== undefined;
      const items: Section[][] = [];
      while (at < lines.length) {
        const item = ITEM.exec(lines[at]!);
        if (!item || (item[3] !== undefined) !== ordered || RULE.test(lines[at]!)) break;
        const inner = [item[4]!];
        const indent = item[1]!.length + 2;
        at += 1;
        while (at < lines.length) {
          const next = lines[at]!;
          const deep = next.length - next.trimStart().length >= indent;
          const blank = next.trim() === "";
          // A blank line belongs to the item only when more of the item follows.
          if (blank && !(lines[at + 1] ?? "").startsWith(" ".repeat(indent))) break;
          if (!blank && !deep && (startsBlock(next) || inner.at(-1) === "")) break;
          inner.push(next.replace(new RegExp(`^ {0,${Math.max(indent, ordered ? 3 : 2)}}`), ""));
          at += 1;
        }
        items.push(readSections(inner, depth + 1));
        while (at + 1 < lines.length && lines[at]!.trim() === "" && ITEM.test(lines[at + 1]!)) at += 1;
      }
      sections.push({ kind: "list", ordered, start: Number(first[3] ?? 1), items });
      continue;
    }
    const paragraph = [line];
    at += 1;
    while (at < lines.length && lines[at]!.trim() !== "" && !startsBlock(lines[at]!)) paragraph.push(lines[at++]!);
    sections.push({ kind: "paragraph", children: readInline(paragraph.map((part) => part.trimStart()).join("\n").trimEnd()) });
  }
  return sections;
}

/** Reads emphasis, code, links and line breaks. Marks without a partner stay as they were typed. */
export function readInline(text: string, depth = 0): Inline[] {
  const found: Inline[] = [];
  let plain = "";
  const flush = () => {
    if (plain) found.push({ kind: "text", text: plain });
    plain = "";
  };
  const add = (item: Inline) => {
    flush();
    found.push(item);
  };
  let at = 0;
  while (at < text.length) {
    const char = text[at]!;
    if (char === "\\" && /[!-/:-@[-`{-~]/.test(text[at + 1] ?? "")) {
      plain += text[at + 1];
      at += 2;
      continue;
    }
    if (char === "\n") {
      const hard = / {2,}$/.test(plain) || plain.endsWith("\\");
      plain = hard ? plain.replace(/(\\| +)$/, "") : `${plain.trimEnd()} `;
      if (hard) add({ kind: "break" });
      at += 1;
      continue;
    }
    if (char === "`") {
      const ticks = /^`+/.exec(text.slice(at))![0];
      const end = text.indexOf(ticks, at + ticks.length);
      if (end !== -1) {
        add({ kind: "code", text: text.slice(at + ticks.length, end).replaceAll("\n", " ").trim() });
        at = end + ticks.length;
      } else {
        plain += ticks;
        at += ticks.length;
      }
      continue;
    }
    if (depth < DEPTH && char === "[") {
      const link = readLink(text, at);
      if (link) {
        const href = safeLink(link.address);
        const children = readInline(link.label, depth + 1);
        // An address that is not allowed leaves its text without a link.
        if (href) add({ kind: "link", href, children });
        else {
          flush();
          found.push(...children);
        }
        at = link.end;
        continue;
      }
    }
    if (char === "<" || (char === "h" && !/\w$/.test(plain))) {
      const match = (char === "<" ? /^<((?:https?:\/\/|mailto:)[^\s<>]+)>/ : /^(https?:\/\/[^\s<>]*[^\s<>.,;:!?'")\]*_])/).exec(text.slice(at, at + 2000));
      const href = match && safeLink(match[1]!);
      if (match && href) {
        add({ kind: "link", href, children: [{ kind: "text", text: match[1]!.replace(/^mailto:/, "") }] });
        at += match[0].length;
        continue;
      }
    }
    if (depth < DEPTH && (char === "*" || char === "_")) {
      const double = text[at + 1] === char;
      const mark = double ? char + char : char;
      const end = findEnd(text, at + mark.length, mark, /\w$/.test(plain));
      if (end !== -1) {
        add({ kind: double ? "strong" : "em", children: readInline(text.slice(at + mark.length, end), depth + 1) });
        at = end + mark.length;
        continue;
      }
      plain += mark;
      at += mark.length;
      continue;
    }
    plain += char;
    at += 1;
  }
  flush();
  return found;
}

/** Where emphasis ends, or -1 when the mark is only a character, as in `2 * 3` or `birth_rate`. */
function findEnd(text: string, from: number, mark: string, insideWord: boolean): number {
  if (/^\s?$/.test(text[from] ?? "") || (mark[0] === "_" && insideWord)) return -1;
  for (let at = text.indexOf(mark, from + 1); at !== -1; at = text.indexOf(mark, at + 1)) {
    if (/\s/.test(text[at - 1]!) || text[at - 1] === "\\") continue;
    if (mark.length === 1 && text[at + 1] === mark) {
      at += 1;
      continue;
    }
    if (mark[0] === "_" && /\w/.test(text[at + mark.length] ?? "")) continue;
    return at;
  }
  return -1;
}

/** `[label](address)` or `[label](address "title")`; the title is not used. */
function readLink(text: string, from: number): { label: string; address: string; end: number } | null {
  let depth = 0;
  for (let at = from; at < text.length; at += 1) {
    if (text[at] === "\\") at += 1;
    else if (text[at] === "[") depth += 1;
    else if (text[at] === "]" && (depth -= 1) === 0) {
      const target = /^\(\s*<?((?:[^\s()<>]|\([^\s()<>]*\))*)>?(?:\s+(?:"[^"]*"|'[^']*'))?\s*\)/.exec(text.slice(at + 1, at + 3000));
      return target ? { label: text.slice(from + 1, at), address: target[1]!, end: at + 1 + target[0].length } : null;
    }
  }
  return null;
}
