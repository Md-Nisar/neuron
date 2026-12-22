/**
 * The model's chart on a data citation (ADR 0019 decision 4): Flint's chart input, without data.
 * The server checked it and Flint drew it, but its text is still the model's, and the model may
 * have read injected text in the result. So the browser checks the same rules again
 * (`tools/charts.py`) and drops a chart that breaks any of them: the result then shows with the
 * rule chart or as a table. The rows never come from here, only from the citation's result.
 */
import type { DataResult } from "./dataCitations";

export type ChartValue = string | number | boolean | null;
export type Encoding = string | Record<string, ChartValue>;

export interface FlintChart {
  chart_spec: {
    chartType: string;
    title?: string;
    subtitle?: string;
    label?: string;
    source?: string;
    encodings: Record<string, Encoding>;
    chartProperties?: Record<string, ChartValue>;
  };
  semantic_types?: Record<string, string>;
  field_display_names?: Record<string, string>;
  interaction_spec?: { interactions: { type: string }[] };
  theme_spec?: string;
}

const MAX_CHART_BYTES = 8192;
const MAX_TEXT_CHARS = 200;
const MAX_INTERACTIONS = 5;
const MAX_DEPTH = 6;

// flint-chart 1.2.2's Vega-Lite catalogue, less the map types (they load geography).
export const CHART_TYPES = new Set([
  "Area Chart",
  "Bar Chart",
  "Bar Table",
  "Boxplot",
  "Bullet Chart",
  "Bump Chart",
  "Calendar Heatmap",
  "Candlestick Chart",
  "Connected Scatter Plot",
  "Density Plot",
  "Donut Chart",
  "ECDF Plot",
  "Gantt Chart",
  "Grouped Bar Chart",
  "Heatmap",
  "Histogram",
  "KPI Card",
  "Line Chart",
  "Lollipop Chart",
  "Marginal Plot",
  "Pie Chart",
  "Pyramid Chart",
  "Radar Chart",
  "Range Area Chart",
  "Ranged Dot Plot",
  "Regression",
  "Ridgeline Plot",
  "Rose Chart",
  "Scatter Plot",
  "Slope Chart",
  "Sparkline",
  "Stacked Bar Chart",
  "Streamgraph",
  "Strip Plot",
  "Table",
  "Violin Plot",
  "Waterfall Chart",
]);
// Presets by type alone. `context-menu` lists host actions, and this host has none.
export const PRESETS = new Set([
  "click-highlight",
  "axis-highlight",
  "click-group-focus",
  "hover-group-focus",
  "click-annotate",
  "select",
  "lasso-select",
  "brush-x",
  "brush-y",
  "brush-angle",
  "brush-zoom",
  "linked-brush",
  "legend-toggle",
  "context-activate",
  "long-press",
  "double-activate",
  "inspect",
  "inspect-index",
  "navigate",
  "drag-reorder",
  "accessible-navigation",
  "filter-controls",
]);
export const THEMES = new Set([
  "nyt",
  "economist",
  "swiss",
  "nature",
  "mckinsey",
  "datawrapper",
  "powerbi",
  "powerbi-light",
  "pop",
  "cartoon",
  "apple",
  "de-stijl",
  "bbc",
  "material",
]);
const CHART_KEYS = new Set([
  "chart_spec",
  "semantic_types",
  "interaction_spec",
  "field_display_names",
  "theme_spec",
]);
const SPEC_KEYS = new Set([
  "chartType",
  "title",
  "subtitle",
  "label",
  "source",
  "encodings",
  "chartProperties",
]);
const DATA_KEYS = new Set(["data", "values", "url", "href", "src", "format", "file", "datafile"]);
const UNSAFE_TEXT = /[<>]|(?:javascript|vbscript|data)\s*:/i;
const CONTROL = /\p{C}/u;
// Keys an object already has: a chart key named so could reach a prototype, not a value.
const INHERITED = new Set(["__proto__", ...Object.getOwnPropertyNames(Object.prototype)]);
const MAX_NUMBER = 1e6; // a chart's numbers are sizes and counts, never this large

