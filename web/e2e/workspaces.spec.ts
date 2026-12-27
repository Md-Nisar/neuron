import { execFileSync } from "node:child_process";
import { createRequire } from "node:module";
import { resolve } from "node:path";

import { expect, test, type Browser, type Page } from "@playwright/test";

import { API_ENV } from "../playwright.knowledge.config";

// Run with `playwright.knowledge.config.ts`: companies need Postgres and `setup`.

const AXE = createRequire(import.meta.url).resolve("axe-core/axe.min.js");
const ROOT = resolve(import.meta.dirname, "../..");

/** The operator's commands: nobody can create a company, or open a closed one, from the app. */
function operator(...args: string[]): string {
  const command = ["-m", "neuron_agent.persistence.cli", "workspace", ...args];
  const env = { ...process.env, ...API_ENV };
  return execFileSync(".venv/bin/python", command, { cwd: ROOT, env, encoding: "utf8" });
}

/** A new company; returns its ID. */
function createCompany(name: string, owner: string): string {
  const people = ["--owner-subject", owner, "--owner-name", "Olga"];
  const id = /workspace created: (\S+)/.exec(operator("create", "--name", name, ...people))?.[1];
  if (id === undefined) throw new Error("no company ID printed");
  return id;
}

async function signIn(page: Page, user: string): Promise<void> {
  await page.getByRole("button", { name: /sign in/i }).click();
  await page.locator("#username").fill(user);
  await page.locator("#login").click();
}

/** Another person, in a browser of their own. */
async function personAt(browser: Browser, url: string, user: string): Promise<Page> {
  const page = await (await browser.newContext()).newPage();
  await page.goto(url);
  await signIn(page, user);
  return page;
}

const open = (page: Page, name: string) => page.getByRole("button", { name, exact: true }).click();
const workspaces = (page: Page) => page.getByRole("combobox", { name: "Workspace" });

const enter = (page: Page, company: string) => workspaces(page).selectOption({ label: company });

/** One part of the company's page. */
const tab = (page: Page, name: string) => page.getByRole("tab", { name }).click();

/** A new invitation link, made on the company's page. */
async function invite(page: Page, role: "member" | "admin" = "member"): Promise<string> {
  await tab(page, "Invitations");
  const field = page.getByRole("textbox", { name: "Invitation link" });
  const before = (await field.isVisible()) ? await field.inputValue() : "";
  await page.getByLabel("Joins as").selectOption(role);
  await page.getByRole("button", { name: "Create link" }).click();
  await expect(field).not.toHaveValue(before);
  return field.inputValue();
}

/** Someone new joins through a link, in a browser of their own. */
async function joined(browser: Browser, link: string, user: string, name: string): Promise<Page> {
  const page = await personAt(browser, link, user);
  await page.getByLabel(/Your name/).fill(name);
  await page.getByRole("button", { name: "Join company" }).click();
  await expect(page.getByText(/^Workspace: /)).toBeAttached();
  return page;
}

async function newBase(page: Page, name: string): Promise<void> {
  await open(page, "Knowledge");
  await page.getByRole("button", { name: "New knowledge base" }).click();
  await page.getByRole("dialog").getByLabel("Name").fill(name);
  await page.getByRole("button", { name: "Create" }).click();
  await expect(page.getByRole("region", { name: `Documents in ${name}` })).toBeVisible();
}

/** Asks the scripted model, which searches knowledge for what follows `search:`. */
async function ask(page: Page, text: string, answer: string): Promise<void> {
  await open(page, "Chat");
  const composer = page.getByRole("textbox", { name: "Message" });
  await composer.fill(text);
  await composer.press("Enter");
  await expect(page.getByRole("log", { name: "Messages" }).getByText(answer).last()).toBeVisible({
    timeout: 30_000,
  });
}

