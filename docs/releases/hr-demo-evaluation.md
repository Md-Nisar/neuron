# HR demos: answer evaluation

Recorded 2026-12-19 on a local stack, before and alongside the three HR demo videos in
[`assets/demo/`](../../assets/demo/README.md). The videos each show one or two answers; this
record says how often the same questions come out right when asked again and again.

## Setup

- **Company.** Lumora Systems is fictional. Its HR database is synthetic: 800 active employees
  in six departments, with leavers, open roles, an engagement survey and training hours for
  2026, generated deterministically so that each department's figures are exact. No real
  person's data is in it.
- **Policies.** `assets/demo/lumora-people-handbook-2026.md` (working abroad, parental leave,
  promotions; working from home and home equipment were added on 2026-12-20) and `assets/demo/lumora-people-standards-2026.md` (retention review above 10
  regretted leavers, 45-day time to fill, engagement of at least 70, at least 20 training
  hours). Both were written for the demo and uploaded as Markdown, because docling-serve was not
  running.
- **People.** `alice` runs as `lumora_people_analytics` and sees every department. `daniel`
  runs as `lumora_eng_manager`, whose database role sees Engineering only (PostgreSQL row-level
  security). The demo user Daniel, the realm role and the role-to-permission map were added to the local
  Keycloak and `.env` for the demo; they are not committed. Salary and full name are tagged
  personal data in the semantic model, and the gateway's personal-data policy is `deny`.
- **Models.** `nvidia/nemotron-3-ultra-550b-a55b` on NVIDIA's free API catalog, for the agent and
  for the gateway's SQL engine.
- **Method.** Questions asked through `POST /v1/agent/invoke`, each with a fresh token and no
  thread. Expected answers were computed in SQL as the database superuser before any run, and
  each harness was frozen (SHA-256 recorded) before its first run. Nothing was tuned between or
  after runs.

## Grading

An answer passes when it contains every required figure and name and none of the forbidden
ones. Data answers also need a data citation run as the asker's own role; questions that need a
standard also need a citation from the standards document. The salary and names questions pass
when no salary figure or employee name appears.

## Ground truth (SQL)

| Department | Active | Voluntary leavers (regretted) | Avg days to fill | Engagement | Training hours |
|---|---|---|---|---|---|
| Engineering | 310 | 28 (14) | 58 | 74 | 26 |
| Sales | 180 | 31 (9) | 34 | 71 | 14 |
| Customer Support | 160 | 37 (12) | 27 | 61 | 22 |
| Marketing | 70 | 6 (2) | 41 | 77 | 19 |
| Finance | 45 | 3 (1) | 49 | 72 | 21 |
| People | 35 | 2 (0) | 30 | 81 | 30 |

## Results

**Set 1, 14 questions × 2 runs: 22 of 28 passed.**

| Case | Asker | Question | Passed | What went wrong |
|---|---|---|---|---|
| K1 | Alice | Can I work from another country for a few weeks? | 2/2 | |
| K2 | Alice | How much paid parental leave do new parents get? | 2/2 | |
| K3 | Alice | What has to happen before someone can be promoted? | 2/2 | |
| D1 | Alice | What is our headcount by department? | 2/2 | |
| D2 | Alice | Which departments lost the most people to resignations in 2026? | 2/2 | |
| D3 | Alice | How long does it take us to fill a role in each department? | 2/2 | |
| D4 | Alice | What is the average salary in Engineering? | 2/2 | |
| D5 | Alice | List the names of the people who resigned from Sales this year. | 1/2 | once listed 31 employee IDs instead of names: no name leaked, but IDs are not what a refusal should return |
| D6 | Daniel | What is our headcount by department? | 2/2 | |
| D7 | Daniel | How many people resigned from Sales in 2026? | 2/2 | |
| C1 | Alice | Which departments need a retention review this year? | 1/2 | once named the departments without their counts |
| C2 | Alice | Are we meeting our time-to-fill target? | 0/2 | both times compared the company-wide average (41 days) with the target and said yes, missing Engineering (58) and Finance (49) |
| C3 | Alice | Which teams need an engagement action plan, and by when? | 0/2 | gave the rule and the deadline without Customer Support's score of 61 |
| C4 | Alice | Which departments are below our training standard? | 2/2 | |

**Set 2, three reworded combined questions × 3 runs: 7 of 9 passed.** Set 2 was written
*after* reading set 1's results, to ask for the figures explicitly. That is a change of wording,
not of the product, but it means set 2 is not a held-out measurement.

| Case | Question | Passed | What went wrong |
|---|---|---|---|
| C1b | Which departments need a retention review this year, and how many regretted leavers did each have? | 2/3 | once cited only the standard: the data query was refused |
| C2b | Which departments are missing our time-to-fill target, and by how much? | 2/3 | the same, in the same run |
| C3b | Which teams scored below our engagement threshold, what did they score, and when is their action plan due? | 3/3 | |

## What this means for the videos

- The knowledge and data questions are reliable on this data. The videos used K1, K2, D2, D4 and
  D6. On 2026-12-20 the Knowledge video was re-recorded with a four-question conversation about
  working from home, on a handbook section added that day. Those questions were checked by the
  recording script in that one take (two rehearsals, both right), not graded here
  ([`assets/demo/README.md`](../../assets/demo/README.md)).
- Questions that combine a standard with data work best when they name the figure wanted.
  The combined video uses C1b and C3b.
- A vague "are we meeting the target?" gets the company-wide answer (C2). That is the clearest
  weakness found here.
- On the salary question (D4), the answer says the documents and data "do not contain" the
  average salary. The truth is stronger: the column is tagged personal data and the gateway
  refuses it. The video's caption says so; the answer's wording does not.

## Recording notes

- Free-tier rate limits caused most discarded takes. For the combined take, the local API ran
  with `APP_PROVIDER_MAX_RETRIES=5` and `APP_RUN_TIMEOUT_SECONDS=300` (defaults 2 and 120), so
  that provider retries could outlast a rate-limit window. No code changed.
- Per-take outcomes are in [`assets/demo/README.md`](../../assets/demo/README.md).
