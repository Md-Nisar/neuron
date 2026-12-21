import { describe, expect, it } from "vitest";

import type { DataResult } from "./dataCitations";
import { parseDataGrounding } from "./dataCitations";
import { parseChart } from "./flintChart";

const RESULT: DataResult = {
  columns: [
    { name: "dept", type: "string", masked: false },
    { name: "headcount", type: "number", masked: false },
    { name: "salary", type: "number", masked: true },
  ],
  rows: [["Sales", 4, null]],
  truncated: false,
};

const CHART = {
  chart_spec: {
    chartType: "Bar Chart",
    title: 'Staff "by" dept & co',
    encodings: { x: "dept", y: { field: "headcount", aggregate: "sum" } },
    chartProperties: { horizontal: true },
  },
  field_display_names: { headcount: "Head count" },
  semantic_types: { dept: "Category" },
  interaction_spec: { interactions: [{ type: "click-highlight" }, { type: "legend-toggle" }] },
  theme_spec: "nyt",
};

type Patch = Record<string, unknown>;
const top = (patch: Patch) => ({ ...CHART, ...patch });
const spec = (patch: Patch) => top({ chart_spec: { ...CHART.chart_spec, ...patch } });
const encodings = (patch: Patch) =>
  spec({ encodings: { ...CHART.chart_spec.encodings, ...patch } });
const presets = (...list: unknown[]) => top({ interaction_spec: { interactions: list } });
const properties = (count: number) =>
  spec({
    chartProperties: Object.fromEntries(
      Array.from({ length: count }, (_, i) => [`p${String(i)}`, "y".repeat(150)]),
    ),
  });

describe("the model's chart, checked again in the browser (ADR 0019 decision 4)", () => {
  it("keeps a chart that keeps every rule", () => {
    expect(parseChart(CHART, RESULT)).toEqual(CHART);
  });

  it.each([
    ["not an object", "Bar Chart"],
    ["an unknown key", top({ options: {} })],
    ["data", top({ data: { values: [] } })],
    ["a link key deep inside", encodings({ x: { field: "dept", url: "x" } })],
    ["markup in a title", spec({ title: "<b>hi</b>" })],
    ["a script link in text", spec({ subtitle: "JavaScript :alert(1)" })],
    ["an invisible character", spec({ title: "txt\u202Eexe" })],
    ["text over 200 characters", spec({ title: "x".repeat(201) })],
    ["a map type", spec({ chartType: "Choropleth" })],
    ["an unknown type", spec({ chartType: "Bar" })],
    ["no encodings", spec({ encodings: {} })],
    ["a nested encoding", encodings({ y: { field: "headcount", scale: { type: "log" } } })],
    ["a nested property", spec({ chartProperties: { a: [1] } })],
    ["a source link object", spec({ source: { text: "a" } })],
    ["a masked column", encodings({ y: "salary" })],
    ["an unknown column", encodings({ x: "region" })],
    ["a display name for an unknown column", top({ field_display_names: { region: "R" } })],
    ["a display name that is not text", top({ field_display_names: { dept: 1 } })],
    ["a theme object", top({ theme_spec: { name: "nyt" } })],
    ["an unknown theme", top({ theme_spec: "neon" })],
    ["an unknown preset", presets({ type: "zap" })],
    ["the host-action menu", presets({ type: "context-menu" })],
    ["preset options", presets({ type: "select", id: "a" })],
    ["over five presets", presets(...Array<unknown>(6).fill({ type: "select" }))],
    ["deep nesting", presets({ type: [[[[[["select"]]]]]] })],
    ["over 8 KB", properties(60)],
    ["null display names", top({ field_display_names: null })],
    ["null semantic types", top({ semantic_types: null })],
    [
      "a prototype channel",
      JSON.parse('{"chart_spec":{"chartType":"Bar Chart","encodings":{"__proto__":"dept"}}}'),
    ],
    ["a constructor channel", encodings({ constructor: "dept" })],
    ["a toString property", spec({ chartProperties: { toString: 1 } })],
    ["a huge number", spec({ chartProperties: { facetColumns: 1e9 } })],
  ])("drops a chart with %s", (_name, chart) => {
    expect(parseChart(chart, RESULT)).toBeNull();
  });

  it("keeps a chart of up to 8 KB", () => {
    expect(parseChart(properties(40), RESULT)).toEqual(properties(40));
  });

  it("drops a chart when two columns share a name", () => {
    const twice: DataResult = {
      ...RESULT,
      columns: [...RESULT.columns, { name: "dept", type: "number", masked: false }],
    };
    expect(parseChart(CHART, twice)).toBeNull();
  });

  it("drops the chart, not the citation", () => {
    const citation = {
      query_id: "q".repeat(32),
      source_id: "acme",
      sql: "SELECT 1",
      tables: [],
      terms: [],
      trust: "exploratory",
      verified_query: false,
      executed_as: "r",
      row_count: 1,
      truncated: false,
      result: RESULT,
      chart: { chart_spec: { chartType: "Map", encodings: { x: "dept" } } },
    };
    const [parsed] = parseDataGrounding({ data_citations: [citation] }).dataCitations;
    expect(parsed?.result).toEqual(RESULT);
    expect(parsed?.chart).toBeNull();
    const kept = parseDataGrounding({ data_citations: [{ ...citation, chart: CHART }] });
    expect(kept.dataCitations[0]?.chart).toEqual(CHART);
  });
});
