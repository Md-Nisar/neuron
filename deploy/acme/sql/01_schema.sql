-- Acme's database (DG-01.01, ADR 0016 gate 3, D33): CFPB complaints in schema `acme`.
-- Run as a superuser in Acme's own database, never Neuron's application database.
-- Columns not in the CFPB source are marked "added"; deploy/acme/README.md lists them.

CREATE SCHEMA acme;

-- Added: three US regions from the Census Bureau's regions, plus one for territories,
-- military addresses and complaints with no state.
CREATE TABLE acme.regions (
  region_id text PRIMARY KEY,
  name text NOT NULL
);

-- Added: which region each state code belongs to.
CREATE TABLE acme.states (
  state_code text PRIMARY KEY,
  region_id text NOT NULL REFERENCES acme.regions
);

CREATE TABLE acme.companies (
  company_id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  name text NOT NULL UNIQUE
);

CREATE TABLE acme.products (
  product_id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  name text NOT NULL UNIQUE
);

CREATE TABLE acme.sub_products (
  sub_product_id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  product_id integer NOT NULL REFERENCES acme.products,
  name text NOT NULL,
  UNIQUE (product_id, name)
);

CREATE TABLE acme.issues (
  issue_id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  product_id integer NOT NULL REFERENCES acme.products,
  issue text NOT NULL,
  sub_issue text,
  UNIQUE NULLS NOT DISTINCT (product_id, issue, sub_issue)
);

CREATE TABLE acme.complaints (
  complaint_id bigint PRIMARY KEY,
  date_received date NOT NULL,
  product_id integer NOT NULL REFERENCES acme.products,
  sub_product_id integer REFERENCES acme.sub_products,
  issue_id integer NOT NULL REFERENCES acme.issues,
  company_id integer NOT NULL REFERENCES acme.companies,
  state_code text REFERENCES acme.states,
  region_id text NOT NULL REFERENCES acme.regions, -- added, from acme.states
  zip_code text,
  tags text,
  submitted_via text NOT NULL
);

CREATE TABLE acme.responses (
  complaint_id bigint PRIMARY KEY REFERENCES acme.complaints,
  date_sent_to_company date NOT NULL,
  company_response text NOT NULL,
  company_public_response text,
  timely_response boolean NOT NULL
);

CREATE INDEX ON acme.complaints (region_id, product_id);
CREATE INDEX ON acme.complaints (company_id);
CREATE INDEX ON acme.complaints (date_received);

-- Staging for the loader's COPY; dropped by 03_normalise.sql.
CREATE SCHEMA acme_stage;
CREATE TABLE acme_stage.raw (
  complaint_id text, date_received text, product text, sub_product text, issue text,
  sub_issue text, company text, state text, zip_code text, tags text, submitted_via text,
  date_sent_to_company text, company_response text, company_public_response text,
  timely_response text
);
