import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";

import { SignedInView } from "@/SignedInView";
import type { ThreadListProps } from "@/features/threads/ThreadList";
import { fakeApi } from "@/test/dataApi";
import { controlledStream, frame, sseResponse, streamOf } from "@/test/sse";

// Counted stand-ins: how often each message's text renders, and the props the list receives.
const rendered = vi.hoisted(() => new Map<string, number>());
const listProps = vi.hoisted((): ThreadListProps[] => []);
vi.mock("@/features/chat/Markdown", () => ({
  Markdown: ({ text }: { text: string }) => {
    rendered.set(text, (rendered.get(text) ?? 0) + 1);
    return <p>{text}</p>;
  },
}));
vi.mock("@/features/threads/ThreadList", () => ({
  ThreadList: (props: ThreadListProps) => {
    listProps.push(props);
    return null;
  },
}));

const THREAD = "2f7c1e0a-3b4d-4c5e-8f60-718293a4b5c6";
const started = frame("run_started", { request_id: "r1", thread_id: THREAD });
const final = (answer: string) =>
  frame("final", {
    status: "completed",
    request_id: "r1",
    thread_id: THREAD,
    answer,
    used_tools: [],
    confidence: 1,
    refused: false,
    clarification_needed: false,
  });

afterEach(() => {
  vi.unstubAllGlobals();
});

it("renders only the streaming reply while it streams, and gives the list stable props", async () => {
  const api = fakeApi({ memories: [], threads: [] });
  const hold = controlledStream();
  const replies = [
    sseResponse(streamOf([started, final("an earlier answer"), frame("done", {})])),
    sseResponse(hold.stream),
  ];
  vi.stubGlobal(
    "fetch",
    vi.fn<typeof fetch>((input, init) => {
      const url = new URL(input instanceof URL ? input.href : (input as string));
      if (url.pathname !== "/v1/agent/stream") return api.fetch(input, init);
      const next = replies.shift();
      return next === undefined ? Promise.reject(new Error("no reply")) : Promise.resolve(next);
    }),
  );
  render(
    <SignedInView
      auth={{
        displayName: "alice",
        getAccessToken: () => "tok-1",
        sessionEnded: vi.fn(),
        signOut: vi.fn(),
      }}
      apiUrl="http://127.0.0.1:8000"
      maxChars={12_000}
    />,
  );
  const user = userEvent.setup();
  const box = screen.getByRole("textbox", { name: "Message" });
  await user.click(box);
  await user.paste("first");
  await user.click(screen.getByRole("button", { name: "Send" }));
  await screen.findByText("an earlier answer");
  const before = rendered.get("an earlier answer");
  const listedBefore = listProps.length;

  await user.type(box, "second");
  await user.click(screen.getByRole("button", { name: "Send" }));
  hold.push(started);
  let text = "";
  for (const word of ["one", " two", " three", " four"]) {
    text += word;
    hold.push(frame("token", { text: word }));
    await screen.findByText(text);
  }

  expect(rendered.get("an earlier answer")).toBe(before);
  const during = listProps.slice(listedBefore);
  expect(during.length).toBeGreaterThan(0);
  for (const props of during) {
    expect(props.deps).toBe(during[0]?.deps);
    expect(props.onOpen).toBe(during[0]?.onOpen);
    expect(props.onDeleted).toBe(during[0]?.onDeleted);
  }
});
