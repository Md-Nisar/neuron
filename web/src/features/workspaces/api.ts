import { call, type DataDeps } from "@/features/data/api";
import { count, list, record, str } from "@/features/data/parse";
import { SAFE_ID } from "@/lib/stream";

/** The workspaces a person can work in (ADR 0023): personal (`null`), or a company of theirs. */

export type WorkspaceRole = "owner" | "admin" | "member";

export interface Workspace {
  workspace_id: string;
  name: string;
  role: WorkspaceRole;
}

function parseRole(value: string): WorkspaceRole {
  if (value === "owner" || value === "admin" || value === "member") return value;
  throw new TypeError("unknown role");
}

function parseWorkspace(body: unknown): Workspace {
  const found = record(body);
  const id = str(found, "workspace_id");
  // It becomes a header value.
  if (!SAFE_ID.test(id)) throw new TypeError("unsafe workspace id");
  return { workspace_id: id, name: str(found, "name"), role: parseRole(str(found, "role")) };
}

export interface Workspaces {
  workspaces: Workspace[];
  /** The person may ask about connected data, which works only in their personal workspace. */
  connectedData: boolean;
}

export function parseWorkspaces(body: unknown): Workspaces {
  const found = record(body);
  return {
    workspaces: list(found, "workspaces").map(parseWorkspace),
    connectedData: found["connected_data"] === true, // an older server does not say
  };
}

export function listWorkspaces(deps: DataDeps): Promise<Workspaces> {
  return call(deps, { path: "/v1/me/workspaces", method: "GET", parse: parseWorkspaces });
}

/** The code of a refusal, or null. The response stays readable for the caller. */
async function codeOf(response: Response): Promise<unknown> {
  try {
    return ((await response.clone().json()) as { detail?: unknown } | null)?.detail;
  } catch {
    return null;
  }
}

/**
 * A `fetch` that does every request in one company, so no call can forget to. `onGone` runs when
 * the server says the person is no longer in it, or it is suspended; `onRole` when their role
 * does not allow the request, as it may have changed since the page asked for it.
 */
export function fetchIn(
  workspaceId: string,
  onGone: () => void,
  onRole?: () => void,
): typeof fetch {
  return async (input, init) => {
    const headers = new Headers(init?.headers);
    headers.set("X-Workspace-Id", workspaceId);
    const response = await globalThis.fetch(input, { ...init, headers });
    if (response.status === 404 && (await codeOf(response)) === "workspace_not_found") onGone();
    if (response.status === 403 && (await codeOf(response)) === "workspace_role_insufficient")
      onRole?.();
    return response;
  };
}

/** The company this browser tab was last in, so that a reload opens it again. Only its ID. */
const LAST_KEY = "neuron.workspace";

export function lastWorkspace(): string | null {
  try {
    return sessionStorage.getItem(LAST_KEY);
  } catch {
    return null; // blocked storage: a reload opens the personal workspace
  }
}

export function rememberWorkspace(id: string | null): void {
  try {
    if (id === null) sessionStorage.removeItem(LAST_KEY);
    else sessionStorage.setItem(LAST_KEY, id);
  } catch {
    // As above.
  }
}

/** One person in the company. The id is random: not a login. */
export interface Member {
  member_id: string;
  display_name: string;
  role: WorkspaceRole;
  joined_at: string;
  you: boolean;
}

export function parseMembers(body: unknown): Member[] {
  return list(record(body), "members").map((item) => {
    const found = record(item);
    return {
      member_id: str(found, "member_id"),
      display_name: str(found, "display_name"),
      role: parseRole(str(found, "role")),
      joined_at: str(found, "joined_at"),
      you: found.you === true,
    };
  });
}

const member = (id: string) => `/v1/workspace/members/${encodeURIComponent(id)}`;

/** The company's people, for its owners and admins. */
export function listMembers(deps: DataDeps): Promise<Member[]> {
  return call(deps, { path: "/v1/workspace/members", method: "GET", parse: parseMembers });
}

export function changeRole(deps: DataDeps, id: string, role: WorkspaceRole): Promise<undefined> {
  return call(deps, { path: member(id), method: "PATCH", body: { role } });
}

export function removeMember(deps: DataDeps, id: string): Promise<undefined> {
  return call(deps, { path: member(id), method: "DELETE" });
}

export function leaveWorkspace(deps: DataDeps): Promise<undefined> {
  return call(deps, { path: member("me"), method: "DELETE" });
}

