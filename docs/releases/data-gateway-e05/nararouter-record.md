# Free NaraRouter models compared with Nemotron

Measured on 2026-12-31. **Neither GLM 5.3 Flash nor Mistral Medium passed the mark set before the run.** No default model changes.

| 654 questions, value lists on | Nemotron | GLM 5.3 Flash | Mistral Medium | Mark |
| --- | --- | --- | --- | --- |
| Correct, of 404 | 384 (95.0%) | **397 (98.3%)** | 334 (82.7%) | at least 5 points higher |
| Wrong, of 654 | **18** (2.8%) | 25 (3.8%) | 41 (6.3%) | at most 2 more, and 5% or less |
| Correct refusals, of 250 | **241** | 231 | 238 | at most 3 fewer |

GLM met none of the three lines. Mistral met only the last.

The mark was written before the first scored run and not changed. **Its first line could not be met:** Nemotron's score was not known then, and
404 of 404 would be only 4.95 points higher. GLM also misses the other two lines and Mistral the second, so
neither result depends on it.

Each cell is correct, wrong and correct refusals:

| Set | Can be answered | To refuse | GLM 5.3 Flash | Mistral Medium |
| --- | --- | --- | --- | --- |
| `values`, the 162 newest | 102 | 60 | 100, 1, 60 | 76, 8, 60 |
| `fresh` | 60 | 40 | 59, 7, 34 | 51, 6, 38 |
| `new` | 80 | 30 | 77, 3, 30 | 70, 6, 30 |
| `third` | 49 | 40 | 49, 8, 32 | 41, 6, 39 |
| `fourth` | 54 | 40 | 54, 5, 35 | 53, 8, 32 |
| `fifth` | 59 | 40 | 58, 1, 40 | 43, 7, 39 |

## GLM and Nemotron

- **Only GLM was right: 16.** Nemotron refused 11 of them. Eight of those 11 need a stored value with an apostrophe.
- **Only Nemotron was right: 13.** GLM answered 11 of them where it should have refused.
- **19 of GLM's 25 wrong answers should have been refused.** Eleven name the wrong kind of thing ("the state of Mortgage"), six name a
  company that is not an exact match ("Apple", counted as Apple Financing LLC), and two drop or stretch a detail.
- Thirteen of the 25 were wrong for both models.

## Mistral and Nemotron

- **Only Mistral was right: 15. Only Nemotron was right: 68.**
- 29 of Mistral's 41 wrong answers were to questions the data can answer. It often counted a wider product, or added a condition the question
  does not ask for. The other 12 should have been refused; most name a company that is not an exact match.
- It did not answer 41 questions that have an answer. Many of those queries use a column that does not exist, `complaints.sub_issue_id`.

## How it was measured

- The questions are those of DG-05.16, DG-05.18, DG-05.21, DG-05.22 and DG-05.25. Nemotron's results are the recorded ones
  (`dg-05.25-record.md`).
- The gateway code was commit `d3a3792`, with the same settings and the same ten value lists.
- `glm-5.3-flash-free` answered through NaraRouter's free account, once per question. Two calls timed out and were made again. A typical call
  took 6 seconds, the slowest 232 with any retries. No reply was cut off.
- `mistral-medium-free` answered the same way, after GLM. A typical call took 5 seconds, the slowest 22. Two replies could not be used.
- Only questions about the Acme sample database, with its value lists, were sent.
- `gpt-6-luna-free` was not measured: the router refuses it without a top-up.
- Every question and all three results are in [nararouter-answers.jsonl](nararouter-answers.jsonl).

## What this does not show

- **Which models answered.** NaraRouter may reroute or replace a model and does not name its providers.
- One database and one run. Small differences may be chance.
- The settings were built around Nemotron's mistakes, which favors Nemotron.
