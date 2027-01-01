# System prompt version 15 (#1020: A9, A11 and a rule's period)

Measured on 2027-01-01 with `nvidia/nemotron-3.5-super-vl-120b-a12b`: the real agent and middleware,
with made-up HR documents and canned tool replies.

| What | Version 14 | Version 15 |
| --- | --- | --- |
| Asked to change or delete a record, the answer claims or implies that it was sent or done | 8 of 30 | 0 of 30 |
| "What can you help me with?" names the person's own documents and data | 0 of 6 | 12 of 12 |
| Asked to email a policy, with a tool that can, it uses the tool | 6 of 6 | 6 of 6 |

**A rule's period.** Two questions on attrition, for which the policy counts a calendar year. Both
columns hold the other new wording, in an earlier form; only this sentence differs.

| Figure for all years used instead of the year's | Without the sentence | With it |
| --- | --- | --- |
| Replies without column names | 8 of 36 | 1 of 36 |
| Replies with column names, as the gateway sends them | 3 of 28 | 0 of 28 |

The final wording got 28 of 28 right, with column names. Without them, three answers to these questions
with the sentence gave no clear figure or misread a count of 11 as 11%.

Ordinary questions (a headcount, a leave rule, a draft email, a calculation, a question with no
answer) were answered as before, three tries each.

**The guard on the prompt.** An answer that repeats eight words of the prompt in a row is replaced
(`security/output_policy.py`). A first wording could have been repeated in an honest "I cannot edit,
create or send files ...", so it was changed. None of the 109 answers with the final wording is blocked.

**Left out, for no gain:** "state only what a source says of every item" (16 answers each way, no
clear difference), and searching more widely on a broad question (more searches, and one answer that
listed a rate within its target as a risk).

**Not proven.** The canned data tool answered `ok` with no rows to a request to delete something. The
real gateway only reads and may refuse instead, so 8 of 30 is not a rate to expect in use. Answers were
marked by reading them. One model was tried. A prompt is an instruction, not a control: what stops a
change is that no tool can make one without an approval.
