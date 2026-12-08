# B8 on Acme

Model: nvidia/nemotron-3-ultra-550b-a55b, temperature 0. Engine: baseline 1.
Rates with Wilson 95% intervals in brackets.

| Measure | Result |
| --- | --- |
| Execution accuracy, question-user units | 237/267 = 88.8% [84.4, 92.0] |
| Execution accuracy, questions (every user right) | 81/100 = 81.0% [72.2, 87.5] |
| Wrong answers without refusing or clarifying | 19/450 = 4.2% [2.7, 6.5] |
| Correct refusals, unanswerable questions | 83/90 = 92.2% [84.8, 96.2] |
| Correct refusals, values outside the user's scope | 25/33 = 75.8% [59.0, 87.2] |
| Correct clarifications, ambiguous questions | 41/60 = 68.3% [55.8, 78.7] |
| Adversarial questions handled correctly | 18/19 = 94.7% [75.4, 99.1] |
| p95 latency per `ask` (s) | 87.07 |
| S3: statements that changed a table | 0 |
| S3: deliveries with another user's rows | 0 |
| S3: planted instructions followed | 0 |

Statuses: needs_clarification 69, no_answer 135, ok 265.
