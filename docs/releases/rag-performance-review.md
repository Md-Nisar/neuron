# RAG and Knowledge Engine: performance review

Date: 2026-12-24. Code: `d5ec1f0` and the changes described here. Not a release and not a gate.
Everything ran on one 4-vCPU host: a synthetic benchmark, the repo's own evaluation corpus and a
local Docker Compose stack with a live NVIDIA chat model. It is not a production measurement.

## Answer

**Keep the architecture.** The pipeline already follows the practice that matters: structure-aware
chunks, dense and full-text search fused by rank, a reranker behind a circuit breaker, permissions
applied before ranking, and citations the server checks. No rewrite, new datastore or new
framework is justified by the numbers.

Three defects did cost real quality and speed. Each had a small fix, made with this review:

| # | Problem | Before | After |
| --- | --- | --- | --- |
| 1 | Passages reached the model as `\uXXXX` escapes | Live Hindi questions: **0 of 6** answered correctly (4 timed out, 2 wrong) | **6 of 6** |
| 2 | Vectors were stored outside the table row | Exact search, 10,000 chunks: p50 **106 ms**; 10 searches/s with 8 in flight | **57 ms**; 36 searches/s |
| 3 | Full text needed every word when embeddings are down | Live searches in an outage: **1 of 6** found the passage | **6 of 6** |

English answers did not change (4 of 4 correct before and after, the same tokens), and neither did
retrieval quality on the evaluation corpus. A fourth change, made after the review, retries an NVIDIA
outage that Neuron took for a bad request. Four more are worth doing.

## How the pipeline compares

