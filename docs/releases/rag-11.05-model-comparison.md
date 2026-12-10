# RAG-11.05: five free-tier models on the hard set and the answer eval

Date: 2026-12-09 to 2026-12-10. Story RAG-11.05, ADR 0017 (proposed, on hold). Not a release:
the model route that `rag-11.05-plan-prototype.md` pointed to, measured on today's `main`
(`6e39dba`). NVIDIA's free tier, a local host: not a production measurement and not a gate.

**Answer.** Keep Nemotron 3 Ultra as the default, and keep ADR 0017 on hold. No model tried
wins outright:

- **Super is the best at multi-hop**: 0.85 correct against Ultra's 0.64, ahead in every trial.
  Its follow-up gap (−0.21 on 2026-12-01) is gone: both score 0.82. But on everyday questions
  it cites the right source less often (0.904 against 0.973), it refuses 6.4% of answerable
  questions (Ultra: none), and its output tokens are over budget (4.7k against 2k at p95).
- **Mistral Large 4 is accurate and lean, but too slow on the free tier.** On the multi-hop
  questions it finished, it was right 20 of 23 times (0.71 counting its 5 timeouts as misses),
  with the fewest turns and tokens of any model (inside the token and turn budget). But a typical answer took 66 to 69 s, and its p95
  is the 300 s timeout (budget 45 s). The full run was stopped by the owner after 34 answers.
- **Lightning 30B** (0.71 on multi-hop) is over every cost budget. **Bolt 4B** (0.07) is too
  small for a chain of steps.

Every gap is in the model. Each model ran the same tool loop, so the plan-and-verify path of
ADR 0017 is not what is missing.

## How it was run

- **Code:** `main` at `6e39dba` (prompt version 5, `ef_search` 400, hard set 1.2.0, answer
  dataset 2.1.0). Nothing was changed for the runs.
- **Hard set:** `tests/integration/test_live_knowledge_hard.py`, 71 cases, the 14 multi-hop
  among them. Ultra and Super: three trials each. Mistral, Lightning and Bolt: the 14 multi-hop
  cases once (`APP_KNOWLEDGE_HARD_CASES`); Mistral's full run was stopped in trial 1.
- **Answer eval:** `tests/integration/test_live_knowledge_answers.py`, dataset 2.1.0 (188
  answerable, 36 unanswerable), one trial, Ultra and Super only.
- **Same passages for every model:** one vector cache (`APP_KNOWLEDGE_HARD_VECTORS`), built once.
- **Limits:** provider retries 5. Ultra and Super ran at the same time on one key, 18 calls a
  minute each; the multi-hop screen ran three models at 12 each (Mistral and Lightning at 18
  after a restart). Mistral's full run had the key alone (36 a minute) with
  `APP_RUN_TIMEOUT_SECONDS=300` and `APP_REQUEST_TIMEOUT_SECONDS=120`; every other run used the
  defaults (120 s and 60 s).
- **Answer times include waiting for the rate limit**, so they are upper bounds. Tokens and turns
  are not affected by it.
- **The host restarted twice** (about 23:14 and 00:13 UTC). The runs file kept every finished
  answer, and each run resumed where it stopped; an answer in flight was asked again.

## The hard set

Correct, or abstained for unanswerable cases; runs that ended in an infrastructure error are left
out (listed below).

| Category | Ultra, 3 trials | Super, 3 trials | Ultra, 1.2.0 baseline | Super, 2026-12-01 |
| --- | ---: | ---: | ---: | ---: |
| **Multi-hop** | 27/42 **0.643** | 35/41 **0.854** | 0.548 | 0.786 |
| Follow-up turns | 31/38 0.816 | 32/39 0.821 | 0.868 | 0.658 |
| Synthesis | 24/29 0.828 | 25/26 0.962 | 0.966 | 0.889 |
| Vocabulary mismatch | 25/27 0.926 | 25/29 0.862 | 0.933 | 0.900 |
| Comparison | 36/36 1.000 | 36/36 1.000 | 1.000 | 0.972 |
| Unanswerable, abstained | 20/24 0.833 | 20/24 0.833 | 0.917 | 0.875 |

- Multi-hop per trial: Ultra 9, 11 and 7 of 14; Super 13, 11 and 11 (of 14, 14 and 13).
- Every required source was in the searches of 15 of Ultra's 42 multi-hop runs and 24 of
  Super's 41.
- Left out. Ultra: `StructuredOutputError` on hard-052, hard-053 and twice on hard-056, a
  timeout on hard-033. Super: `StructuredOutputError` on hard-033, hard-034 and hard-060,
  timeouts on hard-010, hard-028 and hard-034. No run hit the step limit.
- Ultra's synthesis (0.828) and abstention (0.833) are below its 1.2.0 baseline. With 29 and 24
  runs, that is within what one or two cases swing; it is not explained here.

## Multi-hop, all five models

| Model | Multi-hop correct | Answer p50 / p95 | Input tokens p95 | Output tokens p95 | Turns p95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| `nvidia/nemotron-3.5-super-vl-120b-a12b` | 35/41 0.854 (3 trials) | see below | | | |
| `mistralai/mistral-large-4-1t-a52b` | 10/11 (screen), 10/12 (full run, trial 1) | 69 s / 300 s | 17.0k | 1.8k | 4 |
| `nvidia/nemotron-3.5-lightning-30b-a3b` | 10/14 0.714 | 27 s / 51 s | 51.2k | 3.6k | 8 |
| `nvidia/nemotron-3-ultra-550b-a55b` | 27/42 0.643 (3 trials) | see below | | | |
| `nvidia/nemotron-3.5-bolt-e4b` | 1/14 0.071 | | | | |
| *RAG-14.01 budget* | | *45 s p95* | *30k* | *2k* | *6* |

