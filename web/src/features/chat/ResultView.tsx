import { useEffect, useMemo, useRef, useState } from "react";

import type { DataResult } from "@/lib/stream";

import { chooseChart, type ChartChoice } from "./chartRule";
import { displaySafe } from "./displaySafe";
import { ResultTable } from "./ResultTable";

/**
 * A cited result the rules can chart (ADR 0018 decisions 3 and 5): the chart, with a switch to
 * the table it is drawn from. Vega is loaded only here, the first time a chart is drawn. If it
 * cannot be drawn, the table is shown instead.
 */
export function ResultView({ result }: Readonly<{ result: DataResult }>) {
  const choice = useMemo(() => chooseChart(result), [result]);
  const [view, setView] = useState<"chart" | "table">("chart");
  const [failed, setFailed] = useState(false);
  if (choice === null) return null;
  const label = chartLabel(choice, result.rows.length);
  const showChart = view === "chart" && !failed;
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
      {failed && view === "chart" && (
        <p className="text-muted-foreground">The chart could not be drawn; here are the rows.</p>
      )}
      {showChart ? (
        <Chart
          choice={choice}
          result={result}
          label={label}
          onFail={() => {
            setFailed(true);
          }}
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

function chartLabel(choice: ChartChoice, rows: number): string {
  const ys = (choice.kind === "line" ? choice.y : [choice.y]).map(displaySafe).join(", ");
  const kind = choice.kind === "line" ? "Line chart" : "Bar chart";
  return `${kind} of ${ys} by ${displaySafe(choice.x)}, ${String(rows)} rows`;
}

function Chart({
  choice,
  result,
  label,
  onFail,
}: Readonly<{ choice: ChartChoice; result: DataResult; label: string; onFail: () => void }>) {
  const element = useRef<HTMLDivElement>(null);
  const [drawn, setDrawn] = useState(false);
  useEffect(() => {
    let live = true;
    let remove: (() => void) | undefined;
    import("./vegaChart")
      .then(({ drawChart }) => {
        if (!live || element.current === null) return undefined;
        return drawChart(element.current, choice, result, label);
      })
      .then((done) => {
        if (done === undefined) return;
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
  }, [choice, result, label, onFail]);
  return (
    <div>
      {!drawn && <p className="text-muted-foreground">Drawing the chart…</p>}
      {/* Vega sets its container's own role and label, so the name goes on a wrapper and the
          drawing is hidden from assistive technology; the table is its text alternative. */}
      <div role="img" aria-label={label}>
        <div ref={element} aria-hidden="true" className="w-full" />
      </div>
    </div>
  );
}
