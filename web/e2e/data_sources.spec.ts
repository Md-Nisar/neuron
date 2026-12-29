import { createRequire } from "node:module";

import { expect, test, type Page } from "@playwright/test";

// DG-05.11: the company page's "Data" tab in the built app, in a browser. The API in this stack
// has no companies or Data Gateway, so their replies are served here, shaped as
// `src/neuron_agent/data_gateway/source_contract.py` defines them.
const API = "http://127.0.0.1:8000";
const AXE = createRequire(import.meta.url).resolve("axe-core/axe.min.js");
const ID = `ws_${"a".repeat(32)}`;

/** One company, and one database once it is connected. */
async function company(page: Page): Promise<string[]> {
  const sent: string[] = [];
  let state: string | null = null;
  let tables = {};
  const details = () => ({
    version: 1,
    place: { host: "db.example.com", port: 5432, dbname: "shop", username: "neuron_reader" },
    password_set: true,
    tables,
  });
  // The real API knows no company, and the app leaves one it is told it is not in.
  await page.route(`${API}/v1/**`, (route) => route.fulfill({ status: 503, json: {} }));
  await page.route(`${API}/v1/me/workspaces`, (route) =>
    route.fulfill({
      json: { workspaces: [{ workspace_id: "w1", name: "Acme", role: "owner" }] },
    }),
  );
  await page.route(`${API}/v1/workspace/members`, (route) =>
    route.fulfill({ json: { members: [] } }),
  );
  await page.route(`${API}/v1/workspace/data-sources**`, async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (request.method() === "OPTIONS") return route.fallback();
    if (request.method() !== "GET") {
      sent.push(`${request.method()} ${path.split("/").at(-1) ?? ""}`);
      if (path.endsWith("/tables")) ({ tables } = request.postDataJSON() as { tables: object });
      state = path.endsWith("/state") ? "on" : (state ?? "draft");
      return route.fulfill({ json: { status: "ok", source_id: ID, version: 1 } });
    }
    if (path.endsWith("/tables")) {
      const orders = {
        id: { type: "integer", text: false },
        region: { type: "text", text: true },
        a_very_long_column_name_that_does_not_fit_on_a_phone_at_all: { type: "text", text: true },
      };
      return route.fulfill({
        json: { status: "ok", tables: { "public.orders": orders }, unusable: [], truncated: false },
      });
    }
    const source = {
      source_id: ID,
      title: "Shop",
      state,
      details: details(),
      change_password: false,
    };
    return route.fulfill({
      json: { status: "ok", can_manage: true, sources: state === null ? [] : [source] },
    });
  });
  return sent;
}

async function accessible(page: Page): Promise<void> {
  await page.addScriptTag({ path: AXE });
  const found = await page.evaluate(async () => {
    // A button that was just enabled still fades in, and its contrast would be measured half way.
    await Promise.allSettled(document.getAnimations().map((animation) => animation.finished));
    const { axe } = window as unknown as {
      axe: { run: () => Promise<{ violations: { id: string; nodes: { html: string }[] }[] }> };
    };
    return (await axe.run()).violations.map(({ id, nodes }) => [id, nodes[0]?.html]);
  });
  expect(found).toEqual([]);
  // Nothing is wider than the screen.
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(0);
}

for (const [device, width] of [
  ["a desktop", 1280],
  ["a phone", 375],
] as const) {
  test(`a database is connected with the keyboard alone, on ${device}`, async ({ page }) => {
    await page.setViewportSize({ width, height: 812 });
    const sent = await company(page);
    await page.goto("/");
    await page.getByRole("button", { name: /sign in/i }).click();
    await page.locator("#username").fill(`data${Date.now().toString(36)}`);
    await page.locator("#login").click();
    if (width < 768) await page.getByRole("button", { name: "Open sidebar" }).click();
    await page.getByRole("combobox", { name: "Workspace" }).selectOption({ label: "Acme" });
    if (width < 768) await page.getByRole("button", { name: "Open sidebar" }).click();
    await page.getByRole("button", { name: "Company", exact: true }).click();

    await page.getByRole("tab", { name: "Data" }).press("Enter");
    await page.getByRole("button", { name: "Connect a database" }).press("Enter");
    await expect(page.getByRole("heading", { name: "Connect a database" })).toBeFocused();
    await page.keyboard.press("Tab");
    await page.keyboard.press("Enter"); // the script opens
    await expect(page.getByLabel("Script for a read-only login")).toBeVisible();
    await accessible(page);
    await page.getByLabel("Name").focus();
    for (const text of ["Shop", "db.example.com", "5432", "shop", "neuron_reader", "s3cret"]) {
      await page.keyboard.press("ControlOrMeta+A");
      await page.keyboard.type(text);
      await page.keyboard.press("Tab");
    }
    await page.getByRole("button", { name: "Test and save" }).press("Enter");

    await expect(page.getByRole("heading", { name: "Choose tables and columns" })).toBeFocused();
    await page.getByRole("checkbox", { name: /public.orders/ }).press("Space");
    await accessible(page);
    await page.getByRole("button", { name: "Save and turn on" }).press("Enter");
    await expect(page.getByRole("heading", { name: "Shop" })).toBeVisible();
    await accessible(page);
    expect(sent).toEqual(["POST data-sources", "PUT tables", "PUT state"]);

    await page.getByRole("button", { name: "Delete" }).press("Enter");
    await expect(page.getByRole("alertdialog", { name: "Delete Shop?" })).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(page.getByRole("button", { name: "Delete" })).toBeFocused();
  });
}

test("a person connects their own under Your data", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  const sent = await company(page);
  await page.goto("/");
  await page.getByRole("button", { name: /sign in/i }).click();
  await page.locator("#username").fill(`data${Date.now().toString(36)}`);
  await page.locator("#login").click();
  await page.getByRole("button", { name: "Open sidebar" }).click();
  await page.getByRole("button", { name: "Your data", exact: true }).click();

  await page.getByRole("button", { name: "Connect a database" }).click();
  await accessible(page);
  await page.getByLabel("Name").fill("Shop");
  await page.getByLabel("Host").fill("db.example.com");
  await page.getByLabel("Database", { exact: true }).fill("shop");
  await page.getByLabel("User", { exact: true }).fill("neuron_reader");
  await page.getByLabel("Password").fill("s3cret");
  await page.getByRole("button", { name: "Test and save" }).click();
  await page.getByRole("checkbox", { name: /public.orders/ }).check();
  await accessible(page);
  await page.getByRole("button", { name: "Save and turn on" }).click();
  await expect(page.getByRole("heading", { name: "Shop" })).toBeVisible();
  await accessible(page);
  expect(sent).toEqual(["POST data-sources", "PUT tables", "PUT state"]);
});
