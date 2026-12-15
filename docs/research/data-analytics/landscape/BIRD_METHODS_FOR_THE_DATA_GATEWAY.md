# What BIRD's leading methods teach the Data Gateway

Date: 2026-12-15. A study, not a decision. It reads the methods at the top of BIRD's
leaderboard and BIRD's agent benchmark, and maps each technique to the Data Gateway (ADR 0016)
and to what EVAL-02 and EVAL-03 measured. Any change it proposes needs its own story, a new
frozen set and, where marked, an ADR 0016 addendum.

## Sources

- BIRD-bench, leaderboard as of 2026-12-15 (`bird-bench.github.io`). The top open entries with
  papers and code were read in full:
  - Agentar-Scale-SQL (Ant Group), arXiv 2509.24403, test EX 81.67.
  - DeepEye-SQL (HKUST-GZ), arXiv 2510.17586, test EX 78.42.
- CHESS, arXiv 2405.16755, test EX 71.10. Its value retrieval is the most-cited design.
- XiYan-SQL's M-Schema, arXiv 2411.08599.
- BIRD-Interact, arXiv 2510.05318: agents that explore a database and ask the user.
- BIRD Mini-Dev's README, for how its metrics are computed.

The top four entries (AskData, GrainSQL, DataGallery, SiriusAI) have no code, and only AskData
has a paper. Each paper's own ablations are single runs on BIRD dev, so differences of about 1
point are within noise.

## Where the gateway stands

The gateway's `ask` makes **one engine call**. The engine sees the schema, the semantic model's
descriptions and certified terms, and no data values (`egress: schema_only`, decision 8). The
proposed SQL then goes through three steps:

1. The **validator** checks it is a single read-only statement.
2. The **value check** checks that every compared literal exists in the data, under the
   caller's role.
3. The **executor** runs it.

A failure at any step is the final reply: `validation_failed`, `not_in_data` or an error. There
is no second attempt.

In EVAL-02 (one `ask` call per question, BIRD Mini-Dev), 24 of 74 were correct. 23 of the 49
failures came from how the data writes its values (0 for unknown, `'O'` against `'o'`). In
EVAL-03 (the agent, documents and data), 16 of 31 failures followed a refusal from the data
service. The one traced refusal was the engine writing `sex = 'male'` where the data stores
`'M'`.

## What the leading methods do

Every method above runs the same five stages. They differ in how much each stage is scaled up.

| Stage | CHESS | DeepEye-SQL | Agentar-Scale-SQL | The gateway |
|---|---|---|---|---|
| Find stored values like the question's words | Keywords by LLM, then MinHash LSH over all values, ranked by embedding and edit distance | Keywords by LLM, then per-column embedding search over text columns, top 5 per column | Keywords by LLM, then embedding search over all cell values | None. The value check only confirms afterwards. |
| Prune the schema to what matters | LLM filters columns, then tables | Union of direct, reversed (from a draft SQL) and value-based linking | None | None. The schemas are small. |
| Generate | One candidate, revised | 3 generator styles, 8 samples each | 17 candidates from 3 models | 1 |
| Check and repair | Re-runs on syntax errors and empty results, with the error | 8 rule checkers (syntax, joins, ORDER BY with LIMIT, NULL guards, empty result); a firing checker sends a fix instruction | A fixer for syntax errors, a reviser for meaning | Validator and value check; **no repair** |
| Select | LLM-written unit tests | Cluster by result; take the majority above 0.6 confidence, else a pairwise judge | Cluster by result, then a trained pairwise selector | Not applicable |

### Measured contributions on BIRD dev

| Method | Stage removed | EX lost |
|---|---|---|
| CHESS | Revision (repair with the error) | 6.8 |
| CHESS | Value and description retrieval | 4.8 |
| DeepEye-SQL | Value retrieval | 2.1 |
| DeepEye-SQL | Checkers and repair | 2.1 |
| DeepEye-SQL | Selection (voting instead) | 0.8 |
| Agentar-Scale-SQL | Its fine-tuned generator | 4.9 |
| Agentar-Scale-SQL | LLM selection (majority vote instead) | 1.8 |
| Agentar-Scale-SQL | Value and example retrieval together | 0.5 |
| M-Schema | Example values and descriptions, against plain DDL (4 models) | 1.3 to 2.9 |

**Cost.** DeepEye-SQL averages about 18 s and about 46k tokens per question, on a model with
about 3B active parameters. Agentar-Scale-SQL makes 20 to 630 model calls per question, and its
authors call its latency high. CHESS reports relative counts only.

**Agents.** In BIRD-Interact, agents explore a database and may ask a simulated user. GPT-5
completes 17% of tasks. Over 80% of the sampled failures come from not resolving an ambiguity:
tasks average about 4 ambiguities, and agents ask about 1 question. Agents that succeed look at
the schema, column meanings and knowledge definitions first, then ask one targeted question with
concrete options.

