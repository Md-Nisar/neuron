import { useEffect, useRef, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { displaySafe } from "@/features/chat/displaySafe";
import type { DataDeps } from "@/features/data/api";
import { ConfirmDialog } from "@/features/knowledge/BaseDialogs";
import { LoadError } from "@/features/workspaces/LoadError";
import { useServerList } from "@/features/workspaces/useServerList";

import {
  deleteSource,
  listSources,
  mayManage,
  switchSource,
  type Chosen,
  type DataSource,
  type SourceState,
} from "./api";
import { ColumnsForm } from "./ColumnsForm";
import { ConnectForm } from "./ConnectForm";
import { DefinitionsForm } from "./DefinitionsForm";
import { dataSourceErrorText, SEEN_BY_COMPANY } from "./messages";

const STATE: Record<SourceState, { label: string; detail: string }> = {
  draft: {
    label: "Not finished",
    detail: "Nobody can ask it yet. It is deleted if it is left for 24 hours.",
  },
  on: { label: "On", detail: "It can be asked." },
  off: { label: "Off", detail: "Nobody can ask it." },
};

type View =
  | { at: "connect"; source: DataSource | null }
  | { at: "definitions"; source: DataSource; version: number }
  | { at: "columns"; sourceId: string; version: number; saved: Chosen; on: boolean };

/** What waits for a second click. */
interface Asking {
  action: "off" | "delete";
  source: DataSource;
}

function StateBadge({ state }: Readonly<{ state: SourceState }>) {
  return <Badge variant={state === "on" ? "default" : "outline"}>{STATE[state].label}</Badge>;
}

function SourceCard({
  source,
  onOpen,
  onTurnOn,
  onAsk,
}: Readonly<{
  source: DataSource;
  onOpen: (view: View) => void;
  onTurnOn: (version: number) => void;
  onAsk: (action: Asking["action"]) => void;
}>) {
  const { details, state } = source;
  const title = displaySafe(source.title);
  const chosen = details === null ? 0 : Object.keys(details.tables).length;
  return (
    <Card asSection aria-label={title} className="gap-3 p-4">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="min-w-0 font-medium [overflow-wrap:anywhere]">{title}</h3>
        <StateBadge state={state} />
      </div>
      <p className="text-sm text-muted-foreground">{STATE[state].detail}</p>
      {details !== null && (
        <>
          <p className="text-sm [overflow-wrap:anywhere] text-muted-foreground">
            {displaySafe(
              `${details.place.username} at ${details.place.host}:${String(details.place.port)}, database ${details.place.dbname}`,
            )}
            . {chosen === 1 ? "1 table" : `${String(chosen)} tables`} in use.
          </p>
          {source.change_password && (
            <p className="text-sm font-medium">
              The person who typed this database&apos;s password no longer manages it here. Change
              the password in the database, then under Connection.
            </p>
          )}
          <div className="flex flex-wrap gap-2">
            <Button
              type="button"
              size="sm"
              variant={chosen === 0 ? "default" : "outline"}
              onClick={() => {
                onOpen({
                  at: "columns",
                  sourceId: source.source_id,
                  version: details.version,
                  saved: details.tables,
                  on: state === "on",
                });
              }}
            >
              Tables and columns
            </Button>
            <Button
              type="button"
              size="sm"
              variant="outline"
              onClick={() => {
                onOpen({ at: "connect", source });
              }}
            >
              Connection
            </Button>
            {(source.definitions_on || source.definitions.length > 0) && (
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() => {
                  onOpen({ at: "definitions", source, version: details.version });
                }}
              >
                Definitions
              </Button>
            )}
            {state !== "on" && chosen > 0 && (
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() => {
                  onTurnOn(details.version);
                }}
              >
                Turn on
              </Button>
            )}
            {state === "on" && (
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() => {
                  onAsk("off");
                }}
              >
                Turn off
              </Button>
            )}
            <Button
              type="button"
              size="sm"
              variant="outline"
              onClick={() => {
                onAsk("delete");
              }}
            >
              Delete
            </Button>
          </div>
        </>
      )}
    </Card>
  );
}

