import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";

import { AuthProvider, useAuth } from "./AuthProvider";
import type { AuthSession } from "./session";

afterEach(() => {
  window.history.replaceState(null, "", "/");
});

function SignIn() {
  const { signIn } = useAuth();
  return <button onClick={signIn}>Sign in</button>;
}

it("comes back to an invitation link after signing in", async () => {
  window.history.replaceState(null, "", "/?a=1#join=abc");
  const signIn = vi.fn();
  const snapshot = { status: "signed_out" };
  const session = {
    init: vi.fn(),
    subscribe: () => () => undefined,
    getSnapshot: () => snapshot,
    signIn,
  } as unknown as AuthSession;
  render(
    <AuthProvider session={session}>
      <SignIn />
    </AuthProvider>,
  );
  await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
  expect(signIn).toHaveBeenCalledWith("/?a=1#join=abc");
});
