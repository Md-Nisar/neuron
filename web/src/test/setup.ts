import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";

// jsdom has no layout, so no ResizeObserver; Radix tooltips measure their trigger with one.
if (!("ResizeObserver" in globalThis)) {
  globalThis.ResizeObserver = class {
    // jsdom does no layout, so there is never anything to observe.
    observe(): void {
      /* nothing to observe */
    }
    unobserve(): void {
      /* nothing to stop observing */
    }
    disconnect(): void {
      /* nothing to disconnect */
    }
  };
}

afterEach(cleanup);
