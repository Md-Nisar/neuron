import type { RunState } from "@/lib/stream";

/** How long streamed tokens may wait before the screen shows them. */
export const TOKEN_FLUSH_MS = 50;

/**
 * Hands run state to `apply` at most once per `TOKEN_FLUSH_MS` while only tokens arrive, and at
 * once for any other event. A model can stream hundreds of tokens a second; rendering each one
 * re-renders the whole conversation, so the latest state replaces any that is still waiting.
 * Call `flush` before anything else is dispatched for the run, so nothing that arrived is lost.
 */
export function progressCoalescer(apply: (run: RunState) => void): {
  push: (run: RunState, urgent: boolean) => void;
  flush: () => void;
} {
  let waiting: RunState | null = null;
  let timer: ReturnType<typeof setTimeout> | null = null;
  const flush = (): void => {
    if (timer !== null) clearTimeout(timer);
    timer = null;
    if (waiting === null) return;
    const run = waiting;
    waiting = null;
    apply(run);
  };
  return {
    push(run, urgent) {
      waiting = run;
      if (urgent) flush();
      else timer ??= setTimeout(flush, TOKEN_FLUSH_MS);
    },
    flush,
  };
}
