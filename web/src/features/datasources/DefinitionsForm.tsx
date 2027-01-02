import { useState, type SubmitEvent } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import type { DataDeps } from "@/features/data/api";
import { ApiError } from "@/lib/request";

import { saveDefinitions, type DataSource, type Definition } from "./api";
import { dataSourceErrorText } from "./messages";
import { useFocusOnMount } from "./useFocusOnMount";

const MOST = 50; // as the server

interface Row extends Definition {
  key: number;
}

/** Pasted text may hold line breaks, which the server refuses. */
const oneLine = (text: string): string => text.replace(/\s+/g, " ").trim();

/** What the workspace's own words mean, for who manages the database (ADR 0024 decision 17). */
export function DefinitionsForm({
  deps,
  source,
  version,
  onDone,
}: Readonly<{ deps: DataDeps; source: DataSource; version: number; onDone: () => void }>) {
  const [rows, setRows] = useState<Row[]>(() =>
    (source.definitions.length > 0 ? source.definitions : [{ name: "", text: "" }]).map(
      (one, key) => ({ ...one, key }),
    ),
  );
  const [nextKey, setNextKey] = useState(rows.length);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const heading = useFocusOnMount();

  function change(key: number, what: Partial<Definition>): void {
    setRows((before) => before.map((row) => (row.key === key ? { ...row, ...what } : row)));
  }

  async function submit(event: SubmitEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    if (busy) return;
    const definitions = rows
      .map(({ name, text }) => ({ name: oneLine(name), text: oneLine(text) }))
      .filter(({ name, text }) => name !== "" || text !== "");
    if (definitions.some(({ name, text }) => name === "" || text === "")) {
      setError("Give each definition a word and what it means, or remove it.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await saveDefinitions(deps, source.source_id, version, definitions);
      onDone();
    } catch (failure) {
      setError(
        failure instanceof ApiError && failure.code === "validation_error"
          ? "It was not saved. Define each word only once, and type text you copied from elsewhere again: it can hold invisible characters."
          : dataSourceErrorText(failure),
      );
      setBusy(false);
    }
  }

  return (
    <form className="space-y-5" onSubmit={(event) => void submit(event)}>
      <h3 ref={heading} tabIndex={-1} className="font-semibold outline-none">
        Definitions
      </h3>
      <div className="space-y-2 text-sm text-muted-foreground">
        <p>
          Say what your words mean, and Neuron uses that when it answers from this database. Name
          the values and dates to go by. For example, Leaver: anyone whose last working day is in
          the period, whatever the reason.
        </p>
        <ul className="list-disc space-y-1 pl-5">
          <li>
            The AI provider gets all definitions with each question. Don&apos;t write personal data
            in them.
            {deps.company !== undefined && " Everyone in the company can read them."}
          </li>
          <li>
            Definitions of who or what to count work best. Rates, such as an attrition rate, can
            still come out wrong, so check them before you rely on them.
          </li>
        </ul>
      </div>
      {!source.definitions_on && (
        <p className="text-sm font-medium">
          Definitions are turned off for this service, so Neuron does not use them now.
        </p>
      )}
      {rows.map(({ key, name, text }, index) => {
        const which = `definition ${String(index + 1)}`;
        return (
          <fieldset key={key} className="space-y-3 rounded-lg border p-3" disabled={busy}>
            <legend className="sr-only">Definition {index + 1}</legend>
            <div className="space-y-1">
              <label htmlFor={`df-name-${String(key)}`} className="block text-sm font-medium">
                Word or phrase
              </label>
              <Input
                id={`df-name-${String(key)}`}
                autoComplete="off"
                maxLength={60}
                value={name}
                onChange={(event) => {
                  change(key, { name: event.target.value });
                }}
              />
            </div>
            <div className="space-y-1">
              <label htmlFor={`df-text-${String(key)}`} className="block text-sm font-medium">
                What it means
              </label>
              <Textarea
                id={`df-text-${String(key)}`}
                autoComplete="off"
                maxLength={300}
                value={text}
                onChange={(event) => {
                  change(key, { text: event.target.value });
                }}
              />
            </div>
            <Button
              type="button"
              size="sm"
              variant="outline"
              aria-label={`Remove ${which}`}
              onClick={() => {
                heading.current?.focus(); // the button is about to go
                setRows((before) => before.filter((row) => row.key !== key));
              }}
            >
              Remove
            </Button>
          </fieldset>
        );
      })}
      <Button
        type="button"
        variant="outline"
        disabled={busy || rows.length >= MOST}
        onClick={() => {
          setRows((before) => [...before, { key: nextKey, name: "", text: "" }]);
          setNextKey(nextKey + 1);
        }}
      >
        Add a definition
      </Button>
      {error !== null && (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}
      <div className="flex flex-wrap gap-2">
        <Button type="submit" disabled={busy}>
          Save
        </Button>
        <Button type="button" variant="outline" disabled={busy} onClick={onDone}>
          Cancel
        </Button>
      </div>
    </form>
  );
}
