import { Gauge } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { Card, CardContent, CardDescription, CardHeader } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import type { DataDeps } from "@/features/data/api";
import { formatSize } from "@/features/knowledge/format";

import { getUsage, type Usage, type UsageOfLimit } from "./api";
import { LoadError } from "./LoadError";
import { workspaceErrorText } from "./messages";

const number = (value: number): string => value.toLocaleString();

/** What the token total covers: "60 minutes". */
const windowText = (seconds: number): string => `${number(Math.ceil(seconds / 60))} minutes`;

/** The company's totals beside its limits, for its owners and admins. */
export function UsageSection({ deps }: Readonly<{ deps: DataDeps }>) {
  const [usage, setUsage] = useState<Usage | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [tries, setTries] = useState(0);
  const heading = useRef<HTMLHeadingElement>(null);

  useEffect(() => {
    let stale = false;
    getUsage(deps).then(
      (found) => {
        if (!stale) setUsage(found);
      },
      (failure: unknown) => {
        if (!stale) setError(workspaceErrorText(failure));
      },
    );
    return () => {
      stale = true;
    };
  }, [deps, tries]);

  const rows: [string, UsageOfLimit | null, (value: number) => string][] =
    usage === null
      ? []
      : [
          [`Tokens in the last ${windowText(usage.windowSeconds)}`, usage.tokens, number],
          ["Answers being written now", usage.runs, number],
          ["Documents", usage.documents, number],
          ["Document storage", usage.bytes, formatSize],
        ];

  return (
    <Card asSection aria-labelledby="usage-heading" className="gap-4">
      <CardHeader>
        <h2
          id="usage-heading"
          ref={heading}
          tabIndex={-1}
          className="flex items-center gap-2 font-semibold outline-none"
        >
          <Gauge aria-hidden="true" className="size-4 text-muted-foreground" />
          Usage
        </h2>
        <CardDescription>
          Totals for the whole company when this tab was opened, not broken down by person.
        </CardDescription>
      </CardHeader>
      <CardContent>
        {error !== null && (
          <LoadError
            text={error}
            onRetry={() => {
              heading.current?.focus(); // the button is about to go
              setError(null);
              setTries((n) => n + 1);
            }}
          />
        )}
        {usage === null && error === null && (
          <div>
            <p className="sr-only">Loading…</p>
            <Skeleton className="h-14 w-full" />
          </div>
        )}
        <ul aria-label="Company totals" className="space-y-3 empty:hidden">
          {rows.map(
            ([label, item, text]) =>
              item !== null && (
                <li key={label} className="text-sm">
                  <p className="flex flex-wrap justify-between gap-x-4">
                    <span>{label}: </span>
                    <span className="text-muted-foreground tabular-nums">
                      {text(item.used)} of {text(item.limit)}
                    </span>
                  </p>
                  <div
                    aria-hidden="true"
                    className="mt-1 h-1.5 overflow-hidden rounded-full bg-muted"
                  >
                    <div
                      className="h-full rounded-full bg-primary"
                      style={{ width: `${String(Math.min(100, (100 * item.used) / item.limit))}%` }}
                    />
                  </div>
                </li>
              ),
          )}
        </ul>
      </CardContent>
    </Card>
  );
}
