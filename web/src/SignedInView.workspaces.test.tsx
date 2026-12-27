import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { SignedInView } from "@/SignedInView";
import { rememberWorkspace } from "@/features/workspaces/api";
import { accessibilityViolations } from "@/test/axe";
import { fakeApi, memory, thread } from "@/test/dataApi";
import { controlledStream, frame, jsonResponse, sseResponse } from "@/test/sse";

const ACME = "0a000000-0000-4000-8000-00000000000a";
const RUN = "5a7f2c10-1b2c-4d3e-8f90-a1b2c3d4e5f6";

/** The API of someone with a personal workspace and one company, each with its own data. */
function setup(
  workspaces: unknown = [{ workspace_id: ACME, name: "Acme\u202E Ltd", role: "member" }],
  list: Response | Promise<Response> | null = null,
) {
  const personal = fakeApi({
    memories: [memory(1, "likes tea")],
    threads: [{ ...thread(1, 2), title: "holiday plans" }],
  });
  const company = fakeApi({ memories: [], threads: [{ ...thread(2, 2), title: "budget" }] });
  const state = {
    gone: false,
    demoted: false,
    wait: null as Promise<Response> | null,
    left: 0,
    joins: [] as unknown[],
    join: jsonResponse(200, { workspace_id: ACME, name: "Acme", role: "member" }) as
      Response | Promise<Response>,
    leave: null as Promise<Response> | null,
    lastOwner: false,
    deletions: [] as unknown[],
    list: null as Response | Promise<Response> | null, // the next answer to the list of companies
    deletion: jsonResponse(202, { deletes_after: "2027-01-23T10:00:00Z" }),
  };
  const stream = controlledStream();
  const seen: { path: string; workspace: string | null; signal: AbortSignal | null }[] = [];
  const fetchMock = vi.fn<typeof fetch>((input, init) => {
    const url = new URL(input instanceof URL ? input.href : (input as string));
    const workspace = new Headers(init?.headers).get("X-Workspace-Id");
    seen.push({ path: url.pathname, workspace, signal: init?.signal ?? null });
    if (url.pathname === "/v1/me/workspaces" && state.list !== null) {
      const once = state.list;
      state.list = null;
      return Promise.resolve(once);
    }
    if (url.pathname === "/v1/me/workspaces") {
      return Promise.resolve(
        workspaces === null
          ? jsonResponse(403, { detail: "insufficient_scope" })
          : jsonResponse(200, { workspaces }),
      );
    }
    if (url.pathname === "/v1/workspace/invitations/accept") {
      state.joins.push(JSON.parse(init?.body as string));
      return Promise.resolve(state.join);
    }
    if (workspace !== null && state.wait !== null) return state.wait;
    if (workspace !== null && state.gone)
      return Promise.resolve(jsonResponse(404, { detail: "workspace_not_found" }));
    if (workspace !== null && state.demoted && url.pathname.startsWith("/v1/workspace/"))
      return Promise.resolve(jsonResponse(403, { detail: "workspace_role_insufficient" }));
    if (url.pathname === "/v1/workspace/members/me") {
      if (state.lastOwner)
        return Promise.resolve(jsonResponse(409, { detail: "workspace_last_owner" }));
      if (state.leave !== null) return state.leave;
      state.left += 1;
      return Promise.resolve(new Response(null, { status: 204 }));
    }
    if (url.pathname === "/v1/workspace/deletion") {
      state.deletions.push([workspace, JSON.parse(init?.body as string)]);
      return Promise.resolve(state.deletion);
    }
    if (url.pathname === "/v1/workspace/members")
      return Promise.resolve(jsonResponse(200, { members: [] }));
    if (url.pathname === "/v1/agent/stream") return Promise.resolve(sseResponse(stream.stream));
    return (workspace === ACME ? company : personal).fetch(input, init);
  });
  vi.stubGlobal("fetch", fetchMock);
  if (list !== null) state.list = list;
  const page = () => (
    <SignedInView
      auth={{
        displayName: "alice",
        getAccessToken: () => "tok-1",
        sessionEnded: vi.fn(),
        signOut: vi.fn(),
      }}
      apiUrl="http://127.0.0.1:8000"
      maxChars={12_000}
    />
  );
  const view = render(page());
  /** A new access token: the app renders with new functions, and asks for the list again. */
  const renew = () => {
    view.rerender(page());
  };
  return { view, seen, state, stream, renew, user: userEvent.setup() };
}

