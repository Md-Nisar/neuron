import type { DataResult } from "@/lib/stream";

/**
 * Which chart, if any, a cited result gets (ADR 0018 decision 3). Chosen from the column types
 * the gateway reported, never by the model; anything else is shown as a table only.
 * - line: one date or timestamp column and one to four number columns, two rows or more;
 * - bar: one string column and one number column, two to 50 rows, in the result's order.
 * A result with a masked column is never charted.
 */
export type ChartChoice =
  { kind: "line"; x: string; y: string[] } | { kind: "bar"; x: string; y: string };

const MAX_LINES = 4;

export function chooseChart(result: DataResult): ChartChoice | null {
  const { columns, rows } = result;
  if (rows.length < 2 || columns.some((column) => column.masked)) return null;
  const numbers = columns.filter((column) => column.type === "number").map((c) => c.name);
  const times = columns.filter((c) => c.type === "date" || c.type === "timestamp");
  const texts = columns.filter((column) => column.type === "string");
  // Vega reads fields by name, so a repeated name could chart the wrong column.
  if (new Set(columns.map((column) => column.name)).size !== columns.length) return null;
  const [time] = times;
  if (
    time &&
    times.length === 1 &&
    numbers.length >= 1 &&
    numbers.length <= MAX_LINES &&
    columns.length === 1 + numbers.length
  ) {
    return { kind: "line", x: time.name, y: numbers };
  }
  const [text] = texts;
  const [number] = numbers;
  if (text && number && columns.length === 2) {
    return { kind: "bar", x: text.name, y: number };
  }
  return null;
}
