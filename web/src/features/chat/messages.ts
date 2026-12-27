import type { Failure } from "./chatState";

function again(seconds: number | null): string {
  if (seconds === null) return "Try again shortly.";
  if (seconds < 120)
    return `Try again in ${String(seconds)} ${seconds === 1 ? "second" : "seconds"}.`;
  return `Try again in ${String(Math.ceil(seconds / 60))} minutes.`;
}

/** Fixed wording per reason. Server and model text is never used for these messages. */
export function failureText(failure: Failure): string {
  const { kind, retryAfterSeconds } = failure;
  switch (kind) {
    case "session_ended":
    case "unauthorized":
      return "Your session ended. Please sign in again.";
    case "forbidden":
      return "You do not have permission to do that.";
    case "not_found":
      return "That conversation could not be found. Start a new conversation.";
    case "thread_busy":
      return "The previous reply is still finishing. Try again in a moment.";
    case "approval_pending":
      return "A tool call is waiting for your approval. Decide it before sending more.";
    case "conflict":
      return "That conflicted with another request. Try again.";
    case "rate_limited":
      if (failure.code === "quota_exceeded")
        return `You have used your token budget for now. ${again(retryAfterSeconds)}`;
      if (failure.code === "workspace_quota_exceeded")
        return `Your company has used its token budget for now. ${again(retryAfterSeconds)}`;
      if (failure.code === "workspace_too_many_concurrent_runs")
        return `Your company has too many replies in progress. ${again(retryAfterSeconds)}`;
      return `Too many requests. ${again(retryAfterSeconds)}`;
    case "invalid_request":
      return "That message was rejected. Check it and try again.";
    case "unavailable":
      return "The service is unavailable right now. Try again shortly.";
    case "server_error":
      return "Something went wrong on the server. Try again.";
    case "network":
      return "Could not reach the server. Check your connection and try again.";
    case "stream_interrupted":
      return "The connection was lost before the reply finished.";
    case "protocol_error":
    case "event_too_large":
      return "The reply could not be read.";
    case "cancelled":
      return "The decision was cancelled before it was confirmed. You can try again.";
    // The codes a run that started can end with (`errors/base.py`).
    case "rate_limit_error":
      return "The AI model is busy right now. Wait a minute, then try again.";
    case "run_timeout":
    case "provider_timeout_error":
      return "The reply took too long. Try again, or ask for less at once.";
    case "agent_step_limit_exceeded":
      return "This question needed too many steps. Try asking for one part at a time.";
    case "no_result":
      return "The reply ended without an answer.";
    default:
      return "The reply failed. Try again.";
  }
}

/** Why opening an earlier conversation failed. */
export function openFailureText(failure: Failure): string {
  return failure.kind === "unexpected"
    ? "That conversation could not be opened. Try again."
    : failureText(failure);
}

export const APPROVAL_TEXT = {
  deciding: "Sending your decision…",
  approved: "You approved this.",
  rejected: "You rejected this.",
  unavailable:
    "This request is no longer available. It may have been decided in another tab, or it expired.",
  tooLong:
    "The details are too long to show in full, so this cannot be approved. You can reject it.",
} as const;

export function draftProblemText(
  problem: "empty" | "too_long" | "control_characters",
  max: number,
): string {
  switch (problem) {
    case "empty":
      return "Write a message first.";
    case "too_long":
      return `That message is too long. The limit is ${String(max)} characters.`;
    case "control_characters":
      return "That message contains characters that cannot be sent.";
  }
}
