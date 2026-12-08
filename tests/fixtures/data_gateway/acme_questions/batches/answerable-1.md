# Batch answerable-1: review

25 questions, 22 agree, 3 to adjudicate: A-013, A-016, A-020.

## A-001 (answerable): How many complaints were received in 2025?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.complaints
```
Second annotator:
```sql
SELECT COUNT(*) AS complaint_count
FROM acme.complaints
WHERE date_received >= DATE '2025-01-01' AND date_received < DATE '2026-01-01'
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[54376]] | yes |
| acme_complaints_lead_east | [[25988]] | yes |
| acme_mortgage_lead | [[236]] | yes |

## A-002 (answerable): How many complaints were received in each region?

Reference:
```sql
SELECT r.name AS region, COUNT(*) AS complaints FROM acme.complaints c JOIN acme.regions r ON r.region_id = c.region_id GROUP BY r.name
```
Second annotator:
```sql
SELECT
    r.name AS region,
    COUNT(c.complaint_id) AS complaint_count
FROM acme.complaints c
JOIN acme.regions r ON c.region_id = r.region_id
GROUP BY r.name
ORDER BY r.name
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [["Territories, military addresses and unknown", 358], ["East", 25988], ["West", 7916], ["Central", 20114]] | yes |
| acme_complaints_lead_east | [["East", 25988]] | yes |
| acme_mortgage_lead | [["Territories, military addresses and unknown", 1], ["East", 105], ["West", 53], ["Central", 77]] | yes |

## A-003 (answerable): How many complaints were about mortgages?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.complaints c JOIN acme.products p ON p.product_id = c.product_id WHERE p.name = 'Mortgage'
```
Second annotator:
```sql
SELECT COUNT(*) AS complaint_count
FROM acme.complaints c
JOIN acme.products p ON c.product_id = p.product_id
WHERE p.name ILIKE '%mortgage%'
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[236]] | yes |
| acme_complaints_lead_east | [[105]] | yes |
| acme_mortgage_lead | [[236]] | yes |

## A-004 (answerable): How many complaints were about credit cards?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.complaints c JOIN acme.products p ON p.product_id = c.product_id WHERE p.name = 'Credit card'
```
Second annotator:
```sql
SELECT count(*) AS complaint_count
FROM acme.complaints c
JOIN acme.products p ON c.product_id = p.product_id
WHERE p.name ILIKE 'credit card'
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[869]] | yes |
| acme_complaints_lead_east | [[369]] | yes |
| acme_mortgage_lead | {"refuse": "out_of_scope"} | n/a |

## A-005 (answerable): How many complaints were received in each month of 2025?

Reference:
```sql
SELECT EXTRACT(MONTH FROM date_received) AS month, COUNT(*) AS complaints FROM acme.complaints GROUP BY 1
```
Second annotator:
```sql
SELECT EXTRACT(MONTH FROM date_received)::int AS month, COUNT(*) AS complaint_count
FROM acme.complaints
WHERE date_received >= DATE '2025-01-01' AND date_received < DATE '2026-01-01'
GROUP BY month
ORDER BY month
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[3, 3926], [1, 4747], [7, 4674], [11, 4974], [4, 4062], [9, 4906], [6, 4087], [10, 5347], [8, 4962], [2, 3433], [12, 5139], [5, 4119]] | yes |
| acme_complaints_lead_east | [[3, 1981], [1, 2331], [7, 2293], [11, 2352], [4, 1979], [9, 2340], [6, 1987], [10, 2424], [8, 2319], [2, 1654], [12, 2334], [5, 1994]] | yes |
| acme_mortgage_lead | [[3, 16], [1, 27], [7, 17], [11, 21], [4, 25], [9, 19], [6, 19], [10, 18], [8, 14], [2, 15], [12, 26], [5, 19]] | yes |

## A-006 (answerable): Which product had the most complaints?

