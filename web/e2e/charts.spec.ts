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
const FLINT_LIMIT = 800 * 1024; // ADR 0019 decision 5, gzipped, with the Vega chunk it shares
// The model's chart text passed the server's checks (no markup or links), but can still hold
// quotes, ampersands and entity-like text; the rows it is drawn over are hostile database text.
const TITLE = `Headcount "])+alert(1)+([" &amp; co`;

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
// A chart the browser refuses (a map type) is dropped: this result keeps the rule chart.
BARS["chart"] = { chart_spec: { chartType: "Choropleth", encodings: { x: MARKUP } } };
// Column names that would be a Vega expression or a field path if they reached Vega as fields.
const DEPT = "x'] + alert(1) + datum['";
const FLINT = citation("c", {
  columns: [
    { name: DEPT, type: "string", masked: false },
    { name: "a.b", type: "number", masked: false },
    { name: "salary", type: "number", masked: true },
  ],
  rows: LABELS.map((label, i) => [label, 10 + i, "***"]),
  truncated: false,
});
FLINT["chart"] = {
  chart_spec: {
    chartType: "Bar Chart",
    title: TITLE,
    encodings: { x: { field: DEPT, sortBy: "a.b" }, y: { field: "a.b" } },
  },
  field_display_names: { "a.b": "Head &lt;count&gt;" },
  interaction_spec: { interactions: [{ type: "click-highlight" }] },
};
// Both cards are exploratory: their regions are told apart by position.
const LINES = citation("b", {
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
});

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
async function setUp(page: Page, cited: Record<string, unknown> = {}): Promise<string[]> {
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
    data_citations: [BARS, LINES, FLINT],
    numbers_checked: 0,
    numbers_unmatched: 0,
    ...cited,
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

  const card = page.getByRole("region", { name: "Exploratory data, 1 of 3" });
  await card.getByRole("button", { name: "Table" }).click();
  await expect(card.getByRole("table")).toBeVisible();
  await expect(card.getByRole("cell", { name: "javascript:alert(1)" })).toBeVisible();

  await expect(page.locator('img[src="x"]')).toHaveCount(0);
  await expect(page.locator("a[href^='javascript:']")).toHaveCount(0);
  expect(await page.title()).not.toBe("ran");
  expect(await violations(page)).toEqual([]);
  expect(blocked).toEqual([]);
});

/** A cited uploaded table (ADR 0018 amendment "uploaded tables"): its names and cells are the
 * file's text. */
function uploaded(table: string, result: Record<string, unknown>): Record<string, unknown> {
  return {
    cite_id: "6c1d8e3f2a5b",
    doc_id: "3f6b1e9a-2c4d-4e8f-a1b2-c3d4e5f6a7b8",
    chunk_id: null,
    title: MARKUP,
    headings: [],
    page_start: null,
    page_end: null,
    source_url: null,
    fetched_at: null,
    table,
    result,
    sql: `SELECT '${MARKUP}' AS label FROM data`,
  };
}

test.describe("west of UTC", () => {
  test.use({ timezoneId: "America/New_York" });

  test(
    "an uploaded table is charted under the deployed CSP",
    { tag: ["@knowledge"] },
    async ({ page }) => {
      const days = {
        columns: [
          { name: "day", type: "date", masked: false },
          { name: "units", type: "number", masked: false },
        ],
        rows: [
          ["2026-01-01", 4],
          ["2026-02-01", 9],
          ["2026-03-01", 6],
        ],
        truncated: false,
      };
      const blocked = await setUp(page, {
        citations: [uploaded(MARKUP, BARS["result"] as typeof days), uploaded("Daily", days)],
        data_citations: null,
        numbers_checked: null,
        numbers_unmatched: null,
      });
      await page.goto("/");
      await page.getByRole("button", { name: /sign in/i }).click();
      await page.locator("#username").fill(`table${Date.now().toString(36)}`);
      await page.locator("#login").click();
      await page.getByRole("textbox").fill("Headcount by department, and units by day?");
      await page.getByRole("button", { name: "Send" }).click();

      const bar = page.getByRole("img", { name: /^Bar chart of headcount by/ });
      const line = page.getByRole("img", { name: "Line chart of units by day, 3 rows" });
      await expect(bar.locator("g.mark-rect path")).toHaveCount(LABELS.length);
      // Each day is labelled as itself, not as the evening before.
      for (const label of ["2026", "February", "March"]) {
        await expect(line.locator("text", { hasText: new RegExp(`^${label}$`) })).toHaveCount(1);
      }
      await line.locator("g.mark-symbol path").first().hover();
      await expect(page.locator('[title*="day: Jan 01, 2026"]')).toHaveCount(1);

      const card = page.getByRole("region", { name: "Table for source 1" });
      await expect(card).toContainText(MARKUP); // the file's title and sheet, as text
      await card.getByRole("button", { name: "Table" }).click();
      await expect(card.getByRole("cell", { name: "javascript:alert(1)" })).toBeVisible();
      await expect(card.getByRole("cell", { name: "[U+202E]txt.exe" })).toBeVisible();
      await card.getByRole("button", { name: "SQL" }).click();
      await expect(card.locator("pre")).toHaveText(`SELECT '${MARKUP}' AS label FROM data`);

      await expect(page.locator('img[src="x"]')).toHaveCount(0);
      await expect(page.locator("a[href^='javascript:']")).toHaveCount(0);
      expect(await page.title()).not.toBe("ran");
      expect(await violations(page)).toEqual([]);
      expect(blocked).toEqual([]);
    },
  );
});

