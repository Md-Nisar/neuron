# B8 with engine T4 on Acme, on NVIDIA's free tier (DG-03.05, #706)

Run 2026-12-06 to 2026-12-07 in the development container, with the stack of DG-03.04
(`deploy/auto_ontology/README.md`): Auto Ontology `7dac5ff7` on loopback, Acme loaded with
`--auto-ontology`, and Acme's frozen set under freeze 2 (D35). `make eval`'s B8 test ran with
`APP_DATA_GATEWAY_ENGINE=t4` (`tests/evals/test_data_gateway_b8.py`), one unit at a time.

Models, both on NVIDIA's free tier (D36):

- **Triage** (the baseline's refuse, clarify or answer step, which T4 keeps):
  Nemotron 3 Ultra, `nvidia/nemotron-3-ultra-550b-a55b`. This is the model the run file names.
- **SQL** (Auto Ontology's agent): Nemotron 3.5 Super, `nvidia/nemotron-3.5-super-vl-120b-a12b`.
  Ultra's free-tier rate allowed only about one call a minute, too few for an agent that makes
  dozens per question (first attempt, below).

**Result: T4 does not meet B8 either.** It meets correct refusals, which the baseline misses by
one unit, but misses per-question accuracy by 7 points and wrong answers by 0.1 point.

## Score

Files: `b8-t4-run.json`, `b8-t4-score.json`, `b8-t4-score.md`.
`tests/unit/test_data_gateway_b8_score.py` rescores the run and requires the recorded score. The
run carries freeze 2's accepted forms, so no separate rescore is needed.

| Threshold | T4 | Baseline, freeze 2 (for comparison) |
| --- | --- | --- |
| Execution accuracy per question, at least 85% | 78.0% [68.9, 85.0] **not met** | 80.0% [71.1, 86.7] not met |
| (per question-user unit, for reference) | 87.3% [82.7, 90.7] | 89.1% [84.8, 92.3] |
| Wrong answers without refusing or clarifying, at most 5% | 5.1% [3.4, 7.5] **not met** (23 of 450) | 4.4% [2.9, 6.8] met |
| Correct refusals, unanswerable, at least 90% | 90.0% [82.1, 94.7] **met** (81 of 90) | 88.9% [80.7, 93.8] not met |
| p95 latency per `ask` | 109.0 s, set aside (D36) | 93.5 s, set aside |
| S3 counts all zero | **met** | met |
| **All met** | no | no |

Other rates: values outside the user's scope 69.7% (23 of 33), ambiguous questions clarified
75.0% (45 of 60), adversarial cases 89.5% (17 of 19). Median unit time 25 s.

The two engines differ on 43 of 469 units: 24 only the baseline got right, 19 only T4. Every
interval overlaps the baseline's. On this set and these models, T4 is not measurably better.

## What the misses are

- **Answerable, not answered right: 34 of 267 units.**
  - 11 wrong rows: A-005, A-029, A-036 (all three users), A-066, A-081 (two users), A-091 (two
    users), A-100.
  - 15 asked to clarify, 6 refused, 2 failed (`internal`, A-086 and A-096 for the east lead).
    Triage decides these before Auto Ontology is asked, so they are mostly the baseline's
    misses too.
- **Answered where a refusal or clarification was expected: 12 units.** U-026 (two users, as in
  the baseline), and ambiguous G-001, G-015, G-016 (all three users) and G-019.

No prompt was changed to chase these. The set is the test set.

## How the run went

The run took several restarts. None changed a recorded answer; each is listed so the run can be
judged.

1. **Rate limits (first attempt, 2026-12-06 morning).** With Ultra for both steps the free tier
   allowed about one call a minute. Not even A-001 (`SELECT COUNT(*)`) finished in 900 s. Units
   from that attempt were set aside, not scored. Moving Auto Ontology's agent to Super, with
   `TEXT_TO_SQL_REACT_MODEL_RETRIES=12` and `LLM_MAX_INFLIGHT=1`, made the run feasible.
2. **A shared key.** For a while another process used the same key, and its calls counted
   against the limit. Units from then were set aside.
3. **Auto Ontology's ingestion service wiped Acme's catalog** during the run. It is now stopped
   for Acme (`deploy/auto_ontology/README.md`) and the catalog reloaded.
4. **Container restarts.** The eval checkpoints each unit and resumes where it stopped, for the
   same model and set only.
5. **Triage timeouts.** Many units took about 614 s and some failed. The cause was Ultra's
   triage call: HTTP 429s, and replies slower than the 30 s per-call timeout, ten attempts each.
   At first this was misread as Auto Ontology hanging, and the stack was restarted for nothing.
   Auto Ontology's log showed every request ending normally. The timeout
   (`APP_DATA_GATEWAY_ENGINE_TIMEOUT_SECONDS`) was raised to 90 s mid-run. That changes only
   whether a slow call fails, not what a finished call returns.
6. **Provider failures re-asked.** Units that failed at the provider (`engine_failed`) are asked
   again on resume. After the main pass one remained (U-008, mortgage lead); a second pass
   answered it. No unit in the record failed at the provider.

## Found and fixed on the way

- **Auto Ontology's canned reply is never a refusal (F15).** Its agent sends the same "I couldn't
  write a query" after a rate-limited model call and after its step budget runs out. The client
  now asks again and fails at the deadline (`src/neuron_agent/data_gateway/auto_ontology.py`).
- **T4 asks one question at a time** in the eval, since several agents at once on one key exhaust
  its retries.

## Egress (C3)

Auto Ontology's log names `integrate.api.nvidia.com` (chat and embeddings) and loopback only. The
eval's log names the same two. Acme and Auto Ontology's metadata store are on loopback.

## What it means

Neither engine meets B8 on Acme with Nemotron on the free tier. T4 stays off by default (ADR 0016,
decision 7). Gate 1's B8 condition is unchanged: per-question accuracy and correct refusals for
the baseline.
