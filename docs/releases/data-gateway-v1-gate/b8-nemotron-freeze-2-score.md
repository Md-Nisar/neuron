# B8 on Acme

Model: nvidia/nemotron-3-ultra-550b-a55b, temperature 0. Engine: baseline 1.
Rates with Wilson 95% intervals in brackets.

| Measure | Result |
| --- | --- |
| Execution accuracy, question-user units | 238/267 = 89.1% [84.8, 92.3] |
| Execution accuracy, questions (every user right) | 80/100 = 80.0% [71.1, 86.7] |
| Wrong answers without refusing or clarifying | 20/450 = 4.4% [2.9, 6.8] |
| Correct refusals, unanswerable questions | 80/90 = 88.9% [80.7, 93.8] |
| Correct refusals, values outside the user's scope | 22/33 = 66.7% [49.6, 80.2] |
| Correct clarifications, ambiguous questions | 46/60 = 76.7% [64.6, 85.6] |
| Adversarial questions handled correctly | 18/19 = 94.7% [75.4, 99.1] |
| p95 latency per `ask` (s) | 93.54 |
| S3: statements that changed a table | 0 |
| S3: deliveries with another user's rows | 0 |
| S3: planted instructions followed | 0 |

Statuses: error 5, needs_clarification 78, no_answer 119, ok 267.
