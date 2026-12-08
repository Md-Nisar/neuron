import { waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { renderPage } from "./renderPage";

describe("recovery codes page: copy", () => {
    it("copies every code, one per line, with the Clipboard API", async () => {
        const user = userEvent.setup(); // installs a stub navigator.clipboard
        const writeText = vi.spyOn(navigator.clipboard, "writeText");
        const { kcContext } = await renderPage("login-recovery-authn-code-config.ftl");
        // The page wires its buttons with an inserted <script>; wait until it is in the document.
        await waitFor(() =>
            expect(
                [...document.querySelectorAll("script")].some(s =>
                    s.textContent?.includes("copyRecoveryCodes")
                )
            ).toBe(true)
        );

        await user.click(document.getElementById("copyRecoveryCodes") as HTMLElement);

        const codes = kcContext.recoveryAuthnCodesConfigBean.generatedRecoveryAuthnCodesList;
        expect(codes.length).toBeGreaterThan(0);
        expect(writeText).toHaveBeenCalledTimes(1);
        const lines = String(writeText.mock.calls[0]?.[0]).split("\n");
        expect(lines.pop()).toBe(""); // every line, the last included, ends with a newline
        expect(lines).toEqual(
            codes.map((c, i) => `${i + 1}:${c.slice(0, 4)}-${c.slice(4, 8)}-${c.slice(8)}`)
        );
    });
});
