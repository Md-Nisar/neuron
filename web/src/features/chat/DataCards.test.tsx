import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { SourceTitles, titleLoader } from "@/features/datasources/SourceTitles";
import { parseGrounding, type DataCitation, type DataResult } from "@/lib/stream";
import { accessibilityViolations } from "@/test/axe";
import { jsonResponse } from "@/test/sse";

import { DataCards } from "./DataCards";

const CERTIFIED: DataCitation = {
  query_id: "a".repeat(32),
  source_id: "acme",
  sql: 'SELECT count(*) FROM "complaints"',
  tables: ["complaints"],
  terms: [{ id: "complaints.complaint_count", name: "Complaint count", kind: "metric" }],
  trust: "certified",
  verified_query: false,
  executed_as: "acme_analyst",
  row_limited: false,
  undated: false,
  row_count: 1,
  truncated: false,
  result: null,
  chart: null,
};
// Two text columns: the rules draw no chart, so the card offers the table alone.
const RESULT: DataResult = {
  columns: [
    { name: "department", type: "string", masked: false },
    { name: "site", type: "string", masked: false },
    { name: "headcount", type: "number", masked: false },
  ],
  rows: [
    ["Engineering", "Berlin", 42],
    ["Sales", "Lyon", 17.5],
    [null, "Lyon", 3],
  ],
  truncated: false,
};
const EXPLORATORY: DataCitation = {
  ...CERTIFIED,
  query_id: "b".repeat(32),
  trust: "exploratory",
  terms: [],
  row_count: 50,
  truncated: true,
};

describe("data cards under an answer (DG-02.05)", () => {
  it("labels each card and shows its SQL only when expanded", async () => {
    const { container } = render(
      <DataCards citations={[CERTIFIED, EXPLORATORY]} numbersUnmatched={0} />,
    );
    const certified = screen.getByRole("region", { name: "Certified data, 1 of 2" });
    const exploratory = screen.getByRole("region", { name: "Exploratory data, 2 of 2" });
    expect(within(certified).getByText("Certified")).toBeInTheDocument();
    expect(within(certified).getByText("Complaint count")).toBeInTheDocument();
    expect(within(certified).getByText("acme_analyst")).toBeInTheDocument();
    expect(within(exploratory).getByText("50 rows, truncated")).toBeInTheDocument();
    expect(screen.queryByText(CERTIFIED.sql)).toBeNull();

    await userEvent.click(within(certified).getByRole("button", { name: "SQL" }));
    expect(within(certified).getByText(CERTIFIED.sql)).toBeInTheDocument();
    expect(within(exploratory).queryByText(CERTIFIED.sql)).toBeNull();
    expect(screen.queryByText(/not in the data/)).toBeNull();
    expect(await accessibilityViolations(container)).toEqual([]);
  });

  it("flags numbers that are not in a cited spreadsheet, without a data citation", () => {
    render(<DataCards citations={[]} numbersUnmatched={1} />);
    expect(screen.getByText(/1 number in this answer is not in the data/)).toBeInTheDocument();
    expect(screen.queryByRole("list")).toBeNull();
  });

  it("says when a result covers only the records the person can see", () => {
    const text = /Covers only the records you can see/;
    const { rerender } = render(
      <DataCards citations={[{ ...CERTIFIED, row_limited: true }]} numbersUnmatched={0} />,
    );
    expect(screen.getByText(text)).toBeInTheDocument();

    rerender(<DataCards citations={[CERTIFIED]} numbersUnmatched={0} />);
    expect(screen.queryByText(text)).toBeNull();
  });

  it("says when the records have no date for the period asked for", () => {
    const text = /not limited to the period you asked for/;
    const { rerender } = render(
      <DataCards citations={[{ ...CERTIFIED, undated: true }]} numbersUnmatched={0} />,
    );
    expect(screen.getByText(text)).toBeInTheDocument();

    rerender(<DataCards citations={[CERTIFIED]} numbersUnmatched={0} />);
    expect(screen.queryByText(text)).toBeNull();
  });

  it("shows SQL and term names holding markup as text", async () => {
    const markup = "<img src=x onerror=alert(1)>";
    const { container } = render(
      <DataCards
        citations={[
          {
            ...CERTIFIED,
            sql: `SELECT '${markup}'`,
            terms: [{ id: "t", kind: "metric", name: markup }],
          },
        ]}
        numbersUnmatched={null}
      />,
    );
    await userEvent.click(screen.getByRole("button", { name: "SQL" }));
    expect(screen.getByText(markup)).toBeInTheDocument();
    expect(screen.getByText(`SELECT '${markup}'`)).toBeInTheDocument();
    expect(container.querySelector("img")).toBeNull();
  });

  it("says when a number in the answer is not in the cited data", () => {
    render(<DataCards citations={[CERTIFIED]} numbersUnmatched={1} />);
    expect(screen.getByText("1 number in this answer is not in the data it cites.")).toBeVisible();
  });

  it("shows the cited rows as a table only when asked, numbers as returned", async () => {
    const { container } = render(
      <DataCards citations={[{ ...CERTIFIED, result: RESULT }]} numbersUnmatched={null} />,
    );
    expect(screen.queryByRole("table")).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Rows" }));
    const table = screen.getByRole("table", { name: "Rows of this result" });
    expect(
      within(table)
        .getAllByRole("columnheader")
        .map((h) => h.textContent),
    ).toEqual(["department", "site", "headcount"]);
    expect(
      within(table)
        .getAllByRole("row")
        .map((r) => r.textContent),
    ).toEqual(["departmentsiteheadcount", "EngineeringBerlin42", "SalesLyon17.5", "—Lyon3"]);
    expect(screen.queryByText(/cut to fit/)).toBeNull();
    expect(await accessibilityViolations(container)).toEqual([]);
  });

  it("shows cells and column names holding markup as text, and says when rows were cut", async () => {
    const markup = "<img src=x onerror=alert(1)>";
    const result: DataResult = {
      columns: [{ name: markup, type: "string", masked: false }],
      rows: [[markup], ["\u202Etxt.exe"]],
      truncated: true,
    };
    const { container } = render(
      <DataCards citations={[{ ...CERTIFIED, result }]} numbersUnmatched={null} />,
    );
    await userEvent.click(screen.getByRole("button", { name: "Rows" }));
    expect(screen.getAllByText(markup)).toHaveLength(2);
    expect(screen.getByText("[U+202E]txt.exe")).toBeInTheDocument();
    expect(screen.getByText("First 2 rows: the result was cut to fit.")).toBeVisible();
    expect(container.querySelector("img")).toBeNull();
  });

  it("offers no rows for a citation without a result", () => {
    render(<DataCards citations={[CERTIFIED]} numbersUnmatched={null} />);
    expect(screen.queryByRole("button", { name: "Rows" })).toBeNull();
  });

  it("shows nothing for an answer without data citations", () => {
    const { container } = render(<DataCards citations={[]} numbersUnmatched={null} />);
    expect(container).toBeEmptyDOMElement();
  });
});

