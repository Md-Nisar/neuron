-- Run this as the owner of the tables, in the database to connect.
-- 1. Put a long random password of your own between quotes, in place of <password>.
--    Until then the script fails.
CREATE ROLE neuron_reader LOGIN PASSWORD <password>
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS
  CONNECTION LIMIT 10;
ALTER ROLE neuron_reader SET default_transaction_read_only = on;

-- 2. Let it read. To share only some tables, name them instead:
--    GRANT SELECT ON public.orders, public.customers TO neuron_reader;
GRANT USAGE ON SCHEMA public TO neuron_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO neuron_reader;

-- 3. PostgreSQL 14 and older let every login create tables in "public". If yours is one, or was
--    upgraded from one, this takes that right away from every login but the owner's:
--    REVOKE CREATE ON SCHEMA public FROM PUBLIC;
