import { execFileSync } from "node:child_process";
import { createRequire } from "node:module";
import { resolve } from "node:path";

import { expect, test, type Browser, type Page } from "@playwright/test";

import { API_ENV } from "../playwright.knowledge.config";

// Run with `playwright.knowledge.config.ts`: companies need Postgres and `setup`.

const AXE = createRequire(import.meta.url).resolve("axe-core/axe.min.js");
const ROOT = resolve(import.meta.dirname, "../..");

/** The operator's command: nobody can create a company from the app. */
function createCompany(name: string, owner: string): void {
  const command = ["-m", "neuron_agent.persistence.cli", "workspace", "create", "--name", name];
  execFileSync(".venv/bin/python", [...command, "--owner-subject", owner, "--owner-name", "Olga"], {
    cwd: ROOT,
    env: { ...process.env, ...API_ENV },
  });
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

  await open(page, "People");
  await page.getByRole("button", { name: "Create link" }).click();
  const link = await page.getByRole("textbox", { name: "Invitation link" }).inputValue();
  expect(await violations(page)).toEqual([]);

  // The link survives signing in, and works once.
  const mia = await personAt(browser, link, `mia${run}`);
  await mia.getByLabel(/Your name/).fill("Mia");
  await mia.getByRole("button", { name: "Join" }).click();
  await expect(workspaces(mia).locator("option:checked")).toHaveText(company);
  expect(new URL(mia.url()).hash).toBe("");
  await open(mia, "Knowledge");
  await expect(mia.getByText("Handbook")).toBeVisible();

  const late = await personAt(browser, link, `eve${run}`);
  await late.getByLabel(/Your name/).fill("Eve");
  await late.getByRole("button", { name: "Join" }).click();
  await expect(late.getByText(/no longer works/)).toBeVisible();

  // Out at once, back in the personal workspace, with nothing of the company left on screen.
  await open(page, "Chat");
  await open(page, "People");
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
