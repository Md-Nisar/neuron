# EVAL-03 follow-ups 1 and 2, measured on held-out set 1

Date: 2026-12-15.
- **Branch** (`claude/new-session-wedz68` at `8249df5`) against **control** (`main` with only
  the held-out set added, `f10c51b`).
- The set was frozen and pushed in `f10c51b`, before either run.

**Result: no effect shown.** Both sides got 1 of 12 right.

## The changes

1. **Source ids.** Each data tool describes `source_id`: "exactly as data_list_sources or an
   earlier data reply gave it. Never a word from the question." A refusal now names the refused
   id when it is an identifier. In EVAL-03 the model had sent `registry` and `default`.
2. **Plans as answers.** After tool calls, the run's last model call is told in its system
   prompt to answer from the results, or to say plainly that the question was not answered.
   `AgentAnswer.answer` says it is never a plan or a next step.

## The set

- `tests/fixtures/data_gateway/eval03/heldout-1.json`: 12 of the evidence questions that EVAL-03
  did not keep, 6 from `thrombosis_prediction` and 6 from `financial`, drawn with seed 815.
- Built by `scripts/build_eval03.py heldout`. It is reproducible byte for byte.
- None of its questions is in EVAL-03. Their notes may only restate the question, so the set
  measures the agent's loop more than the use of a note.
- The gold answers were not audited by hand. Both sides are scored against the same key.

## How it was run

- As for EVAL-03: the full agent, each case with its own note as a document, both sources,
  `nvidia/nemotron-3-ultra-550b-a55b` on NVIDIA's free tier, and the engine with reasoning off.
- **The free tier was degraded during both runs.** About half of all model calls were answered
  429 or 500 and retried: 194 of 389 on the branch, and more on the control.
  - Two earlier control attempts stalled, one waiting more than 15 minutes on a single model
    request, and were stopped.
  - In the control, `heldout1-006` and `heldout1-011` ended in `RateLimitError` and were asked
    again; `011` twice. The figures below use those reruns.
- Reports: `heldout-1-control.jsonl` and `heldout-1-treatment.jsonl`. The first line holds the
  run's details, and each further line is one case.

## Results

| | Control | Branch |
|---|---|---|
| Right figures with both citations | 1 of 12 | 1 of 12 |
| 95% Wilson interval | 0.01 – 0.35 | 0.01 – 0.35 |
| Cases that began with a refused `source_id` | 8 | 5 |
| `source_id` refusals in all | 13 | 12 |
| Answers that are a plan ("I need to…", "Let me…") | 2 | 3 |
| Forced data queries that failed with an error | 3 | 2 |
| Answers citing no note | 5 | 5 |

Both sides answered the same case, `heldout1-002`.

## What the branch's runs show

- **Fewer runs began with a guessed source id: 8 of 12 cases fell to 5.** The total number of
  refusals stayed about the same, because the guesses that remained were repeated.
  - The guessed ids were: `default` (4), `bank_data` (2), `loans` (2), `patients`, `berka`,
    `trans` and `customer_accounts`.
  - These are names of the domain or of BIRD's original dataset. They are not words of the
    question, so the parameter's description does not stop them.
- **The plan answers did not come from the last call.** Two of the three (`007`, `009`) came
  from the step that forces a data query after a knowledge search
  (`data_query_requirement_failed`, then `data_query_skipped`).
  - That forced call failed with an error, here under the rate limits, so the model's first
    answer stood. That answer was a plan.
  - The last-call note does not reach this path. It is the same path as 4 of EVAL-03's 10
    plan answers.
- **With 12 cases a side and half the model calls retried, this set cannot show an effect of a
  few points.** The changes are kept because they cost nothing in the gates, and the
  source-guess signal points the right way. Neither change is claimed to improve answers.

## Follow-ups

1. **A plan kept after a failed forced query.** When the forced data query fails, the model's
   earlier answer stands even when it is only a plan. That answer could be replaced by a plain
   "not answered: the data service could not be reached".
2. **Show the user's source ids to the model before its first data call**, instead of
   describing them. This is the larger option the owner did not choose this time. The remaining
   guesses are domain names that a description cannot rule out.
3. **A model request that hangs past its timeout.** One control attempt waited more than 15
   minutes on one request, with a 60-second request timeout set. Find where the timeout does
   not apply, probably a streamed reply that stays open.
4. **Measure on a healthy free tier, or a larger set.** These runs are too noisy to show a small
   effect.