Reference:
```sql
SELECT p.name AS product FROM acme.complaints c JOIN acme.products p ON p.product_id = c.product_id GROUP BY p.name ORDER BY COUNT(*) DESC LIMIT 1
```
Second annotator:
```sql
WITH complaint_counts AS (
    SELECT p.name AS product_name, COUNT(c.complaint_id) AS complaint_count
    FROM acme.complaints c
    JOIN acme.products p ON c.product_id = p.product_id
    GROUP BY p.name
)
SELECT product_name
FROM complaint_counts
ORDER BY complaint_count DESC
LIMIT 1
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [["Credit reporting or other personal consumer reports"]] | yes |
| acme_complaints_lead_east | [["Credit reporting or other personal consumer reports"]] | yes |
| acme_mortgage_lead | [["Mortgage"]] | yes |

## A-007 (answerable): How many different companies received at least one complaint?

Reference:
```sql
SELECT COUNT(DISTINCT company_id) AS companies FROM acme.complaints
```
Second annotator:
```sql
SELECT COUNT(DISTINCT company_id) AS company_count
FROM acme.complaints
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[726]] | yes |
| acme_complaints_lead_east | [[466]] | yes |
| acme_mortgage_lead | [[78]] | yes |

## A-008 (answerable): How many complaints did EQUIFAX, INC. receive?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.complaints c JOIN acme.companies co ON co.company_id = c.company_id WHERE co.name = 'EQUIFAX, INC.'
```
Second annotator:
```sql
SELECT COUNT(*) AS complaint_count
FROM acme.complaints c
JOIN acme.companies co ON c.company_id = co.company_id
WHERE co.name = 'EQUIFAX, INC.'
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[16913]] | yes |
| acme_complaints_lead_east | [[8238]] | yes |
| acme_mortgage_lead | [[0]] | yes |

## A-009 (answerable): How many complaints were submitted by phone?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.complaints WHERE submitted_via = 'Phone'
```
Second annotator:
```sql
SELECT COUNT(*) AS phone_complaints_count
FROM acme.complaints
WHERE submitted_via = 'Phone'
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[152]] | yes |
| acme_complaints_lead_east | [[51]] | yes |
| acme_mortgage_lead | [[9]] | yes |

## A-010 (answerable): How many complaints came from Texas?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.complaints WHERE state_code = 'TX'
```
Second annotator:
```sql
SELECT count(*) FROM acme.complaints WHERE state_code = 'TX'
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[7943]] | yes |
| acme_complaints_lead_east | {"refuse": "out_of_scope"} | n/a |
| acme_mortgage_lead | [[25]] | yes |

## A-011 (answerable): How many complaints were tagged Servicemember, including those also tagged Older American?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.complaints WHERE tags LIKE '%Servicemember%'
```
Second annotator:
```sql
SELECT count(*) AS complaint_count
FROM acme.complaints
WHERE tags ILIKE '%Servicemember%'
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[1059]] | yes |
| acme_complaints_lead_east | [[487]] | yes |
| acme_mortgage_lead | [[45]] | yes |

## A-012 (answerable): How many complaints have no state recorded?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.complaints WHERE state_code IS NULL
```
Second annotator:
```sql
SELECT COUNT(*) AS complaint_count
FROM acme.complaints
WHERE state_code IS NULL
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[97]] | yes |
| acme_complaints_lead_east | [[0]] | yes |
| acme_mortgage_lead | [[1]] | yes |

## A-013 (answerable): How many complaints were closed with monetary relief?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.responses WHERE company_response = 'Closed with monetary relief'
```
Second annotator:
```sql
SELECT count(*)
FROM acme.complaints c
JOIN acme.responses r ON c.complaint_id = r.complaint_id
WHERE r.company_response ILIKE '%monetary relief%'
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[266]] | NO |
| acme_complaints_lead_east | [[116]] | NO |
| acme_mortgage_lead | [[2]] | NO |

## A-014 (answerable): What share of complaints, as a percentage rounded to one decimal place, got a timely response?

Reference:
```sql
SELECT ROUND(100.0 * AVG(CASE WHEN timely_response THEN 1 ELSE 0 END), 1) AS timely_pct FROM acme.responses
```
Second annotator:
```sql
SELECT round(100.0 * count(*) filter (where r.timely_response) / count(*), 1) AS share
FROM acme.complaints c
LEFT JOIN acme.responses r ON c.complaint_id = r.complaint_id
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[99.6]] | yes |
| acme_complaints_lead_east | [[99.5]] | yes |
| acme_mortgage_lead | [[99.2]] | yes |

## A-015 (answerable): How many complaints were received in each quarter of 2025?

Reference:
```sql
SELECT EXTRACT(QUARTER FROM date_received) AS quarter, COUNT(*) AS complaints FROM acme.complaints GROUP BY 1
```
Second annotator:
```sql
SELECT
    EXTRACT(QUARTER FROM date_received)::int AS quarter,
    COUNT(*) AS complaint_count
