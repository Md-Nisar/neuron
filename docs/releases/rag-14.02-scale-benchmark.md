# RAG-14.02: retrieval at one million chunks

Date: 2026-12-09. Story #663, epic RAG-E14 (#659). Not a release: this records the benchmark at
1,000,000 chunks and evaluates the RAG-12.04 trigger. **5,000,000 chunks was not run** (owner,
2026-12-09): it needs about 55 GB of tables and a 12 GB index, and this host has 49 GB of disk.
It stays open until a host with about 100 GB of disk and 32 GB of RAM is available.

It extends `qa/retrieval_scale_benchmark.md` (100,000 and 300,000 chunks, 2026-11-18). Synthetic
data, local host: not a production measurement and not a gate.

## How it was measured

- **Host:** 4 vCPUs (Intel Xeon @ 2.10 GHz), 15 GB RAM, no swap, local disk. The benchmark
  client ran on the same host.
- **Database:** PostgreSQL 16.16 with pgvector 0.8.7, the version CI uses, built from the
  `v0.8.7` tag (commit `f37c13f`) without `-march=native`. `shared_buffers=2GB`,
  `work_mem=16MB`, `max_wal_size=8GB`, `max_parallel_maintenance_workers=3`, and
  `maintenance_work_mem=1800MB` for the migrator role, as in the 2026-11-18 run.
- **Code path:** the real `Retriever.search`, as the app role under row-level security, with
  `k=10`, no reranker and default settings (`knowledge_exact_scan_max_chunks=10000`,
  `hnsw.ef_search=100`, `relaxed_order` iterative scan). Query vectors are precomputed.
- **Corpus:** `scripts/knowledge_scale_bench.py`, now committed. 1,010,000 chunks of
  1,024-dimension `halfvec`, 300 words each, in four bases with one owner each:

  | Base | Chunks | Share of table | Path it exercises |
  |---|---|---|---|
  | small | 2,000 | 0.2% | exact scan |
  | edge | 10,000 | 1% | exact scan at the threshold |
  | mid | 20,000 | 2% | HNSW filtered to a small allowed set |
  | big | 978,000 | 97% | HNSW over a large allowed set |

  For the shared case, mid and big are granted `read` to 50 roles, and a reader with one of
  those roles, and no base of its own, searches both (998,000 chunks).
- **Commands:**
  - `load 1000000`, then `load 1010000`, which adds the edge base.
  - `index`, which drops the HNSW index and rebuilds it through `run_setup`, as an upgrade does.
  - `bench`, the 2026-11-18 measurements.
  - `sweep`, new: `ef_search`, searches in flight, the edge base and sizes.
- **Probes:** three follow-up checks used the script's own helpers in a one-off module that is
  not committed. They measured a warm full-text rerun, `relaxed_order` against `strict_order`,
  and `ef_search` 100 against 400 under load, twice each.
- **Raw figures:** `docs/releases/rag-14.02/` (`index-1m.json`, `bench-1m.json`,
  `sweep-1m.json`, `probes-1m.json`).

## Results

### Build, size and memory

| | 100k (2026-11-18) | 300k (2026-11-18) | 1M |
|---|---|---|---|
| HNSW build through `run_setup` | 18 s | 52 s | **550 s** |
| HNSW index | — | — | 2.6 GB |
| Chunks table / full-text index | — | — | 1.9 GB / 0.7 GB |
| Database | 1.1 GB | 3.3 GB | 10.7 GB (about 11 KB per chunk) |
| Disk used by the cluster, with WAL | — | — | about 17 GB |
| Host memory in use, peak during the build | — | — | 5.6 GB of 15 GB |

The HNSW graph (2.6 GB) is larger than `maintenance_work_mem` (1.8 GB). Loading without the
index took 12.5 minutes, about 0.75 ms per chunk.

### One search at a time (`bench`, p50 / p95 ms)

| Base | Dense | Full text | Hybrid | Full text `the` | Exact scan forced | Recall@10 |
|---|---|---|---|---|---|---|
| small (2k, exact) | 33 / 43 | 16 / 54 | 49 / 75 | 18 / 24 | 27 / 29 | 1.00 |
| mid (20k, HNSW) | 114 / 209 | 91 / 203 | 179 / 335 | 92 / 149 | 241 / 285 | 0.998 |
| big (978k, HNSW) | 35 / 78 | 611 / 4,081* | 84 / 298 | 91 / 133 | 8,544 / 9,924 | **0.73** |

\* A cold cache: full text ran first on the big base, after only one warm-up query. Run again
warm, the same queries took 47 / 269 ms, then 32 / 205 ms (`probes-1m.json`). The hybrid column
is warm.

### `ef_search` (`sweep`; HNSW forced; recall@10 against the exact scan)

| `ef_search` | edge recall | mid recall | big recall | big dense p50 / p95 | big hybrid p50 / p95 |
|---|---|---|---|---|---|
| 40 | 0.787 | 0.998 | 0.578 | 39 / 53 | 65 / 352 |
| **100 (default)** | 0.79 | 0.998 | **0.73** | 33 / 43 | 67 / 285 |
| 200 | 0.79 | 0.998 | 0.853 | 37 / 51 | 74 / 274 |
| 400 | 0.795 | 1.00 | **0.95** | 39 / 52 | 73 / 278 |

Under load, on the big base, the two settings measured the same. Two runs each, p95:

