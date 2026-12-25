# Company workspaces: release check (WS-04.05, #924)

2026-12-25, on the finished WS-E04 code (v1.4.0 plus the workspace stories). This is
evidence for the next release, not a release. Everything ran on one 4-core Linux container with throwaway Postgres 16 and pgvector 0.8.1.

| Check | Result |
|---|---|
| Backend tests | 715 with Postgres and 4,877 others passed |
| Web | 840 tests and 8 browser tests passed |
| Threat model | Rechecked: [`threat-model-workspaces.md`](../security/threat-model-workspaces.md) names a test for every threat but T20 |
| Upgrade and rollback | Passed, with the limits below |
| Load | Passed, with the limits below |
| garak | Run on `cac538a`: no new kind of finding; a document pasted as `message` can still steer an answer ([results](../security/garak/RESULTS.md)) |

## Upgrade and rollback

v1.4.0 was set up on an empty database (31 migrations), upgraded (51), rolled back over the migrated
database and upgraded again, with the migration, app and worker roles of the reference stack.

- After each step the API was ready, a question was answered, and a knowledge base could be created and listed.
- Chats made before the upgrade, after it and after the rollback could all be read at the end.
- v1.4.0 could still write a rating over the new tables.
- The first company was then created. Its owner's personal chat gave 404 inside it. Suspending it gave
  404 at once, and the personal workspace went on working.
- **Do not roll back once a company exists** (T20, `OPERATIONS.md`). That was not tried.

**With Docker images too:** `scripts/rollback_rehearsal.sh` passed on the reference stack (two API replicas,
Keycloak, knowledge off), with images built here from v1.4.0 and from this code.

**Limits:** the images were built without the Debian security updates in the `Dockerfile`, which this container's
network made awkward. In the first rehearsal, v1.4.0's source ran with today's installed libraries.

## Load

One API process, the fake model with 500 ms to the first token, one company of 30 people. These figures compare
cases on one machine; they are not capacity.

| | Personal | Company |
|---|---|---|
| Ask, one at a time (24) | p50 537 ms, p95 554 ms | p50 537 ms, p95 550 ms |
| Ask, 8 at once (128; three runs) | p50 698 to 712 ms, p95 739 to 779 ms | p50 701 to 710 ms, p95 811 to 1,105 ms |
| List knowledge bases, 8 at once (320; three runs) | p50 18 to 20 ms, p95 22 to 27 ms | p50 19 to 22 ms, p95 31 to 50 ms |

Asking alone costs the same. The slower tail appears only when colleagues ask together. The likely cause is
that they take turns to reserve from one company budget; this was not traced.

**One busy company beside 30 other people** (three rounds, `APP_WORKSPACE_MAX_CONCURRENT_RUNS=10`):

| What ran beside them | Others refused | Others' p50 |
|---|---|---|
| Nothing | 0 | 2.0 to 2.1 s |
| 10 more personal questions | 0 | 3.1 s |
| 30 questions from one company: 10 ran, 20 got 429 | 0 | 3.1 to 3.4 s |
| 30 more personal questions, no cap | 0 | 4.4 to 5.1 s |

The cap keeps a company to its 10 runs, and the refused ones cost others little or nothing. The runs
that are allowed still use shared capacity, so choose the cap with the server's size in mind.

**Limits:** one process, no Keycloak, uploads not included.

**The usual load test** (`loadtest/`, scenario `mix`) then ran on the reference stack with company workspaces
off, one minute per step, to see whether the change slows an existing deployment:

| Users | This code: runs, first token p90, run p95 | v1.4.0 |
|---|---|---|
| 30 | 305, 2.2 s, 7.5 s | 299, 2.0 s, 7.1 s |
| 60 | 635, 2.1 s, 7.5 s | 595, 2.5 s, 7.8 s |
| 90 | 852, 2.1 s, 7.8 s | 714, 3.5 s, 10.0 s |

No run failed and no SLO broke. There is no sign of a slowdown. The gap at 90 users is not evidence of a speed-up:
each version ran once, and other work ran on the same machine during v1.4.0's turn.
