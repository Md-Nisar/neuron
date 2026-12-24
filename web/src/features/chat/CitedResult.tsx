import { useState } from "react";

import type { DataResult, FlintChart } from "@/lib/stream";

import { chooseChart } from "./chartRule";
import { ResultTable } from "./ResultTable";
import { ResultView } from "./ResultView";
import { Toggle } from "./Toggle";

/** A cited result: a chart with its table when one fits, else its rows behind a toggle. */
export function CitedResult({
  result,
  chart = null,
}: Readonly<{ result: DataResult; chart?: FlintChart | null }>) {
  const [open, setOpen] = useState(false);
  if (chart !== null || chooseChart(result) !== null) {
    return <ResultView result={result} chart={chart} />;
  }
  if (result.rows.length === 0) return null;
  return (
    <>
      <Toggle
        open={open}
        label="Rows"
        onToggle={() => {
          setOpen(!open);
        }}
      />
      {open && <ResultTable result={result} label="Rows of this result" />}
    </>
  );
}