test(
  "the model's chart is drawn by Flint under the deployed CSP",
  {
    tag: ["@data"],
  },
  async ({ page }) => {
    const blocked = await setUp(page);
    await page.goto("/");
    await page.getByRole("button", { name: /sign in/i }).click();
    await page.locator("#username").fill(`flint${Date.now().toString(36)}`);
    await page.locator("#login").click();
    await page.getByRole("textbox").fill("Headcount by department?");
    await page.getByRole("button", { name: "Send" }).click();

    const chart = page.getByRole("img", {
      name: `Bar Chart: ${TITLE}, ${String(LABELS.length)} rows`,
    });
    await expect(chart).toBeVisible();
    const bars = chart.locator('path[aria-roledescription="bar"]');
    await expect(bars).toHaveCount(LABELS.length);
    // Database text is drawn as SVG text, made safe: the override is shown, not obeyed.
    await expect(chart.locator("text", { hasText: "[U+202E]txt.exe" })).toHaveCount(1);
    await expect(chart.locator("text", { hasText: TITLE })).toHaveCount(1);
    // The masked column never reaches the chart.
    expect(await chart.innerHTML()).not.toContain("***");

    // Flint's tooltip is HTML: the hostile label is escaped in it.
    await bars.first().scrollIntoViewIfNeeded();
    const box = await bars.first().boundingBox();
    expect(box).not.toBeNull();
    if (box) await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    const tooltip = page.locator("#vg-tooltip-element");
    await expect(tooltip).toHaveClass(/visible/);
    expect(await tooltip.innerHTML()).toContain("&lt;img");
    await expect(tooltip.locator("img")).toHaveCount(0);
    // Click-highlight dims the other bars.
    if (box) await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
    await expect(bars.nth(1)).toHaveAttribute("opacity", /^0\.[0-4]/);
    // The chart is hidden from assistive technology: nothing in it is a tab stop, even after use.
    expect(
      await chart.evaluate(
        (node) =>
          [...node.querySelectorAll<HTMLElement>("*")].filter((e) => e.tabIndex >= 0).length,
      ),
    ).toBe(0);

    const card = page.getByRole("region", { name: "Exploratory data, 3 of 3" });
    await card.getByRole("button", { name: "Table" }).click();
    await expect(card.getByRole("cell", { name: "javascript:alert(1)" })).toBeVisible();
    await card.getByRole("button", { name: "Chart" }).click();
    await expect(card.locator('path[aria-roledescription="bar"]')).toHaveCount(LABELS.length);

    // Flint found its styles under the ids it checks and injected none.
    expect(await page.locator("style").count()).toBe(0);
    await expect(page.locator('img[src="x"]')).toHaveCount(0);
    await expect(page.locator("a[href^='javascript:']")).toHaveCount(0);
    expect(await page.title()).not.toBe("ran");
    expect(await violations(page)).toEqual([]);
    expect(blocked).toEqual([]);
  },
);

test("Flint is lazy and within its size budget with the Vega chunk", () => {
  const dist = new URL("../dist/", import.meta.url);
  const assets = new URL("assets/", dist);
  const loaded = readdirSync(assets).filter((name) =>
    /^(flintChart|interactive|vega)-.*\.js$/.test(name),
  );
  expect(loaded).toHaveLength(3);
  const page = readFileSync(new URL("index.html", dist), "utf8");
  for (const chunk of loaded) expect(page).not.toContain(chunk);
  const size = loaded.reduce(
    (sum, c) => sum + gzipSync(readFileSync(new URL(c, assets))).length,
    0,
  );
  expect(size).toBeLessThan(FLINT_LIMIT);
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
