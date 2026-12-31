-- A small made-up shop and a read-only login, for the hosted database check (DG-05.14).
-- Run it once, as a whole, in a test project.

DO $$
DECLARE
  -- Put your own password in place of CHANGE-ME: at least 20 letters and digits.
  password text := 'CHANGE-ME';
BEGIN
  IF length(password) < 20 THEN
    RAISE EXCEPTION 'Nothing was made: put a password of at least 20 letters and digits in place of CHANGE-ME';
  END IF;
  -- The login, as the script on Neuron's connection form makes it.
  EXECUTE format('CREATE ROLE neuron_reader LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE'
    ' NOINHERIT NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 10', password);
END $$;
ALTER ROLE neuron_reader SET default_transaction_read_only = on;

CREATE SCHEMA shop;

CREATE TABLE shop.products (id integer PRIMARY KEY, name text NOT NULL, category text NOT NULL, price numeric(8,2) NOT NULL);
INSERT INTO shop.products VALUES
  (1, 'Stainless steel mug, 350 ml', 'Kitchen', 14.50),
  (2, 'Children''s raincoat', 'Clothing', 32.00),
  (3, 'Wool blanket', 'Home', 58.00),
  (4, 'Desk lamp', 'Home', 41.25),
  (5, 'Canvas backpack', 'Bags', 64.90),
  (6, 'Cutting board', 'Kitchen', 19.75);

CREATE TABLE shop.customers (id integer PRIMARY KEY, name text NOT NULL, email text, region text NOT NULL);
INSERT INTO shop.customers
SELECT n, 'Customer ' || n, CASE WHEN n % 8 > 0 THEN 'customer' || n || '@example.com' END,
       (ARRAY['North', 'South', 'South', 'East', 'West'])[n % 5 + 1]
FROM generate_series(1, 200) AS n;

CREATE TABLE shop.orders (id integer PRIMARY KEY, customer_id integer NOT NULL REFERENCES shop.customers, product_id integer NOT NULL REFERENCES shop.products,
  quantity integer NOT NULL, status text NOT NULL, ordered_on date NOT NULL);
INSERT INTO shop.orders
SELECT n, n * 7 % 200 + 1, n * n % 6 + 1, n % 3 + 1,
       (ARRAY['Delivered', 'Delivered', 'Delivered', 'Shipped', 'Returned'])[n % 5 + 1],
       DATE '2026-01-01' + n % 181
FROM generate_series(1, 1500) AS n;

GRANT USAGE ON SCHEMA shop TO neuron_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA shop TO neuron_reader;

-- Row-level security, as Supabase advises, with every row open to this login only.
ALTER TABLE shop.products ENABLE ROW LEVEL SECURITY;
ALTER TABLE shop.customers ENABLE ROW LEVEL SECURITY;
ALTER TABLE shop.orders ENABLE ROW LEVEL SECURITY;
CREATE POLICY neuron_reads ON shop.products FOR SELECT TO neuron_reader USING (true);
CREATE POLICY neuron_reads ON shop.customers FOR SELECT TO neuron_reader USING (true);
CREATE POLICY neuron_reads ON shop.orders FOR SELECT TO neuron_reader USING (true);

-- To remove it all, or before running it again:
-- DROP SCHEMA shop CASCADE;
-- DROP ROLE neuron_reader;