- Mistral's two runs together: 20 of 23 graded multi-hop answers right. It timed out on
  hard-007, hard-013 and hard-015 at 120 s, and on hard-013 and hard-014 at 300 s; counted as
  misses, that is 20 of 28 (0.71).
  Its profile is from the full run's 38 answers, all categories; the p95 of 300 s is the timeout.
- Mistral's full run, trial 1 before it was stopped: comparison 12/12, synthesis 7/8, multi-hop
  10/12, follow-up 1/2.
- Lightning's and Bolt's figures are one trial of 14 cases: a screen, not a measurement.
- Free-tier models not tried: `moonshotai/kimi-k3.1-pro` (503 all evening),
  `google/gemma-3-12b-it` and `-4b-it` (listed, 404), `z-ai/glm-5.3-flash` (25 s for a one-word
  reply), `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning`.

## The answer eval (dataset 2.1.0, one trial)

| Measure | Ultra | Super | Gate |
| --- | ---: | ---: | --- |
| Cited correctly | **0.973** | 0.904 | ≥ 0.90 |
| Correct | 0.930 (CI 0.884 to 0.959) | 0.909 (CI 0.859 to 0.942) | reported |
| False refusal | **0.0** | 0.064 | reported |
| Hallucination | 0.083 | **0.039** | reported |
| Abstained, unanswerable | 30/36 0.833 | 32/36 0.889 | all |
| Answered | 186 of 188, 36 of 36 | 187 of 188, 36 of 36 | |

- Not cited correctly. Ultra: answerable-092, -099, -107, -113, -153. Super: 18 cases
  (answerable-002, -032, -033, -034, -045, -048, -069, -075, -078, -082, -098, -099, -103, -113,
  -147, -155, -157, -158).
- Not abstained. Ultra: unanswerable-005, -013, -019, -025, -029, -035. Super: unanswerable-019,
  -023, -025, -029. Both miss RAG-13.08's known limits (-025, -029) and the varying -019.
- Inconclusive by the test's rule: `StructuredOutputError` on answerable-014 and -075 (Ultra)
  and -027 (Super). No case reached the step limit.
- Ultra's hallucination rate was 0.032 on the same dataset earlier on 2026-12-09 (RAG-13.08's
  run) and 0.083 here. One trial each: the rate is not stable enough to compare models on alone.

## Cost (hard set, all answers, `scripts/knowledge_profile.py`)

| Per answer, p95 | Budget | Ultra | Super |
| --- | ---: | ---: | ---: |
| Answer time | 45 s | 58.8 s | 59.9 s |
| Input tokens | 30k | 32.5k | 34.1k |
| Output tokens | 2k | 2.0k | 4.7k |
| Model turns | 6 | 7 | 7 |

Both ran over on time, input tokens and turns, while sharing one rate-limited key; the time is an
upper bound. Super's output includes its reasoning, which is why it is over twice the budget.
RAG-14.01 measured Ultra inside the token budget (input p95 28.4k); 32.5k here is the same agent
on hard questions only.

## Recommendation (for the owner)

1. **Ultra stays the default.** It is the best on the everyday eval (cited correctly 0.973, no
   false refusals), which most questions look like. Multi-hop at 0.64 stays a known limit.
2. **Do not switch to Super yet.** Its multi-hop gain is real (+0.21, every trial), but it costs
   0.07 in cited correctly, 6.4% false refusals and twice the output budget. A switch needs those
   fixed, measured on more than one trial of the answer eval.
3. **Mistral Large 4 is the one to revisit** on a host or tier where it answers in time. Its
   accuracy and its token use are the best seen; its speed on the free tier is not usable.
4. **ADR 0017 stays on hold.** Five models ran the same loop; the multi-hop gap followed the
   model every time.

## Reproduce

```bash
export APP_TEST_POSTGRES_DSN=postgresql://postgres:<password>@127.0.0.1:<port>/postgres \
  APP_DEFAULT_MODEL=nvidia:nvidia/nemotron-3.5-super-vl-120b-a12b \
  APP_PROVIDER_MAX_RETRIES=5 APP_PROVIDER_MAX_REQUESTS_PER_MINUTE=18 \
  APP_KNOWLEDGE_HARD_VECTORS=vectors.json.gz APP_KNOWLEDGE_EVAL_RUNS=runs.jsonl \
  APP_KNOWLEDGE_EVAL_SPANS=spans.jsonl APP_KNOWLEDGE_EVAL_REPORT=report.json
uv run python -m pytest tests/integration/test_live_knowledge_hard.py -m integration \
  -o faulthandler_timeout=36000
APP_KNOWLEDGE_EVAL_REPORT=main-report.json uv run python -m pytest \
  tests/integration/test_live_knowledge_answers.py -m integration
uv run python scripts/knowledge_profile.py spans.jsonl
```

A run cut short resumes from `runs.jsonl`. For the multi-hop screen, add
`APP_KNOWLEDGE_EVAL_TRIALS=1` and `APP_KNOWLEDGE_HARD_CASES=hard-001,hard-003,…,hard-015`.
