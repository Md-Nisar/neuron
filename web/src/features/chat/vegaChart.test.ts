import { parse, View } from "vega";
import { expressionInterpreter } from "vega-interpreter";
import { compile } from "vega-lite";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { DataResult } from "@/lib/stream";

import { chartSpec } from "./vegaChart";

describe("the Vega-Lite spec for a cited result (ADR 0018 decision 4)", () => {
  it("puts cells only in data values, under fixed field names", () => {
    const hostile = "datum['x'] + <b>\u202E";
    const result: DataResult = {
      columns: [
        { name: "a.b[0]", type: "date", masked: false },
        { name: hostile, type: "number", masked: false },
        { name: "y", type: "number", masked: false },
      ],
      rows: [
        ["2025-01-01", 1, 2],
        ["2025-02-01", 3, 4],
      ],
      truncated: false,
    };
    const spec = chartSpec({ kind: "line", x: "a.b[0]", y: [hostile, "y"] }, result, "label");
    const text = JSON.stringify(spec);
    // Field references are only the fixed names; column names appear as titles and values.
    const fields = [...text.matchAll(/"field":"([^"]*)"/g)].map((match) => match[1]);
    expect(new Set(fields)).toEqual(new Set(["x", "y", "series"]));
    for (const key of ["signal", "expr", "url", "href", "image", "transform", "calculate"]) {
      expect(text).not.toContain(`"${key}"`);
    }
    expect(spec.data).toEqual({
      values: [
        { x: "2025-01-01", y: 1, series: "datum['x'] + <b>[U+202E]" },
        { x: "2025-01-01", y: 2, series: "y" },
        { x: "2025-02-01", y: 3, series: "datum['x'] + <b>[U+202E]" },
        { x: "2025-02-01", y: 4, series: "y" },
      ],
    });
    expect(spec.description).toBe("label");
  });

  it("keeps the result's order for bars", () => {
    const result: DataResult = {
      columns: [
        { name: "dept", type: "string", masked: false },
        { name: "n", type: "number", masked: false },
      ],
      rows: [
        ["Sales", 1],
        ["Engineering", 9],
      ],
      truncated: false,
    };
    const spec = chartSpec({ kind: "bar", x: "dept", y: "n" }, result, "label");
    expect(JSON.stringify(spec)).toContain('"sort":null');
    expect(spec.data).toEqual({
      values: [
        { x: "Sales", y: 1, series: "n" },
        { x: "Engineering", y: 9, series: "n" },
      ],
    });
  });

  it("shows a bar's category as safe text", () => {
    const result: DataResult = {
      columns: [
        { name: "file", type: "string", masked: false },
        { name: "n", type: "number", masked: false },
      ],
      rows: [["\u202Etxt.exe", 1]],
      truncated: false,
    };
    const spec = chartSpec({ kind: "bar", x: "file", y: "n" }, result, "label");
    expect(spec.data).toEqual({ values: [{ x: "[U+202E]txt.exe", y: 1, series: "n" }] });
  });
});

interface SceneNode {
  items?: SceneNode[];
  tooltip?: { day: string };
}

/** The day each drawn point's tooltip names. */
function tooltips(node: SceneNode): string[] {
  const own = node.tooltip ? [node.tooltip.day] : [];
  return [...own, ...(node.items ?? []).flatMap(tooltips)];
}

describe("a line's dates, evaluated as the app does", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it.each(["America/New_York", "UTC", "Asia/Kolkata"])(
    "labels each day as itself in %s",
    async (zone) => {
      vi.stubEnv("TZ", zone);
      const result: DataResult = {
        columns: [
          { name: "day", type: "date", masked: false },
          { name: "n", type: "number", masked: false },
        ],
        rows: [
          ["2026-01-01", 1],
          ["2026-02-01", 2],
          ["2026-03-01", 3],
        ],
        truncated: false,
      };
      const { spec } = compile(chartSpec({ kind: "line", x: "day", y: ["n"] }, result, "label"));
      const view = new View(parse(spec, undefined, { ast: true }), {
        expr: expressionInterpreter,
        renderer: "none",
      });
      await view.width(500).runAsync();
      const svg = await view.toSVG();
      for (const label of ["2026", "February", "March"]) expect(svg).toContain(`>${label}<`);
      const days = tooltips((view.scenegraph() as unknown as { root: SceneNode }).root);
      view.finalize();
      expect(new Set(days)).toEqual(new Set(["Jan 01, 2026", "Feb 01, 2026", "Mar 01, 2026"]));
    },
  );
});
