import { afterEach, describe, expect, it, vi } from "vitest";

import { jsonResponse } from "@/test/sse";

import { fetchIn, parseWorkspaces } from "./api";

const ACME = "0a000000-0000-4000-8000-00000000000a";
const item = { workspace_id: ACME, name: "Acme", role: "owner" };

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("the list of companies", () => {
  it("is read field by field", () => {
    expect(parseWorkspaces({ workspaces: [{ ...item, extra: 1 }] })).toEqual({
      workspaces: [item],
      connectedData: false,
    });
  });

  it.each([
    {},
    { workspaces: [{ ...item, workspace_id: "a\r\nb" }] },
    { workspaces: [{ ...item, role: "root" }] },
    { workspaces: [{ ...item, name: 1 }] },
  ])("is refused when malformed (%j)", (body) => {
    expect(() => parseWorkspaces(body)).toThrow();
  });
});

describe("requests in a company", () => {
  it.each([
    [404, { detail: "workspace_not_found" }, 1],
    [404, { detail: "thread_not_found" }, 0],
    [403, { detail: "workspace_not_found" }, 0],
    [200, { detail: "workspace_not_found" }, 0],
    [403, { detail: "workspace_role_insufficient" }, 0, 1],
    [404, { detail: "workspace_role_insufficient" }, 0],
  ])("carry its header, and report only its loss or a new role (%i %j)", async (...refused) => {
    const [status, body, times, roles = 0] = refused;
    const fetchMock = vi.fn<typeof fetch>(() => Promise.resolve(jsonResponse(status, body)));
    vi.stubGlobal("fetch", fetchMock);
    const gone = vi.fn();
    const role = vi.fn();
    const response = await fetchIn(
      ACME,
      gone,
      role,
    )("http://api/x", {
      method: "POST",
      headers: { Authorization: "Bearer t" },
    });
    const sent = fetchMock.mock.calls[0]?.[1];
    expect(sent?.method).toBe("POST");
    expect(Object.fromEntries(new Headers(sent?.headers))).toEqual({
      authorization: "Bearer t",
      "x-workspace-id": ACME,
    });
    expect(gone).toHaveBeenCalledTimes(times);
    expect(role).toHaveBeenCalledTimes(roles);
    expect(await response.json()).toEqual(body); // still readable by the caller
  });
});
