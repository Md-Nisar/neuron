import { mountChart } from "flint-chart/interactive/vegalite";
import { expressionInterpreter } from "vega-interpreter";

import type { ChartValue, DataResult, Encoding, FlintChart } from "@/lib/stream";
import { encodingField } from "@/lib/stream";

import { displaySafe } from "./displaySafe";

const HEIGHT = 280;
const CHANNELS = new Set(["x", "y", "color"]);
const FOCUSABLE = "a, button, input, select, textarea, [tabindex], [contenteditable]";

/** Flint's chart input. `FlintChart` was checked to fit it, less the rows this adds. */
type Input = Parameters<typeof mountChart>[1];

/**
 * Flint's input for the model's chart over the citation's rows (ADR 0019 decision 5), built
 * here, never taken whole from the model.
 *
 * - The rows are the citation's result, with masked columns left out.
 * - Columns go in under fixed field names (`f0`, `f1`, ...), so a column named `a.b` or
 *   `datum['x']` is a display name, never a field path. The chart's field names are mapped to
 *   them; every column keeps its own name as its display name unless the model gave one.
 * - Every text, from the model or the database, goes through `displaySafe`, so bidirectional and
 *   invisible characters cannot reorder or hide a label.
 */
export function flintInput(chart: FlintChart, result: DataResult): Input {
  const field = new Map<string, string>();
  const names: Record<string, string> = {};
  result.columns.forEach((column, at) => {
    if (column.masked) return;
    field.set(column.name, `f${String(at)}`);
    names[`f${String(at)}`] = column.name;
  });
  // `parseChart` let through only fields that name an unmasked column.
  const rename = (name: ChartValue | undefined): string => field.get(String(name)) ?? "";
  const renameKeys = (map: Record<string, string> = {}): Record<string, string> =>
    Object.fromEntries(Object.entries(map).map(([key, value]) => [rename(key), value]));
  const encodings = Object.fromEntries(
    Object.entries(chart.chart_spec.encodings).map(([channel, encoding]: [string, Encoding]) => [
      channel,
      typeof encoding === "string" ? rename(encoding) : renameEncoding(encoding),
    ]),
  );
  // `sortBy` names a channel (x, y, color) or a column: a column is renamed like `field`.
  function renameEncoding(encoding: Exclude<Encoding, string>) {
    const { sortBy } = encoding;
    const column = typeof sortBy === "string" && !CHANNELS.has(sortBy) && field.has(sortBy);
    return {
      ...encoding,
      field: rename(encodingField(encoding)),
      ...(column ? { sortBy: rename(sortBy) } : {}),
    };
  }
  const values = result.rows.map((row) =>
    Object.fromEntries(
      [...field.values()].map((name) => {
        const cell = row[Number(name.slice(1))] ?? null;
        return [name, typeof cell === "string" ? displaySafe(cell) : cell];
      }),
    ),
  );
  const input = {
    ...safe({
      ...chart,
      chart_spec: { ...chart.chart_spec, encodings },
      field_display_names: { ...names, ...renameKeys(chart.field_display_names) },
      semantic_types: renameKeys(chart.semantic_types),
    }),
    data: { values },
  };
  return input as Input;
}

/** Every string in a value passed through `displaySafe`; the fixed field names are unchanged. */
function safe<T>(value: T): T {
  if (typeof value === "string") return displaySafe(value) as T;
  if (Array.isArray(value)) return value.map(safe) as T;
  if (typeof value === "object" && value !== null) {
    return Object.fromEntries(
      Object.entries(value).map(([key, item]) => [displaySafe(key), safe(item)]),
    ) as T;
  }
  return value;
}

/**
 * Draw the model's chart into `element`; the returned function removes it. Loaded only when a
 * chart is drawn. The policy allows no `eval`: Vega's expressions run in `vega-interpreter`.
 * Flint's tooltip and filter styles come from the page's own stylesheet (`/flint-chart.css`,
 * linked under the ids Flint checks), so it injects none.
 */
export async function drawFlintChart(
  element: HTMLElement,
  chart: FlintChart,
  result: DataResult,
): Promise<() => void> {
  const surface = mountChart(element, flintInput(chart, result), {
    backend: "vegalite",
    renderer: "svg",
    expressionInterpreter,
    background: "transparent",
    keyboardTargeting: false,
    availableSize: { width: element.clientWidth || 600, height: HEIGHT },
  });
  try {
    await surface.ready;
  } catch (error) {
    surface.destroy();
    throw error;
  }
  // The chart is hidden from assistive technology, with the table as its text alternative, so
  // nothing in it may be a tab stop. Flint makes its container one so that Escape can clear a
  // selection (a pointer press still focuses it for that), and can add buttons later, so this
  // runs again whenever the chart changes.
  const untab = () => {
    for (const node of [element, ...element.querySelectorAll<HTMLElement>(FOCUSABLE)]) {
      if (node.tabIndex >= 0) node.tabIndex = -1;
    }
  };
  untab();
  const watch = new MutationObserver(untab);
  watch.observe(element, {
    subtree: true,
    childList: true,
    attributes: true,
    attributeFilter: ["tabindex"],
  });
  return () => {
    watch.disconnect();
    surface.destroy();
  };
}
