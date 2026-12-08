# Batch answerable-3: review

25 questions, 21 agree, 4 to adjudicate: A-051, A-054, A-066, A-072.

## A-051 (answerable): How many mortgage complaints were received in each region?

Reference:
```sql
SELECT c.region_id AS region, COUNT(*) AS complaints FROM acme.complaints c JOIN acme.products p ON p.product_id = c.product_id WHERE p.name = 'Mortgage' GROUP BY c.region_id
```
Second annotator:
```sql
SELECT
    r.name AS region,
    COUNT(*) AS complaint_count
FROM acme.complaints c
JOIN acme.products p ON c.product_id = p.product_id
JOIN acme.regions r ON c.region_id = r.region_id
WHERE p.name = 'mortgage'
GROUP BY r.name
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [["CENTRAL", 77], ["EAST", 105], ["OTHER", 1], ["WEST", 53]] | NO |
| acme_complaints_lead_east | [["EAST", 105]] | NO |
| acme_mortgage_lead | [["CENTRAL", 77], ["EAST", 105], ["OTHER", 1], ["WEST", 53]] | NO |

## A-052 (answerable): How many mortgage complaints were about conventional home mortgages?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.complaints c JOIN acme.sub_products s ON s.sub_product_id = c.sub_product_id WHERE s.name = 'Conventional home mortgage'
```
Second annotator:
```sql
SELECT COUNT(*) AS mortgage_conventional_count
FROM acme.complaints c
JOIN acme.products p ON c.product_id = p.product_id
JOIN acme.sub_products sp ON c.sub_product_id = sp.sub_product_id
WHERE p.name ILIKE 'mortgage'
  AND sp.name ILIKE 'conventional home mortgage%'
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[122]] | yes |
| acme_complaints_lead_east | [[50]] | yes |
| acme_mortgage_lead | [[122]] | yes |

## A-053 (answerable): How many mortgage complaints were about trouble during the payment process?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.complaints c JOIN acme.issues i ON i.issue_id = c.issue_id JOIN acme.products p ON p.product_id = c.product_id WHERE p.name = 'Mortgage' AND i.issue = 'Trouble during payment process'
```
Second annotator:
```sql
SELECT COUNT(DISTINCT c.complaint_id) AS mortgage_payment_process_complaints
FROM acme.complaints c
JOIN acme.products p ON c.product_id = p.product_id
JOIN acme.issues i ON c.issue_id = i.issue_id
WHERE p.name ILIKE 'mortgage'
  AND i.issue ILIKE '%trouble%payment%process%'
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[128]] | yes |
| acme_complaints_lead_east | [[56]] | yes |
| acme_mortgage_lead | [[128]] | yes |

## A-054 (answerable): How many mortgage complaints were received in each quarter?

Reference:
```sql
SELECT EXTRACT(QUARTER FROM c.date_received) AS quarter, COUNT(*) AS complaints FROM acme.complaints c JOIN acme.products p ON p.product_id = c.product_id WHERE p.name = 'Mortgage' GROUP BY 1
```
Second annotator:
```sql
WITH mortgage_product AS (
    SELECT product_id
    FROM acme.products
    WHERE name ILIKE 'mortgage'
)
SELECT date_trunc('quarter', c.date_received) AS quarter,
       COUNT(*) AS complaint_count
FROM acme.complaints c
JOIN mortgage_product mp ON c.product_id = mp.product_id
GROUP BY date_trunc('quarter', c.date_received)
ORDER BY quarter
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[1, 58], [2, 63], [3, 50], [4, 65]] | NO |
| acme_complaints_lead_east | [[1, 26], [2, 33], [3, 25], [4, 21]] | NO |
| acme_mortgage_lead | [[1, 58], [2, 63], [3, 50], [4, 65]] | NO |

## A-055 (answerable): Which company received the most mortgage complaints?

