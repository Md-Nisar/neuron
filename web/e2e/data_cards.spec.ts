import { readFileSync } from "node:fs";

import { expect, test, type Page } from "@playwright/test";

// DG-02.05: a data answer's explanation card in the built app, in a browser. The API in this stack
// has no Data Gateway, so the stream's answer is served here, shaped as the contract fixture the
// server's own tests check (tests/unit/test_web_stream_contract.py).
const API = "http://127.0.0.1:8000";
const CONTRACT = JSON.parse(
  readFileSync(new URL("../src/lib/stream/contract.json", import.meta.url), "utf8"),
) as { payloads: { final: Record<string, unknown> } };
const IDS = { request_id: "r1", thread_id: "t1", run_id: "5a7f2c10-1b2c-4d3e-8f90-a1b2c3d4e5f6" };
const MARKUP = `<img src=x onerror="document.title='ran'">`;
const CITED = {
  query_id: "a".repeat(32),
  source_id: "acme",
  sql: `SELECT count(*) FROM "complaints" WHERE note = '${MARKUP}'`,
  dialect: "postgres",
  tables: ["acme.complaints"],
  terms: [{ id: "complaints.complaint_count", name: MARKUP, kind: "metric" }],
  trust: "certified",
  verified_query: false,
  executed_as: "acme_compliance_analyst",
  masked_columns: [],
  row_count: 1,
  truncated: false,
};

const frame = (event: string, data: unknown) =>
  `event: ${event}\r\ndata: ${JSON.stringify(data)}\r\n\r\n`;

async function answerWithData(page: Page): Promise<void> {
  const final = {
    ...CONTRACT.payloads.final,
    ...IDS,
    answer: "There were 7,916 complaints.",
    citation_schema_version: 1,
    grounded: true,
    data_citations: [CITED],
    numbers_checked: 1,
    numbers_unmatched: 1,
  };
  const body = [frame("run_started", IDS), frame("final", final), frame("done", {})].join("");
  await page.route(`${API}/v1/agent/stream`, (route) =>
    route.fulfill({ status: 200, headers: { "content-type": "text/event-stream" }, body }),
  );
}

test("a data answer shows how it was made, as text", { tag: ["@data"] }, async ({ page }) => {
  await answerWithData(page);
  await page.goto("/");
  await page.getByRole("button", { name: /sign in/i }).click();
  await page.locator("#username").fill(`data${Date.now().toString(36)}`);
  await page.locator("#login").click();
  await page.getByRole("textbox").fill("How many complaints did the West region receive?");
  await page.getByRole("button", { name: "Send" }).click();

  const card = page.getByRole("region", { name: "Certified data" });
  await expect(card).toBeVisible();
  await expect(card.getByText("acme_compliance_analyst")).toBeVisible();
  await expect(card.getByText(MARKUP)).toBeVisible(); // the term name, as text
  await expect(page.getByText(CITED.sql)).toHaveCount(0); // collapsed
  await card.getByRole("button", { name: "SQL" }).click();
  await expect(card.getByText(CITED.sql)).toBeVisible();
  await expect(
    page.getByText("1 number in this answer is not in the data it cites."),
  ).toBeVisible();
  await expect(page.locator('img[src="x"]')).toHaveCount(0);
  expect(await page.title()).not.toBe("ran");
});
