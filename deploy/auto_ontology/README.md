# Auto Ontology beside Acme (engine `t4`, DG-03.04)

How to run NVIDIA Auto Ontology at the pinned commit next to Acme, with the controls of its
security review in place
([`data-gateway-auto-ontology-security-review.md`](../../docs/releases/data-gateway-auto-ontology-security-review.md)).
Engine `t4` is experimental and off by default (DG-E03, owner decision D37).

**Status (2026-12-06).** Steps 1 to 4 were run in Neuron's development container. Steps 5 to 7 were
not run there, because the container's permission policy refused installing and building the
gateway's Node packages; they follow P0's run of the same commit
(`spike/data-gateway-p0:dg-p0/auto-ontology/README.md`).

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
5. **Gateway (not run here).** In `frontend/`: `corepack pnpm@10.34.3 install --frozen-lockfile`,
   `pnpm build`, `sh prisma/migrate.sh`, then `next start` on the private address, port 3000.
6. **Service account (not run here).** The bootstrap admin invites a **viewer**; the viewer mints
   an API token (`POST /api/api-tokens`). Put the token in the Data Gateway's secrets directory as
   `_auto_ontology_api_key`. Never give the gateway an admin token.
7. **Acme's model, one way (not run here).** As the admin, `POST /api/model/import` with
   `deploy/acme/acme.ossie.yaml` as the body (Apache Ossie YAML). Neuron never imports a model
   back from Auto Ontology (ADR 0016 decision 7).

Then set, on the Data Gateway:

```sh
APP_DATA_GATEWAY_ENGINE=t4
APP_DATA_GATEWAY_AUTO_ONTOLOGY_URL=http://<gateway-private-address>:3000   # https outside development
APP_DATA_GATEWAY_SOURCES_FILE=deploy/acme/sources.auto_ontology.json
```

## Egress (C3)

Auto Ontology's model calls go to the model host in `env.example` only (NVIDIA's API catalog,
D36). Its embeddings and rerank models default to NVIDIA hosts as well. Allow nothing else at the
network layer.
