import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";

import { accessibilityViolations } from "@/test/axe";
import { jsonResponse } from "@/test/sse";

import type { WorkspaceRole } from "./api";
import { MembersScreen } from "./MembersScreen";

it("drops the links of a person who is removed, and keeps a new link on screen", async () => {
  const expires = "2026-12-25T10:00:00Z";
  const theirs = { invitation_id: "one", role: "member", invited_by: "Adam", expires_at: expires };
  const mine = { ...theirs, invitation_id: "two", invited_by: "Olga" };
  let links = [theirs];
  let people = [
    { member_id: "m1", display_name: "Adam", role: "admin", joined_at: expires, you: false },
  ];
  const fetch = vi.fn<typeof globalThis.fetch>((input, init) => {
    const path = (input as URL).pathname;
    if (init?.method === "DELETE") {
      people = [];
      links = links.filter((link) => link !== theirs);
      return Promise.resolve(new Response(null, { status: 204 }));
    }
    if (init?.method === "POST") {
      links = [...links, mine];
      return Promise.resolve(jsonResponse(201, { ...mine, token: "abc" }));
    }
    if (path.endsWith("/members")) return Promise.resolve(jsonResponse(200, { members: people }));
    if (path.endsWith("/invitations"))
      return Promise.resolve(jsonResponse(200, { invitations: links }));
    return Promise.resolve(jsonResponse(503, { detail: "persistence_error" }));
  });
  render(
    <MembersScreen
      deps={{ apiUrl: "http://api", getAccessToken: () => "t", onSessionEnded: vi.fn(), fetch }}
      workspace={{ workspace_id: "w", name: "Acme", role: "owner" }}
      onLeft={vi.fn()}
    />,
  );
  const user = userEvent.setup();
  const tab = (name: string) => user.click(screen.getByRole("tab", { name }));
  await tab("Invitations");
  expect(
    await screen.findByRole("button", { name: /^Cancel the Member link from Adam/ }),
  ).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Create link" }));
  await screen.findByRole("button", { name: /^Cancel the Member link from Olga/ });
  await tab("People");
  expect(screen.queryByRole("textbox", { name: "Invitation link" })).toBeNull();
  await user.click(await screen.findByRole("button", { name: "Remove Adam" }));
  await user.click(screen.getByRole("button", { name: "Confirm removing Adam" }));
  await waitFor(() => {
    expect(screen.queryByRole("button", { name: /Adam/ })).toBeNull();
  });
  await tab("Invitations");
  await waitFor(() => {
    expect(screen.queryByRole("button", { name: /^Cancel the Member link from Adam/ })).toBeNull();
  });
  expect(screen.getByRole("textbox", { name: "Invitation link" })).toBeInTheDocument();
});

/** The page for `role`, whose lists `answer` gives. */
const SOURCES = "/v1/workspace/data-sources";
function show(role: WorkspaceRole, answer: (path: string) => Response, databases = false) {
  const fetch = vi.fn<typeof globalThis.fetch>((input) => {
    const path = (input as URL).pathname;
    return Promise.resolve(
      path === SOURCES && !databases
        ? jsonResponse(404, { detail: "data_sources_disabled" })
        : answer(path),
    );
  });
  const view = render(
    <MembersScreen
      deps={{ apiUrl: "http://api", getAccessToken: () => "t", onSessionEnded: vi.fn(), fetch }}
      workspace={{ workspace_id: "w", name: "Acme", role }}
      onLeft={vi.fn()}
    />,
  );
  return { fetch, view, user: userEvent.setup() };
}
const mia = { member_id: "m2", display_name: "Mia", role: "member", joined_at: "", you: false };

