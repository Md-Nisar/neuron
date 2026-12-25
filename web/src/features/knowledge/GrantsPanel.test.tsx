import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { accessibilityViolations } from "@/test/axe";
import { jsonResponse } from "@/test/sse";

import { GrantsPanel, MAX_GRANTS } from "./GrantsPanel";
import type { Grant } from "./parse";

const KB = "0b6f1c1e-6c8e-4c36-9d2b-6a1f2f3e4d5c";

/** A fetch that answers `GET` with `grants` and a `PUT` with `reply` or else what it was sent. */
function setup(
  grants: Grant[],
  reply?: { status: number; body: unknown },
  {
    company,
    workspace,
    access = "owner",
    rolesActive = true,
  }: {
    company?: string;
    workspace?: string;
    access?: "owner" | "admin";
    rolesActive?: boolean;
  } = {},
) {
  let stored: unknown = {
    grants,
    roles_active: rolesActive,
    ...(workspace === undefined ? {} : { workspace }),
  };
  const fetch = vi.fn<typeof globalThis.fetch>((_, init) => {
    if (init?.method === "PUT") {
      if (reply !== undefined) return Promise.resolve(jsonResponse(reply.status, reply.body));
      stored = JSON.parse(init.body as string);
    }
    return Promise.resolve(jsonResponse(200, stored));
  });
  const user = userEvent.setup();
  const view = render(
    <GrantsPanel
      deps={{
        apiUrl: "http://127.0.0.1:8000",
        getAccessToken: () => "t",
        onSessionEnded: vi.fn(),
        fetch,
        company,
      }}
      base={{
        kb_id: KB,
        name: "Policies",
        processing: "hosted",
        language: "simple",
        created_at: "",
        access,
        document_count: null,
        shared: null,
      }}
    />,
  );
  const sent = () =>
    fetch.mock.calls
      .filter(([, init]) => init?.method === "PUT")
      .map(([, init]) => (JSON.parse(init?.body as string) as { grants: Grant[] }).grants);
  const bodies = () =>
    fetch.mock.calls
      .filter(([, init]) => init?.method === "PUT")
      .map(([, init]) => JSON.parse(init?.body as string) as unknown);
  return { fetch, user, view, sent, bodies };
}

