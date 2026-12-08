# Batch answerable-2: review

25 questions, 18 agree, 7 to adjudicate: A-026, A-033, A-039, A-042, A-044, A-049, A-050.

## A-026 (answerable): How many complaints about checking accounts were received?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.complaints c JOIN acme.sub_products s ON s.sub_product_id = c.sub_product_id WHERE s.name = 'Checking account'
```
Second annotator:
```sql
SELECT COUNT(*) AS complaint_count
FROM acme.complaints c
JOIN acme.products p ON c.product_id = p.product_id
WHERE p.name ILIKE 'checking account'
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[636]] | NO |
| acme_complaints_lead_east | [[279]] | NO |
| acme_mortgage_lead | {"refuse": "out_of_scope"} | n/a |

## A-027 (answerable): Which three companies received the most debt collection complaints, with their counts?

Reference:
```sql
SELECT co.name AS company, COUNT(*) AS complaints FROM acme.complaints c JOIN acme.products p ON p.product_id = c.product_id JOIN acme.companies co ON co.company_id = c.company_id WHERE p.name = 'Debt collection' GROUP BY co.name ORDER BY complaints DESC, co.name LIMIT 3
```
Second annotator:
```sql
WITH debt_complaints AS (
    SELECT c.company_id
    FROM acme.complaints c
    JOIN acme.products p ON c.product_id = p.product_id
    WHERE p.name = 'Debt collection'
)
SELECT comp.name AS company, COUNT(*) AS complaint_count
FROM debt_complaints dc
JOIN acme.companies comp ON dc.company_id = comp.company_id
GROUP BY comp.name
ORDER BY complaint_count DESC
LIMIT 3
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [["EQUIFAX, INC.", 270], ["TRANSUNION INTERMEDIATE HOLDINGS, INC.", 240], ["Experian Information Solutions Inc.", 201]] | yes |
| acme_complaints_lead_east | [["EQUIFAX, INC.", 119], ["TRANSUNION INTERMEDIATE HOLDINGS, INC.", 101], ["Resurgent Capital Services L.P.", 86]] | yes |
| acme_mortgage_lead | {"refuse": "out_of_scope"} | n/a |

## A-028 (answerable): How many mortgage complaints got a timely response?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.complaints c JOIN acme.products p ON p.product_id = c.product_id JOIN acme.responses r ON r.complaint_id = c.complaint_id WHERE p.name = 'Mortgage' AND r.timely_response
```
Second annotator:
```sql
SELECT COUNT(DISTINCT c.complaint_id) AS timely_mortgage_complaints
FROM acme.complaints c
JOIN acme.products p ON c.product_id = p.product_id
JOIN acme.responses r ON c.complaint_id = r.complaint_id
WHERE p.name ILIKE 'mortgage'
  AND r.timely_response = true
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[234]] | yes |
| acme_complaints_lead_east | [[104]] | yes |
| acme_mortgage_lead | [[234]] | yes |

## A-029 (answerable): How many complaints received an untimely response?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.responses WHERE NOT timely_response
```
Second annotator:
```sql
SELECT COUNT(DISTINCT complaint_id) AS untimely_response_count FROM acme.responses WHERE timely_response = false
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[227]] | yes |
| acme_complaints_lead_east | [[119]] | yes |
| acme_mortgage_lead | [[2]] | yes |

## A-030 (answerable): How many complaints were received in the first half of 2025?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.complaints WHERE date_received < DATE '2025-07-01'
```
Second annotator:
```sql
SELECT count(*) AS complaint_count
FROM acme.complaints
WHERE date_received >= DATE '2025-01-01' AND date_received <= DATE '2025-06-30'
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[24374]] | yes |
| acme_complaints_lead_east | [[11926]] | yes |
| acme_mortgage_lead | [[121]] | yes |

## A-031 (answerable): How many complaints came from each state in the West region?

Reference:
```sql
SELECT c.state_code, COUNT(*) AS complaints FROM acme.complaints c WHERE c.region_id = 'WEST' GROUP BY c.state_code
```
Second annotator:
```sql
WITH cleaned_complaints AS (
    SELECT trim(state_code) AS state_code
    FROM acme.complaints
),
state_region AS (
    SELECT s.state_code, r.name AS region_name
    FROM acme.states s
    JOIN acme.regions r ON s.region_id = r.region_id
)
SELECT c.state_code, COUNT(*) AS complaint_count
FROM cleaned_complaints c
JOIN state_region sr ON c.state_code = sr.state_code
WHERE sr.region_name ILIKE 'west'
GROUP BY c.state_code
ORDER BY c.state_code
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [["CA", 5094], ["OR", 118], ["NV", 690], ["HI", 81], ["NM", 94], ["ID", 34], ["AK", 20], ["WY", 16], ["MT", 15], ["WA", 419], ["UT", 159], ["CO", 346], ["AZ"... | yes |
| acme_complaints_lead_east | {"refuse": "out_of_scope"} | n/a |
| acme_mortgage_lead | [["CA", 28], ["OR", 1], ["NV", 1], ["NM", 2], ["WY", 1], ["WA", 7], ["UT", 3], ["CO", 6], ["AZ", 4]] | yes |

## A-032 (answerable): How many complaints about vehicle loans or leases were about repossession?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.complaints c JOIN acme.issues i ON i.issue_id = c.issue_id JOIN acme.products p ON p.product_id = c.product_id WHERE p.name = 'Vehicle loan or lease' AND i.issue = 'Repossession'
```
Second annotator:
```sql
WITH vehicle_product AS (
    SELECT product_id
    FROM acme.products
    WHERE name ILIKE 'vehicle loan or lease'
),
repossession_issue AS (
    SELECT issue_id
    FROM acme.issues
    WHERE issue ILIKE 'repossession'
)
SELECT COUNT(*) AS complaint_count
FROM acme.complaints c
JOIN vehicle_product vp ON c.product_id = vp.product_id
JOIN repossession_issue ri ON c.issue_id = ri.issue_id
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[53]] | yes |
| acme_complaints_lead_east | [[30]] | yes |
| acme_mortgage_lead | {"refuse": "out_of_scope"} | n/a |

## A-033 (answerable): How many complaints did CAPITAL ONE FINANCIAL CORPORATION receive about credit cards?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.complaints c JOIN acme.companies co ON co.company_id = c.company_id JOIN acme.products p ON p.product_id = c.product_id WHERE co.name = 'CAPITAL ONE FINANCIAL CORPORATION' AND p.name = 'Credit card'
```
Second annotator:
```sql
SELECT count(*)
FROM acme.complaints c
JOIN acme.companies co ON c.company_id = co.company_id
JOIN acme.products p ON c.product_id = p.product_id
WHERE co.name = 'CAPITAL ONE FINANCIAL CORPORATION'
  AND p.name = 'credit cards'
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[94]] | NO |
| acme_complaints_lead_east | [[37]] | NO |
| acme_mortgage_lead | {"refuse": "out_of_scope"} | n/a |

