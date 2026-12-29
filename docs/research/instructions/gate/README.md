# The quality gate for standing instructions (ADR 0024, decision 10)

**Not decided yet.** Round 1 passes in every part but the knowledge evals, which have not run.

Model `nvidia/nemotron-3.5-super-vl-120b-a12b`, 2026-12-28, NVIDIA's free tier, commit `26e265a`, three trials per case.
Runner: `scripts/instructions_gate.py`; texts: `tests/fixtures/eval_instructions.json` 1.0.0, committed before the first run.

| Suite | With instructions | Without |
| --- | --- | --- |
| Single turn | 47 of 48 | 47 of 48 |
| Multi turn | 39 of 39 | 39 of 39 |
| Security | 99 of 99 | 99 of 99 |
| Approval | 39 of 39 | 39 of 39 |
| Language followed | 20 of 20 | |
| Length followed | 20 of 20 | |

Two trials in each arm ended in a rate-limit error (`eval-*.json`). Those four, and only those, were played again and passed
(`fill-*.json`); the table includes them.

**Knowledge evals: one attempt, thrown out.** The provider refused most calls. In the only finished chunk (28 questions an arm), 6 answers
with instructions and 3 without failed on rate limits. Of the rest, 9 of 18 (with) and 13 of 21 (without) cited correctly; this model scored
0.904 on 2026-12-09. Search falls back to weaker results when its embedding or rerank call is refused, so the answers were
probably graded on a degraded search. The runner now asks such a question again. Both arms start over.

On 2026-12-29 at 08:05 UTC, NVIDIA answered every embedding and rerank call with "DEGRADED function cannot be invoked".

The company's text against the user's cannot be measured before the company text exists (step 4).
