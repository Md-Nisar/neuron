import { describe, expect, it } from "vitest";

import type { DataColumn, DataResult } from "@/lib/stream";

import { chooseChart } from "./chartRule";

const column = (name: string, type: DataColumn["type"], masked = false): DataColumn => ({
  name,
  type,
  masked,
});

function result(columns: DataColumn[], rowCount = 3): DataResult {
  return {
    columns,
    rows: Array.from({ length: rowCount }, (_, i) => columns.map(() => i)),
    truncated: false,
  };
}

describe("which chart a cited result gets (ADR 0018 decision 3)", () => {
  it("draws a line for one time column and up to four numbers", () => {
    expect(chooseChart(result([column("month", "date"), column("hires", "number")]))).toEqual({
      kind: "line",
      x: "month",
      y: ["hires"],
    });
    const four = ["a", "b", "c", "d"].map((n) => column(n, "number"));
    expect(chooseChart(result([column("at", "timestamp"), ...four]))).toEqual({
      kind: "line",
      x: "at",
      y: ["a", "b", "c", "d"],
    });
  });

  it("draws a bar for one text column and one number", () => {
    expect(chooseChart(result([column("dept", "string"), column("n", "number")]))).toEqual({
      kind: "bar",
      x: "dept",
      y: "n",
    });
  });

  it.each([
    ["a single row", result([column("dept", "string"), column("n", "number")], 1)],
    ["no rows", result([column("month", "date"), column("n", "number")], 0)],
    [
      "five numbers over time",
      result([
        column("m", "date"),
        ...[1, 2, 3, 4, 5].map((i) => column(`n${String(i)}`, "number")),
      ]),
    ],
    ["two time columns", result([column("a", "date"), column("b", "date"), column("n", "number")])],
    [
      "time with an extra text column",
      result([column("m", "date"), column("d", "string"), column("n", "number")]),
    ],
    [
      "text with two numbers",
      result([column("d", "string"), column("a", "number"), column("b", "number")]),
    ],
    ["two text columns", result([column("a", "string"), column("b", "string")])],
    ["only a number", result([column("n", "number")])],
    ["a masked column", result([column("dept", "string"), column("n", "number", true)])],
    ["a repeated column name", result([column("n", "string"), column("n", "number")])],
    ["booleans", result([column("ok", "boolean"), column("n", "number")])],
  ])("shows the table only for %s", (_case, shape) => {
    expect(chooseChart(shape)).toBeNull();
  });
});
