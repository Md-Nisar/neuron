# Needless approvals in a workspace with documents and a database (#1020)

Measured on 2027-01-01 with `nvidia/nemotron-3.5-super-vl-120b-a12b`: the real graph, data tools and
approval step for a company member, with made-up HR documents and gateway replies. Every approval was
given. Five tries of each question.

| Questions | Asked for approval, before | After | Queried the data, before | After |
| --- | --- | --- | --- | --- |
| The documents answer it (5 questions) | 24 of 25 | 1 of 25 | 24 of 25 | 1 of 25 |
| The data answers it, and a search finds a passage (3) | 15 of 15 | 15 of 15 | 15 of 15 | 15 of 15 |
| It needs both (8) | 40 of 40 | 40 of 40 | 40 of 40 | 40 of 40 |
| The data answers it, and a search finds nothing (3) | 15 of 15 | 1 of 15 | 15 of 15 | 15 of 15 |

- A first version kept any answer that did not say the documents lacked it. Three of 55 questions that need
  the data then got no figure: two had only an offer to look or a tool's text as their answer, and one was a
  fault of the made-up gateway. So an answer must now cite a passage this run found, or the run
  must have listed the knowledge bases, and it must not be a refusal.
- In the one document question that still waited ("What can you help me with?"), the model chose to query
  by itself.

**Not proven.** One model and 19 questions, on a small made-up set of documents, where a search finds less
by chance than in real use. An answer that cites a rule and wrongly leaves out the figure would now stand;
it did not happen in 40 tries.
