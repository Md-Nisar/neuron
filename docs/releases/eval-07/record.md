# EVAL-07: the Data Gateway on four databases it had never seen

Date: 2026-12-24. **Pass mark missed.** On the 82 audited questions the prepared sources gave 57
correct answers (70%, mark 80%) and 9 wrong ones (11%, mark 5%). Preparation gained 16 questions and
lost 7 (p = 0.09), so it is not shown to be worth it overall either.

**Question:** connected to a database it was not built with, how often is the gateway right, and
how much does a data owner's preparation add?

## What was run

- **Set:** `tests/fixtures/data_gateway/eval07/README.md`: 116 BIRD training questions on four
  databases no earlier set used, 60 other questions for writing the preparation, and the rules.
- **Order:** the set and the preparation were committed first (`6a06d18`), then the audit of the
  answer keys (`e436e19`), then the test was run. No model answered a test question before that.
- **Model:** `nvidia/nemotron-3.5-super-vl-120b-a12b` on NVIDIA's free tier, reasoning off, 45 s
  limit. `nemotron-3-ultra-550b-a55b`, which EVAL-06 used, answered 404 "Not found for account".
- **Runs:** two, the same in every way. The first is the result; the second shows the noise. Every
  model call succeeded.
- **Reports:** `results.json` holds the counts, `units.jsonl` each reply without its rows.

## Results

First run, 82 audited questions (second run in brackets):

| | Bare | Prepared | Bare, with BIRD's hint |
|---|---|---|---|
| Correct | 48 (48) | 57 (55) | 66 (62) |
| Wrong | 3 (5) | 9 (8) | 10 (13) |
| Refused, asked back or failed | 31 (29) | 16 (19) | 6 (7) |

All 116 questions, wrong keys included: 54, 63 and 83 correct; 17, 29 and 18 wrong.

| Database | Questions | Bare correct | Prepared correct | Prepared wrong |
|---|---|---|---|---|
| `retails` | 25 | 23 | 24 | 0 |
| `chicago_crime` | 19 | 5 | 14 | 1 |
| `works_cycles` | 20 | 9 | 10 | 5 |
| `public_review_platform` | 18 | 11 | 9 | 3 |

| Rule, set before the run | Result | Met |
|---|---|---|
| Prepared: at least 80% correct | 70% (95% interval 59 to 78%) | No |
| Prepared: at most 5% wrong | 11% (6 to 20%) | No |
| Preparation gains more than it loses, p < 0.05 | 16 gained, 7 lost, p = 0.09 (second run 14 and 7, p = 0.19) | No |

## Reading it

- **Preparation paid off on one database.** `chicago_crime` went from 5 to 14 and lost none: its
  classification codes, text dates and capitals cannot be guessed from the schema. `retails` was
  already clear. On the other two it gained 6 and lost 7.
- **It also makes the engine bolder.** Refusals halved, and wrong answers went from 3 to 9.
- **Refusal is the engine's largest fault.** Of the 25 prepared misses, 11 are `not_in_data`,
  though the data holds every answer. Asked again outside the gateway, the model itself refused
  9 of those 11, so it is not a gateway check. A twelfth refusal, of a person's credit card
  number (c009), is arguably right.
- **Practice misled.** The prepared sources scored 43 of 60 on the practice questions, with 22 for
  bare, after one round of changes made from those questions. The gain was mostly not there on new
  ones. Preparation has to be judged on questions its author has not seen.
- **Some wrong answers can be argued.** Three of the nine (c007, c016, c100) follow another
  definition than the key's. Counting them as correct gives 60 of 82, still under the mark.

## Limits

- One model, a smaller one than earlier sets used. A stronger one may do better: not tested.
- The same author wrote the preparation, the audit and this record. The commits show the order;
  they do not make the audit independent.
- BIRD is public, so the model may have seen it. Not comparable with BIRD's leaderboard.
- The four databases are not a customer's. This does not replace a trial with a real owner.

## What follows

Nothing in the product changes. In order of likely worth, each needing its own test on new
questions: a stronger engine model; one retry when the validator rejects a statement (a
misspelled column) or the reply is not valid JSON; fewer false `not_in_data` refusals.
