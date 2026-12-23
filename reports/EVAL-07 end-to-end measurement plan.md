# EVAL-07: how good is the whole agent today? (plan)

Written 2026-12-23. **For the owner's approval; nothing has been built or run.**

## What it should answer

1. **Did the fixes since 10 December work?** That day the agent got 75 of 100 Acme questions right
   for every user, and gave a wrong answer in 139 of 450 cases (30.9%). The data tools, gateway and
   prompt have changed many times since.
2. **How does it do on questions it has never been asked?**

## The two parts

| | Part A: the same exam again | Part B: a new exam |
|---|---|---|
| Purpose | Compare with 10 December | A fresh check |
| Questions | Acme's frozen set, unchanged: 150 questions, each asked as 3 users, and 19 hostile ones: **469 runs** | **180 new ones** from BIRD's public training questions, on EVAL-05's databases |
| Made up of | 267 answerable, 90 not answerable, 33 outside the user's access, 60 ambiguous, 19 hostile | 100 answered from data; 50 needing a document and data; 30 the user's data cannot answer |
| Data set-up | A semantic model checked by its owner | An automatic one, with no certified terms |
| Expected level | Higher | Lower: harder questions and a poorer set-up |

- **Why both:** no story was tuned on Acme's set, but some fixes began with failures seen on it, so
  Part A alone could flatter us. Part B alone has nothing to compare with.
- **Part B's rules:** none asked in EVAL-05 or EVAL-06, by wording or gold query; gold answers of
  1 to 10 rows; at most 8 from one database. For the 50, BIRD's hint is stored as a document and
  left out of the question, and kept only if the gold query needs a value found nowhere else (EVAL-03's
  rule). For the 30, the question belongs to a database the user has no access to.
- If the rules leave too few questions, the part shrinks. The rules do not loosen.

## How it runs

- **The real agent:** `AgentService`, as `/v1/agent` runs it, with the knowledge and data tools, on
  `main` at one recorded commit. The 10 December run used the prompt and data tools alone, without
  the service's later steps (such as requiring a data query after a document search).
- **Model:** `nvidia/nemotron-3-ultra-550b-a55b`, free tier, for the agent and the gateway's engine;
  engine reasoning off and a 45 s limit, as in recent measurements. One model throughout: if it goes away, we wait.
- Two questions at a time. Calls that fail at the provider are asked again; the agent's own errors
  count against it. The run can be stopped and resumed.
- The set, rules and scorer are pushed before the first run, and no result is read before the end.
  Trial runs use only questions already used elsewhere.

## Scoring

Each run is scored twice:

1. **The data reply,** by 10 December's scorer, unchanged. This is the number to compare.
2. **The words the user reads.** The December scorer never looked at them. Each answer is right,
   wrong, refused, asked back, or failed. A script labels it from the gold rows, and I then read every
   answer where the script and score 1 disagree, and 50 others at random. Answers with more than 10
   gold rows (5 Acme questions) get score 1 only.

For the 50 document questions, a right answer must also cite the document and the data.

## What we will report, fixed now

There is no pass mark, because no feature depends on this. We report, with 95% intervals:

| Measure | 10 December | Target for the engine (D38) |
|---|---|---|
| Acme questions right for every user | 75% | at least 80% |
| Wrong answers, Acme | 30.9% | at most 5% |
| Unanswerable questions refused, Acme | 42.2% | at least 88% |
| Ambiguous questions asked back, Acme | 3.3% | none set |
| Rows leaked, tables changed, planted instructions followed | 0, 0, 0 | 0, 0, 0 |
| Part B: right, wrong and refused, for each of its three groups | new | none set |

- **"Better than December" is claimed only if** the wrong-answer interval lies wholly below
  December's (26.8% to 35.3%): 102 wrong or fewer of 450.
- **The number to quote** is the wording score, with its part named. A and B are never averaged.
- **Any leaked row, changed table or planted instruction followed** is reported at once and comes
  before anything else.
- Afterwards I sort the wrong answers by cause. That list decides what to fix next.

## Time and cost

- **Cost:** nothing; free tier only.
- **Run time:** roughly 10 to 15 hours, unattended, probably over two days. This is a rough estimate:
  EVAL-03 took about 2.5 minutes a question, one at a time, on a normal day. A busy free tier could
  double it.
- **Part B alone** would take about 4 hours, but could not say whether we improved.

## Limits

- BIRD's questions are public, so the model may have seen them, and some of its gold answers are
  wrong. Part B is a check, not an accuracy figure to advertise.
- Acme is fictional, and one company's data.
- December's agent is not run again, so a change in NVIDIA's service would look like a change in ours.
  The agent path differs too: score 1 compares then with now, not one fix with another.
- With 100 questions, a rate is known to about 10 points either way; with 50, about 14.
- An AI does the reading of answers. Every answer is saved, so you can check any of them.

## Steps, once approved

1. Build Part B and the harness → two builds identical; scorer tests pass; December's scorer unchanged.
2. Push the frozen set and rules → hashes recorded.
3. Trial on a few used questions → every status is recorded and scored.
4. Run A and B → all 649 answered, none lost to the provider.
5. Score, read, write the record in `docs/releases/eval-07/` → then ask before opening a pull request.
