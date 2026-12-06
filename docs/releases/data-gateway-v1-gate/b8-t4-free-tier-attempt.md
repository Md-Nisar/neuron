# B8 with engine T4 on Acme: not measurable on NVIDIA's free tier (DG-03.05, #706)

Attempted 2026-12-06 in the development container, with the stack of DG-03.04
(`deploy/auto_ontology/README.md`): Auto Ontology `7dac5ff7` on loopback, Acme loaded fresh with
`--auto-ontology`, and Nemotron 3 Ultra (`nvidia/nemotron-3-ultra-550b-a55b`) on NVIDIA's free tier
for both the baseline's triage and Auto Ontology's agent (D36). `make eval`'s B8 test was run with
`APP_DATA_GATEWAY_ENGINE=t4` (`tests/evals/test_data_gateway_b8.py`).

**Result: no score.** No B8 threshold can be stated for T4, met or missed. The free tier's rate
limit stops Auto Ontology's agent before it writes SQL, so a run measures the rate limit, not T4.
No run was kept as a measurement, and none is scored here.

## What was tried

| Attempt | Setup | Units | What happened |
| --- | --- | --- | --- |
| 1 | 4 workers, Auto Ontology's defaults (6 model retries), client deadline 600 s | 17 in 30 min | 13 answerable questions came back `not_in_data`. Auto Ontology's log: about 220 HTTP 429s; its agent ran out of retries and sent its canned reply with thoughts, which the client then read as a refusal |
| 2 | 1 worker, client fixed (below) | 3 in 30 min | 2 failed at the deadline; Auto Ontology's 429 count rose from 640 to 894 |
| 3 | 1 worker, `TEXT_TO_SQL_REACT_MODEL_RETRIES=12`, `LLM_MAX_INFLIGHT=1`, deadline 900 s | 1 in 16 min | A-001 ("How many complaints were received in 2025?", reference `SELECT COUNT(*) FROM acme.complaints`) failed at 929 s; episodes ended `budget_exhausted` (24 tool calls, no SQL) and `model_error` |
| 4 | Auto Ontology restarted cleanly, nothing else running, one direct request | 1 question | No reply in 900 s: 96 rate-limit retries, backoff up to 61 s, first episode `model_error` |

A direct probe of the key afterwards: three one-line requests 5 s apart answered 200, 429, 429.
On this model the free tier then allowed about one call a minute. The baseline makes about two
model calls per question and was measured this way ([freeze 2](b8-nemotron-freeze-2-score.md)). Auto Ontology's agent makes
dozens per question, with up to 24 tool calls, so at that rate one question takes longer than the
client's maximum deadline (900 s), and 469 units would take days even where they succeed.

Before the rate limit, the same stack answered one question correctly in 14 s (DG-03.04), so the
adapter and the stack work. The limit is the endpoint's capacity, not the adapter.

## Found and fixed on the way

- **Auto Ontology's canned reply is never a refusal (F15).** Its agent sends the same "I couldn't
  write a query" with the same thoughts after a rate-limited model call (`model_error`) and after
  its step budget runs out (`budget_exhausted`). Attempt 1 read 13 of 17 answerable questions as
  refusals for that reason. The client now always asks again and fails at the deadline
  (`src/neuron_agent/data_gateway/auto_ontology.py`, with tests).
- **T4 asks one question at a time** in the eval, since four agents at once on one key exhaust its
  retries.

## What would make it measurable

Any of these is an owner decision, since D36 chose the free tier and no paid runs are made:

1. An endpoint with more capacity for Nemotron (a paid NVIDIA tier or a self-hosted NIM). Then
   re-run `make eval` with `APP_DATA_GATEWAY_ENGINE=t4`; the harness, checkpointing and scorer are
   ready.
2. A smaller, stated sample on the free tier, run over days. It would not be B8 on the frozen set
   and would carry wide intervals.
3. Leave T4 off (the default). The baseline stays the engine, with the B8 result recorded under
   freeze 2.

Egress (C3) was not recorded as a run's: Auto Ontology's log shows requests to
`integrate.api.nvidia.com` only (chat and embeddings), with Acme and its metadata store on
loopback.
