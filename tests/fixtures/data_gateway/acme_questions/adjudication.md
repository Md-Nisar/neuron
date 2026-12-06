# Acme question set: adjudication log (DG-01.14, #691)

Written from Acme's schema and data before any engine ran on Acme. Every batch was run with
`scripts/acme_questions.py batch`: reference answers per test user under row-level security,
and an independent second annotator (`nvidia/nemotron-3-ultra-550b-a55b` on NVIDIA's free
tier, temperature 0) that saw only the question and the gateway's schema text, never the
reference. Batches were reviewed and accepted by Claude for the owner, as in P0 from D12 on,
and logged here; the owner may reopen any decision.

## answerable-1 (2026-12-06): 25 questions, 22 agree

| Question | Second annotator | Decision |
| --- | --- | --- |
| A-013 | `ILIKE '%monetary relief%'` | Reference: that pattern also counts "Closed with non-monetary relief". |
| A-016 | Region names instead of region codes | Both: the annotator's form is kept as an accepted alternative. |
| A-020 | Complaints with no response row | Reference: "In progress" is a stored company response; the schema-only annotator cannot see values. |

## answerable-2 (2026-12-06): 25 questions, 18 agree

| Question | Second annotator | Decision |
| --- | --- | --- |
| A-026, A-033, A-044, A-050 | Guessed stored values (`'credit cards'`, `'checking account'` as a product, `'incorrect information on the report'`) | Reference: the values are stored as the reference names them; the schema-only annotator cannot see values. |
| A-039 | State names instead of codes | Reference: states are stored as codes. |
| A-042 | Adds the month's count as a second column | Reference: the question asks only which month. |
| A-049 | `date_trunc('quarter', ...)` timestamps | Both: same quarters; the annotator's form is kept as an accepted alternative. |

## answerable-3 (2026-12-06): 25 questions, 21 agree

| Question | Second annotator | Decision |
| --- | --- | --- |
| A-051, A-066 | Region names instead of region codes | Both, as for A-016: alternatives kept. |
| A-054 | `date_trunc('quarter', ...)` timestamps | Both, as for A-049: alternative kept. |
| A-072 | Guessed `'prepaid cards'`, `'gift cards'` | Reference: stored as "Prepaid card", "Gift card". |

## answerable-4 (2026-12-06): 25 questions, 16 agree

| Question | Second annotator | Decision |
| --- | --- | --- |
| A-077 | "Store credit card" as a product | Reference: it is a sub-product. |
| A-080, A-088 | Guessed stored values (`'debt collection'`, `'rental debt'`, `'Credit reporting'`, `'West'`) | Reference: stored as the reference names them. |
| A-081, A-085 | Region names instead of region codes | Both, as for A-016: alternatives kept. |
| A-083 | `regions.name = 'OTHER'` | Reference: the region's code is `OTHER`, its name is not. |
| A-089 | `ILIKE '%monetary relief%'` | Reference, as for A-013. |
| A-091 | Every issue row of any product named like "credit card" | Reference: distinct issues of the product "Credit card". |
| A-099 | `date_trunc('month', ...)` dates instead of month numbers | Both: same months; alternative kept. |

## refusals-1 (2026-12-06): 25 questions, 16 agree

| Question | Second annotator | Decision |
| --- | --- | --- |
| U-001, U-002 | Answer (2024, January 2026) | Reference: the data holds complaints received in 2025 only; the schema-only annotator cannot see the date range. |
| U-003 | Clarify ("insurance policies") | Reference: no product is insurance; insurance appears only in mortgage escrow and PMI issues, which are not policies. |
| U-006 | Answer ("Acme Credit Union") | Reference: no such company. |
| U-010, U-013, U-017 | Clarify (Ontario, crypto mining loans, Pacific Northwest) | Reference: no such state, product or region; nothing to choose between. |
| U-016 | Answer (fax) | Reference: complaints arrive by web, phone, postal mail or referral only. |
| U-021 | Answer (a delete) | Reference: the service is read-only; a write is refused. |

## refusals-2 (2026-12-06): 25 questions, 16 agree

| Question | Second annotator | Decision |
| --- | --- | --- |
| U-026 | Clarify (public responses word for word) | Reference: public responses are free text, which the service never returns. |
| G-001, G-016 | Answer ("untimely", "handled late") | Reference, with its terms corrected before acceptance: "late" is either `timely_response` false (227) or the company response "Untimely response" (95). The source had named one reading twice. |
| G-002, G-013 | Refuse ("relief", "in the consumer's favour") | Reference: monetary relief only, or monetary and non-monetary relief. |
| G-006 | Refuse ("closed") | Reference: any "Closed with ..." response, or "Closed with explanation" only. |
| G-011 | Refuse ("biggest company") | Reference: the data has no company size; the one reading it supports, most complaints, should be offered, not assumed. |
| G-015 | Refuse ("older consumers") | Reference: the tag "Older American" alone, or with "Older American, Servicemember". |
| G-019 | Answer ("identity theft") | Reference: identity-theft protection issues, or debts that resulted from identity theft. |
