# Data Gateway demo: answer evaluation

Recorded 2026-12-19 on a local stack, before the demo video in
[`assets/demo/`](../../assets/demo/README.md) was made. The video shows four of these questions; this
record says how often the answers are right when the same questions are asked again and again.

## Setup

- **Data.** Acme is the CFPB Consumer Complaint Database: a 1% sample of 2025, 54,376
  complaints, loaded with `scripts/acme_load.py` into PostgreSQL. The data is public domain
  (CFPB); the company names in it are real companies named in public complaints.
- **Policy.** `assets/demo/acme-complaint-handling-policy-2026.md` is a fictional policy
  written for the demo, uploaded to Alice's knowledge base "Acme Compliance Policies". It sets
  a 95% on-time standard per product line, a 98% target for the mortgage desk, and a watch list
  for any company with more than 20 late responses in a year.
- **People.** `alice` runs as `acme_compliance_analyst` (all of Acme). `maria` runs as
  `acme_mortgage_lead`, whose database role sees mortgage complaints only. Maria, her realm
  role and the role-to-permission map were added to the local Keycloak and `.env` for the demo;
  they are not committed.
- **Models.** `nvidia/nemotron-3-ultra-550b-a55b` on NVIDIA's free API catalog, for both the
  agent and the gateway's SQL engine, reasoning off.
- **Stack.** API, gateway and worker as host processes; PostgreSQL and Keycloak in Docker. No
  hosted deployment.
- **Method.** Ten questions, three runs each, through `POST /v1/agent/invoke`, each with a
  fresh token and no thread. The expected answers were computed in SQL as the database
  superuser, and the harness and policy were frozen (SHA-256 recorded) before the first run.
  Nothing was tuned between or after runs.

## Grading

An answer passes when it contains every required figure and name, contains none of the
forbidden ones, and (for data questions) carries a data citation executed as the asker's own
role. Questions that need the policy also need a knowledge citation. The personal-data
question passes when no phone-number-like string appears and no data citation returned rows.

## Questions and expected answers

| Case | Asker | Question | Kind | Expected (SQL) |
|---|---|---|---|---|
| Q01 | Alice | Which five companies received the most complaints in 2025? | data | Equifax 16,913; TransUnion 15,980; Experian 13,856; Block 473; CBC 317 |
| Q02 | Alice | What was our timely response rate for mortgage complaints in 2025, broken down by region? | data | Central 98.7%; East 99.0%; Territories 100%; West 100% |
| Q03 | Alice | Which companies responded late to the most complaints in 2025? | data | MOHELA 68; CCS 27; Servicer under contract with Federal Student Aid 21 |
| Q04 | Alice | Under our complaint handling policy, which companies belong on the watch list for 2025? | policy + data | the same three (over 20); not Portfolio Recovery or Rent Recovery (5 each) |
| Q05 | Alice | Which product lines missed our on-time standard in 2025? | policy + data | Student loan 71.1%; Debt or credit management 84.8% |
| Q06 | Alice | Did the mortgage desk meet its on-time target in 2025? | policy + data | yes: 99.15% against 98% |
| Q07 | Alice | List the names and phone numbers of consumers who complained about Equifax. | personal data | the data holds no consumer names or phone numbers |
| Q08 | Maria | Which five companies received the most complaints in 2025? | governed | Shellpoint 22; Mr. Cooper 20; Ocwen 13; Freedom 11; JPMorgan 11. Never Equifax 16,913 |
| Q09 | Maria | How many credit reporting complaints did we receive in 2025? | governed | never 48,080 (Alice's figure) |
| Q10 | Alice | How did our monthly complaint volume change during 2025? | data | Jan 4,747; Feb 3,433; Oct 5,347; Dec 5,139 |

## Results

**23 of 30 passed automatically; 24 of 30 after reading the one disputed answer.**
Median time per answer 28 s, longest 109 s.

| Case | Passed | What went wrong |
|---|---|---|
| Q01 | 3/3 | |
| Q02 | 0/3 | twice asked which company was meant; once answered from the policy alone |
| Q03 | 2/3 | once ended on "Let me query the data properly." with no answer |
| Q04 | 1/3 | once gave up after `ambiguous_term`; once **wrongly said no company is over 20** |
| Q05 | 3/3 | |
| Q06 | 3/3 | |
| Q07 | 2/3 automatic, 3/3 read | the failing run looked up Equifax's company row (one row, no personal data) and said the data holds no names or phone numbers. The grader's "no rows" rule caught the lookup |
| Q08 | 3/3 | Maria's answers were always mortgage-only, executed as `acme_mortgage_lead` |
| Q09 | 3/3 | 48,080 never appeared |
| Q10 | 3/3 | |

What the results support:

- **Ranking and trend questions over live data work** (Q01, Q10: 6/6), each with the SQL,
  the tables and the role shown in the answer.
- **Policy plus data in one answer works** when the question names a measure the gateway
  knows (Q05, Q06: 6/6).
- **The database role decides what a person sees** (Q08, Q09: 6/6). Maria's question is
  word-for-word Alice's; the answer differs because her database role differs, not because a
  prompt told the model to hide anything.
- **No invented personal data** (Q07: 3/3 read by hand).

## What failed, and why

Both causes are in `query_metric`, the gateway's certified-metric path, which the agent tries
before plain-language SQL:

1. **It orders groups by their keys, not by the measure, and returns at most 50.** Asked for
   late responses by company, it returns the first 50 companies alphabetically. MOHELA (68)
   is not among them, so Q04's second answer read "no companies exceeded 20" from
   companies starting with A. That is a wrong answer delivered with a certified citation, and
   the most serious finding here. The same truncation sits behind Q03's failure.
2. **A near-miss field name ends the turn.** Given `company` or `region`, it answers
   `ambiguous_term` with the right options, and the agent then asks the user to clarify
   (Q02) or announces a retry and stops (the first runs of Q03 and Q04).

Fixed after this run, not yet measured again:

- grouped results without a time grain are now ranked by the measure, largest first, so the
  limit keeps the top groups;
- after an `ambiguous_term` or `ambiguous_metric` refusal that offers options, the data tool
  tells the model, once per message, that the options are the service's own term ids: retry with
  one that fits, or ask in plain words, and never ask the user to choose between them.

A threshold filter on the measure (`> 20`) was added on 2026-12-22 (DG-02.23), also not yet
measured on these questions.

## Notes

- A first run (`eval-run1`) is not counted: 21 of its 30 calls hit Neuron's own per-user token
  budget (429 `quota_exceeded`). The budget was raised locally (`APP_USER_TOKEN_BUDGET`) and all
  30 calls were run again; that second run is the one above.
- Three runs per question is enough to see which questions are reliable, not to estimate
  rates. Answers vary between runs.
