import { UserMinus, Users } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { displaySafe } from "@/features/chat/displaySafe";
import type { DataDeps } from "@/features/data/api";
import { SELECT } from "@/features/knowledge/BaseDialogs";

import { changeRole, listMembers, removeMember, type Member, type WorkspaceRole } from "./api";
import { ROLE_TEXT, workspaceErrorText } from "./messages";

/** The roles someone may give: nobody grants one above their own (ADR 0023, decision 6). */
const GRANTABLE: Record<WorkspaceRole, readonly WorkspaceRole[]> = {
  owner: ["owner", "admin", "member"],
  admin: ["admin", "member"],
  member: [],
};

/**
 * The people of a company, for its owners and admins. The server decides what is allowed; this
 * only leaves out what it would refuse.
 */
export function MembersSection({ deps, role }: Readonly<{ deps: DataDeps; role: WorkspaceRole }>) {
  const [members, setMembers] = useState<Member[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [confirming, setConfirming] = useState<string | null>(null);
  const busy = useRef(false);
  const heading = useRef<HTMLHeadingElement>(null);

  useEffect(() => {
    let mounted = true;
    listMembers(deps).then(
      (found) => {
        if (mounted) setMembers(found);
      },
      (failure: unknown) => {
        if (mounted) setError(workspaceErrorText(failure));
      },
    );
    return () => {
      mounted = false;
    };
    // `deps` is stable for as long as the page shows this company.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  /** One change at a time; the list then shows what the server holds. */
  async function change(action: () => Promise<undefined>): Promise<void> {
    if (busy.current) return;
    busy.current = true;
    let refused: string | null = null;
    try {
      await action();
    } catch (failure) {
      refused = workspaceErrorText(failure);
    }
    try {
      setMembers(await listMembers(deps));
    } catch (failure) {
      refused ??= workspaceErrorText(failure);
    }
    setError(refused);
    busy.current = false;
  }

  return (
    <Card asSection aria-labelledby="members-heading" className="gap-4">
      <CardHeader>
        <h2
          id="members-heading"
          ref={heading}
          tabIndex={-1}
          className="flex items-center gap-2 font-semibold outline-none"
        >
          <Users aria-hidden="true" className="size-4 text-muted-foreground" />
          People
        </h2>
        <CardDescription>
          A new role, or a removal, counts from the person&apos;s next request.
        </CardDescription>
      </CardHeader>
      <CardContent>
        {error !== null && (
          <p role="alert" className="mb-3 text-sm text-destructive">
            {error}
          </p>
        )}
        {members === null && error === null && (
          <div>
            <p className="sr-only">Loading…</p>
            <Skeleton className="h-14 w-full" />
          </div>
        )}
        <ul aria-label="People in this company" className="divide-y rounded-lg border empty:hidden">
          {members?.map((person) => {
            const name = displaySafe(person.display_name);
            const manageable = !person.you && GRANTABLE[role].includes(person.role);
            return (
              <li key={person.member_id} className="flex flex-wrap items-center gap-2 px-4 py-2.5">
                <span className="min-w-0 flex-1 truncate text-sm">
                  {name}
                  {person.you && " (you)"}
                </span>
                {!manageable && <Badge variant="secondary">{ROLE_TEXT[person.role].label}</Badge>}
                {manageable && confirming !== person.member_id && (
                  <>
                    <select
                      aria-label={`Role of ${name}`}
                      className={SELECT}
                      value={person.role}
                      onChange={(event) => {
                        const next = event.target.value as WorkspaceRole;
                        void change(() => changeRole(deps, person.member_id, next));
                      }}
                    >
                      {GRANTABLE[role].map((option) => (
                        <option key={option} value={option}>
                          {ROLE_TEXT[option].label}
                        </option>
                      ))}
                    </select>
                    <Button
                      type="button"
                      variant="ghost"
                      size="xs"
                      aria-label={`Remove ${name}`}
                      className="hover:text-destructive"
                      onClick={() => {
                        setConfirming(person.member_id);
                      }}
                    >
                      <UserMinus />
                    </Button>
                  </>
                )}
                {manageable && confirming === person.member_id && (
                  <>
                    <p className="w-full text-xs text-muted-foreground sm:w-auto">
                      Shared knowledge bases pass to an owner. The rest is deleted after 30 days.
                    </p>
                    <Button
                      type="button"
                      autoFocus
                      variant="destructive"
                      size="xs"
                      aria-label={`Confirm removing ${name}`}
                      onClick={() => {
                        setConfirming(null);
                        // The row and its buttons are about to go: keep focus in the section.
                        heading.current?.focus();
                        void change(() => removeMember(deps, person.member_id));
                      }}
                    >
                      Remove
                    </Button>
                    <Button
                      type="button"
                      variant="ghost"
                      size="xs"
                      onClick={() => {
                        setConfirming(null);
                        heading.current?.focus();
                      }}
                    >
                      Cancel
                    </Button>
                  </>
                )}
              </li>
            );
          })}
        </ul>
      </CardContent>
    </Card>
  );
}
