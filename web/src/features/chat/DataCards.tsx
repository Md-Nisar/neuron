import { ChevronRight, Database, ShieldCheck, TriangleAlert } from "lucide-react";
import { useState } from "react";

import { Badge } from "@/components/ui/badge";
import type { DataCitation } from "@/lib/stream";

import { displaySafe } from "./displaySafe";
import { ResultTable } from "./ResultTable";
import { ResultView } from "./ResultView";
import { chooseChart } from "./chartRule";

/**
 * How each number of an answer was made (DG-02.05): one card per data citation the server
 * kept, built from the validated citation fields, outside the Markdown renderer. Every field is
 * rendered as React text, never as HTML: SQL and term names can hold text from a question.
 * Every string shown goes through `displaySafe`; ids are not shown (a new one would need it).
 */
export function DataCards({
  citations,
  numbersUnmatched,
}: Readonly<{ citations: DataCitation[]; numbersUnmatched: number | null }>) {
  if (citations.length === 0) return null;
  return (
    <div className="space-y-2">
      <ul aria-label="Data used" className="space-y-2">
        {citations.map((citation, index) => (
          // The server keeps each id once; the position keeps keys unique regardless.
          <li key={`${String(index)}:${citation.query_id}`}>
            <DataCard citation={citation} position={index + 1} count={citations.length} />
          </li>
        ))}
      </ul>
      {numbersUnmatched !== null && numbersUnmatched > 0 && (
        <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
          <TriangleAlert aria-hidden="true" className="size-3.5" />
          {numbersUnmatched === 1
            ? "1 number in this answer is not in the data it cites."
            : `${String(numbersUnmatched)} numbers in this answer are not in the data they cite.`}
        </p>
      )}
    </div>
  );
}

function DataCard({
  citation,
  position,
  count,
}: Readonly<{ citation: DataCitation; position: number; count: number }>) {
  const [open, setOpen] = useState(false);
  const [rowsOpen, setRowsOpen] = useState(false);
  const certified = citation.trust === "certified";
  const names = citation.terms.map((term) => displaySafe(term.name));
  const rows = `${String(citation.row_count)} ${citation.row_count === 1 ? "row" : "rows"}`;
  const charted =
    citation.result !== null && (citation.chart !== null || chooseChart(citation.result) !== null);
  // Cards of one trust level would share a name; their position tells them apart.
  const name = certified ? "Certified data" : "Exploratory data";
  const label = count > 1 ? `${name}, ${String(position)} of ${String(count)}` : name;
  return (
    <section aria-label={label} className="space-y-1.5 rounded-md border p-3 text-xs">
      <div className="flex flex-wrap items-center gap-1.5">
        <Badge variant={certified ? "default" : "outline"} className="font-normal">
          {certified ? <ShieldCheck aria-hidden="true" /> : <Database aria-hidden="true" />}
          {certified ? "Certified" : "Exploratory"}
        </Badge>
        {names.length > 0 && <span className="font-medium">{names.join(", ")}</span>}
      </div>
      <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 text-muted-foreground">
        <dt>Tables</dt>
        <dd className="break-all">{citation.tables.map(displaySafe).join(", ") || "none"}</dd>
        <dt>Ran as</dt>
        <dd className="break-all">{displaySafe(citation.executed_as)}</dd>
        <dt>Result</dt>
        <dd>{citation.truncated ? `${rows}, truncated` : rows}</dd>
      </dl>
      {citation.result && charted && <ResultView result={citation.result} chart={citation.chart} />}
      {citation.result && citation.result.rows.length > 0 && !charted && (
        <>
          <Toggle
            open={rowsOpen}
            label="Rows"
            onToggle={() => {
              setRowsOpen(!rowsOpen);
            }}
          />
          {rowsOpen && <ResultTable result={citation.result} label="Rows of this result" />}
        </>
      )}
      <Toggle
        open={open}
        label="SQL"
        onToggle={() => {
          setOpen(!open);
        }}
      />
      {open && (
        <pre className="overflow-x-auto rounded-sm bg-muted p-2 font-mono whitespace-pre-wrap">
          <code>{displaySafe(citation.sql)}</code>
        </pre>
      )}
    </section>
  );
}

function Toggle({
  open,
  label,
  onToggle,
}: Readonly<{ open: boolean; label: string; onToggle: () => void }>) {
  return (
    <button
      type="button"
      aria-expanded={open}
      className="flex cursor-pointer items-center gap-1 rounded-sm text-muted-foreground outline-none hover:text-foreground focus-visible:ring-[3px] focus-visible:ring-ring/50"
      onClick={onToggle}
    >
      <ChevronRight aria-hidden="true" className={open ? "size-3.5 rotate-90" : "size-3.5"} />
      {label}
    </button>
  );
}
