import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";

import { jsonResponse } from "@/test/sse";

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
  expect(await screen.findByText("Member link from Adam")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Create link" }));
  await screen.findByText("Member link from Olga");
  await user.click(screen.getByRole("button", { name: "Remove Adam" }));
  await user.click(screen.getByRole("button", { name: "Confirm removing Adam" }));
  await waitFor(() => {
    expect(screen.queryByText("Member link from Adam")).toBeNull();
  });
  expect(screen.getByRole("textbox", { name: "Invitation link" })).toBeInTheDocument();
});
