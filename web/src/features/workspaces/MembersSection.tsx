import { UserMinus, Users } from "lucide-react";
import { useRef, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableCell, TableHead, TableRowHead } from "@/components/ui/table";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { displaySafe } from "@/features/chat/displaySafe";
import type { DataDeps } from "@/features/data/api";
import { SELECT } from "@/features/knowledge/BaseDialogs";
import { formatDate, formatDateTime } from "@/features/knowledge/format";

import { changeRole, listMembers, removeMember, type Member, type WorkspaceRole } from "./api";
import { LoadError } from "./LoadError";
import { ROLE_TEXT } from "./messages";
import { PAGE_ROWS, usePages } from "./Pager";
import { useServerList } from "./useServerList";

/** The roles someone may give: nobody grants one above their own (ADR 0023, decision 6). */
const GRANTABLE: Record<WorkspaceRole, readonly WorkspaceRole[]> = {
  owner: ["owner", "admin", "member"],
  admin: ["admin", "member"],
  member: [],
};

/** What to know before giving someone this role. */
const ROLE_WARNING: Record<WorkspaceRole, string> = {
  owner: "An owner can do everything, including removing you.",
  admin: "An admin can manage people, invitation links and shared knowledge bases.",
  member: "A member can't manage people. Invitation links they sent stop working.",
};

const shownName = (person: Member) => displaySafe(person.display_name).toLowerCase();

/** Letters that look like a Latin one (the Cyrillic and Greek ones, and l, i and 1). */
const LOOKS_LIKE = new Map(
  [
    ["аα", "a"],
    ["вβ", "b"],
    ["сϲ", "c"],
    ["ԁ", "d"],
    ["еε", "e"],
    ["һнη", "h"],
    ["іӏι1i|", "l"],
    ["јϳ", "j"],
    ["кκ", "k"],
    ["мμ", "m"],
    ["пո", "n"],
    ["оοσ0", "o"],
    ["рρ", "p"],
    ["ԛ", "q"],
    ["ѕ", "s"],
    ["тτ", "t"],
    ["υս", "u"],
    ["ν", "v"],
    ["ԝω", "w"],
    ["хχ", "x"],
    ["уγү", "y"],
  ].flatMap(([letters = "", latin]) => Array.from(letters, (letter) => [letter, latin] as const)),
);
/** What a name looks like: two names that read alike give one answer, so both get told apart. */
const looks = (person: Member) =>
  Array.from(
    displaySafe(person.display_name).normalize("NFKD").toLowerCase(),
    (letter) => LOOKS_LIKE.get(letter) ?? letter,
  )
    .join("")
    .replace(/[^\p{L}\p{N}]/gu, "");
const sameName = (one: Member, other: Member) => looks(one) === looks(other);

const RANK: Record<WorkspaceRole, number> = { owner: 0, admin: 1, member: 2 };
const byRoleThenName = (one: Member, other: Member) =>
  RANK[one.role] - RANK[other.role] ||
  shownName(one).localeCompare(shownName(other), undefined, { numeric: true });

function confirmLabel(name: string, role: WorkspaceRole | null): string {
  if (role === null) return `Confirm removing ${name}`;
  return `Confirm making ${name} ${role === "member" ? "a" : "an"} ${role}`;
}