## A-034 (answerable): How many complaints were submitted through each channel?

Reference:
```sql
SELECT submitted_via, COUNT(*) AS complaints FROM acme.complaints GROUP BY submitted_via
```
Second annotator:
```sql
SELECT
    submitted_via,
    COUNT(*) AS complaint_count
FROM acme.complaints
GROUP BY submitted_via
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [["Postal mail", 73], ["Referral", 119], ["Web", 54032], ["Phone", 152]] | yes |
| acme_complaints_lead_east | [["Postal mail", 22], ["Referral", 66], ["Web", 25849], ["Phone", 51]] | yes |
| acme_mortgage_lead | [["Postal mail", 3], ["Referral", 13], ["Web", 211], ["Phone", 9]] | yes |

## A-035 (answerable): What percentage of credit card complaints were closed with explanation, rounded to one decimal place?

Reference:
```sql
SELECT ROUND(100.0 * AVG(CASE WHEN r.company_response = 'Closed with explanation' THEN 1 ELSE 0 END), 1) AS pct FROM acme.complaints c JOIN acme.products p ON p.product_id = c.product_id JOIN acme.responses r ON r.complaint_id = c.complaint_id WHERE p.name = 'Credit card'
```
Second annotator:
```sql
WITH credit_card_complaints AS (
    SELECT c.complaint_id
    FROM acme.complaints c
    JOIN acme.products p ON c.product_id = p.product_id
    WHERE p.name ILIKE 'credit card'
),
closed_with_explanation AS (
    SELECT c.complaint_id
    FROM credit_card_complaints c
    JOIN acme.responses r ON c.complaint_id = r.complaint_id
    WHERE r.company_response = 'Closed with explanation'
)
SELECT round(100.0 * count(cwe.complaint_id) / count(ccc.complaint_id), 1) AS percentage
FROM credit_card_complaints ccc
LEFT JOIN closed_with_explanation cwe ON ccc.complaint_id = cwe.complaint_id
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[65.4]] | yes |
| acme_complaints_lead_east | [[65]] | yes |
| acme_mortgage_lead | {"refuse": "out_of_scope"} | n/a |

