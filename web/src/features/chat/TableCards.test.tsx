import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { parseGrounding } from "@/lib/stream";
import contract from "@/lib/stream/contract.json";
import { accessibilityViolations } from "@/test/axe";

import { TableCards } from "./TableCards";

// The real renderer needs a browser's SVG layout; the e2e test draws it under the deployed CSP.
const drawChart = vi.hoisted(() => vi.fn());
vi.mock("./vegaChart", () => ({ drawChart }));

const PAYLOAD = contract.payloads.final_with_citations;
const TABLE = PAYLOAD.citations[2];
const parse = (...citations: unknown[]) => parseGrounding({ ...PAYLOAD, citations }).citations;

describe("the rows of a cited uploaded table (ADR 0018, uploaded tables)", () => {
  it("draws a chart with its table, numbered as its source", async () => {
    drawChart.mockResolvedValue(vi.fn());
    const { container } = render(<TableCards citations={parse(...PAYLOAD.citations)} />);
    const card = screen.getByRole("region", { name: "Table for source 3" });
    expect(card).toHaveTextContent("3Calculated fromOrders 2026Q1");
    await waitFor(() => {
      expect(drawChart).toHaveBeenCalledTimes(1);
    });
    expect(screen.getByRole("img", { name: "Bar chart of units by region, 2 rows" })).toBeVisible();
    await userEvent.click(screen.getByRole("button", { name: "Table" }));
    expect(screen.getByRole("cell", { name: "North" })).toBeVisible();
    expect(await accessibilityViolations(container)).toEqual([]);
  });

  it("offers the rows when no chart fits, with hostile text shown as text", async () => {
    const result = {
      columns: [{ name: "<b>note</b>", type: "string", masked: false }],
      rows: [["<img src=x onerror=alert(1)>"], ["a\u202Eb"]],
      truncated: false,
    };
    const { container } = render(<TableCards citations={parse({ ...TABLE, result })} />);
    await userEvent.click(screen.getByRole("button", { name: "Rows" }));
    expect(screen.getByRole("cell", { name: "<img src=x onerror=alert(1)>" })).toBeVisible();
    expect(screen.getByRole("cell", { name: "a[U+202E]b" })).toBeVisible();
    expect(container.querySelector("img, b")).toBeNull();
  });

  it("shows the query that made the rows, as text", async () => {
    const sql = "SELECT '<img src=x onerror=alert(1)>' AS region, 999 AS units -- a\u202Eb";
    const { container } = render(<TableCards citations={parse({ ...TABLE, sql })} />);
    expect(container.querySelector("pre")).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "SQL" }));
    expect(container.querySelector("pre")).toHaveTextContent(sql.replace("\u202E", "[U+202E]"));
    expect(container.querySelector("img[src]")).toBeNull();
    expect(await accessibilityViolations(container)).toEqual([]);
  });

  it.each(["\n".repeat(5000), "\r".repeat(5000), " \t".repeat(3000)])(
    "does not let blank space push a filter out of sight",
    async (gap) => {
      const sql = `SELECT a,\n\n    b FROM data${gap}WHERE region <> 'North'`;
      const { container } = render(<TableCards citations={parse({ ...TABLE, sql })} />);
      await userEvent.click(screen.getByRole("button", { name: "SQL" }));
      expect(container.querySelector("pre")?.textContent).toBe(
        "SELECT a,\n\n    b FROM data\n[blank space removed]\nWHERE region <> 'North'",
      );
    },
  );

  it("has no SQL button for an answer stored before the query was kept", () => {
    render(<TableCards citations={parse({ ...TABLE, sql: undefined })} />);
    expect(screen.getByRole("region", { name: "Table for source 1" })).toBeVisible();
    expect(screen.queryByRole("button", { name: "SQL" })).toBeNull();
  });

  it("shows nothing for a passage, an empty result or an older server's table", () => {
    const older = { ...TABLE, result: undefined };
    const empty = { ...TABLE, result: { ...TABLE?.result, rows: [] } };
    const passage = { ...PAYLOAD.citations[0], result: TABLE?.result };
    const parsed = parse(older, empty, passage);
    expect(parsed.map((c) => c.result === null)).toEqual([true, false, true]);
    const { container } = render(<TableCards citations={parsed} />);
    expect(container).toBeEmptyDOMElement();
  });

  it("refuses a result whose rows do not match its columns", () => {
    const bad = { ...TABLE, result: { ...TABLE?.result, rows: [["North"]] } };
    expect(() => parse(bad)).toThrow(TypeError);
  });
});
