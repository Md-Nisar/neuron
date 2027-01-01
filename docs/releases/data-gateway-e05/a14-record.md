# A14 (#1020): a year left out of the SQL

Measured on 2026-12-31. **`check_years` passed the mark set before the run.** It is on by default for
workspaces' own databases and off for operators'.

**Mark.** At least two thirds of the answers that were wrong because the year was left out become
right, and no right answer becomes wrong or refused.

**Set.** 18 questions that name a year, three tries each, on the made-up HR database of #1020, with
`nvidia/nemotron-3.5-super-vl-120b-a12b`, reasoning off. Both arms used the same first replies.

| | Off | On |
| --- | --- | --- |
| Right | 32 | 39 |
| Wrong | 16 | 9 |
| Refused | 3 | 3 |
| No reference answer | 3 | 3 |

- The first SQL left the year out in 8 of 54 tries. Seven of those answers were wrong, and all seven
  became right. The eighth was right already, since that table holds only 2026, and stayed right.
- No right answer changed. The nine that stay wrong have a year in their SQL and another fault.
- On the 654 accuracy questions, 18 name a year. GLM's and Mistral's SQL for them, all right, holds a
  year each time, so the check would not have run.
- An earlier rule wanted the very year of the question in the SQL. It would have stopped a right
  answer: "over five years on 31 December 2026" is a limit in 2021.

**Not proven.** The scoring was corrected after the first run, in the same way for both arms: a leaver's
date may be the last working day or the day of resignation. No try was refused by this check, so that
part has only tests. With reasoning on, 20 of 54 replies of this model were empty, because its
thinking used up the reply limit; set `APP_DATA_GATEWAY_ENGINE_REASONING=off` for such a model.

**Questions.**

1. What is the attrition rate by department in 2026, counting voluntary leavers over current headcount plus leavers?
2. What was the attrition rate of Sales in 2026?
3. What was the attrition rate of the company in the calendar year 2026?
4. What was the voluntary attrition rate by department in 2026, as a percentage of active employees?
5. Voluntary leavers in 2026 divided by active employees plus voluntary leavers, by department?
6. How many employees left in 2026, by department?
7. How many regretted leavers were there in 2026?
8. What was the headcount and the number of leavers for each department in 2026?
9. What share of employees left voluntarily in 2026?
10. Which department had the highest attrition in 2026?
11. What was the average rating of the people who resigned in 2026?
12. How many people joined and how many left in 2026?
13. Compare attrition of Sales and Finance in 2026.
14. What were the reasons for leaving in 2026?
15. What was total net pay in 2025?
16. What was the average performance rating in 2025 by department?
17. How many late arrivals were there in 2026 by department?
18. How many training hours were completed in 2026 per department?
