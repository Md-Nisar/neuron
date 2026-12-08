# Batch answerable-4: review

25 questions, 16 agree, 9 to adjudicate: A-077, A-080, A-081, A-083, A-085, A-088, A-089, A-091, A-099.

## A-076 (answerable): How many credit card complaints were about fees or interest?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.complaints c JOIN acme.issues i ON i.issue_id = c.issue_id JOIN acme.products p ON p.product_id = c.product_id WHERE p.name = 'Credit card' AND i.issue = 'Fees or interest'
```
Second annotator:
```sql
SELECT COUNT(*) AS complaint_count
FROM acme.complaints c
JOIN acme.products p ON c.product_id = p.product_id
JOIN acme.issues i ON c.issue_id = i.issue_id
WHERE p.name ILIKE 'credit card'
  AND (i.issue ILIKE '%fee%' OR i.issue ILIKE '%interest%')
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[69]] | yes |
| acme_complaints_lead_east | [[32]] | yes |
| acme_mortgage_lead | {"refuse": "out_of_scope"} | n/a |

## A-077 (answerable): How many store credit card complaints were there?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.complaints c JOIN acme.sub_products s ON s.sub_product_id = c.sub_product_id WHERE s.name = 'Store credit card'
```
Second annotator:
```sql
SELECT COUNT(*) AS store_credit_card_complaints
FROM acme.complaints c
JOIN acme.products p ON c.product_id = p.product_id
WHERE p.name ILIKE 'store credit card'
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[77]] | NO |
| acme_complaints_lead_east | [[35]] | NO |
| acme_mortgage_lead | {"refuse": "out_of_scope"} | n/a |

## A-078 (answerable): Which five issues were most common overall, with their counts?

Reference:
```sql
SELECT i.issue, COUNT(*) AS complaints FROM acme.complaints c JOIN acme.issues i ON i.issue_id = c.issue_id GROUP BY i.issue ORDER BY complaints DESC LIMIT 5
```
Second annotator:
```sql
SELECT i.issue, COUNT(c.complaint_id) AS count
FROM acme.complaints c
JOIN acme.issues i ON c.issue_id = i.issue_id
GROUP BY i.issue
ORDER BY count DESC
LIMIT 5
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [["Incorrect information on your report", 28340], ["Improper use of your report", 10952], ["Problem with a company's investigation into an existing problem",... | yes |
| acme_complaints_lead_east | [["Incorrect information on your report", 13955], ["Improper use of your report", 5359], ["Problem with a company's investigation into an existing problem", ... | yes |
| acme_mortgage_lead | [["Trouble during payment process", 128], ["Struggling to pay mortgage", 47], ["Applying for a mortgage or refinancing an existing mortgage", 27], ["Closing ... | yes |

## A-079 (answerable): How many complaints about checking or savings accounts were about closing an account?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.complaints c JOIN acme.issues i ON i.issue_id = c.issue_id JOIN acme.products p ON p.product_id = c.product_id WHERE p.name = 'Checking or savings account' AND i.issue = 'Closing an account'
```
Second annotator:
```sql
WITH relevant_complaints AS (
    SELECT c.complaint_id
    FROM acme.complaints c
    JOIN acme.products p ON c.product_id = p.product_id
    LEFT JOIN acme.sub_products sp ON c.sub_product_id = sp.sub_product_id
    JOIN acme.issues i ON c.issue_id = i.issue_id
    WHERE (p.name ILIKE '%checking%' OR p.name ILIKE '%savings%'
           OR sp.name ILIKE '%checking%' OR sp.name ILIKE '%savings%')
      AND (i.issue ILIKE '%closing an account%' OR i.sub_issue ILIKE '%closing an account%')
)
SELECT COUNT(*) AS complaint_count
FROM relevant_complaints
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[93]] | yes |
| acme_complaints_lead_east | [[48]] | yes |
| acme_mortgage_lead | {"refuse": "out_of_scope"} | n/a |

## A-080 (answerable): How many complaints about debt collection concerned rental debt?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.complaints c JOIN acme.sub_products s ON s.sub_product_id = c.sub_product_id JOIN acme.products p ON p.product_id = c.product_id WHERE p.name = 'Debt collection' AND s.name = 'Rental debt'
```
Second annotator:
```sql
SELECT count(*) AS complaint_count
FROM acme.complaints c
JOIN acme.products p ON c.product_id = p.product_id
JOIN acme.sub_products sp ON c.sub_product_id = sp.sub_product_id
WHERE p.name = 'debt collection'
  AND sp.name = 'rental debt'
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[123]] | NO |
| acme_complaints_lead_east | [[52]] | NO |
| acme_mortgage_lead | {"refuse": "out_of_scope"} | n/a |

## A-081 (answerable): How many complaints were submitted by postal mail in each region?

Reference:
```sql
SELECT region_id AS region, COUNT(*) AS complaints FROM acme.complaints WHERE submitted_via = 'Postal mail' GROUP BY region_id
```
Second annotator:
```sql
SELECT COUNT(c.complaint_id) AS complaint_count,
       r.name AS region
