-- Run this as the owner of the tables, in the database to connect.
-- 1. Replace the password with a long random one of your own.
CREATE ROLE neuron_reader LOGIN PASSWORD 'replace-this-password'
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS
  CONNECTION LIMIT 10;
ALTER ROLE neuron_reader SET default_transaction_read_only = on;

-- 2. Let it read. To share only some tables, name them instead:
--    GRANT SELECT ON public.orders, public.customers TO neuron_reader;
GRANT USAGE ON SCHEMA public TO neuron_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO neuron_reader;