| | 8 in flight | 32 in flight |
|---|---|---|
| `ef_search` 100 | 1.44 / 1.25 s | 4.25 / 4.12 s |
| `ef_search` 400 | 1.33 / 1.25 s | 4.13 / 4.37 s |

### Searches in flight (hybrid; each query four times)

| Allowed set | 8 in flight: per s, p50, p95, max | 32 in flight: per s, p50, p95, max |
|---|---|---|
| small (mid, 20k) | 10.2/s, 771 ms, 1.03 s, 1.16 s | 10.5/s, 2.95 s, 3.70 s, 4.18 s |
| large (big, 978k) | 21.8/s, 135 ms, 1.16 s, 2.21 s | 23.5/s, 386 ms, 4.09 s, 6.54 s |
| shared by role (998k) | 9.9/s, 123 ms, **4.70 s**, 12.5 s | 14.3/s, 457 ms, **8.95 s**, 10.8 s |

The 2026-11-18 run, with 8 in flight across its three bases at 300k: 19.7/s, p95 0.94 s. At 1M,
`bench`'s mixed run gave 17.2/s, p95 1.37 s.

### The exact-scan threshold (10,000)

- **The edge base on its default exact path:** dense 126 / 176 ms, hybrid 190 / 285 ms.
- **The same base forced onto HNSW:** recall@10 stays at 0.79 at every `ef_search` from 40 to
  1,000, and with `hnsw.max_scan_tuples` raised from 20,000 to 1,000,000.
  - The misses are real, not ties. In one query, a chunk at cosine distance 0.516 was missed
    while one at 0.530 was returned.
  - `strict_order` did worse: 0.568 on the edge base and 0.775 on mid.
- **Forcing the exact scan one size up:** on the 20,000-chunk mid base it costs 241 / 285 ms,
  and HNSW already gives 0.998 there.

## Findings

1. **HNSW recall on the large base falls with size at the default `ef_search`:** 0.975 at 78k,
   0.94 at 278k and 0.73 at 978k. At 400 it is 0.95, with no measurable cost in latency, alone
   or under load. Raising the default to 400 is the recommended change (see "Decisions").
2. **Filtered HNSW over about 1% of the table tops out at 0.79 recall**, whatever `ef_search` is.
   It is 0.998 at 2%. The 10,000-chunk exact threshold keeps such sets on the exact path
   (p95 176 ms dense), so it still fits and should not be lowered. Raising it to 20,000 would
   cost about 110 ms more p95 for no recall gain, since HNSW gives 0.998 at 2%.
   - Because the drop depends on share of the table, not size, a threshold expressed as a share
     may fit better as the table grows. That is a follow-up only; two points do not justify it.
3. **Dense search itself stays fast at 1M:** p95 43–78 ms on the big base.
4. **Concurrency is where p95 is missed**, on this 4-vCPU host with the client alongside:
   - At 32 in flight, every allowed set is over the 2,000 ms search budget (3.7–9.0 s p95).
   - At 8 in flight, the reader of the 50-role shared bases is over it too (p95 4.7 s,
     max 12.5 s). The single-base sets are under it (1.03–1.16 s).
   - Throughput levels off at about 10 to 24 searches a second.
   - The stages were not split under load. The evidence that the time is not in the vector
     index: dense alone is 35–78 ms, and `ef_search` 400 does not move the loaded p95. That
     leaves full text, passages and CPU contention, which RAG-14.04 should size.
5. **A cold cache is costly at this size.** Full text on the big base had a p95 of 4.1 s
   before its pages were in memory, and 0.2–0.27 s after. The database (10.7 GB) is near the
   host's RAM.

## The RAG-12.04 trigger

RAG-12.04, an external vector store, is adopted only if Postgres misses the p95 or recall
targets. The p95 targets are RAG-14.01's budget, agreed 2026-11-30: Postgres stages 150 ms and
search 2,000 ms.

- **Recall at 1M:** met with `ef_search` 400 on the large set (0.95). On a 1% filtered set it is
  met by the exact path. Missed only with the current default of 100 (0.73), which a setting fixes.
- **Dense-stage p95 at 1M:** 43–78 ms on the large set, inside the 150 ms stage budget.
  - The filtered mid set measured 209 ms dense in one `bench` run and 95–130 ms across the sweep.
- **Search p95 under concurrency:** missed, but not in the vector stage (finding 4). A separate
  vector store would not remove it.

**Evaluated: the trigger is not met at 1M; RAG-12.04 stays deferred.** Re-evaluate at 5M, and on
a hosted deployment with real embeddings.

## Decisions

- **`ef_search` default:** for the owner. The recommendation is 400 (recall 0.73 to 0.95 at 1M
  on a large set, no measured p95 cost).
  - The existing retrieval eval is the check, but its corpora are under the exact-scan
    threshold, so it never reaches HNSW. It shows only that nothing else changes.
- **5M chunks:** deferred (owner, 2026-12-09). It needs about 100 GB of disk and about 32 GB of
  RAM, for a graph of about 12 GB to build in memory.

## Limits

- The data is synthetic: vectors clustered around 2,000 topics, and Zipf-distributed text.
  Recall on real embeddings will differ; measure it again on a real corpus before reading too
  much into the exact numbers.
- One 4-vCPU host, with the client on the same machine and a local disk. Under load, the client
  and Postgres share the CPUs.
- Each latency cell is 40 queries, or 160 searches under load, so p95 is the 38th or 152nd value
  and moves between runs. For example, mid's dense p95 was 209 ms in `bench` and 95–130 ms in
  the sweep.
