-- Workspaces' own data sources (ADR 0024 decision 2; DG-05.05). Run once by an administrator, in a
-- database no data login can reach; the audit's (`audit.sql`) will do. It can be run again.
-- The gateway connects as `gateway_sources_writer`, which can use this schema and nothing else.
-- Its password is set separately and mounted as the secret file `_sources_password`.
-- A customer's password is stored only encrypted, with a key that is never in this database.

CREATE SCHEMA IF NOT EXISTS gateway_sources;

-- Every ID ever given out. The gateway may not remove one, so none is used twice.
CREATE TABLE IF NOT EXISTS gateway_sources.ids (
    source_id text PRIMARY KEY CHECK (source_id ~ '^ws_[0-9a-f]{32}$')
);

CREATE TABLE IF NOT EXISTS gateway_sources.sources (
    source_id  text PRIMARY KEY REFERENCES gateway_sources.ids,
    -- `company:<id>` or `person:<owner key>`.
    owner      text NOT NULL CHECK (owner ~ '^(company:[0-9a-f-]{36}|person:[0-9a-f]{64})$'),
    title      text NOT NULL CHECK (length(title) BETWEEN 1 AND 100),
    host       text NOT NULL CHECK (length(host) <= 253),
    port       integer NOT NULL CHECK (port BETWEEN 1 AND 65535),
    dbname     text NOT NULL CHECK (length(dbname) <= 63),
    username   text NOT NULL CHECK (length(username) <= 63),
    ca_pem     text CHECK (length(ca_pem) <= 65536),
    key_id     text NOT NULL CHECK (key_id ~ '^[a-z0-9]{1,32}$'),
    password   bytea NOT NULL CHECK (length(password) BETWEEN 29 AND 2048),
    -- One higher at every change: what the gateway keeps in memory belongs to one version.
    version    integer NOT NULL DEFAULT 1,
    state      text NOT NULL DEFAULT 'draft' CHECK (state IN ('draft', 'on', 'off')),
    -- The tables and columns someone chose, as in the sources file.
    tables     jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(tables) = 'object'),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
-- The workspace's own definitions, a list of names and texts (decision 17).
ALTER TABLE gateway_sources.sources ADD COLUMN IF NOT EXISTS definitions jsonb NOT NULL DEFAULT '[]'
    CHECK (jsonb_typeof(definitions) = 'array');
CREATE INDEX IF NOT EXISTS sources_owner ON gateway_sources.sources (owner);

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'gateway_sources_writer') THEN
        CREATE ROLE gateway_sources_writer LOGIN;
    END IF;
END $$;
-- Reset whatever an older role had, memberships and direct grants (below) included.
ALTER ROLE gateway_sources_writer
    NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS NOINHERIT LOGIN
    CONNECTION LIMIT 10;
ALTER ROLE gateway_sources_writer SET statement_timeout = '5s';
DO $$
DECLARE
    parent name;
BEGIN
    FOR parent IN SELECT r.rolname FROM pg_auth_members m JOIN pg_roles r ON r.oid = m.roleid
                  WHERE m.member = 'gateway_sources_writer'::regrole
    LOOP
        EXECUTE format('REVOKE %I FROM gateway_sources_writer', parent);
    END LOOP;
    IF EXISTS (SELECT FROM pg_auth_members WHERE member = 'gateway_sources_writer'::regrole) THEN
        RAISE EXCEPTION 'gateway_sources_writer is still a member of another role: revoke it';
    END IF;
END $$;

DO $$
BEGIN
    EXECUTE format('REVOKE TEMP ON DATABASE %I FROM PUBLIC', current_database());
END $$;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
REVOKE CREATE ON SCHEMA public FROM gateway_sources_writer;
REVOKE ALL ON SCHEMA gateway_sources FROM PUBLIC, gateway_sources_writer;
REVOKE ALL ON ALL TABLES IN SCHEMA gateway_sources FROM PUBLIC, gateway_sources_writer;
GRANT USAGE ON SCHEMA gateway_sources TO gateway_sources_writer;
GRANT INSERT ON gateway_sources.ids TO gateway_sources_writer;
GRANT SELECT, INSERT, UPDATE, DELETE ON gateway_sources.sources TO gateway_sources_writer;
