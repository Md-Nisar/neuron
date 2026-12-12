import { render } from "@testing-library/react";
import ReactMarkdown from "react-markdown";
import { describe, expect, it, vi } from "vitest";

import { Markdown } from "./Markdown";

// The real renderer, counted: parsing is the costly part of rendering a message.
vi.mock("react-markdown", async (importOriginal) => {
  const actual = await importOriginal<typeof import("react-markdown")>();
  return { ...actual, default: vi.fn(actual.default) };
});

describe("Markdown", () => {
  it("parses a message again only when its text changes", () => {
    const parse = vi.mocked(ReactMarkdown);
    parse.mockClear();
    const { rerender, container } = render(<Markdown text="**same** text" />);
    rerender(<Markdown text="**same** text" />);
    rerender(<Markdown text="**same** text" />);
    expect(parse).toHaveBeenCalledOnce();

    rerender(<Markdown text="**new** text" />);
    expect(parse).toHaveBeenCalledTimes(2);
    expect(container.querySelector("strong")?.textContent).toBe("new");
  });
});
