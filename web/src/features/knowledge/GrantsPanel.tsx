import { X } from "lucide-react";
import { useEffect, useRef, useState, type SubmitEvent } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { KeySafeSelect } from "@/components/ui/key-safe-select";
import { Skeleton } from "@/components/ui/skeleton";
import { displaySafe } from "@/features/chat/displaySafe";
import { characterCount } from "@/features/chat/limits";
import type { DataDeps } from "@/features/data/api";
import { ApiError } from "@/lib/request";

import { getGrants, setGrants as saveGrants } from "./api";
import { SELECT } from "./BaseDialogs";
import { ACCESS_TEXT, knowledgeErrorText } from "./messages";
import type { Grant, GrantAccess, KnowledgeBase, WorkspaceAccess } from "./parse";

/** The server's bounds (`schemas/knowledge.py`): role length and grants per base. */
export const ROLE_MAX_CHARS = 200;
export const MAX_GRANTS = 50;

const LEVELS = Object.keys(ACCESS_TEXT) as GrantAccess[];

/** Once a company exists, role names could belong to any company (ADR 0023, decision 8). */
const ROLES_OFF = "A personal knowledge base can no longer be shared with roles.";

function grantErrorText(error: unknown): string {
  if (error instanceof ApiError && error.code === "knowledge_role_not_shareable")
    return "This service doesn't allow sharing with one of these roles. Remove it, then try again.";
  if (error instanceof ApiError && error.code === "knowledge_personal_role_sharing_off")
    return ROLES_OFF;
  if (error instanceof ApiError && error.kind === "invalid_request")
    return `That role can't be used. Use 1 to ${String(ROLE_MAX_CHARS)} visible characters.`;
  return knowledgeErrorText(error);
}

/** Why `wanted` can't be added to `grants`, or null when it can. */
function grantProblem(wanted: string, grants: readonly Grant[]): string | null {
  if (wanted === "" || characterCount(wanted) > ROLE_MAX_CHARS) {
    return `Use 1 to ${String(ROLE_MAX_CHARS)} characters.`;
  }
  if (grants.some((grant) => grant.role === wanted)) {
    return "That role already has access. Change it in the list.";
  }
  if (grants.length >= MAX_GRANTS) {
    return `A knowledge base can be shared with at most ${String(MAX_GRANTS)} roles.`;
  }
  return null;
}

/**
 * Who a base is shared with (RAG-09.03), for its owner and `admin` roles. Each change is saved
 * at once as the whole list; a removed role loses its access from its next request. In a company
 * a base can also be shared with everyone there (ADR 0023).
 */
