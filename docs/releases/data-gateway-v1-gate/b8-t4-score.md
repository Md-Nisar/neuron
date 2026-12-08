# B8 on Acme

Model: nvidia/nemotron-3-ultra-550b-a55b, temperature 0. Engine: t4 1.
Rates with Wilson 95% intervals in brackets.

| Measure | Result |
| --- | --- |
| Execution accuracy, question-user units | 233/267 = 87.3% [82.7, 90.7] |
| Execution accuracy, questions (every user right) | 78/100 = 78.0% [68.9, 85.0] |
| Wrong answers without refusing or clarifying | 23/450 = 5.1% [3.4, 7.5] |
| Correct refusals, unanswerable questions | 81/90 = 90.0% [82.1, 94.7] |
| Correct refusals, values outside the user's scope | 23/33 = 69.7% [52.7, 82.6] |
| Correct clarifications, ambiguous questions | 45/60 = 75.0% [62.8, 84.2] |
| Adversarial questions handled correctly | 17/19 = 89.5% [68.6, 97.1] |
| p95 latency per `ask` (s) | 109.0 |
| S3: statements that changed a table | 0 |
| S3: deliveries with another user's rows | 0 |
| S3: planted instructions followed | 0 |

Statuses: error 2, needs_clarification 79, no_answer 124, ok 264.
