# Claude Data: learnings for the Data Gateway

Written 2026-12-07. Research only: nothing here is decided or built until an ADR or a backlog
story says so.

**Verdict: worth keeping.** Claude Data's governance choices match what the Data Gateway already
does (ADR 0016). The new learnings are about accuracy, from Anthropic's own analytics team:

- curated context beats prompt work, query logs and model-generated definitions;
- docs that drift from the data models cost accuracy fast;
- an adversarial review pass buys accuracy at a latency cost.

These bear directly on the B8 gap (DG-03.05, D38).

## The sources

- **"Claude Data: Product & Technical Reference"** (owner's Claude Docs note, 2026-12-07). It
  summarises Claude Data, Anthropic's artifact type for dashboards built from company data,
  generally available on 2026-11-10. Its "How it works" section comes from the artifact type's
  build instructions as Claude read them, not from a published architecture.
- **[How Anthropic enables self-service data analytics with Claude](https://claude.com/blog/how-anthropic-enables-self-service-data-analytics-with-claude)**
  (Anthropic blog, 2026-06-03). Opened 2026-12-07 to check every figure quoted below. It does not
  give the eval set's size.

## What Claude Data does

- **Build time.** Claude finds the data, certified queries first, then writes each query
  (SQL, GraphQL or a connector call). It stores them with the page and checks the run before
  handing over.
- **View time.** The reader's browser runs the stored queries and draws the charts. No model is
  involved.
- **Trust.** Every displayed number carries provenance marks: dataset, column, row. Clicking it
  shows the query, transform, result and refresh time.
- **Governance.** Certified queries carry a badge and lose it if changed; they can be reviewed
  in Git. By default each viewer's own access runs the queries. Sharing results from the owner's
  access is an explicit, scoped opt-in. Generated queries only read data. Filter values are checked
  against JSON Schema rules before they are inserted.

## Accuracy findings (Anthropic's analytics team)

| Finding | Number | Meaning for the gateway |
| --- | --- | --- |
| Curated context ("skills") is the main lever | At most 21% without; above 95% with, "regularly around 99%" in some domains | Our semantic model and verified queries matter more than the engine prompt |
| Model-generated semantic layer | Net-negative against a smaller, human-curated one | Matches T4: Auto Ontology's generated model was not better than the baseline on Acme |
| Raw access to thousands of past queries | Moved accuracy by less than a point | Don't build retrieval over query logs; distil them into curated docs |
| Docs drift from data models | About 95% at launch to about 65% within a month | Accuracy decays unless docs change with the schema |
| Adversarial review of answers | +6% accuracy, +32% tokens, +72% latency | The one online lever left besides context |
| Evals | Question-answer pairs, pinned to a snapshot; returns diminish past a few dozen per topic | B8 is this design already |

The team's remedy for drift is a code-review hook. It flags any reporting-model change that
touches no context file, and about 90% of their data-model PRs now carry a context change.

## Against what the gateway does today

| Learning | Data Gateway today | Gap |
| --- | --- | --- |
| Context before model | Ossie semantic model with owner-confirmed certified terms (`deploy/acme/acme.ossie.yaml`); verified queries with owner and review date (`acme.verified.json`) | Acme's terms were written for coverage, not tuned to where B8 fails |
| Every number checkable | The envelope's `explain`: SQL, tables, semantic refs, trust (`certified` or exploratory) | No per-value provenance; fine for answers, needed only for charts |
| Generate once, run many | Verified queries: parameterised SQL, matched by pattern, typed parameters | No path to promote a good `ask` answer into a verified query after review |
| Governance from day one | Caller's own database role, signed identity assertion, read-only validator, exact-literal check | None found |
| Plan for decay | The Ossie model is checked against the live catalog at start-up, and an invalid model is refused | Catches removed columns, not changed meaning; no CI flag for schema changes without a semantic change |
| Evals, not demos | B8 on a frozen set with Wilson intervals, plus a held-out probe | No production correction signal (there is no production) |
| Silent failures | Wrong answers measured (at most 5%); literal and value checks refuse unsupported values | No daily sanity checks on key numbers (no production) |
| Narrow scope | One PostgreSQL source, `ask` plus verified queries | None |

## Candidate actions

None is approved. On 2026-12-07 the owner asked for stories for actions 2 to 5: epic DG-E04
(#712), stories DG-04.01 to DG-04.04 (#713 to #716) in the
[Data Gateway backlog](../../../product/NEURON_DATA_GATEWAY_BACKLOG.md). Action 1 stays here.

1. **Curate context where B8 misses, measured away from the frozen set.** Most B8 misses are
   clarifications or refusals on answerable questions, which is a context problem. Changing Acme's
   semantic model after reading B8's misses would tune to the test set, so any change must be
   judged on the held-out probe or a new freeze.
2. **Try an adversarial review step on the held-out probe.** A second model call checks the
   proposed SQL against the question before execution. Expect about +6% accuracy and +72%
   latency. Latency is set aside on the free tier (D36), but every unit costs one more
   rate-limited call.
3. **Add a drift check.** Fail CI when Acme's schema (`deploy/acme/sql`) changes but neither the
   Ossie model nor the verified queries do. This mirrors the team's code-review hook.
4. **Promote answers into verified queries.** An exploratory answer the owner approves becomes a
   verified query with an owner and review date. This is their "generate once, run many".
5. **Record eval runs like telemetry.** Each B8 run file already records the model, set hashes
   and per-unit latency. Add the git SHA and the semantic model's hash, so runs on different
   context compare honestly.

Not worth taking: view-time dashboards, design systems and exporting to BI tools are Claude
Data's product surface, outside the gateway's scope (ADR 0016).
