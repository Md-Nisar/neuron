-- Auto Ontology's own login on Acme (DG-03.04, #705; security review controls C1 and C5). Run as a
-- superuser after 05_planted.sql. Only engine `t4` uses it; the gateway never logs in as it.
--
-- C1: a login of its own, a member of no role, so set_config('role', ...) can switch to nothing.
--     It may EXECUTE set_config, which Auto Ontology's connector calls for its read-only,
--     timed transactions (F6). Read-only by default, with a statement timeout.
-- C5: no pg_read_all_stats and no pg_monitor, so pg_stat_activity shows only its own SQL. Its
--     columns exclude the `pii` and `free_text` ones of deploy/acme/sources.json (zip_code,
--     company_public_response), by column grants, since it has no per-column switch. Its rows:
--     every row, which is what Acme's policy lets reach the model under "egress": "sample_values"
--     (Acme is a sample of the public CFPB database). A source with narrower rules would key this
--     policy on a mapping table, as 04_hardening.sql does for the data roles.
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

DO $$
DECLARE
  t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['regions', 'states', 'companies', 'products', 'sub_products',
                           'issues', 'complaints', 'responses'] LOOP
    EXECUTE format('CREATE POLICY auto_ontology ON acme.%I FOR SELECT TO acme_ao_reader '
                   'USING (true)', t);
  END LOOP;
END $$;
