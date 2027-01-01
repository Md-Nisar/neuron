import { Database, ShieldCheck, TriangleAlert } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { isOwnSource, SEEN_BY_COMPANY } from "@/features/datasources/messages";
import { useSourceTitle } from "@/features/datasources/SourceTitles";
import type { DataCitation } from "@/lib/stream";

import { CitedResult } from "./CitedResult";
import { displaySafe } from "./displaySafe";
import { SqlToggle } from "./SqlToggle";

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
  // Without data citations, the numbers were checked against a cited spreadsheet.
  const flagged = numbersUnmatched !== null && numbersUnmatched > 0;
  if (citations.length === 0 && !flagged) return null;
  return (
    <div className="space-y-2">
      {citations.length > 0 && (
        <ul aria-label="Data used" className="space-y-2">
          {citations.map((citation, index) => (
            // The server keeps each id once; the position keeps keys unique regardless.
            <li key={`${String(index)}:${citation.query_id}`}>
              <DataCard citation={citation} position={index + 1} count={citations.length} />
            </li>
          ))}
        </ul>
      )}
      {citations.some((citation) => isOwnSource(citation.source_id)) && (
        <p className="text-xs text-muted-foreground">{SEEN_BY_COMPANY}</p>
      )}
      {flagged && (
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
  const source = useSourceTitle(citation.source_id);
  const certified = citation.trust === "certified";
  const names = citation.terms.map((term) => displaySafe(term.name));
  const rows = `${String(citation.row_count)} ${citation.row_count === 1 ? "row" : "rows"}`;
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
        {source !== null && (
          <>
            <dt>Database</dt>
            <dd className="[overflow-wrap:anywhere]">{displaySafe(source)}</dd>
          </>
        )}
        <dt>Tables</dt>
        <dd className="break-all">{citation.tables.map(displaySafe).join(", ") || "none"}</dd>
        {/* A workspace's own source has one login for everyone: nothing to tell. */}
        {!isOwnSource(citation.source_id) && (
          <>
            <dt>Ran as</dt>
            <dd className="break-all">{displaySafe(citation.executed_as)}</dd>
          </>
        )}
        <dt>Result</dt>
        <dd>{citation.truncated ? `${rows}, truncated` : rows}</dd>
      </dl>
      {citation.row_limited && (
        <p className="flex items-start gap-1.5">
          <TriangleAlert aria-hidden="true" className="mt-0.5 size-3.5 shrink-0" />
          Covers only the records you can see. A total here may not be the full figure.
        </p>
      )}
      {citation.undated && (
        <p className="flex items-start gap-1.5">
          <TriangleAlert aria-hidden="true" className="mt-0.5 size-3.5 shrink-0" />
          These records have no date, so they are not limited to the period you asked for.
        </p>
      )}
      {citation.result && <CitedResult result={citation.result} chart={citation.chart} />}
      <SqlToggle sql={citation.sql} />
    </section>
  );
}
