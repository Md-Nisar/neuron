import type { DataCell, DataResult } from "@/lib/stream";

import { displaySafe } from "./displaySafe";

/**
 * The rows a data citation stands for (ADR 0018 decision 5), exactly as the gateway returned
 * them: numbers are not rounded or reformatted, so they read as the query produced them.
 * Column names and cells are database text, rendered as React text through `displaySafe`.
 */
export function ResultTable({ result, label }: Readonly<{ result: DataResult; label: string }>) {
  const shown = result.rows.length;
  return (
    <div className="space-y-1">
      {/* Focusable, so the rows can be scrolled from the keyboard. */}
      <div
        role="region"
        aria-label={label}
        tabIndex={0}
        className="max-h-64 overflow-auto rounded-sm border outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50"
      >
        <table className="w-full border-collapse text-left tabular-nums">
          <caption className="sr-only">{label}</caption>
          <thead className="sticky top-0 bg-muted">
            <tr>
              {result.columns.map((column, index) => (
                <th
                  key={`${String(index)}:${column.name}`}
                  scope="col"
                  className="px-2 py-1 font-medium whitespace-nowrap"
                >
                  {displaySafe(column.name)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {result.rows.map((row, rowIndex) => (
              // Rows have no id; their order is the result's and never changes.
              <tr key={String(rowIndex)} className="border-t">
                {row.map((value, cellIndex) => (
                  <td key={String(cellIndex)} className="px-2 py-1 align-top">
                    {text(value)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {result.truncated && (
        <p className="text-muted-foreground">
          First {shown} {shown === 1 ? "row" : "rows"}: the result was cut to fit.
        </p>
      )}
    </div>
  );
}

function text(value: DataCell): string {
  if (value === null) return "—";
  return typeof value === "string" ? displaySafe(value) : String(value);
}
