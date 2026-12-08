# RAG-11.05: a plan-and-verify prototype, and what the model changes

Date: 2026-12-01. Story RAG-11.05, ADR 0017 (proposed). Not a release. **Result: do not build
ADR 0017 now.** A throwaway prototype of its path scored below the existing tool loop, and the
tool loop on another model answers most multi-hop questions without it. The open question is
the model, not the graph.

## Why a prototype first

RAG-13.04 was built, measured and removed. This time the path was tried as a throwaway script
before any product code: the same retriever, documents, grader and cases as the live harness
(`tests/integration/test_live_knowledge_hard.py`), hard set 1.2.0, its 14 multi-hop cases. The
script was not committed.

The chat model of the RAG-13.02 baseline, `nvidia/nemotron-3-ultra-550b-a55b`, timed out on
every call on 2026-12-01 (a two-word request did not finish in 90 s). The runs below use
`nvidia/nemotron-3.5-super-vl-120b-a12b`, the largest Nemotron that answered, and compare
against the tool loop **on the same model**, so the model is not what differs.

## Runs (one trial each)

| Path, on Nemotron 3.5 Super | Multi-hop correct | Model calls per answer |
| --- | ---: | ---: |
| ADR 0017 as written: plan all steps first, one search per step, answer | 4 of 14 | 4 to 6 |
| Variant: decide the next search after each step ("self-ask"), up to 4 | 7 of 14 | 8 (p50) |
| The existing tool loop, unchanged | **12 of 14** | as today |

Every step's answer in the prototype was checked in code (ADR 0017 P2): it must occur in the
passage it names and must not merely repeat the step's own words. The prototype ran its calls
with thinking off; the tool loop ran as the product runs it, with thinking on.

**Why planning first fails.** A plan written from the question alone has to guess the chain's
shape before seeing the documents. It merged steps ("which country was he born in", when the
document gives a district, whose own page gives the country), wrote "that person" instead of
naming the earlier answer, and once misread "III" as "Ill". Deciding each step after the last
one fixed some of these (7 of 14), but not enough.

## The tool loop on Super, whole hard set (three trials)

| Category | Ultra, 3 trials (RAG-13.02, set 1.2.0) | Super, 3 trials |
| --- | ---: | ---: |
| Multi-hop | 0.548 | **0.786** |
| Follow-up turns | **0.868** | 0.658 |
| Synthesis | **0.966** | 0.889 |
| Vocabulary mismatch | 0.933 | 0.900 |
| Comparison | 1.000 | 0.972 |
| Unanswerable, abstained | 0.917 | 0.875 |

194 runs graded of 198, no step-limit failures. Four runs (2%) ended as `structured_output_error`:
Super did not return a valid answer after the retries. Per trial, Super's multi-hop was 0.86,
0.71, 0.79 and its follow-ups 0.62, 0.75, 0.62, so both differences hold across trials.

**Why the follow-ups fail.** Not missing citations, as a first reading of trial 1 suggested. A
probe logged the `citations` Super returned on the five failing follow-ups, twice each: in 9 of
10 runs it listed passages, and every one it listed validated. Over three trials the 13
follow-up failures are false abstentions (5), citing passages that are not the required source
(4), not resolving what the follow-up refers to (3) and a retrieval miss (1). Super also copies
cite ids into the answer text in about a third of answers, next to the listed citations; a user
would see them.

**Cost, against the RAG-14.01 budget** (all 197 answers, `scripts/knowledge_profile.py`):

| Per answer, p95 | Budget | Super |
| --- | ---: | ---: |
| Answer time | 45 s | 54.1 s |
| Input tokens | 30k | 38.7k |
| Output tokens | 2k | 4.3k |
| Model turns | 6 | 7 |

Super is over on all four; its output includes its reasoning. Time was measured while the free
tier was rate-limiting, so it is an upper bound; tokens and turns are not affected by that.

**The main answer eval** (`tests/integration/test_live_knowledge_answers.py`, dataset 2.0.0,
224 cases) did not finish: the free tier rate-limited both runs, after 50 answers and after 1.
On those 50: correct 0.88, cited correctly 0.86 (gate 0.90), no unanswerable case reached. It is
inconclusive, and its dataset is larger than the 1.2.0 set Ultra's v1.3.0 runs used.
(`knowledge_retrieval_live.json` measures retrieval only and does not involve the chat model.)

**The main answer eval on Ultra** (2026-12-05, Ultra answering again, same test, provider retries
raised to 5): 194 of 224 cases answered; the free tier rate-limited the last 30 (10 answerable,
20 unanswerable) and two ended as `structured_output_error`. On what was answered:

| Dataset 2.0.0, one trial | Ultra | Gate |
| --- | ---: | --- |
| Cited correctly | **0.966** (170 of 176); 0.904 if all 12 unanswered count as misses | ≥ 0.90: met either way |
| Abstained | 14 of 16 (`unanswerable-014`, `-024`) | all: **not met** |
| Correct | 0.949 (CI 0.906 to 0.973) | reported |
| Hallucination | 0.051 | reported |
| False refusal | 0.0 | reported |

On the 50 cases Super answered on 2026-12-01, Ultra cited all 50 correctly (Super: 43) and
answered 48 perfectly (Super: 44). The two missed abstentions are false-premise questions from
dataset 2.0.0 ("Who replaced the impeller on pump P-2", when only P-1's was; "the fifth function
of the NIST AI RMF Core", which has four). Earlier releases' runs used the 64 + 12 case set, so
this is Ultra's first record on 2.0.0.

A second run asked only the 32 unfinished cases (`APP_KNOWLEDGE_EVAL_CASES`); the rate limit
let 6 through. Both answerable ones were cited correctly; of the 4 unanswerable, two more were
not abstained (`unanswerable-023`, "the seventh Function of the NIST CSF 2.0", which has six;
`-025`, a security.txt "priority" field RFC 9116 does not define). Pooled: cited correctly
**0.966** (172 of 178 answerable asked; 10 never answered), abstained **16 of 20** (16
unanswerable never answered). All four misses are false-premise questions: Ultra answers the
nearest true thing instead of saying the premise is wrong. AC4 is not met on dataset 2.0.0
whatever the unasked cases do.

## Recommendation (for the owner)

1. **Keep ADR 0017 proposed and do not build it.** The prototype of its path loses to the tool
   loop on the same model. If the owner prefers, mark it rejected with this record.
2. **Do not switch the default model to Super.** It answers multi-hop questions better (+0.24)
   but is worse on follow-ups (-0.21), fails 2% of runs on structured output, and is over every
   RAG-14.01 budget. Ultra stays the default; its outage on 2026-12-01 is an availability
   question (a fallback model, now usable on a hang: `APP_FALLBACK_MODELS` with a request
   timeout that fits the run), not a quality one; on the main eval Ultra cites correctly 0.966. A model change needs a model that keeps the
   other categories and the budget, measured on the hard set and a finished main eval.

## Reproduce

The prototype is not committed. The tool-loop runs are the live harness with
`APP_DEFAULT_MODEL=nvidia:nvidia/nemotron-3.5-super-vl-120b-a12b` and
`APP_KNOWLEDGE_EVAL_TRIALS=1`, as in `docs/releases/rag-14.01-latency-cost-profile.md`,
"Reproduce".
