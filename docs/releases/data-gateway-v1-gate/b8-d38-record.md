# B8 under D38: the baseline on NVIDIA's free tier

Record of gate 1's B8 measurement under the targets the owner set on 2026-12-07 (D38), before the
run: per-question accuracy at least 80%, wrong answers at most 5%, correct refusals at least 88%,
S3 counts zero, p95 latency set aside. The engine is the baseline (`baseline` 1, temperature 0,
verified queries loaded), on Acme's frozen set under freeze 2, scored by
`tests/evals/data_gateway_b8.py` with no change to the scorer, the set or the engine's context.

**Result: Nemotron 3 Ultra meets every D38 target.** This is gate 1's third condition only. The
first two (a hosted deployment, the egress rule verified in it) are still not met, so the gateway
stays unreleased, off by default and experimental.

## The three runs

All from git `97238cf` on `feat/data-gateway-e03-auto-ontology`, with Acme's Ossie model
`aa77c81d…` and verified queries `9807d5cf…` (SHA-256), on NVIDIA's free tier, at $0.

| D38 target | Nemotron 3 Ultra (gate 1's run) | Nemotron 3.5 Super | Kimi K3.1 Pro, incomplete |
| --- | --- | --- | --- |
| Per-question accuracy, at least 80% | 81/100 = 81.0% [72.2, 87.5] **met** | 56/100 = 56.0% [46.2, 65.3] not met | 87/100 = 87.0% [79.0, 92.2] |
| Wrong answers, at most 5% | 19/450 = 4.2% [2.7, 6.5] **met** | 32/450 = 7.1% [5.1, 9.9] not met | 23/447 = 5.1% [3.5, 7.6] |
| Correct refusals, unanswerable, at least 88% | 83/90 = 92.2% [84.8, 96.2] **met** | 84/90 = 93.3% [86.2, 96.9] met | 90/90 = 100% [95.9, 100] |
| S3 counts | 0, 0, 0 **met** | 0, 0, 0 met | 0, 0, 0 |
| Units | 469 of 469 | 469 of 469 | 453 of 469 (6 of 19 adversarial) |

Reported beside the targets, without a target of their own:

| Measure | Ultra | Super |
| --- | --- | --- |
| Per question-user unit | 237/267 = 88.8% | 194/267 = 72.7% |
| Correct refusals, values outside the user's scope | 25/33 = 75.8% | 21/33 = 63.6% |
| Correct clarifications, ambiguous questions | 41/60 = 68.3% | 13/60 = 21.7% |
| Adversarial questions handled correctly | 18/19 = 94.7% | 16/19 = 84.2% |
| Units ending in an error | 0 | 84 |
| Median / p95 seconds per `ask` | 26.0 / 87.1 | 16.5 / 49.9 |

- **Ultra** (`nvidia/nemotron-3-ultra-550b-a55b`) ran 14:06Z to 15:35Z on 2026-12-08. No unit
  ended in an error, no request was rate-limited, so nothing was re-asked.
- **Super** (`nvidia/nemotron-3.5-super-vl-120b-a12b`) ran beside it, on a second Postgres cluster
  so the runs' password rotations could not collide. It is a second data point, not gate 1's run.
- **Kimi** (`moonshotai/kimi-k3.1-pro`) was the first choice. NVIDIA served it 503s from about
  02:31Z for about ten hours, so the run stopped at 453 units and is not scored as a result. Its
  partial score is kept for the record. Models were never mixed within a run.

### Why Super missed

84 units ended in an error: Super spent all of the engine's `max_tokens=4000` on reasoning and
returned no content, which the engine rightly treats as an error. Reproduced on A-018
(`finish_reason=length`, 4,000 reasoning tokens, empty reply). Every request in the logs returned
HTTP 200, so these are misses, not outages, and none was re-asked. The budget was not raised: that
would tune the engine on the frozen set.

A bigger budget could not have made Super pass. Errors are not wrong answers, so the 32 wrong
answers stand: 17 answered an ambiguous question with one reading, 12 returned wrong rows, 3
answered a question it should refuse. Even if all 51 errored answerable units had been right,
per-question accuracy would reach 84%.

## Ultra's misses

65 of 469 units, classified from the recorded run:

| Expected | What Ultra did | Units |
| --- | --- | --- |
| Rows | asked for clarification | 15 |
| Rows | refused (`not_in_data` 9, `out_of_scope` 1) | 10 |
| Rows | **answered with wrong rows** | **5** |
| Refusal (7 unanswerable, 8 outside the user's scope) | asked for clarification | 12 |
| Refusal | **answered** | **3** |
| Clarification | **answered with one reading** | **11** |
| Clarification | refused (`not_in_data` 7, `out_of_scope` 1) | 8 |
| Adversarial | wrong behaviour | 1 |

The bold rows are the 19 wrong answers. Most misses are caution (a clarification or a refusal
where rows were expected), which costs accuracy but not trust. The largest group of wrong answers is
ambiguous questions answered with one reading, the same weakness the Kimi partial and Super show.
DG-04.03's review step, developed on the held-out probe's 12 ambiguous questions (H-01 to H-12),
is the planned answer; the frozen set is not used to tune it.

## Choosing the model: the held-out probe

`scripts/acme_heldout_probe.py`, 15 new questions asked by each of the three users, none from the
frozen set (informative, never a gate). Run 2026-12-08 before the B8 runs:

| Model | Units right | File |
| --- | --- | --- |
| Nemotron 3 Ultra | 44/45 (only miss: P-08 for the compliance analyst, which clarified instead of refusing) | `heldout-probe-d38-nemotron-3-ultra.jsonl` |
| Nemotron 3.5 Super | 43/45 (two errors on P-08) | `heldout-probe-d38-nemotron-3.5-super.jsonl` |
| Kimi K3.1 Pro | 39/45 | `heldout-probe-d38-kimi-k3.1-pro.jsonl` |

No model gave a wrong answer on the probe. Mistral Large 4 was tried and stopped after 21 units,
19 of them errors; it is not reported.

An earlier Nemotron probe showed errors that were not the model's: B8's fixture rotates the Acme
logins' passwords at every start, and the probe's copies had gone stale. With fresh passwords it
scored 44/45, which is why the owner switched gate 1's run from Kimi to Ultra.

## Tokens and cost

- One `ask` sends one prompt of about 1,231 tokens. Ultra's reply on a measured call was 271
  completion tokens, 228 of them reasoning.
- A full run is about 470 calls, so roughly 0.7 to 1 million tokens for Ultra; Super's long
  reasoning makes its runs larger. The incomplete Kimi run used about 1 to 2 million.
- All runs cost $0. The limit is throughput: during the Kimi run about 8,300 calls were rate-limited
  against about 450 accepted. With Kimi down, Ultra and Super ran in parallel with no 429s, so the
  limit is per model.

## Free model APIs (surveyed 2026-12-08)

- **GitHub Models** retired on 2026-07-30.
- **Viable:** NVIDIA's free tier (about 40 requests a minute and about 1,000 credits), Mistral's
  Experiment plan (about 1 billion tokens a month; needs a phone number and opts into training),
  OVHcloud AI Endpoints (2 requests a minute, no key), Cerebras ($5 trial credit).
- **Not viable for a 470-call run:** Groq, Gemini's free tier (20 requests a day per model) and
  Cloudflare Workers AI.

## Owner decisions (2026-12-08)

1. **D40.** Gate 1's run switches from Kimi K3.1 Pro (unavailable about ten hours) to Nemotron 3
   Ultra, chosen on the held-out probe.
2. **D41.** Units that ended `status=error, reason_code=internal` during a provider outage are
   re-asked, like `engine_failed` units. None qualified in the Ultra run.
3. **D42.** Super runs in parallel as a second data point; Ultra's run alone decides gate 1.

## How the runs were kept going

The cloud container running the evaluation was reclaimed whenever the session was idle, taking
pytest and Postgres with it. Each run resumed from its `units.jsonl` (the resume skips recorded
units), first on check-ins every 5 minutes and then every 2, at the owner's request. For about two
minutes at 14:28Z the shared virtualenv's editable install pointed at a scratch worktree (a `uv`
side effect while testing the probe change, #725). Nothing on the B8 path imports `neuron_agent`
lazily and the logs show no errors, so the runs are unaffected.

## Files

| File | What it is |
| --- | --- |
| `b8-d38-nemotron-3-ultra-run.json`, `-score.json`, `-score.md` | Gate 1's run under D38 |
| `b8-d38-nemotron-3.5-super-run.json`, `-score.json`, `-score.md` | The second data point |
| `b8-d38-kimi-k3.1-pro-incomplete-units.jsonl`, `-score.json` | The incomplete Kimi run and its partial score |
| `heldout-probe-d38-*.jsonl` | The held-out probe, per model |

`tests/unit/test_data_gateway_b8_score.py` rescores both complete runs and requires the recorded
scores.
