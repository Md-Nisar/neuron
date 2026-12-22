import { describe, expect, it } from "vitest";

import {
  characterCount,
  checkDraft,
  DEFAULT_MAX_PROMPT_CHARS,
  isLongPaste,
  maxPromptChars,
} from "./limits";

describe("checkDraft", () => {
  it("accepts ordinary text and trims it, like the server", () => {
    expect(checkDraft("  hello \n")).toEqual({ text: "hello", problem: null });
  });

  it("allows tab, newline and carriage return inside the message", () => {
    expect(checkDraft("a\tb\nc\r\nd").problem).toBeNull();
  });

  it.each(["", "   ", "\n\t "])("refuses an empty message (%j)", (draft) => {
    expect(checkDraft(draft).problem).toBe("empty");
  });

  it.each(["a\u0000b", "a\u0007b", "a\u001bb", "a\u007fb", "a\u0085b", "a\u009fb"])(
    "refuses control characters (%j)",
    (draft) => {
      expect(checkDraft(draft).problem).toBe("control_characters");
    },
  );

  it("counts the limit after trimming and at the exact boundary", () => {
    expect(checkDraft(` ${"a".repeat(100)} `, 100).problem).toBeNull();
    expect(checkDraft("a".repeat(101), 100).problem).toBe("too_long");
  });

  it("counts code points like the server, so an emoji is one character", () => {
    expect(characterCount("😀😀")).toBe(2);
    expect(checkDraft("😀".repeat(100), 100).problem).toBeNull();
    expect(checkDraft("😀".repeat(101), 100).problem).toBe("too_long");
  });
});

describe("pasted text", () => {
  it("is long over 500 characters or 5 lines", () => {
    expect(isLongPaste("a".repeat(500))).toBe(false);
    expect(isLongPaste("a".repeat(501))).toBe(true);
    expect(isLongPaste("1\n2\n3\n4\n5")).toBe(false);
    expect(isLongPaste("1\n2\n3\n4\n5\n6")).toBe(true);
    expect(isLongPaste("\n".repeat(20))).toBe(false); // nothing to keep apart
  });

  it("shares the message's limit and rules, and needs a message", () => {
    expect(checkDraft("a".repeat(40), 100, "b".repeat(60)).problem).toBeNull();
    expect(checkDraft("a".repeat(40), 100, "b".repeat(61)).problem).toBe("too_long");
    expect(checkDraft("a", 100, "b\u0000").problem).toBe("control_characters");
    expect(checkDraft(" ", 100, "b").problem).toBe("empty");
  });
});

describe("maxPromptChars", () => {
  it("defaults to the server's default", () => {
    expect(maxPromptChars({})).toBe(DEFAULT_MAX_PROMPT_CHARS);
    expect(DEFAULT_MAX_PROMPT_CHARS).toBe(12_000);
  });

  it("reads a valid setting and ignores nonsense", () => {
    expect(maxPromptChars({ VITE_MAX_PROMPT_CHARS: "5000" })).toBe(5000);
    for (const bad of ["abc", "50", "999999", "1.5", ""]) {
      expect(maxPromptChars({ VITE_MAX_PROMPT_CHARS: bad })).toBe(DEFAULT_MAX_PROMPT_CHARS);
    }
  });
});
