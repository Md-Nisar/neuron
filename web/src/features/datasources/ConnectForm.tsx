import { useRef, useState, type SubmitEvent } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import type { DataDeps } from "@/features/data/api";

import { connectSource, editSource, type DataSource, type Place } from "./api";
import { dataSourceErrorText } from "./messages";
import SCRIPT from "./readOnlyLogin.sql?raw";
import { useFocusOnMount } from "./useFocusOnMount";

/** The SQL that makes a read-only login, to copy. */
function LoginScript() {
  const [copied, setCopied] = useState<"no" | "yes" | "failed">("no");
  const field = useRef<HTMLTextAreaElement>(null);

  async function copy(): Promise<void> {
    try {
      await navigator.clipboard.writeText(SCRIPT);
      setCopied("yes");
    } catch {
      setCopied("failed");
      field.current?.focus(); // clipboard blocked: leave it selected, to be copied by hand
    }
  }

  return (
    <details className="rounded-lg border p-3 text-sm">
      <summary className="cursor-pointer font-medium">Make a read-only login</summary>
      <div className="mt-3 space-y-2">
        <p className="text-muted-foreground">
          Neuron refuses a login that can change data. Ask whoever runs your PostgreSQL database to
          run this script, with a password of their own.
        </p>
        <Textarea
          ref={field}
          readOnly
          aria-label="Script for a read-only login"
          className="max-h-64 font-mono text-xs md:text-xs"
          value={SCRIPT}
          onFocus={(event) => {
            event.target.select();
          }}
        />
        <Button type="button" variant="outline" size="sm" onClick={() => void copy()}>
          Copy script
        </Button>
        <p role="status" className="text-muted-foreground empty:hidden">
          {copied === "yes" && "Copied."}
          {copied === "failed" && "It could not be copied. Copy the selected text yourself."}
        </p>
      </div>
    </details>
  );
}

function Field({
  id,
  label,
  hint,
  ...props
}: Readonly<{ id: string; label: string; hint?: string | undefined }> &
  React.ComponentProps<"input">) {
  return (
    <div className="space-y-1">
      <label htmlFor={id} className="block text-sm font-medium">
        {label}
      </label>
      <Input
        id={id}
        name={id}
        autoComplete="off"
        autoCapitalize="none"
        autoCorrect="off"
        spellCheck={false}
        aria-describedby={hint === undefined ? undefined : `${id}-hint`}
        {...props}
      />
      {hint !== undefined && (
        <p id={`${id}-hint`} className="text-xs text-muted-foreground">
          {hint}
        </p>
      )}
    </div>
  );
}

function placeOf(form: FormData): Place {
  const text = (name: string) => (form.get(name) as string).trim();
  const ca = text("ds-ca");
  return {
    host: text("ds-host"),
    port: Number(text("ds-port")),
    dbname: text("ds-dbname"),
    username: text("ds-username"),
    ...(ca === "" ? {} : { ca_pem: `${ca}\n` }),
  };
}

const samePlace = (a: Place, b: Place): boolean =>
  a.host === b.host &&
  a.port === b.port &&
  a.dbname === b.dbname &&
  a.username === b.username &&
  (a.ca_pem ?? "").trim() === (b.ca_pem ?? "").trim();

/**
 * The login of a new database, or of `source`. The password is read once from its field, which
 * is emptied as it is sent: it is in no state, and a saved one is never sent back.
 */
