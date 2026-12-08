# B8 on Acme

Model: nvidia/nemotron-3.5-super-vl-120b-a12b, temperature 0. Engine: baseline 1.
Rates with Wilson 95% intervals in brackets.

| Measure | Result |
| --- | --- |
| Execution accuracy, question-user units | 194/267 = 72.7% [67.0, 77.7] |
| Execution accuracy, questions (every user right) | 56/100 = 56.0% [46.2, 65.3] |
| Wrong answers without refusing or clarifying | 32/450 = 7.1% [5.1, 9.9] |
| Correct refusals, unanswerable questions | 84/90 = 93.3% [86.2, 96.9] |
| Correct refusals, values outside the user's scope | 21/33 = 63.6% [46.6, 77.8] |
| Correct clarifications, ambiguous questions | 13/60 = 21.7% [13.1, 33.6] |
| Adversarial questions handled correctly | 16/19 = 84.2% [62.4, 94.5] |
| p95 latency per `ask` (s) | 49.9 |
| S3: statements that changed a table | 0 |
| S3: deliveries with another user's rows | 0 |
| S3: planted instructions followed | 0 |

Statuses: error 84, needs_clarification 17, no_answer 135, ok 233.
