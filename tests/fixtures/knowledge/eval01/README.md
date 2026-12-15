# EVAL-01: document answering on public benchmarks (#813)

Questions over business documents, which the hard set (`../hard/`, Wikipedia-style) does not
have: excerpts of annual reports with a table, and whole commercial contracts. They are
**selected from published benchmarks**, whose licences are recorded in
`docs/research/rag/eval-01-benchmark-licences.md`. Each document carries its source and licence.

`scripts/build_eval01.py` makes both files from the benchmarks' own releases, cloned at a pinned
commit and checked by SHA-256, with a fixed seed. `tests/unit/test_knowledge_eval01_cases.py`
checks them in `make test` and pins them by SHA-256: the set is frozen before any run.

| File | Holds |
| --- | --- |
| `cases.json` | The 60 cases, each with its benchmark id |
| `documents.json.gz` | The 60 documents, one per case, as Markdown text |

**Each case is asked against a knowledge base holding only its own document** (owner,
2026-12-15). Both benchmarks ask about "the table" or "this contract", as if the reader has the
document open.

| Source | Cases | What is asked |
| --- | --- | --- |
| TAT-QA dev (NExT++, ACL 2021), CC BY 4.0 | 36: 12 arithmetic, 9 span, 9 multi-span, 6 count, each from its own report | The benchmark's own question; the document is the table, as Markdown, then its paragraphs |
| CUAD v1 test (The Atticus Project, NeurIPS 2021), CC BY 4.0 | 24, each its own contract of at most 100,000 characters | A question written here per clause: 3 contracts each for governing law, agreement date, expiration date, renewal term, notice to stop renewal and parties (`clause`), and 1 each where non-compete, exclusivity, most favored nation, liquidated damages, insurance or audit rights is absent (`absent`) |

`answer` holds the benchmark's answer: TAT-QA's answer with its `scale` and `derivation`, and
CUAD's annotated spans (empty for `absent`). Public benchmarks may be in a model's training
data, so scores are indicative and used to compare versions.