export function ConnectForm({
  deps,
  source,
  onDone,
  onCancel,
}: Readonly<{
  deps: DataDeps;
  source: DataSource | null;
  /** `made` is the new source, whose columns come next. */
  onDone: (made: { sourceId: string; version: number } | null) => void;
  onCancel: () => void;
}>) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const heading = useFocusOnMount();
  const saved = source?.details ?? null;

  async function submit(event: SubmitEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    if (busy) return;
    const form = event.currentTarget;
    const values = new FormData(form);
    const password = values.get("ds-password") as string;
    (form.elements.namedItem("ds-password") as HTMLInputElement).value = "";
    const title = (values.get("ds-title") as string).trim();
    const place = placeOf(values);
    setBusy(true);
    setError(null);
    try {
      if (source === null || saved === null) {
        onDone(await connectSource(deps, { title, place, password }));
      } else {
        await editSource(deps, source.source_id, {
          version: saved.version,
          ...(title === source.title ? {} : { title }),
          ...(samePlace(place, saved.place) ? {} : { place }),
          ...(password === "" ? {} : { password }),
        });
        onDone(null);
      }
    } catch (failure) {
      setError(dataSourceErrorText(failure));
      setBusy(false);
    }
  }

  return (
    <div className="space-y-5">
      <h3 ref={heading} tabIndex={-1} className="font-semibold outline-none">
        {source === null ? "Connect a database" : "Change the connection"}
      </h3>
      {source === null && (
        <ul className="list-disc space-y-1 pl-5 text-sm text-muted-foreground">
          <li>
            {deps.company === undefined
              ? "Only you can ask it: about all that this login can read in the columns you choose next."
              : "Everyone in this company sees the same data: all that this login can read in the columns you choose next."}
          </li>
          <li>
            To answer, Neuron sends the AI provider the question, the names of the tables and
            columns you choose, and the rows it finds in them. It does not send hidden columns. Of a
            column you give a value list, it sends all the values with every question.
          </li>
          <li>PostgreSQL only, reachable from the internet over TLS.</li>
        </ul>
      )}
      <LoginScript />
      <form className="space-y-4" onSubmit={(event) => void submit(event)}>
        <Field
          id="ds-title"
          label="Name"
          hint={deps.company === undefined ? undefined : "Everyone in the company sees this name."}
          required
          maxLength={100}
          defaultValue={source?.title}
        />
        <div className="grid gap-4 sm:grid-cols-[1fr_7rem]">
          <Field
            id="ds-host"
            label="Host"
            required
            maxLength={253}
            placeholder="db.example.com"
            defaultValue={saved?.place.host}
          />
          <Field
            id="ds-port"
            label="Port"
            type="number"
            required
            min={1}
            max={65535}
            defaultValue={saved?.place.port ?? 5432}
          />
        </div>
        <Field
          id="ds-dbname"
          label="Database"
          hint={
            source === null
              ? undefined
              : "With another host, port or database you choose the columns again."
          }
          required
          maxLength={63}
          defaultValue={saved?.place.dbname}
        />
        <Field
          id="ds-username"
          label="User"
          required
          maxLength={63}
          defaultValue={saved?.place.username ?? "neuron_reader"}
        />
        <Field
          id="ds-password"
          label="Password"
          type="password"
          autoComplete="new-password"
          hint={
            source === null
              ? "Stored encrypted. Nobody can read it back, here or anywhere in the app."
              : "Leave it empty to keep the saved one."
          }
          required={source === null}
          maxLength={500}
        />
        <div className="space-y-1">
          <label htmlFor="ds-ca" className="block text-sm font-medium">
            CA certificate (optional)
          </label>
          <Textarea
            id="ds-ca"
            name="ds-ca"
            className="max-h-40 font-mono text-xs md:text-xs"
            autoComplete="off"
            spellCheck={false}
            aria-describedby="ds-ca-hint"
            maxLength={65000}
            defaultValue={saved?.place.ca_pem}
          />
          <p id="ds-ca-hint" className="text-xs text-muted-foreground">
            Only if your provider gives you one. It starts with -----BEGIN CERTIFICATE-----.
          </p>
        </div>
        {error !== null && (
          <p role="alert" className="text-sm text-destructive">
            {error}
          </p>
        )}
        <div className="flex flex-wrap gap-2">
          <Button type="submit" disabled={busy}>
            {busy ? "Testing…" : source === null ? "Test and save" : "Save"}
          </Button>
          {/* Not while it is sent: the server would save it all the same. */}
          <Button type="button" variant="outline" disabled={busy} onClick={onCancel}>
            Cancel
          </Button>
        </div>
      </form>
    </div>
  );
}