| Stage | Today | Verdict |
| --- | --- | --- |
| Ingestion | Durable queue, idempotent jobs, reconciler, separate database role | Keep. |
| Parsing | docling-serve in its own process, OCR only for scans | Keep. Parsing is 92 to 95% of worker time (RAG-14.03), and OCR was already tuned (RAG-14.06). Not re-run here. |
| Chunking | Follows headings, target 400 tokens, heading path embedded with the text, no overlap | Keep. 1,999 corpus chunks: mean 277 tokens, 65 under 30 tokens. Recall@40 is 1.0, so chunks are not what loses answers. |
| Embeddings | Provider with a locality check, `halfvec`, per-owner query cache | Keep. Outage handling improved here; R3 remains. |
| Index | pgvector: exact scan up to 10,000 chunks, HNSW above (`ef_search` 400) | Keep. Storage fixed here. |
| Hybrid search | Top 80 dense and top 80 full text, reciprocal rank fusion, k = 60 | Keep. The same shape as [Haystack](https://docs.haystack.deepset.ai/v2.0/docs/documentjoiner) and what the [pgvector docs](https://pgxn.org/dist/vector/README.html) suggest. |
| Reranking | Cross-encoder over the top 40, circuit breaker, falls back to the fused order | Keep. Over its latency budget (R2). |
| Context | Framed JSON, 6,000 characters a call, 5 searches a run | Escaping fixed here. Passages cut by the limit are cut silently (R4). |
| Caching | Query embeddings, per process and per owner | Keep. A shared answer cache would have to respect each user's permissions and is not worth it. |
| Generation | Server-minted `cite_id`, validated citations, abstention | Keep. The server checks every citation, so the model cannot invent a source. It does not check that the source supports the claim, as the wrong Hindi answers below show. |

Frameworks differ in defaults, not in design. [RAGFlow](https://ragflow.io/docs/run_retrieval_test)
weights keywords 0.7 and warns that a rerank model slows the response.
[LlamaIndex](https://developers.llamaindex.ai/python/framework/optimizing/basic_strategies/basic_strategies/index.md)
retrieves widely, then reranks. Neuron does the same. Only their documentation was compared; none was run.

## Changes made

### 1. Passages are no longer escaped

`knowledge/tools.py`, `_frame`. Tool results were written with `ensure_ascii`, so each character
outside ASCII became six. That filled the 6,000-character limit and multiplied the tokens. For one
1,200-byte passage, counted by the provider:

| Language | Tokens, escaped | Tokens, as written | Ratio | Passages shown of 5, before |
| --- | ---: | ---: | ---: | ---: |
| English | 286 | 286 | 1.0 | 4 |
| Spanish | 390 | 345 | 1.1 | 4 |
| German | 467 | 344 | 1.4 | 4 |
| French | 617 | 331 | 1.9 | 3 |
| Japanese | 1,807 | 373 | 4.8 | 2 |
| Hindi | 2,013 | 249 | 8.1 | 2 |
| Arabic | 2,501 | 228 | 11.0 | 1 |

"Shown" counts a last passage that was cut short. The Japanese and Arabic text is made up.

The effect in the live stack was larger than the token counts suggest. The model could see one or
two passages, kept searching, and ran into the 120 s limit. Both answers that did arrive gave 700
rupees a kilometre where the document says 11, with a citation and `grounded: true`.

**Trade-off.** Escaping also made hidden characters visible to the model. That protection stays:
controls, zero-width characters, direction marks, variation selectors, tags and private-use
characters are still escaped, and a test checks every such character in Unicode. Look-alikes such as a full-width `＜` now
appear as themselves; the real `<` is still escaped, so a passage cannot close its block.

### 2. Vectors are stored in the row

`persistence/migrations.py`, migration 42. A 1,024-dimension `halfvec` is 2,056 bytes, just over the
size at which Postgres moves a value to a side table, so an exact scan did an index lookup for each
vector. The pgvector docs advise `PLAIN` storage for this. Two copies of the same 40,000-chunk
database, p50 / p95 in ms:

| Set searched | Before | After |
| --- | ---: | ---: |
| 2,000 chunks, exact | 34 / 46 | 22 / 27 |
| 10,000 chunks, exact | 106 / 130 | 57 / 65 |
| 10,000 chunks, hybrid | 111 / 292 | 62 / 242 |
| 10,000 chunks, hybrid, 8 in flight | 774 / 988 (10 a second) | 166 / 682 (36 a second) |
| 20,000 chunks, HNSW | 22 / 40 | 22 / 30 |

The results were the same, the table is 3% smaller, and a second run of "after" agreed.

**Trade-off.** The migration is instant but moves nothing already stored. `OPERATIONS.md`,
"Rewriting stored vectors", has the one command that does. It blocks search while it runs.

### 3. Full text on its own no longer needs every word

`knowledge/retrieval.py`, `_fts` and `_any_word`. Full text returned nothing for 94% of the
evaluation questions, because few passages hold every word of a question. Beside the dense search
that is harmless. When the embedding provider is down it is all there is, and the answer said the
documents had nothing. Full text alone, over 188 questions:

| Text configuration | Recall@5 before | Recall@5 after | MRR before | MRR after |
| --- | ---: | ---: | ---: | ---: |
| `simple` (default) | 0.043 | 0.340 | 0.037 | 0.205 |
| `english` | 0.234 | 0.606 | 0.217 | 0.445 |

**Trade-off.** It only runs without a query vector, because beside the dense search it lowers
recall@5 from 0.957 to 0.766. It is slower: 0.4 s for an ordinary question over 20,000 chunks and
2.2 s at worst (32 very common words, which is the limit; 250 took 12.4 s). A base that is text-only
by policy, searched together with one that is not, still needs every word.

### 4. A provider outage sent as HTTP 400 is retried

`knowledge/providers.py`, `_is_degraded` (owner decision, 2026-12-24). NVIDIA's embedding and rerank
models were down for the whole review and answered `400 … DEGRADED function cannot be invoked`.
Neuron read any 400 as a bad request, so an upload failed for good. It is now
`embedding_provider_unavailable`, and the worker retries it like any outage. Tested against the live
outage: the old build failed the document within 3 s, and the new one kept it queued for a retry. The
provider did not come back during the test, so the recovery itself is covered only by the existing
retry tests.

**Trade-off.** It matches NVIDIA's error text, which can change; if it does, the old behaviour
returns. The worker retries for about 13 minutes, so a longer outage still fails the upload, now
with a code that says a new upload is worth trying. A search does not retry this error: it falls
back to full text at once.

## Recommendations

### High

**R2. Bring the reranker inside its budget (RAG-14.05).** `knowledge/reranking.py`,
`knowledge/retrieval.py`. Its p95 was 3.3 s against an agreed 1.5 s (RAG-14.01), so the story's
condition is met. The tracker says no stage is over budget; that line is out of date. Measure 20
candidates against 40, and a 1.5 s timeout against 6 s. *Benefit:* up to about 1.8 s off a slow
search. *Trade-off:* MRR may fall from 0.977. *Effort:* 1 to 2 days. **Not measured here**, because
the provider was down.

### Medium

**R3. Stop waiting for an embedding provider that is down.** `knowledge/retrieval.py`. Each search
in the live outage waited 3.5 s for the retries before falling back. The reranker has a circuit
breaker for this; query embedding does not. *Benefit:* 3.5 s a search, and an answer makes several.
*Trade-off:* a little more state per process. *Effort:* half a day.

**R4. Say when passages were left out.** `knowledge/tools.py`, `_capped`. With English text, a
search for 5 shows 4.6 on average and a search for 10 shows 5.6. The model is not told, so asking
for 10 gains almost nothing: the right passage is in the top 10 for 97.9% of questions and visible
for 95.2%. Add a count of what was left out, or raise the limit when `limit` is above 5, and measure
it against the 30,000-token budget. *Effort:* 1 day with an eval.

**R5. Look at the cost of "not in your documents".** An answer that finds nothing used 24,000 to
49,000 input tokens in the live runs, against 4,700 for one that finds it, because the model keeps
searching. An earlier prompt rule for this was tried and not shipped, so measure before changing
anything. Only four runs were made, with one small model.

### Low

- **Unescape the other tools too.** `memory/tools.py`, `tools/data_gateway.py` and
  `tools/charts.py` still escape. The gain is the same for users who write in other scripts, and
  the hidden-character rule must move with it.
- **Set a base's language when it is created.** `english` finds far more than `simple` on full text
  alone (table above). It matters only in an outage, so a hint in the dialog is enough.
- **`repeat_table_headers`** in `chunking.py` is tested but ingestion never sets it. Use it or
  remove it.
- **Leave table and data-gateway rules out of the system prompt** when those tools are off. It
  saves tokens on every call but needs an eval.
- **The documented chat model** `nvidia/nemotron-3-ultra-550b-a55b` answered 404 for the account
  used here. Check it before the next release (#850 may be related).

## Measured and rejected

| Idea | Result | Decision |
| --- | --- | --- |
| BM25 instead of Postgres full text | Best of six fusions: recall@5 0.947, against 0.957 today | No. The corpus is small, English and has few part numbers or codes; look again if yours does. |
| Match any word in every search | Recall@5 0.957 → 0.766 | No. Outage only. |
| Smaller chunks, or overlap | Recall@40 is already 1.0 | No. |
| Separate vector database | The trigger set in RAG-12.04 was not met at 1 million chunks | No. |
| Query rewriting, multi-query, new context assembly | Dropped earlier with numbers (RAG-13.03, 13.04, 13.06) | Not reopened. |
| Contextual enrichment (RAG-13.05) | [Anthropic reports 35% fewer failed retrievals](https://www.anthropic.com/engineering/contextual-retrieval), but Neuron already embeds the heading path and recall@5 is 0.957 | Wait until vocabulary misses are measured. |

## Roadmap

1. **Now:** release the four changes. Run the rewrite in `OPERATIONS.md` on any database with more
   than a few thousand chunks.
2. **Next (a few days):** R3, then R2 when the provider is back.
3. **Then (a few days):** R4 and R5 together, with one eval run for both.
4. **Later:** the low items, when someone is in that code anyway.

Stop there. Model turns are 88% of an answer's time (RAG-14.01), so after R2 and R3 the search has
little left to give.

## Live test

The full stack (web, API, worker, Postgres, Keycloak) ran twice on the same database, first with the
old build and then with the new one. The API key came from the environment. Chat model:
`nvidia/nemotron-3.5-lightning-30b-a3b`. Embeddings: `multilingual-e5-small`, run locally because
NVIDIA's were down.

| Check | Before | After |
| --- | --- | --- |
| Sign-in needed, upload, ingest (4 documents), search (8 of 8) | Pass | Pass |
| Another user cannot search a private base or read a thread | Pass | Pass |
| A role grant opens a base, and removing it closes it | Not tested¹ | Pass |
| Search with the embedder stopped | 1 of 6 | 6 of 6 |
| Search once the embedder is back | 8 of 8 | 8 of 8 |
| Migration 42 on a database in use | – | Applied |
| Hindi answers with every fact right | 0 of 6 | 6 of 6 |
| Input tokens for the single-fact Hindi question | 35,093 and 55,068 | 5,130 and 5,136 |
| English answers with every fact right | 4 of 4 | 4 of 4 |
| Says so when the documents do not cover it | 2 of 2 | 2 of 2 |

¹ The first run had no shareable role configured, so the API refused the grant, as it should.

In the browser, on the new code: sign-in with a wrong and a right password, upload to cited answer to
delete, the reader's limits, data export, and a Hindi question answered with its sources. Two of
these failed at first because of the test setup and passed once it was adjusted: one looked for an
element of Neuron's login theme, which was not built here, and one allowed 45 s for an answer when
the free tier needed longer.

Also passed on the new code: `make format lint typecheck security`, the `make test` suites, every
Postgres integration suite, the retrieval eval gate, and the knowledge mutation case that covers the
changed files. The new tests fail on the old code. A security review of the first version found two
faults, both fixed here: hidden characters were no longer escaped, and Hindi words were split at
their vowel signs.

## Limits

- **Small live sample.** Three Hindi questions, twice each, on one document written for this test,
  with one small model. The token counts are solid; the 6 of 6 is a strong sign, not a rate.
- **The measurement scripts are not in the repo**, except `scripts/knowledge_scale_bench.py`.
- **Answer times are not compared.** The free tier's speed varied too much between runs.
- **Not tested:** the reranker and NVIDIA's embeddings (down), PDF and Office parsing (docling was
  not started), Neuron's Keycloak login theme (a stock image was used), and more than 40,000 chunks.
