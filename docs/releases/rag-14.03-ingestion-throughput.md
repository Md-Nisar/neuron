# RAG-14.03: ingestion throughput with the real parser and embeddings

Date: 2026-12-09. Story #664, epic RAG-E14 (#659). Not a release: this records how fast the
worker ingests PDF and DOCX files with docling-serve and a hosted embedding provider, and which
stage limits it. Local host, public documents: not a production measurement and not a gate.

**Answer.** About **21 to 26 pages a minute** on 4 vCPUs. **Parsing is the limiting stage**: 92 to
95% of the worker's time. Embedding is 5 to 8%, and chunking and writing are under 1%. A
20,000-page first upload takes about 13 to 16 hours on one such host.

## How it was measured

- **Host:** 4 vCPUs (Intel Xeon @ 2.10 GHz), 15 GB RAM, no swap. Everything ran on it: Postgres
  16.16 with pgvector 0.8.7, docling-serve and the worker.
- **Parser:** docling-serve 1.38.2, the version in the image the reference stack pins. There was
  no container runtime, so it was installed from PyPI with CPU-only torch 2.15.0 (docling-jobkit
  3.10.0, docling-core 2.110.0) and its model weights from `docling-tools models download`. It
  ran with the reference stack's settings (`DOCLING_SERVE_MAX_SYNC_WAIT=900`, no UI, no remote
  services, no external plugins) and with `HF_HUB_OFFLINE=1`.
- **Embeddings:** NVIDIA's API catalog (`nvidia/nemotron-3.5-embed-1b`, 1,024 dimensions) on the
  free trial tier, with Neuron's defaults: batch size 1, 30 s timeout, 3 retries.
- **Code path:** `scripts/knowledge_ingest_bench.py`, committed with this record. It uploads every
  file through `KnowledgeBases.upload`, as the API does, then runs the real `neuron-worker`
  (`worker.run`) in the same process until every document is `ready` or `failed`. Time per stage
  comes from the worker's stage spans, `neuron.knowledge.ingest.<stage>`. This story adds a
  `chunk` span: chunking used to be timed inside `parse`. Queue wait runs from a document's upload
  to the start of its ingestion span. Pages a minute counts ready documents' pages over the time
  from the first upload to the last document finishing.
- **Corpus:** the nine NIST PDFs of the labelled corpus (`tests/fixtures/knowledge_cases.json`;
  495 pages; downloaded and checked against their SHA-256), `larkspur-handbook.docx` and
  `assets/demo/lumora-employee-handbook-2027.docx`. Every file was uploaded at once into one base.
  `APP_KNOWLEDGE_MAX_INGESTING_PER_USER` was set to 20, so the per-user cap did not refuse any.
  RAG-09.06 measured that cap separately.

## Results

Figures in `docs/releases/rag-14.03/run-concurrency-2.json` and `run-concurrency-1.json`.

| Run | Documents | Ready pages | Wall | Pages a minute | Parse s/page | Embed s/chunk | Queue wait p50 / max |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `APP_WORKER_CONCURRENCY=2` (default), all 11 files | 9 of 11 ready | 383 | 1,149 s | 20.0 (25.8 counting the 112 pages of the two refused PDFs, which were parsed too) | 4.41 | 0.077 | 304 s / 797 s |
| `APP_WORKER_CONCURRENCY=1`, the 7 PDFs that were ready | 7 of 7 | 383 | 1,067 s | 21.5 | 2.56 | 0.075 | 339 s / 881 s |

Time per stage, summed over ready documents (seconds and share of the worker's busy time):

| Stage | Concurrency 2 | Concurrency 1 |
| --- | ---: | ---: |
| policy | 0.0 | 0.0 |
| fetch (blob store) | 0.0 | 0.0 |
| **parse** (docling-serve) | **1,690.8 (94.9%)** | **979.5 (91.9%)** |
| chunk | 0.0 | 0.0 |
| embed (NVIDIA) | 89.3 (5.0%) | 85.4 (8.0%) |
| write (Postgres) | 2.4 (0.1%) | 1.2 (0.1%) |

The two DOCX files took 4.9 and 5.5 s each, 4.0 s of it parsing.

## Findings

- **Parse limits ingestion.** At one parse at a time, a page takes 2.6 s and docling-serve uses
  all 4 vCPUs. That is slower than the spike's 1.65 s per page (RAG-00.02, the container image on
  another host), so the per-page figure depends on the host. Two at a time slows each page to 4.4 s
  because the parses share the CPUs. The worker still gets through about 20% more pages a minute:
  25.8 against 21.5. That is not a reason to raise the concurrency on a 4-vCPU parser host, so the
  default `APP_WORKER_CONCURRENCY=2` stays.
