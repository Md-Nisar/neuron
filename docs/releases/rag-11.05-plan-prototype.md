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

## The tool loop on Super, whole hard set (one trial)

| Category | Ultra, 3 trials (RAG-13.02, set 1.2.0) | Super, 1 trial |
| --- | ---: | ---: |
| Multi-hop | 0.548 | **0.857** |
| Follow-up turns | **0.868** | 0.615 |
| Synthesis | 0.966 | 0.889 |
| Vocabulary mismatch | 0.933 | 0.900 |
| Comparison | 1.000 | 1.000 |
| Unanswerable, abstained | 0.917 | 0.875 |

66 runs, no step-limit failures. Super answers the 3- and 4-step questions Ultra gave up on, 8 of
10. It is worse on follow-up turns, and not for its reasoning: in all five failures it did not
cite a passage (a long-form answer counts only when it cites a required source); in some it
answered from general knowledge, in others it said the documents did not have it and answered
anyway. One trial of Super is not enough to settle a model choice: one run is about 0.07 of a
category here.

## Recommendation (for the owner)

1. **Keep ADR 0017 proposed and do not build it.** The prototype of its path loses to the tool
   loop on the same model. If the owner prefers, mark it rejected with this record.
2. **Decide the default model on evidence.** Ultra is unavailable today, and Super gains 0.31 on
   multi-hop while losing 0.25 on follow-ups, a citation failure that the prompt or the citation
   check may fix. Next: two more trials of Super on the whole hard set and the main eval
   (`knowledge_retrieval_live.json`), then a model-change proposal with its numbers, or a
   follow-up-citation fix first.

## Reproduce

The prototype is not committed. The tool-loop runs are the live harness with
`APP_DEFAULT_MODEL=nvidia:nvidia/nemotron-3.5-super-vl-120b-a12b` and
`APP_KNOWLEDGE_EVAL_TRIALS=1`, as in `docs/releases/rag-14.01-latency-cost-profile.md`,
"Reproduce".
