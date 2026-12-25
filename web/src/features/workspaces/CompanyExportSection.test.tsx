import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import * as exportData from "@/features/data/exportData";
import { accessibilityViolations } from "@/test/axe";
import { jsonResponse } from "@/test/sse";

import { CompanyExportSection } from "./CompanyExportSection";

const BODY = {
  workspace_id: "0a000000-0000-4000-8000-00000000000a",
  exported_at: "2026-12-24T10:00:00Z",
  members: [{ display_name: "Olga", role: "owner" }],
  knowledge_bases: [{ name: "Plans", documents: [] }],
  knowledge_bases_not_included: 0,
};

function setup(answer: Response) {
  const fetch = vi.fn<typeof globalThis.fetch>(() => Promise.resolve(answer));
  const saved = vi.spyOn(exportData, "downloadText").mockImplementation(() => undefined);
  const deps = {
    apiUrl: "http://api",
    getAccessToken: () => "t",
    onSessionEnded: vi.fn(),
    fetch,
    company: "Acme Ltd",
  };
  const view = render(<CompanyExportSection deps={deps} />);
  return { fetch, saved, view, user: userEvent.setup() };
}

const button = () => screen.getByRole("button", { name: "Download company data" });

describe("a company's export", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("saves what the server sent as a file named after the company", async () => {
    const { fetch, saved, view, user } = setup(jsonResponse(200, BODY));
    expect(fetch).not.toHaveBeenCalled();
    await user.click(button());
    expect(await screen.findByText("The file was downloaded.")).toBeInTheDocument();
    expect((fetch.mock.calls[0]?.[0] as URL).pathname).toBe("/v1/workspace/export");
    const [text, name] = saved.mock.calls[0] ?? [];
    expect(JSON.parse(text ?? "")).toEqual(BODY);
    expect(name).toMatch(/^neuron-export-Acme-Ltd-/);
    expect(await accessibilityViolations(view.container)).toEqual([]);
  });

  it("says what is missing from the file", async () => {
    const { user } = setup(jsonResponse(200, { ...BODY, knowledge_bases_not_included: 2 }));
    await user.click(button());
    expect(await screen.findByText(/roles you don't have: 2 knowledge bases/)).toBeInTheDocument();
  });

  it("warns that knowledge bases are missing while knowledge is off", async () => {
    const off = { ...BODY, knowledge_bases: null, knowledge_bases_not_included: null };
    const { user } = setup(jsonResponse(200, off));
    await user.click(button());
    expect(await screen.findByText(/knowledge is switched off/)).toBeInTheDocument();
  });

  it.each([
    ["a refusal", jsonResponse(403, { detail: "workspace_role_insufficient" })],
    ["an answer that is no export", jsonResponse(200, { members: [] })],
  ])("saves nothing after %s", async (_, answer) => {
    const { saved, user } = setup(answer);
    await user.click(button());
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(saved).not.toHaveBeenCalled();
  });
});
