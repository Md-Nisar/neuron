# Rates: who should do the calculation?

Measured on 2027-01-02, before building anything (#1020). **A fixed formula should. The model should only choose which rate, group and period are
asked for.** This supports the proposal in [ADR 0024](../../decisions/0024-workspace-data-sources.md), decision 18.

Six rates on the invented company of the HR evaluation (120 employees): attrition, absence, regretted loss, training completion, overtime per head
and promotion. 22 questions, each asked twice, for the company, one department, all departments or a part of the year. Expected answers and marks
were written before each run.

| Who calculates | Right | Wrong | No answer |
| --- | --- | --- | --- |
| The model, in one statement with the definition (today) | 20 | 10 | 13 |
| The model counts each part by itself, Neuron divides | 4 | 12 | 28 |
| **A fixed formula; the model only fills in a form** | **44** | 0 | 0 |

One try of the first row failed at the provider and is left out.

- **Counting each part by itself was dropped.** The model split simple counts by department unasked, counted the top part twice, or refused.
- **The form** says which rate, one group, filters and a period. Fixed SQL then computed the rate.

## Questions that a formula cannot answer

Some questions name a rate but ask for more than the formula can do, such as attrition "by exit reason". The danger is an answer that ignores that
part. The mark was at most 1 wrong try in 20.

| Form | Wrong tries | Mark |
| --- | --- | --- |
| First: rate, group, filters, period | 4 of 20 (the script counted 3; one differed by a capital letter) | Missed |
| Second: also lists the words it cannot use, and any such word refuses | 5 of 40 | Missed by itself |
| Second, with each filter value looked up in the data | 1 of 40 | Met |

- The second form was tried on all the earlier questions, 8 new rate questions and 10 new ones it should refuse. All 60 tries at a rate were right.
- **The last row was worked out afterwards, not run.** Four of the five named a value that does not exist, such as a department "Pune office". The
  gateway already refuses a certified metric on such a value; the script did not.
- The one left: "Who was absent most often in 2026?" got the absence rate of the company.
- The script first stopped on a department with no rows, and listed empty departments beside the one asked for. Both were faults of the script. Two
  answers were scored again from the same choices, without asking again.

## Definitions in the chat

12 of the questions of the [definitions record](definitions-record.md) were asked once through the whole product, with the definitions saved through
the API that the web page uses.

| Questions | Right |
| --- | --- |
| Who or what to count | 8 of 8 |
| Rates | 0 of 4 |

- For attrition, the "Headcount" definition (permanent staff only) decided what to divide by: 25% for 23.53%, and 15.38% for 13.33%. A third answer was
  held back by the check on numbers.
- For attrition twice, and for absence, **the assistant never asked the database for the rate**. It asked for the parts and divided them itself. A
  formula helps only if the assistant knows that it exists.
- The company also has documents. When the chat had read one, the question to the database waited for approval, as designed; the script approved it.

## What this does not show

- One model, `nvidia/nemotron-3.5-super-vl-120b-a12b`, one database, and questions by the author.
- The formulas were written by hand in SQL. Whether an owner can build one on a screen is not known.
- The form was tried alone, not through the chat.

Every question, choice and result is in [rates-answers.jsonl](rates-answers.jsonl).
