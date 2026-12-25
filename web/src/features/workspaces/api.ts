import { call, type DataDeps } from "@/features/data/api";
import { list, record, str } from "@/features/data/parse";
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

export function parseWorkspaces(body: unknown): Workspace[] {
  return list(record(body), "workspaces").map((item) => {
    const found = record(item);
    const id = str(found, "workspace_id");
    // It becomes a header value.
    if (!SAFE_ID.test(id)) throw new TypeError("unsafe workspace id");
    return { workspace_id: id, name: str(found, "name"), role: parseRole(str(found, "role")) };
  });
}

export function listWorkspaces(deps: DataDeps): Promise<Workspace[]> {
  return call(deps, { path: "/v1/me/workspaces", method: "GET", parse: parseWorkspaces });
}

async function isGone(response: Response): Promise<boolean> {
  if (response.status !== 404) return false;
  try {
    const body = (await response.clone().json()) as { detail?: unknown } | null;
    return body?.detail === "workspace_not_found";
  } catch {
    return false;
  }
}

/**
 * A `fetch` that does every request in one company, so no call can forget to. `onGone` runs when
 * the server says the person is no longer in it, or it is suspended.
 */
export function fetchIn(workspaceId: string, onGone: () => void): typeof fetch {
  return async (input, init) => {
    const headers = new Headers(init?.headers);
    headers.set("X-Workspace-Id", workspaceId);
    const response = await globalThis.fetch(input, { ...init, headers });
    if (await isGone(response)) onGone();
    return response;
  };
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
