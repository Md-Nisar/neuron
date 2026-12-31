import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { accessibilityViolations } from "@/test/axe";
import { jsonResponse } from "@/test/sse";

import { DataSection } from "./DataSection";

const ID = `ws_${"a".repeat(32)}`;
const PLACE = { host: "db.example.com", port: 5432, dbname: "shop", username: "neuron_reader" };
const TABLES = {
  "public.orders": {
    id: { type: "integer", text: false },
    region: { type: "text", text: true },
    note: { type: "text", text: true },
  },
  "public.staff": { salary: { type: "numeric", text: false } },
};
const source = (state: string, tables: unknown, version = 3) => ({
  source_id: ID,
  title: "Shop",
  state,
  details: { version, place: PLACE, password_set: true, tables },
  change_password: false,
});
const CHOSEN = {
  "public.orders": {
    id: { type: "integer", show: "shown" },
    region: { type: "varchar", show: "shown" }, // another type since
    note: { type: "text", show: "counted" },
  },
};

type Answer = (method: string, path: string) => Response | undefined;

/** The section, whose list is `sources` and whose other calls `answer` decides. */
function show(
  sources: unknown[],
  answer: Answer = () => undefined,
  company: string | undefined = "Acme",
) {
  const fetch = vi.fn<typeof globalThis.fetch>((input, init) => {
    const [method, path] = [init?.method ?? "GET", (input as URL).pathname];
    const reply = answer(method, path);
    if (reply !== undefined) return Promise.resolve(reply);
    if (path.endsWith("/tables") && method === "GET")
      return Promise.resolve(
        jsonResponse(200, {
          status: "ok",
          tables: TABLES,
          unusable: [{ name: "public.Big\u202eTable", why: "name" }],
          truncated: false,
        }),
      );
    if (method === "GET") return Promise.resolve(jsonResponse(200, { status: "ok", sources }));
    if (method === "DELETE") return Promise.resolve(new Response(null, { status: 204 }));
    return Promise.resolve(jsonResponse(200, { status: "ok", source_id: ID, version: 4 }));
  });
  const deps = {
    apiUrl: "http://api",
    getAccessToken: () => "t",
    onSessionEnded: vi.fn(),
    fetch,
    company,
  };
  const view = render(<DataSection deps={deps} />);
  /** The changes sent: method, last part of the path, and body. */
  const sent = () =>
    fetch.mock.calls
      .filter(([, init]) => init?.method !== "GET")
      .map(([input, init]) => [
        init?.method,
        (input as URL).pathname.split("/").at(-1),
        typeof init?.body === "string" ? (JSON.parse(init.body) as unknown) : null,
      ]);
  return { view, sent, user: userEvent.setup() };
}
const button = (name: string) => screen.getByRole("button", { name });
const box = (name: string | RegExp) => screen.getByLabelText<HTMLInputElement>(name);

async function fillIn(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByRole("button", { name: "Connect a database" }));
  await user.type(box("Name"), "Shop");
  await user.type(box("Host"), " db.example.com ");
  await user.type(box("Database"), "shop");
  await user.type(box("Password"), "s3cret");
}

