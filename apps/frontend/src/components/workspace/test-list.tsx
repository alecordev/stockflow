import type { Definition } from "@/lib/api";
import { readTests } from "@/lib/definition";
import { formatNumber } from "@/lib/format";
import { humanize } from "@/lib/names";

/** What a test run will check: the statements of the model, and the automatic ones. */
export function TestList({ definition }: { definition: Definition }) {
  const tests = readTests(definition);
  return (
    <section aria-label="Tests" className="flex flex-col gap-3 p-4 text-sm">
      <h2 className="text-[0.9375rem]">Tests</h2>
      {tests.length === 0 && (
        <p className="text-muted">
          This model states no tests of its own. Add some under <code className="font-mono">tests</code> in the source, such as{" "}
          <code className="font-mono">never_negative: population &gt;= 0</code>.
        </p>
      )}
      <ul className="flex flex-col gap-2.5">
        {tests.map((test) => {
          const changes = Object.entries(test.overrides).map(([id, value]) => `${humanize(id)} ${formatNumber(value)}`);
          if (test.scenario) changes.unshift(`scenario ${humanize(test.scenario)}`);
          return (
            <li key={test.name}>
              <p className="font-semibold">{test.title}</p>
              <p className="font-mono text-[0.8125rem] wrap-anywhere">{test.check}</p>
              {changes.length > 0 && <p className="text-muted">With {changes.join(", ")}</p>}
            </li>
          );
        })}
      </ul>
      <p className="text-muted">General checks that apply to every model are added by themselves.</p>
    </section>
  );
}