describe("sharing a knowledge base", () => {
  it("lists each role as text with its access, and is accessible", async () => {
    const hostile = '<img src=x onerror="alert(1)">';
    const { view } = setup([
      { role: "finance", access: "read" },
      { role: hostile, access: "admin" },
    ]);
    const list = await screen.findByRole("list", { name: "Roles with access to Policies" });
    expect(screen.getByText(hostile)).toBeInTheDocument();
    expect(list.querySelector("img")).toBeNull();
    expect(screen.getByRole("combobox", { name: "Access for finance" })).toHaveValue("read");
    expect(screen.getByRole("combobox", { name: `Access for ${hostile}` })).toHaveValue("admin");
    expect(await accessibilityViolations(view.container)).toEqual([]);
  });

  it("shares with a role, changes its access and stops sharing, each saved whole", async () => {
    const { user, sent } = setup([]);
    await screen.findByText("Not shared with any role. Only you can use it.");

    await user.type(screen.getByLabelText("Role"), "  finance ");
    await user.selectOptions(screen.getByLabelText("Access"), "write");
    await user.click(screen.getByRole("button", { name: "Share" }));
    await screen.findByRole("combobox", { name: "Access for finance" });
    expect(screen.getByLabelText("Role")).toHaveValue("");

    await user.selectOptions(screen.getByRole("combobox", { name: "Access for finance" }), "admin");
    await waitFor(() => {
      expect(sent()).toHaveLength(2);
    });
    await user.click(screen.getByRole("button", { name: "Stop sharing with finance" }));
    await screen.findByText("Not shared with any role. Only you can use it.");

    expect(sent()).toEqual([
      [{ role: "finance", access: "write" }],
      [{ role: "finance", access: "admin" }],
      [],
    ]);
    expect(screen.getByRole("heading", { name: "Sharing Policies" })).toHaveFocus();
  });

  it.each([
    ["an empty role", "   ", [], "Use 1 to 200 characters."],
    ["a role too long", "x".repeat(201), [], "Use 1 to 200 characters."],
    [
      "a role already there",
      "finance",
      [{ role: "finance", access: "read" as const }],
      "That role already has access. Change it in the list.",
    ],
    [
      "one role too many",
      "one-more",
      Array.from({ length: MAX_GRANTS }, (_, n) => ({
        role: `r${String(n)}`,
        access: "read" as const,
      })),
      "A knowledge base can be shared with at most 50 roles.",
    ],
  ])("refuses %s without a call", async (_, role, grants: Grant[], message) => {
    const { user, sent } = setup(grants);
    await user.click(await screen.findByLabelText("Role"));
    await user.paste(role);
    await user.click(screen.getByRole("button", { name: "Share" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(message);
    expect(sent()).toEqual([]);
  });

  it.each([
    [422, { detail: [] }, "That role can't be used. Use 1 to 200 visible characters."],
    [
      403,
      { detail: "knowledge_access_denied" },
      "Your access to this knowledge base doesn't allow that.",
    ],
  ])("says why the server refused a change (%i), keeping the list", async (status, body, text) => {
    const { user } = setup([{ role: "legal", access: "read" }], { status, body });
    await user.type(await screen.findByLabelText("Role"), "finance");
    await user.click(screen.getByRole("button", { name: "Share" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(text);
    expect(screen.getByLabelText("Role")).toHaveValue("finance");
    expect(screen.getByRole("combobox", { name: "Access for legal" })).toBeInTheDocument();
  });

  it("offers sharing with everyone only in a company", async () => {
    setup([]);
    await screen.findByLabelText("Role");
    expect(screen.queryByRole("combobox", { name: /Everyone in/ })).toBeNull();
  });

  it("shares with everyone in the company, and stops, keeping the roles", async () => {
    const finance: Grant = { role: "finance", access: "read" };
    const { user, view, bodies } = setup([finance], undefined, { company: "Acme" });
    const everyone = await screen.findByRole("combobox", { name: "Everyone in Acme" });
    expect(everyone).toHaveValue("none");
    expect(within(everyone).queryByRole("option", { name: "Manage" })).toBeNull();

    await user.selectOptions(everyone, "write");
    expect(
      await screen.findByText(/The company's owners and admins can also manage/),
    ).toBeInTheDocument();
    expect(everyone).toHaveValue("write");
    expect(await accessibilityViolations(view.container)).toEqual([]);
    await user.selectOptions(everyone, "No access");
    await waitFor(() => {
      expect(bodies()).toEqual([
        { grants: [finance], workspace: "write" },
        { grants: [finance], workspace: null },
      ]);
    });
  });

  it("waits for Enter when a key chose the access, and drops it when the list is left", async () => {
    const { user, bodies } = setup([{ role: "legal", access: "read" }], undefined, {
      company: "Acme",
    });
    const everyone = await screen.findByRole("combobox", { name: /^Everyone in Acme/ });
    const legal = screen.getByRole("combobox", { name: "Access for legal" });
    const press = (list: HTMLElement, value: string) => {
      list.focus();
      fireEvent.keyDown(list, { key: "ArrowDown" });
      fireEvent.change(list, { target: { value } });
    };
    for (const [list, before, chosen] of [
      [everyone, "none", "read"],
      [legal, "read", "write"],
    ] as const) {
      press(list, chosen);
      expect(screen.getByText("Press Enter to save.")).toBeInTheDocument();
      fireEvent.blur(list);
      expect(list).toHaveValue(before);
      expect(screen.queryByText("Press Enter to save.")).toBeNull();
    }
    expect(bodies()).toEqual([]);

    press(everyone, "read");
    await user.type(everyone, "{Enter}", { skipClick: true });
    await waitFor(() => {
      expect(bodies()).toEqual([
        { grants: [{ role: "legal", access: "read" }], workspace: "read" },
      ]);
    });
  });

  it("asks someone who is not the owner before they end sharing with everyone", async () => {
    const { user, view, bodies } = setup([], undefined, {
      company: "Acme",
      workspace: "read",
      access: "admin",
    });
    const everyone = await screen.findByRole("combobox", { name: "Everyone in Acme" });
    await user.selectOptions(everyone, "none");
    expect(screen.getByText(/You may lose your own access/)).toBeInTheDocument();
    expect(await accessibilityViolations(view.container)).toEqual([]);
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(everyone).toHaveValue("read");
    expect(bodies()).toEqual([]);

    await user.selectOptions(everyone, "none");
    await user.click(screen.getByRole("button", { name: "Stop sharing with everyone" }));
    await waitFor(() => {
      expect(bodies()).toEqual([{ grants: [], workspace: null }]);
    });
  });

  it("does not give back a role that someone else removed meanwhile", async () => {
    const { user, fetch, bodies } = setup([{ role: "contractors", access: "read" }], undefined, {
      company: "Acme",
    });
    const everyone = await screen.findByRole("combobox", { name: /^Everyone in Acme/ });
    fetch.mockResolvedValueOnce(jsonResponse(200, { grants: [], workspace: null }));
    await user.selectOptions(everyone, "read");
    await waitFor(() => {
      expect(bodies()).toEqual([{ grants: [], workspace: "read" }]);
    });
  });

  it("changes one role without giving back another that was removed meanwhile", async () => {
    const legal: Grant = { role: "legal", access: "read" };
    const { user, fetch, sent } = setup([{ role: "contractors", access: "read" }, legal]);
    const access = await screen.findByRole("combobox", { name: "Access for legal" });
    fetch.mockResolvedValueOnce(jsonResponse(200, { grants: [legal] }));
    await user.selectOptions(access, "write");
    await waitFor(() => {
      expect(sent()).toEqual([[{ role: "legal", access: "write" }]]);
    });
  });

  it("says when a role can no longer be shared with", async () => {
    const { user } = setup(
      [{ role: "old", access: "read" }],
      { status: 422, body: { detail: "knowledge_role_not_shareable" } },
      { company: "Acme" },
    );
    await user.selectOptions(
      await screen.findByRole("combobox", { name: /^Everyone in Acme/ }),
      "read",
    );
    expect(await screen.findByRole("alert")).toHaveTextContent("one of these roles");
  });

  it("says that a personal base's roles give nobody access, and lets them be removed", async () => {
    const { user, view, bodies } = setup([{ role: "finance", access: "write" }], undefined, {
      rolesActive: false,
    });
    expect(await screen.findByText(/can no longer be shared with roles/)).toHaveTextContent(
      "roles still listed give nobody access",
    );
    expect(screen.queryByRole("combobox")).toBeNull();
    expect(screen.queryByRole("button", { name: "Share" })).toBeNull();
    expect(await accessibilityViolations(view.container)).toEqual([]);
    await user.click(screen.getByRole("button", { name: "Stop sharing with finance" }));
    await waitFor(() => {
      expect(bodies()).toEqual([{ grants: [] }]);
    });
  });

  it("says so when the first company was created after the page opened", async () => {
    const { user } = setup([], {
      status: 422,
      body: { detail: "knowledge_personal_role_sharing_off" },
    });
    await user.type(await screen.findByLabelText("Role"), "finance");
    await user.click(screen.getByRole("button", { name: "Share" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "A personal knowledge base can no longer be shared with roles.",
    );
  });

  it("does not call a base the admin's own once they stop sharing it", async () => {
    const { user } = setup([], undefined, { company: "Acme", workspace: "read", access: "admin" });
    const everyone = await screen.findByRole("combobox", { name: "Everyone in Acme" });
    await user.selectOptions(everyone, "none");
    await user.click(screen.getByRole("button", { name: "Stop sharing with everyone" }));
    expect(await screen.findByText(/Only its owner can use it/)).toBeInTheDocument();
  });

  it("does not touch it when a role changes", async () => {
    const { user, bodies } = setup([], undefined, { company: "Acme", workspace: "read" });
    expect(await screen.findByRole("combobox", { name: "Everyone in Acme" })).toHaveValue("read");
    expect(screen.queryByText(/Only you can use it/)).toBeNull();
    await user.type(screen.getByLabelText("Role"), "finance");
    await user.click(screen.getByRole("button", { name: "Share" }));
    await waitFor(() => {
      expect(bodies()).toEqual([{ grants: [{ role: "finance", access: "read" }] }]);
    });
  });
});