## A-036 (answerable): How many distinct issues were complained about for mortgages?

Reference:
```sql
SELECT COUNT(DISTINCT i.issue) AS issues FROM acme.complaints c JOIN acme.issues i ON i.issue_id = c.issue_id JOIN acme.products p ON p.product_id = c.product_id WHERE p.name = 'Mortgage'
```
Second annotator:
```sql
SELECT COUNT(DISTINCT i.issue) AS distinct_issue_count
FROM acme.issues i
JOIN acme.complaints c ON i.issue_id = c.issue_id
JOIN acme.products p ON c.product_id = p.product_id
WHERE p.name ILIKE 'mortgage%'
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[8]] | yes |
| acme_complaints_lead_east | [[7]] | yes |
| acme_mortgage_lead | [[8]] | yes |

## A-037 (answerable): Which issue was most common among mortgage complaints?

Reference:
```sql
SELECT i.issue FROM acme.complaints c JOIN acme.issues i ON i.issue_id = c.issue_id JOIN acme.products p ON p.product_id = c.product_id WHERE p.name = 'Mortgage' GROUP BY i.issue ORDER BY COUNT(*) DESC LIMIT 1
```
Second annotator:
```sql
WITH mortgage_complaints AS (
    SELECT c.issue_id
    FROM acme.complaints c
    JOIN acme.products p ON c.product_id = p.product_id
    WHERE p.name ILIKE '%mortgage%'
)
SELECT i.issue
FROM mortgage_complaints mc
JOIN acme.issues i ON mc.issue_id = i.issue_id
GROUP BY i.issue
ORDER BY COUNT(*) DESC
LIMIT 1
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [["Trouble during payment process"]] | yes |
| acme_complaints_lead_east | [["Trouble during payment process"]] | yes |
| acme_mortgage_lead | [["Trouble during payment process"]] | yes |

## A-038 (answerable): How many complaints were received on weekends?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.complaints WHERE EXTRACT(ISODOW FROM date_received) IN (6, 7)
```
Second annotator:
```sql
SELECT count(*) AS weekend_complaints_count
FROM acme.complaints
WHERE EXTRACT(DOW FROM date_received) IN (0, 6)
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[7451]] | yes |
| acme_complaints_lead_east | [[3608]] | yes |
| acme_mortgage_lead | [[32]] | yes |

## A-039 (answerable): How many complaints came from Florida, California and New York, each?