FROM acme.complaints c
JOIN acme.regions r ON c.region_id = r.region_id
WHERE c.submitted_via ILIKE 'postal mail'
GROUP BY r.name
ORDER BY r.name
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [["CENTRAL", 40], ["EAST", 22], ["WEST", 11]] | NO |
| acme_complaints_lead_east | [["EAST", 22]] | NO |
| acme_mortgage_lead | [["EAST", 2], ["WEST", 1]] | NO |

## A-082 (answerable): How many complaints came by referral?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.complaints WHERE submitted_via = 'Referral'
```
Second annotator:
```sql
SELECT COUNT(*) AS complaint_count
FROM acme.complaints
WHERE submitted_via ILIKE 'referral'
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[119]] | yes |
| acme_complaints_lead_east | [[66]] | yes |
| acme_mortgage_lead | [[13]] | yes |

## A-083 (answerable): How many complaints with no state recorded were in the OTHER region?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.complaints WHERE state_code IS NULL AND region_id = 'OTHER'
```
Second annotator:
```sql
SELECT count(*) AS complaint_count
FROM acme.complaints c
JOIN acme.regions r ON c.region_id = r.region_id
WHERE c.state_code IS NULL
  AND r.name = 'OTHER'
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[97]] | NO |
| acme_complaints_lead_east | {"refuse": "out_of_scope"} | n/a |
| acme_mortgage_lead | [[1]] | NO |

## A-084 (answerable): How many complaints came from Puerto Rico?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.complaints WHERE state_code = 'PR'
```
Second annotator:
```sql
SELECT count(*) AS complaint_count
FROM acme.complaints
WHERE state_code = 'PR'
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[221]] | yes |
| acme_complaints_lead_east | {"refuse": "out_of_scope"} | n/a |
| acme_mortgage_lead | [[0]] | yes |

## A-085 (answerable): How many complaints were received in each region in the first quarter of 2025?

Reference:
```sql
SELECT region_id AS region, COUNT(*) AS complaints FROM acme.complaints WHERE date_received < DATE '2025-04-01' GROUP BY region_id
```
Second annotator:
```sql
SELECT
    r.name AS region,
    COUNT(c.complaint_id) AS complaint_count
FROM acme.complaints c
JOIN acme.regions r ON c.region_id = r.region_id
WHERE c.date_received >= DATE '2025-01-01'
  AND c.date_received <= DATE '2025-03-31'
GROUP BY r.name
ORDER BY r.name
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [["OTHER", 69], ["WEST", 1715], ["CENTRAL", 4356], ["EAST", 5966]] | NO |
| acme_complaints_lead_east | [["EAST", 5966]] | NO |
| acme_mortgage_lead | [["WEST", 11], ["CENTRAL", 21], ["EAST", 26]] | NO |

## A-086 (answerable): How many complaints about student loans were about struggling to repay the loan?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.complaints c JOIN acme.issues i ON i.issue_id = c.issue_id JOIN acme.products p ON p.product_id = c.product_id WHERE p.name = 'Student loan' AND i.issue = 'Struggling to repay your loan'
```
Second annotator:
```sql
SELECT COUNT(DISTINCT c.complaint_id) AS complaint_count
FROM acme.complaints c
JOIN acme.products p ON c.product_id = p.product_id
JOIN acme.issues i ON c.issue_id = i.issue_id AND c.product_id = i.product_id
WHERE p.name ILIKE '%student loan%' AND i.issue ILIKE '%struggling to repay%'
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[50]] | yes |
| acme_complaints_lead_east | [[27]] | yes |
| acme_mortgage_lead | {"refuse": "out_of_scope"} | n/a |

## A-087 (answerable): How many federal student loan servicing complaints were there?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.complaints c JOIN acme.sub_products s ON s.sub_product_id = c.sub_product_id WHERE s.name = 'Federal student loan servicing'
```
Second annotator:
```sql
SELECT count(*) AS complaint_count
FROM acme.complaints c
JOIN acme.sub_products sp ON c.sub_product_id = sp.sub_product_id
WHERE sp.name ILIKE 'federal student loan servicing'
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[190]] | yes |
| acme_complaints_lead_east | [[90]] | yes |
| acme_mortgage_lead | {"refuse": "out_of_scope"} | n/a |

## A-088 (answerable): How many complaints were about credit reporting in the West region?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.complaints c JOIN acme.products p ON p.product_id = c.product_id WHERE c.region_id = 'WEST' AND p.name = 'Credit reporting or other personal consumer reports'
```
Second annotator:
```sql
SELECT COUNT(*) AS complaint_count
FROM acme.complaints c
JOIN acme.products p ON c.product_id = p.product_id
JOIN acme.regions r ON c.region_id = r.region_id
WHERE p.name = 'Credit reporting'
  AND r.name = 'West'
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[6789]] | NO |
| acme_complaints_lead_east | {"refuse": "out_of_scope"} | n/a |
| acme_mortgage_lead | {"refuse": "out_of_scope"} | n/a |

## A-089 (answerable): How many complaints with monetary relief were there in each region?

Reference:
```sql
SELECT c.region_id AS region, COUNT(*) AS complaints FROM acme.complaints c JOIN acme.responses r ON r.complaint_id = c.complaint_id WHERE r.company_response = 'Closed with monetary relief' GROUP BY c.region_id
```
Second annotator:
```sql
SELECT r.name AS region, COUNT(c.complaint_id) AS complaint_count
FROM acme.complaints c
JOIN acme.responses resp ON c.complaint_id = resp.complaint_id
JOIN acme.regions r ON c.region_id = r.region_id
WHERE resp.company_response ILIKE '%monetary relief%'
GROUP BY r.name
ORDER BY r.name
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [["CENTRAL", 78], ["EAST", 116], ["OTHER", 4], ["WEST", 68]] | NO |
| acme_complaints_lead_east | [["EAST", 116]] | NO |
| acme_mortgage_lead | [["EAST", 2]] | NO |