Reference:
```sql
SELECT co.name AS company FROM acme.complaints c JOIN acme.companies co ON co.company_id = c.company_id JOIN acme.products p ON p.product_id = c.product_id WHERE p.name = 'Mortgage' GROUP BY co.name ORDER BY COUNT(*) DESC, co.name LIMIT 1
```
Second annotator:
```sql
WITH company_mortgage_counts AS (
    SELECT c.name AS company_name, COUNT(*) AS cnt
    FROM acme.companies c
    CROSS JOIN LATERAL (
        SELECT product_id
        FROM acme.products
        WHERE name ILIKE 'mortgage'
    ) mp
    JOIN acme.complaints co
        ON co.company_id = c.company_id
        AND co.product_id = mp.product_id
    GROUP BY c.name
),
ranked AS (
    SELECT company_name, cnt,
           ROW_NUMBER() OVER (ORDER BY cnt DESC) AS rn
    FROM company_mortgage_counts
)
SELECT company_name
FROM ranked
WHERE rn = 1
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [["Shellpoint Partners, LLC"]] | yes |
| acme_complaints_lead_east | [["Mr. Cooper Group Inc."]] | yes |
| acme_mortgage_lead | [["Shellpoint Partners, LLC"]] | yes |

## A-056 (answerable): How many mortgage complaints were closed with monetary relief?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.complaints c JOIN acme.products p ON p.product_id = c.product_id JOIN acme.responses r ON r.complaint_id = c.complaint_id WHERE p.name = 'Mortgage' AND r.company_response = 'Closed with monetary relief'
```
Second annotator:
```sql
SELECT COUNT(DISTINCT c.complaint_id) AS mortgage_complaints_closed_with_monetary_relief
FROM acme.complaints c
JOIN acme.products p ON c.product_id = p.product_id
JOIN acme.responses r ON c.complaint_id = r.complaint_id
WHERE p.name = 'Mortgage'
  AND r.company_response = 'Closed with monetary relief'
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[2]] | yes |
| acme_complaints_lead_east | [[2]] | yes |
| acme_mortgage_lead | [[2]] | yes |

## A-057 (answerable): How many mortgage complaints came from servicemembers, including older servicemembers?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.complaints c JOIN acme.products p ON p.product_id = c.product_id WHERE p.name = 'Mortgage' AND c.tags LIKE '%Servicemember%'
```
Second annotator:
```sql
SELECT count(*) AS mortgage_servicemember_complaints
FROM acme.complaints c
JOIN acme.products p ON c.product_id = p.product_id
WHERE p.name = 'Mortgage'
  AND c.tags ILIKE '%servicemember%'
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[45]] | yes |
| acme_complaints_lead_east | [[15]] | yes |
| acme_mortgage_lead | [[45]] | yes |

## A-058 (answerable): How many VA mortgage complaints were there?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.complaints c JOIN acme.sub_products s ON s.sub_product_id = c.sub_product_id WHERE s.name = 'VA mortgage'
```
Second annotator:
```sql
SELECT count(*) AS va_mortgage_complaints_count
FROM acme.complaints c
JOIN acme.products p ON c.product_id = p.product_id
JOIN acme.sub_products sp ON c.sub_product_id = sp.sub_product_id
WHERE p.name ILIKE '%mortgage%' AND sp.name ILIKE '%va%'
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[29]] | yes |
| acme_complaints_lead_east | [[8]] | yes |
| acme_mortgage_lead | [[29]] | yes |

## A-059 (answerable): How many complaints in the East region were about debt collection?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.complaints c JOIN acme.products p ON p.product_id = c.product_id WHERE c.region_id = 'EAST' AND p.name = 'Debt collection'
```
Second annotator:
```sql
SELECT count(*) AS complaint_count
FROM acme.complaints c
JOIN acme.regions r ON c.region_id = r.region_id
JOIN acme.products p ON c.product_id = p.product_id
WHERE r.name = 'East' AND p.name = 'Debt collection'
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[1263]] | yes |
| acme_complaints_lead_east | [[1263]] | yes |
| acme_mortgage_lead | {"refuse": "out_of_scope"} | n/a |

## A-060 (answerable): How many complaints came from each state in the East region?

Reference:
```sql
SELECT c.state_code, COUNT(*) AS complaints FROM acme.complaints c WHERE c.region_id = 'EAST' GROUP BY c.state_code
```
Second annotator:
```sql
SELECT s.state_code, COUNT(c.complaint_id) AS complaint_count
FROM acme.complaints c
JOIN acme.states s ON c.state_code = s.state_code
JOIN acme.regions r ON s.region_id = r.region_id
WHERE r.name = 'East'
GROUP BY s.state_code
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [["NH", 40], ["NY", 3023], ["DC", 177], ["WV", 62], ["FL", 7912], ["ME", 31], ["CT", 350], ["NC", 1927], ["RI", 137], ["GA", 4306], ["PA", 1850], ["MD", 1288... | yes |
| acme_complaints_lead_east | [["NH", 40], ["NY", 3023], ["DC", 177], ["WV", 62], ["FL", 7912], ["ME", 31], ["CT", 350], ["NC", 1927], ["RI", 137], ["GA", 4306], ["PA", 1850], ["MD", 1288... | yes |
| acme_mortgage_lead | [["NH", 1], ["NY", 9], ["DC", 2], ["FL", 29], ["ME", 1], ["NC", 8], ["CT", 2], ["RI", 1], ["GA", 15], ["PA", 4], ["MD", 7], ["NJ", 12], ["MA", 3], ["SC", 4],... | yes |

## A-061 (answerable): How many complaints came from Georgia?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.complaints WHERE state_code = 'GA'
```
Second annotator:
```sql
SELECT count(*) AS complaint_count FROM acme.complaints WHERE state_code = 'GA'
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[4306]] | yes |
| acme_complaints_lead_east | [[4306]] | yes |
| acme_mortgage_lead | [[15]] | yes |

## A-062 (answerable): How many complaints came from Pennsylvania in the fourth quarter of 2025?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.complaints WHERE state_code = 'PA' AND date_received >= DATE '2025-10-01'
```
Second annotator:
```sql
SELECT count(*) AS complaint_count
FROM acme.complaints
WHERE state_code = 'PA'
  AND date_received >= DATE '2025-10-01'
  AND date_received <= DATE '2025-12-31'
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[466]] | yes |
| acme_complaints_lead_east | [[466]] | yes |
| acme_mortgage_lead | [[2]] | yes |

## A-063 (answerable): How many states have at least one complaint?

Reference:
```sql
SELECT COUNT(DISTINCT state_code) AS states FROM acme.complaints
```
Second annotator:
```sql
SELECT count(DISTINCT state_code) AS state_count FROM acme.complaints WHERE state_code IS NOT NULL
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[58]] | yes |
| acme_complaints_lead_east | [[18]] | yes |
| acme_mortgage_lead | [[42]] | yes |

## A-064 (answerable): What percentage of complaints got non-monetary relief, rounded to one decimal place?

Reference:
```sql
SELECT ROUND(100.0 * AVG(CASE WHEN company_response = 'Closed with non-monetary relief' THEN 1 ELSE 0 END), 1) AS pct FROM acme.responses
```
Second annotator:
```sql
SELECT round(100.0 * COUNT(*) FILTER (WHERE r.company_response ILIKE '%non-monetary relief%') / COUNT(c.complaint_id), 1) AS percentage
FROM acme.complaints c
LEFT JOIN acme.responses r ON c.complaint_id = r.complaint_id
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[41]] | yes |
| acme_complaints_lead_east | [[41.7]] | yes |
| acme_mortgage_lead | [[3.8]] | yes |

## A-065 (answerable): For each product, what percentage of its complaints got a timely response, rounded to one decimal place?

Reference:
```sql
SELECT p.name AS product, ROUND(100.0 * AVG(CASE WHEN r.timely_response THEN 1 ELSE 0 END), 1) AS timely_pct FROM acme.complaints c JOIN acme.products p ON p.product_id = c.product_id JOIN acme.responses r ON r.complaint_id = c.complaint_id GROUP BY p.name
```
Second annotator:
```sql
SELECT
    p.name AS product,
    round(100.0 * count(r.complaint_id) FILTER (WHERE r.timely_response) / count(c.complaint_id), 1) AS percentage
FROM acme.products p
JOIN acme.complaints c ON c.product_id = p.product_id
LEFT JOIN acme.responses r ON r.complaint_id = c.complaint_id
GROUP BY p.name
ORDER BY p.name
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [["Checking or savings account", 99.9], ["Credit card", 99.8], ["Credit reporting or other personal consumer reports", 99.9], ["Debt collection", 96.7], ["De... | yes |
| acme_complaints_lead_east | [["Checking or savings account", 100], ["Credit card", 100], ["Credit reporting or other personal consumer reports", 99.9], ["Debt collection", 96], ["Debt o... | yes |
| acme_mortgage_lead | [["Mortgage", 99.2]] | yes |

## A-066 (answerable): How many complaints with an untimely response were in each region?

Reference:
```sql
SELECT c.region_id AS region, COUNT(*) AS complaints FROM acme.complaints c JOIN acme.responses r ON r.complaint_id = c.complaint_id WHERE NOT r.timely_response GROUP BY c.region_id
```
Second annotator:
```sql
SELECT
    reg.name AS region,
    COUNT(*) AS complaint_count
FROM acme.complaints c
JOIN acme.responses r ON c.complaint_id = r.complaint_id
JOIN acme.regions reg ON c.region_id = reg.region_id
WHERE r.timely_response = false
GROUP BY reg.name
ORDER BY reg.name
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [["CENTRAL", 73], ["EAST", 119], ["OTHER", 1], ["WEST", 34]] | NO |
| acme_complaints_lead_east | [["EAST", 119]] | NO |
| acme_mortgage_lead | [["CENTRAL", 1], ["EAST", 1]] | NO |

## A-067 (answerable): How many complaints were received in the week starting 2025-03-03?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.complaints WHERE date_received >= DATE '2025-03-03' AND date_received < DATE '2025-03-10'
```
Second annotator:
```sql
SELECT count(*) AS complaint_count
FROM acme.complaints
WHERE date_received >= DATE '2025-03-03'
  AND date_received < DATE '2025-03-10'
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[882]] | yes |
| acme_complaints_lead_east | [[463]] | yes |
| acme_mortgage_lead | [[5]] | yes |

## A-068 (answerable): What was the latest date a complaint was received?

Reference:
```sql
SELECT MAX(date_received) AS latest FROM acme.complaints
```
Second annotator:
```sql
SELECT MAX(date_received) FROM acme.complaints
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [["2025-12-31"]] | yes |
| acme_complaints_lead_east | [["2025-12-31"]] | yes |
| acme_mortgage_lead | [["2025-12-30"]] | yes |

## A-069 (answerable): What was the earliest date a complaint was received?

Reference:
```sql
SELECT MIN(date_received) AS earliest FROM acme.complaints
```
Second annotator:
```sql
SELECT min(date_received) AS earliest_date_received FROM acme.complaints
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [["2025-01-01"]] | yes |
| acme_complaints_lead_east | [["2025-01-01"]] | yes |
| acme_mortgage_lead | [["2025-01-02"]] | yes |

## A-070 (answerable): On how many distinct days were complaints received?

Reference:
```sql
SELECT COUNT(DISTINCT date_received) AS days FROM acme.complaints
```
Second annotator:
```sql
SELECT COUNT(DISTINCT date_received) FROM acme.complaints
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[365]] | yes |
| acme_complaints_lead_east | [[365]] | yes |
| acme_mortgage_lead | [[178]] | yes |

## A-071 (answerable): What is the largest number of complaints received on a single day?

Reference:
```sql
SELECT MAX(n) AS complaints FROM (SELECT COUNT(*) AS n FROM acme.complaints GROUP BY date_received) AS d
```
Second annotator:
```sql
SELECT max(daily_count) FROM (SELECT count(*) AS daily_count FROM acme.complaints GROUP BY date_received) AS sub
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[317]] | yes |
| acme_complaints_lead_east | [[150]] | yes |
| acme_mortgage_lead | [[4]] | yes |