type Json = ChartValue | Json[] | { [key: string]: Json };

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** Only JSON values, to a fixed depth, with no data keys and only short, plain text. */
function plain(value: unknown, depth: number): value is Json {
  if (depth > MAX_DEPTH) return false;
  if (Array.isArray(value)) return value.every((item) => plain(item, depth + 1));
  if (isRecord(value)) {
    return Object.entries(value).every(
      ([key, item]) =>
        !DATA_KEYS.has(key.toLowerCase()) &&
        !INHERITED.has(key) &&
        text(key) &&
        plain(item, depth + 1),
    );
  }
  if (typeof value === "string") return text(value);
  return (
    value === null ||
    typeof value === "boolean" ||
    (typeof value === "number" && Number.isFinite(value) && Math.abs(value) <= MAX_NUMBER)
  );
}

function text(value: string): boolean {
  return value.length <= MAX_TEXT_CHARS && !CONTROL.test(value) && !UNSAFE_TEXT.test(value);
}

function flat(value: unknown): value is Record<string, ChartValue> {
  return isRecord(value) && Object.values(value).every((v) => v === null || typeof v !== "object");
}

function within(value: Record<string, unknown>, keys: Set<string>): boolean {
  return Object.keys(value).every((key) => keys.has(key));
}

function texts(value: unknown): value is Record<string, string> {
  return isRecord(value) && Object.values(value).every((v) => typeof v === "string");
}

function interactions(value: unknown): boolean {
  if (value === undefined) return true;
  if (!isRecord(value) || Object.keys(value).join() !== "interactions") return false;
  const list = value["interactions"];
  return (
    Array.isArray(list) &&
    list.length <= MAX_INTERACTIONS &&
    list.every(
      (item) =>
        isRecord(item) &&
        Object.keys(item).join() === "type" &&
        typeof item["type"] === "string" &&
        PRESETS.has(item["type"]),
    )
  );
}

/** The column an encoding names: the string itself, or its `field`. */
export function encodingField(encoding: Encoding): ChartValue | undefined {
  return typeof encoding === "string" ? encoding : encoding["field"];
}

/** `value` as a chart for `result`, or null when any rule refuses it. */
export function parseChart(value: unknown, result: DataResult | null): FlintChart | null {
  if (value === null || value === undefined || result === null) return null;
  if (!isRecord(value) || !plain(value, 0) || !within(value, CHART_KEYS)) return null;
  if (new TextEncoder().encode(JSON.stringify(value)).length > MAX_CHART_BYTES) return null;
  const spec = value["chart_spec"];
  if (!isRecord(spec) || !within(spec, SPEC_KEYS)) return null;
  const { chartType, encodings, chartProperties, source } = spec;
  if (typeof chartType !== "string" || !CHART_TYPES.has(chartType)) return null;
  if (source !== undefined && typeof source !== "string") return null;
  if (!isRecord(encodings) || Object.keys(encodings).length === 0) return null;
  if (!Object.values(encodings).every((e) => typeof e === "string" || flat(e))) return null;
  if (chartProperties !== undefined && !flat(chartProperties)) return null;
  for (const key of ["title", "subtitle", "label"]) {
    if (spec[key] !== undefined && typeof spec[key] !== "string") return null;
  }
  // Absent is allowed; null is not (the server refuses it too).
  const names = "field_display_names" in value ? value["field_display_names"] : {};
  const types = "semantic_types" in value ? value["semantic_types"] : {};
  if (!texts(names) || !texts(types)) return null;
  const theme = value["theme_spec"];
  if (theme !== undefined && !(typeof theme === "string" && THEMES.has(theme))) return null;
  if (!interactions(value["interaction_spec"])) return null;
  // A repeated column name could stand for either column: no chart names one then.
  if (new Set(result.columns.map((c) => c.name)).size !== result.columns.length) return null;
  const usable = new Set(result.columns.filter((c) => !c.masked).map((c) => c.name));
  const named = [
    ...Object.values(encodings as Record<string, Encoding>).map(encodingField),
    ...Object.keys(names),
    ...Object.keys(types),
  ];
  if (!named.every((name) => typeof name === "string" && usable.has(name))) return null;
  return value as unknown as FlintChart;
}