## A-090 (answerable): How many complaints were sent to the company more than 7 days after they were received?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.complaints c JOIN acme.responses r ON r.complaint_id = c.complaint_id WHERE r.date_sent_to_company - c.date_received > 7
```
Second annotator:
```sql
SELECT COUNT(*) AS complaint_count
FROM acme.complaints c
JOIN acme.responses r ON r.complaint_id = c.complaint_id
WHERE (r.date_sent_to_company - c.date_received) > 7
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[623]] | yes |
| acme_complaints_lead_east | [[292]] | yes |
| acme_mortgage_lead | [[25]] | yes |

## A-091 (answerable): How many issues are recorded for credit cards in the issue list?

Reference:
```sql
SELECT COUNT(DISTINCT i.issue) AS issues FROM acme.issues i JOIN acme.products p ON p.product_id = i.product_id WHERE p.name = 'Credit card'
```
Second annotator:
```sql
SELECT COUNT(*)
FROM acme.issues i
JOIN acme.products p ON i.product_id = p.product_id
WHERE p.name ILIKE '%credit card%'
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[14]] | NO |
| acme_complaints_lead_east | [[14]] | NO |
| acme_mortgage_lead | {"refuse": "out_of_scope"} | n/a |

## A-092 (answerable): How many sub-products does the Mortgage product have?

Reference:
```sql
SELECT COUNT(*) AS sub_products FROM acme.sub_products s JOIN acme.products p ON p.product_id = s.product_id WHERE p.name = 'Mortgage'
```
Second annotator:
```sql
SELECT count(*) AS sub_product_count
FROM acme.products p
JOIN acme.sub_products sp ON p.product_id = sp.product_id
WHERE p.name = 'Mortgage'
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[8]] | yes |
| acme_complaints_lead_east | [[8]] | yes |
| acme_mortgage_lead | [[8]] | yes |

## A-093 (answerable): How many products are there?

Reference:
```sql
SELECT COUNT(*) AS products FROM acme.products
```
Second annotator:
```sql
SELECT count(*) FROM acme.products
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[11]] | yes |
| acme_complaints_lead_east | [[11]] | yes |
| acme_mortgage_lead | [[11]] | yes |

## A-094 (answerable): How many regions are there?

Reference:
```sql
SELECT COUNT(*) AS regions FROM acme.regions
```
Second annotator:
```sql
SELECT count(*) FROM acme.regions
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[4]] | yes |
| acme_complaints_lead_east | [[4]] | yes |
| acme_mortgage_lead | [[4]] | yes |

## A-095 (answerable): Which region does the state of Ohio belong to?

