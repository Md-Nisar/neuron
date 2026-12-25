import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { accessibilityViolations } from "@/test/axe";
import { jsonResponse } from "@/test/sse";

import type { Invitation, InvitedRole } from "./api";
import { InvitationsSection } from "./InvitationsSection";

const TOKEN = "abc-DEF_123";
const invitation = (id: string, role: InvitedRole): Invitation => ({
  invitation_id: id,
  role,
  invited_by: "Olga\u202E",
  expires_at: "2026-12-25T10:00:00Z",
});

function setup(open: Invitation[] = [], refuse?: Response) {
  const state = { open };
  const sent: [string, string, unknown][] = [];
  const fetch = vi.fn<typeof globalThis.fetch>((input, init) => {
    const method = init?.method ?? "GET";
    const path = (input as URL).pathname;
    if (method === "GET") return Promise.resolve(jsonResponse(200, { invitations: state.open }));
    const body = (init?.body === undefined ? null : JSON.parse(init.body as string)) as {
      role: InvitedRole;
    } | null;
    sent.push([method, path, body]);
    if (refuse !== undefined) return Promise.resolve(refuse);
    if (body === null) {
      state.open = state.open.filter((one) => !path.endsWith(one.invitation_id));
      return Promise.resolve(new Response(null, { status: 204 }));
    }
    const made = invitation("new", body.role);
    state.open = [...state.open, made];
    return Promise.resolve(jsonResponse(201, { ...made, token: TOKEN }));
  });
  const view = render(
    <InvitationsSection
      deps={{ apiUrl: "http://api", getAccessToken: () => "t", onSessionEnded: vi.fn(), fetch }}
    />,
  );
  return { state, sent, view, user: userEvent.setup() };
}

describe("inviting people", () => {
  it("makes a link for the chosen role, with its token only in the fragment", async () => {
    const { user, sent, view } = setup();
    await user.selectOptions(screen.getByRole("combobox", { name: "Joins as" }), "admin");
    await user.click(screen.getByRole("button", { name: "Create link" }));
    const link = await screen.findByRole("textbox", { name: "Invitation link" });
    const url = new URL((link as HTMLInputElement).value);
    expect(url.hash).toBe(`#join=${TOKEN}`);
    expect(url.origin).toBe(window.location.origin);
    expect(url.pathname + url.search).toBe("/");
    expect(sent).toEqual([["POST", "/v1/workspace/invitations", { role: "admin" }]]);
    expect(
      await screen.findByRole("button", { name: /^Cancel the Admin link from Olga/ }),
    ).toBeVisible();
    expect(screen.getAllByRole("columnheader").map((cell) => cell.textContent)).toEqual([
      "Joins as",
      "Made by",
      "Works until",
      "Actions",
    ]);
    expect(view.container.textContent).not.toContain("\u202E");
    expect(await accessibilityViolations(view.container)).toEqual([]);

    await user.click(screen.getByRole("button", { name: "Copy" }));
    expect(await screen.findByRole("button", { name: "Copied" })).toBeInTheDocument();
    expect(await navigator.clipboard.readText()).toBe(url.href);
  });

  it("says when copying is blocked, and selects the link to copy by hand", async () => {
    const { user } = setup();
    await user.click(screen.getByRole("button", { name: "Create link" }));
    const link = await screen.findByRole<HTMLInputElement>("textbox", { name: "Invitation link" });
    vi.spyOn(navigator.clipboard, "writeText").mockRejectedValue(new Error("blocked"));
    await user.click(screen.getByRole("button", { name: "Copy" }));
    expect(await screen.findByText(/could not be copied/)).toHaveRole("status");
    expect(link).toHaveFocus();
    expect(link.selectionEnd).toBe(link.value.length);
  });

  it("keeps showing a new link when another is cancelled, and hides it when it is", async () => {
    const { user, sent } = setup([invitation("one", "member")]);
    await user.click(screen.getByRole("button", { name: "Create link" }));
    await screen.findByRole("textbox", { name: "Invitation link" });
    const list = screen.getByRole("table", { name: "Links not used yet" });
    const [first] = within(list).getAllByRole("button", { name: /^Cancel the Member link/ });
    if (first === undefined) throw new Error("no link listed");
    await user.click(first);
    await waitFor(() => {
      expect(within(list).getAllByRole("row")).toHaveLength(2);
    });
    expect(sent.at(-1)).toEqual(["DELETE", "/v1/workspace/invitations/one", null]);
    expect(screen.getByRole("textbox", { name: "Invitation link" })).toBeInTheDocument();
    await user.click(within(list).getByRole("button", { name: /^Cancel the Member link/ }));
    expect(screen.queryByRole("textbox", { name: "Invitation link" })).toBeNull();
    expect(screen.getByRole("heading", { name: "Invite people" })).toHaveFocus();
  });

  it("makes one link for a double click", async () => {
    const { sent } = setup([]);
    const button = screen.getByRole("button", { name: "Create link" });
    fireEvent.click(button);
    fireEvent.click(button);
    await screen.findByRole("textbox", { name: "Invitation link" });
    expect(sent.filter(([method]) => method === "POST")).toHaveLength(1);
    expect(screen.getByRole("button", { name: "Create link" })).toBeEnabled();
  });

  it("drops a link that had already stopped working", async () => {
    const { user, state } = setup(
      [invitation("one", "member")],
      jsonResponse(404, { detail: "workspace_invitation_not_found" }),
    );
    const cancel = await screen.findByRole("button", { name: /^Cancel the Member link/ });
    state.open = [];
    await user.click(cancel);
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Cancel the Member link/ })).toBeNull();
  });

  it("says why a link was refused, and shows none", async () => {
    const { user } = setup([], jsonResponse(403, { detail: "workspace_role_insufficient" }));
    await user.click(screen.getByRole("button", { name: "Create link" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Your role in this company");
    expect(screen.queryByRole("textbox", { name: "Invitation link" })).toBeNull();
  });
});
