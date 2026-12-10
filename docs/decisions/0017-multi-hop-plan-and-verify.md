# ADR 0017: Multi-hop questions through a plan-and-verify path

## Status

Proposed (2026-12-01). Not accepted, not implemented. **On hold (2026-12-01):** a throwaway
prototype of this path scored 4 of 14 multi-hop questions (7 of 14 deciding each step after the
last), while the unchanged tool loop on the same model scored 12 of 14. The evidence points at
the model, not the graph: [`rag-11.05-plan-prototype.md`](../releases/rag-11.05-plan-prototype.md). Five models on the same tool loop
(2026-12-10, [`rag-11.05-model-comparison.md`](../releases/rag-11.05-model-comparison.md)) score
0.07 to 0.85 on multi-hop: the gap follows the model, so the hold stands. Backlog story: RAG-11.05. It would amend
ADR 0001 (decision 4, "multi-agent/subgraph architecture: rejected") for this one path only, and
ADR 0014's module boundary (see decision P5). No code may be written for it until the owner
accepts this ADR. Number 0015 stays reserved for the product-direction ADR; 0016 is the Data
Gateway.

## Context

A multi-hop question names its first step only: "When did the city where the performer of *III*
was born elect its first black mayor?" The second step is named by the first step's answer, the
third by the second's. The hard-question set (RAG-13.01, version 1.2.0) has 14 such questions
from MuSiQue, 2 to 4 steps each.

What was measured (`docs/releases/rag-13.02-hard-question-baseline.md`,
`docs/releases/rag-13.04-multi-query-comparison.md`):

- **Multi-hop is the one hard-set category that fails.** Correct 0.548 over 42 runs (three
  trials); synthesis 0.966, comparison 1.000, vocabulary mismatch 0.933.
- **It fails by length.** Two-step questions: 11 of 12 runs correct. Three- and four-step
  questions: 12 of 30 (0.40).
- **The agent finds the first step and stops.** Read by hand, the wrong answers say the documents
  do not name the next thing (a song's performer, where a miniseries was filmed). Its searches
  return every required source in 0.381 of runs.
- **Two cheaper fixes were tried and did not ship.**
  - Parallel queries in one search (RAG-13.04): the agent did not write the extra queries; the
    second step is not known when the first search is written.
  - A prompt rule to search for whatever a passage names next (2026-11-30): +2 correct runs of 42,
    within the variation between trials, and input tokens p95 rose from 17.8k to 40.2k, over the
    30k RAG-14.01 budget.
- **Retrieval can find each step when it is asked the right question.** An upper-bound check
  (2026-12-01, retrieval only, no chat model): each of the 14 questions was split into MuSiQue's
  own published steps, each step searched as the tool searches (hybrid, reranked), with the
  earlier steps' true answers filled in. 42 of 43 steps found their source in the top 5 (39 at
  rank 1), and all steps were found for 13 of 14 questions. The one miss is a MuSiQue step
  phrased as a fact triple ("Saint Paul shares border with"). The agent's own searches find all
  sources in 0.381 of runs. A real plan must write the steps and read each answer itself, so
  this is a ceiling, not a forecast; the eval in P4 measures the real thing.

So the failure is not retrieval, and not the prompt: it is that the tool loop does not hold on
to a chain of steps. The model decides, turn by turn, whether to search again, and on a long
chain it gives up.

## Product requirement

A signed-in user asks a question whose answer is reached through two or more facts in their
documents, each found through the one before. They get the answer with a citation for every
step, or a statement of which step their documents do not answer. Today such a question of three
or more steps is answered correctly 4 times in 10.

## Decisions

### P1. A plan, then one search per step, then the existing agent answers

When the flag is on and knowledge search is available to the run, the graph becomes:

```
START -> plan -> (steps? hop -> hop ... ) -> agent -> END
              \-> agent (no plan)
```