export function GrantsPanel({
  deps,
  base,
  onShared,
}: Readonly<{
  deps: DataDeps;
  base: KnowledgeBase;
  /** Whether anyone else has access, after a change here. */
  onShared?: (shared: boolean) => void;
}>) {
  const [grants, setGrants] = useState<Grant[] | null>(null);
  const [everyone, setEveryone] = useState<WorkspaceAccess | null>(null);
  const [rolesActive, setRolesActive] = useState(true);
  const [stopping, setStopping] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [role, setRole] = useState("");
  const [access, setAccess] = useState<GrantAccess>("read");
  const busy = useRef(false);
  const heading = useRef<HTMLHeadingElement>(null);
  const name = displaySafe(base.name);

  useEffect(() => {
    let mounted = true;
    getGrants(deps, base.kb_id).then(
      (found) => {
        if (!mounted) return;
        setGrants(found.grants);
        setEveryone(found.workspace);
        setRolesActive(found.rolesActive);
      },
      (failure: unknown) => {
        if (mounted) setError(knowledgeErrorText(failure));
      },
    );
    return () => {
      mounted = false;
    };
    // `deps` is stable for the page; the panel is keyed by base.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [base.kb_id]);

  /**
   * One change at a time, made to the roles as they are now: someone else may have changed them
   * since this page opened. Resolves true once the server stored the new list.
   */
  async function save(
    change: (now: Grant[]) => Grant[],
    workspace?: WorkspaceAccess | null,
  ): Promise<boolean> {
    if (busy.current) return false;
    busy.current = true;
    try {
      const stored = await saveGrants(deps, base.kb_id, {
        grants: change((await getGrants(deps, base.kb_id)).grants),
        ...(workspace === undefined ? {} : { workspace }),
      });
      setGrants(stored.grants);
      setEveryone(stored.workspace);
      onShared?.(stored.workspace !== null || (stored.rolesActive && stored.grants.length > 0));
      setError(null);
      return true;
    } catch (failure) {
      setError(grantErrorText(failure));
      return false;
    } finally {
      busy.current = false;
    }
  }

  function add(event: SubmitEvent<HTMLFormElement>): void {
    event.preventDefault();
    if (grants === null) return;
    const wanted = role.trim();
    const problem = grantProblem(wanted, grants);
    if (problem !== null) {
      setError(problem);
      return;
    }
    void save((now) => [...now.filter((g) => g.role !== wanted), { role: wanted, access }]).then(
      (stored) => {
        if (stored) setRole("");
      },
    );
  }

  return (
    <section aria-labelledby="sharing-heading" className="max-w-3xl space-y-4">
      <div className="space-y-1">
        <h2
          id="sharing-heading"
          ref={heading}
          tabIndex={-1}
          className="truncate text-sm font-semibold outline-none"
        >
          Sharing {name}
        </h2>
        <p className="text-sm text-muted-foreground">
          {rolesActive
            ? `Share it with ${deps.company === undefined ? "" : "everyone in the company, or with "}a role that people's sign-in carries. A change counts from their next request.`
            : `${ROLES_OFF} Only you can use it: roles still listed give nobody access.`}
        </p>
      </div>
      {rolesActive && (
        <dl className="grid gap-2 sm:grid-cols-3">
          {LEVELS.map((level) => (
            <div key={level} className="rounded-lg border px-3 py-2">
              <dt className="text-xs font-medium">{ACCESS_TEXT[level].label}</dt>
              <dd className="text-xs text-muted-foreground">{ACCESS_TEXT[level].detail}</dd>
            </div>
          ))}
        </dl>
      )}
      {error !== null && (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}
      {grants === null && error === null && (
        <div>
          <p className="sr-only">Loading…</p>
          <Skeleton className="h-10 w-full" />
        </div>
      )}
      {grants !== null && deps.company !== undefined && (
        <label className="flex flex-wrap items-center gap-2 rounded-xl border px-4 py-2.5 text-sm">
          <span className="min-w-0 flex-1 truncate font-medium">
            Everyone in {displaySafe(deps.company)}
          </span>
          <KeySafeSelect
            className={SELECT}
            value={everyone ?? "none"}
            hint="Press Enter to save."
            hintClassName="w-full text-right"
            onChoose={(level) => {
              // A company admin may have this page only through it.
              const own = base.access !== "owner" && level === "none";
              setStopping(own);
              if (!own)
                void save((now) => now, level === "none" ? null : (level as WorkspaceAccess));
            }}
          >
            <option value="none">No access</option>
            <option value="read">{ACCESS_TEXT.read.label}</option>
            <option value="write">{ACCESS_TEXT.write.label}</option>
          </KeySafeSelect>
        </label>
      )}
      {stopping && grants !== null && (
        <div className="flex flex-wrap items-center gap-2 text-sm">
          <p className="min-w-0 flex-1">You may lose your own access to this knowledge base.</p>
          <Button
            type="button"
            autoFocus
            variant="destructive"
            size="xs"
            onClick={() => {
              setStopping(false);
              heading.current?.focus();
              void save((now) => now, null);
            }}
          >
            Stop sharing with everyone
          </Button>
          <Button
            type="button"
            variant="ghost"
            size="xs"
            onClick={() => {
              setStopping(false);
              heading.current?.focus();
            }}
          >
            Cancel
          </Button>
        </div>
      )}
      {everyone !== null && (
        <p className="text-sm text-muted-foreground">
          The company&apos;s owners and admins can also manage this knowledge base.
        </p>
      )}
      {grants?.length === 0 && everyone === null && rolesActive && (
        <p className="rounded-xl border border-dashed px-4 py-6 text-center text-sm text-muted-foreground">
          Not shared with any role. {base.access === "owner" ? "Only you" : "Only its owner"} can
          use it.
        </p>
      )}
      <ul
        aria-label={`Roles with access to ${name}`}
        className="divide-y rounded-xl border empty:hidden"
      >
        {grants?.map((grant) => {
          const label = displaySafe(grant.role);
          return (
            <li key={grant.role} className="flex flex-wrap items-center gap-2 px-4 py-2.5">
              <span className="min-w-0 flex-1 truncate text-sm">{label}</span>
              {rolesActive && (
                <KeySafeSelect
                  aria-label={`Access for ${label}`}
                  className={SELECT}
                  value={grant.access}
                  hint="Press Enter to save."
                  onChoose={(level) => {
                    void save((now) =>
                      now.map((g) =>
                        g.role === grant.role ? { ...g, access: level as GrantAccess } : g,
                      ),
                    );
                  }}
                >
                  {LEVELS.map((level) => (
                    <option key={level} value={level}>
                      {ACCESS_TEXT[level].label}
                    </option>
                  ))}
                </KeySafeSelect>
              )}
              <Button
                type="button"
                variant="ghost"
                size="xs"
                aria-label={`Stop sharing with ${label}`}
                className="hover:text-destructive"
                onClick={() => {
                  void save((now) => now.filter((g) => g.role !== grant.role)).then((stored) => {
                    // The row and its button are gone: keep focus in the section.
                    if (stored) heading.current?.focus();
                  });
                }}
              >
                <X />
              </Button>
            </li>
          );
        })}
      </ul>
      {grants !== null && rolesActive && (
        <form
          onSubmit={add}
          className="flex flex-wrap items-end gap-2 rounded-xl border bg-muted/30 p-4"
        >
          <div className="min-w-40 flex-1 space-y-1">
            <label className="block text-sm font-medium" htmlFor="grant-role">
              Role
            </label>
            <Input
              id="grant-role"
              value={role}
              placeholder="For example finance"
              onChange={(event) => {
                setRole(event.target.value);
              }}
            />
          </div>
          <div className="space-y-1">
            <label className="block text-sm font-medium" htmlFor="grant-access">
              Access
            </label>
            <select
              id="grant-access"
              className={SELECT}
              value={access}
              onChange={(event) => {
                setAccess(event.target.value as GrantAccess);
              }}
            >
              {LEVELS.map((level) => (
                <option key={level} value={level}>
                  {ACCESS_TEXT[level].label}
                </option>
              ))}
            </select>
          </div>
          <Button type="submit" size="sm">
            Share
          </Button>
        </form>
      )}
    </section>
  );
}