function deferred() {
  let resolve!: (response: Response) => void;
  const promise = new Promise<Response>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}

const switcher = () => screen.findByRole("combobox", { name: "Workspace" });

afterEach(() => {
  sessionStorage.clear();
  window.history.replaceState(null, "", "/");
  vi.unstubAllGlobals();
});

describe("switching workspace", () => {
  it.each([[[]], [null], [[{ workspace_id: "a\nb", name: "x", role: "member" }]]])(
    "shows no switcher without a usable list of companies (%j)",
    async (workspaces) => {
      const { seen } = setup(workspaces);
      expect(await screen.findByText("holiday plans")).toBeInTheDocument();
      expect(screen.queryByRole("combobox", { name: "Workspace" })).toBeNull();
      expect(seen.every((call) => call.workspace === null)).toBe(true);
    },
  );

  it("says where connected data and company documents work, to those who can use both", async () => {
    const company = { workspace_id: ACME, name: "Acme", role: "member" };
    const { user } = setup(
      undefined,
      jsonResponse(200, { workspaces: [company], connected_data: true }),
    );
    expect(await screen.findByText(/Connected data works here/)).toBeInTheDocument();
    await user.selectOptions(await switcher(), "Acme");
    expect(await screen.findByText(/Connected data works only in Personal/)).toBeInTheDocument();
  });

  it("does not mention connected data to someone who cannot use it", async () => {
    setup();
    await switcher();
    expect(screen.queryByText(/Connected data/)).toBeNull();
  });

  it("waits for Enter when a key chose the company in a closed list", async () => {
    const { seen, user } = setup();
    const list = await switcher();
    list.focus();
    fireEvent.keyDown(list, { key: "ArrowDown" });
    fireEvent.change(list, { target: { value: ACME } });
    expect(screen.getByText("Press Enter to switch.")).toBeInTheDocument();
    expect(seen.every((call) => call.workspace === null)).toBe(true);
    fireEvent.blur(list);
    expect(list).toHaveValue("");

    fireEvent.keyDown(list, { key: "ArrowDown" });
    fireEvent.change(list, { target: { value: ACME } });
    await user.type(list, "{Enter}", { skipClick: true });
    expect(await screen.findByText("budget")).toBeInTheDocument();
  });

  it("says so when the companies cannot be loaded, and asks again", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      setup(undefined, jsonResponse(503, { detail: "persistence_unavailable" }));
      expect(await screen.findByText(/companies could not be loaded/)).toBeInTheDocument();
      await act(() => vi.advanceTimersByTimeAsync(5_000));
      expect(await switcher()).toBeInTheDocument();
      expect(screen.queryByText(/companies could not be loaded/)).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  it("waits as long as the server asks before asking again", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const busy = jsonResponse(429, { detail: "rate_limited" }, { "Retry-After": "30" });
      const { seen } = setup(undefined, busy);
      expect(await screen.findByText(/companies could not be loaded/)).toBeInTheDocument();
      const asked = () => seen.filter((call) => call.path === "/v1/me/workspaces").length;
      await act(() => vi.advanceTimersByTimeAsync(20_000));
      expect(asked()).toBe(1);
      await act(() => vi.advanceTimersByTimeAsync(11_000));
      expect(asked()).toBe(2);
    } finally {
      vi.useRealTimers();
    }
  });

  it("stays in a company that a new list leaves out, until a request is refused", async () => {
    const { state, renew, seen, user } = setup();
    await user.selectOptions(await switcher(), ACME);
    await screen.findByText("budget");
    state.list = jsonResponse(200, { workspaces: [] });
    const before = seen.length;
    renew();
    await waitFor(() => {
      expect(seen.slice(before).some((call) => call.path === "/v1/me/workspaces")).toBe(true);
    });
    await act(() => new Promise((done) => setTimeout(done, 20)));
    expect(await switcher()).toHaveValue(ACME);
    expect(screen.getByText("budget")).toBeInTheDocument();
  });

  it("keeps a company joined while an older list was on its way", async () => {
    window.history.replaceState(null, "", "/#join=abc");
    const late = deferred();
    const { user } = setup(undefined, late.promise);
    await user.type(await screen.findByLabelText(/Your name/), "Mia");
    await user.click(screen.getByRole("button", { name: "Join company" }));
    expect(await screen.findByText("budget")).toBeInTheDocument();
    late.resolve(jsonResponse(200, { workspaces: [] }));
    await user.selectOptions(await switcher(), "");
    expect(await screen.findByText("holiday plans")).toBeInTheDocument();
    expect(screen.getByRole("option", { name: /Acme/ })).toBeInTheDocument();
  });

  it("no longer says that access was lost once the person has joined again", async () => {
    const { state, user } = setup();
    await user.selectOptions(await switcher(), ACME);
    await screen.findByText("budget");
    state.gone = true;
    await user.click(screen.getByRole("button", { name: "Your data" }));
    await screen.findByText(/You no longer have access to Acme/);
    state.gone = false;
    act(() => {
      window.location.hash = "#join=abc";
      window.dispatchEvent(new HashChangeEvent("hashchange"));
    });
    await user.type(await screen.findByLabelText(/Your name/), "Mia");
    await user.click(screen.getByRole("button", { name: "Join company" }));
    expect(await screen.findByText("budget")).toBeInTheDocument();
    expect(screen.queryByText(/You no longer have access/)).toBeNull();
  });

  it("takes up a new role, without losing the page, when the list is read again", async () => {
    const { state, renew, user } = setup();
    await user.selectOptions(await switcher(), ACME);
    await user.type(await screen.findByRole("textbox", { name: "Message" }), "half a thought");
    const asAdmin = () =>
      jsonResponse(200, { workspaces: [{ workspace_id: ACME, name: "Acme", role: "admin" }] });
    state.list = asAdmin();
    renew();
    await screen.findByText("Your role in Acme is now Admin.");
    state.list = asAdmin(); // read again as the Company page opens
    await user.click(await screen.findByRole("button", { name: "Company" }));
    expect(await screen.findByRole("tab", { name: "People" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Chat" }));
    expect(screen.getByRole("textbox", { name: "Message" })).toHaveValue("half a thought");
  });

  it("takes up a new role, and says so, when the person opens the Company page", async () => {
    const { state, user } = setup();
    await user.selectOptions(await switcher(), ACME);
    await screen.findByText("budget");
    state.list = jsonResponse(200, {
      workspaces: [{ workspace_id: ACME, name: "Acme", role: "admin" }],
    });
    await user.click(screen.getByRole("button", { name: "Company" }));
    expect(await screen.findByRole("tab", { name: "People" })).toBeInTheDocument();
    expect(screen.getByText("Your role in Acme is now Admin.")).toBeInTheDocument();
  });

  it("takes up a lower role, and says so, as soon as the server refuses the old one", async () => {
    const { state, seen, user } = setup([{ workspace_id: ACME, name: "Acme", role: "admin" }]);
    await user.selectOptions(await switcher(), ACME);
    await user.click(await screen.findByRole("button", { name: "Company" }));
    await screen.findByRole("tab", { name: "Invitations" });
    state.demoted = true;
    state.list = jsonResponse(200, {
      workspaces: [{ workspace_id: ACME, name: "Acme", role: "member" }],
    });
    await user.click(screen.getByRole("tab", { name: "Invitations" }));
    expect(await screen.findByText("Your role in Acme is now Member.")).toBeInTheDocument();
    expect(screen.getByText(/Your role: Member/)).toBeInTheDocument();
    expect(screen.queryByRole("tab")).toBeNull();
    // At sign-in, on opening the Company page, and after the refusal.
    expect(seen.filter((call) => call.path === "/v1/me/workspaces")).toHaveLength(3);
  });

  it("opens the company again after a reload, and shows nothing of another place first", async () => {
    const first = setup();
    await first.user.selectOptions(await switcher(), ACME);
    await screen.findByText("budget");
    first.view.unmount();

    const list = deferred();
    const { seen } = setup(undefined, list.promise);
    expect(screen.getByText("Opening your company…")).toBeInTheDocument();
    expect(screen.queryByRole("textbox", { name: "Message" })).toBeNull();
    list.resolve(
      jsonResponse(200, { workspaces: [{ workspace_id: ACME, name: "Acme", role: "member" }] }),
    );
    expect(await screen.findByText("budget")).toBeInTheDocument();
    expect(await switcher()).toHaveValue(ACME);
    expect(seen.filter((c) => c.path === "/v1/me/threads").every((c) => c.workspace === ACME)).toBe(
      true,
    );
    expect(document.title).toBe("Acme | neuron");
  });

  it("opens the personal workspace when the last company is not theirs, or after sign-out", async () => {
    rememberWorkspace("0b000000-0000-4000-8000-00000000000b");
    const { user } = setup();
    expect(await screen.findByText("holiday plans")).toBeInTheDocument();
    expect(sessionStorage).toHaveLength(0);
    await user.selectOptions(await switcher(), ACME);
    expect(sessionStorage).toHaveLength(1);
    await user.click(screen.getByRole("button", { name: "Sign out" }));
    expect(sessionStorage).toHaveLength(0);
  });

  it("does not wait for ever for the list after a reload", async () => {
    rememberWorkspace(ACME);
    setup(undefined, jsonResponse(503, { detail: "persistence_unavailable" }));
    expect(await screen.findByText("holiday plans")).toBeInTheDocument();
  });

  it("shows where you are, and sends every request there", async () => {
    const { view, seen, user } = setup();
    expect(await switcher()).toHaveValue("");
    expect(screen.getByRole("option", { name: "Personal", selected: true })).toBeInTheDocument();
    const before = seen.length;

    await user.selectOptions(await switcher(), ACME);
    expect(await screen.findByText("budget")).toBeInTheDocument();
    expect(screen.queryByText("holiday plans")).toBeNull();
    expect(await switcher()).toHaveValue(ACME);
    expect(await switcher()).toHaveFocus();
    // Its name is shown as text, with the character that would reorder it marked.
    expect(document.body.textContent).not.toContain("\u202E");
    const status = screen.getAllByRole("status").map((node) => node.textContent);
    expect(status.some((text) => text.startsWith("Workspace: Acme"))).toBe(true);

    await user.click(screen.getByRole("button", { name: "Your data" }));
    expect(await screen.findByText(/This covers only this workspace: Acme/)).toBeInTheDocument();
    expect(screen.queryByText("likes tea")).toBeNull();
    await user.click(screen.getByRole("button", { name: "Knowledge" }));
    await waitFor(() => {
      expect(seen.slice(before).some((call) => call.path === "/v1/me/memories")).toBe(true);
    });
    expect(seen.slice(before).every((call) => call.workspace === ACME)).toBe(true);
    expect(await accessibilityViolations(view.container)).toEqual([]);

    await user.selectOptions(await switcher(), "");
    expect(await screen.findByText("holiday plans")).toBeInTheDocument();
    expect(seen.at(-1)?.workspace).toBeNull();
  });

  it("clears the chat, keeps the draft where it was written, and stops a reply still arriving", async () => {
    const { seen, stream, user } = setup();
    const box = () => screen.getByRole("textbox", { name: "Message" });
    await switcher();
    await user.click(box());
    await user.paste("my private question");
    await user.click(screen.getByRole("button", { name: "Send" }));
    act(() => {
      stream.push(
        frame("run_started", { request_id: "r", thread_id: thread(1, 0).thread_id, run_id: RUN }),
      );
      stream.push(frame("token", { text: "a private answer" }));
    });
    expect(await screen.findByText("a private answer")).toBeInTheDocument();
    await user.click(box());
    await user.paste("half a thought");

    await user.selectOptions(await switcher(), ACME);
    await screen.findByText("budget");
    for (const text of ["my private question", "a private answer"])
      expect(screen.queryByText(text)).toBeNull();
    expect(box()).toHaveValue("");
    expect(seen.find((call) => call.path === "/v1/agent/stream")?.signal?.aborted).toBe(true);

    await user.type(box(), "for Acme");
    await user.selectOptions(await switcher(), "");
    await screen.findByText("holiday plans");
    expect(box()).toHaveValue("half a thought");
    await user.selectOptions(await switcher(), ACME);
    await screen.findByText("budget");
    expect(box()).toHaveValue("for Acme");
  });

  it("sends a question asked in a company to that company", async () => {
    const { seen, user } = setup();
    await user.selectOptions(await switcher(), ACME);
    await screen.findByText("budget");
    await user.click(screen.getByRole("textbox", { name: "Message" }));
    await user.paste("a company question");
    await user.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => {
      expect(seen.find((call) => call.path === "/v1/agent/stream")?.workspace).toBe(ACME);
    });
  });

  it("does not move someone who has switched on when an old answer reports a loss", async () => {
    const other = "0b000000-0000-4000-8000-00000000000b";
    const { seen, state, user } = setup([
      { workspace_id: ACME, name: "Acme", role: "member" },
      { workspace_id: other, name: "Globex", role: "member" },
    ]);
    await user.selectOptions(await switcher(), ACME);
    await screen.findByText("budget");
    const late = deferred();
    state.wait = late.promise;
    await user.click(screen.getByRole("button", { name: "Your data" }));
    await waitFor(() => {
      expect(seen.at(-1)?.workspace).toBe(ACME);
    });
    state.wait = null;
    await user.selectOptions(await switcher(), other);
    late.resolve(jsonResponse(404, { detail: "workspace_not_found" }));

    expect(await screen.findByText(/You no longer have access to Acme/)).toBeInTheDocument();
    expect(screen.queryByText(/You are in your personal/)).toBeNull();
    expect(await switcher()).toHaveValue(other);
  });

  it("says what the company keeps when a person erases their data there", async () => {
    const { user } = setup();
    await user.click(await screen.findByRole("button", { name: "Your data" }));
    expect(screen.queryByText(/stay with the company/)).toBeNull();
    await user.selectOptions(await switcher(), ACME);
    await user.click(await screen.findByRole("button", { name: "Your data" }));
    expect(screen.getByText(/bases you shared here.*stay with the company/)).toBeInTheDocument();
  });

  it("goes back to the personal workspace, and says so, when access ends", async () => {
    const { state, user } = setup();
    await user.selectOptions(await switcher(), ACME);
    await screen.findByText("budget");
    state.gone = true;
    await user.click(screen.getByRole("button", { name: "Your data" }));

    expect(await screen.findByText(/You no longer have access to Acme/)).toHaveTextContent(
      "You are in your personal workspace.",
    );
    expect(await screen.findByText("holiday plans")).toBeInTheDocument();
    expect(screen.queryByText("budget")).toBeNull();
    expect(screen.queryByRole("option", { name: /Acme/ })).toBeNull();
  });

  it("shows a company's page only there; a plain member sees no list but may leave", async () => {
    const { view, seen, state, user } = setup();
    await switcher();
    expect(screen.queryByRole("button", { name: "Company" })).toBeNull();
    await user.selectOptions(await switcher(), ACME);
    await user.click(await screen.findByRole("button", { name: "Company" }));
    expect(screen.getByText(/Your role: Member/)).toBeInTheDocument();
    expect(await accessibilityViolations(view.container)).toEqual([]);

    expect(screen.queryByText(/deleted after 30 days/)).toBeNull();
    await user.click(screen.getByRole("button", { name: "Leave company" }));
    // What it means is said before the click that does it.
    expect(screen.getByText(/deleted after 30 days/)).toHaveRole("status");
    expect(state.left).toBe(0);
    await user.click(screen.getByRole("button", { name: "Confirm leaving" }));
    expect(await screen.findByText("holiday plans")).toBeInTheDocument();
    expect(state.left).toBe(1);
    expect(screen.queryByRole("option", { name: /Acme/ })).toBeNull();
    expect(screen.queryByText(/You no longer have access/)).toBeNull();
    expect(seen.some((call) => call.path === "/v1/workspace/members")).toBe(false);
  });

  it("says why the last owner cannot leave", async () => {
    const { state, user } = setup([{ workspace_id: ACME, name: "Acme", role: "owner" }]);
    state.lastOwner = true;
    await user.selectOptions(await switcher(), ACME);
    await user.click(await screen.findByRole("button", { name: "Company" }));
    await user.click(screen.getByRole("tab", { name: "Settings" }));
    await user.click(screen.getByRole("button", { name: "Leave company" }));
    await user.click(screen.getByRole("button", { name: "Confirm leaving" }));
    expect(await screen.findByText(/A company needs at least one owner/)).toBeInTheDocument();
    expect(await switcher()).toHaveValue(ACME);
  });

  it("lets an owner close the company by typing its name, and takes them home", async () => {
    // The name holds a hidden character, shown and typed as a marker; the server gets the name.
    const name = "Acme\u202E Ltd";
    const { view, state, user } = setup([{ workspace_id: ACME, name, role: "owner" }]);
    await user.selectOptions(await switcher(), ACME);
    await user.click(await screen.findByRole("button", { name: "Company" }));
    await user.click(screen.getByRole("tab", { name: "Settings" }));
    expect(await accessibilityViolations(view.container)).toEqual([]);
    expect(screen.getByText(/Personal workspaces stay as they are/)).toBeInTheDocument();
    const button = screen.getByRole("button", { name: "Delete this company" });
    const box = screen.getByRole("textbox", { name: /to confirm/ });
    await user.type(box, "Acme");
    expect(button).toBeDisabled();
    await user.type(box, "[[U+202E] Ltd");
    state.deletion = jsonResponse(503, { detail: "persistence_error" });
    await user.click(button);
    const card = screen.getByRole("region", { name: "Delete this company" });
    expect(await within(card).findByRole("alert")).toBeInTheDocument();
    expect(await switcher()).toHaveValue(ACME);

    state.deletion = jsonResponse(202, { deletes_after: "2027-01-23T10:00:00Z" });
    await user.click(button);
    expect(await screen.findByText("holiday plans")).toBeInTheDocument();
    expect(state.deletions).toEqual([
      [ACME, { name }],
      [ACME, { name }],
    ]);
    expect(screen.queryByRole("option", { name: /Acme/ })).toBeNull();
  });

  it("offers deletion to owners only", async () => {
    const { user } = setup([{ workspace_id: ACME, name: "Acme", role: "admin" }]);
    await user.selectOptions(await switcher(), ACME);
    await user.click(await screen.findByRole("button", { name: "Company" }));
    await user.click(screen.getByRole("tab", { name: "Settings" }));
    expect(screen.getByRole("button", { name: "Leave company" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Delete this company" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Download company data" })).toBeNull();
  });

  it("joins with a link only after the person confirms, then goes there", async () => {
    window.history.replaceState(null, "", "/#join=abc-DEF_123");
    const { view, seen, state, user } = setup([]);
    const dialog = await screen.findByRole("dialog", { name: "Join a company" });
    expect(await accessibilityViolations(view.baseElement)).toEqual([]);
    expect(state.joins).toEqual([]);
    await user.click(within(dialog).getByRole("button", { name: "Join company" }));
    expect(within(dialog).getByRole("alert")).toHaveTextContent("Use 1 to 100");
    expect(state.joins).toEqual([]);
    const field = within(dialog).getByLabelText(/Your name/);
    expect(field).toHaveFocus();
    expect(field).toBeInvalid();
    expect(field).toHaveAccessibleDescription(/Use 1 to 100/);
    await user.type(field, "M");
    expect(within(dialog).queryByRole("alert")).toBeNull();
    await user.clear(field);

    await user.type(within(dialog).getByLabelText(/Your name/), " Mia ");
    await user.click(within(dialog).getByRole("button", { name: "Join company" }));
    expect(await screen.findByText("budget")).toBeInTheDocument();
    expect(state.joins).toEqual([{ token: "abc-DEF_123", display_name: "Mia" }]);
    expect(await switcher()).toHaveValue(ACME);
    expect(window.location.hash).toBe("");
    // The token is in the body only.
    expect(seen.some((call) => call.path.includes("abc-DEF_123"))).toBe(false);
  });

  it.each([
    [404, "workspace_invitation_not_found", /no longer works/],
    [409, "workspace_already_member", /already in this company/],
    [422, "invalid", /Use 1 to 100/],
  ])("says why a link was refused (%i), and stays put", async (status, detail, text) => {
    window.history.replaceState(null, "", "/#join=abc");
    const { state, user } = setup([]);
    state.join = jsonResponse(status, { detail });
    await user.type(await screen.findByLabelText(/Your name/), "Mia");
    await user.click(screen.getByRole("button", { name: "Join company" }));
    expect(await screen.findByText(text)).toBeInTheDocument();
    const refusedName = String(status === 422);
    expect(screen.getByLabelText(/Your name/)).toHaveAttribute("aria-invalid", refusedName);
    await user.click(screen.getByRole("button", { name: "Not now" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(window.location.hash).toBe("");
    expect(await screen.findByText("holiday plans")).toBeInTheDocument();
  });

  it("notices a link opened while the app is on screen, and ignores other fragments", async () => {
    setup([]);
    await screen.findByText("holiday plans");
    for (const hash of ["#other", "#join=", "#join=<b>"]) {
      act(() => {
        window.location.hash = hash;
        window.dispatchEvent(new HashChangeEvent("hashchange"));
      });
      expect(screen.queryByRole("dialog")).toBeNull();
    }
    act(() => {
      window.location.hash = "#join=abc";
      window.dispatchEvent(new HashChangeEvent("hashchange"));
    });
    expect(screen.getByRole("dialog", { name: "Join a company" })).toBeInTheDocument();
  });

  it("keeps a second link that is opened while the first is being used", async () => {
    window.history.replaceState(null, "", "/#join=first");
    const { state, user } = setup([]);
    const answer = deferred();
    state.join = answer.promise;
    await user.type(await screen.findByLabelText(/Your name/), "Mia");
    await user.click(screen.getByRole("button", { name: "Join company" }));
    act(() => {
      window.location.hash = "#join=second";
      window.dispatchEvent(new HashChangeEvent("hashchange"));
    });
    answer.resolve(jsonResponse(200, { workspace_id: ACME, name: "Acme", role: "member" }));
    expect(await screen.findByText("budget")).toBeInTheDocument();
    expect(screen.getByRole("dialog", { name: "Join a company" })).toBeInTheDocument();
    expect(window.location.hash).toBe("#join=second");
  });

  it("stays where a person switched to when their leaving is confirmed late", async () => {
    const other = "0b000000-0000-4000-8000-00000000000b";
    const { state, user } = setup([
      { workspace_id: ACME, name: "Acme", role: "member" },
      { workspace_id: other, name: "Bolt", role: "member" },
    ]);
    await user.selectOptions(await switcher(), ACME);
    await user.click(await screen.findByRole("button", { name: "Company" }));
    const answer = deferred();
    state.leave = answer.promise;
    await user.click(screen.getByRole("button", { name: "Leave company" }));
    await user.click(screen.getByRole("button", { name: "Confirm leaving" }));
    await user.selectOptions(await switcher(), other);
    answer.resolve(new Response(null, { status: 204 }));
    await waitFor(() => {
      expect(screen.queryByRole("option", { name: "Acme" })).toBeNull();
    });
    expect(await switcher()).toHaveValue(other);
  });
});
