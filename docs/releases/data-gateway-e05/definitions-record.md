# A workspace's own definitions: does writing them down help?

Measured on 2027-01-02, before building anything (#1020). **Yes for who or what to count; not yet reliably for rates.** This supports the proposal
in [ADR 0024](../../decisions/0024-workspace-data-sources.md), decision 17.

| Questions, each asked twice | Without definitions | With definitions |
| --- | --- | --- |
| Use a defined term: right, of 140 | 7 | **104** |
| Use a defined term: wrong, of 140 | 48 | **15** |
| Ordinary questions: right, of 62 | 54 | 57 |
| Ordinary questions: wrong, of 62 | 3 | 0 |
| Not in the data: refused, of 36 | 36 | 36 |

The rest got no answer. **Do not read 7 to 104 as the gain on ordinary questions.** The terms were chosen because the database alone does not say
what they mean, such as "late arrival: more than 15 minutes late".

**The mark, written before the first run:** at least 10 points more right answers, no more wrong ones, and at most one ordinary answer or one
refusal lost in each run. Each of the three sets met it.

## What still goes wrong

- **The attrition rate, which led to this, was right in 0 of 6 tries in the first set.** For the whole company the model looked for the leavers
  among the active employees, which gives 0. For a department it asked which meaning was wanted, though there was one.
- **Definitions can leak into each other.** "Headcount: active permanent employees" made the model leave fixed-term staff out of the attrition rate
  too. Without that definition, attrition was right in 7 of 15 tries.
- **A longer definition of attrition**, naming permanent and fixed-term staff, was worse: 3 right and 10 wrong of 15 tries.
- **One ordinary question was lost.** With "Rating gap" defined, "What is the highest rating in the FY2024 review cycle?" was refused in both tries.
  Without that definition it was right in 5 of 5.
- **A ratio can come out 100 times too large** when its definition does not say whether it is a percentage.

## Instructions about definitions

Four wordings were tried, three of them on nine hard questions from the first two sets, asked three or four times each:

- **Telling it how to use a definition** (it also holds for one department; work out each side of a division by itself) raised right answers from
  6 to 16 of 27, with 2 wrong both times. On the third set, which was new, it gave 25 right instead of 21 of 36, and 7 wrong instead of 8. That is
  one point over the mark of 10, so it is a small gain. Attrition of a department stayed wrong or unanswered. Whether it harms the first two sets
  is **not known**: the AI provider slowed down and the run was cut off. Of the 30 answers that had arrived, 25 were right and 5 wrong, among
  them all three attrition questions.
- **A variant that also says people who left are not among the active employees** gave 11 right and 6 wrong of 27, so it was dropped.
- **General wording** ("follow the definition exactly and do not ask") did not help.
- **Asking again when the model names only one meaning** turned missing answers into wrong ones (10 wrong of 36), so it is not proposed.

## How it was measured

- 119 questions in three sets, with 32 definitions, on the invented company of the HR evaluation (120 employees). Expected answers come from SQL
  written with the questions, before the runs. The second and third sets were written after seeing the results before them, and run once.
- The HR database stood for a workspace's own, with the settings such a source has and no value lists. The definitions went where an operator's
  certified terms go in the prompt, which is otherwise today's.
- `nvidia/nemotron-3.5-super-vl-120b-a12b`. Questions went to the Data Gateway directly.
- Every definition, question and result is in [definitions-answers.jsonl](definitions-answers.jsonl).

## What this does not show

- One model and one database, and the author wrote the questions and the definitions. People may write less exact ones.
- How the assistant words its question to the gateway, or its answer. That needs a run through the whole product once this is built.
