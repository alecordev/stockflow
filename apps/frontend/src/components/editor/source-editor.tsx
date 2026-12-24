"use client";

import { defaultKeymap, history, historyKeymap, indentWithTab } from "@codemirror/commands";
import { json } from "@codemirror/lang-json";
import { yaml } from "@codemirror/lang-yaml";
import {
  bracketMatching,
  foldGutter,
  HighlightStyle,
  indentOnInput,
  StreamLanguage,
  syntaxHighlighting,
} from "@codemirror/language";
import { toml } from "@codemirror/legacy-modes/mode/toml";
import { lintGutter, setDiagnostics, type Diagnostic } from "@codemirror/lint";
import { Compartment, EditorState } from "@codemirror/state";
import {
  drawSelection,
  EditorView,
  highlightActiveLine,
  highlightActiveLineGutter,
  keymap,
  lineNumbers,
} from "@codemirror/view";
import { tags } from "@lezer/highlight";
import { useEffect, useImperativeHandle, useRef } from "react";
import type { SourceFormat, ValidationIssue } from "@/lib/api";
import { locateIssue } from "@/lib/issues";

const look = EditorView.theme({
  "&": { height: "100%", fontSize: "13.5px", backgroundColor: "var(--panel)", color: "var(--ink)" },
  "&.cm-focused": { outline: "none" },
  ".cm-scroller": { fontFamily: "var(--font-mono)", lineHeight: "1.6" },
  ".cm-gutters": { backgroundColor: "var(--sunken)", color: "var(--muted)", borderRight: "1px solid var(--line)" },
  ".cm-activeLine": { backgroundColor: "color-mix(in srgb, var(--water) 8%, transparent)" },
  ".cm-activeLineGutter": { backgroundColor: "color-mix(in srgb, var(--water) 18%, transparent)" },
  ".cm-cursor": { borderLeftColor: "var(--dye)", borderLeftWidth: "2px" },
  "&.cm-focused > .cm-scroller > .cm-selectionLayer .cm-selectionBackground, .cm-selectionBackground": {
    backgroundColor: "var(--water-fill)",
  },
  ".cm-tooltip": { backgroundColor: "var(--panel)", border: "1px solid var(--line-strong)", color: "var(--ink)" },
  ".cm-foldGutter span": { color: "var(--muted)" },
});

const highlight = HighlightStyle.define([
  { tag: [tags.propertyName, tags.definition(tags.propertyName), tags.heading], color: "var(--water)", fontWeight: "600" },
  { tag: [tags.number, tags.bool, tags.null, tags.atom], color: "var(--dye)" },
  { tag: tags.comment, color: "var(--muted)", fontStyle: "italic" },
  { tag: [tags.punctuation, tags.separator, tags.bracket], color: "var(--muted)" },
]);

const LANGUAGES = {
  yaml: () => yaml(),
  json: () => json(),
  toml: () => StreamLanguage.define(toml),
};

export type SourceEditorHandle = { reveal: (issue: ValidationIssue) => void };

/**
 * CodeMirror around a model document. `initial` is only read when the editor is created or its
 * `key` changes; afterwards the editor owns the text and reports edits through `onChange`.
 */
export function SourceEditor({
  initial,
  format,
  issues,
  warnings,
  onChange,
  onSave,
  ref,
}: {
  initial: string;
  format: SourceFormat;
  issues: readonly ValidationIssue[];
  warnings: readonly ValidationIssue[];
  onChange: (source: string) => void;
  onSave?: () => void;
  ref?: React.Ref<SourceEditorHandle>;
}) {
  const host = useRef<HTMLDivElement>(null);
  const view = useRef<EditorView | null>(null);
  const language = useRef(new Compartment());
  const callbacks = useRef({ onChange, onSave });
  const firstText = useRef(initial);
  const firstFormat = useRef(format);

  useEffect(() => {
    callbacks.current = { onChange, onSave };
  });

  useEffect(() => {
    const save = () => {
      callbacks.current.onSave?.();
      return true;
    };
    const editor = new EditorView({
      parent: host.current!,
      state: EditorState.create({
        doc: firstText.current,
        extensions: [
          lineNumbers(),
          foldGutter(),
          lintGutter(),
          history(),
          drawSelection(),
          indentOnInput(),
          bracketMatching(),
          highlightActiveLine(),
          highlightActiveLineGutter(),
          EditorState.tabSize.of(2),
          keymap.of([{ key: "Mod-s", run: save }, ...defaultKeymap, ...historyKeymap, indentWithTab]),
          language.current.of(LANGUAGES[firstFormat.current]()),
          syntaxHighlighting(highlight),
          look,
          EditorView.contentAttributes.of({ "aria-label": "Model source" }),
          EditorView.updateListener.of((update) => {
            if (update.docChanged) callbacks.current.onChange(update.state.doc.toString());
          }),
        ],
      }),
    });
    view.current = editor;
    return () => {
      editor.destroy();
      view.current = null;
    };
  }, []);

  useEffect(() => {
    view.current?.dispatch({ effects: language.current.reconfigure(LANGUAGES[format]()) });
  }, [format]);

  useEffect(() => {
    const editor = view.current;
    if (!editor) return;
    const text = editor.state.doc.toString();
    const mark = (severity: Diagnostic["severity"]) => (issue: ValidationIssue): Diagnostic => {
      const number = locateIssue(text, format, issue) ?? 1;
      const line = editor.state.doc.line(Math.min(number, editor.state.doc.lines));
      const indent = line.text.length - line.text.trimStart().length;
      return { from: line.from + indent, to: line.to, severity, message: issue.message };
    };
    const diagnostics = [...issues.map(mark("error")), ...warnings.map(mark("warning"))];
    editor.dispatch(setDiagnostics(editor.state, diagnostics));
  }, [issues, warnings, format]);

  useImperativeHandle(ref, () => ({
    reveal: (issue) => {
      const editor = view.current;
      if (!editor) return;
      const number = locateIssue(editor.state.doc.toString(), format, issue);
      if (number === null) return;
      const line = editor.state.doc.line(Math.min(number, editor.state.doc.lines));
      editor.dispatch({ selection: { anchor: line.to }, effects: EditorView.scrollIntoView(line.from, { y: "center" }) });
      editor.focus();
    },
  }));

  return <div ref={host} className="size-full min-h-0 overflow-hidden" />;
}
