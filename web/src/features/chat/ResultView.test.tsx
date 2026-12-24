import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { DataResult, FlintChart } from "@/lib/stream";
import { accessibilityViolations } from "@/test/axe";

import { ResultView } from "./ResultView";

// The real renderer needs a browser's SVG layout; the e2e test draws it under the deployed CSP.
const drawChart = vi.hoisted(() => vi.fn());
vi.mock("./vegaChart", () => ({ drawChart }));

const BARS: DataResult = {
  columns: [
    { name: "department", type: "string", masked: false },
    { name: "headcount", type: "number", masked: false },
  ],
  rows: [
    ["Engineering", 42],
    ["Sales", 17],
  ],
  truncated: true,
};

describe("a chartable result (ADR 0018 decisions 3 to 5)", () => {
  beforeEach(() => {
    drawChart.mockReset();
  });

  it("draws the chart the rules chose, with a switch to its table", async () => {
    const remove = vi.fn();
    drawChart.mockResolvedValue(remove);
    const { container, unmount } = render(<ResultView result={BARS} />);
    const label = "Bar chart of headcount by department, 2 rows";
    await waitFor(() => {
      expect(drawChart).toHaveBeenCalledTimes(1);
    });
    expect(drawChart.mock.calls[0]?.slice(1)).toEqual([
      { kind: "bar", x: "department", y: "headcount" },
      BARS,
      label,
    ]);
    expect(screen.getByRole("button", { name: "Chart" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByText("First 2 rows: the result was cut to fit.")).toBeVisible();
    expect(await accessibilityViolations(container)).toEqual([]);

    await userEvent.click(screen.getByRole("button", { name: "Table" }));
    expect(screen.getByRole("table", { name: label })).toBeInTheDocument();
    expect(remove).toHaveBeenCalledTimes(1); // the chart is taken down with its view
    expect(await accessibilityViolations(container)).toEqual([]);
    unmount();
  });

  it("shows the table when the chart cannot be drawn", async () => {
    drawChart.mockRejectedValue(new Error("no"));
    render(<ResultView result={BARS} />);
    expect(
      await screen.findByText("The chart could not be drawn; here are the rows."),
    ).toBeVisible();
    expect(screen.getByRole("table")).toBeInTheDocument();
  });

  it("renders nothing for a result the rules do not chart", () => {
    const { container } = render(<ResultView result={{ ...BARS, rows: [["Engineering", 42]] }} />);
    expect(container).toBeEmptyDOMElement();
    expect(drawChart).not.toHaveBeenCalled();
  });
});

// ADR 0019: the model's chart is drawn by Flint, with the rule chart and then the table behind it.
const drawFlintChart = vi.hoisted(() => vi.fn());
vi.mock("./flintChart", () => ({ drawFlintChart }));

const CHART: FlintChart = {
  chart_spec: {
    chartType: "Lollipop Chart",
    title: "Staff",
    encodings: { x: "department", y: "headcount" },
  },
};

describe("the model's chart (ADR 0019 decision 5)", () => {
  beforeEach(() => {
    drawChart.mockReset();
    drawFlintChart.mockReset();
  });

  it("is drawn by Flint over the citation's rows, named by its type and title", async () => {
    drawFlintChart.mockResolvedValue(vi.fn());
    const { container } = render(<ResultView result={BARS} chart={CHART} />);
    await waitFor(() => {
      expect(drawFlintChart).toHaveBeenCalledTimes(1);
    });
    expect(drawFlintChart.mock.calls[0]?.slice(1)).toEqual([CHART, BARS]);
    expect(screen.getByRole("img", { name: "Lollipop Chart: Staff, 2 rows" })).toBeVisible();
    expect(drawChart).not.toHaveBeenCalled();
    expect(await accessibilityViolations(container)).toEqual([]);
  });

  it("falls back to the rule chart when Flint cannot draw it", async () => {
    drawFlintChart.mockRejectedValue(new Error("no"));
    drawChart.mockResolvedValue(vi.fn());
    render(<ResultView result={BARS} chart={CHART} />);
    expect(
      await screen.findByRole("img", { name: "Bar chart of headcount by department, 2 rows" }),
    ).toBeVisible();
    await waitFor(() => {
      expect(drawChart).toHaveBeenCalledTimes(1);
    });
  });

  it("falls back to the table when there is no rule chart either", async () => {
    drawFlintChart.mockRejectedValue(new Error("no"));
    const words: DataResult = {
      columns: [{ name: "note", type: "string", masked: false }],
      rows: [["a"], ["b"]],
      truncated: false,
    };
    render(<ResultView result={words} chart={CHART} />);
    expect(
      await screen.findByText("The chart could not be drawn; here are the rows."),
    ).toBeVisible();
    expect(screen.getByRole("table")).toBeInTheDocument();
    expect(drawChart).not.toHaveBeenCalled();
  });
});