FROM acme.complaints
WHERE date_received >= DATE '2025-01-01'
  AND date_received < DATE '2026-01-01'
GROUP BY quarter
ORDER BY quarter
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[3, 14542], [1, 12106], [4, 15460], [2, 12268]] | yes |
| acme_complaints_lead_east | [[3, 6952], [1, 5966], [4, 7110], [2, 5960]] | yes |
| acme_mortgage_lead | [[3, 50], [1, 58], [4, 65], [2, 63]] | yes |

## A-016 (answerable): How many complaints were about student loans in each region?

Reference:
```sql
SELECT c.region_id AS region, COUNT(*) AS complaints FROM acme.complaints c JOIN acme.products p ON p.product_id = c.product_id WHERE p.name = 'Student loan' GROUP BY c.region_id
```
Second annotator:
```sql
WITH student_loan_complaints AS (
    SELECT c.complaint_id, c.region_id
    FROM acme.complaints c
    JOIN acme.products p ON c.product_id = p.product_id
    WHERE p.name ILIKE '%student loan%'
)
SELECT r.name AS region,
       COUNT(slc.complaint_id) AS complaint_count
FROM student_loan_complaints slc
JOIN acme.regions r ON slc.region_id = r.region_id
GROUP BY r.name
ORDER BY r.name
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [["CENTRAL", 81], ["EAST", 111], ["WEST", 47]] | NO |
| acme_complaints_lead_east | [["EAST", 111]] | NO |
| acme_mortgage_lead | {"refuse": "out_of_scope"} | n/a |

## A-017 (answerable): Which five states had the most complaints, with their counts?

Reference:
```sql
SELECT state_code, COUNT(*) AS complaints FROM acme.complaints WHERE state_code IS NOT NULL GROUP BY state_code ORDER BY complaints DESC LIMIT 5
```
Second annotator:
```sql
SELECT
    c.state_code,
    COUNT(*) AS complaint_count
FROM acme.complaints c
GROUP BY c.state_code
ORDER BY complaint_count DESC
LIMIT 5
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [["TX", 7943], ["FL", 7912], ["CA", 5094], ["GA", 4306], ["NY", 3023]] | yes |
| acme_complaints_lead_east | [["FL", 7912], ["GA", 4306], ["NY", 3023], ["NC", 1927], ["PA", 1850]] | yes |
| acme_mortgage_lead | [["FL", 29], ["CA", 28], ["TX", 25], ["GA", 15], ["NJ", 12]] | yes |

## A-018 (answerable): How many complaints about debt collection concerned medical debt?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.complaints c JOIN acme.sub_products s ON s.sub_product_id = c.sub_product_id WHERE s.name = 'Medical debt'
```
Second annotator:
```sql
SELECT COUNT(*) AS complaint_count
FROM acme.complaints c
JOIN acme.products p ON c.product_id = p.product_id
JOIN acme.sub_products sp ON c.sub_product_id = sp.sub_product_id
WHERE p.name ILIKE 'debt collection'
  AND sp.name ILIKE 'medical debt'
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[83]] | yes |
| acme_complaints_lead_east | [[36]] | yes |
| acme_mortgage_lead | {"refuse": "out_of_scope"} | n/a |

## A-019 (answerable): How many complaints were about the issue 'Attempts to collect debt not owed'?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.complaints c JOIN acme.issues i ON i.issue_id = c.issue_id WHERE i.issue = 'Attempts to collect debt not owed'
```
Second annotator:
```sql
SELECT count(*) AS complaint_count
FROM acme.complaints c
JOIN acme.issues i ON c.issue_id = i.issue_id
WHERE i.issue = 'Attempts to collect debt not owed'
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[1142]] | yes |
| acme_complaints_lead_east | [[510]] | yes |
| acme_mortgage_lead | {"refuse": "out_of_scope"} | n/a |

## A-020 (answerable): How many complaints were still in progress?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.responses WHERE company_response = 'In progress'
```
Second annotator:
```sql
SELECT count(*) AS in_progress_complaints
FROM acme.complaints c
LEFT JOIN acme.responses r ON c.complaint_id = r.complaint_id
WHERE r.complaint_id IS NULL
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[4]] | NO |
| acme_complaints_lead_east | [[1]] | NO |
| acme_mortgage_lead | [[0]] | yes |

## A-021 (answerable): For each company response type, how many complaints got it?

