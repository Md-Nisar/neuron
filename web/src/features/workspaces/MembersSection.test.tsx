import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { accessibilityViolations } from "@/test/axe";
import { jsonResponse } from "@/test/sse";

import type { Member, WorkspaceRole } from "./api";
import { MembersSection } from "./MembersSection";

const person = (n: number, name: string, role: WorkspaceRole, you = false): Member => ({
  member_id: `00000000-0000-4000-8000-00000000000${String(n)}`,
  display_name: name,
  role,
  joined_at: "2026-12-01T10:00:00Z",
  you,
});

/** The members routes over a list; `refuse` answers the next change. */
function setup(role: WorkspaceRole, people: Member[]) {
  const state: { people: Member[]; refuse: Response | null; saving: Promise<void> } = {
    people,
    refuse: null,
    saving: Promise.resolve(),
  };
  const sent: { method: string; id: string; body: unknown }[] = [];
  const fetch = vi.fn<typeof globalThis.fetch>(async (input, init) => {
    const method = init?.method ?? "GET";
    if (method === "GET") return jsonResponse(200, { members: state.people });
    const id = (input as URL).pathname.split("/").at(-1) ?? "";
    const body = (init?.body === undefined ? null : JSON.parse(init.body as string)) as {
      role: WorkspaceRole;
    } | null;
    sent.push({ method, id, body });
    await state.saving;
    if (state.refuse !== null) return state.refuse;
    state.people =
      body === null
        ? state.people.filter((one) => one.member_id !== id)
        : state.people.map((one) => (one.member_id === id ? { ...one, role: body.role } : one));
    return new Response(null, { status: 204 });
  });
  const view = render(
    <MembersSection
      deps={{ apiUrl: "http://api", getAccessToken: () => "t", onSessionEnded: vi.fn(), fetch }}
      role={role}
    />,
  );
  return { state, sent, fetch, view, user: userEvent.setup() };
}

const olga = person(1, "Olga", "owner");
const adam = person(2, "Adam", "admin");
const mia = person(3, "Mia", "member");
const options = (name: string) =>
  within(screen.getByRole("combobox", { name }))
    .getAllByRole("option")
    .map((o) => o.textContent);

