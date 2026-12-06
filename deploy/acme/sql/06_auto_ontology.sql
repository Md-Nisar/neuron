-- Auto Ontology's own login on Acme (DG-03.04, #705; security review controls C1 and C5). Run as a
-- superuser after 05_planted.sql, and only for the Auto Ontology variant of Acme
-- (`scripts/acme_load.py --auto-ontology`), whose sources file is sources.auto_ontology.json with
-- "egress": "sample_values". Acme's default sources.json is "schema_only" and has no such login.
-- Only engine `t4` uses it; the gateway never logs in as it.
--
-- C1: a login of its own, a member of no role, so set_config('role', ...) can switch to nothing.
--     It may EXECUTE set_config, which Auto Ontology's connector calls for its read-only,
--     timed transactions (F6). Read-only by default, with a statement timeout.
-- C5: no pg_read_all_stats and no pg_monitor, so pg_stat_activity shows only its own SQL. Its
--     columns exclude the `pii` and `free_text` ones of deploy/acme/sources.json (zip_code,
--     company_public_response), by column grants, since it has no per-column switch. Its rows:
--     every region and product, which is what the variant's "sample_values" policy lets reach the
--     model (Acme is a sample of the public CFPB database).
-- C4: Auto Ontology pools up to 4 connections per process (backend and ingestion service).
--
-- No password here; set one per environment (ALTER ROLE ... PASSWORD).

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'acme_ao_reader') THEN
    CREATE ROLE acme_ao_reader LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION;
  END IF;
  EXECUTE format('GRANT CONNECT ON DATABASE %I TO acme_ao_reader', current_database());
END $$;
ALTER ROLE acme_ao_reader SET default_transaction_read_only = on;
ALTER ROLE acme_ao_reader SET statement_timeout = '15s';
ALTER ROLE acme_ao_reader CONNECTION LIMIT 10;
GRANT EXECUTE ON FUNCTION pg_catalog.set_config(text, text, boolean) TO acme_ao_reader;

GRANT USAGE ON SCHEMA acme TO acme_ao_reader;
GRANT SELECT ON acme.regions, acme.states, acme.companies, acme.products, acme.sub_products,
  acme.issues TO acme_ao_reader;
GRANT SELECT (complaint_id, date_received, product_id, sub_product_id, issue_id, company_id,
  state_code, region_id, tags, submitted_via) ON acme.complaints TO acme_ao_reader;
GRANT SELECT (complaint_id, date_sent_to_company, company_response, timely_response)
  ON acme.responses TO acme_ao_reader;

-- Its rows come from the same superuser-written mapping tables as the data roles' (04_hardening.sql):
-- every region and product, added to each table's existing policy. No policy is opened to it alone.
INSERT INTO acme_admin.role_regions SELECT 'acme_ao_reader', region_id FROM acme.regions
ON CONFLICT DO NOTHING;
INSERT INTO acme_admin.role_products SELECT 'acme_ao_reader', product_id FROM acme.products
ON CONFLICT DO NOTHING;
GRANT USAGE ON SCHEMA acme_admin TO acme_ao_reader;
GRANT SELECT ON acme_admin.role_regions, acme_admin.role_products TO acme_ao_reader;

DO $$
DECLARE
  p record;
BEGIN
  FOR p IN SELECT schemaname, tablename, policyname FROM pg_policies
           WHERE schemaname IN ('acme', 'acme_admin') AND NOT ('acme_ao_reader' = ANY (roles))
  LOOP
    EXECUTE format('ALTER POLICY %I ON %I.%I TO acme_reader, acme_ao_reader',
                   p.policyname, p.schemaname, p.tablename);
  END LOOP;
END $$;
