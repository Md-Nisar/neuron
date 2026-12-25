import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { accessibilityViolations } from "@/test/axe";
import { jsonResponse } from "@/test/sse";

import { UsageSection } from "./UsageSection";

const USAGE = {
  tokens: { used: 1500, limit: 1000000 },
  token_window_seconds: 3600,
  runs: { used: 2, limit: 20 },
  documents: { used: 7, limit: 10000 },
  bytes: { used: 5 * 1024 ** 2, limit: 10 * 1024 ** 3 },
};

function setup(answer: Response) {
  const fetch = vi.fn<typeof globalThis.fetch>(() => Promise.resolve(answer));
  const deps = { apiUrl: "http://api", getAccessToken: () => "t", onSessionEnded: vi.fn(), fetch };
  return { fetch, view: render(<UsageSection deps={deps} />) };
}

const shown = () => screen.queryAllByRole("listitem").map((item) => item.textContent);

describe("a company's usage", () => {
  it("shows each total beside its limit", async () => {
    const { fetch, view } = setup(jsonResponse(200, USAGE));
    expect(await screen.findByText("Tokens in the last 60 minutes:")).toBeInTheDocument();
    expect(shown()).toEqual([
      `Tokens in the last 60 minutes: ${(1500).toLocaleString()} of ${(1000000).toLocaleString()}`,
      "Answers being written now: 2 of 20",
      `Documents: 7 of ${(10000).toLocaleString()}`,
      "Document storage: 5.0 MB of 10.0 GB",
    ]);
    expect((fetch.mock.calls[0]?.[0] as URL).pathname).toBe("/v1/workspace/usage");
    expect(await accessibilityViolations(view.container)).toEqual([]);
  });

  it("leaves documents out while knowledge is off", async () => {
    setup(jsonResponse(200, { ...USAGE, documents: null, bytes: null }));
    expect(await screen.findByText("Tokens in the last 60 minutes:")).toBeInTheDocument();
    expect(shown()).toHaveLength(2);
  });

  it("says why it cannot be shown", async () => {
    setup(jsonResponse(403, { detail: "workspace_role_insufficient" }));
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(shown()).toEqual([]);
  });
});
