# LinkedIn posts for the HR demos

One post per video, with its architecture diagram as the first comment. Every figure comes from
[`docs/releases/hr-demo-evaluation.md`](../../docs/releases/hr-demo-evaluation.md),
[`data-gateway-demo-evaluation.md`](../../docs/releases/data-gateway-demo-evaluation.md),
[`eval-01`](../../docs/releases/eval-01/eval-01-baseline-record.md) and
[`v1.2.0-rerank-eval.md`](../../docs/releases/v1.2.0-rerank-eval.md).

## 1. Knowledge: `neuron-hr-knowledge-demo.mp4`, comment `neuron-knowledge-architecture.png`

**Your HR policies, answered in seconds, with the source.** 📄

Upload a handbook. Ask "Can I work from home?", then follow up like you would with a colleague. Get straight answers and the exact passage each came from.

✅ 57 of 60 checked by hand on public financial-report and legal-contract benchmarks (TAT-QA, CUAD)
✅ Right passage in the top 5 results 98% of the time, ~0.6 s per search
✅ Every citation pointed to the right document

Fictional company, live run, waits sped up.

#AI #RAG #HRTech #EnterpriseAI

> Comment: How it works 👇 Documents are parsed, chunked and indexed. Every question searches only the knowledge bases you're allowed to use, and every citation has to match a passage it actually retrieved.

## 2. Data Gateway: `neuron-hr-data-gateway-demo.mp4`, comment `neuron-data-gateway-architecture.png`

**Chat with your database, without trusting the AI.** 🔒

📊 Ask in plain English and get the answer, the SQL and the role it ran as
🚫 Salaries are tagged personal data, so no query can read them
👤 A manager sees only their own team, enforced by the database, not the prompt

✅ 13 of 14 correct on our HR data questions
✅ 23 of 30 on 54,000 real consumer complaints (CFPB)
✅ No user ever saw data outside their own permissions in our tests

Synthetic HR data, live run, waits sped up.

#CyberSecurity #DataGovernance #AI #PostgreSQL

> Comment: How it works 👇 The AI never touches the database. A company connects its database once, in the app. A separate gateway keeps the login encrypted, checks every query, runs it read-only and logs it. Where people have their own database roles, it runs as *yours*.

## 3. Documents + Data: `neuron-hr-combined-demo.mp4`, comment `neuron-documents-data-architecture.png`

**One question. Your policy and your live data. One cited answer.** 🔗

"Which departments need a retention review?"
📘 Rule from the policy: more than 10 regretted leavers
📊 Numbers from the database: Engineering 14, Customer Support 12
Both cited, SQL one click away.

✅ 7 of 9 correct when the question names the figure it wants. Vaguer questions are what we're improving next.

Synthetic HR data, live run, waits sped up.

#PeopleAnalytics #AI #RAG #EnterpriseAI

> Comment: How it works 👇 One question goes two ways: the rule from your documents, the numbers from your data. A final check flags any number not found in the data it cites, before you see the answer.
