import { execFileSync } from "node:child_process";
import { readdirSync, readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { gzipSync } from "node:zlib";

import { expect, test, type Page } from "@playwright/test";

// ADR 0018: a data answer's chart in the built app, under the exact headers a deployment serves
// (scripts/web_headers.py). The stack has no Data Gateway, so the answer is served here, shaped
// as the contract fixture the server's own tests check.
const API = "http://127.0.0.1:8000";
const APP = "http://localhost:5173";
const AXE = createRequire(import.meta.url).resolve("axe-core/axe.min.js");
const CONTRACT = JSON.parse(
  readFileSync(new URL("../src/lib/stream/contract.json", import.meta.url), "utf8"),
) as { payloads: { final: Record<string, unknown> } };
const HEADERS = (
  JSON.parse(
    execFileSync(
      "uv",
      [
        "run",
        "python",
        "scripts/web_headers.py",
        "--api-origin",
        API,
        "--issuer",
        "http://localhost:8180/realms/neuron",
        "--development",
      ],
      { cwd: "..", encoding: "utf8" },
    ),
  ) as { headers: Record<string, string> }
).headers;
const IDS = { request_id: "r1", thread_id: "t1", run_id: "5a7f2c10-1b2c-4d3e-8f90-a1b2c3d4e5f6" };
const MARKUP = `<img src=x onerror="document.title='ran'">`;
// Category labels are database text: markup, a script URL, a right-to-left override, a long cell.
const LABELS = [MARKUP, "javascript:alert(1)", "\u202Etxt.exe", "x".repeat(256)];
const CHUNK_LIMIT = 300 * 1024; // ADR 0018 decision 4, gzipped

function citation(id: string, result: Record<string, unknown>): Record<string, unknown> {
  const rows = (result["rows"] as unknown[]).length;
  return {
    query_id: id.repeat(32),
    source_id: "acme",
    sql: "SELECT 1",
    dialect: "postgres",
    tables: ["acme.people"],
    terms: [],
    trust: "exploratory",
    verified_query: false,
    executed_as: "acme_hr_analyst",
    masked_columns: [],
    row_count: rows,
    truncated: false,
    result,
  };
}

const BARS = citation("a", {
  columns: [
    { name: MARKUP, type: "string", masked: false },
    { name: "headcount", type: "number", masked: false },
  ],
  rows: LABELS.map((label, i) => [label, 10 + i]),
  truncated: false,
});
// Certified, so the two cards' regions have different names.
const LINES = {
  ...citation("b", {
    columns: [
      { name: "month", type: "date", masked: false },
      { name: "hires", type: "number", masked: false },
      { name: "leavers", type: "number", masked: false },
    ],
    rows: [
      ["2026-01-01", 4, 1],
      ["2026-02-01", 6, 2],
      ["2026-03-01", 5, 4],
    ],
    truncated: false,
  }),
  trust: "certified",
  verified_query: true,
};

// A page Playwright serves through `route.fulfill` has no address, so Chromium treats it as
// public and blocks its calls to the sign-in provider on localhost as local-network requests.
// That check is about the test's serving, not the policy under test, so it is off here.
test.use({
  launchOptions: {
    args: [
      "--disable-features=LocalNetworkAccessChecks,PrivateNetworkAccessRespectPreflightResults",
    ],
  },
});

const frame = (event: string, data: unknown) =>
  `event: ${event}\r\ndata: ${JSON.stringify(data)}\r\n\r\n`;

/** Serve the app with the deployed headers, and a data answer with two chartable results. */
async function setUp(page: Page): Promise<string[]> {
  const blocked: string[] = [];
  page.on("console", (message) => {
    if (/Content Security Policy|Refused to/i.test(message.text())) blocked.push(message.text());
  });
  page.on("pageerror", (error) => blocked.push(`pageerror: ${error.message}`));
  await page.route(`${APP}/**`, async (route) => {
    const response = await route.fetch();
    await route.fulfill({ response, headers: { ...response.headers(), ...HEADERS } });
  });
  const final = {
    ...CONTRACT.payloads.final,
    ...IDS,
    answer: "Headcount by department, and hires and leavers by month.",
    citation_schema_version: 1,
    grounded: true,
    data_citations: [BARS, LINES],
    numbers_checked: 0,
    numbers_unmatched: 0,
  };
  const body = [frame("run_started", IDS), frame("final", final), frame("done", {})].join("");
  await page.route(`${API}/v1/agent/stream`, (route) =>
    route.fulfill({ status: 200, headers: { "content-type": "text/event-stream" }, body }),
  );
  return blocked;
}

async function violations(page: Page): Promise<string[]> {
  // Evaluated over the DevTools protocol: the policy forbids the inline script a tag would be.
  await page.evaluate(readFileSync(AXE, "utf8"));
  return page.evaluate(async () => {
    const axe = (window as unknown as { axe: typeof import("axe-core") }).axe;
    const main = document.querySelector("main");
    if (main === null) return ["no main element"];
    const result = await axe.run(main, { resultTypes: ["violations"] });
    return result.violations.map(
      (v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`,
    );
  });
}

test("a data answer is charted under the deployed CSP", { tag: ["@data"] }, async ({ page }) => {
  const blocked = await setUp(page);
  await page.goto("/");
  await page.getByRole("button", { name: /sign in/i }).click();
  await page.locator("#username").fill(`chart${Date.now().toString(36)}`);
  await page.locator("#login").click();
  await page.getByRole("textbox").fill("Headcount by department, and hires by month?");
  await page.getByRole("button", { name: "Send" }).click();

  const bar = page.getByRole("img", { name: /^Bar chart of headcount by/ });
  const line = page.getByRole("img", {
    name: "Line chart of hires, leavers by month, 3 rows",
  });
  await expect(bar).toBeVisible();
  await expect(line).toBeVisible();
  await expect(bar.locator("g.mark-rect path")).toHaveCount(LABELS.length);

  // Vega's own tooltip is a `title` attribute: the hostile label is text in it.
  await bar.locator("g.mark-rect path").first().hover();
  await expect(page.locator(`[title*="headcount: 10"]`)).toHaveCount(1);
  expect(await page.locator(`[title*="headcount: 10"]`).getAttribute("title")).toContain(MARKUP);

  const card = page.getByRole("region", { name: "Exploratory data" }).first();
  await card.getByRole("button", { name: "Table" }).click();
  await expect(card.getByRole("table")).toBeVisible();
  await expect(card.getByRole("cell", { name: "javascript:alert(1)" })).toBeVisible();

  await expect(page.locator('img[src="x"]')).toHaveCount(0);
  await expect(page.locator("a[href^='javascript:']")).toHaveCount(0);
  expect(await page.title()).not.toBe("ran");
  expect(await violations(page)).toEqual([]);
  expect(blocked).toEqual([]);
});

test("Vega is a lazy chunk within its size budget", () => {
  const dist = new URL("../dist/", import.meta.url);
  const assets = new URL("assets/", dist);
  const vega = readdirSync(assets).filter((name) => /^vega-.*\.js$/.test(name));
  expect(vega).toHaveLength(1);
  const [chunk = ""] = vega;
  // Not preloaded by the page: a user who never sees a chart never downloads it.
  expect(readFileSync(new URL("index.html", dist), "utf8")).not.toContain(chunk);
  expect(gzipSync(readFileSync(new URL(chunk, assets))).length).toBeLessThan(CHUNK_LIMIT);
});