## What the gateway could take, ranked by evidence and fit

### 1. Repair after a refusal, once (fits ADR 0016 as it stands, except step b)

When the value check refuses or the statement fails, the engine is asked again once, with the
reason, before `ask` replies. This is the stage with the largest measured effect: CHESS's
revision (6.8) and DeepEye's checkers (2.1).

- **a. Validation and execution errors.** Send back the validator's reason code, or the
  database's error class, never row data. A `~` refused by the validator, a missing column, or a
  `WITH` clause that does not select a column are EVAL-02's 5 `validation_failed` cases. This is
  schema-only and needs no new egress.
- **b. A literal missing from the data.** Send back the column and the stored values of that
  column closest to the missing literal, found by a live query under the caller's role. The
  query matches case-insensitively, by prefix, and by trigram similarity where `pg_trgm` is
  installed, with at most 5 values. This turns `'male'` into `'M'` and `'O'` into `'o'`, the
  largest failure class in both evaluations. It sends stored values to the model provider, so
  under `schema_only` it needs the owner's decision (an ADR 0016 addendum). Possible rules:
  - only columns the semantic model marks as categories, or only sources whose egress policy
    allows it;
  - never columns tagged personal;
  - values only from rows the caller may see.

  It keeps decision 8's rule that values are resolved by live queries under the caller's role,
  with no shared index.
- Cost: at most one more engine call per refused question, inside the request's one deadline
  (DG-02.12).

### 2. Find the stored values before generating (needs the same decision as 1b)

Instead of repairing afterwards, extract the question's literal words and look each one up in
the source's text columns before the engine writes SQL. Show the matches (column, value) to the
engine. This is what all three methods do. It costs a keyword call plus bounded live lookups on
every question, where 1b costs extra only on a refusal. Start with 1b and measure what it leaves.
`stored_values` (DG-02.16) already does this by hand for short category lists.

### 3. Rule checkers on the proposed statement (schema-only)

DeepEye's checkers that apply to PostgreSQL:
- `ORDER BY ... LIMIT 1` on a column with NULLs, with no NULL guard;
- `col = (SELECT MAX(...))`;
- joins with `OR` in `ON`;
- an empty result.

Each sends a fix instruction to the engine. The empty-result check matters most here: EVAL-02's
lower-case element symbols returned 0 rows without an error. An empty result could trigger one
repair attempt that asks the engine to check its filters. The data owner's NULL conventions
(0 or `'-'` for unknown) need the semantic model to say so: EVAL-02's follow-up 4.

### 4. Several candidates, agreement by result (later; costly on the free tier)

Generating 3 to 8 candidates and taking the result most agree on gains 1 to 2 points in these
papers. It multiplies engine calls. Agreement is a confidence signal: when candidates disagree,
the gateway could ask back instead of answering. Wait until 1 and 3 are measured.

### 5. Agent behaviour from BIRD-Interact (the agent, not the gateway)

- Before saying a question is not in the data, look up the source's terms and the user's notes,
  then ask the data once more or ask the user one targeted question with options. EVAL-03's 16
  "the data lacks it" answers were all wrong.
- Spend calls on exploration before execution, and keep a budget. EVAL-03's `financial` runs
  ran out of calls. Fixes 1 and 2 of #815's follow-ups (described `source_id`, last-call note)
  are on this branch and being measured.

### 6. Measurement

- Report Mini-Dev's Soft F1 beside exact-row correctness. It gives partial credit per cell and
  would separate "nearly right" from "wrong" in EVAL-02's 32 wrong answers.
- BIRD's R-VES (execution time) does not apply: the gateway's limits bound time already.

## What not to take

- **A shared value index** (CHESS's LSH, the embedding stores): decision 8 rules it out. It
  would hold values outside the caller's access.
- **Fine-tuned generators and selectors** (Agentar's GRPO models): they are trained on BIRD's own
  training set, which needs GPUs, and they do not carry over to a customer's schema.
- **Hundreds of calls per question:** the free tier allows 30 a minute, and a user waits on each
  answer.
- **Schema pruning:** sources here have 3 to 13 tables. It matters at hundreds of columns, as in
  CHESS's 4,337-column test. Revisit for a large source.

## Proposed next steps (owner's choice)

1. **DG story: repair once after `validation_failed` or an execution error.** Schema-only, so no
   ADR change. Measure it on a new frozen BIRD set.
2. **ADR 0016 addendum, then a DG story: nearest stored values after a value-check refusal.**
   This needs the owner's rule on which columns may send values, then the same measurement.
3. **Empty-result repair**, after 1.
4. **Agent: ask the source's terms and notes again before "not in the data".**
