# EVAL-01: licences of candidate document benchmarks

Checked on 2026-12-14 for EVAL-01 (#813). This is not a legal opinion. The rule follows RAG-13.01
(`scripts/build_hard_eval.py`): a source qualifies only if its licence allows redistribution with
attribution, because its documents are committed as test fixtures in this Apache-2.0 repository.

| Dataset | Licence, as stated | Where | Verdict |
|---|---|---|---|
| RAGBench (Galileo, 2024) | `cc-by-4.0` (card front matter); the card gives no licences for its 12 component datasets | huggingface.co/datasets/galileo-ai/ragbench | Only through components whose own licence is confirmed |
| CUAD (Atticus Project), RAGBench `cuad` | CC BY 4.0 (project site); no licence file in the GitHub repository | atticusprojectai.org/cuad | **Qualifies**: legal contracts, long documents |
| TAT-QA (NExT++), RAGBench `tatqa` | "The TAT-QA dataset is under the license of Creative Commons (CC BY) Attribution 4.0 International" (README); the repository's code is MIT | github.com/NExTplusplus/tat-qa | **Qualifies**: financial reports with tables and text |
| FinQA, RAGBench `finqa` | "MIT license" for the repository only; the README states no dataset licence | github.com/czyssrs/FinQA | Unclear: excluded until confirmed |
| TechQA (IBM), RAGBench `techqa` | not found; github.com/IBM/techqa returns 404 | — | Excluded |
| eManual, RAGBench `emanual` | not found | — | Excluded |
| MultiHop-RAG (2024) | "MultiHop-RAG is licensed under ODC-BY" (README); `odc-by` (card) | github.com/yixuantt/MultiHop-RAG | Dataset qualifies; the 609 news articles' own copyright is not addressed, so excluded as committed fixtures |
| CRAG (Meta, KDD Cup 2024) | "Creative Commons Attribution-NonCommercial 4.0 International License (CC BY-NC 4.0)" (README) | github.com/facebookresearch/CRAG | Excluded: non-commercial |
| FinanceBench (Patronus AI) | `cc-by-nc-4.0` (card); none in the GitHub repository; full set gated | huggingface.co/datasets/PatronusAI/financebench | Excluded: non-commercial |

**Proposed selection for EVAL-01:** CUAD and TAT-QA. Both are business documents (contracts;
financial reports with tables), which the Wikipedia-style sets in use (RAG-13.01) do not cover.
Take them from their original releases, which hold whole documents, rather than from RAGBench's
four-passage contexts. Fixtures carry each document's licence and source, as RAG-13.01's do.
