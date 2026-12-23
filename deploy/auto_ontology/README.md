# Auto Ontology beside Acme (engine `t4`, DG-03.04)

How to run NVIDIA Auto Ontology at the pinned commit next to Acme, with the controls of its
security review in place
([`data-gateway-auto-ontology-security-review.md`](../../docs/releases/data-gateway-auto-ontology-security-review.md)).
Engine `t4` is experimental and off by default (DG-E03, owner decision D37).

**Status (2026-12-18).** Steps 1 to 7 were run at the previous pin (1.3.0) on 2026-12-06, in
Neuron's development container, on loopback, with the owner's permission for the gateway's Node
build (see the end of step 7). The pin moved to 1.4.0 on 2026-12-18 (#835), and steps 1 to 7
were run again at 1.4.0 the same day, on loopback, with the owner's permission (see the end of
step 7). The pin moved to 1.5.0 on 2026-12-23, and the steps were run again the same day, the same
way, but with a local embedding model, because NVIDIA's was down ("Embeddings" below). The
ingestion service was not started in the last two runs, for the reason in step 4.

## What runs where

| Piece | Reachable from | Port | Control |
| --- | --- | --- | --- |
| Acme, variant `--auto-ontology` | Auto Ontology's login `acme_ao_reader`, the gateway's logins | 5432 | C1, C5 |
| Metadata store (Postgres with pgvector) | the stack only | 5432 | C2, C4 |
| Backend (`auto_ontology.server`) | the Next.js gateway only | 3001 | C2 (F8: it trusts an unauthenticated user header) |
| Ingestion service | the backend only | 3002 | C2 (it takes no credential) |
| MCP server (`mcp/`) | not run | 3003 | C2 (F7: the adapter uses the REST routes) |
| Next.js gateway | the Data Gateway only | 3000 | C2 |
| pgAdmin | not run | | C2 |

Upstream binds both Python services to `0.0.0.0` in code and its Compose file publishes 3001,
3002, 5050 and the metadata store. Do neither: publish no port but 3000, and that only on the
network the Data Gateway shares. Run `scripts/auto_ontology_ports_check.py <host>` from outside the
stack; it fails if 3001, 3002, 3003, 5050 or 5432 answers. Name other ports as arguments when the
stack uses them, such as 55432 for the native run in [`env.example`](env.example).

## Steps

Pinned source: `NVIDIA/auto-ontology` tag `v1.5.0`, commit
`d1ca25881a31547e65b5d5828053acd36cd3b2ce` (2026-12-17). Check the tag still names that commit.

Why 1.5.0: `LLM_INVOKE_TIMEOUT_S` (120 s by default) now takes effect. At 1.4.0 `ChatNVIDIA`'s own
60 s default overrode it. No security fix is listed. What else matters here, read from the source:

- 15 more Alembic migrations, and new columns in the web app's schema (`prisma/migrate.sh`).
- Leave the new flags `conversation_enabled` and `app_conversation_enabled` off, as they ship. They
  store users' questions, answers and SQL per user, and Neuron calls with one service account, so
  all its users would share one memory.
- An import whose embeddings failed is saved without them (HTTP 500). Importing the same model
  again now adds the missing ones.
- The rest is in the security review, "Read at 1.5.0".

