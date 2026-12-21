import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import type { DataResult, FlintChart } from "@/lib/stream";

import { chooseChart, type ChartChoice } from "./chartRule";
import { displaySafe } from "./displaySafe";
import { ResultTable } from "./ResultTable";

type Draw = (element: HTMLElement) => Promise<() => void>;

/**
 * A cited result as a chart, with a switch to the table it is drawn from. The model's Flint chart
 * is drawn first (ADR 0019); if there is none, or it cannot be drawn, the rule chart (ADR 0018
 * decisions 3 and 5); if neither, the table. Each renderer is loaded only when it draws.
 */
export function ResultView({
  result,
  chart = null,
}: Readonly<{ result: DataResult; chart?: FlintChart | null }>) {
  const choice = useMemo(() => chooseChart(result), [result]);
  const [view, setView] = useState<"chart" | "table">("chart");
  const [flintFailed, setFlintFailed] = useState(false);
  const [ruleFailed, setRuleFailed] = useState(false);
  const failFlint = useCallback(() => {
    setFlintFailed(true);
  }, []);
  const failRule = useCallback(() => {
    setRuleFailed(true);
  }, []);
  const drawFlint = useCallback<Draw>(
    async (element) => {
      if (chart === null) throw new Error("no chart");
      const { drawFlintChart } = await import("./flintChart");
      return drawFlintChart(element, chart, result);
    },
    [chart, result],
  );
  const drawRule = useCallback<Draw>(
    async (element) => {
      if (choice === null) throw new Error("no chart");
      const { drawChart } = await import("./vegaChart");
      return drawChart(element, choice, result, chartLabel(choice, result.rows.length));
    },
    [choice, result],
  );
  if (chart === null && choice === null) return null;
  const use =
    chart !== null && !flintFailed ? "flint" : choice !== null && !ruleFailed ? "rule" : null;
  const label =
    use === "flint" && chart !== null
      ? flintLabel(chart, result.rows.length)
      : choice !== null
        ? chartLabel(choice, result.rows.length)
        : "Rows of this result";
  const showChart = view === "chart" && use !== null;
  return (
    <div className="space-y-1.5">
      <div role="group" aria-label="Show the result as" className="flex gap-1">
        {(["chart", "table"] as const).map((option) => (
          <button
            key={option}
            type="button"
            aria-pressed={view === option}
            className="cursor-pointer rounded-sm border px-2 py-0.5 outline-none hover:bg-muted focus-visible:ring-[3px] focus-visible:ring-ring/50 aria-pressed:bg-muted aria-pressed:font-medium"
            onClick={() => {
              setView(option);
            }}
          >
            {option === "chart" ? "Chart" : "Table"}
          </button>
        ))}
      </div>
      {use === null && view === "chart" && (
        <p className="text-muted-foreground">The chart could not be drawn; here are the rows.</p>
      )}
      {showChart ? (
        <Chart
          key={use}
          draw={use === "flint" ? drawFlint : drawRule}
          label={label}
          onFail={use === "flint" ? failFlint : failRule}
        />
      ) : (
        <ResultTable result={result} label={label} />
      )}
      {showChart && result.truncated && (
        <p className="text-muted-foreground">
          First {result.rows.length} rows: the result was cut to fit.
        </p>
      )}
    </div>
  );
}

/** The model's chart named by its type and title, both shown safe. */
function flintLabel(chart: FlintChart, rows: number): string {
  const { chartType, title } = chart.chart_spec;
  const named = title ? `${chartType}: ${displaySafe(title)}` : chartType;
  return `${named}, ${String(rows)} rows`;
}

function chartLabel(choice: ChartChoice, rows: number): string {
  const ys = (choice.kind === "line" ? choice.y : [choice.y]).map(displaySafe).join(", ");
  const kind = choice.kind === "line" ? "Line chart" : "Bar chart";
  return `${kind} of ${ys} by ${displaySafe(choice.x)}, ${String(rows)} rows`;
}

function Chart({
  draw,
  label,
  onFail,
}: Readonly<{ draw: Draw; label: string; onFail: () => void }>) {
  const element = useRef<HTMLDivElement>(null);
  const [drawn, setDrawn] = useState(false);
  useEffect(() => {
    let live = true;
    let remove: (() => void) | undefined;
    const target = element.current;
    if (target === null) return undefined;
    draw(target)
      .then((done) => {
        if (live) {
          remove = done;
          setDrawn(true);
        } else {
          done();
        }
      })
      .catch(() => {
        if (live) onFail();
      });
    return () => {
      live = false;
      remove?.();
    };
  }, [draw, onFail]);
  return (
    <div>
      {!drawn && <p className="text-muted-foreground">Drawing the chart…</p>}
      {/* The renderer sets its container's own role and label, so the name goes on a wrapper and
          the drawing is hidden from assistive technology; the table is its text alternative. */}
      <div role="img" aria-label={label}>
        <div ref={element} aria-hidden="true" className="w-full" />
      </div>
    </div>
  );
}