/** axe on the page's main area, in a real browser, so colour contrast is checked too. */
async function violations(page: Page): Promise<string[]> {
  await page.waitForFunction(() =>
    document
      .getAnimations()
      .every((a) => a.playState !== "running" || a.effect?.getTiming().iterations === Infinity),
  );
  await page.addScriptTag({ path: AXE });
  return page.evaluate(async () => {
    const axe = (window as unknown as { axe: typeof import("axe-core") }).axe;
    const result = await axe.run("main", { resultTypes: ["violations"] });
    return result.violations.map(
      (v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`,
    );
  });
}

test("an owner invites a colleague, shares a knowledge base and removes them", async ({
  page,
  browser,
}) => {
  const run = Date.now().toString(36);
  const company = `Acme ${run}`;
  createCompany(company, `olga${run}`);
  await page.goto("/");
  await signIn(page, `olga${run}`);
  // By keyboard: an arrow only chooses, and Enter switches.
  await workspaces(page).focus();
  await page.keyboard.press("ArrowDown");
  await expect(page.getByText("Press Enter to switch.")).toBeVisible();
  await page.keyboard.press("Enter");
  await expect(page.getByText(`Workspace: ${company}`)).toBeAttached();
  await expect(workspaces(page)).toBeFocused();

  await open(page, "Knowledge");
  await page.getByRole("button", { name: "New knowledge base" }).click();
  await page.getByLabel("Name").fill("Handbook");
  await page.getByRole("button", { name: "Create" }).click();
  await page.getByRole("tab", { name: "Sharing" }).click();
  await page.getByRole("combobox", { name: `Everyone in ${company}` }).selectOption("read");
  await expect(page.getByText(/owners and admins can also manage/)).toBeVisible();
  expect(await violations(page)).toEqual([]);

  await open(page, "Company");
  await tab(page, "Invitations");
  await page.getByRole("button", { name: "Create link" }).click();
  const link = await page.getByRole("textbox", { name: "Invitation link" }).inputValue();
  expect(await violations(page)).toEqual([]);

  // The link survives signing in, and works once.
  const mia = await personAt(browser, link, `mia${run}`);
  await mia.getByLabel(/Your name/).fill("Mia");
  await mia.getByRole("button", { name: "Join company" }).click();
  await expect(workspaces(mia).locator("option:checked")).toHaveText(company);
  expect(new URL(mia.url()).hash).toBe("");
  await open(mia, "Knowledge");
  await expect(mia.getByText("Handbook")).toBeVisible();

  const late = await personAt(browser, link, `eve${run}`);
  await late.getByLabel(/Your name/).fill("Eve");
  await late.getByRole("button", { name: "Join company" }).click();
  await expect(late.getByText(/no longer works/)).toBeVisible();

  // Out at once, back in the personal workspace, with nothing of the company left on screen.
  await open(page, "Chat");
  await open(page, "Company");
  await page.getByRole("button", { name: "Remove Mia" }).click();
  await page.getByRole("button", { name: "Confirm removing Mia" }).click();
  await expect(page.getByRole("button", { name: "Remove Mia" })).toBeHidden();
  await open(mia, "Your data");
  await expect(mia.getByText(/You no longer have access/)).toBeVisible();
  // Her only company is gone and the switcher with it: focus is on the page, not lost.
  await expect(workspaces(mia)).toBeHidden();
  await expect(mia.locator("#main-content")).toBeFocused();
  await open(mia, "Knowledge");
  await expect(mia.getByRole("button", { name: "New knowledge base" })).toBeVisible();
  await expect(mia.getByText(/No knowledge bases yet/)).toBeVisible();
  await expect(mia.getByText("Handbook")).toBeHidden();
});

test("one person's workspaces share nothing, and another company cannot use their IDs", async ({
  page,
  browser,
  request,
}) => {
  const run = Date.now().toString(36);
  const [acme, globex] = [`Acme ${run}`, `Globex ${run}`];
  createCompany(acme, `ada${run}`);
  createCompany(globex, `ada${run}`);
  const rival = createCompany(`Rival ${run}`, `rex${run}`);
  await page.goto("/");
  await signIn(page, `ada${run}`);

  const places = ["Personal", acme, globex];
  for (const place of places) {
    await enter(page, place);
    await newBase(page, `Notes of ${place}`);
    await ask(page, `search: hello ${place}`, "Your documents do not say.");
  }
  for (const place of places) {
    await enter(page, place);
    await expect(page.locator("aside").getByText(/search: hello/)).toHaveText([
      `search: hello ${place}`,
    ]);
    await open(page, "Knowledge");
    const bases = page.getByRole("list", { name: "Your knowledge bases" });
    await expect(bases.getByText(/^Notes of/)).toHaveText([`Notes of ${place}`]);
  }

  // The same requests by another company's owner, with the real IDs: nothing is there.
  const api = "http://127.0.0.1:8000";
  const headersOf = async (who: Page) => {
    const sent = who.waitForRequest((r) => r.url().includes("/v1/knowledge/bases"));
    await open(who, "Knowledge");
    return (await sent).headers();
  };
  await open(page, "Chat"); // Knowledge is open already, and would ask for nothing
  const mine = await headersOf(page);
  const own = {
    Authorization: mine["authorization"] ?? "",
    "X-Workspace-Id": mine["x-workspace-id"] ?? "",
  };
  const rex = await personAt(browser, "/", `rex${run}`);
  const { authorization = "" } = await headersOf(rex);
  const { bases } = (await (
    await request.get(`${api}/v1/knowledge/bases`, { headers: own })
  ).json()) as { bases: { kb_id: string }[] };
  const { threads } = (await (
    await request.get(`${api}/v1/me/threads`, { headers: own })
  ).json()) as { threads: { thread_id: string }[] };
  const paths = [
    `/v1/knowledge/bases/${bases[0]?.kb_id ?? ""}/documents`,
    `/v1/threads/${threads[0]?.thread_id ?? ""}/messages`,
  ];
  for (const path of paths) {
    const as = async (headers: Record<string, string>) =>
      (await request.get(api + path, { headers })).status();
    expect(await as(own)).toBe(200);
    expect(await as({ Authorization: authorization })).toBe(404);
    expect(await as({ Authorization: authorization, "X-Workspace-Id": rival })).toBe(404);
    expect(await as({ ...own, Authorization: authorization })).toBe(404);
    // Nor for the same person from another workspace.
    expect(await as({ Authorization: own.Authorization })).toBe(404);
  }
});

test("roles decide who manages people, and a company keeps an owner", async ({ page, browser }) => {
  const run = Date.now().toString(36);
  const company = `Roles ${run}`;
  createCompany(company, `olga${run}`);
  await page.goto("/");
  await signIn(page, `olga${run}`);
  await enter(page, company);
  await open(page, "Company");
  const adam = await joined(browser, await invite(page, "admin"), `adam${run}`, "Adam");
  const max = await joined(browser, await invite(page), `max${run}`, "Max");

  // An admin manages members, not owners, and names no owner. A member manages nobody.
  await open(adam, "Company");
  await expect(adam.getByLabel("Role of Max").getByRole("option")).toHaveText(["Admin", "Member"]);
  await expect(adam.getByLabel("Role of Olga")).toHaveCount(0);
  await expect(adam.getByRole("button", { name: "Remove Olga" })).toHaveCount(0);
  await open(max, "Company");
  await expect(max.getByText("Your role: Member")).toBeVisible();
  await expect(max.getByRole("button", { name: "Create link" })).toHaveCount(0);

  // The only owner stays until there is another.
  await tab(page, "Settings");
  await page.getByRole("button", { name: "Leave company" }).click();
  await page.getByRole("button", { name: "Confirm leaving" }).click();
  await expect(page.getByText(/needs at least one owner/)).toBeVisible();

  // A cancelled link is dead, and so is one whose sender lost the role.
  const cancelled = await invite(page);
  await page.getByRole("button", { name: /^Cancel the Member link from Olga/ }).click();
  await expect(page.getByRole("button", { name: /^Cancel the Member link/ })).toHaveCount(0);
  const orphaned = await invite(adam);
  await tab(page, "People");
  await page.getByLabel("Role of Adam").selectOption("member");
  await page.getByRole("button", { name: "Confirm making Adam a member" }).click();
  await expect(page.getByLabel("Role of Adam")).toHaveValue("member");
  for (const [i, link] of [cancelled, orphaned].entries()) {
    const late = await personAt(browser, link, `late${String(i)}${run}`);
    await late.getByLabel(/Your name/).fill("Late");
    await late.getByRole("button", { name: "Join company" }).click();
    await expect(late.getByText(/no longer works/)).toBeVisible();
  }

  // Adam's page is still the admin's: the server refuses, and the page takes up the new role.
  await adam.getByRole("button", { name: "Create link" }).click();
  await expect(adam.getByText(/^Your role in .+ is now Member\.$/)).toBeVisible();
  await expect(adam.getByRole("button", { name: "Create link" })).toBeHidden();
  await adam.reload(); // signing in again after a reload opens the same company
  await signIn(adam, `adam${run}`);
  await expect(workspaces(adam).locator("option:checked")).toHaveText(company);

  await page.getByLabel("Role of Max").selectOption("owner");
  await page.getByRole("button", { name: "Confirm making Max an owner" }).click();
  await expect(page.getByLabel("Role of Max")).toHaveValue("owner");
  await tab(page, "Settings");
  await page.getByRole("button", { name: "Leave company" }).click();
  await page.getByRole("button", { name: "Confirm leaving" }).click();
  await expect(workspaces(page)).toBeHidden();
});

test("a colleague asks about shared knowledge until sharing stops", async ({ page, browser }) => {
  const run = Date.now().toString(36);
  const company = `Shared ${run}`;
  createCompany(company, `olga${run}`);
  await page.goto("/");
  await signIn(page, `olga${run}`);
  await enter(page, company);
  await open(page, "Company");
  const mia = await joined(browser, await invite(page), `mia${run}`, "Mia");

  await newBase(mia, "Policies");
  await mia.getByLabel("Upload files").setInputFiles({
    name: "leave.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("Leave policy\n\nEveryone gets 25 days of paid leave a year.\n"),
  });
  const row = mia.getByRole("listitem").filter({ hasText: "leave.txt" });
  await expect(row.getByText("Ready")).toBeVisible({ timeout: 60_000 });

  // Private: not even the owner's assistant finds it. With no base at all it would not search.
  await newBase(page, "Own notes");
  await ask(page, "search: paid leave", "Your documents do not say.");
  await mia.getByRole("tab", { name: "Sharing" }).click();
  const everyone = mia.getByRole("combobox", { name: `Everyone in ${company}` });
  await everyone.selectOption("read");
  await expect(mia.getByText(/owners and admins can also manage/)).toBeVisible();
  await ask(page, "search: paid leave", "From your documents.");
  const sources = page.getByRole("list", { name: "Sources" });
  await expect(sources.getByRole("button").first()).toContainText("leave.txt");

  // In her own workspace the same person finds nothing of it.
  await enter(page, "Personal");
  await newBase(page, "Own notes");
  await ask(page, "search: paid leave", "Your documents do not say.");
  await enter(page, company);

  await everyone.selectOption("none");
  await expect(mia.getByText(/owners and admins can also manage/)).toBeHidden();
  await ask(page, "search: paid leave", "Your documents do not say.");

  // Shared again, it stays with the company when Mia leaves.
  await everyone.selectOption("read");
  await expect(mia.getByText(/owners and admins can also manage/)).toBeVisible();
  await open(mia, "Company");
  await mia.getByRole("button", { name: "Leave company" }).click();
  await mia.getByRole("button", { name: "Confirm leaving" }).click();
  await expect(workspaces(mia)).toBeHidden();
  await open(page, "Knowledge");
  await expect(page.getByRole("button", { name: "Actions for Policies" })).toBeVisible();
});

test("an owner closes the company, and the operator brings it back", async ({ page, browser }) => {
  const run = Date.now().toString(36);
  const company = `Closing ${run}`;
  const id = createCompany(company, `olga${run}`);
  await page.goto("/");
  await signIn(page, `olga${run}`);
  await enter(page, company);
  await newBase(page, "Plans");
  await open(page, "Company");
  const mia = await joined(browser, await invite(page), `mia${run}`, "Mia");

  await tab(page, "Settings");
  const remove = page.getByRole("button", { name: "Delete this company" });
  await page.getByLabel(/to confirm$/).fill(company.slice(0, -1));
  await expect(remove).toBeDisabled();
  await page.getByLabel(/to confirm$/).fill(company);
  await remove.click();
  await expect(workspaces(page)).toBeHidden();
  await open(mia, "Knowledge");
  await expect(mia.getByText(`You no longer have access to ${company}.`)).toBeVisible();

  operator("resume", "--id", id);
  const again = await personAt(browser, "/", `olga${run}`);
  await enter(again, company);
  await open(again, "Knowledge");
  await expect(again.getByText("Plans")).toBeVisible();
  await open(again, "Company");
  await expect(again.getByRole("button", { name: "Remove Mia" })).toBeVisible();

  // Nothing of a company outlives a sign-out in the same browser.
  await again.getByRole("button", { name: "Sign out" }).click();
  await signIn(again, `next${run}`);
  await open(again, "Knowledge");
  await expect(again.getByText(/No knowledge bases yet/)).toBeVisible();
  await expect(again.getByText("Plans")).toHaveCount(0);
  await expect(workspaces(again)).toHaveCount(0);
});
