-- Normalise the staged CFPB rows into schema `acme`, then drop the staging schema.
-- Fails (and loads nothing) on a state code the mapping does not know.
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM acme_stage.raw r
             WHERE r.state <> '' AND NOT EXISTS (SELECT 1 FROM acme.states s
                                                  WHERE s.state_code = r.state)) THEN
    RAISE EXCEPTION 'unmapped state code in the slice';
  END IF;
END $$;

INSERT INTO acme.companies (name) SELECT DISTINCT company FROM acme_stage.raw ORDER BY 1;
INSERT INTO acme.products (name) SELECT DISTINCT product FROM acme_stage.raw ORDER BY 1;
INSERT INTO acme.sub_products (product_id, name)
SELECT DISTINCT p.product_id, r.sub_product
FROM acme_stage.raw r JOIN acme.products p ON p.name = r.product
WHERE NULLIF(r.sub_product, '') IS NOT NULL ORDER BY 1, 2;
INSERT INTO acme.issues (product_id, issue, sub_issue)
SELECT DISTINCT p.product_id, r.issue, NULLIF(r.sub_issue, '')
FROM acme_stage.raw r JOIN acme.products p ON p.name = r.product ORDER BY 1, 2, 3;

INSERT INTO acme.complaints
SELECT r.complaint_id::bigint, r.date_received::date, p.product_id, sp.sub_product_id,
       i.issue_id, c.company_id, NULLIF(r.state, ''), COALESCE(s.region_id, 'OTHER'),
       NULLIF(r.zip_code, ''), NULLIF(r.tags, ''), r.submitted_via
FROM acme_stage.raw r
JOIN acme.products p ON p.name = r.product
LEFT JOIN acme.sub_products sp ON sp.product_id = p.product_id AND sp.name = r.sub_product
JOIN acme.issues i ON i.product_id = p.product_id AND i.issue = r.issue
                  AND i.sub_issue IS NOT DISTINCT FROM NULLIF(r.sub_issue, '')
JOIN acme.companies c ON c.name = r.company
LEFT JOIN acme.states s ON s.state_code = r.state;

INSERT INTO acme.responses
SELECT r.complaint_id::bigint, r.date_sent_to_company::date, r.company_response,
       NULLIF(r.company_public_response, ''), r.timely_response = 'Yes'
FROM acme_stage.raw r;

DROP SCHEMA acme_stage CASCADE;
