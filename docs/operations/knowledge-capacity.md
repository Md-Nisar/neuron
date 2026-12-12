# Knowledge Engine capacity model and scaling design

RAG-14.04 (#665). For the owner to review before a hosted deployment is sized. It turns the
measurements of RAG-14.01 (latency and cost per answer), RAG-14.02 (retrieval at 1M chunks),
RAG-14.03 (ingestion with the real parser) and RAG-09.06 (load on the reference stack) into:

- a model from users, documents and chunks to CPU, memory, storage and Postgres size;
- how each component scales, with the limit, the signal and the step;
- failure modes and SLOs for search and ingestion;
- what changes on ADR 0008's hosted target.

**How to read the numbers.** Every number is marked:

- **[M]** is measured. It cites its record:
  - **P:** `docs/releases/rag-14.01-latency-cost-profile.md`
  - **S:** `docs/releases/rag-14.02-scale-benchmark.md`
  - **I:** `docs/releases/rag-14.03-ingestion-throughput.md`
  - **G:** `docs/releases/rag-14.06-ingestion-scaling.md`
  - **L:** `docs/releases/v1.2.0-gate/knowledge-load-baseline.json` and its `knowledge-load-steps/`
  - **Q:** `qa/retrieval_scale_benchmark.md`
  - **C:** a default in `config/settings.py`
- **[E]** is an estimate, worked out from [M] figures with the arithmetic shown.

All [M] figures come from a 4-vCPU, 15–16 GB host running the whole stack, with free-tier hosted
models. No hosted deployment has ever run, so every figure here is a starting point to replace with
production telemetry.

## 1. Unit costs

| Unit | Cost | Source |
| --- | --- | --- |
| Answer: model turns | mean 2.8, p95 6 | [M] P |
| Answer: searches | mean 1.7 | [M] P |
| Answer: input / output tokens | mean 8.2k / 0.63k; p95 28.4k / 1.4k | [M] P |
| Answer: wall time | mean 17.5 s, p95 40.5 s; model turns are about 88% of it | [M] P |
| Search, small base, 8 in flight | p50 47 ms, p95 110 ms (fake embeddings, no reranker) | [M] L |
| Search, 1M chunks, one at a time (hybrid, large base) | p50 84 ms, p95 298 ms (no embed, no rerank) | [M] S |
| Search: hosted query embedding | p95 449 ms | [M] P |
| Search: hosted rerank | p50 526 ms, p95 3,344 ms (over its 1,500 ms budget) | [M] P |
| Search throughput, 1M chunks, Postgres only | 10–24 searches/s on 4 vCPUs | [M] S |
| Page ingested: parse (docling-serve, CPU) | 2.6 s with 4 vCPUs to itself | [M] I |
| Page ingested: whole pipeline | 21–26 pages a minute per 4-vCPU parser | [M] I |
| Page ingested: whole pipeline, born-digital PDFs with OCR only if needed (the default since RAG-14.06) | about 39 pages a minute per 4-vCPU parser | [M] G |
| Page ingested: parse, scanned PDF (full-page OCR) | about 15 s | [M] G |
| Page → chunks | 3.0 chunks per page (400-token chunks) | [M] I (1,145 chunks / 383 pages) |
| Chunk: embedding, one request stream | 0.075 s | [M] I |
| Chunk: Postgres size, tables and indexes | about 11 KB | [M] Q, S |
| Chunk: HNSW + full-text index | 2.6 KB + 0.7 KB (3.3 GB per 1M chunks) | [M] S |
| Page: original file in the blob store | about 20 KiB (the nine NIST PDFs) | [M] corpus manifest |
| API process memory under load | 170–250 MiB | [M] L |
| Worker process memory (no docling) | 130–210 MiB | [M] L |
| docling-serve memory | peak 7.6 GB | [M] I |
| Postgres connections | per API process: pool of 10; per worker: up to 2 × concurrency + 3 (7 at the default 2): the job queue's pool of concurrency + 2, one connection per running ingestion, one for maintenance | [M] C |

## 2. The capacity model

### Inputs

- **U:** users active in the peak hour.
- **q:** answers per active user in that hour. Plan with **q = 6** [E: no production usage exists;
  this is one question every 10 minutes per active user].
- **D:** pages in all knowledge bases. Each user may hold up to 20,000 pages [M] C.

### Formulas

| Quantity | Formula | Basis |
| --- | --- | --- |
| Chunks | 3 × D | [M] I |
| Postgres knowledge data | 11 KB × chunks = 33 KB × D | [M] Q, S |
| Hot set (indexes that must stay in RAM) | 3.3 KB × chunks ≈ 10 KB × D | [M] S |
| Blob store | 20 KiB × D | [M] corpus |
| Answers in flight at peak | U × q × 17.5 s ÷ 3,600 | [E] from [M] P |
| Searches a second at peak | U × q × 1.7 ÷ 3,600 | [E] from [M] P |
| Input tokens an hour at peak | U × q × 8.2k | [E] from [M] P |
| First ingestion of D pages | D ÷ (22 × parsers) minutes; D ÷ (39 × parsers) for born-digital PDFs | [E] from [M] I, G |

### Three sizes [E]

| | Small | Medium | Large |
| --- | ---: | ---: | ---: |
| U, peak active users | 50 | 500 | 5,000 |
| D, pages | 20,000 | 200,000 | 2,000,000 |
| Chunks | 60k | 600k | 6M |
| Postgres knowledge data | 0.7 GB | 6.6 GB | 66 GB |
| Hot set in RAM | 0.2 GB | 2 GB | 20 GB |
| Blob store | 0.4 GB | 4 GB | 41 GB |
| Answers in flight | 1.5 | 15 | 146 |
| Searches a second | 0.14 | 1.4 | 14 |
| Input tokens an hour | 2.5M | 25M | 246M |
| First ingestion, 1 parser | 15 h | 6.3 days | 63 days |
| First ingestion, 1 parser, born-digital PDFs (G) | 8.5 h | 3.6 days | 36 days |
| First ingestion, 4 parsers | 3.8 h | 38 h | 16 days |
| Within measured range? | yes | yes (1M measured) | **no**: 6M chunks; 5M was not run (S) |

What this says:

- **Searches a second are not the first limit.** Even Large needs about 14 a second, inside the
  10–24 measured on one 4-vCPU Postgres at 1M (S). Small and Medium need under 2.
- **The first limits are, in order:**
  1. **The chat model provider:** 88% of answer time and all the token cost.
  2. **The reranker's tail:** the only search stage over budget (P).
  3. **Parser throughput,** for a large first upload (I).
- **Postgres size is not the problem; RAM for the hot set is.** At 1M chunks, a cold cache gave a
  full-text p95 of 4.1 s against 0.27 s warm (S).

## 3. How each component scales

Each row gives the limit, the signal that shows it, and the step to take. The signals are existing
metrics and alerts (`deploy/observability/prometheus-alerts.yaml`) unless marked "new".

| Component | Limit | Signal (trigger) | Step |
| --- | --- | --- | --- |
| **API replicas** | CPU of the replica running runs and searches. Runs mostly wait on the model provider, so CPU is low: 38% mean with 30 chat and 8 search users (L). | `http.server.active_requests` and CPU above 70% for 15 minutes; `NeuronRunDurationBurnRate1H` or `NeuronTtftBurnRate1H` while the provider's own latency is normal | Add a replica. Each adds 10 Postgres connections [M] C. ADR 0008 starts with two. |
| **Postgres connections** | The plan's `max_connections` | `NeuronPostgresPoolSaturated` (`neuron_db_pool_waiting > 0`) | Raise `APP_POSTGRES_POOL_MAX_SIZE` while replicas × pool + workers × (2 × concurrency + 3) + 5 stays under `max_connections`; past that, a larger plan. Keep separate pools per role (section 5). |
| **Workers** | Waiting on the parser, not their own CPU: 2 parses at once gave only about 20% more pages than 1 (I) | `NeuronKnowledgeQueueStuck` (oldest job over 30 minutes) with `neuron.knowledge.ingest.parse` over 80% of ingestion time | Add a **worker and parser pair**. A worker without a new parser only queues more work on the same CPUs. |
| **Parser (docling-serve)** | About 22 pages a minute per 4 vCPUs (I); 7.6 GB memory (I) | Queue age as above, or a first upload whose estimate (D ÷ 22 per parser) is longer than the owner's target; `parser_unavailable` in `neuron_knowledge_ingest_stage_errors_total` (out of memory) | Give each parser at least 4 vCPUs and 8 GiB. Scale out one per worker. A GPU parser is the step when more than about 30,000 pages a day must be parsed (one CPU parser does 22 × 1,440 ≈ 31,700 [E]). |
| **Embedding provider** | One request stream does about 260 pages a minute (I), 10× the parser | `neuron.knowledge.ingest.embed` over 30% of ingestion time; `embedding_provider_unavailable` or `embedding_quota_exhausted` stage errors; `dense_skipped` in `neuron.knowledge.search.degraded` | Batch size above 1 (the `openai_compatible` default is 32 [M] C), then more TEI replicas. **Production must not use the NVIDIA trial** (spike §5): its content screening also refused two public papers (I). |
| **Reranker** | Its tail: p95 3,344 ms against a 1,500 ms budget (P) | `neuron.knowledge.search.rerank` p95 over 1,500 ms; `NeuronKnowledgeSearchSlow` (p95 over 5 s); `rerank_skipped` in search degraded | RAG-14.05: lower `APP_KNOWLEDGE_RERANKER_TIMEOUT_SECONDS` (6 s [M] C) with RRF order as the fallback, or a self-hosted reranker. Measure the quality cost first. |
| **Chat model provider** | Its rate limits and latency; 88% of answer time (P) | `NeuronProviderErrorsBurnRate1H`, `NeuronErrorClassProviderQuotaExhausted1H`, `neuron.model.fallbacks` | A higher provider tier sized from input tokens an hour (section 2); the configured fallback model. No Neuron change scales this. |
| **Postgres, vertical** | RAM for the hot set; CPU under concurrent full-text search (S: p95 over budget at 32 in flight, outside the vector stage) | Hot set (HNSW + full-text index sizes) over half the instance's RAM; buffer cache hit ratio under 99% (new: from `pg_stat_database`); `neuron.knowledge.search.duration` p95 over 2 s with the hosted stages within budget | A larger instance first. RAM is the cheap fix: at 1M chunks the hot set is 3.3 GB (S). |
| **Postgres, read replicas for search** | The primary's CPU, when searches and ingestion writes compete | Primary CPU over 70% with search the main load, after the vertical step | Route `Retriever` reads to a replica. It needs a read DSN setting and a story: RLS and `SET LOCAL` work the same on a replica, and the app role is the same. Replication lag means a just-ready document may not be found for a moment. |
| **Postgres, partitioning by profile** | One `knowledge.embeddings` table holds every profile, so a re-index (RAG-09.04) doubles it while it runs | Embeddings table over about 5M rows, or a re-index whose build outgrows `maintenance_work_mem`. At 1M the 2.6 GB graph already exceeded 1.8 GB (S). | Partition `knowledge.embeddings` by `profile_id`, so each profile has its own HNSW index and a retired profile drops as a partition. This needs a migration and a story. |
| **External vector store (RAG-12.04)** | Its trigger: Postgres misses the dense-stage or recall target | Dense-stage p95 over 150 ms, or recall@10 under 0.95 at `ef_search` 400, on the hosted deployment | Not met at 1M (S). Re-evaluate at 5M and on the hosted deployment with real embeddings. |

**Order of steps for growth:**

1. Larger Postgres RAM.
2. Worker and parser pairs as ingestion needs.
3. API replicas.
4. Read replicas.
5. Partitioning.
6. An external vector store, last and only on its trigger.

## 4. Failure modes and SLOs

### Search

**SLOs, proposed [E], from the budget the owner agreed on 2026-11-30 (P):**

| SLO | Target |
| --- | --- |
| p95 search time | 2 s or less |
| Searches answered without an error | 99.5% (degraded searches count as answered) |
| Searches degraded | under 5% |

| Failure | What happens | Signal |
| --- | --- | --- |
| Query embedding fails or times out | Dense search is skipped; full text alone answers | `dense_skipped` |
| Reranker fails or times out | Fused (RRF) order is kept | `rerank_skipped` |
| Postgres restarted or cold cache | p95 over 4 s until the indexes are in memory (S) | `NeuronKnowledgeSearchSlow` |
| Pool exhausted | Requests wait up to `APP_POSTGRES_POOL_TIMEOUT_SECONDS` (10 s [M] C), then fail | `NeuronPostgresPoolSaturated`, `NeuronKnowledgeSearchErrors` |
| Many roles share bases | One reader's allowed set spans 50 roles: p95 4.7 s at 8 in flight (S) | search p95 by allowed-set size (new label, if needed) |

### Ingestion

**SLOs, proposed [E]:**

| SLO | Target |
| --- | --- |
| Documents ready, excluding refusals of the file itself | 99% (`no_text`, `encrypted_pdf`, size limits and similar) |
| Oldest queued job | under 30 minutes outside an announced bulk upload |
| A bulk upload's estimate | announced as D ÷ (22 × parsers) minutes |

| Failure | What happens | Signal |
| --- | --- | --- |
| Parser down or out of memory | Retried 5 times over about 13 minutes, then the document fails | `parser_unavailable`, `NeuronKnowledgeIngestFailing` |
| Embedding provider down | The same retries | `embedding_provider_unavailable` |
| Embedding provider refuses content | The document fails at once; it is not retried (I) | `embedding_provider_rejected` |
| Worker killed | The job returns to the queue after 30 s and runs again | `knowledge.worker.stalled_jobs_retried` |
| Bulk upload | Queue age grows by about one minute per 22 pages ahead per parser (I) | `NeuronKnowledgeQueueStuck` after 30 minutes |

## 5. Pool and role separation as it grows

- **Each process type keeps its own role and pool:**
  - API replicas use the app role (`APP_POSTGRES_DSN`).
  - Workers use the worker role (`APP_POSTGRES_WORKER_DSN`); the worker refuses a privileged
    role at start.
  - Only the pre-deploy step uses the migrator.
  - A read replica for search uses the app role, so RLS and `allowed_kbs` apply unchanged.
- **Connections are counted per role** in section 3's connection row. Scaling workers never draws
  from the API's pool, and the API never holds the worker's credentials.
- **docling-serve and TEI stay on an internal network** with no egress (ADR 0014 K2). Scaling
  them out adds internal services, not public endpoints.

## 6. On ADR 0008's hosted target

ADR 0008 chose Render: two small web instances, Render Postgres, a cron job and a Collector. For
the Knowledge Engine it adds:

- **A background worker service** running `neuron-worker`, at least one, as the worker role.
- **docling-serve as a private service** with at least 4 vCPUs and 8 GiB [M] I. That is a larger
  plan than the web instances. Render has no GPU, so a GPU parser means a host outside Render.
- **An embedding provider allowed in production:**
  - TEI as a private service (not yet measured; it needs CPU or GPU sized by section 3), or
  - a paid provider under the operator's terms.
  The NVIDIA trial is for development only.
- **The Postgres plan sized by the hot set, not by disk:** RAM at least twice the hot set
  (section 2). Medium needs about 4 GB for it, plus the rest of the database's working set [E].
- **Blob storage:** S3-compatible (`APP_KNOWLEDGE_BLOB_BACKEND=s3`), sized at 20 KiB a page [M].

## 7. ADR

No ADR is needed. Nothing here changes a decision in ADR 0014:

- Postgres with pgvector stays the store.
- The worker stays a separate process with its own role.
- docling-serve stays internal.
- An external vector store stays behind RAG-12.04's trigger.

Read replicas and partitioning by profile would each need a story when their trigger is met. An
ADR is written then, if the story changes a decision.

## 8. Not yet measured

| Gap | Why it matters | When |
| --- | --- | --- |
| 5M chunks | Large is outside the measured range | A host with about 100 GB of disk (S) |
| TEI throughput and memory | The production embedding provider | With a container runtime |
| A GPU parser | The step past 30,000 pages a day | When a deployment needs it |
| Production usage (q, U) | Every [E] in section 2 | From the hosted deployment's telemetry |
| Search stages under concurrency | Which of full text, passages or CPU sets the loaded p95 (S finding 4) | RAG-14.05, if a search stage is over budget |