it("shows one part at a time to an admin, without what only an owner may do", async () => {
  const { view, user } = show("admin", (path) =>
    path.endsWith("/members")
      ? jsonResponse(200, { members: [mia] })
      : jsonResponse(200, { invitations: [] }),
  );
  expect(await screen.findByText("Mia")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Leave company" })).toBeNull();
  expect(await accessibilityViolations(view.container)).toEqual([]);
  await user.click(screen.getByRole("tab", { name: "Invitations" }));
  expect(screen.getByText("No open links.")).toBeVisible();
  await user.click(screen.getByRole("tab", { name: "Settings" }));
  expect(screen.getByRole("button", { name: "Leave company" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Delete this company" })).toBeNull();
  expect(await accessibilityViolations(view.container)).toEqual([]);
});

it("shows a plain member only the way out, and asks only for the databases", async () => {
  const { fetch } = show("member", () => jsonResponse(403, {}));
  expect(await screen.findByRole("button", { name: "Leave company" })).toBeInTheDocument();
  expect(screen.queryByRole("tab")).toBeNull();
  expect(fetch.mock.calls.map(([url]) => (url as URL).pathname)).toEqual([SOURCES]);
});

it("reads the list again when the person comes back to the page", async () => {
  let people: unknown[] = [];
  const { fetch } = show("admin", (path) =>
    path.endsWith("/members")
      ? jsonResponse(200, { members: people })
      : jsonResponse(200, { invitations: [] }),
  );
  await waitFor(() => {
    expect(fetch).toHaveBeenCalled();
  });
  people = [mia];
  window.dispatchEvent(new Event("focus"));
  expect(await screen.findByText("Mia")).toBeInTheDocument();
});

it.each(["People", "Invitations", "Usage"])("offers to load %s again", async (name) => {
  let up = false;
  const { user } = show("owner", (path) => {
    if (!up) return jsonResponse(503, { detail: "persistence_error" });
    if (path.endsWith("/members")) return jsonResponse(200, { members: [mia] });
    if (path.endsWith("/invitations")) return jsonResponse(200, { invitations: [] });
    const none = { used: 0, limit: 9 };
    const totals = { tokens: none, runs: none, documents: null, bytes: null };
    return jsonResponse(200, { ...totals, token_window_seconds: 60 });
  });
  await user.click(screen.getByRole("tab", { name }));
  const again = await screen.findByRole("button", { name: "Try again" });
  up = true;
  await user.click(again);
  await waitFor(() => {
    expect(screen.queryByRole("alert")).toBeNull();
  });
  const heading = name === "Invitations" ? "Invite people" : name;
  expect(screen.getByRole("heading", { name: heading })).toHaveFocus();
});

it("loads a tab when it is chosen, not when arrow keys pass it", async () => {
  const { fetch } = show("admin", () => jsonResponse(200, { members: [], invitations: [] }));
  const asked = () => fetch.mock.calls.map(([url]) => (url as URL).pathname);
  const user = userEvent.setup();
  await user.click(screen.getByRole("tab", { name: "People" }));
  await user.keyboard("{ArrowRight}{ArrowRight}");
  expect(screen.getByRole("tab", { name: "Usage" })).toHaveFocus();
  expect(asked()).not.toContain("/v1/workspace/usage");
  await user.keyboard("{Enter}");
  expect(asked()).toContain("/v1/workspace/usage");
});

it("has a part for databases only while the service has them", async () => {
  const sources = [{ source_id: "ws_1", title: "Shop", state: "on" }];
  const answer = (path: string) =>
    path === SOURCES
      ? jsonResponse(200, { status: "ok", sources })
      : jsonResponse(200, { members: [mia] });
  const { user, view } = show("admin", answer, true);
  await user.click(await screen.findByRole("tab", { name: "Data" }));
  expect(await screen.findByRole("heading", { name: "Shop" })).toBeVisible();
  view.unmount();
  show("admin", answer);
  expect(await screen.findByText("Mia")).toBeInTheDocument();
  expect(screen.queryByRole("tab", { name: "Data" })).toBeNull();
});

it("tells a member which databases there are, and who can read a question", async () => {
  const sources = [{ source_id: "ws_1", title: "Shop", state: "on" }];
  const { view } = show("member", () => jsonResponse(200, { status: "ok", sources }), true);
  expect(await screen.findByText("Shop")).toBeInTheDocument();
  expect(
    screen.getByText(/can see what you ask it.*wrote earlier in the same chat/),
  ).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Connect|Delete|Connection/ })).toBeNull();
  expect(await accessibilityViolations(view.container)).toEqual([]);
});