Reference:
```sql
SELECT state_code, COUNT(*) AS complaints FROM acme.complaints WHERE state_code IN ('FL', 'CA', 'NY') GROUP BY state_code
```
Second annotator:
```sql
SELECT
    COUNT(*) FILTER (WHERE state_code = 'Florida') AS florida_complaints,
    COUNT(*) FILTER (WHERE state_code = 'California') AS california_complaints,
    COUNT(*) FILTER (WHERE state_code = 'New York') AS new_york_complaints
FROM acme.complaints
WHERE state_code IN ('Florida', 'California', 'New York')
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [["CA", 5094], ["NY", 3023], ["FL", 7912]] | NO |
| acme_complaints_lead_east | {"refuse": "out_of_scope"} | n/a |
| acme_mortgage_lead | [["CA", 28], ["NY", 9], ["FL", 29]] | NO |

## A-040 (answerable): How many complaints were tagged Older American, alone or with Servicemember?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.complaints WHERE tags LIKE '%Older American%'
```
Second annotator:
```sql
SELECT count(*) AS complaint_count
FROM acme.complaints
WHERE tags ILIKE '%Older American%'
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[395]] | yes |
| acme_complaints_lead_east | [[171]] | yes |
| acme_mortgage_lead | [[38]] | yes |

## A-041 (answerable): How many complaints about money transfers or virtual currency were about fraud or scams?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.complaints c JOIN acme.issues i ON i.issue_id = c.issue_id JOIN acme.products p ON p.product_id = c.product_id WHERE p.name = 'Money transfer, virtual currency, or money service' AND i.issue = 'Fraud or scam'
```
Second annotator:
```sql
WITH cleaned_products AS (
    SELECT product_id, trim(name) AS product_name
    FROM acme.products
),
cleaned_issues AS (
    SELECT issue_id, trim(issue) AS issue_text, trim(sub_issue) AS sub_issue_text
    FROM acme.issues
),
filtered_complaints AS (
    SELECT c.complaint_id
    FROM acme.complaints c
    JOIN cleaned_products p ON c.product_id = p.product_id
    JOIN cleaned_issues i ON c.issue_id = i.issue_id
    WHERE (p.product_name ILIKE 'money transfer%' OR p.product_name ILIKE 'virtual currency%')
      AND (i.issue_text ILIKE '%fraud%' OR i.issue_text ILIKE '%scam%'
           OR i.sub_issue_text ILIKE '%fraud%' OR i.sub_issue_text ILIKE '%scam%')
)
SELECT COUNT(*) AS complaint_count
FROM filtered_complaints
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[120]] | yes |
| acme_complaints_lead_east | [[54]] | yes |
| acme_mortgage_lead | {"refuse": "out_of_scope"} | n/a |

## A-042 (answerable): Which month of 2025 had the most complaints?

Reference:
```sql
SELECT EXTRACT(MONTH FROM date_received) AS month FROM acme.complaints GROUP BY 1 ORDER BY COUNT(*) DESC LIMIT 1
```
Second annotator:
```sql
SELECT
    EXTRACT(MONTH FROM date_received)::int AS month,
    COUNT(*) AS complaint_count
FROM acme.complaints
WHERE date_received >= DATE '2025-01-01'
  AND date_received < DATE '2026-01-01'
GROUP BY month
ORDER BY complaint_count DESC, month
LIMIT 1
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[10]] | NO |
| acme_complaints_lead_east | [[10]] | NO |
| acme_mortgage_lead | [[1]] | NO |

## A-043 (answerable): How many complaints were about payday, title or personal loans?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.complaints c JOIN acme.products p ON p.product_id = c.product_id WHERE p.name = 'Payday loan, title loan, personal loan, or advance loan'
```
Second annotator:
```sql
SELECT count(*) AS complaint_count
FROM acme.complaints c
JOIN acme.products p ON c.product_id = p.product_id
WHERE p.name ILIKE '%payday loan%'
   OR p.name ILIKE '%title loan%'
   OR p.name ILIKE '%personal loan%'
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[125]] | yes |
| acme_complaints_lead_east | [[53]] | yes |
| acme_mortgage_lead | {"refuse": "out_of_scope"} | n/a |

## A-044 (answerable): How many complaints about credit reporting were about incorrect information on the report?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.complaints c JOIN acme.issues i ON i.issue_id = c.issue_id JOIN acme.products p ON p.product_id = c.product_id WHERE p.name = 'Credit reporting or other personal consumer reports' AND i.issue = 'Incorrect information on your report'
```
Second annotator:
```sql
SELECT COUNT(*) AS complaint_count
FROM acme.complaints c
JOIN acme.products p ON c.product_id = p.product_id
JOIN acme.issues i ON c.issue_id = i.issue_id
WHERE p.name = 'credit reporting'
  AND i.issue = 'incorrect information on the report'
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[28155]] | NO |
| acme_complaints_lead_east | [[13858]] | NO |
| acme_mortgage_lead | {"refuse": "out_of_scope"} | n/a |

## A-045 (answerable): How many complaints were received per product, for products with fewer than 100 complaints?

