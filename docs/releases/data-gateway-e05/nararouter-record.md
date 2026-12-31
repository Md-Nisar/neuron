# Free NaraRouter models compared with Nemotron

Measured on 2026-12-31. **GLM 5.3 Flash did not pass the mark set before the run.** No default model changes. Mistral Medium is still being
asked; its result will be added here.

| 654 questions, value lists on | Nemotron | GLM 5.3 Flash | Mark | Met |
| --- | --- | --- | --- | --- |
| Correct, of 404 | 384 (95.0%) | **397 (98.3%)** | at least 5 points higher | No, 3.2 |
| Wrong, of 654 | **18** (2.8%) | 25 (3.8%) | at most 2 more, and 5% or less | No, 7 more |
| Correct refusals, of 250 | **241** | 231 | at most 3 fewer | No, 10 fewer |

The mark was written before the first scored run and not changed. **Its first line could not be met:** Nemotron's score was not known then, and
404 of 404 would be only 4.95 points higher. GLM also misses the other two lines, so the result does not depend on it.

| Set | Correct | Wrong | Correct refusals |
| --- | --- | --- | --- |
| `values`, the 162 newest | 100 of 102 | 1 | 60 of 60 |
| `fresh` | 59 of 60 | 7 | 34 of 40 |
| `new` | 77 of 80 | 3 | 30 of 30 |
| `third` | 49 of 49 | 8 | 32 of 40 |
| `fourth` | 54 of 54 | 5 | 35 of 40 |
| `fifth` | 58 of 59 | 1 | 40 of 40 |

## Where the two differ

- **Only GLM was right: 16.** Nemotron refused 11 of them. Eight of those 11 need a stored value with an apostrophe.
- **Only Nemotron was right: 13.** GLM answered 11 of them where it should have refused.
- **19 of GLM's 25 wrong answers should have been refused.** Eleven name the wrong kind of thing ("the state of Mortgage"), six name a
  company that is not an exact match ("Apple", counted as Apple Financing LLC), and two drop or stretch a detail.
- Thirteen of the 25 were wrong for both models.

## How it was measured

- The questions are those of DG-05.16, DG-05.18, DG-05.21, DG-05.22 and DG-05.25. Nemotron's results are the recorded ones
  (`dg-05.25-record.md`).
- The gateway code was commit `d3a3792`, with the same settings and the same ten value lists.
- `glm-5.3-flash-free` answered through NaraRouter's free account, once per question. Two calls timed out and were made again. A typical call
  took 6 seconds, the slowest 232 with any retries. No reply was cut off.
- Only questions about the Acme sample database, with its value lists, were sent.
- `gpt-6-luna-free` was not measured: the router refuses it without a top-up.
- Every question and both results are in [nararouter-answers.jsonl](nararouter-answers.jsonl).

## What this does not show

- **Which model answered.** NaraRouter may reroute or replace a model and does not name its providers.
- One database and one run. Small differences may be chance.
- The settings were built around Nemotron's mistakes, which favors Nemotron.
