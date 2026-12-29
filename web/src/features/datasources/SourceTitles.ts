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
  type Titles = Promise<Map<string, string>>;
  let latest: Titles | null = null;
  const readFor = new Map<string, Titles>();
  const read = (): Titles => {
    const asked = listSources(deps).then(
      (sources) => new Map(sources.map((one) => [one.source_id, one.title])),
    );
    latest = asked;
    asked.catch(() => {
      if (latest === asked) latest = null; // the next answer asks again
    });
    return asked;
  };
  return async (sourceId) => {
    const before = latest;
    const title = (await (before ?? read())).get(sourceId);
    if (title !== undefined || before === null) return title ?? null;
    let again = readFor.get(sourceId);
    if (again === undefined) {
      again = read();
      readFor.set(sourceId, again);
      again.catch(() => readFor.delete(sourceId));
    }
    return (await again).get(sourceId) ?? null;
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