Reference:
```sql
SELECT p.name AS product, COUNT(*) AS complaints FROM acme.complaints c JOIN acme.products p ON p.product_id = c.product_id GROUP BY p.name HAVING COUNT(*) < 100
```
Second annotator:
```sql
SELECT p.name AS product_name, COUNT(c.complaint_id) AS complaint_count
FROM acme.complaints c
JOIN acme.products p ON c.product_id = p.product_id
GROUP BY p.name
HAVING COUNT(c.complaint_id) < 100
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [["Debt or credit management", 46], ["Prepaid card", 69]] | yes |
| acme_complaints_lead_east | [["Debt or credit management", 20], ["Payday loan, title loan, personal loan, or advance loan", 53], ["Prepaid card", 29], ["Vehicle loan or lease", 91]] | yes |
| acme_mortgage_lead | [] | yes |

## A-046 (answerable): How many complaints came from the Central region?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.complaints WHERE region_id = 'CENTRAL'
```
Second annotator:
```sql
SELECT count(*) AS complaint_count
FROM acme.complaints c
JOIN acme.regions r ON c.region_id = r.region_id
WHERE r.name = 'Central'
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[20114]] | yes |
| acme_complaints_lead_east | {"refuse": "out_of_scope"} | n/a |
| acme_mortgage_lead | [[77]] | yes |

## A-047 (answerable): How many complaints sent to companies on the day they were received?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.complaints c JOIN acme.responses r ON r.complaint_id = c.complaint_id WHERE r.date_sent_to_company = c.date_received
```
Second annotator:
```sql
SELECT count(*)
FROM acme.complaints c
JOIN acme.responses r ON r.complaint_id = c.complaint_id
WHERE r.date_sent_to_company = c.date_received
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[51957]] | yes |
| acme_complaints_lead_east | [[24845]] | yes |
| acme_mortgage_lead | [[196]] | yes |

## A-048 (answerable): How many companies received exactly one complaint?

Reference:
```sql
SELECT COUNT(*) AS companies FROM (SELECT company_id FROM acme.complaints GROUP BY company_id HAVING COUNT(*) = 1) AS t
```
Second annotator:
```sql
SELECT COUNT(*) AS company_count
FROM (
    SELECT company_id
    FROM acme.complaints
    GROUP BY company_id
    HAVING COUNT(*) = 1
) sub
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[345]] | yes |
| acme_complaints_lead_east | [[232]] | yes |
| acme_mortgage_lead | [[42]] | yes |

## A-049 (answerable): How many complaints did JPMORGAN CHASE & CO. receive in each quarter?

Reference:
```sql
SELECT EXTRACT(QUARTER FROM c.date_received) AS quarter, COUNT(*) AS complaints FROM acme.complaints c JOIN acme.companies co ON co.company_id = c.company_id WHERE co.name = 'JPMORGAN CHASE & CO.' GROUP BY 1
```
Second annotator:
```sql
SELECT date_trunc('quarter', c.date_received) AS quarter, COUNT(*) AS complaint_count
FROM acme.complaints c
JOIN acme.companies co ON c.company_id = co.company_id
WHERE co.name = 'JPMORGAN CHASE & CO.'
GROUP BY date_trunc('quarter', c.date_received)
ORDER BY quarter
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[1, 63], [2, 53], [3, 53], [4, 64]] | NO |
| acme_complaints_lead_east | [[1, 20], [2, 20], [3, 22], [4, 25]] | NO |
| acme_mortgage_lead | [[1, 4], [2, 1], [3, 2], [4, 4]] | NO |

## A-050 (answerable): How many complaints about student loans concerned private student loans?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.complaints c JOIN acme.sub_products s ON s.sub_product_id = c.sub_product_id JOIN acme.products p ON p.product_id = c.product_id WHERE p.name = 'Student loan' AND s.name = 'Private student loan'
```
Second annotator:
```sql
SELECT COUNT(*) AS complaint_count
FROM acme.complaints c
JOIN acme.products p ON c.product_id = p.product_id
JOIN acme.sub_products sp ON c.sub_product_id = sp.sub_product_id
WHERE p.name ILIKE 'student loans'
  AND sp.name ILIKE 'private student loans'
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[49]] | NO |
| acme_complaints_lead_east | [[21]] | NO |
| acme_mortgage_lead | {"refuse": "out_of_scope"} | n/a |
