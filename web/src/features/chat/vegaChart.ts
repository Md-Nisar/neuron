import { parse, View } from "vega";
import { expressionInterpreter } from "vega-interpreter";
import { compile, type TopLevelSpec } from "vega-lite";
import type { DateTime } from "vega-lite/types_unstable/datetime.js";

import type { DataResult } from "@/lib/stream";

import type { ChartChoice } from "./chartRule";
import { displaySafe } from "./displaySafe";

interface TooltipField {
  field: "x" | "y" | "series";
  title: string;
  type: "temporal" | "nominal" | "quantitative";
  timeUnit?: "utcyearmonthdate";
}

/**
 * The chart for a cited result (ADR 0018 decision 4), loaded only when one is drawn.
 *
 * The spec is built here from the rule's choice, never from the model or the data: cells go in
 * only as `data.values`, under fixed field names (`x`, `y`, `series`), so a column named
 * `a.b` or `datum['x']` is a title, never a field path. Titles and labels are database text,
 * drawn by Vega as SVG text and `title` attributes, never as HTML.
 *
 * The content security policy allows no `eval`: the spec is parsed to an AST and evaluated by
 * `vega-interpreter`. `vega-embed` and `vega-tooltip` are not used, since they inject styles;
 * Vega's own tooltip handler sets a `title` attribute.
 */
export function chartSpec(choice: ChartChoice, result: DataResult, label: string): TopLevelSpec {
  const index = (name: string) => result.columns.findIndex((column) => column.name === name);
  const x = index(choice.x);
  const ys = (choice.kind === "line" ? choice.y : [choice.y]).map((name) => ({
    name: displaySafe(name),
    at: index(name),
  }));
  const values = result.rows.flatMap((row) =>
    ys.map((y) => ({ x: category(choice, row[x]), y: row[y.at], series: y.name })),
  );
  const xTitle = displaySafe(choice.x);
  // A day has no time zone and is parsed as UTC: shown in local time it could be the day before.
  const days = choice.kind === "line" && result.columns[x]?.type === "date";
  const yTitle = ys.length === 1 ? (ys[0]?.name ?? "") : "";
  const series: TooltipField[] =
    ys.length > 1 ? [{ field: "series", title: "Series", type: "nominal" }] : [];
  const tooltip: TooltipField[] = [
    {
      field: "x",
      title: xTitle,
      type: choice.kind === "line" ? "temporal" : "nominal",
      ...(days ? { timeUnit: "utcyearmonthdate" } : {}),
    },
    ...series,
    { field: "y", title: yTitle || "Value", type: "quantitative" },
  ];
  return {
    description: label,
    width: "container",
    height: 220,
    autosize: { type: "fit-x", contains: "padding" },
    background: "transparent",
    data: { values },
    mark:
      choice.kind === "line"
        ? { type: "line", point: true, tooltip: true }
        : { type: "bar", tooltip: true },
    encoding: {
      x:
        choice.kind === "line"
          ? {
              field: "x",
              type: "temporal",
              title: xTitle,
              axis: timeAxis(result.rows, x),
              ...(days ? { scale: { type: "utc" } } : {}),
            }
          : { field: "x", type: "nominal", sort: null, title: xTitle, axis: { labelLimit: 120 } },
      y: { field: "y", type: "quantitative", title: yTitle },
      ...(ys.length > 1 ? { color: { field: "series", type: "nominal", title: null } } : {}),
      tooltip,
    },
    config: {
      // The chart's container names it (role img), and the table is its text alternative.
      aria: false,
      font: "inherit",
      view: { stroke: null },
      axis: {
        labelColor: "currentColor",
        titleColor: "currentColor",
        domainColor: "currentColor",
        tickColor: "currentColor",
        gridOpacity: 0.15,
      },
      legend: { labelColor: "currentColor" },
    },
  };
}

/** Draw the chart into `element`; the returned function removes it. */
export async function drawChart(
  element: HTMLElement,
  choice: ChartChoice,
  result: DataResult,
  label: string,
): Promise<() => void> {
  const { spec } = compile(chartSpec(choice, result, label));
  const view = new View(parse(spec, undefined, { ast: true }), {
    expr: expressionInterpreter,
    renderer: "svg",
    container: element,
    hover: true,
  });
  await view.runAsync();
  return () => {
    view.finalize();
  };
}

/** A bar's category is database text, made safe to show; a line's x is a date, left to parse. */
function category(choice: ChartChoice, value: DataResult["rows"][number][number] | undefined) {
  return choice.kind === "bar" && typeof value === "string" ? displaySafe(value) : value;
}

const MAX_TIME_TICKS = 12;

/**
 * Ticks at the data's own dates when there are few, not at Vega's nice intervals between. Given
 * as UTC parts: Vega-Lite writes a plain number as `datetime(ms)`, which `vega-interpreter` reads
 * as a year, so the axis would have no labels.
 */
function timeAxis(
  rows: DataResult["rows"],
  x: number,
): { values?: DateTime[]; tickCount?: number } {
  const times = [...new Set(rows.map((row) => Date.parse(String(row[x]))))].filter(Number.isFinite);
  return times.length <= MAX_TIME_TICKS
    ? { values: times.map(utcParts) }
    : { tickCount: MAX_TIME_TICKS };
}

function utcParts(time: number): DateTime {
  const at = new Date(time);
  return {
    utc: true,
    year: at.getUTCFullYear(),
    month: at.getUTCMonth() + 1,
    date: at.getUTCDate(),
    hours: at.getUTCHours(),
    minutes: at.getUTCMinutes(),
    seconds: at.getUTCSeconds(),
    milliseconds: at.getUTCMilliseconds(),
  };
}
