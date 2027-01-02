import { readFileSync } from "node:fs";

import { expect, test, type Page } from "@playwright/test";

// The chat keeps its newest message in view, also when it grows after it was shown. jsdom has no
// layout, so this needs a browser. The stack has no Data Gateway: the answers are served here.
const API = "http://127.0.0.1:8000";
const CONTRACT = JSON.parse(
  readFileSync(new URL("../src/lib/stream/contract.json", import.meta.url), "utf8"),
) as { payloads: { final: Record<string, unknown> } };
const IDS = { request_id: "r1", thread_id: "t1", run_id: "5a7f2c10-1b2c-4d3e-8f90-a1b2c3d4e5f6" };
const ROWS = [
  ["Engineering", 14],
  ["Customer Support", 12],
  ["Sales", 6],
];
const CHARTED = {
  query_id: "a".repeat(32),
  source_id: "acme",
  sql: "SELECT 1",
  dialect: "postgres",
  tables: ["acme.people"],
  terms: [],
  trust: "exploratory",
  verified_query: false,
  executed_as: "acme_hr_analyst",
  masked_columns: [],
  row_count: ROWS.length,
  truncated: false,
  result: {
    columns: [
      { name: "department", type: "string", masked: false },
      { name: "leavers", type: "number", masked: false },
    ],
    rows: ROWS,
    truncated: false,
  },
};

const frame = (event: string, data: unknown) =>
  `event: ${event}\r\ndata: ${JSON.stringify(data)}\r\n\r\n`;

/** Sign in, and answer every question with a chart; `hold` is awaited before each answer. */
async function setUp(page: Page, hold: () => Promise<void> = () => Promise.resolve()) {
  const final = {
    ...CONTRACT.payloads.final,
    ...IDS,
    answer: "Most leavers were in Engineering.",
    citation_schema_version: 1,
    grounded: true,
    data_citations: [CHARTED],
    numbers_checked: 0,
    numbers_unmatched: 0,
  };
  const body = [frame("run_started", IDS), frame("final", final), frame("done", {})].join("");
  await page.route(`${API}/v1/agent/stream`, async (route) => {
    await hold();
    await route.fulfill({
      status: 200,
      headers: { "content-type": "text/event-stream" },
      body,
    });
  });
  await page.goto("/");
  await page.getByRole("button", { name: /sign in/i }).click();
  await page.locator("#username").fill(`scroll${Date.now().toString(36)}`);
  await page.locator("#login").click();
}

async function ask(page: Page): Promise<void> {
  await page.getByRole("textbox").fill("Who left, by department?");
  await page.getByRole("button", { name: "Send" }).click();
}

const charts = (page: Page) => page.getByRole("img", { name: /^Bar chart/ }).locator("svg");

/** How far the conversation is from its end, and its position, in pixels. */
const place = (page: Page) =>
  page.getByRole("log").evaluate((log) => {
    const node = log.parentElement?.parentElement;
    if (!node) throw new Error("no scroller");
    return {
      left: Math.round(node.scrollHeight - node.scrollTop - node.clientHeight),
      top: Math.round(node.scrollTop),
    };
  });
const settled = (page: Page) => page.waitForTimeout(600); // past the messages' 300 ms entrance

test("a chart that is drawn after its answer is scrolled into view", async ({ page }) => {
  await setUp(page);
  for (const drawn of [1, 2]) {
    await ask(page);
    await expect(charts(page)).toHaveCount(drawn); // the second finds the chart code loaded
    await settled(page);
    await expect(charts(page).last()).toBeInViewport({ ratio: 1 });
  }
});

test("a chart taller than the window leaves its answer in view", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 480 });
  await setUp(page);
  await ask(page);
  await expect(charts(page)).toHaveCount(1);
  await settled(page);
  const { left, top } = await place(page);
  expect(top).toBeGreaterThan(0);
  expect(left).toBeGreaterThan(0);
  await expect(page.getByText("Most leavers were in Engineering.")).toBeInViewport({ ratio: 1 });
});

test("the waiting line is in view while an answer is awaited", async ({ page }) => {
  const gate = { open: Promise.resolve() };
  await setUp(page, () => gate.open);
  await ask(page);
  await expect(charts(page)).toHaveCount(1);
  let release = () => {};
  gate.open = new Promise((resolve) => {
    release = resolve;
  });
  await ask(page);
  await expect(page.getByText("Thinking…")).toBeVisible();
  await settled(page);
  const { left, top } = await place(page);
  expect(top).toBeGreaterThan(0); // the conversation is long enough to scroll
  expect(left).toBeLessThanOrEqual(1);
  release();
});

test("the browser moving the view down is not taken for the reader", async ({ page }) => {
  const gate = { open: Promise.resolve() };
  await setUp(page, () => gate.open);
  await ask(page);
  await expect(charts(page)).toHaveCount(1);
  let release = () => {};
  gate.open = new Promise((resolve) => {
    release = resolve;
  });
  await ask(page);
  await expect(page.getByText("Thinking…")).toBeVisible();
  await settled(page);
  // As scroll anchoring does when something above the view changes height.
  await page.getByRole("log").evaluate((log) => {
    const content = log.parentElement;
    const node = content?.parentElement;
    if (!content || !node) throw new Error("no scroller");
    content.style.paddingTop = "400px";
    node.scrollTop += 200;
  });
  await settled(page);
  release();
  await expect(charts(page)).toHaveCount(2);
  await settled(page);
  await expect(charts(page).last()).toBeInViewport({ ratio: 1 });
});

test("the page stays where the reader is", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 880 }); // room left to scroll the answer up
  await setUp(page);
  await ask(page);
  await expect(charts(page)).toHaveCount(1);
  await settled(page);

  // Opening a part of an answer does not move it away from the pointer.
  const sql = page.getByRole("button", { name: "SQL" });
  await sql.scrollIntoViewIfNeeded(); // or the click would scroll
  const before = await place(page);
  await sql.click();
  await expect(page.getByText("SELECT 1")).toBeVisible();
  await settled(page);
  expect((await place(page)).top).toBe(before.top);

  // Nor does a change of size once the reader has scrolled up.
  await page.getByText("Most leavers were in Engineering.").hover();
  await page.mouse.wheel(0, -2000);
  await expect.poll(async () => (await place(page)).top).toBe(0);
  await page.setViewportSize({ width: 800, height: 600 });
  await settled(page);
  expect((await place(page)).top).toBe(0);
});

test("only the conversation scrolls, never the page around it", async ({ page }) => {
  await setUp(page);
  for (const drawn of [1, 2]) {
    await ask(page);
    await expect(charts(page)).toHaveCount(drawn);
  }
  await settled(page);
  const size = await page.evaluate(() => [document.documentElement.scrollHeight, innerHeight]);
  expect(size[0]).toBe(size[1]); // a label for screen readers can stretch the page unseen
});