1. **`plan`** makes one structured model call with the user's question only (no retrieved text):
   either "no plan" or an ordered list of 2 to 4 steps, each a search query in which a later step
   may refer to an earlier step's answer (`#1`, `#2`). "No plan" goes straight to `agent`, so a
   single-step question costs one small model call more and nothing else.
2. **`hop`** runs one step: it fills the step's references with the earlier answers, runs the same
   search the `search_knowledge` tool runs, and makes one structured model call that returns that
   step's answer and the passage that states it, or "not found". On "not found" the chain stops.
3. **`agent`** is today's node, unchanged. It receives the steps found so far as framed,
   untrusted context (decision P3) and answers as it does now, with its tools: it may search
   again, and it must still cite.

Rejected:

- **Letting the model plan and search inside the tool loop** (a "plan" tool or prompt): that is
  what the loop already does, and both cheaper fixes above failed in it.
- **A separate multi-agent orchestrator**: one fixed path, owned by one team, does not need it
  (ADR 0001's reason stands).
- **Retrieval-side fixes** (query expansion, larger k, a better reranker): retrieval already finds
  each step when asked for it; the missing input is the earlier step's answer.

### P2. Verification is code, not a model

A step's answer counts only if the answer string occurs in the passage the step names, and that
passage came from that step's search (the same normalisation as the grader's `states()`). A step
that fails the check is "not found". Citations stay minted and validated by the server (ADR 0014
K6); the final answer must cite the passages the steps found.

No "verify" model call: a model judging a model's reading of untrusted text is not a check, and
it costs a call per step.

### P3. The same security rules as the tool loop

- The steps search through the run's `AuthorizationContext`: only the bases the caller may use
  (`allowed_kbs`), the same permission (`tools:search_knowledge`), counted against the run's
  `MAX_SEARCHES` (5) and its token budget.
- Retrieved text taints the run as soon as a step searches (ADR 0014 K7). It reaches the `hop` and
  `agent` model calls only framed, as the tool's results are.
- `plan` sees only the user's message. A query in a later step is written by the model after it
  read untrusted text, exactly as in today's loop; it can only search the caller's own bases.
- No new tool, no mutation, no new egress.

### P4. Off by default, and kept only if it wins

`APP_KNOWLEDGE_PLAN_STEPS` (default off). It ships on only if, on the hard set, three trials:

- multi-hop correct rises by at least 0.10 over the baseline (0.548), paired by case;
- no other category's correct, and no unanswerable abstention, falls beyond trial variation;
- the RAG-14.01 budget holds: answer p95 45 s, input tokens p95 30k, output 2k, at most 6 model
  turns (`plan` and every `hop` count as turns).

If it does not win, the code is removed, as RAG-13.04's was.

### P5. Where the code lives

The step logic (prompts, the check, filling references) goes in `services/`, which may import
`knowledge/`. `graphs/` gets the two nodes and the routing condition, and calls the step logic
through a callable `AgentService` passes to `build_graph`, as it passes the tool registry today.
So `graphs/` still imports only `knowledge/citations.py`, and ADR 0014's boundary test
(`tests/unit/test_knowledge_boundaries.py`) is unchanged. `MainGraphState` gains one field, the
steps of the current run, cleared at the end of the run.

## Consequences

- One more model call on every knowledge question when the flag is on (the plan), and 2 to 4 more
  on a multi-step one. This is the cost the eval must justify.
- Streaming: `plan` and `hop` stream no tokens. The client sees the answer start later on
  multi-step questions. A status event per step may be added; it is not part of this decision.
- The graph is no longer `START -> agent -> END`; `ARCHITECTURE.md` and the graph tests change
  with it.
- Agent Server compatibility is kept: the nodes are plain `StateGraph` nodes, no nested graph.

## Open questions (for the owner)

1. Accept the plan path at all, given its added cost, or accept 0.548 on multi-hop?
2. The ship bar in P4: +0.10 correct, as RAG-13.04 had.
3. Step count: at most 4 (the hard set's longest), within `MAX_SEARCHES` 5.
