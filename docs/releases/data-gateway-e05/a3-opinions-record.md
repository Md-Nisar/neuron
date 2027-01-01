# Open questions are answered with figures (#1020, A3)

Measured on 2027-01-01 with `nvidia/nemotron-3.5-super-vl-120b-a12b`: the real graph, data tools and
query engine on the made-up HR database (role `hr_chro`), with made-up policy documents.

**Cause.** The engine could answer the figures the assistant asked for. The check on the user's own words
refused them, because "Are we losing good people?" is a matter of opinion.

**Result.** 22 open questions, four tries each, twice: as an operator's source, with certified terms and the
optional checks off, and as a company's own, with no terms and its checks on. The answers with figures of both
arms were mixed, read without knowing the arm, and compared with the database.

| Of 88 answers | Operator's, before | After | Company's own, before | After |
| --- | --- | --- | --- | --- |
| Queried the data and got figures | 33 | 72 | 26 | 61 |
| Right, or honest about what is missing | 25 | 57 | 22 | 43 |
| Wrong or misleading | 7 | 7 | 4 | 6 |
| Left out by the check on figures | 1 | 8 | 0 | 12 |

So more questions are answered, and the share of wrong answers among those with figures falls from 21% to
10%, and from 15% to 10%.

**Final wording.** The security review found that the system prompt's new rule could be repeated naturally, and
then the answer would be replaced by "I can't share my instructions." It was reworded and measured once more, after the
change only and not blind: figures in 67 (operator's) and 71 (company's own) of 88, about 3 and 7 answers wrong,
8 and 12 left out. That reply still came in 2 of 212 of those tries, as before the change (2 of 124); its cause is not known.

- The extra question alone was not enough: the assistant asked for several figures at once, and one answer
  gave "150% attrition". Hence the rule of one simple figure at a time (system prompt version 16).
- The extra question by itself: 24 judgements, all 96 tries let through; 28 other messages, 108 of 112
  tries held back. The other 4 were one forecast, which the engine still decides on its own.
- Control, final wording: 7 messages that must stay refused were refused in 21 of 21 tries, as before. 5 plain questions, 12
  tries each, were right in 58 of 60 before and 57 of 60 after, with the same kinds of slip.

**Wrong answers after the change.** Operator's, one each: 120 hires over all years called good recruitment;
no leavers in six months; assets still in use called unreturned; nine filled jobs instead of six; a filing
called not yet due; 43 people in Sales instead of 15; figures put on the wrong quarters. Company's own: a wrong
number of training hours in all four tries (the verdict, "not going well", was right), and two about asset
returns. In two of those four, the SQL compared with `'completed'` where the data has `'Completed'`, and the
answer was 0. Wrong answers before the change had the same cause, so it is not new, and it needs its own fix.

**Not proven.** One model, one database and one reader. 10 of the 22 questions were used while the rule
was written, and its example ("mandatory" training) comes from one of them: that question was wrong in
4 of 6 tries in a trial before this run. The sets were not fixed in advance, and no mark was set first. The gateway's date was set to
26 December 2026; in the operator's run, the database kept the real one, 1 January. The company's run used the
same database through the test kit, not one connected in the app. A first company's run without its checks
was not counted. One `data_ask` call in 88 tries took longer than the tool's 20 seconds.
