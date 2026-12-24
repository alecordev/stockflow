import type { DataColumn, DataPreview } from "@/lib/api";
import { plural } from "@/lib/format";

const KINDS: Record<DataColumn["kind"], string> = { number: "Numbers", date: "Dates", text: "Text" };

/** The first rows of a file, with what each column was taken for. */
export function PreviewTable({ preview, time, used }: { preview: DataPreview; time: string; used: readonly string[] }) {
  const roleOf = (name: string) => (name === time ? "time" : used.includes(name) ? "imported" : null);
  return (
    <div className="max-h-72 overflow-auto rounded-lg border border-line bg-panel" tabIndex={0} role="region" aria-label="First rows of the file">
      <table className="w-full text-sm">
        <caption className="sr-only">First rows of the file</caption>
        <thead className="sticky top-0 bg-panel">
          <tr>
            {preview.columns.map((column) => {
              const role = roleOf(column.name);
              return (
                <th key={column.name} scope="col" className="border-b border-line-strong px-3 py-2 text-left align-top font-semibold">
                  <span className="block max-w-56 truncate" title={column.name}>
                    {column.name}
                  </span>
                  <span className="block font-normal whitespace-nowrap text-muted">
                    {KINDS[column.kind]}
                    {column.missing > 0 && `, ${plural(column.missing, "gap")}`}
                    {role && <span className="text-water">, {role}</span>}
                  </span>
                </th>
              );
            })}
          </tr>
        </thead>
        <tbody className="tabular">
          {preview.preview.map((row, index) => (
            <tr key={index} className="border-b border-line last:border-0">
              {row.map((cell, column) => (
                <td key={column} className="px-3 py-1 whitespace-nowrap">
                  {cell === null || cell === "" ? <span className="text-muted">empty</span> : cell}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