Why 1.4.0 before it (#835): at the pin before that, a chat worker that hit an error went back to the pool with
its `done` message still queued, so the next question it took, whoever asked it, could receive the
answer to the one before (fixed in `server/chat/worker.py` and `router.py`, which now also replace
a worker after an error). That earlier pin, `7dac5ff`, was the "Bump version to 1.3.0" commit of
2026-11-17, not the `v1.3.0` tag (`2531876`, 2026-11-23).

What else changed for this runbook at 1.4.0, read from the source between those two commits:

- The chat route, the `x-api-key` token, the stream's `result` (`answer.sql_code`), `error` and
  `[DONE]` events, and the canned "I couldn't write a query" reply are unchanged, so
  `data_gateway/auto_ontology.py` needs no change.
- The backend still trusts the forwarded `x-auto-ontology-user-id` header and both Python services
  still bind `0.0.0.0` (F8, C2). F6, F9, F14 and F16 are unchanged in substance.
- Feature flags are read from Settings > Management first (`frontend.configurations`), then from an
  environment variable named after the flag, then from the default in
  `infra/feature_flags.json`. Leave `semantic_compilation_enabled`, `pii_detection_enabled`,
  `table_sql_attributes_enabled` and `kumo_prediction_enabled` off, as they ship.
  `PREVENT_SEMANTIC_FK_DB_QUERIES` and `ENABLE_TABLE_SQL_ATTRIBUTES` are no longer read.
- Two answer checks are on by default (inflated aggregates, empty results) and three options are
  off (`ask_user`, answer synthesis, the requirements check). [`env.example`](env.example) turns all
  five off, so answering runs no probes beyond those reviewed at 1.3.0. They are read from the
  environment only, not from Settings.
- The model importer now reads Ossie 0.3 (step 7). Importing the same model again changes
  nothing (HTTP 200, everything skipped).

1. **Acme with Auto Ontology's login.** `ACME_ADMIN_DSN=... python scripts/acme_load.py acme
   --auto-ontology` loads `deploy/acme/sql/06_auto_ontology.sql` as well. Set the login's password
   (`ALTER ROLE acme_ao_reader PASSWORD ...`). Use `deploy/acme/sources.auto_ontology.json` as the
   gateway's sources file: it is Acme's, with `"egress": "sample_values"` (C3) and
   `"auto_ontology_target_db": "acme"`. `tests/integration/test_postgres_acme_auto_ontology.py`
   checks the login's limits.
2. **Metadata store.** A database `auto_ontology` owned by its own login, with
   `CREATE EXTENSION vector` (pgvector 0.6 or later), on a UTF-8 cluster: on `SQL_ASCII` (a `C`
   locale's default) the migrations fail, because psycopg returns bytes. Size `max_connections`
   for 4 connections per process per connected database (C4). Below pgvector 0.7 there is no
   `halfvec` type, so the vector indexes are not built and a search scans the table (a warning in
   the backend's log; enough for Acme).
3. **Backend dependencies and migrations.** In the pinned checkout,
   `uv sync --no-dev --frozen`, then `alembic upgrade head` with [`env.example`](env.example)'s
   settings loaded.
4. **Backend and ingestion service, on a private address.** Bind both explicitly instead of
   upstream's `0.0.0.0`:

   ```sh
   python -m uvicorn --factory auto_ontology.server.__main__:create_app --host 127.0.0.1 --port 3001
   python -m uvicorn auto_ontology.ingestion_service.__main__:app --host 127.0.0.1 --port 3002
   ```

   `GET /api/health/live` (3001) and `GET /health/live` (3002) answer 200.

   **Then stop the ingestion service for Acme.** It crawls every connection at each start and
   every 24 h (`ingestion_service/data_scheduler.py`), and its crawler lists only tables with
   table-level `SELECT` (`connectors/postgres.py`, `has_table_privilege`). `acme_ao_reader` has
   column grants on `complaints` and `responses` (C5), so a crawl drops both from the imported
   catalog and adds `acme_admin`'s mapping tables in their place: the agent then cannot answer
   (DG-03.05). Only the backend answers questions. If a crawl ran, repair the catalog by
   deleting the `acme` row of `catalog_database` and importing again (step 7).
5. **Gateway, on a private address.** In `frontend/`: `corepack pnpm@10.34.3 install
   --frozen-lockfile`, `pnpm build`, `sh prisma/migrate.sh` (with the same settings loaded), then
   `next start -H <private address> -p 3000`. On first start it creates the bootstrap admin.
6. **Service account.** The admin signs in (`POST /api/auth/sign-in/email`) and invites a
   **viewer** (`POST /api/invitations`, `"role": "viewer"`); the viewer accepts
   (`POST /api/invitations/<token>/accept`), signs in and mints an API token
   (`POST /api/api-tokens`, with `expires_in_days`). Put the token in the Data Gateway's secrets
   directory as `_auto_ontology_api_key`. Never give the gateway an admin token: the viewer's is
   refused (403) on admin routes such as `POST /api/invitations`.
7. **Acme's model, one way.** Auto Ontology 1.5.0 imports Ossie 0.3, as Neuron's model is
   (DG-00.02), but with each source as `database.schema.table`, so write a copy in that form, then
   import it as the admin:

   ```sh
   uv run python scripts/ossie_for_auto_ontology.py deploy/acme/acme.ossie.yaml acme > acme.ao.yaml
   curl -b admin-cookies -H 'Content-Type: application/yaml' --data-binary @acme.ao.yaml \
     http://<gateway>:3000/api/model/import
   ```

   Import **before** Auto Ontology first crawls Acme. An Ossie import names its catalog rows with
   its own ids, so on a catalog the crawler already wrote it fails with a duplicate `acme`
   database (HTTP 500 at 1.3.0; 1.4.0's importer answers such conflicts with 409, read from its
   source, not run). Neuron never imports a model back from Auto Ontology (ADR 0016 decision 7).

Verified at 1.3.0 on 2026-12-06 in the development container, steps 1 to 7 on loopback: the
import created 8 tables, 29 columns, 8 terms and 10 relationships, and `AutoOntology.write` returned
`SELECT COUNT(*) AS total_complaints FROM acme.complaints` for "How many complaints were received
in total?" in 14 s on NVIDIA's free tier. Auto Ontology's connections to Acme were all
`acme_ao_reader`'s (`pg_stat_activity`), and the ports check passed.

Verified at 1.4.0 on 2026-12-18, the same way, with the same model
(`nvidia/nemotron-3.5-super-vl-120b-a12b`) and [`env.example`](env.example) as merged:

- Steps 1 to 3: Acme loaded (54,376 complaints), and the migrations reached `93ba8e1ed7a0`.
  `tests/integration/test_postgres_acme_auto_ontology.py`: 5 passed.
- Steps 4 to 6: backend and gateway on 127.0.0.1, the viewer's token minted and refused (403) on
  `POST /api/invitations`.
- Step 7: the import created 8 tables, 29 columns, 8 terms and 10 relationships, as at 1.3.0; a
  second import of the same file changed nothing.
- `AutoOntology.write` returned the same SQL for the same question in 6.3 s. Auto Ontology's
  connections to Acme were all `acme_ao_reader`'s.
- The ports check, against the container's own address, passed for 3001, 3002, 3003, 5050 and
  5432; 3000 and 55432 did not answer there either, as every service was on loopback.

Verified at 1.5.0 on 2026-12-23, the same way and with the same chat model, but with the local
embedding model below:

- Steps 1 to 3: Acme loaded (54,376 complaints), and the migrations went from 1.4.0's
  `93ba8e1ed7a0` to `9551aa9edbb4`, on an empty store.
  `tests/integration/test_postgres_acme_auto_ontology.py`: 5 passed.
- Steps 4 to 6: backend and gateway on 127.0.0.1. The viewer's token was refused (403) on
  `POST /api/invitations`, `POST /api/api-tokens`, `POST /api/model/import` and
  `GET /api/conversation-uploads`. It can read `GET /api/connections/env` (new), which shows the
  source's scheme and login name only.
- Step 7: the first import saved 8 tables, 29 columns, 8 terms and 10 relationships, as at 1.4.0,
  then answered 500 because NVIDIA's embedding model was down. With the local model, importing
  again added the 74 missing embeddings, and a third import changed nothing.
- `AutoOntology.write` returned the same SQL for the same question in 10.3 s, and a correct join for
  the five companies with the most complaints in 18.9 s. Auto Ontology's connections to Acme were
  all `acme_ao_reader`'s.
- The ports check, against the container's own address, passed for 3001, 3002, 3003, 5050 and 5432,
  and for 3000 and 55432.
- Not run: 1.5.0 with NVIDIA's embedding model, and any check of the longer model timeout.

**Embeddings.** Auto Ontology cannot answer without an embedding model: every catalog search uses
it. On 2026-12-23 both NVIDIA models this account can call (`nemotron-3.5-embed-1b` and `-8b`)
answered `DEGRADED function cannot be invoked`. An OpenAI-compatible `/v1/embeddings` server on
loopback or inside the stack's own network can stand in; the run above used Qwen3-Embedding-0.6B
(Apache-2.0) on 127.0.0.1. Not one on any other host: it receives column sample values and users'
questions, so C3 does not allow it without a new decision. Set `EMBED_ENDPOINT`, `EMBED_MODEL`,
`EMBED_API_KEY` and `EMBED_DIMENSIONS` together, as at the end of [`env.example`](env.example)
(with the endpoint alone, NVIDIA's key would be sent to it), before the first import: the vector tables keep the width they were created with, and changing the
model later means dropping them and importing again.

**Free tier.** On NVIDIA's free tier Auto Ontology's agent did not finish a question within the
gateway's 900 s maximum (DG-03.05,
[`b8-t4-free-tier-attempt.md`](../../docs/releases/data-gateway-v1-gate/b8-t4-free-tier-attempt.md)).
`TEXT_TO_SQL_REACT_MODEL_RETRIES=12` and `LLM_MAX_INFLIGHT=1` on the backend make it wait out rate
limits rather than fail, but do not make it fast enough. Reloading Acme drops its connections;
restart the backend after a reload.

Then set, on the Data Gateway:

```sh
APP_DATA_GATEWAY_ENGINE=t4
APP_DATA_GATEWAY_AUTO_ONTOLOGY_URL=http://<gateway-private-address>:3000   # https outside development
APP_DATA_GATEWAY_SOURCES_FILE=deploy/acme/sources.auto_ontology.json
```

and, on Neuron's API, a data-tool timeout above the gateway's Auto Ontology timeout plus its triage
call, and a run timeout at least as long (`APP_DATA_GATEWAY_TIMEOUT_SECONDS`,
`APP_RUN_TIMEOUT_SECONDS`). Otherwise the user is told the data service is unavailable while the
gateway still answers.

## Egress (C3)

Auto Ontology's model calls go to the model host in `env.example` only (NVIDIA's API catalog,
D36). Its embeddings and rerank models default to NVIDIA hosts as well. Allow nothing else at the
network layer.