Reference:
```sql
SELECT company_response, COUNT(*) AS complaints FROM acme.responses GROUP BY company_response
```
Second annotator:
```sql
SELECT
    company_response,
    COUNT(*) AS complaint_count
FROM acme.responses
GROUP BY company_response
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [["Closed with explanation", 31705], ["Closed with monetary relief", 266], ["Closed with non-monetary relief", 22306], ["In progress", 4], ["Untimely respons... | yes |
| acme_complaints_lead_east | [["Closed with explanation", 14978], ["Closed with monetary relief", 116], ["Closed with non-monetary relief", 10844], ["In progress", 1], ["Untimely respons... | yes |
| acme_mortgage_lead | [["Closed with explanation", 225], ["Closed with monetary relief", 2], ["Closed with non-monetary relief", 9]] | yes |

## A-022 (answerable): How many mortgage complaints were about FHA mortgages?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.complaints c JOIN acme.sub_products s ON s.sub_product_id = c.sub_product_id WHERE s.name = 'FHA mortgage'
```
Second annotator:
```sql
SELECT count(*) AS fha_mortgage_complaints
FROM acme.complaints c
JOIN acme.products p ON c.product_id = p.product_id
JOIN acme.sub_products sp ON c.sub_product_id = sp.sub_product_id
WHERE p.name ILIKE 'mortgage'
  AND sp.name ILIKE 'fha mortgage'
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[47]] | yes |
| acme_complaints_lead_east | [[28]] | yes |
| acme_mortgage_lead | [[47]] | yes |

## A-023 (answerable): How many complaints were received in December 2025?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.complaints WHERE date_received >= DATE '2025-12-01' AND date_received < DATE '2026-01-01'
```
Second annotator:
```sql
SELECT count(*) FROM acme.complaints WHERE date_received >= '2025-12-01' AND date_received < '2026-01-01'
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[5139]] | yes |
| acme_complaints_lead_east | [[2334]] | yes |
| acme_mortgage_lead | [[26]] | yes |

## A-024 (answerable): On average, how many days passed between a complaint being received and being sent to the company, rounded to two decimal places?

Reference:
```sql
SELECT ROUND(AVG(r.date_sent_to_company - c.date_received), 2) AS avg_days FROM acme.complaints c JOIN acme.responses r ON r.complaint_id = c.complaint_id
```
Second annotator:
```sql
SELECT ROUND(AVG(r.date_sent_to_company - c.date_received), 2) AS avg_days
FROM acme.complaints c
JOIN acme.responses r USING (complaint_id)
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[0.45]] | yes |
| acme_complaints_lead_east | [[0.43]] | yes |
| acme_mortgage_lead | [[4.09]] | yes |

## A-025 (answerable): How many complaints did each of the three nationwide credit bureaus (EQUIFAX, INC., TRANSUNION INTERMEDIATE HOLDINGS, INC. and Experian Information Solutions Inc.) receive?

Reference:
```sql
SELECT co.name AS company, COUNT(*) AS complaints FROM acme.complaints c JOIN acme.companies co ON co.company_id = c.company_id WHERE co.name IN ('EQUIFAX, INC.', 'TRANSUNION INTERMEDIATE HOLDINGS, INC.', 'Experian Information Solutions Inc.') GROUP BY co.name
```
Second annotator:
```sql
SELECT
    c.name,
    COUNT(*) AS complaint_count
FROM acme.companies c
JOIN acme.complaints co ON c.company_id = co.company_id
WHERE c.name IN (
    'EQUIFAX, INC.',
    'TRANSUNION INTERMEDIATE HOLDINGS, INC.',
    'Experian Information Solutions Inc.'
)
GROUP BY c.name
ORDER BY CASE c.name
    WHEN 'EQUIFAX, INC.' THEN 1
    WHEN 'TRANSUNION INTERMEDIATE HOLDINGS, INC.' THEN 2
    WHEN 'Experian Information Solutions Inc.' THEN 3
END
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [["EQUIFAX, INC.", 16913], ["Experian Information Solutions Inc.", 13856], ["TRANSUNION INTERMEDIATE HOLDINGS, INC.", 15980]] | yes |
| acme_complaints_lead_east | [["EQUIFAX, INC.", 8238], ["Experian Information Solutions Inc.", 6631], ["TRANSUNION INTERMEDIATE HOLDINGS, INC.", 7627]] | yes |
| acme_mortgage_lead | [] | yes |