- **Embedding becomes the limit only with a much faster parser.** At 0.075 s per chunk and about
  3 chunks per page, one request at a time embeds about 260 pages a minute, ten times what the
  parser gives. With a GPU parser, a batch size above 1 or several workers, embedding is the next
  limit to watch.
- **The queue backs up in front of the parser.** With 11 files uploaded at once, the last one
  waited 13 to 15 minutes for a worker. That is under the 30-minute `NeuronKnowledgeQueueStuck`
  alert. A larger first upload goes over it: about 24 pages wait per minute of parser time, so
  roughly 700 pages ahead of a document are 30 minutes. OPERATIONS.md already says a burst that
  clears within the hour is not that alert's concern. The per-user cap (5 in flight by default,
  RAG-09.06) keeps one user from filling the queue.
- **The free tier's content screening refused two NIST papers.** `nist-ai-100-1` and
  `nist-ai-600-1` failed with `embedding_provider_rejected`. Embedding each chunk of AI 100-1 on
  its own, the endpoint answered `422 input rejected by content safety screening` to chunk 23. That
  chunk is section 1.2.1, "Risk Measurement", ordinary text. A 4xx is not retried, so the whole
  document fails after it has been parsed. This comes from the hosted trial endpoint, not from
  Neuron's parsing or chunking. A self-hosted provider such as TEI, the production default (spike
  §5), has no such screen. The failure is recorded and not changed here: the code is correct to
  fail closed on a refusal it cannot fix by retrying.
- **No rate limit was met.** At batch size 1 the worker sent up to about 13 requests a second
  (241 chunks in 17.9 s), and no document failed or slowed on a rate limit in more than 2,300
  requests over the two runs: embedding stayed at 0.075 s a chunk throughout. The trial publishes
  no per-minute limit.
- **docling-serve's memory peaked at 7.6 GB** at one parse at a time and 7.2 GB at two, sampled
  every 10 s. That is above the spike's 4.7 GiB and its 6 GiB recommendation for this newer
  docling. The reference stack sets no memory limit, so nothing failed. A deployment that limits
  the parser's memory should allow at least 8 GiB.

## Provider and its limits

| Provider | Model | Limits met in this run | Terms |
| --- | --- | --- | --- |
| NVIDIA API catalog, trial | `nvidia/nemotron-3.5-embed-1b`, 1,024 dimensions | No rate limit met at about 13 requests/s; content screening refused one chunk in each of 2 papers (run 1) | Development only, not production (spike §5) |
| docling-serve 1.38.2 on CPU | Its bundled layout, table and OCR models | 2.6 s/page with 4 vCPUs; 7.6 GB peak | Runs in the deployment's own network |

## For the capacity model (RAG-14.04)

- **Ingestion rate per parser:** about 22 pages a minute per 4 vCPUs. Plan on 1,300 pages an hour
  per such parser.
- **First upload:** pages ÷ (22 × parsers) minutes. 20,000 pages on one parser is about 15 hours.
- **Next limit:** embedding, at about 260 pages a minute per request stream.

## Limits of this record

- One host and one run per setting. The two runs are not on identical sets of documents: the
  first also parsed the two refused PDFs and the DOCX files.
- docling-serve was installed from PyPI, not run from the pinned image. The docling-serve version
  is the same, but the libraries it pulled may differ from the image's.
- The free tier is shared, so its latency may vary from day to day. A self-hosted TEI was not
  measured: there was no container runtime.
- Only the default chunk size (400 tokens) was measured.

## How to repeat

```bash
# docling-serve: the pinned image, or as here:
uv venv -p 3.12 docling-venv
VIRTUAL_ENV=docling-venv uv pip install "docling-serve==1.38.2" \
  --extra-index-url https://download.pytorch.org/whl/cpu --index-strategy unsafe-best-match
docling-venv/bin/docling-tools models download -o models
HF_HUB_OFFLINE=1 DOCLING_SERVE_ARTIFACTS_PATH=models DOCLING_SERVE_MAX_SYNC_WAIT=900 \
  docling-venv/bin/docling-serve run --host 127.0.0.1 --port 5001
# then the environment in the script's docstring, and:
uv run python -m scripts.knowledge_ingest_bench setup
uv run python -m scripts.knowledge_ingest_bench run CORPUS_DIR > figures.json
```
