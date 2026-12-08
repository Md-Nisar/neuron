# Auto Ontology beside Acme (engine `t4`, DG-03.04)

How to run NVIDIA Auto Ontology at the pinned commit next to Acme, with the controls of its
security review in place
([`data-gateway-auto-ontology-security-review.md`](../../docs/releases/data-gateway-auto-ontology-security-review.md)).
Engine `t4` is experimental and off by default (DG-E03, owner decision D37).

**Status (2026-12-06).** Steps 1 to 7 were run in Neuron's development container, on loopback,
with the owner's permission for the gateway's Node build (see the end of step 7).

## What runs where

| Piece | Reachable from | Port | Control |
| --- | --- | --- | --- |
| Acme, variant `--auto-ontology` | Auto Ontology's login `acme_ao_reader`, the gateway's logins | 5432 | C1, C5 |
| Metadata store (Postgres with pgvector) | the stack only | 5432 | C2, C4 |
| Backend (`auto_ontology.server`) | the Next.js gateway only | 3001 | C2 (F8: it trusts an unauthenticated user header) |
| Ingestion service | the backend only | 3002 | C2 (it takes no credential) |
| Next.js gateway | the Data Gateway only | 3000 | C2 |
| pgAdmin | not run | | C2 |

Upstream binds both Python services to `0.0.0.0` in code and its Compose file publishes 3001,
3002, 5050 and the metadata store. Do neither: publish no port but 3000, and that only on the
network the Data Gateway shares. Run `scripts/auto_ontology_ports_check.py <host>` from outside the
stack; it fails if 3001, 3002, 5050 or 5432 answers.

## Steps

Pinned source: `NVIDIA/auto-ontology` at `7dac5ff7bce3daf42e2115ef392146a542fa15d2` (1.3.0).

1. **Acme with Auto Ontology's login.** `ACME_ADMIN_DSN=... python scripts/acme_load.py acme
   --auto-ontology` loads `deploy/acme/sql/06_auto_ontology.sql` as well. Set the login's password
   (`ALTER ROLE acme_ao_reader PASSWORD ...`). Use `deploy/acme/sources.auto_ontology.json` as the
   gateway's sources file: it is Acme's, with `"egress": "sample_values"` (C3) and
   `"auto_ontology_target_db": "acme"`. `tests/integration/test_postgres_acme_auto_ontology.py`
   checks the login's limits.
2. **Metadata store.** A database `auto_ontology` owned by its own login, with
   `CREATE EXTENSION vector` (pgvector 0.6 or later). Size `max_connections` for 4 connections
   per process per connected database (C4).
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
7. **Acme's model, one way.** Auto Ontology 1.3.0 imports Ossie 0.2, and Neuron's model is 0.3
   (DG-00.02), so write a copy in its form, then import it as the admin:

   ```sh
   uv run python scripts/ossie_for_auto_ontology.py deploy/acme/acme.ossie.yaml acme > acme.ao.yaml
   curl -b admin-cookies -H 'Content-Type: application/yaml' --data-binary @acme.ao.yaml \
     http://<gateway>:3000/api/model/import
   ```

   Import **before** Auto Ontology first crawls Acme. An Ossie import names its catalog rows with
   its own ids, so on a catalog the crawler already wrote it fails with a duplicate `acme`
   database (HTTP 500). Neuron never imports a model back from Auto Ontology (ADR 0016
   decision 7).

Verified on 2026-12-06 in the development container, steps 1 to 7 on loopback: the import created
8 tables, 29 columns, 8 terms and 10 relationships, and `AutoOntology.write` returned
`SELECT COUNT(*) AS total_complaints FROM acme.complaints` for "How many complaints were received
in total?" in 14 s on NVIDIA's free tier. Auto Ontology's connections to Acme were all
`acme_ao_reader`'s (`pg_stat_activity`), and the ports check passed.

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
