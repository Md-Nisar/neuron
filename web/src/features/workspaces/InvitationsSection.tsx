import { Check, Copy, Link2 } from "lucide-react";
import { useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Table, TableCell, TableHead } from "@/components/ui/table";
import { displaySafe } from "@/features/chat/displaySafe";
import type { DataDeps } from "@/features/data/api";
import { SELECT } from "@/features/knowledge/BaseDialogs";
import { formatDateTime } from "@/features/knowledge/format";

import { invite, joinLink, listInvitations, revokeInvitation, type InvitedRole } from "./api";
import { LoadError } from "./LoadError";
import { ROLE_TEXT } from "./messages";
import { usePages } from "./Pager";
import { useServerList } from "./useServerList";

/**
 * Links that let one person each join the company, for its owners and admins (WS-03.03). A new
 * `version` reads them again: a change to a member can end the links they sent.
 */
export function InvitationsSection({
  deps,
  version,
}: Readonly<{ deps: DataDeps; version?: number }>) {
  const { items: open, error, change } = useServerList(() => listInvitations(deps), version);
  const { shown, pager } = usePages(open ?? [], "Pages of links");
  const [role, setRole] = useState<InvitedRole>("member");
  const [link, setLink] = useState<{ id: string; url: string } | null>(null);
  const [copied, setCopied] = useState<"no" | "yes" | "failed">("no");
  const linkField = useRef<HTMLInputElement>(null);
  const [making, setMaking] = useState(false);
  const heading = useRef<HTMLHeadingElement>(null);

  async function copy(text: string): Promise<void> {
    try {
      await navigator.clipboard.writeText(text);
      setCopied("yes");
    } catch {
      // Clipboard blocked: leave the link selected, to be copied by hand.
      setCopied("failed");
      linkField.current?.focus();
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
        {open === null && error !== null && (
          <LoadError
            text={error}
            onRetry={() => {
              heading.current?.focus(); // the button is about to go
              void change();
            }}
          />
        )}
        {open !== null && error !== null && (
          <p role="alert" className="text-sm text-destructive">
            {error}
          </p>
        )}
        <form
          className="flex flex-wrap items-center gap-2"
          onSubmit={(event) => {
            event.preventDefault();
            setMaking(true); // a second click would make a second link, and hide the first
            void change(async () => {
              try {
                const made = await invite(deps, role);
                setCopied("no");
                setLink({ id: made.id, url: joinLink(window.location.origin, made.token) });
              } finally {
                setMaking(false);
              }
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
          <Button type="submit" size="sm" disabled={making}>
            Create link
          </Button>
        </form>
        {link !== null && (
          <div className="space-y-2 rounded-lg border bg-muted/30 p-3">
            <p role="status" className="text-sm">
              {copied === "yes" && "Copied. "}
              {copied === "failed" && "It could not be copied. Copy the selected text yourself. "}
              {copied !== "failed" && "Copy it now: it is not shown again."}
            </p>
            <div className="flex gap-2">
              <Input
                ref={linkField}
                readOnly
                aria-label="Invitation link"
                value={link.url}
                onFocus={(event) => {
                  event.target.select();
                }}
              />
              <Button type="button" variant="outline" onClick={() => void copy(link.url)}>
                {copied === "yes" ? <Check /> : <Copy />}
                {copied === "yes" ? "Copied" : "Copy"}
              </Button>
            </div>
          </div>
        )}
        {open?.length === 0 && <p className="text-sm text-muted-foreground">No open links.</p>}
        {shown.length > 0 && (
          <Table aria-label="Links not used yet">
            <thead className="border-b bg-muted/40">
              <tr>
                <TableHead className="whitespace-nowrap">Joins as</TableHead>
                <TableHead>Made by</TableHead>
                <TableHead className="hidden sm:table-cell">Works until</TableHead>
                <TableHead>
                  <span className="sr-only">Actions</span>
                </TableHead>
              </tr>
            </thead>
            <tbody className="divide-y">
              {shown.map((one) => {
                const label = ROLE_TEXT[one.role].label;
                const by = displaySafe(one.invited_by);
                const until = formatDateTime(one.expires_at);
                return (
                  <tr key={one.invitation_id}>
                    <TableCell className="whitespace-nowrap">{label}</TableCell>
                    <TableCell className="w-full [overflow-wrap:anywhere]">
                      {by}
                      <span className="block text-xs text-muted-foreground sm:hidden">
                        Until {until}
                      </span>
                    </TableCell>
                    <TableCell className="hidden whitespace-nowrap text-muted-foreground sm:table-cell">
                      {until}
                    </TableCell>
                    <TableCell className="pl-0 text-right">
                      <Button
                        type="button"
                        variant="ghost"
                        size="xs"
                        aria-label={`Cancel the ${label} link from ${by}, until ${until}`}
                        onClick={() => {
                          // The row is about to go.
                          heading.current?.focus();
                          setLink((made) => (made?.id === one.invitation_id ? null : made));
                          void change(() => revokeInvitation(deps, one.invitation_id));
                        }}
                      >
                        Cancel
                      </Button>
                    </TableCell>
                  </tr>
                );
              })}
            </tbody>
          </Table>
        )}
        {pager}
      </CardContent>
    </Card>
  );
}