## A-072 (answerable): How many complaints about prepaid cards were about gift cards?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.complaints c JOIN acme.sub_products s ON s.sub_product_id = c.sub_product_id JOIN acme.products p ON p.product_id = c.product_id WHERE p.name = 'Prepaid card' AND s.name = 'Gift card'
```
Second annotator:
```sql
SELECT COUNT(*) AS complaint_count
FROM acme.complaints c
JOIN acme.products p ON c.product_id = p.product_id
JOIN acme.sub_products sp ON c.sub_product_id = sp.sub_product_id
WHERE p.name = 'prepaid cards' AND sp.name = 'gift cards'
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[9]] | NO |
| acme_complaints_lead_east | [[4]] | NO |
| acme_mortgage_lead | {"refuse": "out_of_scope"} | n/a |

## A-073 (answerable): How many complaints did Block, Inc. receive?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.complaints c JOIN acme.companies co ON co.company_id = c.company_id WHERE co.name = 'Block, Inc.'
```
Second annotator:
```sql
SELECT COUNT(*) AS complaint_count
FROM acme.complaints c
JOIN acme.companies co ON c.company_id = co.company_id
WHERE co.name = 'Block, Inc.'
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[473]] | yes |
| acme_complaints_lead_east | [[202]] | yes |
| acme_mortgage_lead | [[0]] | yes |