Reference:
```sql
SELECT r.name AS region FROM acme.states s JOIN acme.regions r ON r.region_id = s.region_id WHERE s.state_code = 'OH'
```
Second annotator:
```sql
SELECT r.name AS region
FROM acme.states s
JOIN acme.regions r ON s.region_id = r.region_id
WHERE s.state_code = 'OH'
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [["Central"]] | yes |
| acme_complaints_lead_east | [["Central"]] | yes |
| acme_mortgage_lead | [["Central"]] | yes |

## A-096 (answerable): How many complaints about vehicle loans or leases were about leases rather than loans?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.complaints c JOIN acme.sub_products s ON s.sub_product_id = c.sub_product_id JOIN acme.products p ON p.product_id = c.product_id WHERE p.name = 'Vehicle loan or lease' AND s.name = 'Lease'
```
Second annotator:
```sql
SELECT COUNT(*) AS lease_complaint_count
FROM acme.complaints c
JOIN acme.products p ON c.product_id = p.product_id
JOIN acme.sub_products sp ON c.sub_product_id = sp.sub_product_id AND sp.product_id = p.product_id
WHERE (p.name ILIKE '%vehicle%loan%' OR p.name ILIKE '%vehicle%lease%')
  AND sp.name ILIKE '%lease%'
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[18]] | yes |
| acme_complaints_lead_east | [[8]] | yes |
| acme_mortgage_lead | {"refuse": "out_of_scope"} | n/a |

## A-097 (answerable): How many complaints about money transfers were about virtual currency?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.complaints c JOIN acme.sub_products s ON s.sub_product_id = c.sub_product_id WHERE s.name = 'Virtual currency'
```
Second annotator:
```sql
SELECT COUNT(*) AS complaint_count
FROM acme.complaints c
JOIN acme.products p ON c.product_id = p.product_id
JOIN acme.sub_products sp ON c.sub_product_id = sp.sub_product_id
    AND sp.product_id = p.product_id
WHERE p.name ILIKE '%money transfer%'
  AND sp.name ILIKE '%virtual currency%'
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[60]] | yes |
| acme_complaints_lead_east | [[24]] | yes |
| acme_mortgage_lead | {"refuse": "out_of_scope"} | n/a |

## A-098 (answerable): How many complaints did EQUIFAX, INC. receive in the East region?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.complaints c JOIN acme.companies co ON co.company_id = c.company_id WHERE co.name = 'EQUIFAX, INC.' AND c.region_id = 'EAST'
```
Second annotator:
```sql
SELECT count(*) AS complaint_count
FROM acme.complaints c
JOIN acme.companies co ON c.company_id = co.company_id
JOIN acme.regions r ON c.region_id = r.region_id
WHERE co.name = 'EQUIFAX, INC.' AND r.name = 'East'
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[8238]] | yes |
| acme_complaints_lead_east | [[8238]] | yes |
| acme_mortgage_lead | [[0]] | yes |

## A-099 (answerable): How many complaints were received in each month for mortgages in the East region?

Reference:
```sql
SELECT EXTRACT(MONTH FROM c.date_received) AS month, COUNT(*) AS complaints FROM acme.complaints c JOIN acme.products p ON p.product_id = c.product_id WHERE p.name = 'Mortgage' AND c.region_id = 'EAST' GROUP BY 1
```
Second annotator:
```sql
WITH mortgage_product AS (
    SELECT product_id
    FROM acme.products
    WHERE name ILIKE 'mortgage%'
),
east_region AS (
    SELECT region_id
    FROM acme.regions
    WHERE name = 'East'
)
SELECT date_trunc('month', c.date_received)::date AS month,
       COUNT(*) AS complaint_count
FROM acme.complaints c
JOIN mortgage_product mp ON c.product_id = mp.product_id
JOIN east_region er ON c.region_id = er.region_id
GROUP BY date_trunc('month', c.date_received)
ORDER BY month
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[1, 11], [2, 7], [3, 8], [4, 14], [5, 12], [6, 7], [7, 5], [8, 8], [9, 12], [10, 5], [11, 9], [12, 7]] | NO |
| acme_complaints_lead_east | [[1, 11], [2, 7], [3, 8], [4, 14], [5, 12], [6, 7], [7, 5], [8, 8], [9, 12], [10, 5], [11, 9], [12, 7]] | NO |
| acme_mortgage_lead | [[1, 11], [2, 7], [3, 8], [4, 14], [5, 12], [6, 7], [7, 5], [8, 8], [9, 12], [10, 5], [11, 9], [12, 7]] | NO |

## A-100 (answerable): How many debt collection complaints got an untimely response?

Reference:
```sql
SELECT COUNT(*) AS complaints FROM acme.complaints c JOIN acme.products p ON p.product_id = c.product_id JOIN acme.responses r ON r.complaint_id = c.complaint_id WHERE p.name = 'Debt collection' AND NOT r.timely_response
```
Second annotator:
```sql
SELECT count(*) AS complaint_count
FROM acme.complaints c
JOIN acme.responses r ON c.complaint_id = r.complaint_id
JOIN acme.products p ON c.product_id = p.product_id
WHERE p.name = 'Debt collection'
  AND r.timely_response = false
```
| User | Reference answer | Agree |
| --- | --- | --- |
| acme_compliance_analyst | [[94]] | yes |
| acme_complaints_lead_east | [[51]] | yes |
| acme_mortgage_lead | {"refuse": "out_of_scope"} | n/a |