describe("data citation fields of a final payload", () => {
  const payload = { citations: null, citation_schema_version: 1, grounded: true };

  it("keeps a well-formed citation and the unmatched count", () => {
    const parsed = parseGrounding({
      ...payload,
      data_citations: [CERTIFIED],
      numbers_unmatched: 2,
    });
    expect([parsed.dataCitations, parsed.numbersUnmatched]).toEqual([[CERTIFIED], 2]);
  });

  it("keeps a citation's result, and reads a missing one as none", () => {
    const withRows = { ...CERTIFIED, result: RESULT };
    const older: Record<string, unknown> = { ...CERTIFIED };
    delete older.result;
    const parsed = parseGrounding({ ...payload, data_citations: [withRows, older] });
    expect(parsed.dataCitations.map((c) => c.result)).toEqual([RESULT, null]);
  });

  it.each([
    { ...CERTIFIED, trust: "trusted" },
    { ...CERTIFIED, sql: 1 },
    { ...CERTIFIED, terms: [{ id: "x", name: "y", kind: "column" }] },
    { ...CERTIFIED, row_count: -1 },
    { ...CERTIFIED, result: { ...RESULT, rows: [["Engineering"]] } },
    { ...CERTIFIED, result: { ...RESULT, rows: [["Engineering", "Lyon", { n: 1 }]] } },
    { ...CERTIFIED, result: { ...RESULT, rows: Array.from({ length: 51 }, () => ["a", "b", 1]) } },
    { ...CERTIFIED, result: { ...RESULT, columns: [{ name: "x", type: "html", masked: false }] } },
    { ...CERTIFIED, result: { ...RESULT, truncated: "no" } },
  ])("refuses a malformed citation", (bad) => {
    expect(() => parseGrounding({ ...payload, data_citations: [bad] })).toThrow(TypeError);
  });
});

describe("an answer from a company's own database", () => {
  const own = (letter: string): DataCitation => ({
    ...EXPLORATORY,
    query_id: letter.repeat(32),
    source_id: `ws_${letter.repeat(32)}`,
    executed_as: "workspace",
  });

  it("names the database by its title and says who can read the question", async () => {
    // The second one is connected after the first answer.
    const lists = [[own("a")], [own("a"), own("c")]];
    const fetch = vi.fn<typeof globalThis.fetch>(() => {
      const sources = (lists.length > 1 ? lists.shift() : lists[0])?.map(({ source_id }) => ({
        source_id,
        title: source_id.startsWith("ws_a") ? "Shop" : "Hospital",
        state: "on",
      }));
      return Promise.resolve(jsonResponse(200, { status: "ok", sources }));
    });
    const load = titleLoader({
      apiUrl: "http://api",
      getAccessToken: () => "t",
      onSessionEnded: vi.fn(),
      fetch,
    });
    const cards = (citations: DataCitation[]) => (
      <SourceTitles value={load}>
        <DataCards citations={citations} numbersUnmatched={null} />
      </SourceTitles>
    );
    const { container, rerender } = render(cards([own("a")]));
    expect(await screen.findByText("Shop")).toBeInTheDocument();
    expect(
      screen.getByText(/can see what you ask it.*wrote earlier in the same chat/),
    ).toBeInTheDocument();
    expect(container).not.toHaveTextContent(/ws_|Ran as/);
    rerender(cards([own("a"), own("c"), { ...own("c"), query_id: "e".repeat(32) }]));
    expect(await screen.findAllByText("Hospital")).toHaveLength(2);
    expect(screen.queryByText("A database that is no longer connected")).toBeNull();
    rerender(cards([own("a"), own("c"), own("d")]));
    expect(await screen.findByText("A database that is no longer connected")).toBeInTheDocument();
    expect(await accessibilityViolations(container)).toEqual([]);
  });

  it("asks for no names while answers come from the operator's sources", () => {
    const load = vi.fn();
    render(
      <SourceTitles value={load}>
        <DataCards citations={[CERTIFIED]} numbersUnmatched={null} />
      </SourceTitles>,
    );
    expect(load).not.toHaveBeenCalled();
    expect(screen.queryByText(/can see what you ask it/)).toBeNull();
  });
});
