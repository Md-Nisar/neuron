import { Check, Copy, Link2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { displaySafe } from "@/features/chat/displaySafe";
import type { DataDeps } from "@/features/data/api";
import { SELECT } from "@/features/knowledge/BaseDialogs";
import { formatDateTime } from "@/features/knowledge/format";

import {
  invite,
  joinLink,
  listInvitations,
  revokeInvitation,
  type Invitation,
  type InvitedRole,
} from "./api";
import { ROLE_TEXT, workspaceErrorText } from "./messages";

/** Links that let one person each join the company, for its owners and admins (WS-03.03). */
export function InvitationsSection({ deps }: Readonly<{ deps: DataDeps }>) {
  const [open, setOpen] = useState<Invitation[]>([]);
  const [role, setRole] = useState<InvitedRole>("member");
  const [link, setLink] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const busy = useRef(false);
  const heading = useRef<HTMLHeadingElement>(null);

  useEffect(() => {
    let mounted = true;
    listInvitations(deps).then(
      (found) => {
        if (mounted) setOpen(found);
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
  async function change(action: () => Promise<void>): Promise<void> {
    if (busy.current) return;
    busy.current = true;
    setError(null);
    try {
      await action();
      setOpen(await listInvitations(deps));
    } catch (failure) {
      setError(workspaceErrorText(failure));
    } finally {
      busy.current = false;
    }
  }

  async function copy(text: string): Promise<void> {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
    } catch {
      // Clipboard blocked: the link can still be selected by hand.
    }
  }

  return (
    <Card asSection aria-labelledby="invitations-heading" className="gap-4">
      <CardHeader>
        <h2
          id="invitations-heading"
          ref={heading}
          tabIndex={-1}
          className="flex items-center gap-2 font-semibold outline-none"
        >
          <Link2 aria-hidden="true" className="size-4 text-muted-foreground" />
          Invite people
        </h2>
        <CardDescription>
          A link lets one person join, once, within 24 hours. Whoever has it can use it, so send it
          only to the person it is for.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {error !== null && (
          <p role="alert" className="text-sm text-destructive">
            {error}
          </p>
        )}
        <form
          className="flex flex-wrap items-center gap-2"
          onSubmit={(event) => {
            event.preventDefault();
            void change(async () => {
              const token = await invite(deps, role);
              setCopied(false);
              setLink(joinLink(window.location.origin, token));
            });
          }}
        >
          <label className="flex items-center gap-2 text-sm">
            Joins as
            <select
              className={SELECT}
              value={role}
              onChange={(event) => {
                setRole(event.target.value as InvitedRole);
              }}
            >
              <option value="member">{ROLE_TEXT.member.label}</option>
              <option value="admin">{ROLE_TEXT.admin.label}</option>
            </select>
          </label>
          <Button type="submit" size="sm">
            Create link
          </Button>
        </form>
        {link !== null && (
          <div role="status" className="space-y-2 rounded-lg border bg-muted/30 p-3">
            <p className="text-sm">Copy it now: it is not shown again.</p>
            <div className="flex gap-2">
              <Input
                readOnly
                aria-label="Invitation link"
                value={link}
                onFocus={(event) => {
                  event.target.select();
                }}
              />
              <Button type="button" variant="outline" onClick={() => void copy(link)}>
                {copied ? <Check /> : <Copy />}
                {copied ? "Copied" : "Copy"}
              </Button>
            </div>
          </div>
        )}
        <ul aria-label="Links not used yet" className="divide-y rounded-lg border empty:hidden">
          {open.map((one) => {
            const what = `${ROLE_TEXT[one.role].label} link from ${displaySafe(one.invited_by)}`;
            const until = formatDateTime(one.expires_at);
            return (
              <li key={one.invitation_id} className="flex items-center gap-2 px-4 py-2.5 text-sm">
                <span className="min-w-0 flex-1">
                  <span className="block truncate">{what}</span>
                  <span className="text-xs text-muted-foreground">Works until {until}</span>
                </span>
                <Button
                  type="button"
                  variant="ghost"
                  size="xs"
                  aria-label={`Cancel the ${what}, until ${until}`}
                  onClick={() => {
                    // The row is about to go, and the link on show may be the one cancelled.
                    heading.current?.focus();
                    setLink(null);
                    void change(async () => {
                      await revokeInvitation(deps, one.invitation_id);
                    });
                  }}
                >
                  Cancel
                </Button>
              </li>
            );
          })}
        </ul>
      </CardContent>
    </Card>
  );
}
