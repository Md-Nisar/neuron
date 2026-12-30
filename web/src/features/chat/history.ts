import { count, list, record, str } from "@/features/data/parse";
import { parseGrounding, SAFE_ID, type Grounding } from "@/lib/stream";

import type { ChatMessage, SkippedTool } from "./chatState";

/** Shape checks for `GET /v1/threads/{id}/messages`, and its mapping onto chat messages. */

const MAX_NAME_CHARS = 64;
const STATUSES = ["pending", "completed", "failed", "rejected"] as const;
type ToolStatus = (typeof STATUSES)[number];

export interface HistoryMessage extends Grounding {
  role: "user" | "assistant";
  content: string;
  pastedText: string | null;
  tools: { name: string; status: ToolStatus }[];
  runId: string | null;
}

export interface HistoryPage {
  messages: HistoryMessage[];
  total: number;
}

function parseMessage(value: unknown): HistoryMessage {
  const item = record(value);
  const role = str(item, "role");
  if (role !== "user" && role !== "assistant") throw new TypeError("shape");
  const calls = item["tool_calls"] === undefined ? [] : list(item, "tool_calls");
  // Only an answer carries a run; the ID becomes a URL path segment when it is rated.
  const run = item["run_id"];
  if (run !== undefined && run !== null && (typeof run !== "string" || !SAFE_ID.test(run)))
    throw new TypeError("shape");
  const pasted = item["pasted_text"] ?? null;
  if (pasted !== null && typeof pasted !== "string") throw new TypeError("shape");
  return {
    role,
    content: str(item, "content"),
    pastedText: pasted,
    ...parseGrounding(item),
    runId: run ?? null,
    tools: calls.map((call) => {
      const entry = record(call);
      const status = str(entry, "status");
      if (!STATUSES.includes(status as ToolStatus)) throw new TypeError("shape");
      // The summary of the arguments is not shown: the approval card shows them in full.
      return { name: str(entry, "name").slice(0, MAX_NAME_CHARS), status: status as ToolStatus };
    }),
  };
}

export function parseHistory(body: unknown): HistoryPage {
  const page = record(body);
  return { messages: list(page, "messages").map(parseMessage), total: count(page, "total") };
}

/** What the server recorded for each tool call, never inferred from the assistant's wording. */
export function toChatMessages(history: HistoryMessage[], newId: () => string): ChatMessage[] {
  return history.map((message) => {
    const skipped: SkippedTool[] = message.tools
      .filter((tool) => tool.status !== "completed")
      .map((tool) => ({ name: tool.name, why: tool.status as SkippedTool["why"] }));
    return {
      id: newId(),
      role: message.role,
      text: message.content,
      pastedText: message.pastedText,
      toolCalls: message.tools.filter((tool) => tool.status === "completed").map((t) => t.name),
      skipped,
      runId: message.runId,
      status: skipped.some((tool) => tool.why === "pending") ? "needs_approval" : "done",
      failure: null,
      approval: null,
      citations: message.citations,
      grounded: message.grounded,
      dataCitations: message.dataCitations,
      numbersUnmatched: message.numbersUnmatched,
      plainLinks: message.plainLinks,
    };
  });
}