/** One person; `shared` when someone else's name looks the same, so that they can be told apart. */
function PersonRow({
  person,
  shared,
  grantable,
  confirming,
  onAsk,
  onCancel,
  onConfirm,
}: Readonly<{
  person: Member;
  shared: boolean | undefined;
  grantable: readonly WorkspaceRole[];
  /** What was asked for and waits for a second click: a role, or null to remove them. */
  confirming: { role: WorkspaceRole | null } | null;
  onAsk: (role: WorkspaceRole | null) => void;
  onCancel: () => void;
  onConfirm: (role: WorkspaceRole | null) => void;
}>) {
  const joined = (shared === true ? formatDateTime : formatDate)(person.joined_at);
  const shownAs = displaySafe(person.display_name);
  const name = shared === true ? `${shownAs}, joined ${joined}` : shownAs;
  const manageable = !person.you && grantable.includes(person.role);
  const nameAndDate = (
    <>
      {shownAs}
      {person.you && " (you)"}
      <span className="block text-xs text-muted-foreground sm:hidden">Joined {joined}</span>
    </>
  );
  if (confirming !== null) {
    const { role } = confirming;
    return (
      <tr>
        <TableCell colSpan={4} className="[overflow-wrap:anywhere]">
          {nameAndDate}
          <p className="mt-1 text-xs text-muted-foreground">
            {role !== null
              ? ROLE_WARNING[role]
              : "Knowledge bases they shared pass to an owner, and what they added to colleagues' stays. Their private data here is deleted after 30 days."}
          </p>
          <div className="mt-2 flex gap-2">
            <Button
              type="button"
              autoFocus
              variant={role === "admin" ? "default" : "destructive"}
              size="xs"
              aria-label={confirmLabel(name, role)}
              onClick={() => {
                onConfirm(role);
              }}
            >
              {role === null ? "Remove" : `Make ${role}`}
            </Button>
            <Button type="button" variant="ghost" size="xs" onClick={onCancel}>
              Cancel
            </Button>
          </div>
        </TableCell>
      </tr>
    );
  }
  return (
    <tr>
      <TableRowHead className="w-full [overflow-wrap:anywhere]">{nameAndDate}</TableRowHead>
      <TableCell className="hidden whitespace-nowrap text-muted-foreground sm:table-cell">
        {joined}
      </TableCell>
      <TableCell>
        {manageable ? (
          <select
            aria-label={`Role of ${name}`}
            className={SELECT}
            value={person.role}
            onChange={(event) => {
              // Asked first: some browsers choose at every arrow key.
              onAsk(event.target.value as WorkspaceRole);
            }}
          >
            {grantable.map((option) => (
              <option key={option} value={option}>
                {ROLE_TEXT[option].label}
              </option>
            ))}
          </select>
        ) : (
          <Badge variant="secondary">{ROLE_TEXT[person.role].label}</Badge>
        )}
      </TableCell>
      <TableCell className="pl-0 text-right">
        {manageable && (
          <Tooltip>
            <TooltipTrigger asChild>
              <Button
                type="button"
                variant="ghost"
                size="icon-sm"
                aria-label={`Remove ${name}`}
                className="hover:text-destructive"
                onClick={() => {
                  onAsk(null);
                }}
              >
                <UserMinus />
              </Button>
            </TooltipTrigger>
            <TooltipContent>Remove</TooltipContent>
          </Tooltip>
        )}
      </TableCell>
    </tr>
  );
}

/**
 * The people of a company, for its owners and admins. The server decides what is allowed; this
 * only leaves out what it would refuse.
 */
export function MembersSection({ deps, role }: Readonly<{ deps: DataDeps; role: WorkspaceRole }>) {
  const { items: members, error, change } = useServerList(() => listMembers(deps));
  const [confirming, setConfirming] = useState<{ id: string; role: WorkspaceRole | null } | null>(
    null,
  );
  const [search, setSearch] = useState("");
  const wanted = search.trim().toLowerCase();
  const found = (members ?? [])
    .filter((person) => shownName(person).includes(wanted))
    .sort(byRoleThenName);
  const { shown, pager, setPage } = usePages(found, "Pages of people");
  const heading = useRef<HTMLHeadingElement>(null);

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
        {members === null && error !== null && (
          <LoadError
            text={error}
            onRetry={() => {
              heading.current?.focus(); // the button is about to go
              void change();
            }}
          />
        )}
        {members !== null && error !== null && (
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
        {members !== null && members.length > PAGE_ROWS && (
          <search className="mb-3 block">
            <Input
              type="search"
              aria-label="Search people"
              placeholder="Search by name"
              autoCapitalize="none"
              autoCorrect="off"
              spellCheck={false}
              value={search}
              onChange={(event) => {
                setSearch(event.target.value);
                setPage(0);
              }}
            />
          </search>
        )}
        <p role="status" className="text-sm text-muted-foreground empty:hidden">
          {members !== null &&
            members.length > 0 &&
            found.length === 0 &&
            "Nobody here has that name."}
        </p>
        {shown.length > 0 && (
          <Table aria-label="People in this company">
            <thead className="border-b bg-muted/40">
              <tr>
                <TableHead>Name</TableHead>
                <TableHead className="hidden sm:table-cell">Joined</TableHead>
                <TableHead>Role</TableHead>
                <TableHead>
                  <span className="sr-only">Actions</span>
                </TableHead>
              </tr>
            </thead>
            <tbody className="divide-y">
              {shown.map((person) => (
                <PersonRow
                  key={person.member_id}
                  person={person}
                  shared={members?.some((other) => other !== person && sameName(other, person))}
                  grantable={GRANTABLE[role]}
                  confirming={confirming?.id === person.member_id ? confirming : null}
                  onAsk={(next) => {
                    setConfirming({ id: person.member_id, role: next });
                  }}
                  onCancel={() => {
                    setConfirming(null);
                    heading.current?.focus();
                  }}
                  onConfirm={(next) => {
                    setConfirming(null);
                    // The row and its buttons are about to go: keep focus in the section.
                    heading.current?.focus();
                    void change(() =>
                      next === null
                        ? removeMember(deps, person.member_id)
                        : changeRole(deps, person.member_id, next),
                    );
                  }}
                />
              ))}
            </tbody>
          </Table>
        )}
        {pager}
      </CardContent>
    </Card>
  );
}