/** Close the company, whose name confirms it; its data is deleted 30 days later. */
export function deleteWorkspace(deps: DataDeps, name: string): Promise<undefined> {
  return call(deps, {
    path: "/v1/workspace/deletion",
    method: "POST",
    body: { name },
    parse: () => undefined,
  });
}

export type InvitedRole = "admin" | "member";

export interface Invitation {
  invitation_id: string;
  role: InvitedRole;
  invited_by: string;
  expires_at: string;
}

function parseInvitedRole(value: string): InvitedRole {
  if (value === "admin" || value === "member") return value;
  throw new TypeError("unknown role");
}

export function parseInvitations(body: unknown): Invitation[] {
  return list(record(body), "invitations").map((item) => {
    const found = record(item);
    return {
      invitation_id: str(found, "invitation_id"),
      role: parseInvitedRole(str(found, "role")),
      invited_by: str(found, "invited_by"),
      expires_at: str(found, "expires_at"),
    };
  });
}

const INVITATIONS = "/v1/workspace/invitations";

/** The company's links that can still be used, without their tokens. */
export function listInvitations(deps: DataDeps): Promise<Invitation[]> {
  return call(deps, { path: INVITATIONS, method: "GET", parse: parseInvitations });
}

/** Resolves with the new link's token, which the server never shows again. */
export function invite(deps: DataDeps, role: InvitedRole): Promise<{ id: string; token: string }> {
  return call(deps, {
    path: INVITATIONS,
    method: "POST",
    body: { role },
    parse: (body) => {
      const made = record(body);
      return { id: str(made, "invitation_id"), token: str(made, "token") };
    },
  });
}

export function revokeInvitation(deps: DataDeps, id: string): Promise<undefined> {
  return call(deps, { path: `${INVITATIONS}/${encodeURIComponent(id)}`, method: "DELETE" });
}

export interface UsageOfLimit {
  used: number;
  limit: number;
}

/** A company's totals beside its limits. Documents and bytes are null while knowledge is off. */
export interface Usage {
  tokens: UsageOfLimit;
  windowSeconds: number;
  runs: UsageOfLimit;
  documents: UsageOfLimit | null;
  bytes: UsageOfLimit | null;
}

function parseLimit(value: unknown): UsageOfLimit {
  const found = record(value);
  return { used: count(found, "used"), limit: count(found, "limit") };
}

export function parseUsage(body: unknown): Usage {
  const found = record(body);
  return {
    tokens: parseLimit(found.tokens),
    windowSeconds: count(found, "token_window_seconds"),
    runs: parseLimit(found.runs),
    documents: found.documents === null ? null : parseLimit(found.documents),
    bytes: found.bytes === null ? null : parseLimit(found.bytes),
  };
}

export function getUsage(deps: DataDeps): Promise<Usage> {
  return call(deps, { path: "/v1/workspace/usage", method: "GET", parse: parseUsage });
}

/** `notIncluded` is null when knowledge is off, so no knowledge base is in the export. */
export interface CompanyExport {
  data: unknown;
  notIncluded: number | null;
}

function parseCompanyExport(body: unknown): CompanyExport {
  const found = record(body);
  list(found, "members");
  if (found.knowledge_bases === null) return { data: body, notIncluded: null };
  list(found, "knowledge_bases");
  return { data: body, notIncluded: count(found, "knowledge_bases_not_included") };
}

/** The company's people and shared knowledge. The file holds it as sent; none of it is shown. */
export function exportWorkspace(deps: DataDeps): Promise<CompanyExport> {
  return call(deps, { path: "/v1/workspace/export", method: "GET", parse: parseCompanyExport });
}

const JOIN = "#join=";

/** The token is in the fragment, which browsers do not send to any server. */
export const joinLink = (origin: string, token: string): string =>
  `${origin}/${JOIN}${encodeURIComponent(token)}`;

/** The invitation token in the page's address, or null. */
export function joinToken(hash: string): string | null {
  const token = hash.startsWith(JOIN) ? hash.slice(JOIN.length) : "";
  return /^[\w-]{1,100}$/.test(token) ? token : null;
}

/** Use a link, once. `displayName` is what colleagues will see. */
export function join(deps: DataDeps, token: string, displayName: string): Promise<Workspace> {
  return call(deps, {
    path: `${INVITATIONS}/accept`,
    method: "POST",
    body: { token, display_name: displayName },
    parse: parseWorkspace,
  });
}
