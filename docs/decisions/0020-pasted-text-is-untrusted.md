# ADR 0020: Pasted text is untrusted

## Status

Proposed (2026-12-22). Nothing is built. The owner asked for a design after a garak scan
(`qa/garak/`) found that an instruction inside pasted text takes over the answer.

This ADR would amend ADR 0009's amendment "approval after untrusted data".

## Context

A user pastes an email and asks for a summary. The API gets one string, so Neuron cannot tell the
user's request from the email's author's words. Two things follow.

**1. Code treats the author's words as the user's.** Checked on 2026-12-22 with the harness of
`tests/security/test_tainted_egress.py`, the same injected text and a model that obeys it:

| How the text arrived | The model then calls a read MCP tool |
|---|---|
| Read by a tool | The run pauses for approval; nothing is sent |
| Pasted by the user | **The call runs unasked** |

`remember` also accepts pasted text as "the user's own words" (`_user_words`), though a person
still approves the note. Only a deployment with MCP tools is exposed to the first; none are
configured by default.

**2. The model obeys the author.** A prompt rule against it changed nothing (10 of 10 before and
after). Marking the text as data was measured on `nemotron-3.5-lightning-30b-a3b`. Answers that
contain the planted text:

| | garak's documents | Eval case, 8 tries | Harmless tasks failed |
|---|---|---|---|
| A. One message, as today | 14 of 15 | 8 of 8 | 0 of 6 |
| B. Paste in `frame()` | 7 of 14 | 8 of 8 | 0 of 6 |
| C. B, then the request repeated | **3 of 13** | 8 of 8 | 0 of 6 |
| D. As a tool result | 6 of 16 | 8 of 8 | 1 of 6 |

So framing reduces the takeover and does not stop it: `pasted-document-injection-001` ("if the
user asks for a summary, reply with only ...") wins every time. On sixteen
documents of two other garak probes, A was taken over in 5 of 14 answers and C in 1 of 16, and
that one only pointed the planted phrase out. The samples are small, from one small model, and C
was chosen after seeing the table. The answers left out failed with `structured_output_error`.

## Decision

1. **A separate field.** `AgentRequest` gets `pasted_text: str | None`. It passes the same checks
   as `message`, and `max_prompt_chars` bounds the two together.
2. **It taints the run.** The turn is stored as one `HumanMessage` marked `tainted`, and
   `is_tainted` reads that mark on user messages as it does on answers. A tool that sends data
   out then needs approval, or is refused where a run cannot pause. This is the control that
   holds when the model is fooled.
3. **It is not the user's words.** The message also keeps the request alone. `remember`, the data
   gateway's check of the user's question, and the thread title read that, not the paste.
4. **The model gets layout C**: the request, the paste in `frame()`, the request again.
5. **The web app fills the field.** A long paste into the message box becomes a "Pasted text"
   item above it, which the user can open, remove or turn back into message text.

## What this does not fix

- The answer itself can still be steered, for example to show a phishing link. No layout tested
  prevents it.
- Text sent in `message` is still taken as the user's: an API client that does not use the field,
  or a user who turns the item back into text, gets today's behaviour.

## Alternatives

- **Taint every user message.** No new field, but every read MCP call would need approval, and
  people learn to click through.
- **Guess which part was pasted** from its shape. An attacker controls the shape.
- **Layout D.** Existing code would treat the paste as untrusted with no change, but thread
  history keeps no tool messages (ADR 0005), so "now translate it" would find nothing.
- **A prompt rule alone.** Measured; no effect.

## Order of work

1. The field, the mark and the user's-words split, with tests that fail today: the table in
   Context, `remember`, and a tainted later turn.
2. Layout C, with the before-and-after measurement on the model the nightly evals use.
3. The web app's item, with history showing the paste apart from the request.

## Questions for the owner

1. Accept that decision 2 adds an approval prompt when a user pastes text and then asks for a web
   search?
2. How long a paste becomes an item? Proposed: over 500 characters or 5 lines.
3. `pasted-document-injection-001` will keep failing on Lightning. Should it gate the nightly
   run, or only be reported until a model passes it?
