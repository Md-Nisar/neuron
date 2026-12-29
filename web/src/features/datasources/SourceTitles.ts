import { createContext, use, useEffect, useState } from "react";

import type { DataDeps } from "@/features/data/api";

import { listSources } from "./api";
import { isOwnSource } from "./messages";

/** The name of one of the workspace's own databases, or null when it has none with that ID. */
export type LoadTitle = (sourceId: string) => Promise<string | null>;

export const SourceTitles = createContext<LoadTitle | null>(null);

/** An answer names its source only by ID. The list is read when one needs a name, and once more
 * for each ID it lacks: that database may have been connected since. */
export function titleLoader(deps: DataDeps): LoadTitle {
  let listed: Promise<Map<string, string>> | null = null;
  const missing = new Set<string>();
  const read = () =>
    (listed = listSources(deps).then(
      (sources) => new Map(sources.map((one) => [one.source_id, one.title])),
      (error: unknown) => {
        listed = null; // the next answer asks again
        throw error;
      },
    ));
  return async (sourceId) => {
    const first = listed === null;
    let titles = await (listed ?? read());
    if (!titles.has(sourceId) && !missing.has(sourceId)) {
      missing.add(sourceId);
      if (!first) titles = await read();
    }
    return titles.get(sourceId) ?? null;
  };
}

/** The name of a workspace's own source; null for an operator's, or until it is known. */
export function useSourceTitle(sourceId: string): string | null {
  const load = use(SourceTitles);
  const [title, setTitle] = useState<string | null>(null);
  useEffect(() => {
    if (load === null || !isOwnSource(sourceId)) return;
    let stale = false;
    load(sourceId).then(
      (found) => {
        if (!stale) setTitle(found ?? "A database that is no longer connected");
      },
      () => undefined, // the answer stands without the name
    );
    return () => {
      stale = true;
    };
  }, [load, sourceId]);
  return title;
}
