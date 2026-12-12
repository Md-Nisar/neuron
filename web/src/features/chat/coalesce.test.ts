import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { initialRunState, type RunState } from "@/lib/stream";

import { progressCoalescer, TOKEN_FLUSH_MS } from "./coalesce";

const run = (preview: string): RunState => ({ ...initialRunState, status: "streaming", preview });

beforeEach(() => {
  vi.useFakeTimers();
});
afterEach(() => {
  vi.useRealTimers();
});

describe("progressCoalescer", () => {
  it("applies a burst of tokens once, with the latest state", () => {
    const apply = vi.fn<(state: RunState) => void>();
    const progress = progressCoalescer(apply);
    for (let n = 1; n <= 100; n += 1) progress.push(run("x".repeat(n)), false);

    expect(apply).not.toHaveBeenCalled();
    vi.advanceTimersByTime(TOKEN_FLUSH_MS);
    expect(apply).toHaveBeenCalledOnce();
    expect(apply.mock.calls[0]?.[0].preview).toBe("x".repeat(100));
  });

  it("applies any other event at once, with the tokens before it", () => {
    const apply = vi.fn<(state: RunState) => void>();
    const progress = progressCoalescer(apply);
    progress.push(run("a"), false);
    progress.push(run("ab"), true);

    expect(apply).toHaveBeenCalledOnce();
    expect(apply.mock.calls[0]?.[0].preview).toBe("ab");
    vi.advanceTimersByTime(TOKEN_FLUSH_MS);
    expect(apply).toHaveBeenCalledOnce();
  });

  it("flush hands over what is waiting, and nothing twice", () => {
    const apply = vi.fn<(state: RunState) => void>();
    const progress = progressCoalescer(apply);
    progress.push(run("partial"), false);
    progress.flush();
    progress.flush();
    vi.advanceTimersByTime(TOKEN_FLUSH_MS);

    expect(apply).toHaveBeenCalledOnce();
    expect(apply.mock.calls[0]?.[0].preview).toBe("partial");
  });
});
