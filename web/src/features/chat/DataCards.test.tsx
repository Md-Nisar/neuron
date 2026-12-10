import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { parseGrounding, type DataCitation } from "@/lib/stream";
import { accessibilityViolations } from "@/test/axe";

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
  row_count: 1,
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
    const certified = screen.getByRole("region", { name: "Certified data" });
    const exploratory = screen.getByRole("region", { name: "Exploratory data" });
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

  it.each([
    { ...CERTIFIED, trust: "trusted" },
    { ...CERTIFIED, sql: 1 },
    { ...CERTIFIED, terms: [{ id: "x", name: "y", kind: "column" }] },
    { ...CERTIFIED, row_count: -1 },
  ])("refuses a malformed citation", (bad) => {
    expect(() => parseGrounding({ ...payload, data_citations: [bad] })).toThrow(TypeError);
  });
});
