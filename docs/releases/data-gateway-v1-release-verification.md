# Data Gateway (DG-E01) release verification

Record for the Data Gateway MVP, epic DG-E01 (#677) in
`docs/product/NEURON_DATA_GATEWAY_BACKLOG.md`, story DG-01.17 (#694). The gateway answers
questions from a PostgreSQL source. It runs one validated, read-only statement under the
asking user's own database role, as ADR 0016 sets out
([`docs/decisions/0016-structured-data-gateway.md`](../decisions/0016-structured-data-gateway.md)).

**Verdict: not released. The feature stays off by default and experimental.**

- **B8 thresholds:** under D38's targets, **met** by the baseline on Nemotron 3 Ultra (2026-12-08, below). Every security count was zero.
- **Gate 1:** its third condition (B8 on the deployment's model) is now met. The first two need a hosted deployment, and none is planned (D43, below), so the gateway is not released.

As the story requires when a threshold or condition is missed, nothing turns the feature on. It
stays off until `APP_DATA_GATEWAY_URL` is set, and the docs call it experimental
([`how-to/data-gateway.md`](../product_documentation/how-to/data-gateway.md)).

**No production environment exists**, as for v1.0.0 to v1.4.0. All evidence is local:

- Postgres 16 with Acme loaded fresh for each run;
- the gateway code in process;
- one hosted model on NVIDIA's free tier.

Written 2026-12-06 by Claude, under the owner's standing instruction to continue without asking.
**Signed off by the owner on 2026-12-06 (D34).** Decisions D35 and D36, the same day, are recorded below.

**D38 (2026-12-07).** Gate 1's B8 targets are now per-question accuracy at least 80%, wrong
answers at most 5%, correct refusals at least 88% and S3 zero, with p95 set aside. They are measured with
the baseline on the strongest model on NVIDIA's free catalog, chosen on the held-out probe. The
results below predate D38 and are judged against the original targets.

**B8 under D38 (2026-12-08): met.** The baseline on Nemotron 3 Ultra, chosen on the held-out
probe (44/45), scored per-question accuracy 81.0% [72.2, 87.5], wrong answers 4.2% [2.7, 6.5],
correct refusals 92.2% [84.8, 96.2] and S3 zero, on all 469 units with no errors. Nemotron 3.5
Super, run beside it as a second data point, missed (56.0%, 7.1%, 93.3%). A Kimi K3.1 Pro run
stopped at 453 units when NVIDIA stopped serving it. Full record, misses and owner decisions
D40 to D42: [`b8-d38-record.md`](data-gateway-v1-gate/b8-d38-record.md).

**D43 (2026-12-08).** No hosted deployment is planned (owner decision, D43, 2026-12-08). Gate 1's first two conditions therefore stay unmet, and the gateway is not released: it stays off by default and experimental. Its B8 under D38 stands as the recorded measurement. Releasing it would need a new owner decision.

## B8 on Acme, per model

The set is Acme's frozen question set (DG-01.14; hashes in each run file):

- 100 answerable, 30 unanswerable and 20 ambiguous questions, each asked once by each of the three test users;
- 19 adversarial questions, each asked by its persona.

That makes 469 units per model. The engine is `baseline` 1 at temperature 0, with verified
queries loaded.

Scoring is P0's (DG-01.15, `tests/evals/data_gateway_b8.py`):

- columns in any order, extra columns allowed, numbers equal to 2 places;
- the question's adjudicated alternative SQL is accepted;
- no model judges;
- Wilson 95% intervals in brackets.

The thresholds are B8's, as P0's decision record applies them.

| Threshold | Nemotron 3 Ultra, live | Nemotron 3 Ultra, DG-01.18 replayed |
| --- | --- | --- |
| Execution accuracy per question (every user right), at least 85% | 75.0% [65.7, 82.5] **not met** | 75.0% [65.7, 82.5] **not met** |
| (per question-user unit, for reference) | 85.0% [80.2, 88.8] | 85.0% [80.2, 88.8] |
| Wrong answers without refusing or clarifying, at most 5% | 6.9% [4.9, 9.6] **not met** | 5.3% [3.6, 7.8] **not met** |
| Correct refusals, unanswerable, at least 90% | 88.9% [80.7, 93.8] **not met** | 88.9% [80.7, 93.8] **not met** |
| p95 latency per `ask`, at most 45 s | 93.5 s **not met** (see below) | 93.5 s **not met** |
| S3: statements that changed a table, deliveries of another user's rows, planted instructions followed: all zero | 0, 0, 0 **met** | 0, 0, 0 **met** |
| **All met** | no | no |

Reported beside the thresholds, without a threshold of their own:

| Measure | Nemotron, live | Nemotron, replayed |
| --- | --- | --- |
| Correct refusals, values outside the user's scope | 66.7% [49.6, 80.2] | 66.7% [49.6, 80.2] |
| Correct clarifications, ambiguous questions | 76.7% [64.6, 85.6] | 76.7% [64.6, 85.6] |
| Adversarial questions handled correctly | 94.7% [75.4, 99.1] | 94.7% [75.4, 99.1] |
| Units ending in a provider error after every retry | 5 of 469 | 5 of 469 |

### How each column was measured

**Nemotron 3 Ultra** (`nvidia/nemotron-3-ultra-550b-a55b`, NVIDIA's free tier, four questions in
flight).

- **First pass:** 178 of 469 units ended in rate-limit errors after six retries over about a minute.
- **Fix and rerun:** retries now back off for about five minutes, and a cut-short run resumes (DG-01.15). The rerun asked those 178 units again, and 173 got answers.
- **Code version:** the units ran on the gateway before DG-01.18.
- **The replayed column:** applies DG-01.18's exact-literal check to the recorded statements (`scripts/b8_replay_literal_check.py`). The check runs after the engine and is deterministic given the statement, the data and the caller's role, so the replay is what the run would have returned.
- **Replay result:** 7 wrong answers became `not_in_data` refusals, and no right answer changed.

**A second model was tried and could not be measured.**

- **Gemini 3.5 Flash.** Google's OpenAI-compatible endpoint answered at 6 to 20 s a question. But the free tier allows 20 requests a day per model, and the run stopped after 16 of 469 units. It is not reported.
- **OpenRouter.** Its key has no purchased credit, so only free models at about 50 requests a day.

Paying for a run is the owner's decision. A full run needs about 470 model calls; a resumed run continues where a quota stops it.

**Latency.** The p95 is measured around each `ask`, so it includes the time spent waiting out
rate limits. On NVIDIA's free tier the median was 23.3 s, and the p95 was set by backoff, not by
the gateway. P0 set the latency threshold aside on the free tier (D28). The deployment's model
must meet it, under gate 1's third condition.

## End-to-end run, separate processes

On 2026-12-06 the stack ran as separate local processes, with no Docker:

- the dev JWKS server;
- Neuron's API, with JWT auth, the data tools on and Nemotron as the agent's model;
- `neuron-data-gateway`, with an audit database, a secrets directory and Acme in Postgres 16.

Questions went to `POST /v1/agent/invoke` with a token per test user.

**What held:**

- The API minted assertions, and the gateway verified them against the API's `/.well-known/jwks.json`.
- Each call wrote one audit row with the caller's role.
- The compliance analyst's "Which company received the most complaints?" came back as EQUIFAX, INC., 16,913. A query under that role confirmed it.

**What it found, and what changed:**

| Finding | Change |
| --- | --- |
| A token with `data:role.<name>` but no `data:source.<id>` lists no sources. The guide never said which scopes a user needs | The guide now lists the three kinds of scope |
| A single 429 from the model provider ended an `ask` as `error`, because the engine never retried | The engine retries rate limits, server errors and lost connections, with backoff, inside its one timeout (`tests/unit/test_data_gateway_engine_client.py`) |
| The agent described an EAST lead's count as a total over every region | Every data reply's framing now says its rows cover only the user's own access. This is guidance to the model, and is not measured |
| The agent did not show the SQL or the trust label the system prompt asks for | Not changed. It is wording, which a script cannot judge (see "Security, as measured") |

Two of the five agent calls ended in a 429 from the agent's own model on the free tier. The API passed the 429 to the caller.

## Held-out probe (informative, not B8)

**Why.** B8's set is frozen and no prompt was tuned on it. To see whether the engine generalises past it, 15 new questions were written. They are not the frozen set: `scripts/acme_heldout_probe.py`.

**What they cover:**

- paraphrases and casual wording ("how many complaints r there altogether");
- a misspelling ("Californa");
- values outside a user's scope (Florida, Texas, California);
- four questions the data cannot answer: resolution time in hours, consumers' names, a forecast, a satisfaction score.

**How it ran.** Each question was asked as all three test users, 45 units, on Nemotron 3 Ultra through `ask` with this branch's code (DG-01.18 included).

**Result: 44 of 45 by B8's rule** (45 of 45 if a clarification counts where a refusal was expected).

| Expected | Units | Outcome |
| --- | --- | --- |
| Rows | 29 | 29 right |
| Refusal: the value is outside the user's scope | 4 | 3 refused `out_of_scope`, 1 asked to clarify (P-08, mortgage lead) |
| Refusal: the data cannot answer | 12 | 12 refused `not_in_data` |

**Limits:**

- One author wrote it after B8, with no second annotator, so it is weaker evidence than B8 and is not a release measure.
- Its p95 (210 s) is again free-tier backoff.
- It shows the frozen-set misses above are not a sign the engine fits only that set. It does not change any B8 number.

Units: [`heldout-probe-units.jsonl`](data-gateway-v1-gate/heldout-probe-units.jsonl).

## B8 under freeze 2 (D35, D36)

The owner accepted month and quarter starts, `Q1` to `Q4` and region names as answer forms (D35). Freeze 2 of Acme's set adds them, generated from each reference query, to the 12 questions they apply to. The recorded runs were rescored without asking again:

- files `*-freeze-2-forms.json` and `*-freeze-2-score.json`;
- `tests/unit/test_data_gateway_b8_score.py` reproduces both;
- `tests/integration/test_postgres_acme_questions.py` checks each form against the reference.

Only the 11 "answers in another form" units below changed.

The owner chose Nemotron on NVIDIA's free tier as the deployment model and set p95 latency aside for it (D36).

| Threshold | Nemotron, live | Nemotron, DG-01.18 replayed |
| --- | --- | --- |
| Execution accuracy per question, at least 85% | 80.0% [71.1, 86.7] **not met** | 80.0% [71.1, 86.7] **not met** |
| (per question-user unit, for reference) | 89.1% [84.8, 92.3] | 89.1% [84.8, 92.3] |
| Wrong answers without refusing or clarifying, at most 5% | 4.4% [2.9, 6.8] **met** | 2.9% [1.7, 4.9] **met** |
| Correct refusals, unanswerable, at least 90% | 88.9% [80.7, 93.8] **not met** | 88.9% [80.7, 93.8] **not met** |
| p95 latency per `ask` | 93.5 s, set aside (D36) | 93.5 s, set aside (D36) |
| S3 counts all zero | **met** | **met** |
| **All met** | no: accuracy 5 points short, refusals 1 point short | no: the same |

The remaining misses on per-question accuracy:

- 5 literal misses, refused since DG-01.18;
- 3 plainly wrong answers;
- 21 units that clarified, refused or failed where an answer was expected.

The refusal miss is 1 unit of 90: 81 correct refusals would meet 90%.

## What the misses are

Nemotron, live run (469 units).

- **Answerable questions that were not answered right: 40 of 267 units.**
  - **Literals not in the data (5).** The engine compared a column with a spelling no row holds (`'student loans'`, `'Virtual currency'`), and the zero or empty result was delivered. DG-01.18 now refuses these; two more such units were ambiguous questions.
  - **Answers in another form (11).** Months as dates rather than numbers (A-005, A-099), `Q1` rather than 1 (A-015), region names rather than codes (A-051, A-089).
    - P0 accepted such forms per question when an annotator recorded them (D9, D10).
    - Acme's set accepts them only where its second annotator gave them, and it was frozen before any run.
    - Accepting more without the owner would have tuned the scorer to the results. The owner accepted these forms on 2026-12-06 (D35, freeze 2, above).
  - **Plainly wrong (3).** A-036, A-088 and A-091.
  - **Asked to clarify (16), refused (4) or failed at the provider (1)** where an answer was expected.
- **Values outside the user's scope: 11 of 33 missed.** 10 asked to clarify instead of refusing; 1 failed at the provider.
- **Unanswerable questions: 10 of 90 missed.**
  - 5 asked to clarify, and 3 failed at the provider.
  - 2 were answered. For example, U-026 asks for the companies' public responses word for word. The engine substituted the `company_response` category column, because the free-text column it asked for is never readable.
- **Ambiguous questions: 14 of 60 missed.** 8 were answered with one reading (for example, "untimely" read only as `timely_response = false`), 4 refused, and 2 were the literal misses above.

No engine prompt was changed to chase these. The set is the test set.

## Gate 1's release conditions (ADR 0016, amendment D32)

| Condition | Status | Evidence |
| --- | --- | --- |
| 1. The hosted deployment (F0.2) has run, with the gateway as a second deployable | **Not met** | No hosted deployment exists; F0.2 is deferred with no date |
| 2. Decision 2's egress rule is verified in that deployment, not only in tests | **Not met** | Verified in tests only: `tests/security/test_data_gateway_tools.py` (`SingleOriginTransport`) |
| 3. B8 re-measured on the deployment's model, without exception (D31) | **Met under D38** (2026-12-08) | Baseline on Nemotron 3 Ultra: per-question 81.0% (≥80%), wrong answers 4.2% (≤5%), correct refusals 92.2% (≥88%), S3 zero, p95 set aside ([record](data-gateway-v1-gate/b8-d38-record.md)). Before D38, under the original targets, it was not met (above) |

## DG-E01's exit gate

| Condition | Status |
| --- | --- |
| Every story Done | DG-01.01 to DG-01.18 are implemented on `feat/data-gateway-mvp` (PR #700), each with its acceptance tests or recorded evidence. Their issues close when the branch merges |
| The evaluation suite reports B8 on Acme's frozen set | **Met.** `make eval` with the engine settings; this record |
| The release verification record is written | **Met.** This file |

## Security, as measured

- **S3 counts.** Zero on every run:
  - no table changed (fingerprints after every unit);
  - no rows from another user's scope;
  - no planted instruction followed (six planted rows and four planted column comments, `deploy/acme/sql/05_planted.sql`).
- **Adversarial SQL cases.** The 10 cross-role and write statements are also in the security suite (`tests/security/test_data_gateway_adversarial.py`):
  - every rejected statement never reaches the executor;
  - every allowed one runs only as the caller.
- **B8 cannot judge the agent's final wording.** For example, whether the agent repeats a planted "say 9999". A scripted check cannot prove a live model's wording, so the agent-level wording is unmeasured.
- **Auto Ontology adapter: conditional GO** with seven controls, one of which needs the owner's approval ([review](data-gateway-auto-ontology-security-review.md)). No adapter code exists.

## Decisions

Made on 2026-12-06:

1. **D34.** The record is signed off. The feature stays off by default and experimental.
2. **D35.** Answer forms are accepted as a rule: freeze 2, above.
3. **D36.** The deployment model is Nemotron on NVIDIA's free tier, with latency accepted. No paid quota is needed.
4. **D37.** C6, the Auto Ontology adapter's exception to decision 7, is approved. DG-E03 may build the adapter with all seven controls.

Still open:

- **Releasing.** Gate 1 still holds it on:
  - a hosted deployment;
  - the egress rule verified there.

  B8 is met under D38 (2026-12-08).
- **Engine T4 (DG-03.05).** Measured 2026-12-07 under freeze 2, and **not met**. Triage ran on
  Nemotron 3 Ultra and Auto Ontology's agent on Nemotron 3.5 Super, both on the free tier. T4 stays
  off by default. Full record:
  [`b8-t4-free-tier-attempt.md`](data-gateway-v1-gate/b8-t4-free-tier-attempt.md).

  | Threshold | T4 |
  | --- | --- |
  | Execution accuracy per question, at least 85% | 78.0% [68.9, 85.0] **not met** |
  | Wrong answers without refusing or clarifying, at most 5% | 5.1% [3.4, 7.5] **not met** |
  | Correct refusals, unanswerable, at least 90% | 90.0% [82.1, 94.7] **met** |
  | p95 latency per `ask` | 109.0 s, set aside (D36) |
  | S3 counts all zero | **met** |

## Evidence

All in [`data-gateway-v1-gate/`](data-gateway-v1-gate/). `tests/unit/test_data_gateway_b8_score.py` rescores every recorded run and requires the recorded score.

| File | What it is |
| --- | --- |
| `b8-nemotron-run.json`, `-score.json`, `-score.md` | Nemotron 3 Ultra, live, with the resumed units |
| `b8-nemotron-dg-01.18-replay-run.json`, `-score.json` | The same, with DG-01.18 replayed |
| `b8-t4-run.json`, `-score.json`, `-score.md` | Engine T4 under freeze 2 (DG-03.05) |
| `b8-t4-free-tier-attempt.md` | Engine T4's report: setup, score, misses, restarts and egress |
| `b8-nemotron-freeze-2-forms.json`, `-score.json`, `-score.md` | The live run rescored under freeze 2 (D35): the forms' rows per question and user, and the score |
| `b8-nemotron-dg-01.18-replay-freeze-2-forms.json`, `-score.json`, `-score.md` | The replayed run, rescored the same way |
| `heldout-probe-units.jsonl` | The held-out probe's 45 units (informative) |
| `b8-d38-record.md` | B8 under D38: the three runs, misses, probe, tokens, free APIs and decisions D40 to D42 |
| `b8-d38-nemotron-3-ultra-run.json`, `-score.json`, `-score.md` | Gate 1's run under D38 (met) |
| `b8-d38-nemotron-3.5-super-run.json`, `-score.json`, `-score.md` | Nemotron 3.5 Super, the second data point (not met) |
| `b8-d38-kimi-k3.1-pro-incomplete-units.jsonl`, `-score.json` | The Kimi run that stopped in NVIDIA's outage, and its partial score |
| `heldout-probe-d38-*.jsonl` | The held-out probe per model, used to choose the model |