describe("connecting a database", () => {
  it("reminds who manages it to change a password that someone who left knows", async () => {
    const reminder = /no longer manages it here. Change the password/;
    const { view } = show([source("on", CHOSEN)]);
    await screen.findByRole("button", { name: "Connection" });
    expect(screen.queryByText(reminder)).toBeNull();
    view.unmount();
    show([{ ...source("on", CHOSEN), change_password: true }]);
    expect(await screen.findByText(reminder)).toBeInTheDocument();
  });

  it("speaks of one person in a personal workspace", async () => {
    const fetch = vi.fn<typeof globalThis.fetch>((input, init) =>
      Promise.resolve(
        init?.method === "POST"
          ? jsonResponse(201, { status: "ok", source_id: ID, version: 1 })
          : (input as URL).pathname.endsWith("/tables")
            ? jsonResponse(200, { status: "ok", tables: TABLES, unusable: [], truncated: false })
            : jsonResponse(200, { status: "ok", sources: [source("on", CHOSEN)] }),
      ),
    );
    const deps = { apiUrl: "http://a", getAccessToken: () => "t", onSessionEnded: vi.fn(), fetch };
    const { container } = render(<DataSection deps={deps} />);
    const user = userEvent.setup();
    expect(await screen.findByText("It can be asked.")).toBeInTheDocument();
    expect(screen.getByText(/Nobody else can ask it/)).toBeInTheDocument();
    expect(container).not.toHaveTextContent(/company|people here/i);
    await fillIn(user);
    expect(container).not.toHaveTextContent(/company|everyone/i);
    await user.click(button("Test and save"));
    await screen.findByRole("heading", { name: "Choose tables and columns" });
    expect(container).toHaveTextContent(/You and the AI provider can see/);
    expect(container).not.toHaveTextContent(/company|everyone/i);
  });

  it("goes from the login to the columns to turned on", async () => {
    const { view, sent, user } = show([]);
    await fillIn(user);
    expect(screen.getByText(/Everyone in this company sees the same data/)).toBeInTheDocument();
    expect(screen.getByText(/sends the AI provider the question/)).toBeInTheDocument();
    expect(box("Script for a read-only login").value).toContain("CREATE ROLE neuron_reader");
    expect(await accessibilityViolations(view.container)).toEqual([]);
    await user.click(button("Test and save"));

    const heading = await screen.findByRole("heading", { name: "Choose tables and columns" });
    expect(heading).toHaveFocus();
    await user.click(await screen.findByRole("checkbox", { name: /public.orders/ }));
    // Text starts hidden, a number shown.
    expect(screen.getByRole("combobox", { name: /^id/ })).toHaveValue("shown");
    expect(screen.getByRole("combobox", { name: /^note/ })).toHaveValue("hidden");
    await user.selectOptions(screen.getByRole("combobox", { name: /^region/ }), "Only counted");
    await user.selectOptions(
      screen.getByRole("combobox", { name: /^note/ }),
      "Shown, with a value list",
    );
    expect(
      within(screen.getByRole("combobox", { name: /^id/ })).queryByRole("option", { name: /list/ }),
    ).toBeNull(); // not text
    expect(screen.getByText(/gets every value of that column with each question/)).toBeVisible();
    expect(await accessibilityViolations(view.container)).toEqual([]);
    await user.click(button("Save and turn on"));
    await screen.findByRole("button", { name: "Connect a database" });

    expect(sent()).toEqual([
      ["POST", "data-sources", { title: "Shop", place: PLACE, password: "s3cret" }],
      [
        "PUT",
        "tables",
        {
          version: 4,
          tables: {
            "public.orders": {
              id: { type: "integer", show: "shown" },
              region: { type: "text", show: "counted" },
              note: { type: "text", show: "listed" },
            },
          },
        },
      ],
      ["PUT", "state", { version: 4, on: true }],
    ]);
  });

  it("empties the password as it is sent, and says what to do after a failure", async () => {
    const { user } = show([], (method) =>
      method === "POST" ? jsonResponse(422, { detail: "data_source_login_can_write" }) : undefined,
    );
    await fillIn(user);
    await user.click(button("Test and save"));
    expect(await screen.findByRole("alert")).toHaveTextContent(/Make a read-only login/);
    expect(box("Password")).toHaveValue("");
    expect(box("Host")).toHaveValue(" db.example.com ");
  });

  it("cannot be cancelled while it is sent, as the server would save it", async () => {
    let answer: (reply: Response) => void = () => undefined;
    const fetch = vi.fn<typeof globalThis.fetch>((_, init) =>
      init?.method === "POST"
        ? new Promise((resolve) => (answer = resolve))
        : Promise.resolve(jsonResponse(200, { status: "ok", sources: [] })),
    );
    const deps = { apiUrl: "http://a", getAccessToken: () => "t", onSessionEnded: vi.fn(), fetch };
    render(<DataSection deps={deps} />);
    const user = userEvent.setup();
    await fillIn(user);
    await user.click(button("Test and save"));
    expect(button("Cancel")).toBeDisabled();
    answer(jsonResponse(422, { detail: "data_source_unreachable" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/could not be reached/);
    expect(button("Cancel")).toBeEnabled();
  });

  it("only tries to turn it on again when the columns were saved", async () => {
    let version = 3;
    let refuse = true;
    const { sent, user } = show([source("off", CHOSEN)], (method, path) => {
      if (method !== "PUT") return undefined;
      if (path.endsWith("/state") && refuse) {
        refuse = false;
        return jsonResponse(503, { detail: "data_sources_unavailable" });
      }
      version += 1;
      return jsonResponse(200, { status: "ok", source_id: ID, version });
    });
    await user.click(await screen.findByRole("button", { name: "Tables and columns" }));
    await user.click(await screen.findByRole("button", { name: "Save and turn on" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/not answering/);
    await user.click(button("Save and turn on"));
    await screen.findByRole("button", { name: "Connect a database" });
    const versions = sent().map(([, , body]) => (body as { version: number }).version);
    expect(versions).toEqual([3, 4, 4, 5]);
  });
});

describe("a connected database", () => {
  it("keeps the choices, but hides a column whose type has changed", async () => {
    const { user } = show([source("on", CHOSEN)]);
    await user.click(await screen.findByRole("button", { name: "Tables and columns" }));
    expect(await screen.findByRole("combobox", { name: /^id/ })).toHaveValue("shown");
    expect(screen.getByRole("combobox", { name: /^note/ })).toHaveValue("counted");
    expect(screen.getByRole("combobox", { name: /^region/ })).toHaveValue("hidden");
    expect(screen.getByRole("checkbox", { name: /public.staff/ })).not.toBeChecked();
    // Ticked again, a table comes back as it was chosen, not as it starts.
    await user.click(screen.getByRole("checkbox", { name: /public.orders/ }));
    await user.click(screen.getByRole("checkbox", { name: /public.orders/ }));
    expect(screen.getByRole("combobox", { name: /^note/ })).toHaveValue("counted");
    expect(screen.getByRole("combobox", { name: /^region/ })).toHaveValue("hidden");
    expect(screen.queryByText(/\u202e/)).toBeNull(); // hidden characters are marked
  });

  it("sends only what changed in the connection", async () => {
    const { sent, user } = show([source("on", CHOSEN)]);
    await user.click(await screen.findByRole("button", { name: "Connection" }));
    expect(box("Password")).toHaveValue("");
    await user.clear(box("Name"));
    await user.type(box("Name"), "Store");
    await user.click(button("Save"));
    await waitFor(() => {
      expect(sent()).toEqual([["PATCH", ID, { version: 3, title: "Store" }]]);
    });
  });

  it("asks before turning it off and before deleting it", async () => {
    const { view, sent, user } = show([source("on", CHOSEN)]);
    await user.click(await screen.findByRole("button", { name: "Turn off" }));
    await user.click(
      within(screen.getByRole("alertdialog")).getByRole("button", { name: "Cancel" }),
    );
    expect(sent()).toEqual([]);
    await user.click(button("Turn off"));
    await user.click(
      within(screen.getByRole("alertdialog")).getByRole("button", { name: "Turn off" }),
    );
    await user.click(await screen.findByRole("button", { name: "Delete" }));
    expect(screen.getByRole("alertdialog")).toHaveTextContent("Delete Shop?");
    await user.click(
      within(screen.getByRole("alertdialog")).getByRole("button", { name: "Delete database" }),
    );
    await waitFor(() => {
      expect(sent()).toEqual([
        ["PUT", "state", { version: 3, on: false }],
        ["DELETE", ID, null],
      ]);
    });
    expect(await accessibilityViolations(view.container)).toEqual([]);
  });

  it("cannot be turned on before a table is chosen", async () => {
    show([source("draft", {})]);
    expect(await screen.findByText("Not finished")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Turn on" })).toBeNull();
  });
});
