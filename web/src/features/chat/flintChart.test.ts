import { describe, expect, it } from "vitest";

import type { DataResult, FlintChart } from "@/lib/stream";

import { flintInput } from "./flintChart";

// A column named like a field path, a masked column, and hostile database text.
const RESULT: DataResult = {
  columns: [
    { name: "x'] + alert(1) + datum['", type: "string", masked: false },
    { name: "salary", type: "number", masked: true },
    { name: "headcount", type: "number", masked: false },
  ],
  rows: [
    ["\u202Etxt.exe", null, 4],
    ["<b>Sales</b>", null, 7],
  ],
  truncated: false,
};

const CHART: FlintChart = {
  chart_spec: {
    chartType: "Bar Chart",
    title: "Staff",
    encodings: {
      x: { field: "x'] + alert(1) + datum['", sortBy: "headcount" },
      y: { field: "headcount", aggregate: "sum", sortBy: "x" },
    },
  },
  field_display_names: { headcount: "Head count" },
  semantic_types: { "x'] + alert(1) + datum['": "Category" },
};

describe("Flint's input for the model's chart (ADR 0019 decision 5)", () => {
  const input = flintInput(CHART, RESULT);

  it("draws the citation's rows under fixed field names, without masked columns", () => {
    expect(input.data).toEqual({
      values: [
        { f0: "[U+202E]txt.exe", f2: 4 },
        { f0: "<b>Sales</b>", f2: 7 },
      ],
    });
    expect(input.chart_spec.encodings).toEqual({
      x: { field: "f0", sortBy: "f2" },
      y: { field: "f2", aggregate: "sum", sortBy: "x" },
    });
    expect(input.semantic_types).toEqual({ f0: "Category" });
  });

  it("names every column by its own name unless the model named it", () => {
    expect(input.field_display_names).toEqual({ f0: "x'] + alert(1) + datum['", f2: "Head count" });
    expect(JSON.stringify(input)).not.toContain("salary");
  });

  it("keeps the chart's own choices", () => {
    expect(input.chart_spec.chartType).toBe("Bar Chart");
    expect(input.chart_spec.title).toBe("Staff");
  });
});
