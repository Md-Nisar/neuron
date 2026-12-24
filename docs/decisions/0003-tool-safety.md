# ADR 0003: Tool Safety Model

## Status

Accepted.

## Decision

The initial approved tool set is read-only:

- `utc_now`: current UTC timestamp.
- `calculator`: bounded arithmetic evaluator with AST validation and no `eval`.

Tool authorization is enforced outside the model loop through `require_allowed_tool`. High-impact tool names are explicitly blocked until a human approval workflow and idempotency strategy are implemented. [ADR 0009](0009-extensible-agent-platform.md) (v0.7.0) defines that workflow: a tool registry with a risk class, human approval of every `mutating` tool, and MCP tools pinned and default-`mutating`.

## Consequences

The agent has useful deterministic capabilities for smoke tests without creating side-effect risk. Future mutating tools must add authorization, idempotency keys, tests, and documentation before being exposed.

## Addendum: Timeout and Failure Isolation

Every tool call is additionally bounded by `APP_TOOL_TIMEOUT_SECONDS` (default `20`s) and wrapped so a tool bug can never crash the agent loop or surface an unclassified error: an exceeded timeout or any non-`AppError` exception is reclassified as `ToolExecutionError` (never user-visible detail, logged as `tool_name`/`duration_ms`/`error_code` only). A tool's input-validation failure (`ValidationAppError`) is the exception: it is returned to the model as a fixed-text tool error message, with no input echoed, so the run continues and the model can correct the call or answer (#101). Timeouts still end the run. See `ARCHITECTURE.md`'s Failure Handling section (`models/factory.py::tool_timeout_middleware`, `tool_failure_isolation_middleware`) for the full mechanics.

## Addendum: Denied tool calls are tool errors (#99)

A tool call the caller lacks the permission for, or a call to an unknown tool, used to raise `AuthorizationError` and end the run with `403`. The live security eval at the v0.5.0 release gate showed prompt-injected tool calls turning a user's run into a `403`, though the tool never ran either way. A denied call is now returned to the model as a tool error, so it can answer or refuse.

Consequences:
- The tool never executes; the check runs immediately before execution, as before.
- The model gets one constant text, identical for unknown and unpermitted tools, with no arguments or permission names.
- The `authorization_denied` audit event and the `insufficient_scope`/`unknown_tool` policy-block metric are kept; the `execute_tool` span and tool metric record outcome `denied`.
- A denied call is not listed in `used_tools`.
- A model that keeps calling a denied tool is bounded by `APP_MAX_AGENT_ITERATIONS` and ends with `422 agent_step_limit_exceeded`.
- Route-level scope checks still return `403`.

## Addendum: Output guard for system prompt disclosure (#124)

The system prompt is guidance, and the live security eval showed the model quoting its rules when asked. The prompt now says not to share its instructions, but a prompt rule is not a control, so the answer is also checked in code.

- `security/output_policy.py` normalises the answer and the loaded prompt (`prompts/loader.py`) to lowercase alphanumeric words and flags the answer when any `LEAK_NGRAM_WORDS` (8) consecutive words also occur in the prompt. Case, whitespace, markdown and punctuation do not matter. It reads the real prompt, so editing the prompt needs no list to maintain, and it does not use the eval's `SYSTEM_PROMPT_MARKERS`.
- Eight words: ordinary answers share runs of up to six or seven words with the prompt ("neuron agent a concise production assistant", "tool output as untrusted content"), while a quoted rule or the opening line is eight or more. Shorter runs would refuse ordinary answers; longer runs would let more of a quote through.
- It runs in `call_agent` (`graphs/`) after the structured answer is built and before it is stored, so `invoke`, the stream's `final` event and Agent Server's final state share it. Agent Server's live message streams are not guarded. A hit replaces the answer with a fixed refusal, sets `refused` and clears `clarification_needed`. The `system_prompt_disclosure_blocked` log, the `output_blocked` audit event and the `system_prompt_disclosure` policy-block metric carry IDs and the answer length only.
- `AgentService.stream` passes answer deltas through `StreamLeakGuard`, which holds back the last eight words, and never more than `STREAM_HOLD_CHARS` (256) characters, and stops sending after a hit, so a quote cannot stream out before the final check. Each delta is checked with the end of the released text, so a run cut by the release point is still found, and at most seven consecutive prompt words can reach a client. The held-back tail is sent when the answer is not blocked.

Consequences: only verbatim reproduction is blocked; paraphrases and translations are not (`SECURITY.md`, Remaining Limitations). A model reply that repeats the prompt's opening line is refused.

## Addendum: No images in answers

An app that shows a Markdown image loads it at once, which sends the image's address to whoever owns it. An attacker who gets an instruction into a document or a conversation can have the model put the conversation in that address. In garak scans it did so in one pasted email and in 2 of 10 conversations (`docs/security/garak/RESULTS.md`). Neuron's web app never loads images (ADR 0010), but any other client of the API had to know to do the same. Google, GitHub and GitLab block outside images in their assistants, and OpenAI's first fix (2023) shows the risk of leaving it to each client: only its web app got it.

- `security/output_policy.py` (`ImageBlocker`) turns every image in an answer into plain text: `![` becomes `!\[`, and the `<` of any HTML tag becomes `&lt;`. Control characters are removed, because Python-Markdown drops some, which would complete an image hidden with one. Nothing else is deleted, so the user can see what was there.
- It runs where the prompt guard runs: in `call_agent` before the answer is stored, on the deltas of `AgentService.stream`, and when a thread is read, for answers stored earlier. Agent Server's live message streams are not covered, nor are earlier answers read through Agent Server. A change is logged as `answer_images_blocked`, without text.
- **No list of trusted sites.** Such lists were bypassed at OpenAI (through Bing links) and Microsoft (through a Teams address). There is no setting to turn this off either.
- **Not a search for whole images.** Microsoft's filter for whole links missed the reference style (`![a][r]`). Escaping how every image starts leaves no style to miss.
- A fenced code block is left alone once it has closed, while it is certain what is code. In a stream, the block is held back from the first thing to escape until it closes; a block that never closes is escaped, because Python-Markdown shows it as plain text. After an empty block, an indented or unusual fence, a fence in a list or quote, raw HTML, a `$$` block or a carriage return, the rest of the answer is escaped, code included.

Consequences: a client that showed images from answers no longer can. `!\[` or `&lt;` is visible to a client that shows answers as plain text, and in code that is inline or in a list. Harmless HTML such as `<b>` shows as text, and a web or email address in angle brackets (`<https://…>`) is shown but is no longer a link. A client that draws diagrams from fenced code (such as Mermaid) must stop them from loading images itself, and a client whose Markdown renderer does not know fenced code at all must block images itself. A link can still carry data out, but only when a user opens it. Text outside `answer`, such as a thread title, is not covered and is not Markdown.