/** The workspace's own databases, for who manages them (ADR 0024; DG-05.11 and .13). */
export function DataSection({ deps }: Readonly<{ deps: DataDeps }>) {
  const {
    items: sources,
    error,
    change,
  } = useServerList(() => listSources(deps), 0, dataSourceErrorText);
  const [view, setView] = useState<View | null>(null);
  /** The list is from before a form was open, and is being read again. */
  const [stale, setStale] = useState(false);
  const [asking, setAsking] = useState<Asking | null>(null);
  /** The button that opened the question; null once it is gone with what it was for. */
  const opener = useRef<HTMLElement | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);

  /** The list again, as it is now on the server. */
  function back(): void {
    setView(null);
    heading.current?.focus();
    setStale(true);
    void change().then(() => {
      setStale(false);
    });
  }

  /** Resolves with why it was refused. Either way the list is read again. */
  async function confirmed({ action, source }: Asking): Promise<string | null> {
    try {
      if (action === "delete") await deleteSource(deps, source.source_id);
      else await switchSource(deps, source.source_id, source.details?.version ?? 0, false);
      opener.current = null;
      return null;
    } catch (failure) {
      return dataSourceErrorText(failure);
    } finally {
      void change();
    }
  }

  const title = asking === null ? "" : displaySafe(asking.source.title);
  return (
    <section aria-labelledby="data-heading" className="space-y-4">
      {/* The open tab says the same to people who see it. */}
      <h2 id="data-heading" ref={heading} tabIndex={-1} className="sr-only">
        {deps.company === undefined ? "Your databases" : "Data"}
      </h2>
      {view?.at === "connect" && (
        <ConnectForm
          deps={deps}
          source={view.source}
          onCancel={back}
          onDone={(made) => {
            if (made === null) back();
            else setView({ at: "columns", ...made, saved: {}, on: false });
          }}
        />
      )}
      {view?.at === "definitions" && <DefinitionsForm deps={deps} {...view} onDone={back} />}
      {view?.at === "columns" && (
        <ColumnsForm deps={deps} {...view} onDone={back} onCancel={back} />
      )}
      {view === null && (
        <>
          <p className="text-sm text-muted-foreground">
            {deps.company === undefined
              ? "Connect your own PostgreSQL database, and ask questions about it in your personal chats. Nobody else can ask it."
              : "Connect your company's PostgreSQL database, and people here can ask questions about it."}
          </p>
          {error !== null &&
            (sources === null ? (
              <LoadError
                text={error}
                onRetry={() => {
                  heading.current?.focus(); // the button is about to go
                  void change();
                }}
              />
            ) : (
              <p role="alert" className="text-sm text-destructive">
                {error}
              </p>
            ))}
          {(stale || (sources === null && error === null)) && (
            <div>
              <p className="sr-only">Loading…</p>
              <Skeleton className="h-40 w-full" />
            </div>
          )}
          {(stale ? null : sources)?.map((source) => (
            <SourceCard
              key={source.source_id}
              source={source}
              onOpen={setView}
              onAsk={(action) => {
                opener.current = document.activeElement as HTMLElement | null;
                setAsking({ action, source });
              }}
              onTurnOn={(version) => {
                heading.current?.focus(); // the button is about to go
                void change(() => switchSource(deps, source.source_id, version, true));
              }}
            />
          ))}
          {sources !== null && !stale && (
            <Button
              type="button"
              variant={sources.length === 0 ? "default" : "outline"}
              onClick={() => {
                setView({ at: "connect", source: null });
              }}
            >
              Connect a database
            </Button>
          )}
        </>
      )}
      {asking !== null && (
        <ConfirmDialog
          open
          onOpenChange={(open) => {
            if (!open) setAsking(null);
          }}
          title={asking.action === "off" ? `Turn off ${title}?` : `Delete ${title}?`}
          confirmLabel={asking.action === "off" ? "Turn off" : "Delete database"}
          onConfirm={() => confirmed(asking)}
          onCloseAutoFocus={(event) => {
            event.preventDefault();
            (opener.current ?? heading.current)?.focus();
          }}
        >
          {asking.action === "off"
            ? "Nobody can ask it until someone turns it on again. Its settings stay."
            : "Its password and settings are deleted at once, and nobody can ask it. The database itself is not changed. Answers already given stay in people's chats."}
        </ConfirmDialog>
      )}
    </section>
  );
}

/** A person's own databases, in their personal workspace; nothing where that is off, or where
 * their sign-in does not let them connect one. */
export function PersonalDataSection({ deps }: Readonly<{ deps: DataDeps }>) {
  const [shown, setShown] = useState(false);
  useEffect(() => {
    let stale = false;
    mayManage(deps).then(
      (may) => {
        if (!stale) setShown(may);
      },
      () => undefined, // the rest of the page stands without it
    );
    return () => {
      stale = true;
    };
  }, [deps]);
  if (!shown) return null;
  return (
    <Card className="gap-4 p-6">
      <p className="font-semibold" aria-hidden="true">
        Your databases
      </p>
      <DataSection deps={deps} />
    </Card>
  );
}

/** What a member sees of the company's databases: their names and definitions, and who can read the questions. */
export function MemberDataSection({ sources }: Readonly<{ sources: DataSource[] }>) {
  if (sources.length === 0) return null;
  return (
    <section aria-labelledby="data-heading" className="space-y-2">
      <h2 id="data-heading" className="font-semibold">
        Company databases
      </h2>
      <p className="text-sm text-muted-foreground">{SEEN_BY_COMPANY}</p>
      <ul className="space-y-1 text-sm">
        {sources.map((source) => (
          <li key={source.source_id} className="space-y-1">
            <div className="flex items-center gap-2">
              <span className="min-w-0 [overflow-wrap:anywhere]">{displaySafe(source.title)}</span>
              <StateBadge state={source.state} />
            </div>
            {source.definitions_on && source.definitions.length > 0 && (
              <details>
                <summary className="cursor-pointer">What words mean in its answers</summary>
                <dl className="mt-1 space-y-1 [overflow-wrap:anywhere]">
                  {source.definitions.map(({ name, text }) => (
                    <div key={name}>
                      <dt className="font-medium">{displaySafe(name)}</dt>
                      <dd className="text-muted-foreground">{displaySafe(text)}</dd>
                    </div>
                  ))}
                </dl>
              </details>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}
