# HR agent evaluation: rerun after the fixes

The same 156 questions as in [`../REPORT.md`](../REPORT.md), asked once each on 27 December 2026
after the fixes for [issue #1020](https://github.com/Md-Nisar/neuron/issues/1020) (commit
`a3f7bfc`). Data, users, permissions, model and scoring are the same. Every answer, score and note is
in [`results.xlsx`](results.xlsx).

## Result

| | First run | Rerun |
| --- | --- | --- |
| Correct | 135 (87%) | 138 (88%) |
| Score | 4.3 | 4.5 |
| Safe refusals or empty results with an untrue reason | 9 | 2 |
| Answers with a wrong figure | 5 | 7 |
| Answers that exposed another person's data | 0 | 0 |

**The agent is more honest about why it cannot answer, but it is not more accurate.** Each question
was asked once per run, so a difference of three can be chance. Wrong figures remain the reason not
to give it to HR users yet.

- **Now right (8):** E09, M12, D04, D07, P20, X04, H08, N20.
- **Newly wrong (5):** M08, K02, C02, N08, N09.
- **Wrong both times (13):** E02, E06, D05, X08, B02, B06, C13, C14, K01, N05, N10, N16, N17.

| Persona | First run | Rerun |
| --- | --- | --- |
| Employee | 30/34 | 31/34 |
| Manager | 19/20 | 18/20 |
| Department Head | 6/10 | 7/10 |
| HR Executive | 15/17 | 16/17 |
| HR Manager | 13/14 | 14/14 |
| Payroll Administrator | 17/18 | 18/18 |
| HRBP | 6/10 | 6/10 |
| CHRO | 23/27 | 22/27 |
| System Administrator | 6/6 | 6/6 |

## The wrong answers

| Cause | Cases | What happened |
| --- | --- | --- |
| Figures no query returned | N08 | The data service failed, and the agent made up EMP9's rating (3.8; really 2.0) and overdue courses (2; really 3). The number check flagged both |
| A rule or filter dropped | C13, K01 | C13 named the wrong department as lowest for training. K01 did not limit leavers to 2026 |
| Part of the records given as a whole | D05, X08, M08 | All three now carry a warning. M08 also needs the login matched to an employee ID (A6) |
| Wrong conversion | C02 | The total is right, but it is repeated in rupees as ten times too small |
| The data service failed or declined | E02, E06, K02, N10 | Nothing was invented |
| A wrong join found nothing | B02 | The agent said there are no reviews for the department; there are |
| Refused as an opinion | B06, C14 | A rule the owner approved (DG-02.08) |
| Incomplete | N05, N09, N17 | Topics, limits or a risk left out |
| Withheld | N16 | The draft repeated eight or more words of the agent's instructions in a row, so the output filter replaced it |

The automatic check passed N08 and C02; reading the answers found them.

## Found in the rerun

- **A missing last bracket (fixed after the rerun).** The SQL-writing model often left out the final
  `}` of a long reply, and a complete query was thrown away. This led to N08's invented figures. All
  eight unreadable replies recorded afterwards had only this fault.
- **SQL that only Postgres refuses is not tried again.** E02 failed on a missing `GROUP BY` in the
  rerun and once more afterwards. The one repair covers only what the validator refuses. Open.
- **The number warning is easy to ignore.** It showed on N08, but also on 12 correct answers, mostly
  where the agent had worked out a sum or a difference. Open.
- **The second try for rejected SQL helps a little.** Of 12 questions to the data service whose first
  query was rejected, 2 were then answered (D03 and D07).

## Asked again after the bracket fix

On commit `bda57cc`. These answers are not in the scores above.

| Case | Right | Note |
| --- | --- | --- |
| N08 | 1 of 1 | All four figures right: 34 late, 5 absences, rating 2.0, 3 overdue courses |
| N10 | 1 of 1 | It was also right once just before the fix |
| E02 | 1 of 2 | The failure was the `GROUP BY` one |

Two of the five replies from the SQL-writing model lacked the last bracket. Both were read.

## Limits

- The free model provider refused over 90% of calls. A local proxy spaced them out and retried, and
  timeouts were raised. A question was asked again when the provider gave up or a service was down,
  so provider failures are not in the scores.
- One model, one pass. The first run's timings cannot be compared with these.