describe("a company's people", () => {
  it("offers an owner every role, and nothing on their own row", async () => {
    const { view } = setup("owner", [{ ...olga, you: true }, adam, mia]);
    expect(await screen.findByText("Olga (you)")).toBeInTheDocument();
    expect(screen.queryByRole("combobox", { name: "Role of Olga" })).toBeNull();
    expect(options("Role of Mia")).toEqual(["Owner", "Admin", "Member"]);
    expect(screen.getByRole("combobox", { name: "Role of Adam" })).toHaveValue("admin");
    expect(await accessibilityViolations(view.container)).toEqual([]);
  });

  it("does not offer an admin the owner role, or an owner's row", async () => {
    setup("admin", [olga, { ...adam, you: true }, mia]);
    await screen.findByText("Olga");
    expect(screen.queryByRole("combobox", { name: "Role of Olga" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Remove Olga" })).toBeNull();
    expect(options("Role of Mia")).toEqual(["Admin", "Member"]);
  });

  it("shows ten people at a time under column headers, and finds one by name", async () => {
    const many = Array.from({ length: 23 }, (_, n) => ({
      ...person(1, `Person ${String(n)}`, "member"),
      member_id: `m${String(n)}`,
    }));
    const zoe = { ...person(1, "Zoe", "admin"), member_id: "zoe" };
    const { view, user } = setup("owner", [...many.slice(1), zoe]);
    await screen.findByText("Person 7");
    expect(screen.getAllByRole("rowheader")).toHaveLength(10);
    expect(screen.getAllByRole("columnheader").map((cell) => cell.textContent)).toEqual([
      "Name",
      "Joined",
      "Role",
      "Actions",
    ]);
    const names = () => screen.getAllByRole("button", { name: /^Remove / }).length;
    const next = screen.getByRole("button", { name: "Next" });
    expect(names()).toBe(10);
    expect(await accessibilityViolations(view.container)).toEqual([]);
    await user.click(next);
    await user.click(next);
    expect(screen.getByText("21–23 of 23")).toBeInTheDocument();
    expect(names()).toBe(3);
    expect(next).toHaveFocus();
    await user.click(next);
    expect(screen.getByText("21–23 of 23")).toBeInTheDocument();

    // Listed by role, then name.
    await user.click(screen.getByRole("button", { name: "Previous" }));
    await user.click(screen.getByRole("button", { name: "Previous" }));
    const listed = screen.getAllByRole("button", { name: /^Remove / });
    expect(listed[0]).toHaveAccessibleName("Remove Zoe");
    expect(listed[1]).toHaveAccessibleName("Remove Person 1");

    const search = screen.getByRole("searchbox", { name: "Search people" });
    await user.type(search, " person 7 ");
    expect(screen.getByRole("button", { name: "Remove Person 7" })).toBeInTheDocument();
    expect(names()).toBe(1);
    await user.type(search, "x");
    expect(screen.getByText("Nobody here has that name.")).toBeInTheDocument();
  });

  it.each([
    ["Olga", "О\u006cga"], // a Cyrillic first letter
    ["Bill Li", "Bi11 Ii"],
    ["José", "jose."],
    ["Ann", "\uff21nn"], // full width
  ])("tells people whose names look alike apart: %s and %s", async (one, other) => {
    setup("owner", [
      person(1, one, "member"),
      person(2, other, "member"),
      person(3, "Zoe", "member"),
    ]);
    const names = (await screen.findAllByRole("button", { name: /^Remove / })).map(
      (button) => button.getAttribute("aria-label") ?? "",
    );
    expect(names.filter((name) => name.includes(", joined "))).toHaveLength(2);
    expect(names).toContain("Remove Zoe");
  });

  it("tells two people with one name apart by when they joined", async () => {
    const first = { ...person(1, "Sam", "member"), joined_at: "2026-12-01T10:00:00Z" };
    const second = { ...person(2, "sam", "member"), joined_at: "2026-12-01T11:30:00Z" };
    const { user, sent } = setup("owner", [first, second, mia]);
    const remove = await screen.findAllByRole("button", { name: /^Remove sam, joined .*2026/i });
    expect(new Set(remove.map((button) => button.getAttribute("aria-label"))).size).toBe(2);
    expect(screen.getByRole("button", { name: "Remove Mia" })).toBeInTheDocument();
    await user.click(remove[1] as HTMLElement);
    await user.click(screen.getByRole("button", { name: /^Confirm removing sam, joined/ }));
    await waitFor(() => {
      expect(sent).toEqual([{ method: "DELETE", id: second.member_id, body: null }]);
    });
  });

  it("shows a name as text, with hidden characters marked", async () => {
    const { view } = setup("owner", [person(4, "<img src=x>\u202Eeve", "member")]);
    expect(await screen.findByText(/<img src=x>/)).toBeInTheDocument();
    expect(view.container.querySelector("img")).toBeNull();
    expect(view.container.textContent).not.toContain("\u202E");
  });

  it("changes a role only once it is confirmed, and shows what the server then holds", async () => {
    const { user, sent } = setup("owner", [{ ...olga, you: true }, mia]);
    await user.selectOptions(await screen.findByRole("combobox", { name: "Role of Mia" }), "admin");
    expect(sent).toEqual([]);
    await user.click(screen.getByRole("button", { name: "Confirm making Mia an admin" }));
    await waitFor(() => {
      expect(screen.getByRole("combobox", { name: "Role of Mia" })).toHaveValue("admin");
    });
    expect(sent).toEqual([{ method: "PATCH", id: mia.member_id, body: { role: "admin" } }]);
  });

  it("removes a person only after a second click, and keeps focus in the section", async () => {
    const { user, sent, view } = setup("owner", [{ ...olga, you: true }, mia]);
    await user.click(await screen.findByRole("button", { name: "Remove Mia" }));
    expect(screen.getByRole("button", { name: "Confirm removing Mia" })).toHaveFocus();
    expect(await accessibilityViolations(view.container)).toEqual([]);
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(sent).toEqual([]);

    await user.click(screen.getByRole("button", { name: "Remove Mia" }));
    await user.click(screen.getByRole("button", { name: "Confirm removing Mia" }));
    await waitFor(() => {
      expect(screen.queryByText("Mia")).toBeNull();
    });
    expect(sent).toEqual([{ method: "DELETE", id: mia.member_id, body: null }]);
    expect(screen.getByRole("heading", { name: "People" })).toHaveFocus();
  });

  it("makes someone an owner only after a second click", async () => {
    const { user, sent } = setup("owner", [{ ...olga, you: true }, mia]);
    const role = await screen.findByRole("combobox", { name: "Role of Mia" });
    await user.selectOptions(role, "owner");
    expect(screen.getByText(/including removing you/)).toBeInTheDocument();
    expect(sent).toEqual([]);
    await user.click(screen.getByRole("button", { name: "Confirm making Mia an owner" }));
    await waitFor(() => {
      expect(sent).toEqual([{ method: "PATCH", id: mia.member_id, body: { role: "owner" } }]);
    });
  });

  it("sends a change made while another is being saved only after it", async () => {
    const { sent, state } = setup("owner", [{ ...olga, you: true }, adam, mia]);
    await screen.findByText("Mia");
    let saved!: () => void;
    state.saving = new Promise((done) => {
      saved = done;
    });
    for (const [name, role, article] of [
      ["Mia", "admin", "an"],
      ["Adam", "member", "a"],
    ] as const) {
      fireEvent.change(screen.getByRole("combobox", { name: `Role of ${name}` }), {
        target: { value: role },
      });
      fireEvent.click(
        screen.getByRole("button", { name: `Confirm making ${name} ${article} ${role}` }),
      );
    }
    await waitFor(() => {
      expect(sent).toHaveLength(1);
    });
    await new Promise((done) => setTimeout(done, 20)); // time for the second to go, if it could
    expect(sent).toHaveLength(1);
    saved();
    await waitFor(() => {
      expect(sent).toEqual([
        { method: "PATCH", id: mia.member_id, body: { role: "admin" } },
        { method: "PATCH", id: adam.member_id, body: { role: "member" } },
      ]);
    });
  });

  it.each([
    [403, "workspace_role_insufficient", "Your role in this company doesn't allow that."],
    [409, "workspace_last_owner", "A company needs at least one owner."],
    [404, "workspace_member_not_found", "That person is no longer in this company."],
    [403, "insufficient_scope", "Your sign-in does not have permission to do that."],
    [503, "persistence_unavailable", /./],
  ])("says why a change was refused (%i %s), and keeps the list", async (status, code, text) => {
    const { user, state } = setup("owner", [mia]);
    state.refuse = jsonResponse(status, { detail: code });
    await user.selectOptions(await screen.findByRole("combobox", { name: "Role of Mia" }), "admin");
    await user.click(screen.getByRole("button", { name: "Confirm making Mia an admin" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(text);
    expect(screen.getByRole("combobox", { name: "Role of Mia" })).toHaveValue("member");
  });

  it("says why the list could not be loaded", async () => {
    render(
      <MembersSection
        deps={{
          apiUrl: "http://api",
          getAccessToken: () => "t",
          onSessionEnded: vi.fn(),
          fetch: () => Promise.resolve(jsonResponse(403, { detail: "insufficient_scope" })),
        }}
        role="admin"
      />,
    );
    expect(await screen.findByRole("alert")).toHaveTextContent("does not have permission");
  });
});
