# RAG-14.06: ingestion scaling, OCR only where a PDF needs it

Date: 2026-12-09. Story #750, epic RAG-E14 (#659). Not a release: this records the change made to
the stage RAG-14.03 named as the limit (parsing), and the same run before and after. Local host,
public documents: not a production measurement and not a gate.

**Answer.** The worker now parses a PDF **without OCR first** and parses it again with OCR only when
over a tenth of its pages come back without text (a scan). On RAG-14.03's run, ingestion went from
**20.0 to 29.8 pages a minute** and parse time fell by 37%, with no job lost or duplicated. The
price is text inside raster figures (diagram labels): 1.2% of the words, never body text. A scan
keeps all its text and takes about 16% longer. `APP_KNOWLEDGE_PARSER_OCR=always` keeps the old
behaviour.

## What limits parsing

RAG-14.03 found parsing at 92 to 95% of the worker's time. Of the levers the story lists, the
capacity model (RAG-14.04) already covers worker and parser pairs and upload slots: they add
hosts, not speed per host. Embedding is 5 to 8%, so batching it changes little. That left
docling-serve's own options. The worker asked for OCR and the `accurate` table model on every
file, so both were measured on four corpus PDFs (196 pages), one parse at a time, on the
RAG-14.03 host and parser. Figures: `docs/releases/rag-14.06/parse-options.json`.

| Options | Parse s/page | Pages a minute | Words kept |
| --- | ---: | ---: | ---: |
| OCR, `accurate` tables (before) | 2.93 | 20.5 | 100% |
| OCR, `fast` tables | 2.87 | 20.9 | 99.88% |
| **No OCR, `accurate` tables** | **1.55** | **38.8** | **98.83%** |
| No OCR, `fast` tables | 1.45 | 41.5 | 98.64% |

- **OCR is about half the parse time** of a born-digital PDF, which already carries its text.
  Without it, docling still reads every text block and table; what goes is the text drawn inside
  raster figures, such as the labels of the AI RMF lifecycle diagram and the CSF function wheel.
- **The table model is not a lever.** `fast` was 2% quicker overall but slower on the most
  table-heavy file (SP 800-218, 3.50 against 2.95 s a page), and lost table text. It stays
  `accurate`.
- **A scan needs OCR.** A 12-page image-only copy of CSWP 29 gave no text on 11 pages without it.
  Across all nine corpus PDFs (495 pages) without OCR, one page had no text (a figure-only page
  of SP 800-190). Hence the rule: more than one page in ten without text means OCR.

## The change

`knowledge/docling_serve.py` sends a PDF with `do_ocr=false`. If the reply has no text, or more
than a tenth of its pages have none, the same file is sent again with `do_ocr=true`. One deadline
(`APP_KNOWLEDGE_PARSER_TIMEOUT_SECONDS`) covers both passes. DOCX, XLSX and PPTX are converted as
before. `APP_KNOWLEDGE_PARSER_OCR` is `if_needed` (the default) or `always`.

## Before and after

The RAG-14.03 run repeated with the change: the same eleven files (nine NIST PDFs, two DOCX), all
uploaded at once into a new base, `APP_WORKER_CONCURRENCY=2`, the same host, parser and embedding
provider. Figures: `docs/releases/rag-14.06/run-ocr-if-needed.json`, against
`docs/releases/rag-14.03/run-concurrency-2.json`.

| Run | Ready | Ready pages | Wall | Pages a minute | Parse total | Parse s/page | Queue wait p50 / max |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| RAG-14.03, OCR always | 9 of 11 | 383 | 1,149 s | 20.0 | 1,691 s | 4.41 | 304 s / 797 s |
| **OCR if needed** | 9 of 11 | 383 | **770 s** | **29.8** | **1,070 s** | **2.79** | **181 s / 532 s** |

- Counting the 112 pages of the two PDFs refused at embedding (below), the parser did 38.6 pages a
  minute against 25.8.
- Parsing is still the limiting stage, at 92% of the worker's time. Embedding is 8%.
- No PDF in the corpus was parsed twice: none has over a tenth of its pages without text.
- **No job was lost or duplicated** (the RAG-02.01 guarantees): each of the 11 documents has one
  `ingest_document` job, none retried, and every ready document's chunks have distinct ordinals
  and one embedding each. Chunk counts match RAG-14.03's within 1% (1,152 against 1,164), the
  difference being figure text.
- The same two NIST papers (AI 100-1, AI 600-1) failed with `embedding_provider_rejected`, NVIDIA's
  trial content screening, as in RAG-14.03. That is the provider, not the parser.

**A scan through the real client.** The 12-page image-only PDF through `DoclingServeParser`:
`if_needed` gave 12 of 12 pages with text (23,382 characters) in 206 s, `always` the same text in
178 s. A scan pays for the extra pass without OCR, about 16%. The labelled corpus's own scan,
`tests/fixtures/knowledge/greenhouse-log-scanned.pdf`, also got both pages' text (625 characters,
the same as `always`).

**The labelled cases' evidence.** Every case in `tests/fixtures/knowledge_cases.json` with an
evidence quote from the nine NIST PDFs (83) was looked for on its expected pages after parsing with
the new client. 80 were found. The other three (`answerable-180`, `-181`, `-183`) are missing with
`always` too, so the change loses none of them.

## What this changes for capacity

- One 4-vCPU parser ingests about **39 born-digital PDF pages a minute** (RAG-14.04 used 22). A
  20,000-page first upload of such files takes about 8.5 hours on one parser instead of 15.
- Scans are much slower: full-page OCR took about 15 s a page here, against 2.9 s for OCR of a
  born-digital PDF. A corpus of scans should be estimated at about 4 pages a minute per parser.
- With a faster parser, embedding's share grows (8% here). It becomes the limit only with several
  parsers per worker, as RAG-14.04 says.

## Limits of this measurement

- A PDF with a few scanned pages (under one in ten) keeps those pages' text only with
  `APP_KNOWLEDGE_PARSER_OCR=always`. A deployment holding such files should set it.
- "Words kept" and the evidence check compare text, not answers: no retrieval or answer eval was
  re-run.
- One host, one corpus of government reports, CPU only. A GPU parser changes the ratios.
