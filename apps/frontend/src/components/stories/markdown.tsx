import { Fragment, useMemo } from "react";
import { parseMarkdown, type Inline, type Section } from "@/lib/markdown";

/** Text of a story. Only React elements are made, never HTML, so nothing in the text can run. */
export function Markdown({ text }: { text: string }) {
  const sections = useMemo(() => parseMarkdown(text), [text]);
  return (
    <div className="flex flex-col gap-4 text-[1.0625rem] leading-[1.7]">
      <Sections items={sections} />
    </div>
  );
}

function Sections({ items }: { items: readonly Section[] }) {
  return items.map((item, index) => <SectionView key={index} item={item} />);
}

function SectionView({ item }: { item: Section }) {
  switch (item.kind) {
    // The title of the story is the first heading of the page, so those in the text start at the second.
    case "heading": {
      const Tag = (["h2", "h3", "h4"] as const)[item.level - 1]!;
      const size = ["mt-5 text-2xl", "mt-4 text-xl", "mt-2 text-lg font-semibold"][item.level - 1];
      return (
        <Tag className={`leading-snug first:mt-0 ${size}`}>
          <Inlines items={item.children} />
        </Tag>
      );
    }
    case "paragraph":
      return (
        <p className="wrap-anywhere">
          <Inlines items={item.children} />
        </p>
      );
    case "list": {
      const items = item.items.map((sections, index) => (
        <li key={index} className="pl-1">
          <div className="flex flex-col gap-2">
            <Sections items={sections} />
          </div>
        </li>
      ));
      return item.ordered ? (
        <ol start={item.start} className="flex list-decimal flex-col gap-1.5 pl-6 marker:text-muted">
          {items}
        </ol>
      ) : (
        <ul className="flex list-disc flex-col gap-1.5 pl-6 marker:text-muted">{items}</ul>
      );
    }
    case "quote":
      return (
        <blockquote className="flex flex-col gap-3 border-l-2 border-line-strong pl-4 text-muted">
          <Sections items={item.children} />
        </blockquote>
      );
    case "code":
      return <pre className="overflow-x-auto rounded-md border border-line bg-sunken p-3 font-mono text-sm leading-normal">{item.text}</pre>;
    case "rule":
      return <hr className="my-2" />;
  }
}

function Inlines({ items }: { items: readonly Inline[] }) {
  return items.map((item, index) => {
    switch (item.kind) {
      case "text":
        return <Fragment key={index}>{item.text}</Fragment>;
      case "break":
        return <br key={index} />;
      case "code":
        return (
          <code key={index} className="rounded-[3px] bg-sunken px-1 py-0.5 font-mono text-[0.9em]">
            {item.text}
          </code>
        );
      case "strong":
        return (
          <strong key={index}>
            <Inlines items={item.children} />
          </strong>
        );
      case "em":
        return (
          <em key={index}>
            <Inlines items={item.children} />
          </em>
        );
      case "link":
        return (
          <a key={index} href={item.href} rel="noreferrer nofollow" className="text-water underline underline-offset-3">
            <Inlines items={item.children} />
          </a>
        );
    }
  });
}
