import { Table2 } from "lucide-react";

import type { Citation } from "@/lib/stream";

import { CitedResult } from "./CitedResult";
import { displaySafe } from "./displaySafe";
import { citationTitle } from "./Sources";
import { SqlToggle } from "./SqlToggle";

/**
 * The rows behind an answer calculated from an uploaded table (ADR 0018 amendment "uploaded
 * tables"): one card per cited `query_table` result, numbered as its source, with the query, so a
 * user can check the figures. The file's names and cells are user text, shown as React text
 * through `displaySafe`.
 */
export function TableCards({ citations }: Readonly<{ citations: Citation[] }>) {
  const cards = citations.flatMap(({ result, ...citation }, index) =>
    result !== null && result.rows.length > 0 ? [{ citation, result, number: index + 1 }] : [],
  );
  if (cards.length === 0) return null;
  return (
    <ul aria-label="Calculated tables" className="space-y-2">
      {cards.map(({ citation, result, number }) => (
        <li key={number}>
          <section
            aria-label={`Table for source ${String(number)}`}
            className="space-y-1.5 rounded-md border p-3 text-xs"
          >
            <p className="flex items-center gap-1.5">
              <Table2 aria-hidden="true" className="size-3.5 shrink-0" />
              <span className="font-semibold tabular-nums">{number}</span>
              {/* A query's result, not the file's own rows: the model wrote the query. */}
              <span className="shrink-0 text-muted-foreground">Calculated from</span>
              <span className="truncate font-medium">{citationTitle(citation)}</span>
              <span className="truncate text-muted-foreground">
                {displaySafe(citation.table ?? "")}
              </span>
            </p>
            <CitedResult result={result} />
            {citation.sql !== null && <SqlToggle sql={citation.sql} />}
          </section>
        </li>
      ))}
    </ul>
  );
}
