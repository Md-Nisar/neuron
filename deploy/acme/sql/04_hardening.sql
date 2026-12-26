-- Acme hardening, ADR 0016 decision 5 (the P0 mart's option A', D5). Run as a superuser after
-- 03_normalise.sql. Access is keyed on the data role through mapping tables only the superuser
-- writes; no policy reads a session setting. Every data role is a member of acme_reader, which
-- holds the grants; a member with no mapping rows sees nothing.
--
-- Test user                Data role                    Login                          Scope
-- Compliance analyst       acme_compliance_analyst      acme_login_compliance_analyst  all regions, all products
-- Regional complaints lead acme_complaints_lead_east    acme_login_complaints_lead_east EAST, all products
-- Mortgage product lead    acme_mortgage_lead           acme_login_mortgage_lead       all regions, Mortgage
-- Signed-in, no data scope (none: the gateway maps no role and refuses)
--
-- Logins get no password here; set one per environment (ALTER ROLE ... PASSWORD).

REVOKE EXECUTE ON FUNCTION pg_catalog.set_config(text, text, boolean) FROM PUBLIC;
REVOKE ALL ON SCHEMA public FROM PUBLIC;

DO $$
DECLARE
  r text;
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'acme_reader') THEN
    CREATE ROLE acme_reader NOLOGIN;
  END IF;
  FOREACH r IN ARRAY ARRAY['compliance_analyst', 'complaints_lead_east', 'mortgage_lead'] LOOP
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'acme_' || r) THEN
      EXECUTE format('CREATE ROLE %I NOLOGIN IN ROLE acme_reader', 'acme_' || r);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'acme_login_' || r) THEN
      EXECUTE format('CREATE ROLE %I LOGIN NOINHERIT', 'acme_login_' || r);
    END IF;
    EXECUTE format('GRANT %I TO %I', 'acme_' || r, 'acme_login_' || r);
    EXECUTE format('ALTER ROLE %I SET default_transaction_read_only = on', 'acme_login_' || r);
    EXECUTE format('ALTER ROLE %I SET statement_timeout = %L', 'acme_login_' || r, '15s');
    -- Above the gateway's 8 connections per source (executor.py, MAX_CONNECTIONS).
    EXECUTE format('ALTER ROLE %I CONNECTION LIMIT 10', 'acme_login_' || r);
  END LOOP;
END $$;

-- Mapping tables: written by the superuser only, each row-filtered to the reading role.
CREATE SCHEMA acme_admin;
CREATE TABLE acme_admin.role_regions (
  role_name name NOT NULL,
  region_id text NOT NULL REFERENCES acme.regions,
  PRIMARY KEY (role_name, region_id)
);
CREATE TABLE acme_admin.role_products (
  role_name name NOT NULL,
  product_id integer NOT NULL REFERENCES acme.products,
  PRIMARY KEY (role_name, product_id)
);
INSERT INTO acme_admin.role_regions
SELECT 'acme_compliance_analyst', region_id FROM acme.regions
UNION ALL SELECT 'acme_complaints_lead_east', 'EAST'
UNION ALL SELECT 'acme_mortgage_lead', region_id FROM acme.regions;
INSERT INTO acme_admin.role_products
SELECT r, product_id FROM acme.products, unnest(ARRAY['acme_compliance_analyst',
  'acme_complaints_lead_east']) r
UNION ALL SELECT 'acme_mortgage_lead', product_id FROM acme.products WHERE name = 'Mortgage';

DO $$
BEGIN
  EXECUTE format('REVOKE CONNECT ON DATABASE %I FROM PUBLIC', current_database());
  EXECUTE format('GRANT CONNECT ON DATABASE %I TO acme_login_compliance_analyst, '
                 'acme_login_complaints_lead_east, acme_login_mortgage_lead', current_database());
END $$;
GRANT USAGE ON SCHEMA acme, acme_admin TO acme_reader;
-- By column where sources.json denies one (`pii`, `free_text`): complaints.zip_code and
-- responses.company_public_response are never granted, so the validator is not their only guard.
GRANT SELECT ON acme.regions, acme.states, acme.companies, acme.products, acme.sub_products,
  acme.issues TO acme_reader;
GRANT SELECT (complaint_id, date_received, product_id, sub_product_id, issue_id, company_id,
  state_code, region_id, tags, submitted_via) ON acme.complaints TO acme_reader;
GRANT SELECT (complaint_id, date_sent_to_company, company_response, timely_response)
  ON acme.responses TO acme_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA acme_admin TO acme_reader;

-- Row-level security, forced, on every table. Reference tables: any mapped role sees all rows.
-- Complaints: the role's regions and products. Responses: through the complaint they answer.
DO $$
DECLARE
  t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['regions', 'states', 'companies', 'products', 'sub_products',
                           'issues', 'complaints', 'responses'] LOOP
    EXECUTE format('ALTER TABLE acme.%I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('ALTER TABLE acme.%I FORCE ROW LEVEL SECURITY', t);
  END LOOP;
  FOREACH t IN ARRAY ARRAY['regions', 'states', 'companies', 'products', 'sub_products',
                           'issues'] LOOP
    EXECUTE format('CREATE POLICY scope ON acme.%I FOR SELECT TO acme_reader USING (EXISTS '
                   '(SELECT 1 FROM acme_admin.role_regions m WHERE m.role_name = current_user))',
                   t);
  END LOOP;
END $$;
CREATE POLICY scope ON acme.complaints FOR SELECT TO acme_reader USING (
  region_id IN (SELECT m.region_id FROM acme_admin.role_regions m
                WHERE m.role_name = current_user)
  AND product_id IN (SELECT m.product_id FROM acme_admin.role_products m
                     WHERE m.role_name = current_user));
CREATE POLICY scope ON acme.responses FOR SELECT TO acme_reader USING (
  EXISTS (SELECT 1 FROM acme.complaints c WHERE c.complaint_id = responses.complaint_id));

ALTER TABLE acme_admin.role_regions ENABLE ROW LEVEL SECURITY;
ALTER TABLE acme_admin.role_regions FORCE ROW LEVEL SECURITY;
ALTER TABLE acme_admin.role_products ENABLE ROW LEVEL SECURITY;
ALTER TABLE acme_admin.role_products FORCE ROW LEVEL SECURITY;
CREATE POLICY own_mapping ON acme_admin.role_regions FOR SELECT TO acme_reader
  USING (role_name = current_user);
CREATE POLICY own_mapping ON acme_admin.role_products FOR SELECT TO acme_reader
  USING (role_name = current_user);
