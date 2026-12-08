import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ThemeProvider, useTheme } from "../components/ThemeProvider";

describe("ThemeProvider", () => {
    it("keeps the same context value across re-renders while the theme is unchanged", () => {
        const seen: unknown[] = [];
        function Probe() {
            seen.push(useTheme());
            return null;
        }
        const { rerender } = render(
            <ThemeProvider>
                <Probe />
            </ThemeProvider>
        );
        rerender(
            <ThemeProvider>
                <Probe />
            </ThemeProvider>
        );

        expect(seen).toHaveLength(2);
        expect(seen[1]).toBe(seen[0]);
    });
});