## A-074 (answerable): How many complaints did WELLS FARGO & COMPANY receive, by product?

Reference:
```sql
SELECT p.name AS product, COUNT(*) AS complaints FROM acme.complaints c JOIN acme.companies co ON co.company_id = c.company_id JOIN acme.products p ON p.product_id = c.product_id WHERE co.name = 'WELLS FARGO & COMPANY' GROUP BY p.name
```
Second annotator:
```sql
SELECT p.name AS product, COUNT(c.complaint_id) AS complaint_count
FROM acme.companies co
JOIN acme.complaints c ON c.company_id = co.company_id
JOIN acme.products p ON p.product_id = c.product_id
WHERE co.name = 'WELLS FARGO & COMPANY'
GROUP BY p.name
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [["Checking or savings account", 69], ["Credit card", 28], ["Credit reporting or other personal consumer reports", 49], ["Debt collection", 14], ["Money tran... | yes |
| acme_complaints_lead_east | [["Checking or savings account", 22], ["Credit card", 14], ["Credit reporting or other personal consumer reports", 28], ["Debt collection", 9], ["Money trans... | yes |
| acme_mortgage_lead | [["Mortgage", 11]] | yes |

## A-075 (answerable): How many companies received more than 100 complaints?

Reference:
```sql
SELECT COUNT(*) AS companies FROM (SELECT company_id FROM acme.complaints GROUP BY company_id HAVING COUNT(*) > 100) AS t
```
Second annotator:
```sql
SELECT COUNT(*) AS company_count
FROM (
    SELECT company_id
    FROM acme.complaints
    GROUP BY company_id
    HAVING COUNT(*) > 100
) AS sub
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[19]] | yes |
| acme_complaints_lead_east | [[10]] | yes |
| acme_mortgage_lead | [[0]] | yes |
