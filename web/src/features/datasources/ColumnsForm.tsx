import { useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { displaySafe } from "@/features/chat/displaySafe";
import type { DataDeps } from "@/features/data/api";
import { SELECT } from "@/features/knowledge/BaseDialogs";
import { LoadError } from "@/features/workspaces/LoadError";
import { ApiError } from "@/lib/request";

import {
  listTables,
  saveTables,
  switchSource,
  type Chosen,
  type ChosenColumn,
  type ListedColumn,
  type Show,
  type SourceTables,
} from "./api";
import { dataSourceErrorText } from "./messages";
import { useFocusOnMount } from "./useFocusOnMount";

/** What `columns` start as. With a saved choice, one that is new or has another type is hidden. */
function startOf(columns: Record<string, ListedColumn>, saved?: Chosen[string]): Chosen[string] {
  return Object.fromEntries(
    Object.entries(columns).map(([name, { type, text }]): [string, ChosenColumn] => {
      if (saved === undefined) return [name, { type, show: text ? "hidden" : "shown" }];
      const before = Object.hasOwn(saved, name) ? saved[name] : undefined;
      return [name, { type, show: before?.type === type ? before.show : "hidden" }];
    }),
  );
}

const hasLists = (chosen: Chosen): boolean =>
  Object.values(chosen).some((columns) =>
    Object.values(columns).some(({ show }) => show === "listed"),
  );

/** Shown, but with no value list. */
const withoutLists = (chosen: Chosen): Chosen =>
  Object.fromEntries(
    Object.entries(chosen).map(([table, columns]) => [
      table,
      Object.fromEntries(
        Object.entries(columns).map(([name, choice]): [string, ChosenColumn] => [
          name,
          choice.show === "listed" ? { ...choice, show: "shown" } : choice,
        ]),
      ),
    ]),
  );

/** Without the hidden columns, which the server hides when they are left out. */
const inUse = (chosen: Chosen): Chosen =>
  Object.fromEntries(
    Object.entries(chosen).map(([table, columns]) => [
      table,
      Object.fromEntries(Object.entries(columns).filter(([, { show }]) => show !== "hidden")),
    ]),
  );

function TableChoice({
  name,
  columns,
  saved,
  chosen,
  lists,
  onChange,
}: Readonly<{
  name: string;
  columns: Record<string, ListedColumn>;
  /** What was chosen before: ticking the table again brings it back. */
  saved: Chosen[string] | undefined;
  chosen: Chosen[string] | undefined;
  /** Whether a column may have a value list. */
  lists: boolean;
  onChange: (next: Chosen[string] | undefined) => void;
}>) {
  return (
    <fieldset className="rounded-lg border p-3">
      <legend className="sr-only">{name}</legend>
      <label className="flex items-center gap-2 text-sm font-medium">
        <input
          type="checkbox"
          className="size-4 accent-primary"
          checked={chosen !== undefined}
          onChange={(event) => {
            onChange(event.target.checked ? startOf(columns, saved) : undefined);
          }}
        />
        <span className="[overflow-wrap:anywhere]">{name}</span>
        <span className="ml-auto shrink-0 text-xs font-normal text-muted-foreground">
          {Object.keys(columns).length} columns
        </span>
      </label>
      {chosen !== undefined && (
        <ul className="mt-3 divide-y border-t">
          {Object.entries(chosen).map(([column, choice]) => (
            <li key={column}>
              <label className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2 text-sm">
                <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">
                  {column}{" "}
                  <span className="text-xs text-muted-foreground">{displaySafe(choice.type)}</span>
                </span>
                <select
                  className={SELECT}
                  value={choice.show}
                  onChange={(event) => {
                    const show = event.target.value as Show;
                    onChange({ ...chosen, [column]: { ...choice, show } });
                  }}
                >
                  <option value="hidden">Hidden</option>
                  <option value="counted">Only counted</option>
                  <option value="shown">Shown</option>
                  {lists && columns[column]?.text && (
                    <option value="listed">Shown, with a value list</option>
                  )}
                </select>
              </label>
            </li>
          ))}
        </ul>
      )}
    </fieldset>
  );
}

/** Steps 3 to 5 of ADR 0024 decision 8: choose tables, review their columns, turn on. */
export function ColumnsForm({
  deps,
  sourceId,
  version: opened,
  saved: savedBefore,
  on,
  onDone,
  onCancel,
}: Readonly<{
  deps: DataDeps;
  sourceId: string;
  /** The settings this form changes. If they change meanwhile, the server refuses it. */
  version: number;
  saved: Chosen;
  on: boolean;
  onDone: () => void;
  onCancel: () => void;
}>) {
  const [listed, setListed] = useState<SourceTables | null>(null);
  const [chosen, setChosen] = useState<Chosen>({});
  const [share, setShare] = useState(hasLists(savedBefore));
  const [version, setVersion] = useState(opened);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [tries, setTries] = useState(0);
  const heading = useFocusOnMount();
  const lists = share && listed?.value_lists === true;
  const saved = lists ? savedBefore : withoutLists(savedBefore);

  useEffect(() => {
    let stale = false;
    listTables(deps, sourceId).then(
      (found) => {
        if (stale) return;
        setListed(found);
        const before = found.value_lists ? savedBefore : withoutLists(savedBefore);
        setChosen(
          Object.fromEntries(
            Object.entries(found.tables)
              .filter(([name]) => Object.hasOwn(before, name))
              .map(([name, columns]) => [name, startOf(columns, before[name])]),
          ),
        );
      },
      (failure: unknown) => {
        if (!stale) setLoadError(dataSourceErrorText(failure));
      },
    );
    return () => {
      stale = true;
    };
    // `savedBefore` is what it was when the form opened.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [deps, sourceId, tries]);

  async function save(turnOn: boolean): Promise<void> {
    setBusy(true);
    setError(null);
    try {
      const next = await saveTables(deps, sourceId, version, inUse(chosen), lists);
      setVersion(next); // so that only turning on is tried again if that fails
      if (turnOn) await switchSource(deps, sourceId, next, true);
      onDone();
    } catch (failure) {
      setError(
        failure instanceof ApiError && failure.code === "validation_error"
          ? "That is more than one database can use. Choose fewer tables or columns."
          : dataSourceErrorText(failure),
      );
      setBusy(false);
    }
  }

  const tables = Object.entries(listed?.tables ?? {});
  return (
    <div className="space-y-4">
      <h3 ref={heading} tabIndex={-1} className="font-semibold outline-none">
        Choose tables and columns
      </h3>
      <p className="text-sm text-muted-foreground">
        {deps.company === undefined
          ? "You and the AI provider"
          : "Everyone in the company, and the AI provider,"}{" "}
        can see a column that is shown. Of one that is only counted, only how many values there are,
        never the values. A hidden one is never used. Text starts hidden. Numbers and dates start
        shown, but they can be personal data too: check them.
      </p>
      {loadError !== null && (
        <LoadError
          text={loadError}
          onRetry={() => {
            heading.current?.focus(); // the button is about to go
            setLoadError(null);
            setTries((n) => n + 1);
          }}
        />
      )}
      {listed === null && loadError === null && (
        <div>
          <p className="sr-only">Loading…</p>
          <Skeleton className="h-40 w-full" />
        </div>
      )}
      {listed !== null && (
        <form
          className="space-y-3"
          onSubmit={(event) => {
            event.preventDefault();
            if (!busy) void save(!on);
          }}
        >
          {tables.length === 0 && (
            <p className="text-sm">
              This login can read no table that can be used. Give it access to some, then open this
              again.
            </p>
          )}
          {listed.value_lists && tables.length > 0 && (
            <label className="flex items-start gap-2 rounded-lg border p-3 text-sm">
              <input
                type="checkbox"
                className="mt-0.5 size-4 shrink-0 accent-primary"
                checked={share}
                aria-describedby="value-lists"
                onChange={(event) => {
                  setShare(event.target.checked);
                  if (!event.target.checked) setChosen(withoutLists);
                }}
              />
              <span>
                <span className="font-medium">
                  I agree to share value lists with the AI provider
                </span>
                <span id="value-lists" className="mt-1 block text-muted-foreground">
                  You can then choose "Shown, with a value list" for a text column. The AI provider
                  gets every value of that column with each question, so Neuron finds what people
                  mean in columns such as product or state. It works for up to 1,000 short values.
                  Don't choose it for names of people or other personal data.
                </span>
              </span>
            </label>
          )}
          {tables.map(([name, columns]) => (
            <TableChoice
              key={name}
              name={name}
              columns={columns}
              saved={Object.hasOwn(saved, name) ? saved[name] : undefined}
              lists={lists}
              chosen={Object.hasOwn(chosen, name) ? chosen[name] : undefined}
              onChange={(next) => {
                setChosen((before) =>
                  next === undefined
                    ? Object.fromEntries(Object.entries(before).filter(([key]) => key !== name))
                    : { ...before, [name]: next },
                );
              }}
            />
          ))}
          {listed.truncated && (
            <p className="text-sm">The database has more tables or columns than are listed here.</p>
          )}
          {listed.unusable.length > 0 && (
            <details className="text-sm">
              <summary className="cursor-pointer">
                {listed.unusable.length} names can't be used
              </summary>
              <p className="mt-1 text-muted-foreground">
                The login may not read them, or their names have capitals, spaces or other signs. A
                view with a plain name makes such a table usable.
              </p>
              <ul className="mt-1 list-disc pl-5 [overflow-wrap:anywhere]">
                {listed.unusable.map((name, index) => (
                  <li key={index}>{displaySafe(name)}</li>
                ))}
              </ul>
            </details>
          )}
          {error !== null && (
            <p role="alert" className="text-sm text-destructive">
              {error}
            </p>
          )}
          <div className="flex flex-wrap gap-2">
            <Button type="submit" disabled={busy || tables.length === 0}>
              {on ? "Save" : "Save and turn on"}
            </Button>
            {!on && (
              <Button
                type="button"
                variant="outline"
                disabled={busy || tables.length === 0}
                onClick={() => void save(false)}
              >
                Save, turn on later
              </Button>
            )}
            <Button type="button" variant="outline" disabled={busy} onClick={onCancel}>
              Cancel
            </Button>
          </div>
        </form>
      )}
      {listed === null && (
        <Button type="button" variant="outline" onClick={onCancel}>
          Cancel
        </Button>
      )}
    </div>
  );
}
