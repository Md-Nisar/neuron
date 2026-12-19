import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { accessibilityViolations } from "@/test/axe";

import { stepLabel, Steps, stepsOf, stepsSummary } from "./Steps";

describe("steps", () => {
  it("folds repeats of one tool in a row, keeping order", () => {
    expect(
      stepsOf(["search_knowledge", "search_knowledge", "data_ask", "search_knowledge"]),
    ).toEqual([
      { name: "search_knowledge", count: 2 },
      { name: "data_ask", count: 1 },
      { name: "search_knowledge", count: 1 },
    ]);
  });

  it("names known tools in plain words and shows an unknown name safely", () => {
    expect(stepLabel("search_knowledge", true)).toBe("Searching your documents");
    expect(stepLabel("data_query_metric", false)).toBe("Queried your data");
    expect(stepLabel("constructor", false)).toBe("Used constructor");
    expect(stepLabel("evil\u202Eexe", false)).toBe("Used evil[U+202E]exe");
  });

  it("sums up a finished run, each distinct step once", () => {
    const steps = stepsOf(["search_knowledge", "data_ask", "data_query_metric"]);

    expect(stepsSummary(steps)).toBe("Searched your documents · Queried your data");
  });
});

describe("Steps", () => {
  it("shows nothing before the first tool call", () => {
    const { container } = render(<Steps toolCalls={[]} working />);

    expect(container).toBeEmptyDOMElement();
  });

  it("is open while the run works, with the current step running", async () => {
    const { container } = render(<Steps toolCalls={["search_knowledge", "data_ask"]} working />);

    const trigger = screen.getByRole("button", { name: "Querying your data…" });
    expect(trigger).toHaveAttribute("aria-expanded", "true");
    const steps = screen.getByRole("list", { name: "Steps" });
    expect(steps).toHaveTextContent("Searched your documents");
    expect(steps).toHaveTextContent("Querying your data");
    expect(await accessibilityViolations(container)).toEqual([]);
  });

  it("folds to a summary once the answer arrives, and opens on request", async () => {
    const user = userEvent.setup();
    const { rerender } = render(<Steps toolCalls={["search_knowledge", "data_ask"]} working />);
    rerender(<Steps toolCalls={["search_knowledge", "data_ask"]} working={false} />);

    const trigger = screen.getByRole("button", {
      name: "Searched your documents · Queried your data",
    });
    expect(trigger).toHaveAttribute("aria-expanded", "false");

    await user.click(trigger);

    expect(trigger).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByRole("list", { name: "Steps" })).toHaveTextContent(
      "Searched your documents",
    );
  });

  it("counts repeats of a step", () => {
    render(<Steps toolCalls={["search_knowledge", "search_knowledge"]} working />);

    expect(screen.getByRole("list", { name: "Steps" })).toHaveTextContent("×2");
  });
});
